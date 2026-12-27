"""チーム。定義（config/teams/）と、Entra ID のグループのメンバー。

- 定義（表示名、管理者、アプリの登録）は、配布物の設定にある。変えるのは申請。
- メンバーは、Entra ID のグループにだけある。ポータルは、メンバーの台帳を持たない。
- メンバーの追加と削除は、チームの管理者（定義の `admins`）と基盤管理者が、申請なしで行う。
  ポータルの ID が、グループの所有者として Graph で行う（ADR-0038、DES-008）。
  所有者でないグループは、Graph が変えさせない。
- Graph の読みは、書いた直後には古いことがある（1 分ほど）。ポータルが書いた変更を、
  しばらく一覧に重ねて見せる。
- だれが、だれを足した・外したかは、ポータルの記録に残す（Entra の監査ログには、
  ポータルの ID が変えたとしか残らない）。
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from alzkit import config, naming
from alzkit.config import Platform
from alzkit.graph import GRAPH_ENDPOINT, GraphClient, GraphError
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.i18n import t
from alzportal.records import Records, newest_first

log = logging.getLogger("alzportal")

PERSON_SELECT = "id,displayName,userPrincipalName,mail"
CANDIDATES = 10
"""メンバーを探したときに出す人の数。"""
SHOWN_FOR = 180.0
"""ポータルが書いた変更を、Graph の読みに重ねて見せる時間（秒）。"""
HISTORY = 20
"""チームの画面に出す、変更の履歴の数。"""
ENROLL_TRIES = 5
ENROLL_WAIT = 5.0
"""作ったばかりの人は、10 秒ほど Graph が見つけられない。チームに入れるのを、5 秒おきに繰り返す。"""

Definitions = Callable[[], Mapping[str, Mapping[str, Any]]]
"""定義を返す関数。キーは名前。チーム（config/teams/）と、払い出し（config/landing-zones/）。"""


class NotAllowed(Exception):
    """この人は、このチームのメンバーを変えられない。"""


class NotFound(Exception):
    """チームがない、または、この人には見えない。"""


class NotReady(Exception):
    """Entra ID の側が、まだ追いついていない。少し待てば、できるようになる。"""


@dataclass(frozen=True)
class Person:
    id: str
    """オブジェクト ID。Entra ID に見つからない人（管理者の書き間違いなど）は空。"""
    name: str
    upn: str
    kind: str = "user"
    """user（人）か、group（グループの中のグループ）など。"""


@dataclass(frozen=True)
class Application:
    name: str
    display_name: str
    client_id: str
    """アプリケーション（クライアント）ID。まだ作られていなければ空。"""
    credentials: list[str]
    """フェデレーション資格情報の説明（何が、アプリとして動けるか）。"""
    redirect_uris: list[str]


@dataclass(frozen=True)
class Grant:
    landing_zone: str
    display_name: str
    role: str
    """owner、contributor、reader。"""


@dataclass(frozen=True)
class Change:
    at: str
    who: str
    action: str
    """added（足した）か removed（外した）。"""
    person: str


@dataclass(frozen=True)
class Team:
    name: str
    display_name: str
    description: str
    group_id: str
    """Entra ID のグループのオブジェクト ID。まだ作られていなければ空。"""
    group_name: str
    admins: list[Person]
    members: list[Person]
    applications: list[Application]
    grants: list[Grant]
    """このチームにロールを付けている払い出し。"""
    manageable: bool
    """見ている人が、メンバーを変えられるか。"""
    you: str
    """見ている人の立場。team-admin（チームの管理者）、platform-admin（基盤管理者）、member。"""
    history: list[Change] = field(default_factory=list)


class Teams:
    def __init__(
        self,
        platform: Platform,
        graph: GraphClient,
        teams: Definitions,
        landing_zones: Definitions,
        records: Records,
        *,
        remember: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._platform = platform
        self._graph = graph
        self._teams = teams
        self._landing_zones = landing_zones
        self._records = records
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._cache = TtlCache(remember, clock=clock)
        # グループ → 人 → (いつまで重ねるか, いるか, 人)。ポータルが書いた変更。
        self._written: dict[str, dict[str, tuple[float, bool, Person]]] = {}

    def forget(self) -> None:
        self._cache.clear()

    def definitions(self) -> Mapping[str, Mapping[str, Any]]:
        """`main` にあるチームの定義（config/teams/）。キーはチームの名前。"""
        return self._teams()

    # --- 読む ---------------------------------------------------------------

    def visible_to(self, who: Principal) -> list[Team]:
        """見えるチーム。基盤管理者はすべて、ほかの人は、管理者かメンバーのチーム。"""
        names = sorted(self._teams())
        with ThreadPoolExecutor(max_workers=8) as pool:
            teams = list(pool.map(lambda name: self._team(who, name), names))
        return [team for team in teams if team is not None]

    def get(self, who: Principal, name: str) -> Team:
        team = self._team(who, name)
        if team is None:
            raise NotFound(name)
        history = [
            Change(row["At"], row["Who"], row["Action"], row["Person"])
            for row in self._records.rows(_partition(name), limit=HISTORY)
        ]
        return replace(team, history=history)

    def may_change(self, who: Principal, name: str) -> bool:
        """この人が、このチームの定義を変える申請を出せるか（チームの管理者と基盤管理者）。"""
        if not re.fullmatch(config.TEAM_NAME, name):
            return False
        team = self._team(who, name)
        return team is not None and team.manageable

    def unknown(self, people: list[str]) -> list[str]:
        """サインインの名前（か、オブジェクト ID）のうち、テナントにいない人。

        Graph を読めなければ、分からないので空。
        """
        try:
            return [name for name in people if not self._admin(name).id]
        except GraphError as error:
            log.warning("テナントの人を確かめられませんでした: %s", error)
            return []

    def sign_in_name(self, who: Principal) -> str:
        """この人の、テナントでのサインインの名前（UPN）。チームの管理者は、これで書く。

        個人の Microsoft アカウントと、招待された人は、サインインに使うアドレスと UPN が違う
        （UPN は `…#EXT#@…`）。アドレスのままでは「テナントにいません」になるので、Graph で読む。
        読めなければ、サインインに使ったアドレスを返す。
        """
        try:
            found = self._graph.get_or_none(
                f"users/{quote(who.object_id)}", **{"$select": "userPrincipalName"}
            )
        except GraphError as error:
            log.warning("サインインの名前を確かめられませんでした: %s", error)
            found = None
        return str(found["userPrincipalName"]) if found else who.email

    def candidates(self, who: Principal, name: str, text: str) -> list[Person]:
        """メンバーに足せる人を、名前、サインインの名前、メールの頭で探す。"""
        self._manageable(who, name)
        text = text.strip()
        if len(text) < 2:
            return []
        quoted = text.replace("'", "''")
        found = self._graph.get(
            "users",
            **{
                "$filter": " or ".join(
                    f"startswith({item},'{quoted}')"
                    for item in ("displayName", "userPrincipalName", "mail")
                ),
                "$select": PERSON_SELECT,
                "$top": str(CANDIDATES),
            },
        )
        return [_person(item) for item in found.get("value", [])]

    def _team(self, who: Principal, name: str) -> Team | None:
        definition = self._teams().get(name)
        if definition is None:
            return None
        group_id = self._group_id(name)
        admins = [self._admin(upn) for upn in definition.get("admins", [])]
        members = self._members(group_id) if group_id else []
        runs = any(person.id == who.object_id for person in admins)
        manageable = who.admin or runs
        if not manageable and all(person.id != who.object_id for person in members):
            return None
        you = "team-admin" if runs else "platform-admin" if who.admin else "member"
        return Team(
            name=name,
            display_name=str(definition.get("display_name", name)),
            description=str(definition.get("description", "")),
            group_id=group_id,
            group_name=naming.team_group_name(self._platform, name),
            admins=admins,
            members=members,
            applications=[
                self._application(name, item) for item in definition.get("applications", [])
            ],
            grants=self._grants(name),
            manageable=manageable,
            you=you,
        )

    def _group_id(self, name: str) -> str:
        unique = naming.team_group_name(self._platform, name)

        def load() -> str:
            found = self._graph.get_or_none(f"groups(uniqueName='{unique}')", **{"$select": "id"})
            return str(found["id"]) if found else ""

        return str(self._cache.get(("group", name), load))

    def _members(self, group_id: str) -> list[Person]:
        def load() -> list[Person]:
            found = self._graph.list(
                f"groups/{group_id}/members", **{"$select": PERSON_SELECT, "$top": "999"}
            )
            return [_person(item) for item in found]

        members = {person.id: person for person in self._cache.get(("members", group_id), load)}
        now = self._clock()
        for person_id, (until, present, person) in self._written.get(group_id, {}).items():
            if until <= now:
                continue
            if present:
                members.setdefault(person_id, person)
            else:
                members.pop(person_id, None)
        return sorted(members.values(), key=lambda person: (person.kind != "user", person.name))

    def _admin(self, name: str) -> Person:
        """チームの管理者。定義には、UPN か、オブジェクト ID で書いてある。"""

        def load() -> Person:
            found = self._graph.get_or_none(f"users/{quote(name)}", **{"$select": PERSON_SELECT})
            return _person(found) if found else Person("", name, name)

        person: Person = self._cache.get(("user", name.lower()), load)
        return person

    def _application(self, team: str, definition: Mapping[str, Any]) -> Application:
        unique = naming.application_unique_name(self._platform, team, definition["name"])

        def load() -> str:
            found = self._graph.get_or_none(
                f"applications(uniqueName='{unique}')", **{"$select": "appId"}
            )
            return str(found["appId"]) if found else ""

        return Application(
            name=definition["name"],
            display_name=definition["display_name"],
            client_id=str(self._cache.get(("application", unique), load)),
            credentials=[_credential(item) for item in definition.get("federated_credentials", [])],
            redirect_uris=[
                *definition.get("web_redirect_uris", []),
                *definition.get("spa_redirect_uris", []),
            ],
        )

    def _grants(self, name: str) -> list[Grant]:
        return [
            Grant(landing_zone, str(definition.get("display_name", landing_zone)), access["role"])
            for landing_zone, definition in sorted(self._landing_zones().items())
            if not definition.get("removed", False)
            for access in definition.get("access", [])
            if access.get("team") == name
        ]

    # --- 変える -------------------------------------------------------------

    def add(self, who: Principal, name: str, person_id: str) -> Team:
        team = self._manageable(who, name)
        person = self._graph.get_or_none(f"users/{quote(person_id)}", **{"$select": PERSON_SELECT})
        if person is None:
            raise NotFound(person_id)
        found = _person(person)
        if all(member.id != found.id for member in team.members):
            body = {"@odata.id": f"{GRAPH_ENDPOINT}/directoryObjects/{found.id}"}
            try:
                self._graph.post(f"groups/{team.group_id}/members/$ref", body)
            except GraphError as error:
                if not _already_member(error):
                    raise _refused(error) from error
            self._wrote(who, name, team.group_id, found, present=True)
        return self.get(who, name)

    def remove(self, who: Principal, name: str, person_id: str) -> Team:
        team = self._manageable(who, name)
        found = next((member for member in team.members if member.id == person_id), None)
        if found is None:
            raise NotFound(person_id)
        try:
            self._graph.delete(f"groups/{team.group_id}/members/{found.id}/$ref")
        except GraphError as error:
            if error.status_code == 404:
                # 足したばかりのメンバーは、Graph がまだ見つけられない（1 分ほど）。
                raise NotReady(
                    t(
                        "足したばかりのメンバーは、まだ外せません。"
                        "1 分ほど待って、もう一度試してください。",
                        "A member who was just added cannot be removed yet. Wait about a minute "
                        "and try again.",
                    )
                ) from error
            raise _refused(error) from error
        self._wrote(who, name, team.group_id, found, present=False)
        return self.get(who, name)

    def enroll(self, who: Principal, name: str, person: Person) -> bool:
        """申請で作った人を、チームに入れる。`who` は、履歴に残す人（受け取った人か、承認した人）。

        入れられなければ False（チームの管理者が、チームの画面から足せる）。
        """
        group_id = self._group_id(name)
        if not group_id:
            return False
        body = {"@odata.id": f"{GRAPH_ENDPOINT}/directoryObjects/{person.id}"}
        for attempt in range(1, ENROLL_TRIES + 1):
            try:
                self._graph.post(f"groups/{group_id}/members/$ref", body)
            except GraphError as error:
                if _already_member(error):
                    break
                if error.status_code in (400, 404) and attempt < ENROLL_TRIES:
                    self._sleep(ENROLL_WAIT)
                    continue
                log.warning("作った人を、チーム %s に入れられませんでした: %s", name, error)
                return False
            break
        self._wrote(who, name, group_id, person, present=True)
        return True

    def _manageable(self, who: Principal, name: str) -> Team:
        team = self._team(who, name)
        if team is None:
            raise NotFound(name)
        if not team.manageable:
            raise NotAllowed(name)
        if not team.group_id:
            raise NotReady(
                t(
                    "このチームのグループは、まだ Entra ID にありません。"
                    "チームを足した申請が適用されるまで、待ってください。",
                    "The group of this team is not in Entra ID yet. Wait until the request that "
                    "added the team is applied.",
                )
            )
        return team

    def _wrote(
        self, who: Principal, name: str, group_id: str, person: Person, *, present: bool
    ) -> None:
        self._written.setdefault(group_id, {})[person.id] = (
            self._clock() + SHOWN_FOR,
            present,
            person,
        )
        now = self._wall()
        self._records.add(
            _partition(name),
            newest_first(now),
            {
                "At": datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
                "Who": who.name,
                "WhoId": who.object_id,
                "Action": "added" if present else "removed",
                "Person": _label(person),
                "PersonId": person.id,
            },
        )


def _partition(name: str) -> str:
    """変更の履歴を置く、記録の区切り。チームごと。"""
    return f"team-{name}"


def _label(person: Person) -> str:
    return person.name if person.upn in ("", person.name) else f"{person.name}（{person.upn}）"


def _person(item: Mapping[str, Any]) -> Person:
    kind = str(item.get("@odata.type", "#microsoft.graph.user")).rsplit(".", 1)[-1]
    upn = str(item.get("userPrincipalName") or item.get("mail") or "")
    return Person(str(item["id"]), str(item.get("displayName") or upn or item["id"]), upn, kind)


def _credential(item: Mapping[str, Any]) -> str:
    if "github" in item:
        github = item["github"]
        return t(
            f"GitHub Actions: {github['repository']} の環境 {github['environment']}",
            f"GitHub Actions: environment {github['environment']} of {github['repository']}",
        )
    return t(
        f"マネージド ID: {item['managed_identity']}",
        f"Managed identity: {item['managed_identity']}",
    )


def _already_member(error: GraphError) -> bool:
    """足そうとした人が、もうメンバーだった。Graph は 400 で断るが、望んだ状態にはなっている。"""
    return error.status_code == 400 and "already exist" in error.message


def _refused(error: GraphError) -> Exception:
    if error.status_code in (403, 404):
        # 作った直後のグループは、所有者の反映が追いつかず、断られることがある。
        return NotReady(
            t(
                "Entra ID が、ポータルに、このグループを変えさせません。グループを作った直後なら、"
                "1 分ほど待って、もう一度試してください。"
                "続くときは、基盤管理者に知らせてください。",
                "Entra ID does not let the portal change this group. If the group was just "
                "created, wait about a minute and try again. If it continues, tell a platform "
                "administrator.",
            )
        )
    return error
