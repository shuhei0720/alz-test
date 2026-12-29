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
import json
import logging
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from alzkit import config
from alzkit.arm import ArmError
from alzkit.graph import GraphError
from alzkit.services import AI_PARTS
from alzportal import forms, i18n
from alzportal.accounts import Accounts, conflict, refusal
from alzportal.auth import Principal
from alzportal.data import ALLOW_WORKSPACES
from alzportal.databricks import Setup
from alzportal.forms import Change, Forms, Invalid
from alzportal.github import GitHubApp, GitHubError
from alzportal.i18n import t
from alzportal.prices import Estimate, Priced
from alzportal.records import REQUEST, Records
from alzportal.request_checks import Prechecks, fixed, largest
from alzportal.request_kinds import ACCOUNT, Kind
from alzportal.request_progress import Tracker
from alzportal.request_states import (
    ANSWERED,
    APPLY_FAILED,
    APPLYING,
    APPROVED,
    BY_KEY,
    CHECK_FAILED,
    CHECKING,
    DATABRICKS,
    DONE,
    EXISTS,
    INQUIRY,
    NOT_SENT,
    PURCHASE,
    READY,
    REJECTED,
    WAITING,
    WITHDRAWN,
    Check,
    Refused,
    is_open,
    moment,
    notes,
    shown,
    with_databricks,
    written,
)
from alzportal.targets import Targets
from alzportal.teams import Person

log = logging.getLogger("alzportal")

_ID = re.compile(r"\d{6}-[0-9a-f]{4}")
MERGE_WAITS = (2, 3, 5, 5)
"""マージを断られたときに、やり直すまで待つ秒数。"""
CREATING_FOR = 60
"""アカウントを作っている間（秒）。この間は、もう一度は作らない。"""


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


Pricing = Callable[[str, list[Mapping[str, Any]]], Estimate]
"""払い出しの名前と、新しく買う予約から、概算を出す関数（prices.py の `estimate`）。"""


def _targets() -> dict[str, str]:
    """申請の対象の呼び名（Kind.target から）。"""
    return {
        "landing_zone": t("この払い出し", "this landing zone"),
        "team": t("このチーム", "this team"),
        "platform": t("基盤の設定", "the platform settings"),
    }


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
        self._estimate_of = estimate
        self._sign_in_name = sign_in_name
        """この人の、テナントでのサインインの名前（teams.py の `sign_in_name`）。"""
        self._accounts = accounts
        self._enroll = enroll
        """作った人を、チームに入れる（teams.py の `enroll`）。"""
        self._landing_zones = landing_zones
        """`main` にある払い出しの定義（directory.py の `definitions`）。"""
        self._targets = targets
        """申請に書いた相手と対象の、Azure と Entra ID でのいまの様子（targets.py）。"""
        self._clock = clock
        self._pause = pause
        self._tracker = Tracker(github, records, remember, clock)
        self._prechecks = Prechecks(
            records,
            forms,
            self._tracker,
            room=room,
            free=free,
            deployed=deployed,
            unknown=unknown,
            landing_zones=landing_zones,
            networks=networks,
            targets=targets,
            clock=clock,
        )

    def forget(self) -> None:
        self._tracker.forget()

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
            for region, room in self._prechecks.room().items():
                if region in regions:
                    size = regions[region]["properties"]["size"]
                    size["description"] += t(
                        f" いま払い出せるのは、{largest(room)}。",
                        f" Available now: {largest(room)}.",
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
        problems = (
            fixed(kind, current, definition)
            or self._forms.problems(kind, name, definition, current)
            or self._prechecks.problems(kind, name, current, definition)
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
        value = self._forms.accepted(BY_KEY[PURCHASE], value)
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
            _subject(row) == ("account", upn) and is_open(row)
            for row in self._records.rows(REQUEST)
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
            "LandingZone": "" if kind != INQUIRY and BY_KEY[kind].team else name,
            "Team": name if kind != INQUIRY and BY_KEY[kind].team else "",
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
            kind = BY_KEY.get(row["Kind"])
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
        return with_databricks(row) and not self._used("databricks", row["LandingZone"])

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
        state, checks, url, stuck = self._tracker.of(row)
        before, after = json.loads(row["Before"]), json.loads(row["After"])
        changes = []
        if detail and kind != INQUIRY:
            changes = self._forms.changes(BY_KEY[kind], before, after)
        return Request(
            id=row["RowKey"],
            kind=kind,
            title=t("問い合わせ", "Question") if kind == INQUIRY else BY_KEY[kind].title,
            landing_zone=row["LandingZone"],
            # 基盤の設定には、表示名がない（display_name は、払い出しの定義の項目）。
            display_name=row["Subject"] or (after or {}).get("display_name", ""),
            at=row["At"],
            who=row["Who"],
            who_id=row["WhoId"],
            reason=row["Reason"],
            state=state,
            note=shown(row.get("Note", "")),
            decided_by=row.get("DecidedBy", ""),
            decided_at=row.get("DecidedAt", ""),
            url=url,
            changes=changes,
            checks=checks if detail else [],
            platform=kind != INQUIRY and BY_KEY[kind].platform,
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

    # --- 決める -------------------------------------------------------------

    def approve(self, who: Principal, number: str) -> Request:
        """承認する。PR をマージする。適用は、パイプラインが行う。"""
        row = self._undecided(number)
        self._tracker.forget()
        if self._tracker.of(row).state != WAITING:
            raise Refused(
                t(
                    "検査に通った申請だけ、承認できます。",
                    "Only requests that passed the checks can be approved.",
                )
            )
        if BY_KEY[row["Kind"]].account:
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
        kind = BY_KEY[row["Kind"]]
        self._tracker.forget()
        if kind.account or kind.platform or self._tracker.of(row).state != APPLY_FAILED:
            raise Refused(
                t(
                    "やり直せるのは、適用が失敗した申請だけです。読み込み直してください。",
                    "Only a request whose apply failed can be retried. Reload the page.",
                )
            )
        pull = self._github.request("GET", f"/pulls/{row['Pull']}")
        run = self._tracker.applying_run(row, pull)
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
        self._tracker.restarted(row["RowKey"], pull["html_url"])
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
        if self._tracker.of(row).state != READY:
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
            self._records.merge(REQUEST, number, {"Result": APPLY_FAILED, "Note": written(EXISTS)})
            raise Refused(notes()[EXISTS]) from None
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
        self._tracker.forget()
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
        self._tracker.forget()
        if self._tracker.of(row).state not in (CHECKING, CHECK_FAILED, WAITING):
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

    def _decide(self, who: Principal, number: str, decision: str, note: str = "") -> None:
        fields = {"Decision": decision, "DecidedBy": who.name, "DecidedAt": moment(self._clock())}
        self._records.merge(REQUEST, number, {**fields, **({"Note": note} if note else {})})

    def _tidy(self, number: str, *, close: bool = True) -> None:
        """PR を閉じて、ブランチを消す。記録は済んでいるので、失敗しても、決めたことは残る。"""
        row = self._row(number) or {}
        if row.get("Kind") in BY_KEY and BY_KEY[row["Kind"]].account:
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
        self._tracker.forget()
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
    if key not in BY_KEY:
        raise Refused(t("申請の種類が、見つかりません。", "The request type was not found."))
    return BY_KEY[key]


def _subject(row: Mapping[str, Any]) -> tuple[str, str]:
    """記録の申請の、対象の種類と名前。問い合わせは、対象がない。"""
    if row["Kind"] == INQUIRY:
        return "", ""
    kind = BY_KEY[row["Kind"]]
    if kind.account:
        # 作る人。チームの定義の申請とは、重ならない。
        return "account", json.loads(row["After"])["upn"]
    return kind.target, row.get("Team", "") if kind.team else row["LandingZone"]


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
