"""単体テストの共通部品。Azure には接続しない。"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from alzkit import config, library
from alzkit.arm import ArmWriter
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzportal import demo_config

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repository() -> RepoPaths:
    """このリポジトリそのもの。設定が正しいことや、文書を確かめるテストに使う。"""
    return RepoPaths(REPO_ROOT)


@pytest.fixture(scope="session")
def sample_repo(tmp_path_factory: pytest.TempPathFactory) -> RepoPaths:
    """このリポジトリの、設定（config/）と、設定から作るもの（lib/）だけを見本にしたもの。

    ほかは、このリポジトリのものを指す。
    """
    root = tmp_path_factory.mktemp("sample")
    for path in REPO_ROOT.iterdir():
        if path.name not in ("config", "lib"):
            (root / path.name).symlink_to(path)
    shutil.copytree(REPO_ROOT / "lib", root / "lib")
    demo_config.sample_repo(RepoPaths(REPO_ROOT), root)
    paths = RepoPaths(root)
    library.generate(paths)
    return paths


@pytest.fixture
def repo(sample_repo: RepoPaths) -> RepoPaths:
    """見本の設定を持つリポジトリ。読むだけのテストに使う。

    リポジトリの設定（テナント、リージョン、払い出しの定義など）は、写した人ごとに違い、運用でも
    変わる。どの設定でも同じ結果になるよう、テストは見本の設定で動く。
    """
    return sample_repo


@pytest.fixture
def scratch_repo(sample_repo: RepoPaths, tmp_path: Path) -> RepoPaths:
    """見本の設定を持つ、作業用のリポジトリ。書き換えるテストに使う。"""
    for name in ("config", "schemas", "lib"):
        shutil.copytree(sample_repo.root / name, tmp_path / name)
    (tmp_path / "docs").mkdir()
    return RepoPaths(tmp_path)


SETTINGS = (
    "regions",
    "reservations",
    "custom_dns_suffixes",
    "budgets",
    "contacts",
    "notifications",
    "agents",
    "purchases",
    "ai_models",
    "tags",
    "profile",
    "toggles",
    "benchmark_exemptions",
    "firewall_rules",
    "dns_forwarding_rules",
)
"""基盤全体の入力のうち、settings.yaml に置く項目。ほかは platform.yaml。"""


@pytest.fixture
def edit_platform(scratch_repo: RepoPaths) -> Callable[[Callable[[dict[str, Any]], None]], None]:
    """作業用リポジトリの、基盤全体の入力を書き換える。

    書き換える側には、2 つのファイル（platform.yaml と settings.yaml）を合わせたものを渡す。
    """

    def edit(change: Callable[[dict[str, Any]], None]) -> None:
        platform_path = scratch_repo.config / config.PLATFORM_FILE
        settings_path = scratch_repo.config / config.SETTINGS_FILE
        data = config.read_yaml(platform_path) | config.read_yaml(settings_path)
        change(data)
        settings = {key: data.pop(key) for key in SETTINGS if key in data}
        platform_path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        settings_path.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")

    return edit


class FakeToken:
    token = "token"
    expires_on = 2**62


class FakeCredential:
    def get_token(self, *scopes: str) -> FakeToken:
        return FakeToken()


class FakeArm:
    """メモリ上の Azure Resource Manager。PUT したものを GET で返す。"""

    _PROVIDER = re.compile(
        r"^(/subscriptions/[^/]+|/providers/Microsoft.Management/managementGroups/[^/]+)"
        r"/providers/[^/]+(/register)?$"
    )

    def __init__(self) -> None:
        self.resources: dict[str, dict[str, Any]] = {}
        self.registered: set[str] = set()
        self.requests: list[httpx.Request] = []
        self.billing_scopes: set[str] = set()
        """請求先（小文字）。"""
        self.billing_assignments: list[dict[str, Any]] = []
        self.billing_refusals = 0
        """請求のロールの割り当てを断る残りの回数。作ったばかりの ID が、まだ見えない間。"""
        self.refusals: dict[str, int] = {}
        """ID（小文字）ごとの、削除を断る残りの回数。"""
        self.rows: list[dict[str, Any]] = []
        """Resource Graph の答え。"""

    @property
    def writes(self) -> list[httpx.Request]:
        """変える要求。Resource Graph の検索は、POST でも、読むだけ。"""
        return [
            request
            for request in self.requests
            if request.method != "GET" and "Microsoft.ResourceGraph" not in request.url.path
        ]

    def find(self, suffix: str) -> dict[str, Any]:
        """ID の末尾が `suffix` のリソース。ちょうど 1 つあること。"""
        found = [value for key, value in self.resources.items() if key.endswith(suffix.lower())]
        assert len(found) == 1, f"{suffix}: {len(found)} 件"
        return found[0]

    def descendants(self, group: str) -> list[dict[str, Any]]:
        """管理グループの下にあるサブスクリプション（PUT で関連付けたもの）と、子の管理グループ。"""
        prefix = f"{group.lower()}/subscriptions/"
        subscriptions = [
            {
                "name": key.removeprefix(prefix),
                "type": "Microsoft.Management/managementGroups/subscriptions",
                "properties": {"parent": {"id": group}, "displayName": key.removeprefix(prefix)},
            }
            for key in self.resources
            if key.startswith(prefix)
        ]
        children = [
            {"name": item["name"], "type": "Microsoft.Management/managementGroups"}
            for key, item in self.resources.items()
            if key.count("/") == 4
            and key.startswith("/providers/microsoft.management/managementgroups/")
            and item["properties"]["details"]["parent"]["id"].lower() == group.lower()
        ]
        return subscriptions + children

    def _children(self, key: str) -> list[dict[str, Any]] | None:
        """一覧の答え。ロールの割り当ては、範囲の中（下の階層を含む）のもの全部。"""
        parent, kind = key.rsplit("/", 1)
        if kind == "roleassignments":
            scope = parent.removesuffix("/providers/microsoft.authorization")
            return [
                item
                for name, item in self.resources.items()
                if name.startswith(f"{scope}/") and "/roleassignments/" in name
            ]
        if kind in ("policyassignments", "policysetdefinitions", "policydefinitions"):
            # その範囲に直接あるもの（atExactScope）。
            return [item for name, item in self.resources.items() if name.startswith(f"{key}/")]
        if kind in ("userassignedidentities", "projects"):
            return [
                item
                for name, item in self.resources.items()
                if name.startswith(f"{key}/") and "/" not in name.removeprefix(f"{key}/")
            ]
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        key = path.lower()

        if self._PROVIDER.match(path):
            if request.method == "POST":
                self.registered.add(key.removesuffix("/register"))
                return httpx.Response(200, json={})
            state = "Registered" if key in self.registered else "NotRegistered"
            return httpx.Response(200, json={"registrationState": state})

        if request.method == "GET" and key.endswith("/descendants"):
            group = key.removesuffix("/descendants")
            if group not in self.resources:
                return httpx.Response(404, json={"error": {"code": "NotFound"}})
            return httpx.Response(200, json={"value": self.descendants(group)})

        if any(key.startswith(f"{scope}/") for scope in self.billing_scopes):
            return self._billing(request, path)

        if key == "/providers/microsoft.resourcegraph/resources":
            return httpx.Response(200, json={"data": self.rows})

        if request.method == "GET":
            if (found := self._children(key)) is not None:
                return httpx.Response(200, json={"value": found})
            if key not in self.resources:
                return httpx.Response(404, json={"error": {"code": "ResourceNotFound"}})
            return httpx.Response(200, json=self.resources[key])

        if request.method == "DELETE":
            if self.refusals.get(key):
                self.refusals[key] -= 1
                return httpx.Response(403, json={"error": {"code": "RequestDisallowedByPolicy"}})
            # 中にあるものも、一緒に消える。
            for name in [name for name in self.resources if f"{name}/".startswith(f"{key}/")]:
                del self.resources[name]
            return httpx.Response(200)

        if request.method == "PUT":
            created = key not in self.resources
            resource = {"id": path, "name": path.rsplit("/", 1)[-1], **json.loads(request.content)}
            if "/userassignedidentities/" in key and "/federatedidentitycredentials/" not in key:
                resource["properties"] = {
                    "principalId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"principal:{key}")),
                    "clientId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"client:{key}")),
                }
            if resource.get("identity", {}).get("type") == "SystemAssigned":
                # システム割り当てのマネージド ID。Azure が作り、ID を返す。
                principal = str(uuid.uuid5(uuid.NAMESPACE_URL, f"principal:{key}"))
                resource["identity"] = {**resource["identity"], "principalId": principal}
            if re.fullmatch(r"/subscriptions/[^/]+/resourcegroups/[^/]+", key):
                resource["properties"] = {"provisioningState": "Succeeded"}
            if moved := re.fullmatch(r"(/providers/[^/]+/managementgroups/)[^/]+(/subs.+)", key):
                # サブスクリプションが入る管理グループは、1 つだけ。
                for name in [name for name in self.resources if name.endswith(moved[2])]:
                    del self.resources[name]
            if "/managedenvironments/" in key:
                # 環境ごとに決まるドメイン。Azure が決める。
                resource["properties"]["defaultDomain"] = "fake-0a1b2c3d.japaneast.example.io"
            self.resources[key] = resource
            return httpx.Response(201 if created else 200, json=resource)

        return httpx.Response(405)

    def _billing(self, request: httpx.Request, path: str) -> httpx.Response:
        """請求先のロール。請求のロールの仕組みは、Azure のロールとは別にある。"""
        if request.method == "DELETE":
            self.billing_assignments.pop(int(path.rsplit("/", 1)[-1]))
            return httpx.Response(200)
        scope, kind = path.rsplit("/", 1)
        if kind == "billingRoleDefinitions":
            names = {"owner": "Invoice section owner", "creator": "Azure subscription creator"}
            found = [
                {"id": f"{scope}/{kind}/{name}", "properties": {"roleName": title}}
                for name, title in names.items()
            ]
            return httpx.Response(200, json={"value": found})
        if kind == "billingRoleAssignments":
            assert request.method == "GET"
            found = [
                {"id": f"{path}/{index}", "properties": item}
                for index, item in enumerate(self.billing_assignments)
            ]
            return httpx.Response(200, json={"value": found})
        # 企業契約（EA）は、名前を決めて PUT する。ほかの契約は、POST で頼む。
        enterprise = "/enrollmentaccounts/" in scope.lower()
        if enterprise and request.method == "GET":
            return httpx.Response(200, json={})
        assert request.method == ("PUT" if enterprise else "POST")
        assert (scope.rsplit("/", 1)[-1] if enterprise else kind) == (
            "billingRoleAssignments" if enterprise else "createBillingRoleAssignment"
        )
        if self.billing_refusals:
            self.billing_refusals -= 1
            return httpx.Response(400, json={"error": {"code": "PrincipalNotFound"}})
        body = json.loads(request.content)
        self.billing_assignments.append(body["properties"] if enterprise else body)
        return httpx.Response(200, json={})


class FakeGraph:
    """メモリ上の Microsoft Graph。種まきが使う操作だけを持つ。"""

    ME = "99999999-9999-9999-9999-999999999999"
    MICROSOFT_GRAPH_ID = "00000000-aaaa-bbbb-cccc-000000000003"
    # Microsoft Graph のアプリケーションの権限（アプリロール）。ID は、名前から決める。
    GRAPH_ROLES = (
        "Application.Read.All",
        "Application.ReadWrite.OwnedBy",
        "Directory.Read.All",
        "Group.Create",
        "Group.ReadBasic.All",
        "User.Create",
        "User.Invite.All",
        "User.ReadBasic.All",
    )

    def __init__(self) -> None:
        self.applications: dict[str, dict[str, Any]] = {}
        self.principals: dict[str, dict[str, Any]] = {}
        self.role_assignments: list[dict[str, Any]] = []
        # ID（サービスプリンシパル）ごとの、アプリケーションの権限の割り当て。
        self.app_role_assignments: dict[str, list[dict[str, Any]]] = {}
        self.grants: list[dict[str, Any]] = []
        # 作ったばかりのテナントの既定（だれでも、グループやアプリの登録を作れる）。
        # beta にしかない項目があるので、beta でだけ答える。
        self.authorization_policy: dict[str, Any] = {
            "id": "authorizationPolicy",
            "allowInvitesFrom": "everyone",
            "defaultUserRolePermissions": {
                "allowedToCreateAgentIdentityBlueprints": True,
                "allowedToCreateApps": True,
                "allowedToCreateSecurityGroups": True,
                "allowedToCreateTenants": True,
                "allowedToReadOtherUsers": True,
            },
        }
        self.deleted: set[str] = set()
        """削除済みの項目の ID。"""
        self.left: dict[str, dict[str, Any]] = {}
        """削除済みの項目に残った、チームのグループとアプリの登録。ID => 種類、名前。"""
        self.agent_objects: dict[str, dict[str, Any]] = {}
        """エージェントの ID とブループリント。Graph のパス => 中身。"""
        self.requests: list[httpx.Request] = []

    @classmethod
    def graph_role_id(cls, value: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"graph-role:{value}"))

    def permissions(self, principal_id: str) -> set[str]:
        """ID が持つ Microsoft Graph の権限の名前。"""
        names = {self.graph_role_id(value): value for value in self.GRAPH_ROLES}
        return {
            names[item["appRoleId"]]
            for item in self.app_role_assignments.get(principal_id, [])
            if item["resourceId"] == self.MICROSOFT_GRAPH_ID
        }

    @property
    def writes(self) -> list[httpx.Request]:
        return [request for request in self.requests if request.method != "GET"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/v1.0")
        body = json.loads(request.content) if request.content else {}
        missing = httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})

        if path in ("/applications", "/servicePrincipals") and request.method == "GET":
            prefix = re.fullmatch(
                r"startswith\(displayName,'([^']+)'\)", request.url.params["$filter"]
            )
            assert prefix
            found = [
                item
                for name, item in self.agent_objects.items()
                if name.startswith(f"{path}/") and item["displayName"].startswith(prefix[1])
            ]
            return httpx.Response(200, json={"value": found})
        if path in self.agent_objects:
            assert request.method == "DELETE"
            del self.agent_objects[path]
            return httpx.Response(204)
        if match := re.fullmatch(r"/applications\(uniqueName='([^']+)'\)", path):
            return self._keyed(request, self.applications, match[1], body, missing, with_app=True)
        if match := re.fullmatch(r"/applications/([^/]+)", path):
            assert request.method == "DELETE"
            key = next(name for name, item in self.applications.items() if item["id"] == match[1])
            del self.applications[key]
            self.deleted.add(match[1])
            return httpx.Response(204)
        if match := re.fullmatch(r"/directory/deletedItems/microsoft\.graph\.(\w+)", path):
            prefix = re.fullmatch(
                r"startswith\(uniqueName,'([^']+)'\)", request.url.params["$filter"]
            )
            if prefix:
                found = [
                    {"id": key, "uniqueName": item["uniqueName"]}
                    for key, item in sorted(self.left.items())
                    if item["kind"] == match[1] and item["uniqueName"].startswith(prefix[1])
                ]
            else:
                found = [{"id": item} for item in sorted(self.deleted)]
            return httpx.Response(200, json={"value": found})
        if match := re.fullmatch(r"/directory/deletedItems/([^/]+)", path):
            if match[1] in self.left:
                assert request.method == "DELETE"
                del self.left[match[1]]
                return httpx.Response(204)
            if match[1] not in self.deleted:
                return missing
            if request.method == "DELETE":
                self.deleted.remove(match[1])
                return httpx.Response(204)
            return httpx.Response(200, json={"id": match[1]})
        if match := re.fullmatch(r"/servicePrincipals\(appId='([^']+)'\)", path):
            if match[1] == "00000003-0000-0000-c000-000000000000":
                roles = [
                    {"id": self.graph_role_id(value), "value": value} for value in self.GRAPH_ROLES
                ]
                return httpx.Response(200, json={"id": self.MICROSOFT_GRAPH_ID, "appRoles": roles})
            return self._keyed(request, self.principals, match[1], body, missing, with_app=False)
        if path == "/servicePrincipals" and request.method == "POST":
            # 外のアプリ（ARM MCP サーバーなど）を、テナントに入れる。
            principal = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"object:{body['appId']}"))}
            self.principals[body["appId"]] = principal | body
            return httpx.Response(201, json=self.principals[body["appId"]])
        if path == "/me":
            return httpx.Response(200, json={"id": self.ME})
        if match := re.fullmatch(
            r"/servicePrincipals/([^/]+)/appRoleAssignments(?:/([^/]+))?", path
        ):
            held = self.app_role_assignments.setdefault(match[1], [])
            if request.method == "POST":
                held.append({"id": f"assignment-{uuid.uuid4()}", **body})
                return httpx.Response(201, json=held[-1])
            if request.method == "DELETE":
                held[:] = [item for item in held if item["id"] != match[2]]
                return httpx.Response(204)
            return httpx.Response(200, json={"value": held})
        if request.url.path == "/beta/policies/authorizationPolicy/authorizationPolicy":
            if request.method == "PATCH":
                _merge(self.authorization_policy, body)
                return httpx.Response(204)
            return httpx.Response(200, json=self.authorization_policy)
        if path.endswith("/appRoleAssignedTo"):
            if request.method == "POST":
                self.role_assignments.append(body)
                return httpx.Response(201, json=body)
            return httpx.Response(200, json={"value": self.role_assignments})
        if path == "/oauth2PermissionGrants":
            if request.method == "POST":
                grant = {"id": f"grant-{len(self.grants)}", **body}
                self.grants.append(grant)
                return httpx.Response(201, json=grant)
            wanted = request.url.params["$filter"]
            found = [grant for grant in self.grants if f"'{grant['clientId']}'" in wanted]
            return httpx.Response(200, json={"value": found})
        if match := re.fullmatch(r"/oauth2PermissionGrants/([^/]+)", path):
            next(grant for grant in self.grants if grant["id"] == match[1]).update(body)
            return httpx.Response(204)
        return httpx.Response(405)

    def _keyed(
        self,
        request: httpx.Request,
        store: dict[str, dict[str, Any]],
        key: str,
        body: dict[str, Any],
        missing: httpx.Response,
        *,
        with_app: bool,
    ) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=store[key]) if key in store else missing
        if request.method != "PATCH":
            return httpx.Response(405)
        if key not in store:
            if request.headers.get("Prefer") != "create-if-missing":
                return missing
            store[key] = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"object:{key}"))}
            if with_app:
                store[key]["appId"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"app:{key}"))
        store[key].update(body)
        # Entra ID は、アプリロールに自分の項目を足して返す。
        for role in store[key].get("appRoles", []):
            role["origin"] = "Application"
        return httpx.Response(204)


def _merge(target: dict[str, Any], patch: dict[str, Any]) -> None:
    """Graph の PATCH と同じく、書いた項目だけを上書きする。"""
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


@pytest.fixture
def fake_arm() -> FakeArm:
    return FakeArm()


@pytest.fixture
def fake_graph() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def credential() -> FakeCredential:
    return FakeCredential()


@pytest.fixture
def graph(fake_graph: FakeGraph) -> Iterator[GraphClient]:
    transport = httpx.MockTransport(fake_graph.handler)
    with GraphClient(FakeCredential(), transport=transport) as client:
        yield client


@pytest.fixture
def arm_writer(fake_arm: FakeArm) -> Iterator[ArmWriter]:
    sleeps: list[float] = []
    with ArmWriter(
        FakeCredential(), transport=httpx.MockTransport(fake_arm.handler), sleep=sleeps.append
    ) as writer:
        yield writer
