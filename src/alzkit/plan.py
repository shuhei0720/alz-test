"""Terraform の plan（`terraform show -json` の出力）の検査。

- 作り直すと影響が大きい種類のリソースが、意図せず削除・作り直しになるのを止める。
  意図した削除は `config/destroy-allowlist.yaml` に期限つきで書く。
- ロール割り当てが、決めた範囲に収まっていることを確かめる。
- スタックが、宣言した種類のリソースだけを扱っていることを確かめる。
- ポリシーの割り当てに、ライブラリの仮の値が残っていないことを確かめる。
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Container, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alzkit import roles
from alzkit.config import read_yaml

# 削除・作り直しを既定で禁止するリソースの種類（ARM、Microsoft Graph、Microsoft Fabric、
# Databricks）。
# チームのグループは消すとメンバーが失われ、アプリの登録は作り直すとアプリケーション ID が変わる。
# コンテナーは、state の置き場所と、ログの書き出し先（書き出したログは、保持の期間が
# 過ぎるまで消せない）。
PROTECTED_TYPES = frozenset(
    {
        "Microsoft.CognitiveServices/accounts",
        "Microsoft.Databricks/workspaces",
        "Microsoft.Databricks/workspaces/catalogs",
        "Microsoft.DocumentDB/databaseAccounts",
        "Microsoft.Fabric/capacities",
        "Microsoft.Fabric/workspaces",
        "Microsoft.Graph/applications",
        "Microsoft.Graph/groups",
        "Microsoft.KeyVault/vaults",
        "Microsoft.ManagedIdentity/userAssignedIdentities",
        "Microsoft.Management/managementGroups",
        "Microsoft.Network/azureFirewalls",
        "Microsoft.Network/networkManagers",
        "Microsoft.Network/networkManagers/ipamPools",
        "Microsoft.Network/privateDnsZones",
        "Microsoft.Network/virtualNetworks",
        "Microsoft.OperationalInsights/workspaces",
        "Microsoft.Search/searchServices",
        "Microsoft.Storage/storageAccounts",
        "Microsoft.Storage/storageAccounts/blobServices/containers",
        "Microsoft.Subscription/aliases",
    }
)

# 保護対象のうち、切り替え項目で置くかどうかが決まるもの（Terraform のアドレス、添字を除く）。
# その切り替え項目が無効なら、削除は意図したもの（free に戻す）なので止めない。作り直しは止める。
TOGGLED_RESOURCES = {
    "azapi_resource.amba_identity": "amba",
    "azapi_resource.firewall": "firewall",
    "azapi_resource.sentinel_workspace": "sentinel",
}
_INDEX = re.compile(r"\[[^\]]*\]$")


# Microsoft Graph のオブジェクトを作る、変える、操作するリソース（msgraph プロバイダー）。
GRAPH_RESOURCES = frozenset(
    {"msgraph_resource", "msgraph_update_resource", "msgraph_resource_action"}
)
_GRAPH_KEY = re.compile(r"\([^)]*\)")
_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def graph_type(url: str) -> str:
    """Graph の URL の種類。

    ID、キー、型の指定（microsoft.graph.<型>）は除く。
    例: groups/<ID> → Microsoft.Graph/groups、
    applications(uniqueName='x')/federatedIdentityCredentials
    → Microsoft.Graph/applications/federatedIdentityCredentials、
    directory/deletedItems/microsoft.graph.application → Microsoft.Graph/directory/deletedItems。
    """
    path = url.split("?", 1)[0].strip("/")
    segments = [_GRAPH_KEY.sub("", segment) for segment in path.split("/")]
    return "Microsoft.Graph/" + "/".join(
        s for s in segments if s and not _GUID.fullmatch(s) and not s.startswith("microsoft.graph.")
    )


# Microsoft Fabric の中のもの（fabric プロバイダー）。種類の名前は、ARM の書き方にそろえる。
FABRIC_TYPES = {
    "fabric_workspace": "Microsoft.Fabric/workspaces",
    "fabric_workspace_role_assignment": "Microsoft.Fabric/workspaces/roleAssignments",
}
# Databricks の中のもの（databricks プロバイダー）。会社のアカウントと、ワークスペースの中。
DATABRICKS_TYPES = {
    "databricks_account_iam_workspace_assignment_v2": "Microsoft.Databricks/workspaces/assignments",
    "databricks_account_network_policy": "Microsoft.Databricks/accounts/networkPolicies",
    "databricks_catalog": "Microsoft.Databricks/workspaces/catalogs",
    "databricks_external_location": "Microsoft.Databricks/workspaces/externalLocations",
    "databricks_grant": "Microsoft.Databricks/workspaces/grants",
    "databricks_grants": "Microsoft.Databricks/workspaces/grants",
    "databricks_mws_permission_assignment": "Microsoft.Databricks/workspaces/assignments",
    "databricks_permissions": "Microsoft.Databricks/workspaces/permissions",
    "databricks_sql_endpoint": "Microsoft.Databricks/workspaces/warehouses",
    "databricks_storage_credential": "Microsoft.Databricks/workspaces/storageCredentials",
    "databricks_workspace_network_option": "Microsoft.Databricks/workspaces/networkPolicies",
}


# リソースを作らずに、操作（POST）だけを行うリソース。
ACTION_RESOURCE = "azapi_resource_action"
# Terraform の state の中だけで値を持つリソース。Azure にも Graph にも何も作らない。
INTERNAL_RESOURCES = frozenset({"terraform_data"})
# state から外れても、Azure や Entra の側では何も消えないリソース（操作と、既存のものの更新）。
STATE_ONLY_RESOURCES = frozenset(
    {
        ACTION_RESOURCE,
        "azapi_update_resource",
        "msgraph_resource_action",
        "msgraph_update_resource",
    }
)
SUBSCRIPTION_TYPE = "Microsoft.Resources/subscriptions"
_REGISTRATION = re.compile(r"providers/([A-Za-z.]+)/register")


@dataclass(frozen=True)
class Change:
    address: str
    terraform_type: str
    actions: tuple[str, ...]
    before: Mapping[str, Any] | None
    after: Mapping[str, Any] | None
    after_unknown: Mapping[str, Any] | None = None
    mode: str = "managed"
    """managed はリソース、data はデータソース。"""

    @property
    def changes_something(self) -> bool:
        """リソースを作成・更新・削除する（読むだけ、変更なしではない）。"""
        return self.mode == "managed" and bool(set(self.actions) - {"no-op", "read"})

    @property
    def writes(self) -> bool:
        """作成、更新、または作り直し。"""
        return "create" in self.actions or "update" in self.actions

    @property
    def arm_type(self) -> str | None:
        """リソースの種類。azapi のリソースなら ARM の種類（API バージョンを除く）。

        Microsoft Graph のリソース（msgraph）なら、URL から ID とキーを除いたものに
        Microsoft.Graph/ を付ける（例: Microsoft.Graph/applications/federatedIdentityCredentials）。
        Microsoft Fabric と Databricks のリソースは、FABRIC_TYPES と DATABRICKS_TYPES の名前にする。
        """
        for state in (self.before, self.after):
            if state and isinstance(state.get("type"), str) and "@" in state["type"]:
                return state["type"].split("@", 1)[0]
        if self.terraform_type in GRAPH_RESOURCES:
            for state in (self.before, self.after):
                for key in ("url", "resource_url"):  # 操作のリソースは resource_url
                    if state and isinstance(state.get(key), str):
                        return graph_type(state[key])
        return (FABRIC_TYPES | DATABRICKS_TYPES).get(self.terraform_type)

    @property
    def registers_provider(self) -> str | None:
        """リソースプロバイダーを登録する操作なら、その名前空間。

        登録の操作を定義から外す変更（state から消すだけで、登録は取り消さない）も、同じ判定にする。
        """
        state = self.after or self.before or {}
        if (
            self.terraform_type == ACTION_RESOURCE
            and self.arm_type == SUBSCRIPTION_TYPE
            and str(state.get("method", "POST")).upper() == "POST"
            and (found := _REGISTRATION.fullmatch(str(state.get("action", ""))))
        ):
            return found.group(1)
        return None

    @property
    def destroys(self) -> bool:
        """削除、または作り直し（削除してから作成）。"""
        return "delete" in self.actions


def read_changes(plan: Mapping[str, Any]) -> list[Change]:
    return [
        Change(
            address=item["address"],
            terraform_type=item["type"],
            actions=tuple(item["change"]["actions"]),
            before=item["change"].get("before"),
            after=item["change"].get("after"),
            after_unknown=item["change"].get("after_unknown"),
            mode=item.get("mode", "managed"),
        )
        for item in plan.get("resource_changes", [])
    ]


def load_changes(path: Path) -> list[Change]:
    return read_changes(json.loads(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Allowance:
    address: str
    until: datetime.date
    reason: str
    landing_zone: str | None = None
    """払い出しのスタックの許可なら、払い出しの名前。その払い出しの plan にだけ効く。"""


def load_allowlist(path: Path) -> list[Allowance]:
    if not path.is_file():
        return []
    data = read_yaml(path) or {}
    return [
        Allowance(
            address=entry["address"],
            until=datetime.date.fromisoformat(str(entry["until"])),
            reason=entry["reason"],
            landing_zone=entry.get("landing_zone"),
        )
        for entry in data.get("allow") or []
    ]


def unexpected_destroys(
    changes: list[Change],
    allowlist: list[Allowance],
    today: datetime.date,
    landing_zone: str | None = None,
    toggles: Mapping[str, Any] | None = None,
) -> list[Change]:
    """保護対象の削除・作り直しのうち、有効な許可がないもの。

    `landing_zone` は、払い出しのスタックの plan なら、その払い出しの名前。
    操作と更新だけのリソース（`STATE_ONLY_RESOURCES`）は、state から外れても何も消えないので対象外。
    `toggles` は、いまの切り替え項目の値。無効にした部品の削除（`TOGGLED_RESOURCES`）は止めない。
    """
    allowed = {
        entry.address
        for entry in allowlist
        if entry.until >= today and entry.landing_zone == landing_zone
    }
    return [
        change
        for change in changes
        if change.destroys
        and change.terraform_type not in STATE_ONLY_RESOURCES
        and change.arm_type in PROTECTED_TYPES
        and not any(_covers(address, change.address) for address in allowed)
        and not _toggled_off(change, toggles or {})
    ]


def _covers(allowed: str, address: str) -> bool:
    """許可が、このリソースのものか。モジュールのアドレスを書くと、その中のリソース全部に効く。"""
    return address == allowed or (
        allowed.startswith("module.") and address.startswith(f"{allowed}.")
    )


def _toggled_off(change: Change, toggles: Mapping[str, Any]) -> bool:
    """切り替え項目を無効にしたので、消える（作り直しではない）。"""
    toggle = TOGGLED_RESOURCES.get(_INDEX.sub("", change.address))
    return change.actions == ("delete",) and toggle in toggles and not toggles[toggle]


def outside_declared_types(
    changes: list[Change],
    declared: frozenset[str] | set[str] | tuple[str, ...],
    resource_providers: frozenset[str] | set[str] | tuple[str, ...] = (),
) -> list[Change]:
    """スタックが宣言していない種類のリソースへの変更。azapi 以外のリソースも含める
    （Terraform の中だけの値を持つ terraform_data は、何も作らないので除く）。

    操作だけを行うリソース（azapi_resource_action）は、宣言したリソースプロバイダーの登録と、
    宣言した種類のリソースへの操作（構成の反映など）だけを通す。サブスクリプションへの操作は、登録だけ。
    """
    types = {value.lower() for value in declared}
    providers = {value.lower() for value in resource_providers}

    def is_declared(change: Change) -> bool:
        if change.terraform_type in INTERNAL_RESOURCES:
            return True
        if change.arm_type == SUBSCRIPTION_TYPE and change.terraform_type == ACTION_RESOURCE:
            return (change.registers_provider or "").lower() in providers
        return (change.arm_type or "").lower() in types

    return [change for change in changes if change.changes_something and not is_declared(change)]


# --- ロール割り当て ---------------------------------------------------------

ROLE_ASSIGNMENT_TYPE = "Microsoft.Authorization/roleAssignments"
# 自分で自分の権限を広げられるロール。CI 用の ID には、決めた範囲でだけ与える。
OWNER_LIKE_ROLES = frozenset({roles.OWNER, roles.USER_ACCESS_ADMINISTRATOR})


@dataclass(frozen=True)
class PlannedRoleAssignment:
    address: str
    role: str | None
    """ロール定義の ID（GUID）。plan の時点で決まっていなければ None。"""
    has_condition: bool
    principal_type: str | None = None
    """割り当て先の種類。plan に書かれていなければ None。"""
    scope: str | None = None
    """割り当てる範囲（リソース ID、小文字）。plan の時点で決まっていなければ None。"""


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def role_assignments(changes: list[Change]) -> list[PlannedRoleAssignment]:
    """plan が作成・更新するロール割り当て。"""
    found: list[PlannedRoleAssignment] = []
    for change in changes:
        if change.arm_type != ROLE_ASSIGNMENT_TYPE or not change.writes:
            continue
        properties = _mapping(_mapping(_mapping(change.after).get("body")).get("properties"))
        unknown_body = _mapping(change.after_unknown).get("body")
        unknown = _mapping(_mapping(unknown_body).get("properties"))
        role_definition_id = properties.get("roleDefinitionId")
        scope = _mapping(change.after).get("parent_id")
        found.append(
            PlannedRoleAssignment(
                address=change.address,
                role=(
                    role_definition_id.rsplit("/", 1)[-1].lower()
                    if isinstance(role_definition_id, str)
                    else None
                ),
                # 条件の中身が apply の後に決まる場合も、条件があるものとして扱う。
                has_condition=bool(properties.get("condition"))
                or unknown.get("condition") is True
                or unknown_body is True,
                principal_type=properties.get("principalType"),
                scope=scope.lower() if isinstance(scope, str) else None,
            )
        )
    return found


def owner_like(
    assignments: list[PlannedRoleAssignment], owned: Container[str | None] = ()
) -> list[PlannedRoleAssignment]:
    """所有者に相当するロールの割り当て。ロールが決まっていないものも含める。

    `owned` は、所有者にしてよい範囲（小文字）。ここでの所有者は、一覧に入れない。
    ユーザーアクセス管理者は、範囲によらず入れる。
    """
    return [
        item
        for item in assignments
        if item.role is None
        or (
            item.role in OWNER_LIKE_ROLES and not (item.role == roles.OWNER and item.scope in owned)
        )
    ]


def unconditional_delegations(
    assignments: list[PlannedRoleAssignment],
) -> list[PlannedRoleAssignment]:
    """ロールを割り当てる権限を、条件なしで与えるもの。"""
    return [
        item
        for item in assignments
        if item.role == roles.RBAC_ADMINISTRATOR and not item.has_condition
    ]


def outside_allowlist(
    assignments: list[PlannedRoleAssignment], allowed: frozenset[str] | set[str]
) -> list[PlannedRoleAssignment]:
    """許可したロール以外の割り当て。ロールが決まっていないものも含める。"""
    return [item for item in assignments if item.role is None or item.role not in allowed]


def not_to_service_principals(
    assignments: list[PlannedRoleAssignment],
) -> list[PlannedRoleAssignment]:
    """割り当て先の種類が ServicePrincipal と明記されていない割り当て。

    governance の ID は、割り当て先の種類を明記した割り当てしか作れない
    （省略すると Azure が拒否する）。
    """
    return [item for item in assignments if item.principal_type != "ServicePrincipal"]


ROLE_DEFINITION_TYPE = "Microsoft.Authorization/roleDefinitions"

# 権限の管理（Microsoft.Authorization）のうち、作るロールに入れてよい操作。
# ポリシーの割り当てとイニシアティブを読み、割り当てを適用除外の対象に指定する。
# 割り当て、定義、ロールは変えられない。
ALLOWED_AUTHORIZATION_ACTIONS = frozenset(
    {
        "microsoft.authorization/policyassignments/exempt/action",
        "microsoft.authorization/policyassignments/read",
        "microsoft.authorization/policysetdefinitions/read",
    }
)


def broad_role_definitions(changes: list[Change]) -> list[str]:
    """plan が作成・更新するロールのうち、操作を 1 つずつ列挙していないもの。

    ワイルドカードや権限の管理（Microsoft.Authorization）を含むロールを作れば、
    所有者に相当する権限を CI 用の ID に与えられてしまう。
    権限の管理で入れてよいのは `ALLOWED_AUTHORIZATION_ACTIONS` だけ。
    中身が plan の時点で決まらないものも含める。
    """
    found: list[str] = []
    for change in changes:
        if change.arm_type != ROLE_DEFINITION_TYPE or not change.writes:
            continue
        properties = _mapping(_mapping(_mapping(change.after).get("body")).get("properties"))
        permissions = properties.get("permissions")
        actions = [
            action
            for permission in (permissions if isinstance(permissions, list) else [])
            for key in ("actions", "dataActions")
            for action in _mapping(permission).get(key) or []
        ]
        if not actions or any(
            "*" in action
            or (
                action.lower().startswith("microsoft.authorization/")
                and action.lower() not in ALLOWED_AUTHORIZATION_ACTIONS
            )
            for action in actions
        ):
            found.append(change.address)
    return found


# --- ポリシー ---------------------------------------------------------------

POLICY_ASSIGNMENT_TYPE = "Microsoft.Authorization/policyAssignments"
# ALZ ライブラリが、利用者に置き換えさせるために入れている仮の値と、
# 違反のメッセージの、言い回しを入れる場所の印。
PLACEHOLDER = re.compile(
    r"placeholder|changeme|00000000-0000-0000-0000-000000000000|\{enforcementMode\}",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PlaceholderValue:
    address: str
    path: str
    """割り当ての中の場所（例: body.properties.parameters.ddosPlan.value）。"""
    value: str


def strings(value: Any, path: str) -> list[tuple[str, str]]:
    """値の中の文字列をすべて、場所と一緒に返す。"""
    if isinstance(value, str):
        return [(path, value)]
    if isinstance(value, Mapping):
        return [found for key, item in value.items() for found in strings(item, f"{path}.{key}")]
    if isinstance(value, list | tuple):
        return [
            found for index, item in enumerate(value) for found in strings(item, f"{path}[{index}]")
        ]
    return []


def placeholder_values(changes: list[Change]) -> list[PlaceholderValue]:
    """plan が作成・更新するポリシーの割り当てに残っている、ライブラリの仮の値。

    仮の値のまま割り当てると、修復が存在しないリソースを指して失敗する。
    """
    return [
        PlaceholderValue(change.address, path, value)
        for change in changes
        if change.arm_type == POLICY_ASSIGNMENT_TYPE and change.writes
        for path, value in strings(_mapping(change.after).get("body"), "body")
        if PLACEHOLDER.search(value)
    ]
