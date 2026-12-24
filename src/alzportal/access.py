"""権限の台帳（FR-PRT-33）。

Azure のロールの割り当て（Resource Graph の authorizationresources）を、払い出しごとに並べる。
だれが（相手の名前は Microsoft Graph で引く）、どこで（サブスクリプション、リソースグループ、
リソース、管理グループ）、どのロールを持つかと、だれが付けたものかを出す。ポータルは、台帳を
別に持たない。Azure と払い出しの定義が正。

付けたもの（origin）は、割り当ての名前と相手から決める。

- definition: 払い出しの定義の「使う人」（access）。払い出しのパイプラインが、定義から決まる名前
  （stacks/landing-zones の assignment_namespace の uuidv5）で作る。カスタムの Private DNS ゾーンの
  レコードの権限も、使う人から作る。チームのグループにはチームの名前を、チームのアプリの
  サービスプリンシパルには <チーム>/<アプリ> を添える
- platform: 基盤の IaC。どのスタックと種まきも、割り当ての名前を UUID の版 5（uuidv5）で決める。
  相手が基盤の ID（制御用のサブスクリプションにあるマネージド ID）のものも、ここに入れる
  （サブスクリプションを作った ID に、Azure が所有者を付ける）
- azure: Azure のサービスが付けたもの。ポリシーの割り当てや Defender for Cloud のプランの
  マネージド ID と、Microsoft のアプリ
- manual: それ以外。IaC の外で、だれかが付けたもの。台帳で見つけたいもの

状態は、有効、相手がいない（Entra ID から消えた）、作成待ち（定義にあるが、Azure にまだない）。

見せる範囲は、ほかの台帳と同じ。利用者には、見られるサブスクリプション（と、その払い出しの
カスタムの Private DNS ゾーン）の分。基盤管理者には、すべてと、基盤の管理グループと
サブスクリプションの分（検証用の階層は除く）。管理グループから継承する割り当ては、利用者には出さない
（基盤の ID とポリシーの ID が並ぶだけで、使う人の判断の材料にならない）。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from alzkit import naming, roles
from alzkit.arm import ArmError
from alzkit.config import Platform
from alzkit.graph import GraphClient, GraphError
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.directory import Directory, Subscription

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
ASSIGNMENTS_QUERY = """// alzportal:role-assignments
authorizationresources
| where type =~ 'microsoft.authorization/roleassignments'
| project id = tolower(id), name = tolower(name), scope = tolower(tostring(properties.scope)),
          subscription_id = tolower(subscriptionId),
          role_id = tolower(tostring(split(properties.roleDefinitionId, '/')[-1])),
          principal_id = tolower(tostring(properties.principalId)),
          principal_type = tostring(properties.principalType),
          conditioned = isnotempty(properties.condition),
          created = tostring(properties.createdOn)"""

ROLES_QUERY = """// alzportal:role-definitions
authorizationresources
| where type =~ 'microsoft.authorization/roledefinitions'
| project name = tolower(name), role_name = tostring(properties.roleName),
          custom = tostring(properties.type) =~ 'CustomRole'"""

# だれが付けたものか。
DEFINITION = "definition"
PLATFORM = "platform"
AZURE = "azure"
MANUAL = "manual"

# 状態。
ACTIVE = "active"
ORPHANED = "orphaned"
"""相手が Entra ID にいない（消した人、グループ、ID への割り当てが残っている）。"""
PENDING = "pending"
"""払い出しの定義にあるが、Azure にまだない。"""

# 払い出しのスタックが、ロールの割り当ての名前に使う名前空間（stacks/landing-zones/main.tf）。
LANDING_ZONE_NAMESPACE = uuid.UUID("5b0d1f2e-8a3c-4c61-9f47-2d6e7a9c4b10")
# Microsoft のアプリ（Azure のサービス）を持つテナント。
MICROSOFT_TENANTS = frozenset(
    {"f8cdef31-a31e-4b4a-93e4-5f571e91255a", "72f988bf-86f1-41af-91ab-2d7cd011db47"}
)
# Azure のサービスが作るマネージド ID の、元のリソースの種類。
_SERVICE_IDENTITIES = (
    "/providers/microsoft.authorization/policyassignments/",
    "/providers/microsoft.security/",
)
_ROLES = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}
_COLLECTIONS = {
    "User": ("users", "id,displayName,userPrincipalName"),
    "Group": ("groups", "id,displayName,uniqueName"),
    "ServicePrincipal": (
        "servicePrincipals",
        "id,displayName,servicePrincipalType,appOwnerOrganizationId,alternativeNames",
    ),
}
_CHUNK = 15
"""Graph の `id in (...)` に並べられる数の上限。"""

Graph = Callable[[str], list[dict[str, Any]]]


class Principals:
    """ロールの割り当ての相手（オブジェクト ID）の名前を、Microsoft Graph で引く。

    ポータルの ID の Graph の権限（User.ReadBasic.All、Group.ReadBasic.All、Application.Read.All）で
    読める分だけ。引けなかった相手は、結果に入れない（消えた相手と見分けるのは、呼ぶ側）。
    """

    def __init__(self, graph: GraphClient, *, remember: float = 600.0) -> None:
        self._graph = graph
        self._cache = TtlCache(remember)

    def describe(self, wanted: Mapping[str, str]) -> dict[str, dict[str, Any]] | None:
        """オブジェクト ID と種類から、名前など。Graph から読めなければ None。"""
        found: dict[str, dict[str, Any]] = {}
        for kind, (collection, select) in _COLLECTIONS.items():
            ids = sorted(key for key, value in wanted.items() if value == kind)
            for start in range(0, len(ids), _CHUNK):
                chunk = tuple(ids[start : start + _CHUNK])
                try:
                    items = self._cache.get(
                        (collection, chunk),
                        lambda c=collection, s=select, i=chunk: self._list(c, s, i),
                    )
                except GraphError:
                    return None
                found.update({item["id"].lower(): _person(kind, item) for item in items})
        return found

    def _list(self, collection: str, select: str, ids: Iterable[str]) -> list[dict[str, Any]]:
        quoted = ",".join(f"'{key}'" for key in ids)
        return self._graph.list(collection, **{"$filter": f"id in ({quoted})", "$select": select})


Describe = Callable[[Mapping[str, str]], "dict[str, dict[str, Any]] | None"]


class Access:
    def __init__(
        self,
        platform: Platform,
        directory: Directory,
        graph: Graph,
        describe: Describe,
        *,
        tenant_graph: Graph | None = None,
        remember: float = 3600.0,
    ) -> None:
        """`graph` は、最上位の管理グループの下を検索する。ロールの定義は、組み込みのものが
        テナントの範囲にあるので、範囲を付けない `tenant_graph` で読む（なければ `graph`）。"""
        self._platform = platform
        self._directory = directory
        self._graph = graph
        self._tenant_graph = tenant_graph or graph
        self._describe = describe
        self._roles = TtlCache(remember)

    def ledger(self, principal: Principal) -> dict[str, Any]:
        """権限の台帳。行は、範囲（払い出し、基盤）、払い出しの表示名、スコープ、ロールの順。"""
        definitions = self._directory.definitions()
        visible = {item.id: item for item in self._directory.visible_to(principal)}
        subscriptions = {item.id: item for item in self._directory.all()}
        by_landing_zone = {
            item.landing_zone: item
            for item in subscriptions.values()
            if item.landing_zone in definitions
        }
        try:
            assignments: list[dict[str, Any]] | None = self._graph(ASSIGNMENTS_QUERY)
        except ArmError:
            assignments = None
        custom_group = naming.platform_resources(self._platform)["custom_dns_resource_group_id"]
        zone_prefix = f"{custom_group.lower()}/providers/microsoft.network/privatednszones/"
        zones = {
            f"{zone_prefix}{zone.lower()}": name
            for name, definition in definitions.items()
            for zone in definition.get("private_dns_zones", [])
        }
        expected = {
            name: self._expected(name, definition)
            for name, definition in definitions.items()
            if not definition.get("removed")
        }
        entries = {key: entry for found in expected.values() for key, entry in found.items()}

        rows: list[dict[str, Any]] = []
        for assignment in assignments or []:
            found = subscriptions.get(assignment.get("subscription_id", ""))
            owner = _owner(assignment["scope"], found, zones, by_landing_zone)
            if owner is not None:
                if owner.id not in visible:
                    continue
                row = {"kind": "landing_zone", **_described(visible[owner.id])}
            elif principal.admin and not _canary(self._platform, assignment["scope"]):
                row = {"kind": "platform", **_described(found)}
            else:
                continue
            rows.append(
                {
                    **row,
                    **_scope(assignment["scope"]),
                    "name": assignment["name"],
                    "role_id": assignment["role_id"],
                    "principal": {
                        "id": assignment["principal_id"],
                        "type": assignment["principal_type"],
                    },
                    "conditioned": bool(assignment.get("conditioned")),
                    "created": str(assignment.get("created", ""))[:10],
                    "entry": entries.get(assignment["name"]),
                }
            )
        # 定義にあって、Azure にまだないもの。Azure が読めないときは、出さない
        # （何もかも作成待ちになる）。
        if assignments is not None:
            made = {item["name"] for item in assignments}
            for name, found_entries in expected.items():
                item = by_landing_zone.get(name)
                if item is None or item.id not in visible:
                    continue
                for key, entry in found_entries.items():
                    # カスタムの DNS ゾーンの権限は、ゾーンができてから作る。ゾーンの台帳で見る。
                    if key not in made and not entry["zone"]:
                        rows.append(_waiting(visible[item.id], key, entry))

        named = self._name(rows)
        rows.sort(key=_order)
        return {"assignments": rows, "available": assignments is not None, "named": named}

    def _expected(self, name: str, definition: Mapping[str, Any]) -> dict[str, dict[str, str]]:
        """定義の使う人から、払い出しのスタックが作る割り当ての名前と、元の書き方。"""
        records = naming.custom_role_ids(self._platform)["dns_records"]
        dns_roles = {"owner": records, "contributor": records, "reader": roles.READER}
        found: dict[str, dict[str, str]] = {}
        for item in definition.get("access", []):
            # チームとアプリのオブジェクト ID は、スタックが Graph から読む。
            team = item.get("team", "")
            application = "" if team else item.get("application", "")
            who = grantee(item)
            if team:
                principal_type = "Group"
            elif application:
                principal_type = "ServicePrincipal"
            else:
                principal_type = item.get("principal_type", "")
            base = {
                "team": team,
                "application": application,
                "principal_id": item.get("principal_id", "").lower(),
                "principal_type": principal_type,
                "role": item["role"],
            }
            found[assignment_name(name, item)] = {**base, "zone": ""}
            for zone in definition.get("private_dns_zones", []):
                grant = f"{zone}/{who}/{dns_roles[item['role']]}"
                key = str(uuid.uuid5(LANDING_ZONE_NAMESPACE, f"{name}/dns/{grant}"))
                found[key] = {**base, "zone": zone}
        return found

    def _name(self, rows: list[dict[str, Any]]) -> bool:
        """ロールの名前、相手の名前、付けたもの、状態を足す。相手の名前を引けたかを返す。"""
        role_ids = {row["role_id"] for row in rows}
        names = self._role_names(role_ids)
        wanted = {
            row["principal"]["id"]: row["principal"]["type"]
            for row in rows
            if row["principal"]["id"] and row["principal"]["type"] in _COLLECTIONS
        }
        people = self._describe(wanted) if wanted else {}
        control = f"/subscriptions/{self._platform.control_plane_subscription_id}/".lower()
        teams = naming.team_group_name(self._platform, "")
        for row in rows:
            role = names.get(row["role_id"], {})
            row["role"] = role.get("name") or roles.NAMES.get(row["role_id"], row["role_id"])
            row["custom_role"] = bool(role.get("custom"))
            target = row["principal"]
            found = (people or {}).get(target["id"], {})
            target.update(found)
            unique = str(found.get("unique_name", ""))
            if unique.startswith(teams) and "team" not in target:
                target["team"] = unique.removeprefix(teams)
            if row["entry"] and row["entry"]["team"]:
                target["team"] = row["entry"]["team"]
            # チームのアプリ（<チーム>/<アプリ>）。サービスプリンシパルには一意な名前がないので、
            # 定義から作ったものだけ見分ける。
            if row["entry"] and row["entry"]["application"]:
                target["application"] = row["entry"]["application"]
            pending = row.pop("_pending", False)
            row["origin"] = _origin(row["name"], found, row["entry"] is not None, control)
            if pending:
                row["status"] = PENDING
            elif target["type"] == "Unknown" or (
                people is not None and target["type"] in _COLLECTIONS and not found
            ):
                row["status"] = ORPHANED
            else:
                row["status"] = ACTIVE
        return people is not None

    def _role_names(self, role_ids: set[str]) -> dict[str, dict[str, Any]]:
        if not role_ids:
            return {}
        try:
            rows = self._roles.get("roles", lambda: self._tenant_graph(ROLES_QUERY))
        except ArmError:
            return {}
        return {
            row["name"]: {"name": row["role_name"], "custom": bool(row.get("custom"))}
            for row in rows
            if row["name"] in role_ids
        }


def grantee(item: Mapping[str, Any]) -> str:
    """使う人の相手の書き方。スタックの使う人のキーの前半と同じ
    （team:<チーム>、app:<チーム>/<アプリ>、オブジェクト ID の小文字）。"""
    if item.get("team"):
        return f"team:{item['team']}"
    if item.get("application"):
        return f"app:{item['application']}"
    return str(item["principal_id"]).lower()


def assignment_name(landing_zone: str, item: Mapping[str, Any]) -> str:
    """使う人の 1 項目から、払い出しのスタックが作る、ロールの割り当ての名前。"""
    return str(uuid.uuid5(LANDING_ZONE_NAMESPACE, f"{landing_zone}/{grantee(item)}/{item['role']}"))


def _person(kind: str, item: Mapping[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {"display_name": item.get("displayName") or ""}
    if kind == "User":
        found["detail"] = item.get("userPrincipalName") or ""
    elif kind == "Group":
        found["unique_name"] = item.get("uniqueName") or ""
    else:
        found["service_type"] = item.get("servicePrincipalType") or ""
        found["microsoft"] = (item.get("appOwnerOrganizationId") or "").lower() in MICROSOFT_TENANTS
        # マネージド ID の、元のリソース（2 つ目の別名）。
        found["resource"] = next(
            (name for name in item.get("alternativeNames") or [] if name.startswith("/")), ""
        )
    return found


def _origin(name: str, found: Mapping[str, Any], definition: bool, control: str) -> str:
    if definition:
        return DEFINITION
    resource = str(found.get("resource", "")).lower()
    if _uuid_version(name) == 5 or resource.startswith(control):
        return PLATFORM
    if found.get("microsoft") or any(kind in resource for kind in _SERVICE_IDENTITIES):
        return AZURE
    return MANUAL


def _uuid_version(name: str) -> int | None:
    try:
        return uuid.UUID(name).version
    except ValueError:
        return None


def _owner(
    scope: str,
    found: Subscription | None,
    zones: Mapping[str, str],
    by_landing_zone: Mapping[str, Subscription],
) -> Subscription | None:
    """割り当てが属する払い出し。なければ None（基盤のもの）。"""
    if found is not None and found.landing_zone in by_landing_zone:
        return found
    for prefix, name in zones.items():
        if scope == prefix or scope.startswith(prefix + "/"):
            return by_landing_zone.get(name)
    return None


def _waiting(item: Subscription, key: str, entry: Mapping[str, str]) -> dict[str, Any]:
    """定義の使う人のうち、Azure にまだない割り当て（チームのグループやアプリがまだない、など）。"""
    principal = {"id": entry["principal_id"], "type": entry["principal_type"]}
    if entry["team"]:
        principal["team"] = entry["team"]
    if entry["application"]:
        principal["application"] = entry["application"]
    return {
        "kind": "landing_zone",
        **_described(item),
        **_scope(f"/subscriptions/{item.id}"),
        "name": key,
        "role_id": _ROLES[entry["role"]],
        "principal": principal,
        "conditioned": False,
        "created": "",
        "entry": dict(entry),
        "_pending": True,
    }


def _described(item: Subscription | None) -> dict[str, Any]:
    """どのサブスクリプションのものか。払い出しのものは、使う人を変える申請を出せるか。"""
    if item is None:
        return {"landing_zone": "", "display_name": "", "subscription_id": "", "can_request": False}
    return {
        "landing_zone": item.landing_zone,
        "display_name": item.display_name,
        "subscription_id": item.id,
        "can_request": bool(item.landing_zone) and item.can_request,
    }


def _scope(scope: str) -> dict[str, Any]:
    """スコープの種類と、短い名前。"""
    parts = scope.strip("/").split("/")
    if scope == "/":
        kind, name = "root", "/"
    elif scope.startswith("/providers/microsoft.management/managementgroups/"):
        kind, name = "management_group", parts[3]
    elif len(parts) == 2:
        kind, name = "subscription", parts[1]
    elif len(parts) == 4:
        kind, name = "resource_group", parts[3]
    else:
        # /subscriptions/<ID>/resourcegroups/<名前>/providers/<名前空間>/<種類>/<名前>
        found = {"scope": scope, "scope_kind": "resource", "scope_name": parts[-1]}
        return {**found, "resource_group": parts[3], "resource_type": "/".join(parts[5:7])}
    return {"scope": scope, "scope_kind": kind, "scope_name": name}


def _canary(platform: Platform, scope: str) -> bool:
    """検証用の階層の管理グループ。台帳には出さない。"""
    canary = naming.management_group_ids(platform)["canary"].lower()
    prefix = "/providers/microsoft.management/managementgroups/"
    if not scope.startswith(prefix):
        return False
    group = scope.removeprefix(prefix).split("/", 1)[0]
    return group == canary or group.startswith(canary + "-")


_KIND_ORDER = ("subscription", "resource_group", "resource", "root", "management_group")


def _order(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        row["kind"] != "landing_zone",
        row["display_name"],
        row["landing_zone"],
        _KIND_ORDER.index(row["scope_kind"]),
        row["scope"],
        row["role"],
        row["principal"].get("display_name", ""),
    )
