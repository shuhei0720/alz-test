"""申請に書いた相手と対象が、Azure と Entra ID に、いまあるかを読む。

設定の検証（alzkit validate）は、定義の形と、定義どうしの食い違いだけを見る。申請に書いた
オブジェクト ID の人がいるか、適用除外の割り当てやリソースグループがあるかは、Azure と Entra ID を
読まないと分からない。ないまま PR にすると、plan か適用で落ちる。ポータルは、出す前
（requests.py の `submit`）と、承認の前（`approve`）に、ここで読んで確かめる。

読めないとき（Azure や Graph の一時的な失敗）は、呼ぶ側が、その確かめを飛ばすか、断るかを決める。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from alzkit import naming, roles
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.graph import GraphClient
from alzportal import databricks
from alzportal.access import ASSIGNMENTS_QUERY, Principals
from alzportal.directory import ROLE_ASSIGNMENT_API, Directory
from alzportal.i18n import t
from alzportal.posture import POLICY_SET_DEFINITION_API

log = logging.getLogger(__name__)

POLICY_ASSIGNMENT_API = "2026-07-01"
RESOURCE_API = "2025-04-01"

# 承認の前に、サブスクリプションが最上位の管理グループの下にあるかを確かめる。
# 移したばかりのものを見るので、覚えておかずに、その都度読む。
PLACED_QUERY = """// alzportal:placed
resourcecontainers
| where type == 'microsoft.resources/subscriptions'
| where subscriptionId == '{subscription_id}'
| project id = subscriptionId"""

_KINDS = ("User", "Group", "ServicePrincipal")
_SUBSCRIPTION = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class Targets:
    def __init__(
        self,
        platform: Platform,
        arm: ArmClient,
        graph: GraphClient,
        directory: Directory,
        principals: Principals,
        benchmark: Callable[[], frozenset[str]],
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._graph = graph
        self._directory = directory
        self._principals = principals
        self._benchmark = benchmark

    # --- 払い出しのサブスクリプション --------------------------------------

    def subscription(self, name: str, definition: Mapping[str, Any]) -> str:
        """払い出しのサブスクリプションの ID。まだないとき（新しく作るものの適用の前）は空文字。"""
        return str(
            definition.get("subscription_id")
            or next((item.id for item in self._directory.all() if item.landing_zone == name), "")
        )

    # --- 使う人 -------------------------------------------------------------

    def kinds(self, object_ids: Iterable[str]) -> dict[str, str] | None:
        """オブジェクト ID（小文字）の種類（User、Group、ServicePrincipal）。

        Entra ID にない ID は、入れない。Graph を読めなければ None。
        """
        ids = sorted({object_id.lower() for object_id in object_ids})
        found: dict[str, str] = {}
        for kind in _KINDS:
            described = self._principals.describe(dict.fromkeys(ids, kind))
            if described is None:
                return None
            for object_id in described:
                found.setdefault(object_id, kind)
        return found

    def team_principal(self, team: str) -> str:
        """チームのグループのオブジェクト ID。まだない（申請が適用されていない）ときは空文字。"""
        unique = naming.team_group_name(self._platform, team)
        found = self._graph.get_or_none(f"groups(uniqueName='{unique}')", **{"$select": "id"})
        return str(found["id"]).lower() if found else ""

    def application_principal(self, application: str) -> str:
        """チームのアプリ（<チーム>/<アプリ>）のサービスプリンシパルのオブジェクト ID。"""
        team, name = application.split("/")
        unique = naming.application_unique_name(self._platform, team, name)
        found = self._graph.get_or_none(
            f"applications(uniqueName='{unique}')", **{"$select": "appId"}
        )
        if not found:
            return ""
        principal = self._graph.get_or_none(
            f"servicePrincipals(appId='{found['appId']}')", **{"$select": "id"}
        )
        return str(principal["id"]).lower() if principal else ""

    def granted(self, subscription_id: str) -> list[dict[str, str]]:
        """サブスクリプションのスコープにある、ロールの割り当て（名前、相手、ロールの ID）。

        継承するもの、リソースグループやリソースのものは、入れない。
        """
        scope = f"/subscriptions/{subscription_id}".lower()
        return [
            {"name": row["name"], "principal_id": row["principal_id"], "role_id": row["role_id"]}
            for row in self._directory.graph(ASSIGNMENTS_QUERY)
            if row["scope"] == scope
        ]

    # --- ポリシー -----------------------------------------------------------

    def assignment(self, reference: str) -> dict[str, Any] | None:
        """`<管理グループ>/<割り当ての名前>` の割り当て。なければ None。"""
        return self._arm.get_or_none(
            naming.policy_assignment_id(self._platform, reference), POLICY_ASSIGNMENT_API
        )

    def references(self, assignment: Mapping[str, Any]) -> list[str] | None:
        """割り当てたイニシアティブの、ポリシーの参照 ID。ポリシー 1 つの割り当ては None。"""
        definition = str(assignment.get("properties", {}).get("policyDefinitionId", ""))
        if "/policysetdefinitions/" not in definition.lower():
            return None
        initiative = self._arm.get_or_none(definition, POLICY_SET_DEFINITION_API) or {}
        return [
            str(policy["policyDefinitionReferenceId"])
            for policy in initiative.get("properties", {}).get("policyDefinitions", [])
        ]

    def benchmark(self) -> frozenset[str]:
        """MCSB（どれかの版）にある、ポリシーの定義の名前（GUID、小文字）。"""
        return self._benchmark()

    # --- リソース -----------------------------------------------------------

    def resource_group(self, subscription_id: str, name: str) -> bool:
        path = f"/subscriptions/{subscription_id}/resourceGroups/{name}"
        return self._arm.get_or_none(path, RESOURCE_API) is not None

    def resource(self, subscription_id: str, group: str, resource: str) -> bool:
        """リソースグループの中のリソース（<プロバイダー>/<種類>/<名前>）。

        子のリソース（<名前>/<子の種類>/<子の名前>）は、親のリソースがあるかで答える
        （リソースの一覧には、親だけが出る）。
        """
        provider, kind, name = resource.split("/")[:3]
        quoted = name.replace("'", "''")
        found = self._arm.list(
            f"/subscriptions/{subscription_id}/resourceGroups/{group}/resources",
            RESOURCE_API,
            **{"$filter": f"resourceType eq '{provider}/{kind}' and name eq '{quoted}'"},
        )
        return next(iter(found), None) is not None

    # --- 既存のサブスクリプションの準備（承認の前） ------------------------

    def unprepared(self, subscription_id: str) -> list[str]:
        """既存のサブスクリプションを使う払い出しで、承認の前に済ませておく準備のうち、まだのもの。

        手順は docs/operations/OPS-004-vending.md の「払い出す（既存のサブスクリプションを使う）」の
        1 と 2。済んでいないまま承認すると、払い出しの適用が、権限がなくて落ちる。
        """
        root = self._platform.root_id
        placed = self._arm.graph(
            PLACED_QUERY.format(subscription_id=subscription_id.lower()),
            management_groups=[root],
        )
        if not placed:
            # 最上位の管理グループの下にないと、ポータルは、その中を読めない。2 も確かめられない。
            return [
                t(
                    f"サブスクリプションが、最上位の管理グループ（{root}）の下にありません。"
                    "移してから、承認してください（移したばかりなら、数分たってから）",
                    f"The subscription is not under the top-level management group ({root}). "
                    "Move it, then approve (if you just moved it, wait a few minutes)",
                )
            ]
        vending = self._vending()
        identity = naming.cicd_identity_name(self._platform, "vending")
        if vending is None or not self._owner(subscription_id, str(vending["id"]).lower()):
            return [
                t(
                    f"払い出しの ID（{identity}）が、このサブスクリプションの所有者ではありません。"
                    "所有者を割り当ててから、承認してください",
                    f"The vending identity ({identity}) is not an Owner of this subscription. "
                    "Assign Owner, then approve",
                )
            ]
        return []

    def preparation(self, subscription_id: str) -> str:
        """`unprepared` が確かめる準備を済ませる、Azure CLI のコマンド。値は、入れ終えてある。

        ポータルの ID には、サブスクリプションを動かす権限も、所有者を割り当てる権限もない
        （どのサブスクリプションにでも所有者を配れる ID を、作らない）。準備は、その
        サブスクリプションの所有者がする。文書の手順は、値を自分で書き換えるので、申請の画面には、
        書き換えずに済むものを出す。1 行目が手順の 1、2 行目が 2。
        """
        if not _SUBSCRIPTION.fullmatch(subscription_id):
            # コマンドに入れるのは、ID の形のものだけ。
            return ""
        control = naming.control_plane(self._platform)
        identity = naming.cicd_identity_name(self._platform, "vending")
        principal = (
            f"az identity show --name {identity} --resource-group {control.resource_group_name}"
            f" --subscription {control.subscription_id} --query principalId --output tsv"
        )
        return "\n".join(
            [
                f"az account management-group subscription add --name {self._platform.root_id}"
                f" --subscription {subscription_id}",
                f'az role assignment create --assignee-object-id "$({principal})"'
                " --assignee-principal-type ServicePrincipal --role Owner"
                f" --scope /subscriptions/{subscription_id}",
            ]
        )

    def databricks_setup(self, landing_zone: str) -> databricks.Setup | None:
        """会社で初めて Databricks を使うときの設定に要るもの。まだ読めなければ None。"""
        graph = self._directory.graph
        url = databricks.workspaces([landing_zone], graph).get(landing_zone)
        identity = self._vending()
        if url is None or identity is None:
            return None
        return databricks.Setup(url, str(identity["displayName"]), str(identity["appId"]))

    def _vending(self) -> dict[str, Any] | None:
        """払い出しの ID（マネージド ID）のサービスプリンシパル。

        表示名で探し、マネージド ID の元のリソースの ID でも確かめる（同じ表示名のアプリと
        取り違えない）。
        """
        name = naming.cicd_identity_name(self._platform, "vending")
        resource_id = naming.cicd_identity_id(self._platform, "vending").lower()
        for item in self._graph.list(
            "servicePrincipals",
            **{
                "$filter": f"displayName eq '{name}'",
                "$select": "id,appId,displayName,servicePrincipalType,alternativeNames",
            },
        ):
            if item.get("servicePrincipalType") != "ManagedIdentity":
                continue
            if any(alias.lower() == resource_id for alias in item.get("alternativeNames", [])):
                return item
        return None

    def _owner(self, subscription_id: str, object_id: str) -> bool:
        """サブスクリプションか、その上で、所有者のロールを持つか。"""
        for assignment in self._arm.list(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleAssignments",
            ROLE_ASSIGNMENT_API,
            **{"$filter": f"assignedTo('{object_id}')"},
        ):
            properties = assignment["properties"]
            if "/resourcegroups/" in properties["scope"].lower():
                continue
            if properties["roleDefinitionId"].rsplit("/", 1)[-1].lower() == roles.OWNER:
                return True
        return False
