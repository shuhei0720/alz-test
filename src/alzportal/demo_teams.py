"""見本のデータのうち、Entra ID のチーム。

Microsoft Graph の代わりに、グループ、人、アプリの登録に答える。

人は、見本の役（demo_personas.PERSONAS）に、チームのメンバー役の何人かを足したもの。申請で作った
アカウントも足す。
グループとアプリの登録は、見本の GitHub の `main` にあるチームの定義から、あるものとして答える
（本物では、`entra` スタックが作る）。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from alzkit import naming
from alzkit.config import Platform
from alzportal import demo_access
from alzportal.demo_http import json_response


def _teams() -> dict[str, dict[str, Any]]:
    """チームの定義（config/teams/ に当たるもの）。見本の GitHub の `main` に、はじめからある。

    利用者の申請の中身なので、訳さない。
    """
    return {
        "sales-portal": {
            "display_name": "営業ポータルの開発チーム",
            "description": "営業ポータルを作り、運用する。",
            "admins": ["sato@example.com"],
            "applications": [
                {
                    "name": "web",
                    "display_name": "営業ポータル",
                    "web_redirect_uris": [
                        "https://sales-portal.contoso.example/.auth/login/aad/callback"
                    ],
                    "federated_credentials": [
                        {
                            "name": "github-production",
                            "github": {
                                "repository": "contoso/sales-portal",
                                "environment": "production",
                            },
                        }
                    ],
                }
            ],
        },
        "recruit": {
            "display_name": "採用サイトのチーム",
            "description": "採用サイトを作り、運用する。",
            "admins": ["suzuki@example.com"],
        },
    }


def _people() -> list[tuple[str, str, str]]:
    """Entra ID にいる人。(オブジェクト ID, 表示名, サインインの名前)。名前は、訳さない。"""
    return [
        ("11111111-1111-4111-8111-111111111111", "佐藤 花子", "sato@example.com"),
        ("22222222-2222-4222-8222-222222222222", "鈴木 一郎", "suzuki@example.com"),
        ("33333333-3333-4333-8333-333333333333", "田中 恵", "tanaka@example.com"),
        ("44444444-4444-4444-8444-444444444444", "山田 太郎", "yamada@example.com"),
        ("55555555-5555-4555-8555-555555555555", "高橋 健", "takahashi@example.com"),
        ("66666666-6666-4666-8666-666666666666", "伊藤 さくら", "ito@example.com"),
        ("77777777-7777-4777-8777-777777777777", "渡辺 翔", "watanabe@example.com"),
        ("88888888-8888-4888-8888-888888888888", "中村 由美", "nakamura@example.com"),
    ]


TEAMS = _teams()
PEOPLE = _people()

# はじめのメンバー。チームの名前から、オブジェクト ID。
MEMBERS = {
    "sales-portal": [
        "11111111-1111-4111-8111-111111111111",
        "55555555-5555-4555-8555-555555555555",
        "66666666-6666-4666-8666-666666666666",
    ],
    "recruit": [
        "22222222-2222-4222-8222-222222222222",
        "77777777-7777-4777-8777-777777777777",
    ],
}

_UNIQUE = re.compile(r"^(groups|applications)\(uniqueName='([^']+)'\)$")
_APP_ID = re.compile(r"^servicePrincipals\(appId='([^']+)'\)$")
_MEMBERS = re.compile(r"^groups/([0-9a-f-]+)/members(?:/([0-9a-f-]+))?(/\$ref)?$")
_STARTS = re.compile(r"startswith\((\w+),'((?:[^']|'')*)'\)")
_EQUALS = re.compile(r"^(\w+) eq '((?:[^']|'')*)'$")
_IDS = re.compile(r"^id in \((.*)\)$")
_FIELDS = ("displayName", "userPrincipalName", "mail")
_TAKEN = "Another object with the same value for property userPrincipalName already exists."


def object_id(kind: str, name: str) -> str:
    """名前から決まる、見本のオブジェクト ID。"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"alzportal-demo/{kind}/{name}"))


class DemoGraph:
    def __init__(self, platform: Platform, teams: Callable[[], Mapping[str, Any]]) -> None:
        self._platform = platform
        self._teams = teams
        self.members: dict[str, list[str]] = {}
        """チームのグループのメンバー。チームの名前から、オブジェクト ID。"""
        self.created: set[str] = set()
        """グループを作ったチーム。はじめからあるチームと、申請が適用されたチーム。"""
        self.registered: set[str] = set()
        """作ったアプリの登録（一意な名前）。はじめからあるものと、申請が適用されたもの。"""
        self.not_created: set[str] = set()
        """定義はあるが、グループがまだない（申請が適用されていない）チーム。テストが使う。"""
        self.not_owned: set[str] = set()
        """ポータルの ID が所有者でないグループのチーム。メンバーを変えようとすると、断る。"""
        self.people: list[dict[str, Any]] = []
        """テナントにいる人。はじめの人と、申請で作った人。"""
        self.lag = 0
        """メンバーを足すのを、あと何回、見つからないとして断るか（作った直後の人）。テストが使う。"""
        self.reset()

    def reset(self) -> None:
        self.members = {name: list(ids) for name, ids in MEMBERS.items()}
        self.created = set(TEAMS)
        self.registered = {
            naming.application_unique_name(self._platform, team, application["name"])
            for team, definition in TEAMS.items()
            for application in definition.get("applications", [])
        }
        self.not_created = set()
        self.not_owned = set()
        self.people = [_user(*person) for person in PEOPLE]
        self.lag = 0

    def applied(self, team: str, definition: Mapping[str, Any]) -> None:
        """チームの定義の申請が、適用された（entra スタックが、グループとアプリの登録を作った）。"""
        self.created.add(team)
        self.registered |= {
            naming.application_unique_name(self._platform, team, application["name"])
            for application in definition.get("applications", [])
        }

    def team_members(self, team: str) -> set[str]:
        return set(self.members.get(team, []))

    def team_groups(self) -> dict[str, str]:
        """あるチームのグループ。チームの名前から、オブジェクト ID。"""
        return {team: group_id for group_id, team in self._groups().items()}

    def application_principals(self) -> dict[str, str]:
        """あるアプリの登録のサービスプリンシパル。<チーム>/<アプリ> から、オブジェクト ID。"""
        return {
            f"{team}/{application['name']}": object_id("servicePrincipal", unique)
            for team, application, unique in self._applications()
        }

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _applications(self) -> list[tuple[str, Mapping[str, Any], str]]:
        """あるアプリの登録。チームの名前、アプリの定義、一意な名前。"""
        found = []
        for team, definition in self._teams().items():
            for application in definition.get("applications", []):
                unique = naming.application_unique_name(self._platform, team, application["name"])
                if unique in self.registered:
                    found.append((team, application, unique))
        return found

    def _groups(self) -> dict[str, str]:
        """あるグループ。オブジェクト ID から、チームの名前。"""
        return {
            object_id("group", name): name
            for name in self._teams()
            if name in self.created and name not in self.not_created
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1.0/")
        if found := _UNIQUE.fullmatch(path):
            return self._by_unique_name(found[1], found[2])
        if found := _MEMBERS.fullmatch(path):
            return self._member(request, found[1], found[2], bool(found[3]))
        if path == "users" and request.method == "POST":
            return self._create(json.loads(request.content))
        if found := _APP_ID.fullmatch(path):
            for _, _, unique in self._applications():
                if object_id("application", unique) == found[1]:
                    return json_response({"id": object_id("servicePrincipal", unique)})
            return _missing()
        named = _EQUALS.fullmatch(request.url.params.get("$filter", ""))
        if path == "servicePrincipals" and named and named[1] == "displayName":
            wanted = named[2].replace("''", "'")
            return json_response(
                {"value": [item for item in self._all(path) if item["displayName"] == wanted]}
            )
        found = _IDS.fullmatch(request.url.params.get("$filter", ""))
        if found and path in ("users", "groups", "servicePrincipals"):
            wanted = set(re.findall(r"'([0-9a-f-]+)'", found[1]))
            return json_response(
                {"value": [item for item in self._all(path) if item["id"] in wanted]}
            )
        if path == "users":
            return json_response({"value": self._search(request.url.params)})
        if path.startswith("users/"):
            person = self._person(path.removeprefix("users/"))
            return json_response(person) if person else _missing()
        return _missing()

    def _all(self, collection: str) -> list[dict[str, Any]]:
        """`id in (...)` で引ける、人、グループ、サービスプリンシパル（権限の台帳が使う）。"""
        if collection == "users":
            return self.people
        if collection == "groups":
            return [
                {
                    "id": group_id,
                    "displayName": naming.team_group_name(self._platform, team),
                    "uniqueName": naming.team_group_name(self._platform, team),
                }
                for group_id, team in self._groups().items()
            ]
        # チームのアプリの登録のサービスプリンシパル（entra スタックが作る）。
        applications = [
            {
                "id": object_id("servicePrincipal", unique),
                "displayName": application["display_name"],
                "servicePrincipalType": "Application",
                "appOwnerOrganizationId": self._platform.tenant_id,
                "alternativeNames": [],
            }
            for _, application, unique in self._applications()
        ]
        return [*demo_access.service_principals(self._platform), *applications]

    def _by_unique_name(self, collection: str, unique: str) -> httpx.Response:
        if collection == "groups":
            for group_id, team in self._groups().items():
                if naming.team_group_name(self._platform, team) == unique:
                    return json_response({"id": group_id})
            return _missing()
        for team, definition in self._teams().items():
            for application in definition.get("applications", []):
                name = naming.application_unique_name(self._platform, team, application["name"])
                if name == unique and name in self.registered:
                    return json_response({"appId": object_id("application", name)})
        return _missing()

    def _member(
        self, request: httpx.Request, group_id: str, person_id: str | None, ref: bool
    ) -> httpx.Response:
        team = self._groups().get(group_id)
        if team is None:
            return _missing()
        members = self.members.setdefault(team, [])
        if request.method != "GET" and team in self.not_owned:
            return _error(
                403,
                "Authorization_RequestDenied",
                "Insufficient privileges to complete the operation.",
            )
        if request.method == "GET" and person_id is None:
            people = [self._person(item) for item in members]
            return json_response({"value": [person for person in people if person]})
        if request.method == "POST" and person_id is None and ref:
            added = json.loads(request.content)["@odata.id"].rsplit("/", 1)[1]
            if self.lag:
                self.lag -= 1
                return _error(400, "Request_BadRequest", f"Resource '{added}' does not exist.")
            if added in members:
                return _error(
                    400,
                    "Request_BadRequest",
                    "One or more added object references already exist for the following "
                    "modified properties: 'members'.",
                )
            members.append(added)
            return httpx.Response(204)
        if request.method == "DELETE" and person_id is not None and ref:
            if person_id not in members:
                return _missing()
            members.remove(person_id)
            return httpx.Response(204)
        return _error(405, "Request_BadRequest", "Operation not supported.")

    def _person(self, key: str) -> dict[str, Any] | None:
        for person in self.people:
            if key.lower() in (person["id"], person["userPrincipalName"].lower()):
                return person
        return None

    def _search(self, params: httpx.QueryParams) -> list[dict[str, Any]]:
        query = params.get("$filter", "")
        if found := _EQUALS.fullmatch(query):
            value = found[2].replace("''", "'").lower()
            people = [
                person for person in self.people if str(person[found[1]] or "").lower() == value
            ]
        else:
            terms = [
                (field, text.replace("''", "'").lower())
                for field, text in _STARTS.findall(query)
                if field in _FIELDS
            ]
            people = [
                person
                for person in self.people
                if any(str(person[field] or "").lower().startswith(text) for field, text in terms)
            ]
        return people[: int(params.get("$top", "100"))]

    def _create(self, body: Mapping[str, Any]) -> httpx.Response:
        upn = str(body["userPrincipalName"])
        if self._person(upn):
            return _error(400, "Request_BadRequest", _TAKEN)
        person = _user(object_id("user", upn), str(body["displayName"]), upn)
        self.people.append(person)
        return httpx.Response(201, json=person)


def _user(person_id: str, name: str, upn: str) -> dict[str, Any]:
    return {
        "@odata.type": "#microsoft.graph.user",
        "id": person_id,
        "displayName": name,
        "userPrincipalName": upn,
        "mail": upn,
    }


def _error(status: int, code: str, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def _missing() -> httpx.Response:
    return _error(404, "Request_ResourceNotFound", "Resource not found.")
