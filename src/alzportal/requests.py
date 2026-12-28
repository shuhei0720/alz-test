"""申請。申請を、設定ファイルの変更として PR にし、基盤管理者の承認でマージする。

変えるのは、払い出しの定義か、チームの定義か、基盤の設定（アドレスの予約、基盤管理者が変える設定）。

- 申請者の名前と理由は、ポータルの記録にだけ置く。GitHub へは、番号と差分だけを出す（FR-PRT-08）
- 進み具合は、保存しない。表示のたびに、PR、検査、適用するパイプラインの状態から決める。
  もう変わらない結果（完了、GitHub の側で閉じられた）だけは、記録に書いておく
- 承認は、PR のマージ。差し戻しと取り下げは、PR を閉じる。ポータルは、Azure を変えない（FR-PRT-04）
- 問い合わせは、PR にしない。記録に置き、基盤管理者が答える
- アカウントの作成も、PR にしない（名前を、リポジトリに出さない）。記録に置き、承認のあと、
  申請した人が受け取るときに、ポータルが Entra ID に作る（accounts.py）。はじめのパスワードは、
  その応答で 1 回だけ返す

フォームと、定義の読み書きは、forms.py にある。
"""

from __future__ import annotations

import base64
import ipaddress
import json
import logging
import re
import secrets
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, NamedTuple

import httpx

from alzkit import config, dns, naming, roles
from alzkit.arm import ArmError
from alzkit.databricks import SETUP_PENDING, SETUP_STEP
from alzkit.graph import GraphError
from alzkit.services import AI_PARTS
from alzportal import access, forms, i18n, spokes
from alzportal.accounts import Accounts, conflict, refusal
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.data import ALLOW_WORKSPACES
from alzportal.databricks import Setup
from alzportal.forms import ACCOUNT, KINDS, Change, Forms, Invalid, Kind
from alzportal.github import GitHubApp, GitHubError, Reason, failure_reasons, run_jobs
from alzportal.i18n import t
from alzportal.prices import Estimate, Priced
from alzportal.records import REQUEST, Records
from alzportal.targets import Targets
from alzportal.teams import Person

log = logging.getLogger("alzportal")

VENDING = "vending.yaml"
"""払い出しの定義の変更を、適用するパイプライン。"""
PLATFORM = "landing-zone.yaml"
"""基盤の設定の変更を、適用するパイプライン。"""
INQUIRY = "inquiry"
PURCHASE = "purchase"
_KINDS = {kind.key: kind for kind in KINDS}

# 申請の状態。
CHECKING = "checking"
"""PR の検査が動いている。"""
CHECK_FAILED = "check_failed"
"""PR の検査が失敗した。承認できない。"""
WAITING = "waiting"
"""検査に通った。基盤管理者の承認を待っている。"""
APPLYING = "applying"
"""承認された。払い出しのパイプラインが、適用している。"""
READY = "ready"
"""アカウントの申請が、承認された。申請した人が、受け取る（作って、はじめのパスワードを見る）。"""
DONE = "done"
APPLY_FAILED = "apply_failed"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
NOT_SENT = "not_sent"
"""GitHub に出せなかった。出し直す。"""
OPEN = "open"
"""問い合わせ。答えを待っている。"""
ANSWERED = "answered"

APPROVED = "approved"
_ID = re.compile(r"\d{6}-[0-9a-f]{4}")
_PASSED = ("success", "skipped", "neutral")
MERGE_WAITS = (2, 3, 5, 5)
"""マージを断られたときに、やり直すまで待つ秒数。"""
CREATING_FOR = 60
"""アカウントを作っている間（秒）。この間は、もう一度は作らない。"""


class Refused(Exception):
    """いまは受け付けられない。理由（画面に出す文）を持つ。"""


@dataclass(frozen=True)
class Check:
    name: str
    state: str
    """`running`、`passed`、`failed`。"""
    url: str
    reasons: list[Reason] = field(default_factory=list)
    """落ちた理由。失敗した検査だけ。理由を書いていない検査（ログを見る）は空。"""


@dataclass(frozen=True)
class Request:
    id: str
    kind: str
    title: str
    """申請の種類の呼び名。"""
    landing_zone: str
    display_name: str
    """払い出しの表示名。問い合わせでは、件名。"""
    at: str
    who: str
    who_id: str
    reason: str
    state: str
    note: str = ""
    """差し戻しの理由。問い合わせでは、答え。"""
    decided_by: str = ""
    decided_at: str = ""
    url: str = ""
    """GitHub の、PR か、失敗した実行のページ。"""
    changes: list[Change] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    """PR の検査。適用が失敗した申請では、失敗したジョブ（GitHub では、ジョブも検査の 1 つ）。"""
    platform: bool = False
    """基盤の設定を変える申請か（払い出しを対象にしない）。"""
    team: str = ""
    """チームの定義を変える申請の、チームの名前。払い出しの申請では空。"""
    estimate: Estimate | None = None
    """予約の購入の申請の、受け付けたときの概算。出せなかったときは None。"""
    joined: bool | None = None
    """アカウントの作成の申請で、作った人を、チームに入れられたか。まだ作っていなければ None。"""
    stuck: str = ""
    """検査中か適用中のまま、進んでいない理由（`APPROVAL`、`LATE`、`DATABRICKS`）。
    進んでいれば、空。"""
    first_databricks: bool = False
    """会社で初めての Databricks を作る申請か。途中で 1 回だけ、人の設定が要る。
    基盤管理者にだけ、終わるまで出す。"""
    databricks: Setup | None = None
    """その設定に要るもの。待っているあいだと、待ちきれずに止まった後だけ。"""
    prepare: str = ""
    """既存のサブスクリプションを使う払い出しで、承認の前に、その所有者が実行するコマンド。
    基盤管理者にだけ、承認の前の間だけ出す。要らなければ、空。"""
    creates: bool = False
    """サブスクリプションを新しく作る払い出しの申請か。適用に、ふだんより長くかかる。"""
    locks: int | None = None
    """基盤の構成の申請で、適用すると、ログの書き出し先が消せなくなる日数。前からロックする構成か、
    ロックしないなら、None。"""


class Progress(NamedTuple):
    """申請の進み具合。"""

    state: str
    checks: list[Check]
    url: str
    """GitHub の、PR か、実行のページ。"""
    stuck: str = ""
    """進んでいない理由（`APPROVAL`、`LATE`、`DATABRICKS`）。進んでいれば、空。"""


APPROVAL = "approval"
"""適用の実行が、GitHub の環境の承認を待って、止まっている（環境に、承認者を設定してあるとき）。"""
LATE = "late"
"""しばらくたっても、検査や適用が始まらない。"""
DATABRICKS = "databricks"
"""適用が、会社の Databricks の最初の設定を、人がするのを待っている（alzkit.databricks）。"""
_DATABRICKS_AFTER = 3 * 60
"""設定が済んでいれば、1 分もかからない。初めてのときは、先にワークスペースを作る（2 分ほど）。"""
_LATE_AFTER = 15 * 60
"""検査は数分、適用の実行は数秒で始まる。これだけ待って始まらなければ、待っても始まらない。"""

Pricing = Callable[[str, list[Mapping[str, Any]]], Estimate]
"""払い出しの名前と、新しく買う予約から、概算を出す関数（prices.py の `estimate`）。"""

_CLOSED = "closed"
_EXISTS = "exists"


def _targets() -> dict[str, str]:
    """申請の対象の呼び名（Kind.target から）。"""
    return {
        "landing_zone": t("この払い出し", "this landing zone"),
        "team": t("このチーム", "this team"),
        "platform": t("基盤の設定", "the platform settings"),
    }


def _notes() -> dict[str, str]:
    """ポータルが記録に書く、決まった文（差し戻しの理由など）。

    記録には日本語で書き（`_written`）、見せるときに、見る人の言語にする（`_shown`）。
    """
    return {
        _CLOSED: t(
            "GitHub の側で、PR が閉じられました。", "The pull request was closed on GitHub."
        ),
        _EXISTS: t(
            "このサインインの名前のアカウントが、もうあります。"
            "パスワードを受け取れなかったなら、基盤管理者に問い合わせてください"
            "（Entra 管理センターで、パスワードをリセットする）。",
            "An account with this sign-in name already exists. If you did not receive the "
            "password, ask a platform administrator (they reset it in the Microsoft Entra admin "
            "center).",
        ),
    }


def _written(key: str) -> str:
    """記録に書く、決まった文。基盤の言語（日本語）で書く。"""
    with i18n.using("ja"):
        return _notes()[key]


def _shown(note: str) -> str:
    """記録の差し戻しの理由か答え。ポータルが書いた決まった文は、見る人の言語にする。"""
    with i18n.using("ja"):
        written = {text: key for key, text in _notes().items()}
    return _notes()[written[note]] if note in written else note


class Requests:
    def __init__(
        self,
        github: GitHubApp,
        records: Records,
        forms: Forms,
        portal_url: str,
        *,
        room: Callable[[], Mapping[str, Mapping[str, Any]]] = dict,
        free: Callable[[], Mapping[str, list[str]]] = dict,
        deployed: Callable[[], bool] = lambda: False,
        estimate: Pricing | None = None,
        unknown: Callable[[list[str]], list[str]] = lambda upns: [],
        sign_in_name: Callable[[Principal], str] = lambda who: who.email,
        accounts: Accounts | None = None,
        enroll: Callable[[Principal, str, Person], bool] = lambda who, team, person: False,
        landing_zones: Callable[[], Mapping[str, Mapping[str, Any]]] = dict,
        networks: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None] = (
            lambda name, definition, region: None
        ),
        targets: Targets | None = None,
        remember: float = 10,
        clock: Callable[[], float] = time.time,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._github = github
        self._records = records
        self._forms = forms
        self._portal_url = portal_url
        self._room_of = room
        """リージョンごとの、払い出しに使える空き（addresses.py の `room`）。"""
        self._free_of = free
        """プールの範囲から、その中の空いている範囲（addresses.py の `free`）。"""
        self._deployed = deployed
        """基盤が、いまデプロイされているか。"""
        self._estimate_of = estimate
        self._unknown = unknown
        """サインインの名前のうち、テナントにいない人（teams.py の `unknown`）。"""
        self._sign_in_name = sign_in_name
        """この人の、テナントでのサインインの名前（teams.py の `sign_in_name`）。"""
        self._accounts = accounts
        self._enroll = enroll
        """作った人を、チームに入れる（teams.py の `enroll`）。"""
        self._landing_zones = landing_zones
        """`main` にある払い出しの定義（directory.py の `definitions`）。"""
        self._networks = networks
        """払い出しの VNet の、Azure でのいまの様子（spokes.py の `virtual_network`）。"""
        self._targets = targets
        """申請に書いた相手と対象の、Azure と Entra ID でのいまの様子（targets.py）。"""
        self._clock = clock
        self._pause = pause
        # 進み具合は、GitHub に聞いて決める。何人が見ていても、同じ申請を聞くのは 10 秒に 1 回。
        self._remembered = TtlCache(remember)
        # 終わった検査の、落ちた理由（変わらないので、長く覚える）。
        self._annotations = TtlCache(24 * 60 * 60)

    def forget(self) -> None:
        self._remembered.clear()

    # --- フォーム -----------------------------------------------------------

    def form(self, kind_key: str, target: str = "", who: Principal | None = None) -> dict[str, Any]:
        """申請のフォームのスキーマと、はじめに入れておく値（いまの定義）。

        `target` は、対象の払い出しかチームの名前。新しく作る申請と、基盤の設定では空。
        """
        kind = _kind(kind_key)
        if kind.account:
            self._existing(kind, target)
            self._can_create()
            return {"schema": self._forms.schema(kind), "value": {}}
        current = {} if kind.new else self._existing(kind, target)[0]
        value = self._forms.initial(kind, current)
        if kind.new and kind.team and who:
            # 新しいチームの管理者は、まず、申請する人。
            name = self._sign_in_name(who)
            if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", name):
                value["admins"] = [name]
        schema = self._forms.schema(kind)
        if "networks" in kind.fields:
            # 大きさを選ぶところに、いまの空きを書き添える（FR-PRT-28）。
            regions = schema["properties"]["networks"]["properties"]
            for region, room in self._room().items():
                if region in regions:
                    size = regions[region]["properties"]["size"]
                    size["description"] += t(
                        f" いま払い出せるのは、{_largest(room)}。",
                        f" Available now: {_largest(room)}.",
                    )
            # 払い出した VNet の種別（AI ワークロード用かどうか）は、変えられない。
            # 押せないようにして、いまの種別を書き添える。
            for region, network in (current.get("networks") or {}).items():
                if region in regions:
                    ai = regions[region]["properties"]["ai"]
                    ai["readOnly"] = True
                    ai["description"] += (
                        t(
                            " この VNet は、AI ワークロード用として払い出してあるので、"
                            "ここでは変えられない。",
                            " This VNet is already vended for AI workloads, so this cannot be "
                            "changed here.",
                        )
                        if network.get("ai", False)
                        else t(
                            " この VNet は、普通の VNet として払い出してあるので、"
                            "ここでは変えられない。",
                            " This VNet is already vended as a regular VNet, so this cannot be "
                            "changed here.",
                        )
                    )
                    # 払い出したサブネットは、名前と大きさを変えられない。外すのは、空のときだけ。
                    if network.get("subnets"):
                        subnets = regions[region]["properties"]["subnets"]
                        subnets["x-kept"] = True
                        subnets["description"] += t(
                            " 払い出したサブネットの名前と大きさは、変えられない"
                            "（大きいのが要るときは、サブネットを足す）。外せるのは、中が空のときだけ。",
                            " The name and size of a vended subnet cannot be changed (add a subnet "
                            "if you need a larger one). A subnet can be removed only when it is "
                            "empty.",
                        )
        if kind.key == "team_ai":
            # アプリを書く欄に、このチームのアプリの名前を書き添える。
            names = [item["name"] for item in current.get("applications", [])]
            for part in AI_PARTS:
                schema["properties"]["ai"]["properties"][part]["description"] += (
                    t(
                        f" このチームのアプリの登録: {'、'.join(names)}。",
                        f" App registrations of this team: {', '.join(names)}.",
                    )
                    if names
                    else t(
                        " このチームには、まだアプリの登録がない（申請「アプリの登録」で作れる）。",
                        " This team has no app registrations yet (create one with the request "
                        '"App registration").',
                    )
                )
        if kind.append:
            # 足すだけの申請。いまある項目は、フォームに出さず、見せるだけにする。
            existing = {name: current.get(name, []) for name in kind.fields}
            return {"schema": schema, "value": value, "existing": existing}
        return {"schema": schema, "value": value}

    # --- 出す ---------------------------------------------------------------

    def submit(
        self, who: Principal, kind_key: str, target: str, value: Any, reason: str
    ) -> Request:
        """申請を、記録して、PR にする。`target` は、対象の払い出しかチームの名前。"""
        kind = _kind(kind_key)
        # 直すところは、フォームの分と、理由の分を、まとめて知らせる。
        problems = []
        try:
            value = self._forms.accepted(kind, value)
        except Invalid as invalid:
            problems = invalid.problems
        if not 10 <= len(reason.strip()) <= 2000:
            message = t("10〜2000 文字で書いてください", "Write 10 to 2000 characters")
            problems.append({"location": "/reason", "message": message})
        if problems:
            raise Invalid(problems)
        if kind.account:
            return self._ask_for_account(who, kind, target, value, reason.strip())

        if kind.new:
            name = value.pop("name")
            current: dict[str, Any] | None = None
            sha = None
            if self._current(kind, name)[0] is not None:
                message = t(
                    f"同じ名前の{'チーム' if kind.team else '払い出し'}が、すでにあります",
                    f"A {'team' if kind.team else 'landing zone'} with the same name "
                    "already exists",
                )
                raise Invalid([{"location": "/name", "message": message}])
        else:
            # 基盤の設定は、ファイルが 1 つ。対象の名前は、ない。
            name = "" if kind.platform else target
            current, sha = self._existing(kind, name)
        if any(
            _subject(row) == (kind.target, name)
            and not row.get("Decision")
            # 適用まで済んだ記録は、進行中ではない（マージ済みなのに、決定が空で残った古い記録）。
            and row.get("Result") != DONE
            for row in self._records.rows(REQUEST)
        ):
            target_name = _targets()[kind.target]
            raise Refused(
                t(
                    f"{target_name}には、進行中の申請があります。終わってから、出してください。",
                    f"There is already a request in progress for {target_name}. "
                    "Submit after it is finished.",
                )
            )

        definition = self._forms.merged(kind, current or {}, value)
        if definition == current:
            message = t(
                "いまの内容と、変わるところがありません", "Nothing changes from the current content"
            )
            raise Invalid([{"location": "", "message": message}])
        # アプリの登録を消す申請は、ほかの検査（払い出しの使う人が、そのアプリを指しているなど）
        # より先に断る。申請では、どう直しても通らないので、その理由だけを知らせる。
        problems = _retired(kind, current) or (
            _removed_applications(kind, current, definition)
            + _fixed_networks(current, definition)
            + _fixed_services(current, definition)
        )
        if not problems:
            problems = self._forms.problems(kind, name, definition, current)
        if not problems:
            # Azure のいまの様子と合うかは、形が正しいと分かってから、確かめる。
            problems = (
                self._no_room(current, definition)
                + self._taken(current, definition)
                + self._in_use(current, definition)
                + self._strangers(current, definition)
                + self._zones_requested(kind, name, current, definition)
                + self._subnets(name, current, definition)
                + self._contended(kind, name, current, definition)
                + self._grantees(name, current, definition)
                + self._exemption_targets(name, current, definition)
                + self._platform_targets(kind, current, definition)
            )
        buying = kind.key == PURCHASE
        estimate = None if problems or not buying else self._estimate(name, current, definition)
        if estimate:
            problems = _unpriced(estimate)
        if problems:
            raise Invalid(problems)

        row = self._record(who, kind.key, name, reason.strip(), current, definition, estimate)
        number = row["RowKey"]
        try:
            pull = self._send(number, kind, name, definition, sha, estimate)
        except GitHubError:
            # 記録は残す（出せなかったことが、一覧でわかる）。次の申請は、止めない。
            self._records.merge(REQUEST, number, {"Decision": NOT_SENT})
            self._tidy(number, close=False)
            raise
        self._records.merge(REQUEST, number, {"Pull": pull})
        return self._describe({**row, "Pull": pull}, detail=True)

    def estimate(self, landing_zone: str, value: Any) -> Estimate:
        """出す前の、予約の購入の申請の概算。Azure に聞けなければ ArmError か httpx.HTTPError。"""
        value = self._forms.accepted(_KINDS[PURCHASE], value)
        if not value.get("purchases"):
            message = t(
                "買う予約を、1 つ以上、入れてください", "Enter at least one reservation to buy"
            )
            raise Invalid([{"location": "/purchases", "message": message}])
        if self._estimate_of is None:
            raise Refused(
                t(
                    "この基盤では、概算を出せません。",
                    "Estimates are not available on this platform.",
                )
            )
        return self._estimate_of(landing_zone, value["purchases"])

    def _estimate(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> Estimate | None:
        """新しく買う予約の概算。

        買わないか、Azure に聞けなければ None（承認の前の検査が確かめる）。
        """
        bought = {item["name"] for item in (current or {}).get("purchases", [])}
        new = [item for item in definition.get("purchases", []) if item["name"] not in bought]
        if not new or self._estimate_of is None:
            return None
        try:
            return self._estimate_of(name, new)
        except (ArmError, httpx.HTTPError) as error:
            log.warning("予約の概算を出せませんでした: %s", error)
            return None

    def _room(self) -> Mapping[str, Mapping[str, Any]]:
        """リージョンごとの空き。読めなければ、分からないものとして進める（パイプラインが確かめる）。"""
        try:
            return self._room_of()
        except ArmError as error:
            log.warning("アドレスの空きを読めませんでした: %s", error)
            return {}

    def _no_room(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく払い出す VNet と、広げる VNet のうち、いまの空きに入らないもの。

        広げる分は、Azure が同じ場所で広げるか、元の大きさにそろった範囲を足す（実環境で確認）。
        空きの合計が足りて、元の大きさの空きが 1 つはあることを確かめる。
        """
        before = (current or {}).get("networks", {})
        wanted = {
            region: network
            for region, network in definition.get("networks", {}).items()
            if region not in before or network["size"] < before[region]["size"]
        }
        room = self._room() if wanted else {}
        problems = []
        for region, network in wanted.items():
            if region not in room:
                continue
            free = room[region]
            if region not in before:
                if free["largest"] is None or network["size"] < free["largest"]:
                    message = t(
                        f"空きが足りません。いま払い出せるのは、{_largest(free)}",
                        f"Not enough free space. Available now: {_largest(free)}",
                    )
                    problems.append({"location": f"/networks/{region}/size", "message": message})
                continue
            old = before[region]["size"]
            extra = 2 ** (32 - network["size"]) - 2 ** (32 - old)
            if free["largest"] is None or old < free["largest"] or free["available"] < extra:
                message = t(
                    f"広げる分の空きが足りません。足すアドレスは {extra:,} 個で、"
                    f"/{old} 以上の空きが要ります。いま払い出せるのは、{_largest(free)}",
                    f"Not enough free space to expand. {extra:,} more addresses are needed, in "
                    f"free space of /{old} or larger. Available now: {_largest(free)}",
                )
                problems.append({"location": f"/networks/{region}/size", "message": message})
        return problems

    def _taken(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく予約する範囲のうち、もう使われているもの（VNet か、ほかの予約に割り当て済み）。"""
        before = {item["name"]: item["prefix"] for item in (current or {}).get("reservations", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("reservations", []))
            if before.get(item["name"]) != item["prefix"]
        ]
        if not wanted:
            return []
        try:
            free = self._free_of()
        except ArmError as error:
            log.warning("アドレスの空きを読めませんでした: %s", error)
            return []
        spaces = {name: region["address_space"] for name, region in definition["regions"].items()}
        problems = []
        for index, item in wanted:
            found = naming.reservation_pool(item["prefix"], spaces)
            assert found is not None  # 設定の検証が、先に確かめている。
            pool = str(naming.pool_prefixes(spaces[found[0]])[found[1]])
            if pool not in free:
                # プールが、まだない（ネットワークをデプロイしていない）。パイプラインが確かめる。
                continue
            network = ipaddress.ip_network(item["prefix"])
            if not any(network.subnet_of(ipaddress.ip_network(prefix)) for prefix in free[pool]):
                message = t(
                    "この範囲は、もう使われています。"
                    "空いている範囲は、「IP アドレス」で確かめられます",
                    'This range is already in use. Free ranges are shown in "IP addresses"',
                )
                problems.append({"location": f"/reservations/{index}/prefix", "message": message})
        return problems

    def _contended(
        self,
        kind: Kind,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """ほかの払い出しの、進行中の申請と取り合うもの（同じサブスクリプション、アドレスの空き）。

        進行中の申請（承認を待っているものと、承認されて適用を待っているもの）は、まだ Azure に
        何も作っていない。1 件ずつなら入っても、合わせると入らないことがある。ほかの申請が
        使う分を先に取ったものとして、この申請が入るかを確かめる。
        """
        if kind.target != "landing_zone":
            return []
        others = self._pending(name)
        if not others:
            return []
        problems = []
        subscription = definition.get("subscription_id")
        if kind.new and subscription:
            for row in others:
                after = json.loads(row["After"]) or {}
                if not json.loads(row["Before"]) and after.get("subscription_id") == subscription:
                    message = t(
                        f"このサブスクリプションは、進行中の申請 {row['RowKey']}"
                        f"（{row['LandingZone']}）が使います。別のサブスクリプションにしてください",
                        f"This subscription is used by the request {row['RowKey']} in progress "
                        f"({row['LandingZone']}). Choose another subscription",
                    )
                    problems.append({"location": "/subscription_id", "message": message})
        mine = _demands(current, definition)
        room = self._room() if mine else {}
        for region, sizes in mine.items():
            if region not in room or "free" not in room[region]:
                continue
            free = [ipaddress.ip_network(prefix) for prefix in room[region]["free"]]
            numbers = []
            for row in others:
                theirs = _demands(json.loads(row["Before"]), json.loads(row["After"])).get(region)
                if not theirs:
                    continue
                numbers.append(row["RowKey"])
                # 入らない分は、その申請の適用が失敗する。取れるだけ取ったものとする。
                for size in sorted(theirs):
                    left = spokes.take(free, [size])
                    if left is not None:
                        free = left
            if numbers and not spokes.fits(free, sizes):
                message = t(
                    f"ほかの進行中の申請（{'、'.join(numbers)}）と合わせると、{region} の"
                    "空きが足りません。先の申請が終わってから、出し直してください",
                    f"Together with other requests in progress ({', '.join(numbers)}), there is "
                    f"not enough free space in {region}. Submit again after those requests finish",
                )
                problems.append({"location": f"/networks/{region}/size", "message": message})
        return problems

    def _pending(self, name: str) -> list[dict[str, Any]]:
        """ほかの払い出しへの、進行中の申請。出した順。

        承認されたものは、適用が終わったか（ポータルの記録か GitHub）で見分ける。分からなければ、
        進行中として数える（空きを、多めに見積もる）。
        """
        rows = []
        for row in self._records.rows(REQUEST):
            kind = _KINDS.get(row["Kind"])
            if (
                kind is None
                or kind.target != "landing_zone"
                or kind.account
                or row.get("LandingZone") == name
                or not self._unfinished(row)
            ):
                continue
            rows.append(row)
        return sorted(rows, key=lambda row: row.get("At", ""))

    def _unfinished(self, row: dict[str, Any]) -> bool:
        """申請が、まだ進んでいるか。承認されたものは、適用が終わったか（ポータルの記録か GitHub）
        で見分ける。分からなければ、進行中として数える。"""
        if not _open(row):
            return False
        if row.get("Decision") == APPROVED and row.get("Pull"):
            try:
                return self._progress(row)[0] not in (DONE, APPLY_FAILED, REJECTED)
            except GitHubError as error:
                log.warning("申請 %s の進み具合を読めませんでした: %s", row["RowKey"], error)
        return True

    def _subnets(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """消すサブネットのうち、Azure で使われているもの。足すサブネットのうち、Azure に
        同じ名前のものがあるものと、VNet の空きに入らないもの。

        消すのは、中が空のときだけ受け付ける。読めなければ、確かめられないので、断る。足す分は、
        読めなければ、分からないものとして進める（パイプラインが確かめる）。VNet を同じ申請で
        広げるときは、空きが増えるので、足す分は確かめない（設定の検証が、定義の上で確かめる）。
        """
        before = (current or {}).get("networks", {})
        problems = []
        for region, network in definition.get("networks", {}).items():
            if region not in before:
                continue
            had = {item["name"]: item["size"] for item in before[region].get("subnets", [])}
            wanted = {item["name"]: item["size"] for item in network.get("subnets", [])}
            gone = [subnet for subnet in had if subnet not in wanted]
            new = [subnet for subnet in wanted if subnet not in had]
            added = [wanted[subnet] for subnet in new]
            grows = network["size"] < before[region]["size"]
            if not gone and (not added or grows):
                continue
            location = f"/networks/{region}/subnets"
            try:
                found = self._networks(name, current or {}, region)
            except ArmError as error:
                log.warning("VNet を読めませんでした: %s", error)
                if gone:
                    message = t(
                        "いま、Azure の VNet を読めないので、消すサブネットが空かを"
                        "確かめられません。少し待ってから、出し直してください",
                        "The VNet in Azure cannot be read now, so it cannot be checked that the "
                        "subnets to remove are empty. Wait a little and submit again",
                    )
                    problems.append({"location": location, "message": message})
                continue
            if found is None:
                # まだ VNet がない（適用の前、基盤がないとき）。消すものも、場所を取るものもない。
                continue
            for subnet in gone:
                using = spokes.in_use(found, subnet)
                if using:
                    message = t(
                        f"サブネット {subnet} は、使われているので消せません（{using}）。"
                        "中のリソースを消すか移してから、出し直してください",
                        f"The subnet {subnet} is in use, so it cannot be removed ({using}). "
                        "Delete or move the resources in it, then submit again",
                    )
                    problems.append({"location": location, "message": message})
            # 利用者が Azure で作ったサブネットと同じ名前で足すと、適用が、そのサブネットを
            # 書き換えに行く。
            names = {item["name"].lower() for item in found["properties"].get("subnets", [])}
            for subnet in new:
                if subnet.lower() in names:
                    message = t(
                        f"サブネット {subnet} は、Azure の VNet に、もうあります"
                        "（利用者が作ったもの）。別の名前にしてください",
                        f"The subnet {subnet} already exists in the VNet in Azure "
                        "(made by a user). Choose another name",
                    )
                    problems.append({"location": location, "message": message})
            if added and not grows:
                free = spokes.free_space(found)
                if not spokes.fits(free, added):
                    room = spokes.largest(free)
                    left = (
                        t(f"いちばん大きい空きは /{room}", f"the largest free range is /{room}")
                        if room is not None
                        else t("空きはありません", "there is no free space")
                    )
                    sizes = "、".join(f"/{size}" for size in sorted(added))
                    message = t(
                        f"足すサブネット（{sizes}）が、VNet の空きに入りません（{left}。"
                        "利用者が作ったサブネットも、空きを使っています）。"
                        "サブネットを小さくするか、VNet を広げてください",
                        f"The subnets to add ({sizes.replace('、', ', ')}) do not fit in the "
                        f"free space of the VNet ({left}; subnets that users made also use the "
                        "space). Make the subnets smaller, or make the VNet larger",
                    )
                    problems.append({"location": location, "message": message})
        return problems

    def _strangers(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく書いたチームの管理者のうち、テナントにいない人。いれば、plan が失敗する。"""
        before = set((current or {}).get("admins", []))
        wanted = [upn for upn in definition.get("admins", []) if upn not in before]
        unknown = set(self._unknown(wanted)) if wanted else set()
        return [
            {
                "location": f"/admins/{index}",
                "message": t(
                    "このサインインの名前の人は、テナントにいません",
                    "No one with this sign-in name is in the tenant",
                ),
            }
            for index, upn in enumerate(definition.get("admins", []))
            if upn in unknown
        ]

    def _zones_requested(
        self,
        kind: Kind,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """新しく作るカスタムの Private DNS ゾーンのうち、ほかの払い出しのゾーンと重なるもの。

        ほかの払い出しの、`main` にある定義と、進行中の申請を見る。配布物の設定との重なりは、
        設定の検証（alzkit.validate）が確かめている。配布物は、`main` より遅れることがある。
        """
        before = list((current or {}).get("private_dns_zones", []))
        zones = list(definition.get("private_dns_zones", []))
        if all(zone in before for zone in zones):
            return []
        # ゾーンの名前から、(持ち主, 進行中の申請か)。
        taken: dict[str, tuple[str, bool]] = {}
        for owner, found in self._landing_zones().items():
            if owner != name and not found.get("removed"):
                for zone in found.get("private_dns_zones", []):
                    taken[zone] = (owner, False)
        for row in self._records.rows(REQUEST):
            kind_of = _KINDS.get(row["Kind"])
            if (
                kind_of is None
                or kind_of.target != "landing_zone"
                or row["LandingZone"] == name
                # 適用に失敗した申請は、名前を押さえない（main に入った分は、上で数えている）。
                or not self._unfinished(row)
            ):
                continue
            was = set((json.loads(row["Before"]) or {}).get("private_dns_zones", []))
            for zone in (json.loads(row["After"]) or {}).get("private_dns_zones", []):
                if zone not in was:
                    taken.setdefault(zone, (row["LandingZone"], True))
        # 足すだけの申請では、位置は、フォームの中の位置（足す分だけの並び）。
        offset = len(before) if kind.append else 0
        problems = []
        for index, zone in enumerate(zones):
            clash = next((other for other in taken if dns.overlaps(zone, other)), None)
            if zone in before or clash is None:
                continue
            owner, asked = taken[clash]
            if asked:
                message = t(
                    f"{owner} の進行中の申請のゾーン {clash} と重なります",
                    f"Overlaps the zone {clash} in a request in progress for {owner}",
                )
            elif clash == zone:
                message = t(
                    f"{owner} に同じ名前のゾーンがあります",
                    f"{owner} already has a zone with the same name",
                )
            else:
                message = t(
                    f"{owner} のゾーン {clash} と重なります"
                    "（一方が他方の下にある名前は作れません）",
                    f"Overlaps the zone {clash} of {owner} (one zone name cannot be under the "
                    "other)",
                )
            problems.append(
                {"location": f"/private_dns_zones/{index - offset}", "message": message}
            )
        return problems

    def _in_use(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """デプロイ済みのリージョンのうち、短縮名かアドレス空間を変えようとしているものと、
        外すもの。

        ハブの名前と、払い出したアドレスが、これで決まっている。変えるのは、基盤を削除してから。
        外すのも、基盤を削除してから（ネットワークの管理の構成を消す順番を、1 回の apply
        では守れない。plan の検査も断る。DES-005 の 5 章）。リージョンを足すのは、
        デプロイ済みでもできる。
        """
        before = (current or {}).get("regions", {})
        after = definition.get("regions", {})
        changed = [
            name
            for name, region in before.items()
            if name in after
            and any(after[name][key] != region[key] for key in ("short_name", "address_space"))
        ]
        removed = [name for name in before if name not in after]
        if not (changed or removed) or not self._deployed():
            return []
        message = t(
            "デプロイ済みのリージョンの、短縮名とアドレス空間は、変えられません。"
            "変えるには、先に、基盤を削除してください",
            "The short name and address space of a deployed region cannot be changed. "
            "To change them, destroy the platform first",
        )
        gone = t(
            "デプロイ済みの基盤からは、リージョン {names} を外せません。外すには、先に、"
            "基盤を削除してください（リージョンを足すのは、デプロイ済みでもできます）",
            "Region {names} cannot be removed from the deployed platform. To remove it, destroy "
            "the platform first (regions can be added while the platform is deployed)",
        )
        return [
            *({"location": "/regions", "message": gone.format(names=name)} for name in removed),
            *({"location": f"/regions/{name}", "message": message} for name in changed),
        ]

    # --- 相手と対象が、Azure と Entra ID にあるか（targets.py） ------------

    def _grantees(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """使う人のうち、新しく書いたもの。オブジェクト ID の相手が Entra ID にいて、書いた種類と
        合うか。サブスクリプションに、定義の外で付けた同じロールがないか（あると、Azure は同じ
        割り当てを 2 つ作れず、適用が落ちる）。"""
        if self._targets is None:
            return []
        before = {_grant(item) for item in (current or {}).get("access", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("access", []))
            if _grant(item) not in before
        ]
        if not wanted:
            return []
        problems = []
        ids = [item["principal_id"] for _, item in wanted if item.get("principal_id")]
        kinds = self._targets.kinds(ids) if ids else {}
        if kinds is None:
            log.warning("使う人の相手を、Entra ID から読めませんでした")
        for index, item in wanted:
            if not item.get("principal_id") or kinds is None:
                continue
            found = kinds.get(item["principal_id"].lower())
            if not found:
                problems.append(
                    {
                        "location": f"/access/{index}/principal_id",
                        "message": t(
                            "このオブジェクト ID は、Entra ID にありません"
                            "（消えた人やグループ、写し間違い）",
                            "This object ID is not in Entra ID (a deleted user or group, "
                            "or a copying mistake)",
                        ),
                    }
                )
            elif item.get("principal_type") and item["principal_type"] != found:
                problems.append(
                    {
                        "location": f"/access/{index}/principal_type",
                        "message": t(
                            f"このオブジェクト ID は、{_principal_kinds()[found]}です",
                            f"This object ID is a {_principal_kinds()[found]}",
                        ),
                    }
                )
        return problems + self._granted_elsewhere(name, current, definition, wanted)

    def _granted_elsewhere(
        self,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
        wanted: list[tuple[int, Mapping[str, Any]]],
    ) -> list[dict[str, str]]:
        assert self._targets is not None
        subscription = self._targets.subscription(name, definition)
        if not subscription:
            return []
        # 払い出しのスタックが作った割り当て（いまの定義と、この申請の定義から決まる名前）は、除く。
        ours = {
            access.assignment_name(name, item)
            for source in (current or {}, definition)
            for item in source.get("access", [])
        }
        try:
            granted = [
                row for row in self._targets.granted(subscription) if row["name"] not in ours
            ]
        except ArmError as error:
            log.warning("サブスクリプションのロールの割り当てを読めませんでした: %s", error)
            return []
        problems = []
        for index, item in wanted:
            try:
                principal = self._principal_of(item)
            except GraphError as error:
                log.warning("使う人の相手を、Entra ID から読めませんでした: %s", error)
                continue
            role = _ROLE_IDS[item["role"]]
            if any(row["principal_id"] == principal and row["role_id"] == role for row in granted):
                problems.append(
                    {
                        "location": f"/access/{index}",
                        "message": t(
                            "この相手には、このサブスクリプションで、同じロールがもう付いています"
                            "（払い出しの定義の外で付けたもの）。先に、その割り当てを外してください"
                            "（「権限の台帳」で確かめられます）",
                            "This principal already has the same role on this subscription "
                            "(assigned outside the landing zone definition). Remove that "
                            'assignment first (shown in "Access ledger")',
                        ),
                    }
                )
        return problems

    def _principal_of(self, item: Mapping[str, Any]) -> str:
        """使う人の相手のオブジェクト ID（小文字）。チームとアプリがまだないときは空文字。"""
        assert self._targets is not None
        if item.get("team"):
            return self._targets.team_principal(item["team"])
        if item.get("application"):
            return self._targets.application_principal(item["application"])
        return str(item["principal_id"]).lower()

    def _exemption_targets(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """適用除外のうち、新しく書いたものと変えたもの。期限が過ぎていないか、MCSB のポリシーが
        MCSB にあるか。基盤があるときは、対象の割り当てと、その中のポリシー、範囲のリソース
        グループとリソースがあるか（ないと、plan か適用が落ちる。基盤がないあいだは、適用除外を
        作らない）。"""
        before = {item["name"]: item for item in (current or {}).get("exemptions", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("exemptions", []))
            if before.get(item["name"]) != item
        ]
        if not wanted:
            return []
        today = datetime.fromtimestamp(self._clock(), UTC).date().isoformat()
        problems = [
            {
                "location": f"/exemptions/{index}/expires",
                "message": t(
                    "過ぎた日付です。今日（協定世界時）より後の日付にするか、書かないでください",
                    "This date has passed. Write a date after today (UTC), or leave it out",
                ),
            }
            for index, item in wanted
            if item.get("expires") and item["expires"] < today
        ]
        problems += self._outside_benchmark(
            [(f"/exemptions/{index}/mcsb", item.get("mcsb", [])) for index, item in wanted]
        )
        if self._targets is None or not self._deployed():
            return problems
        subscription = self._targets.subscription(name, definition)
        for index, item in wanted:
            pointer = f"/exemptions/{index}"
            try:
                problems += self._exempted_assignment(pointer, item)
                problems += self._exempted_scope(pointer, item, subscription)
            except ArmError as error:
                log.warning("適用除外の対象を読めませんでした: %s", error)
        return problems

    def _exempted_assignment(self, pointer: str, item: Mapping[str, Any]) -> list[dict[str, str]]:
        assert self._targets is not None
        if "assignment" not in item:
            return []
        found = self._targets.assignment(item["assignment"])
        if found is None:
            return [{"location": f"{pointer}/assignment", "message": _no_assignment()}]
        if not item.get("policies"):
            return []
        references = self._targets.references(found)
        if references is None:
            message = t(
                "この割り当ては、ポリシー 1 つだけです。対象のポリシーは書かないでください"
                "（割り当ての全体を除外します）",
                "This assignment has only one policy. Leave the policies out "
                "(the whole assignment is exempted)",
            )
            return [{"location": f"{pointer}/policies", "message": message}]
        return [
            {
                "location": f"{pointer}/policies/{index}",
                "message": t(
                    "この割り当てのイニシアティブに、この参照 ID のポリシーはありません",
                    "The initiative of this assignment has no policy with this reference ID",
                ),
            }
            for index, reference in enumerate(item["policies"])
            if reference not in references
        ]

    def _exempted_scope(
        self, pointer: str, item: Mapping[str, Any], subscription: str
    ) -> list[dict[str, str]]:
        assert self._targets is not None
        group = item.get("resource_group")
        if not group:
            return []
        if not subscription:
            message = t(
                "サブスクリプションが、まだありません。払い出しが終わってから、リソースグループを"
                "作って、申請してください",
                "The subscription does not exist yet. After the landing zone is vended, create "
                "the resource group, then submit",
            )
            return [{"location": f"{pointer}/resource_group", "message": message}]
        if not self._targets.resource_group(subscription, group):
            message = t(
                "このリソースグループは、サブスクリプションにありません。先に作ってください",
                "This resource group is not in the subscription. Create it first",
            )
            return [{"location": f"{pointer}/resource_group", "message": message}]
        if item.get("resource") and not self._targets.resource(
            subscription, group, item["resource"]
        ):
            message = t(
                "このリソースは、リソースグループにありません。先に作ってください",
                "This resource is not in the resource group. Create it first",
            )
            return [{"location": f"{pointer}/resource", "message": message}]
        return []

    def _outside_benchmark(self, wanted: list[tuple[str, list[str]]]) -> list[dict[str, str]]:
        """MCSB のポリシー（定義の名前の GUID）のうち、MCSB のどの版にもないもの。"""
        if self._targets is None or not any(guids for _, guids in wanted):
            return []
        try:
            benchmark = self._targets.benchmark()
        except ArmError as error:
            log.warning("MCSB のイニシアティブを読めませんでした: %s", error)
            return []
        if not benchmark:
            return []
        return [
            {
                "location": f"{pointer}/{index}",
                "message": t(
                    "MCSB（v1、v2）にないポリシーです。推奨事項の画面の、ポリシーの定義の名前を"
                    "写してください",
                    "This policy is not in MCSB (v1, v2). Copy the policy definition name shown "
                    "on the recommendations page",
                ),
            }
            for pointer, guids in wanted
            for index, guid in enumerate(guids)
            if guid.lower() not in benchmark
        ]

    def _platform_targets(
        self, kind: Kind, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """基盤の設定のうち、Azure のいまの様子と合わないもの。

        - 基盤全体の MCSB の除外（benchmark）: ポリシーが MCSB にあるか
        - 定期通知の重要なポリシー（settings）: 割り当てが基盤にあるか（基盤があるとき）
        - 部品の切り替え（toggles）: デプロイ済みの Azure Bastion の SKU を下げていないか
        """
        if kind.key == "benchmark":
            before = {
                item["name"]: item for item in (current or {}).get("benchmark_exemptions", [])
            }
            return self._outside_benchmark(
                [
                    (f"/benchmark_exemptions/{index}/policies", item["policies"])
                    for index, item in enumerate(definition.get("benchmark_exemptions", []))
                    if before.get(item["name"]) != item
                ]
            )
        if kind.key == "settings":
            return self._notified(current, definition)
        if kind.key == "toggles":
            return self._bastion_downgraded(current, definition)
        return []

    def _notified(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """定期通知の重要なポリシーのうち、新しく書いた割り当てが、基盤にあるか。"""
        if self._targets is None or not self._deployed():
            return []
        before = set((current or {}).get("notifications", {}).get("policies", []))
        problems = []
        for index, reference in enumerate(definition.get("notifications", {}).get("policies", [])):
            if reference in before:
                continue
            try:
                found = self._targets.assignment(reference)
            except ArmError as error:
                log.warning("ポリシーの割り当てを読めませんでした: %s", error)
                continue
            if found is None:
                problems.append(
                    {"location": f"/notifications/policies/{index}", "message": _no_assignment()}
                )
        return problems

    def _bastion_downgraded(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """デプロイ済みの Azure Bastion の SKU を下げる変更。Azure が受け付けず、適用が落ちる。"""
        if not current or not self._deployed():
            return []
        before = self._forms.effective(current)
        after = self._forms.effective(definition)
        if not (before["bastion"] and after["bastion"]):
            return []
        if _BASTION_SKUS.index(after["bastion_sku"]) >= _BASTION_SKUS.index(before["bastion_sku"]):
            return []
        message = t(
            f"デプロイ済みの Azure Bastion の SKU は、下げられません（いまは "
            f"{before['bastion_sku']}。Azure の制約）。下げるには、bastion を無効にして"
            "適用してから、有効にして SKU を選んでください",
            f"The SKU of the deployed Azure Bastion cannot be lowered (it is "
            f"{before['bastion_sku']} now; an Azure limitation). To lower it, disable bastion "
            "and apply, then enable it and choose the SKU",
        )
        return [{"location": "/toggles/bastion_sku", "message": message}]

    def ask(self, who: Principal, subject: str, body: str) -> Request:
        """問い合わせ。PR にしない。"""
        problems = []
        if not 3 <= len(subject.strip()) <= 100:
            message = t("3〜100 文字で書いてください", "Write 3 to 100 characters")
            problems.append({"location": "/subject", "message": message})
        if not 10 <= len(body.strip()) <= 2000:
            message = t("10〜2000 文字で書いてください", "Write 10 to 2000 characters")
            problems.append({"location": "/body", "message": message})
        if problems:
            raise Invalid(problems)
        row = self._record(who, INQUIRY, "", body.strip(), None, None, subject=subject.strip())
        return self._describe(row, detail=True)

    def _ask_for_account(
        self, who: Principal, kind: Kind, team: str, value: dict[str, Any], reason: str
    ) -> Request:
        """アカウントの作成。記録だけに置く。"""
        self._existing(kind, team)
        accounts = self._can_create()
        upn = f"{value['name']}@{self._forms.domain}"
        if accounts.taken(upn):
            message = t(
                "このサインインの名前は、もう使われています", "This sign-in name is already in use"
            )
            raise Invalid([{"location": "/name", "message": message}])
        if any(
            _subject(row) == ("account", upn) and _open(row) for row in self._records.rows(REQUEST)
        ):
            raise Refused(
                t(
                    "同じ人の申請が、進んでいます。終わってから、出してください。",
                    "A request for the same person is in progress. Submit after it is finished.",
                )
            )
        after = {"display_name": value["display_name"], "upn": upn}
        row = self._record(who, kind.key, team, reason, None, after)
        return self._describe(row, detail=True)

    def _can_create(self) -> Accounts:
        if self._accounts is None:
            raise Refused(
                t(
                    "この基盤では、アカウントの作成の申請を受け付けていません。",
                    "This platform does not accept account creation requests.",
                )
            )
        if not self._forms.domain:
            raise Refused(
                t(
                    "アカウントのドメインが決まっていないので、アカウントの作成の申請は出せません。"
                    "基盤管理者が、基盤の設定（config/platform.yaml）に user_domain を書きます。",
                    "Account creation requests cannot be submitted because the account domain is "
                    "not set. A platform administrator writes user_domain in config/platform.yaml.",
                )
            )
        return self._accounts

    def _record(
        self,
        who: Principal,
        kind: str,
        name: str,
        reason: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        estimate: Estimate | None = None,
        subject: str = "",
    ) -> dict[str, Any]:
        now = datetime.fromtimestamp(self._clock(), UTC)
        row = {
            "At": now.isoformat(timespec="seconds"),
            "Who": who.name,
            "WhoId": who.object_id,
            "Kind": kind,
            "LandingZone": "" if kind != INQUIRY and _KINDS[kind].team else name,
            "Team": name if kind != INQUIRY and _KINDS[kind].team else "",
            "Subject": subject,
            "Reason": reason,
            "Before": json.dumps(before, ensure_ascii=False),
            "After": json.dumps(after, ensure_ascii=False),
            "Pull": 0,
            "Decision": "",
            **({"Estimate": json.dumps(asdict(estimate), ensure_ascii=False)} if estimate else {}),
        }
        # 番号は、日付と、当てずっぽうの 4 文字。重なったら、振り直す。
        for _ in range(5):
            key = f"{now:%y%m%d}-{secrets.token_hex(2)}"
            if self._records.add(REQUEST, key, row):
                return {**row, "RowKey": key}
        raise Refused(
            t(
                "申請の番号を決められませんでした。もう一度、出してください。",
                "Could not assign a request number. Submit the request again.",
            )
        )

    def _send(
        self,
        number: str,
        kind: Kind,
        name: str,
        definition: dict[str, Any],
        sha: str | None,
        estimate: Estimate | None,
    ) -> int:
        """ブランチ、コミット、PR を作る。PR の番号を返す。

        PR の題と本文、コミットメッセージは、リポジトリの言語（日本語）で書く（ADR-0048）。
        """
        with i18n.using("ja"):
            return self._open_pull(number, kind, name, definition, sha, estimate)

    def _open_pull(
        self,
        number: str,
        kind: Kind,
        name: str,
        definition: dict[str, Any],
        sha: str | None,
        estimate: Estimate | None,
    ) -> int:
        branch = _branch(number)
        base = self._github.request("GET", "/git/ref/heads/main")["object"]["sha"]
        self._github.request("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": base})
        title = f"申請 {number}: {kind.title}" + (f"（{name}）" if name else "")
        content = base64.b64encode(self._forms.render(kind, definition).encode()).decode()
        self._github.request(
            "PUT",
            f"/contents/{forms.path(kind, name)}",
            # 版（sha）は、いまあるファイルを書き換えるときだけ要る。
            json={"message": title, "content": content, "branch": branch}
            | ({"sha": sha} if sha else {}),
        )
        body = (
            f"ポータルの申請 `{number}` です。\n\n"
            f"- 種類: {kind.title}\n"
            f"- 対象: `{forms.path(kind, name)}`\n"
            + (_estimate_lines(estimate) if kind.key == PURCHASE else "")
            + "\n申請者と理由は、ポータルの記録にあります（リポジトリには出しません）。\n"
            f"承認と差し戻しは、ポータルで行います: {self._portal_url}/requests/{number}\n"
        )
        pull = self._github.request(
            "POST", "/pulls", json={"title": title, "head": branch, "base": "main", "body": body}
        )
        return int(pull["number"])

    # --- 読む ---------------------------------------------------------------

    def all(self, who: Principal) -> list[Request]:
        """この人が見られる申請。新しい順。基盤管理者は、全員の分。"""
        rows = [
            row for row in self._records.rows(REQUEST) if who.admin or row["WhoId"] == who.object_id
        ]
        rows.sort(key=lambda row: row["At"], reverse=True)
        return [self._describe(row) for row in rows]

    def approved(self, who: Principal) -> dict[str, list[dict[str, Any]]]:
        """払い出しごとの、承認された申請。承認の古い順。台帳の、変更の履歴に使う（FR-PRT-30）。

        出すのは、番号、種類、承認した日だけ。理由と、出した人は出さない。申請の画面を開けるのは、
        基盤管理者と、出した人だけなので、開けるかを `mine` で知らせる。
        """
        found: dict[str, list[dict[str, Any]]] = {}
        rows = sorted(self._records.rows(REQUEST), key=lambda row: row.get("DecidedAt", ""))
        for row in rows:
            kind = _KINDS.get(row["Kind"])
            if kind is None or kind.target != "landing_zone" or row.get("Decision") != APPROVED:
                continue
            found.setdefault(row["LandingZone"], []).append(
                {
                    "id": row["RowKey"],
                    "title": kind.title,
                    "at": row.get("DecidedAt", ""),
                    "mine": who.admin or row["WhoId"] == who.object_id,
                }
            )
        return found

    def get(self, who: Principal, number: str) -> Request | None:
        """申請 1 件。この人が見られないものは、ないのと同じ。"""
        row = self._row(number)
        if row is None or not (who.admin or row["WhoId"] == who.object_id):
            return None
        found = self._describe(row, detail=True)
        if not who.admin:
            return found
        first = self._first_databricks(row) and found.state in (
            CHECKING,
            WAITING,
            APPLYING,
            APPLY_FAILED,
        )
        return replace(
            found,
            prepare=self._preparation(row, found.state),
            first_databricks=first,
            databricks=self._databricks_setup(row) if found.stuck == DATABRICKS else None,
        )

    def _first_databricks(self, row: Mapping[str, Any]) -> bool:
        """会社で初めての Databricks を作る申請か。"""
        return self._with_databricks(row) and not self._used("databricks", row["LandingZone"])

    @staticmethod
    def _with_databricks(row: Mapping[str, Any]) -> bool:
        """申請した後の払い出しに、Databricks の一式があるか。"""
        return "databricks" in (json.loads(row.get("After") or "null") or {}).get("services", {})

    def _databricks_setup(self, row: Mapping[str, Any]) -> Setup | None:
        """会社で初めて使うときの設定に要るもの。読めなければ None。"""
        if self._targets is None:
            return None
        try:
            return self._targets.databricks_setup(row["LandingZone"])
        except (ArmError, GraphError, httpx.HTTPError) as error:
            log.warning("Databricks の最初の設定に要るものを読めませんでした: %s", error)
            return None

    def _preparation(self, row: Mapping[str, Any], state: str) -> str:
        """承認の前の準備のコマンド。要らなければ、空。

        既存のサブスクリプションを使う払い出しは、済んだかを、ここでは読まない（開くたびに、
        Azure と Entra ID を読むことになる）。承認するときに確かめる（`_prepared`）。
        初めてのデータの一式は、Fabric の管理者でないと、済んだかを読めない。済んでいなくて
        適用が止まった後も、出しておく。
        """
        if row["Kind"] == "data_service" and state in (CHECKING, WAITING, APPLY_FAILED):
            return "" if self._used("data", row["LandingZone"]) else ALLOW_WORKSPACES
        if self._targets is None or row["Kind"] != "subscription":
            return ""
        if state not in (CHECKING, WAITING):
            return ""
        subscription = (json.loads(row.get("After") or "null") or {}).get("subscription_id")
        return self._targets.preparation(subscription) if subscription else ""

    def _used(self, service: str, name: str) -> bool:
        """`name` のほかに、この種類の一式があるか。あれば、最初の 1 回の設定は済んでいる。"""
        return any(
            service in definition.get("services", {})
            for owner, definition in self._landing_zones().items()
            if owner != name
        )

    def _row(self, number: str) -> dict[str, Any] | None:
        return self._records.get(REQUEST, number) if _ID.fullmatch(number) else None

    def _describe(self, row: dict[str, Any], *, detail: bool = False) -> Request:
        kind = row["Kind"]
        state, checks, url, stuck = self._progress(row)
        before, after = json.loads(row["Before"]), json.loads(row["After"])
        changes = []
        if detail and kind != INQUIRY:
            changes = self._forms.changes(_KINDS[kind], before, after)
        return Request(
            id=row["RowKey"],
            kind=kind,
            title=t("問い合わせ", "Question") if kind == INQUIRY else _KINDS[kind].title,
            landing_zone=row["LandingZone"],
            # 基盤の設定には、表示名がない（display_name は、払い出しの定義の項目）。
            display_name=row["Subject"] or (after or {}).get("display_name", ""),
            at=row["At"],
            who=row["Who"],
            who_id=row["WhoId"],
            reason=row["Reason"],
            state=state,
            note=_shown(row.get("Note", "")),
            decided_by=row.get("DecidedBy", ""),
            decided_at=row.get("DecidedAt", ""),
            url=url,
            changes=changes,
            checks=checks if detail else [],
            platform=kind != INQUIRY and _KINDS[kind].platform,
            team=row.get("Team", ""),
            estimate=_estimate_from(row.get("Estimate")),
            joined=row.get("Joined"),
            stuck=stuck,
            creates=kind == "subscription" and not (after or {}).get("subscription_id"),
            locks=self._locks(before, after) if kind == "toggles" else None,
        )

    def _locks(self, before: dict[str, Any] | None, after: dict[str, Any]) -> int | None:
        if before and self._forms.lock_days(before) is not None:
            return None
        return self._forms.lock_days(after)

    # --- 進み具合 -----------------------------------------------------------

    def _progress(self, row: dict[str, Any]) -> Progress:
        """申請の進み具合。状態、検査、GitHub のページ、進んでいない理由。"""
        if row["Kind"] == INQUIRY:
            return Progress((ANSWERED if row.get("Note") else OPEN), [], "")
        decision = row.get("Decision", "")
        url = row.get("Url", "")
        if decision in (REJECTED, WITHDRAWN, NOT_SENT):
            return Progress(decision, [], url)
        if row.get("Result") == DONE:
            return Progress(DONE, [], url)
        if _KINDS[row["Kind"]].account:
            if row.get("Result") == APPLY_FAILED:
                return Progress(APPLY_FAILED, [], "")
            return Progress((READY if decision == APPROVED else WAITING), [], "")
        if not row.get("Pull"):
            # 記録を書いてから、PR ができるまでの間。ポータルが途中で止まると、PR はできない。
            return Progress(CHECKING, [], "", self._late(row["At"]))
        found: Progress = self._remembered.get(row["RowKey"], lambda: self._ask_github(row))
        return found

    def _late(self, since: str | None) -> str:
        """`since`（ISO 8601）から、始まらないまま、長くたっていれば `LATE`。"""
        try:
            moment = datetime.fromisoformat(since or "")
        except ValueError:
            return ""
        return LATE if self._clock() - moment.timestamp() > _LATE_AFTER else ""

    def _ask_github(self, row: dict[str, Any]) -> Progress:
        number = row["RowKey"]
        pull = self._github.request("GET", f"/pulls/{row['Pull']}")
        url = pull["html_url"]
        if pull.get("merged"):
            if not row.get("Decision"):
                # ポータルを通さずにマージされたか、マージの応答を受け取れなかった。承認として
                # 記録する（空のままだと、台帳の履歴に出ず、この対象の次の申請を断り続ける）。
                fields = {
                    "Decision": APPROVED,
                    "DecidedBy": (pull.get("merged_by") or {}).get("login", ""),
                    "DecidedAt": self._moment(pull.get("merged_at")),
                }
                self._records.merge(REQUEST, number, fields)
                row.update(fields)
            run = self._applying_run(row, pull)
            if run is not None and run["status"] != "completed":
                if run["status"] == "waiting":
                    # 環境に承認者を設定してあると、適用の前で止まる。承認するのは、実行のページ。
                    return Progress(APPLYING, [], run["html_url"], APPROVAL)
                return Progress(APPLYING, [], url, self._waits_for_databricks(row, run))
            if run is None or run["conclusion"] != "success":
                # 実行がまだない（GitHub が作らないこともある）か、成功しなかった。
                # 基盤のパイプラインの、あとの実行が、この変更も適用する。
                merged = pull.get("merged_at") or row.get("DecidedAt") or ""
                since = run or ({"id": 0, "created_at": merged} if merged else None)
                carried = self._carried(since) if since else None
                if run is None and carried != DONE:
                    return Progress(APPLYING, [], url, "" if carried else self._late(merged))
                if run is not None and carried is None:
                    failed = self._failed_jobs(run)
                    pending = any(
                        SETUP_PENDING in reason.message for job in failed for reason in job.reasons
                    )
                    return Progress(
                        APPLY_FAILED, failed, run["html_url"], DATABRICKS if pending else ""
                    )
                if carried == APPLYING:
                    return Progress(APPLYING, [], url)
            # もう変わらない。次からは、GitHub に聞かない。
            self._records.merge(REQUEST, number, {"Result": DONE, "Url": url})
            return Progress(DONE, [], url)
        if pull["state"] == "closed":
            # GitHub の側で、閉じられた。差し戻しとして記録する（次からは、GitHub に聞かない）。
            fields = {"Decision": REJECTED, "Note": _written(_CLOSED)}
            self._records.merge(REQUEST, number, {**fields, "Url": url})
            row.update(fields)
            return Progress(REJECTED, [], url)
        runs = self._github.request(
            "GET", f"/commits/{pull['head']['sha']}/check-runs", params={"per_page": "100"}
        )["check_runs"]
        # 飛ばされたジョブ（PR では動かない、適用や実環境の検査）は、検査に数えない。出すと、承認の
        # 前から「適用: 合格」と見える。GitHub は、名前を展開の前の形（${{ matrix.name }}）で返す。
        checks = _distinct(self._check(run) for run in runs if run["conclusion"] != "skipped")
        if any(check.state == "failed" for check in checks):
            return Progress(CHECK_FAILED, checks, url)
        if not checks:
            # 検査が、まだ始まっていない（Actions が止まっていると、始まらない）。
            return Progress(CHECKING, checks, url, self._late(pull.get("created_at") or row["At"]))
        if any(check.state == "running" for check in checks):
            return Progress(CHECKING, checks, url)
        return Progress(WAITING, checks, url)

    def _waits_for_databricks(self, row: Mapping[str, Any], run: Mapping[str, Any]) -> str:
        """適用が、会社の Databricks の最初の設定を待っていれば `DATABRICKS`。"""
        if not self._with_databricks(row):
            return ""
        for job in run_jobs(self._github, run["id"]):
            for step in job.get("steps") or []:
                if step["name"] == SETUP_STEP and step["status"] == "in_progress":
                    started = datetime.fromisoformat(step["started_at"]).timestamp()
                    return DATABRICKS if self._clock() - started > _DATABRICKS_AFTER else ""
        return ""

    def _applying_run(
        self, row: Mapping[str, Any], pull: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """マージした申請を、適用する実行。まだなければ None。"""
        workflow = PLATFORM if _KINDS[row["Kind"]].platform else VENDING
        runs: list[dict[str, Any]] = self._github.request(
            "GET",
            f"/actions/workflows/{workflow}/runs",
            params={"head_sha": pull["merge_commit_sha"], "event": "push"},
        )["workflow_runs"]
        return runs[0] if runs else None

    def _failed_jobs(self, run: Mapping[str, Any]) -> list[Check]:
        """失敗した適用の、失敗したジョブと、パイプラインが書いた理由。

        読めないときは、出さない（失敗した実行へのリンクは、いつも出している）。
        """
        try:
            # 終わった実行のジョブは、やり直すまで変わらない。やり直しの回ごとに覚えておく。
            jobs = self._annotations.get(
                ("jobs", run["id"], run.get("run_attempt")),
                lambda: run_jobs(self._github, run["id"]),
            )
        except GitHubError as error:
            log.warning("失敗した適用のジョブを読めませんでした: %s", error)
            return []
        return [
            Check(job["name"], "failed", job["html_url"], self._annotated(job["id"]))
            for job in jobs
            if _check_state(job) == "failed"
        ]

    def _carried(self, run: Mapping[str, Any]) -> str | None:
        """成功しなかった適用の変更が、基盤のパイプラインの、あとの実行で適用されたか（DONE）、
        されるところか（APPLYING）。どちらでもなければ None。

        基盤のパイプラインは、`main` で 1 つずつ動き、`main` の内容を、払い出しとチームも含めて、
        まとめて適用する（`_applies_main`）。あとの実行が成功していれば、この変更も入っている。
        - 基盤の設定の申請: 続けてマージすると、待っていた前の実行を、GitHub が取り消す
        - 払い出しとチームの申請: 払い出しのパイプラインが失敗しても、次の毎日の実行が適用する
        払い出しのパイプラインの、あとの実行は、見ない（その申請の対象だけを適用する）。
        """
        found = self._github.request(
            "GET",
            f"/actions/workflows/{PLATFORM}/runs",
            params={"branch": "main", "created": f">{run['created_at']}", "per_page": "30"},
        )["workflow_runs"]
        later = [
            item
            for item in found
            if _applies_main(item)
            and item["id"] != run["id"]
            and item.get("created_at", "") > run["created_at"]
        ]
        if any(item["status"] == "completed" and item["conclusion"] == "success" for item in later):
            return DONE
        if any(item["status"] != "completed" for item in later):
            return APPLYING
        return None

    def _check(self, run: dict[str, Any]) -> Check:
        state = _check_state(run)
        reasons = self._reasons(run) if state == "failed" else []
        return Check(run["name"], state, run["html_url"], reasons)

    def _reasons(self, run: dict[str, Any]) -> list[Reason]:
        """失敗した検査の、落ちた理由。パイプラインが `::error::` で書いた注釈を読む
        （.github/workflows/terraform.yaml と、alzkit validate、plan の検査）。

        終わった検査の注釈は変わらないので、検査ごとに覚えておく。読めないときは、出さない
        （検査のログへのリンクは、いつも出している）。
        """
        if not (run.get("output") or {}).get("annotations_count"):
            return []
        return self._annotated(run["id"])

    def _annotated(self, check_run_id: int) -> list[Reason]:
        try:
            reasons: list[Reason] = self._annotations.get(
                check_run_id, lambda: failure_reasons(self._github, check_run_id)
            )
        except GitHubError as error:
            log.warning("検査の注釈を読めませんでした: %s", error)
            return []
        return reasons

    # --- 決める -------------------------------------------------------------

    def approve(self, who: Principal, number: str) -> Request:
        """承認する。PR をマージする。適用は、パイプラインが行う。"""
        row = self._undecided(number)
        self._remembered.clear()
        if self._progress(row)[0] != WAITING:
            raise Refused(
                t(
                    "検査に通った申請だけ、承認できます。",
                    "Only requests that passed the checks can be approved.",
                )
            )
        if _KINDS[row["Kind"]].account:
            # アカウントは、申請した人が受け取るときに作る（パスワードを、その人にだけ見せる）。
            self._decide(who, number, APPROVED)
            return self._after(who, number)
        self._prepared(row)
        pull = self._github.request("GET", f"/pulls/{row['Pull']}")
        # 先に、だれが承認したかを記録する。記録を残せないなら、マージしない。
        self._decide(who, number, APPROVED)
        try:
            self._merge(row["Pull"], pull, _commit_message(number))
        except GitHubError as error:
            refused = error.status in (405, 409, 422)
            # 応答を受け取れなかっただけで、マージは済んでいることがある。そのときは、承認を残す。
            if refused or not self._merged(row["Pull"]):
                empty = {"Decision": "", "DecidedBy": "", "DecidedAt": ""}
                self._records.merge(REQUEST, number, empty)
                if not refused:
                    raise
                raise Refused(
                    t(
                        "PR をマージできませんでした。ほかの変更と重なっている可能性があります。"
                        "差し戻して、出し直してもらってください。",
                        "Could not merge the pull request. It may conflict with other changes. "
                        "Reject it and ask for it to be submitted again.",
                    )
                ) from None
        self._tidy(number, close=False)
        return self._after(who, number)

    def retry(self, who: Principal, number: str) -> Request:
        """失敗した適用を、やり直す。GitHub の「失敗したジョブをやり直す」と同じ。

        払い出しのパイプラインが適用する申請だけ。やり直しは、`main` の最新の定義で動くので
        （.github/workflows/terraform.yaml の CHECKOUT_REF）、あとから承認された申請を巻き戻さない。
        基盤の設定の申請は、基盤のパイプラインが、起動したときのコミットで適用する。古い実行を
        やり直すと、あとの変更を巻き戻しうるので、「管理」の画面から、デプロイし直す。
        """
        row = self._row(number)
        if row is None or row["Kind"] == INQUIRY:
            raise Refused(t("申請が、見つかりません。", "The request was not found."))
        kind = _KINDS[row["Kind"]]
        self._remembered.clear()
        if kind.account or kind.platform or self._progress(row)[0] != APPLY_FAILED:
            raise Refused(
                t(
                    "やり直せるのは、適用が失敗した申請だけです。読み込み直してください。",
                    "Only a request whose apply failed can be retried. Reload the page.",
                )
            )
        pull = self._github.request("GET", f"/pulls/{row['Pull']}")
        run = self._applying_run(row, pull)
        assert run is not None  # 適用が失敗した、と分かったばかり。
        try:
            self._github.request("POST", f"/actions/runs/{run['id']}/rerun-failed-jobs")
        except GitHubError as error:
            if error.status not in (403, 409, 422):
                raise
            raise Refused(
                t(
                    "GitHub が、やり直しを受け付けませんでした。もう動いているか、実行から "
                    "30 日を過ぎています。読み込み直しても変わらなければ、内容を直した申請を、"
                    "出し直してください。",
                    "GitHub did not accept the retry. The run is already running, or it is older "
                    "than 30 days. If reloading does not change this, submit a corrected request.",
                )
            ) from None
        log.info("申請 %s の適用を、%s がやり直しました", number, who.name)
        # GitHub が、実行を「動いている」に変えるまでの間も、適用中として見せる。
        self._remembered.clear()
        self._remembered.get(row["RowKey"], lambda: Progress(APPLYING, [], pull["html_url"]))
        found = self.get(who, number)
        assert found is not None
        return found

    def _prepared(self, row: Mapping[str, Any]) -> None:
        """既存のサブスクリプションを使う払い出しで、基盤管理者の準備が済んでいるか。

        準備（最上位の管理グループの下に移す、払い出しの ID を所有者にする）は、申請の後、
        承認の前に、基盤管理者がする（docs/operations/OPS-004-vending.md）。申請を出す時点では、
        まだ済んでいないのが普通なので、承認するときに確かめる。済んでいないまま承認すると、
        払い出しの適用が、権限がなくて落ちる。
        """
        if self._targets is None or row["Kind"] != "subscription":
            return
        subscription = (json.loads(row.get("After") or "null") or {}).get("subscription_id")
        if not subscription:
            return
        try:
            missing = self._targets.unprepared(subscription)
        except (ArmError, GraphError) as error:
            log.warning("既存のサブスクリプションの準備を確かめられませんでした: %s", error)
            raise Refused(
                t(
                    "既存のサブスクリプションの準備が済んだかを、確かめられませんでした。"
                    "しばらくしてから、もう一度承認してください。",
                    "Could not check whether the existing subscription is prepared. "
                    "Approve again after a while.",
                )
            ) from None
        if missing:
            raise Refused(
                t(
                    "既存のサブスクリプションの準備が、済んでいません。"
                    + "。".join(missing)
                    + "。この画面の「承認の前に、サブスクリプションの準備をしてください」の"
                    "コマンドを実行してから、もう一度、承認してください。",
                    "The existing subscription is not prepared. "
                    + ". ".join(missing)
                    + '. Run the commands under "Prepare the subscription before you approve" '
                    "on this page, then approve again.",
                )
            )

    def receive(self, who: Principal, number: str) -> tuple[Request, str, str]:
        """承認されたアカウントを作り、はじめのパスワードを返す。パスワードは、どこにも残さない。

        受け取れるのは、申請した人だけ。1 回しか受け取れない（作った後は、作り直せない）。
        """
        row = self._row(number)
        if row is None or row["Kind"] != ACCOUNT or row["WhoId"] != who.object_id:
            raise Refused(
                t(
                    "アカウントを受け取れるのは、アカウントの作成を申請した人だけです。",
                    "Only the person who requested the account can receive it.",
                )
            )
        if self._progress(row)[0] != READY:
            raise Refused(
                t(
                    "承認された申請だけ、アカウントを受け取れます。"
                    "受け取ったあとは、パスワードは、もう出せません。",
                    "An account can be received only for an approved request. Once it is "
                    "received, the password cannot be shown again.",
                )
            )
        now = self._clock()
        if now - float(row.get("Creating") or 0) < CREATING_FOR:
            raise Refused(
                t(
                    "アカウントを作っています。少し待って、読み込み直してください。",
                    "The account is being created. Wait a moment and reload the page.",
                )
            )
        self._records.merge(REQUEST, number, {"Creating": now})
        after = json.loads(row["After"])
        try:
            person, password = self._can_create().create(after["display_name"], after["upn"])
        except GraphError as error:
            self._records.merge(REQUEST, number, {"Creating": 0})
            if not conflict(error):
                raise Refused(refusal(error, t("アカウントを作成", "create the account"))) from None
            if (self._row(number) or {}).get("Result") == DONE:
                raise Refused(
                    t(
                        "このアカウントは、もう受け取っています。",
                        "This account was already received.",
                    )
                ) from None
            # 作ったのに、応答を受け取れなかったか、申請のあとに、だれかが同じ名前で作った。
            self._records.merge(
                REQUEST, number, {"Result": APPLY_FAILED, "Note": _written(_EXISTS)}
            )
            raise Refused(_notes()[_EXISTS]) from None
        # ここから先は、何が失敗しても、パスワードを返す。パスワードは、作ったときにしか分からない。
        # 返せないと、アカウントだけが残り、基盤管理者がリセットするまで使えない。
        joined = False
        try:
            joined = self._enroll(who, row["Team"], person)
        except Exception:
            log.exception("作った人を、チーム %s に入れられませんでした", row["Team"])
        fields = {"Result": DONE, "PersonId": person.id, "Joined": joined, "Creating": 0}
        try:
            self._records.merge(REQUEST, number, fields)
        except Exception:
            log.exception("申請 %s のアカウントを作りましたが、記録を書けませんでした", number)
        self._remembered.clear()
        return self._describe({**row, **fields}, detail=True), after["upn"], password

    def reject(self, who: Principal, number: str, note: str) -> Request:
        """差し戻す。理由を記録して、PR を閉じる。"""
        if not 5 <= len(note.strip()) <= 1000:
            message = t("5〜1000 文字で書いてください", "Write 5 to 1000 characters")
            raise Invalid([{"location": "/note", "message": message}])
        self._undecided_at_github(number)
        self._decide(who, number, REJECTED, note.strip())
        self._tidy(number)
        return self._after(who, number)

    def withdraw(self, who: Principal, number: str) -> Request:
        """申請した人が、取り下げる。"""
        row = self._undecided_at_github(number)
        if row["WhoId"] != who.object_id:
            raise Refused(
                t(
                    "取り下げられるのは、申請した人だけです。",
                    "Only the person who submitted the request can withdraw it.",
                )
            )
        self._decide(who, number, WITHDRAWN)
        self._tidy(number)
        return self._after(who, number)

    def answer(self, who: Principal, number: str, note: str) -> Request:
        """問い合わせに答える。"""
        if not 5 <= len(note.strip()) <= 2000:
            message = t("5〜2000 文字で書いてください", "Write 5 to 2000 characters")
            raise Invalid([{"location": "/note", "message": message}])
        row = self._row(number)
        if row is None or row["Kind"] != INQUIRY:
            raise Refused(t("問い合わせが、見つかりません。", "The question was not found."))
        self._decide(who, number, ANSWERED, note.strip())
        return self._after(who, number)

    def _undecided(self, number: str) -> dict[str, Any]:
        """まだ決まっていない申請。"""
        row = self._row(number)
        if row is None or row["Kind"] == INQUIRY:
            raise Refused(t("申請が、見つかりません。", "The request was not found."))
        if row.get("Decision"):
            raise Refused(
                t(
                    "この申請は、すでに決まっています。読み込み直してください。",
                    "This request has already been decided. Reload the page.",
                )
            )
        return row

    def _undecided_at_github(self, number: str) -> dict[str, Any]:
        """差し戻すか、取り下げられる申請。GitHub の側で、もう決まっていないかも確かめる。

        記録が空でも、PR がマージされているか、閉じられていることがある（ポータルを通さずに
        操作した、マージの応答を受け取れなかった）。マージ済みの申請を差し戻すと、適用された
        変更が、差し戻しとして残る。
        """
        row = self._undecided(number)
        self._remembered.clear()
        if self._progress(row)[0] not in (CHECKING, CHECK_FAILED, WAITING):
            raise Refused(
                t(
                    "この申請は、すでに決まっています。読み込み直してください。",
                    "This request has already been decided. Reload the page.",
                )
            )
        return row

    def _merge(self, number: Any, pull: Mapping[str, Any], message: str) -> None:
        """PR をマージする。

        続けて承認すると、GitHub は、前の PR をマージした直後の少しの間だけ、次の PR を断る
        （405。マージできるかを、計算し直している）。中身が重なっていなければ、待って通す。
        """
        for wait in (*MERGE_WAITS, None):
            try:
                self._github.request(
                    "PUT",
                    f"/pulls/{number}/merge",
                    json={
                        "merge_method": "squash",
                        "sha": pull["head"]["sha"],
                        "commit_title": f"{pull['title']} (#{number})",
                        "commit_message": message,
                    },
                )
                return
            except GitHubError as error:
                if error.status != 405 or wait is None:
                    raise
                if self._github.request("GET", f"/pulls/{number}").get("mergeable") is False:
                    raise
            self._pause(wait)

    def _merged(self, pull: Any) -> bool:
        """PR が、もうマージされているか。読めなければ、されていないとみなす
        （されていたら、次に読んだときに `_ask_github` が、承認として記録する）。"""
        try:
            return bool(self._github.request("GET", f"/pulls/{pull}").get("merged"))
        except GitHubError:
            return False

    def _moment(self, at: str | None = None) -> str:
        """記録に書く時刻。`at`（GitHub の時刻）がなければ、いま。"""
        try:
            moment = datetime.fromisoformat(at or "")
        except ValueError:
            moment = datetime.fromtimestamp(self._clock(), UTC)
        return moment.astimezone(UTC).isoformat(timespec="seconds")

    def _decide(self, who: Principal, number: str, decision: str, note: str = "") -> None:
        fields = {"Decision": decision, "DecidedBy": who.name, "DecidedAt": self._moment()}
        self._records.merge(REQUEST, number, {**fields, **({"Note": note} if note else {})})

    def _tidy(self, number: str, *, close: bool = True) -> None:
        """PR を閉じて、ブランチを消す。記録は済んでいるので、失敗しても、決めたことは残る。"""
        row = self._row(number) or {}
        if row.get("Kind") in _KINDS and _KINDS[row["Kind"]].account:
            # PR にしていない。
            return
        try:
            if close and row.get("Pull"):
                pull = self._github.request(
                    "PATCH", f"/pulls/{row['Pull']}", json={"state": "closed"}
                )
                self._records.merge(REQUEST, number, {"Url": pull["html_url"]})
            self._github.request("DELETE", f"/git/refs/heads/{_branch(number)}")
        except GitHubError as error:
            log.warning("申請 %s の PR かブランチを片付けられない: %s", number, error)

    def _after(self, who: Principal, number: str) -> Request:
        self._remembered.clear()
        found = self.get(who, number)
        assert found is not None
        return found

    # --- いまの定義 ---------------------------------------------------------

    def current(self, kind_key: str, landing_zone: str = "") -> dict[str, Any] | None:
        """`main` にある、いまの内容（払い出しの定義か、基盤の設定）。なければ None。

        申請のフォームが、はじめに入れておく値と同じもの。だれに見せてよいかは、呼ぶ側が決める。
        """
        return self._current(_kind(kind_key), landing_zone)[0]

    def lock_days(self) -> int | None:
        """デプロイすると、ログの書き出し先が消せなくなる日数。ロックしないなら None。

        デプロイは `main` の設定で動く。設定を変えた後、ポータルが入れ替わる前でも合うように、
        `main` を読む。
        """
        settings = self.current("toggles")
        return self._forms.lock_days(settings) if settings else None

    def _existing(self, kind: Kind, name: str) -> tuple[dict[str, Any], str]:
        definition, sha = self._current(kind, name)
        if definition is None or sha is None:
            target_name = _targets()[kind.target]
            raise Refused(
                t(
                    f"{target_name}の定義が、見つかりません。",
                    f"The definition of {target_name} was not found.",
                )
            )
        return definition, sha

    def _current(self, kind: Kind, name: str) -> tuple[dict[str, Any] | None, str | None]:
        """`main` にある、いまの内容と、そのファイルの版。なければ (None, None)。"""
        pattern = config.TEAM_NAME if kind.team else config.LANDING_ZONE_NAME
        if not (kind.platform or re.fullmatch(pattern, name)):
            return None, None
        try:
            found = self._github.request(
                "GET", f"/contents/{forms.path(kind, name)}", params={"ref": "main"}
            )
        except GitHubError as error:
            if error.status == 404:
                return None, None
            raise
        text = base64.b64decode(found["content"]).decode("utf-8")
        return config.parse_yaml(text), found["sha"]


def _kind(key: str) -> Kind:
    if key not in _KINDS:
        raise Refused(t("申請の種類が、見つかりません。", "The request type was not found."))
    return _KINDS[key]


def _subject(row: Mapping[str, Any]) -> tuple[str, str]:
    """記録の申請の、対象の種類と名前。問い合わせは、対象がない。"""
    if row["Kind"] == INQUIRY:
        return "", ""
    kind = _KINDS[row["Kind"]]
    if kind.account:
        # 作る人。チームの定義の申請とは、重ならない。
        return "account", json.loads(row["After"])["upn"]
    return kind.target, row.get("Team", "") if kind.team else row["LandingZone"]


def _open(row: Mapping[str, Any]) -> bool:
    """申請が、まだ終わっていないか（承認か、適用か、アカウントの受け取りを待っている）。"""
    return row.get("Decision", "") in ("", APPROVED) and row.get("Result") not in (
        DONE,
        APPLY_FAILED,
    )


def _demands(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any] | None
) -> dict[str, list[int]]:
    """この変更が、リージョンごとに、払い出し用のプールから新しく取る範囲（プレフィックス長）。

    新しい VNet は、その大きさの範囲を 1 つ。広げる VNet は、元の大きさにそろった範囲を、
    足す分だけ（Azure は、同じ場所で広げるか、元の大きさの範囲を足す）。
    """
    before = (current or {}).get("networks", {})
    demands: dict[str, list[int]] = {}
    for region, network in (definition or {}).get("networks", {}).items():
        size = network["size"]
        if region not in before:
            demands[region] = [size]
        elif size < before[region]["size"]:
            old = before[region]["size"]
            demands[region] = [old] * (2 ** (old - size) - 1)
    return demands


# 使う人のロールの ID（stacks/landing-zones の role_ids）。
_ROLE_IDS = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}
# Azure Bastion の SKU。後ろほど上。上げることはできるが、下げることはできない。
_BASTION_SKUS = ("Basic", "Standard", "Premium")


def _grant(item: Mapping[str, Any]) -> tuple[str, str, str]:
    """使う人の 1 項目を比べる形（相手、ロール、相手の種類）。"""
    return access.grantee(item), item["role"], item.get("principal_type", "")


def _principal_kinds() -> dict[str, str]:
    return {
        "User": t("ユーザー", "user"),
        "Group": t("グループ", "group"),
        "ServicePrincipal": t("サービスプリンシパル", "service principal"),
    }


def _no_assignment() -> str:
    return t(
        "この割り当ては、基盤にありません。ポータルの準拠の画面に出る、割り当ての名前を"
        "写してください",
        "This assignment is not in the platform. Copy the assignment name shown on the "
        "compliance page of the portal",
    )


def _retired(kind: Kind, current: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """取り消した払い出しと、廃止した払い出しへの申請。

    取り消した払い出しは、作ったものを消してある。申請しても、何も作られない。廃止した払い出しは、
    廃止用の管理グループにあり、新しいリソースを作れない。受け付けるのは、廃止を戻す申請だけ。
    """
    if kind.target != "landing_zone" or not current:
        return []
    if current.get("removed", False):
        message = t(
            "この払い出しは、取り消してあるので、申請できません。"
            "使い直すときは、基盤管理者に問い合わせてください",
            "This landing zone has been cancelled, so no request can be made for it. "
            "To use it again, ask a platform administrator",
        )
        return [{"location": "", "message": message}]
    if current.get("decommissioned", False) and kind.key != "retire":
        message = t(
            "この払い出しは、廃止してあるので、この申請はできません。"
            "使い直すときは、先に、「サブスクリプションの廃止」の申請で、廃止を戻してください",
            "This landing zone has been decommissioned, so this request cannot be made. "
            "To use it again, first undo it with a Subscription decommissioning request",
        )
        return [{"location": "", "message": message}]
    return []


def _removed_applications(
    kind: Kind, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """いまあるアプリの登録を、消す（名前を変える）申請。

    消すと、アプリケーション ID が戻らない。plan の検査も、許可がなければ止める
    （config/destroy-allowlist.yaml。申請では書けない）。
    """
    if not kind.team or "applications" not in kind.fields:
        return []
    kept = {item["name"] for item in definition.get("applications", [])}
    gone = [
        item["name"] for item in (current or {}).get("applications", []) if item["name"] not in kept
    ]
    if not gone:
        return []
    message = t(
        f"アプリの登録（{'、'.join(gone)}）は、申請では消せません（名前も変えられません）。"
        "消すと、アプリケーション ID が戻らないので、基盤管理者に問い合わせてください",
        f"App registrations ({', '.join(gone)}) cannot be deleted or renamed with a request. "
        "A deleted application ID cannot be restored, so ask a platform administrator",
    )
    return [{"location": "/applications", "message": message}]


def _fixed_networks(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """払い出した VNet を外す申請、狭める申請、AI ワークロード用かを変える申請と、
    払い出したサブネットの大きさを変える申請。

    VNet は、IPAM の割り当ての個数を増やして広げられる（Azure が同じ場所で広げるか、範囲を足す）。
    狭めると、使っている範囲を返すことになるので、できない。AI ワークロード用かは、DNS の向きと
    基盤が作るサブネットが変わるので、払い出した後は変えない。VNet を外すと、中のリソースごと
    消える（plan の検査も、削除の許可がなければ止める）ので、基盤管理者に頼んでもらう。
    サブネットの大きさは、作った後は Azure で変わらない（作った後は利用者に任せている）。
    """
    before = (current or {}).get("networks", {})
    problems = []
    gone = [region for region in before if region not in definition.get("networks", {})]
    if gone:
        problems.append(
            {
                "location": "/networks",
                "message": t(
                    f"払い出した VNet（{'、'.join(gone)}）は、申請では外せません。"
                    "中のリソースを片付けてから、基盤管理者に、VNet の返却を頼んでください",
                    f"Vended VNets ({', '.join(gone)}) cannot be removed with a request. "
                    "Clean up the resources in them, then ask a platform administrator to take "
                    "the VNet back",
                ),
            }
        )
    for region, network in definition.get("networks", {}).items():
        if region not in before:
            continue
        if network["size"] > before[region]["size"]:
            problems.append(
                {
                    "location": f"/networks/{region}/size",
                    "message": t(
                        "払い出した VNet は、狭められません"
                        f"（いまは /{before[region]['size']}。広げるときは、数を小さくする）",
                        f"A vended VNet cannot be made smaller (it is /{before[region]['size']} "
                        "now; to make it larger, use a smaller number)",
                    ),
                }
            )
        if network.get("ai", False) != before[region].get("ai", False):
            problems.append(
                {"location": f"/networks/{region}/ai", "message": _kind_is_fixed(region, before)}
            )
        sizes = {item["name"]: item["size"] for item in before[region].get("subnets", [])}
        for index, subnet in enumerate(network.get("subnets", [])):
            old = sizes.get(subnet["name"])
            if old is not None and subnet["size"] != old:
                problems.append(
                    {
                        "location": f"/networks/{region}/subnets/{index}/size",
                        "message": t(
                            f"払い出したサブネットの大きさは、変えられません（いまは /{old}）。"
                            "大きいサブネットが要るときは、サブネットを足してください",
                            f"The size of a vended subnet cannot be changed (it is /{old} now). "
                            "If you need a larger subnet, add a subnet",
                        ),
                    }
                )
    return problems


def _fixed_services(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """サービスの一式を外す申請、会社で共有するものと専用のものを入れ替える申請と、
    チームのデータの場所をなくす申請。

    外すと、中のデータが消える（plan の検査も、削除の許可がなければ止める）。
    入れ替えると、使っているチームの場所が、いったん全部消える。
    """
    problems = []
    names = {
        "ai": (
            t("AI の一式", "The AI services"),
            t("会話、ファイル、索引", "Conversations, files and indexes"),
        ),
        "data": (
            t("データの一式", "The data services"),
            t("ためたデータとレポート", "Stored data and reports"),
        ),
        "databricks": (
            t("Databricks の一式", "The Databricks service"),
            t("ためたデータとノートブック", "Stored data and notebooks"),
        ),
    }
    before = (current or {}).get("services", {})
    after = definition.get("services", {})
    for service, (name, contents) in names.items():
        if service not in before:
            continue
        if service not in after:
            problems.append(
                {
                    "location": f"/services/{service}",
                    "message": t(
                        f"{name}は、申請では外せません。{contents}も消えるので、"
                        "中身を片付けてから、基盤管理者に頼んでください",
                        f"{name} cannot be removed with a request. {contents} would be deleted "
                        "too, so clean them up, then ask a platform administrator",
                    ),
                }
            )
        elif after[service].get("shared", False) != before[service].get("shared", False):
            problems.append(
                {
                    "location": f"/services/{service}/shared",
                    "message": t(
                        "共有のものと専用のものは、作った後は入れ替えられません"
                        "（使っているチームの場所が消えるため）。新しい払い出しに作ってください",
                        "A shared one and a dedicated one cannot be switched after creation (the "
                        "places of the teams that use it would be deleted). Create it in a new "
                        "landing zone",
                    ),
                }
            )
    places = {
        "data": (
            t("チームのデータの場所", "The data workspace of a team"),
            t("データとレポート", "The data and reports"),
        ),
        "databricks": (
            t("チームの Databricks の場所", "The Databricks place of a team"),
            t("データ", "The data"),
        ),
    }
    for service, (place, contents) in places.items():
        kept = {user["team"] for user in after.get(service, {}).get("users", [])}
        gone = [
            user["team"]
            for user in before.get(service, {}).get("users", [])
            if user["team"] not in kept
        ]
        stopped = bool((current or {}).get(service)) and not definition.get(service)
        if stopped or (gone and not problems):
            problems.append(
                {
                    "location": f"/{service}" if stopped else f"/services/{service}/users",
                    "message": t(
                        f"{place}は、申請ではなくせません。中の{contents}が消えるので、"
                        "中身を片付けてから、基盤管理者に頼んでください",
                        f"{place} cannot be removed with a request. {contents} in it would be "
                        "deleted, so clean it up, then ask a platform administrator",
                    ),
                }
            )
    return problems


def _kind_is_fixed(region: str, before: Mapping[str, Any]) -> str:
    """払い出した VNet の種別を変えようとしたときに、何を直せばよいかを知らせる。"""
    if before[region].get("ai", False):
        return t(
            f"{region} の VNet は、AI ワークロード用として払い出してあり、"
            "普通の VNet には戻せません。「AI ワークロード用」のチェックを入れたままにしてください",
            f"The VNet in {region} is already vended for AI workloads and cannot be turned back "
            "into a regular VNet. Keep 'For AI workloads' checked",
        )
    others = [name for name, network in before.items() if network.get("ai", False)]
    if others:
        where = t(
            f"この払い出しでは、{'、'.join(others)} の VNet が AI ワークロード用です。"
            "そちらを使うか、",
            f"In this landing zone, the VNet in {', '.join(others)} is for AI workloads. "
            "Use it, or ",
        )
    else:
        where = t(
            "AI ワークロード用の VNet が要るときは、まだ VNet のないリージョンに足すか、",
            "If you need a VNet for AI workloads, add one in a region without a VNet, or ",
        )
    return t(
        f"{region} の VNet は、普通の VNet として払い出してあり、"
        "AI ワークロード用には変えられません。"
        f"「AI ワークロード用」のチェックを外してください。{where}新しい払い出しを申請してください",
        f"The VNet in {region} is already vended as a regular VNet and cannot be changed into one "
        f"for AI workloads. Clear 'For AI workloads'. {where}request a new landing zone",
    )


def _largest(room: Mapping[str, Any]) -> str:
    """いちばん大きい空きを、人が読める形にする。"""
    largest = room["largest"]
    if largest is None:
        return t("ありません（空きがない）", "none (no free space)")
    return t(
        f"/{largest}（アドレス {2 ** (32 - largest):,} 個）まで",
        f"up to /{largest} ({2 ** (32 - largest):,} addresses)",
    )


def _unpriced(estimate: Estimate) -> list[dict[str, str]]:
    """概算で分かった、直すところ。金額を出せない予約と、上限を超える合計。"""
    problems = [
        {"location": f"/purchases/{index}/sku", "message": item.problem}
        for index, item in enumerate(estimate.items)
        if item.amount is None
    ]
    if estimate.over:
        message = t(
            f"新しく買う分の合計（概算 {estimate.total:,.0f} {estimate.currency}）が、"
            f"1 回の申請の上限（{estimate.limit:,} {estimate.currency}）を超えています。"
            "分けて申請するか、基盤管理者に上限を上げてもらってください",
            f"The total of the new purchases (estimated {estimate.total:,.0f} "
            f"{estimate.currency}) exceeds the limit for one request ({estimate.limit:,} "
            f"{estimate.currency}). Split the request, or ask a platform administrator to raise "
            "the limit",
        )
        problems.append({"location": "/purchases", "message": message})
    return problems


def _commit_message(number: str) -> str:
    """申請をマージするコミットの本文。リポジトリの言語（日本語）で書く。"""
    return f"ポータルの申請 {number}。"


def _estimate_lines(estimate: Estimate | None) -> str:
    """PR の本文の、概算の行。"""
    if estimate is None:
        return "- 概算: 出せませんでした（承認の前の検査が確かめます）\n"
    currency = estimate.currency
    lines = [
        f"- 概算（小売価格から。期間の全体）: {estimate.total:,.0f} {currency}"
        f"（1 回の申請の上限 {estimate.limit:,} {currency}）\n"
    ]
    lines += [f"  - `{item.name}`: {item.amount or 0:,.0f} {currency}\n" for item in estimate.items]
    return "".join(lines)


def _estimate_from(text: str | None) -> Estimate | None:
    if not text:
        return None
    found = json.loads(text)
    return Estimate(
        currency=found["currency"],
        limit=found["limit"],
        total=found["total"],
        items=[Priced(**item) for item in found["items"]],
    )


def _branch(number: str) -> str:
    return f"request/{number}"


def _applies_main(run: Mapping[str, Any]) -> bool:
    """基盤のパイプラインの実行が、`main` の内容を、まとめて適用するものか。

    `main` へのマージ、毎日の実行、基盤管理者が起動したデプロイ（題は、ワークフローの run-name。
    `deploy` で始まる）。plan だけの実行と削除は、適用しない（alzkit.ci.landing_zone_mode）。
    """
    if run.get("event") in ("push", "schedule"):
        return True
    title = (run.get("display_title") or "").split(" ")
    return run.get("event") == "workflow_dispatch" and title[0] == "deploy"


def _distinct(checks: Iterable[Check]) -> list[Check]:
    """同じ名前で、同じ結果の検査は、1 つにまとめる（別々のワークフローに、同じ名前のジョブが
    ある）。失敗した検査は、落ちた理由がそれぞれ違うので、まとめない。"""
    seen: set[tuple[str, str]] = set()
    kept = []
    for check in checks:
        if check.state == "failed" or (check.name, check.state) not in seen:
            kept.append(check)
        seen.add((check.name, check.state))
    return kept


def _check_state(run: Mapping[str, Any]) -> str:
    if run["status"] != "completed":
        return "running"
    return "passed" if run["conclusion"] in _PASSED else "failed"
