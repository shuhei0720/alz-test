"""画面 1 つ分の進行。頼まれたこと（コマンド）を 1 つずつ行い、いまの状態を画面に返す。"""

from __future__ import annotations

import logging
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
from azure.core.exceptions import AzureError

from alzkit import config, dns, naming, seed, seed_resources, unseed
from alzkit.arm import ArmError, ArmWriter
from alzkit.graph import GraphClient, GraphError
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.github import GitHubError
from alzportal.i18n import t
from alzsetup import azure, run, settings
from alzsetup.azure import RootAccess
from alzsetup.channel import Channel, Command
from alzsetup.repository import Hub
from alzsetup.run import Runner
from alzsetup.settings import Answers
from alzsetup.signin import Person, SignIn, SignInError

log = logging.getLogger("alzsetup")

POLL_SECONDS = 2
# 画面から何も届かないとき、待つのをやめる時間。作業が動いている間は、数えない。
IDLE_SECONDS = 60 * 60
# 終わった後、開いている画面が最後の状態を読むのを待つ時間。
LINGER_SECONDS = 60


class Refused(Exception):
    """頼まれたことを、いまはできない。文言は、画面にそのまま出す。"""


@dataclass(frozen=True)
class Services:
    """つなぐ先。テストでは、見本に差し替える。"""

    paths: RepoPaths
    """リポジトリの `main` の中身。"""
    hub: Hub
    sign_in: SignIn
    run_url: str
    """この実行の、GitHub の画面。"""
    azure: httpx.BaseTransport | None = None
    vault: httpx.BaseTransport | None = None
    portal: httpx.BaseTransport | None = None
    seeding: Callable[..., seed.Result] = seed.run
    sleep: Callable[[float], None] = time.sleep


class Session:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.own = settings.is_own(services.paths, services.hub.repository)
        """設定が、もうこのリポジトリのものになっている（やり直し）。"""
        self.answers: Answers | None = None
        """前に実行した答え。設定を選び直すとき、ここから始める。"""
        self.access: RootAccess | None = None
        self.runner: Runner | None = None
        self.graph = GraphClient(services.sign_in, transport=services.azure, sleep=services.sleep)
        self._work = Path(tempfile.mkdtemp(prefix="alzsetup-"))
        self._commands: dict[str, Callable[..., Any]] = {
            "hello": self.hello,
            "signin": self.sign_in,
            "tenant": self.choose_tenant,
            "options": self.options,
            "check": self.check,
            "run": self.run,
            "change": self.change,
            "retry": self.retry,
        }

    # --- 状態 ---------------------------------------------------------------

    @property
    def working(self) -> bool:
        return self.runner is not None and self.runner.progress.state == run.RUNNING

    @property
    def finished(self) -> bool:
        return self.runner is not None and self.runner.progress.state == run.DONE

    def state(self) -> dict[str, Any]:
        sign_in = self.services.sign_in
        prompt, person, tenant = sign_in.prompt, sign_in.person, sign_in.tenant
        second = sign_in.second
        return {
            "connected": self.services.hub.ready,
            "run_url": self.services.run_url,
            "own": self.own,
            "signin": {
                "prompt": prompt
                and {"url": prompt.url, "code": prompt.code, "expires": prompt.expires.isoformat()},
                "tenants": [asdict(item) for item in sign_in.choices],
                "problem": sign_in.problem,
                # 2 回目のコードを出している、テナントの名前。
                "again": (second.name or second.id) if second else "",
            },
            "person": person
            and tenant
            and {"name": person.name, "account": person.account, "tenant": tenant.name},
            "run": self.runner and run.describe(self.runner.progress),
        }

    def urgent(self) -> object:
        """変わったら、すぐ画面に送るもの。段の中の進み具合は、入れない。"""
        state = self.state()
        steps = self.runner.progress.steps if self.runner else []
        return state | {"run": [(step.state, step.ask) for step in steps]}

    def handle(self, command: Command) -> dict[str, Any]:
        """頼まれたことを行い、答えを返す。できなければ、理由を返す。"""
        reply: dict[str, Any] = {"id": command.id, "body": None, "error": ""}
        with i18n.using(i18n.parse(command.language)):
            try:
                reply["body"] = self._commands[command.name](**command.body)
            except Refused as error:
                reply["error"] = str(error)
            except (ArmError, GraphError, GitHubError, SignInError) as error:
                reply["error"] = t(*run.explain(error))
            except (AzureError, httpx.HTTPError) as error:
                log.warning("%s: できなかった（%s）", command.name, type(error).__name__)
                reply["error"] = t(
                    "つながりませんでした。少し待って、もう一度試してください。",
                    "Could not connect. Wait a moment and try again.",
                )
        return reply

    # --- コマンド -----------------------------------------------------------

    def hello(self, pem: str, app_id: int, slug: str) -> None:
        """紹介ページで作った GitHub App の鍵を受け取る。"""
        self.services.hub.key.import_pem(pem, {"app_id": str(app_id), "slug": slug})

    def sign_in(self, tenant: str = "") -> None:
        """サインインし直す。別のアカウントやテナントにするとき。"""
        self._discard()
        if self.access and self.access.held:
            raise Refused(
                t(
                    "前の作業で付けた権限が残っています。先に「やり直す」を押してください。",
                    "Permissions from the last work are still there. Choose Retry first.",
                )
            )
        self.access = None
        self.services.sign_in.start(tenant.strip())

    def choose_tenant(self, id: str) -> None:
        if not self.services.sign_in.choose(id):
            raise Refused(t("テナントがありません", "The tenant does not exist"))

    def options(self) -> dict[str, Any]:
        """設定の画面で選ぶものと、最初の値。"""
        person = self._person()
        paths = self.services.paths
        with self._connect() as arm:
            subscriptions = azure.subscriptions(arm)
            regions = (
                azure.regions(arm, subscriptions[0]["id"], set(dns.region_codes(paths.config)))
                if subscriptions
                else []
            )
            scopes = azure.billing_scopes(arm)
            scope = self._billing_scope(arm)
            installed = [] if self.own or not subscriptions else unseed.installed(arm)
        domains = azure.domains(self.graph)
        if scope and scope not in {item["id"] for item in scopes}:
            scopes.append({"id": scope, "name": t("いまの請求先", "The current billing scope")})
        found = settings.current_answers(paths) | {"billing_scope": scope}
        if not self.own:
            # 元の環境のサブスクリプションと連絡先は、出さない。
            names = [item["name"] for item in regions if item["primary"]]
            first = next((name for name in ("japaneast", *names) if name in names), "")
            found |= {
                "subscriptions": dict.fromkeys(settings.ROLES, ""),
                "regions": [{"name": first, "address_space": "10.10.0.0/16"}],
                "contacts": [person.contact] if "@" in person.contact else [],
                # 「使わない」のまま、気づかずに進ませない。請求先は 1 つなら入れておき、
                # 2 つ以上なら選んでもらう。ドメインは公開のファイルに入るので、選んでもらう。
                "user_domain": None if domains else "",
                "billing_scope": _default_scope(scopes),
            }
        return {
            "subscriptions": subscriptions,
            "regions": regions,
            "billing_scopes": scopes,
            "domains": domains,
            "installed": installed,
            "answers": asdict(self.answers) if self.answers else found,
        }

    def check(self, **answers: Any) -> dict[str, Any]:
        """答えを確かめる。直すところと、リポジトリから消すファイルを返す。"""
        edited, faults = self._edit(Answers(**answers))
        return {"faults": [asdict(fault) for fault in faults], "removed": edited.removed}

    def run(self, **answers: Any) -> dict[str, Any]:
        """作業を始める。答えに間違いがあれば、始めない。"""
        self._discard()
        person, services = self._person(), self.services
        given = Answers(**answers)
        edited, faults = self._edit(given)
        if not faults:
            self.answers = given
            self.access = self.access or RootAccess(
                self._connect, person.object_id, sleep=services.sleep
            )
            self.runner = Runner(
                hub=services.hub,
                source=services.paths,
                directory=Path(tempfile.mkdtemp(dir=self._work)),
                edited=edited,
                answers=given,
                access=self.access,
                connect=self._connect,
                graph=self.graph,
                credential=services.sign_in,
                person_id=person.object_id,
                vault_transport=services.vault,
                portal_transport=services.portal,
                seeding=services.seeding,
                sleep=services.sleep,
            )
            self.runner.start()
        return {"faults": [asdict(fault) for fault in faults]}

    def change(self) -> None:
        """止まった作業を捨てて、設定を選び直す。"""
        self._discard()

    def retry(self) -> None:
        """止まったところから続ける。"""
        self._person()
        if self.runner is None or self.runner.progress.state != run.FAILED:
            raise Refused(t("止まっていません", "Nothing has stopped"))
        self.runner.start()

    def close(self) -> None:
        """実行が終わる前に呼ぶ。作業の間の権限を、残さない。"""
        if self.access and self.access.held:
            self.access.restore()

    # --- 部品 ---------------------------------------------------------------

    def _connect(self) -> ArmWriter:
        services = self.services
        return ArmWriter(services.sign_in, transport=services.azure, sleep=services.sleep)

    def _person(self) -> Person:
        person = self.services.sign_in.person
        if person is None:
            raise Refused(t("サインインしてください", "Sign in first"))
        return person

    def _discard(self) -> None:
        """止まった作業を捨てる。動いている作業は、捨てられない。"""
        if self.runner and self.runner.progress.state != run.FAILED:
            raise Refused(t("もう始まっています", "Already started"))
        self.runner = None

    def _seeded(self, arm: ArmWriter) -> bool:
        """このリポジトリの常設部分が、もう Azure にある。"""
        if not self.own:
            return False
        group = naming.control_plane(config.load(self.services.paths.config)).resource_group_id
        return arm.get_or_none(group, seed.RESOURCE_GROUP_API) is not None

    def _billing_scope(self, arm: ArmWriter) -> str:
        """前の種まきが控えた請求先。なければ空。"""
        platform = config.load(self.services.paths.config)
        if not self._seeded(arm) or not platform.new_subscriptions:
            return ""
        return seed.billing_scope_of(platform, arm) or ""

    def _edit(self, answers: Answers) -> tuple[settings.Edited, list[settings.Fault]]:
        """答えから、リポジトリに入れる変更を作り、CI と同じ規則で確かめる。"""
        services = self.services
        self._person()
        assert services.sign_in.tenant
        if answers.billing_scope and not seed_resources.BILLING_SCOPE.match(answers.billing_scope):
            return settings.Edited({}), [
                settings.Fault("billing_scope", t("選んでください", "Choose one"))
            ]
        if faults := settings.missing(answers):
            return settings.Edited({}), faults
        with self._connect() as arm:
            seeded = self._seeded(arm)
        edited = settings.edit(
            services.paths,
            answers,
            tenant_id=services.sign_in.tenant.id,
            repository=services.hub.repository,
            seeded=seeded,
        )
        with tempfile.TemporaryDirectory(dir=self._work) as directory:
            paths, _ = settings.write(services.paths, edited, Path(directory))
            faults = settings.check(paths, answers)
            if not faults and not seeded:
                faults = self._in_use(config.load(paths.config))
            return edited, faults

    def _in_use(self, platform: config.Platform) -> list[settings.Fault]:
        """初めての種まきの前に、最上位の管理グループにする ID が、空いているかを確かめる。"""
        with self._connect() as arm:
            found = seed.top_group_contents(platform, arm)
        if not found:
            return []
        error = seed.TopGroupInUse(found)
        return [settings.Fault("root_id", t(error.ja, error.en))]


def serve(
    channel: Channel,
    session: Session,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """画面とやり取りしながら、作業が終わるまで動かす。ポータルができたら True。"""
    reply: dict[str, Any] | None = None
    heard = clock()
    session.services.sign_in.start()
    try:
        while clock() - heard < IDLE_SECONDS:
            if command := channel.receive():
                log.info("画面から: %s", command.name)
                reply = session.handle(command)
            if command or session.working:
                heard = clock()
            finished = session.finished
            urgent = (reply and reply["id"], session.urgent())
            sent = channel.send({"state": session.state(), "reply": reply}, urgent)
            if finished and sent:
                sleep(LINGER_SECONDS)
                return True
            sleep(POLL_SECONDS)
        log.warning(
            "画面から 1 時間、何も届かないので、終わります。紹介ページから、始め直してください"
        )
        return False
    finally:
        try:
            session.close()
        finally:
            channel.close()


def _default_scope(scopes: list[dict[str, str]]) -> str | None:
    """初めての画面に入れておく請求先。`None` は、選ぶまで進めない。"""
    if len(scopes) > 1:
        return None
    return scopes[0]["id"] if scopes else ""
