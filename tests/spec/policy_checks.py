"""ポリシーの仕様。本番の階層と検証用の階層で、同じ検査を使う。

test_policy.py と test_policy_canary.py が `PolicySpec` を継承し、対象の階層を決める。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import pytest
from conftest import POLICY_EXEMPTION_API, benchmark_members

from alzkit import config, naming, plan, roles
from alzkit.arm import ArmClient
from alzkit.config import Platform

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
ASSIGNMENT_API = "2026-07-01"
DEFINITION_API = "2026-07-01"

# 設計が前提にしている割り当て。管理グループの名前（最上位は ""）ごとに、あるはずのもの。
# 全部を並べてはいない。ライブラリの更新で消えたり移ったりすると困るものを挙げる。
EXPECTED: Mapping[str, tuple[str, ...]] = {
    "": (
        "Deny-Classic-Resources",
        "Deploy-MCSB2-Monitoring",
    ),
    "platform": ("Audit-Tag-DeployedBy", "Audit-Tag-DeployedBy-Rg", "DenyAction-DeleteUAMIAMA"),
    "landingzones": (
        "Deny-AI-Unapproved-Model",
        "Deny-IP-forwarding",
        "Deny-Spoke-Dns-Zones",
        "Deny-Subnet-Without-Nsg",
        "Deny-VNet-Without-Ipam",
        "Deploy-AzSqlDb-Auditing",
    ),
    "corp": ("Deny-Public-Endpoints", "Deploy-Private-DNS-Zones"),
    "sandbox": ("Enforce-ALZ-Sandbox",),
    "decommissioned": ("Enforce-ALZ-Decomm",),
}
# 修復用の ID のロールが、基盤のリソース（Private DNS ゾーン）だけを対象にするもの。
# 検証用の階層では、リソースを対象にしたロールを割り当てない（修復が動かないため）。
ROLES_ONLY_ON_RESOURCES = {"Deploy-Private-DNS-Zones"}
# Private DNS ゾーンをハブにリンクする割り当て（modules/policy/hub-links.tf）の、
# 修復用の ID のロール。ゾーンの読み書きは landingzones に、VNet へのリンクはハブの VNet に。
PRIVATE_DNS_ZONE_CONTRIBUTOR = "b12aa53e-6015-4669-85d0-8515ebb3ae7f"
NETWORK_CONTRIBUTOR = "4d97b98b-1d4f-4787-a291-c67834d212e7"
IPAM_POOL_USER = "7b3e853f-ad5d-4fb5-a7b8-56a3581c7037"
# AI サービス向けのガードレール。利用者のサブスクリプションと、基盤の両方に掛ける。
AI_GUARDRAILS = ("Enforce-GR-CogServ0", "Enforce-GR-MachLearn0", "Enforce-GR-OpenAI0")


@dataclass(frozen=True)
class Assigned:
    """管理グループに直接割り当てられているポリシー。"""

    group: str
    """管理グループの名前。最上位は ""。"""
    name: str
    properties: Mapping[str, Any]
    principal_id: str | None

    @property
    def key(self) -> tuple[str, str]:
        return (self.group, self.name)

    def parameter(self, name: str) -> Any:
        return self.properties["parameters"][name]["value"]


def list_assigned(arm: ArmClient, hierarchy: Mapping[str, Any]) -> list[Assigned]:
    """階層の中の管理グループに、直接割り当てられているポリシーをすべて読む。"""
    groups = {"": hierarchy["top_resource_id"]} | {
        name: group["resource_id"] for name, group in hierarchy["groups"].items()
    }
    return [
        Assigned(
            group=name,
            name=item["name"],
            properties=item["properties"],
            principal_id=(item.get("identity") or {}).get("principalId"),
        )
        for name, resource_id in groups.items()
        for item in arm.list(
            f"{resource_id}/providers/Microsoft.Authorization/policyAssignments",
            ASSIGNMENT_API,
            **{"$filter": "atExactScope()"},
        )
    ]


def held_on(
    arm: ArmClient, platform: Platform, items: Iterable[Assigned], scopes: Collection[str]
) -> set[tuple[str, str, str]]:
    """割り当ての修復用の ID が、`scopes`（小文字のリソース ID）に直接持つロール。

    （ID のオブジェクト ID、ロールの ID、範囲）の一覧。どれも小文字。
    """
    principals = {item.principal_id.lower() for item in items if item.principal_id}
    rows = arm.graph(
        "authorizationresources"
        " | where type =~ 'microsoft.authorization/roleassignments'"
        f" | where tolower(tostring(properties.scope)) in ({_quoted(scopes)})"
        " | project principal = tolower(tostring(properties.principalId)),"
        " role = tolower(tostring(properties.roleDefinitionId)),"
        " scope = tolower(tostring(properties.scope))",
        management_groups=[platform.tenant_id],
    )
    return {
        (row["principal"], row["role"].rsplit("/", 1)[-1], row["scope"])
        for row in rows
        if row["principal"] in principals
    }


def _quoted(values: Iterable[str]) -> str:
    return ", ".join(f"'{value}'" for value in sorted(values))


def would_be_denied(
    arm: ArmClient, hierarchy: Mapping[str, Any], subscription_ids: list[str]
) -> list[tuple[str, str, str]]:
    """違反を拒否しているポリシーに、違反しているリソース（リソース ID、割り当て、ポリシー）。

    いまは動いていても、次に更新するときに拒否される。
    """
    enforced = {
        item.name.lower()
        for item in list_assigned(arm, hierarchy)
        if item.properties.get("enforcementMode") != "DoNotEnforce"
    }
    rows = arm.graph(
        "policyresources"
        " | where type =~ 'microsoft.policyinsights/policystates'"
        " | where properties.complianceState =~ 'NonCompliant'"
        " | where properties.policyDefinitionAction =~ 'deny'"
        " | project resource = tostring(properties.resourceId),"
        " assignment = tostring(properties.policyAssignmentName),"
        " policy = tostring(properties.policyDefinitionReferenceId)",
        subscriptions=subscription_ids,
    )
    return sorted(
        (row["resource"], row["assignment"], row["policy"])
        for row in rows
        if row["assignment"].lower() in enforced
    )


def comparable(item: Assigned, top_id: str) -> dict[str, Any]:
    """階層の間で比べるための形。最上位の ID だけが違うはずなので、そこを置き換える。"""
    properties = item.properties
    definition = properties["policyDefinitionId"].replace(
        naming.management_group_resource_id(top_id), "<top>"
    )
    return {
        "definition": definition.lower(),
        "enforcement": properties.get("enforcementMode"),
        "parameters": properties.get("parameters") or {},
        "not_scopes": properties.get("notScopes") or [],
        "has_identity": item.principal_id is not None,
    }


class PolicySpec:
    """`hierarchy_key` に root（本番）か canary（検証用）を入れて継承する。"""

    hierarchy_key: ClassVar[str]

    @pytest.fixture(scope="class")
    @classmethod
    def hierarchy(cls, hierarchies: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return hierarchies[cls.hierarchy_key]

    @pytest.fixture(scope="class")
    @classmethod
    def assigned(cls, arm: ArmClient, hierarchy: dict[str, Any]) -> dict[tuple[str, str], Assigned]:
        return {item.key: item for item in list_assigned(arm, hierarchy)}

    @pytest.mark.req("FR-GOV-02")
    def test_expected_assignments_are_in_place(
        self, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """設計が前提にしている割り当てが、決めた管理グループにあること。"""
        missing = [
            (group, name)
            for group, names in EXPECTED.items()
            for name in names
            if (group, name) not in assigned
        ]
        assert missing == []

    @pytest.mark.req("FR-GOV-08")
    def test_ai_guardrails_cover_platform_and_landing_zones(
        self, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """AI サービス向けのガードレールを、基盤と利用者の両方に割り当てていること。"""
        missing = [
            (group, name)
            for group in ("platform", "landingzones")
            for name in AI_GUARDRAILS
            if (group, name) not in assigned
        ]
        assert missing == []

    @pytest.mark.req("FR-GOV-10")
    def test_service_guardrails_follow_the_profile(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """サービス別のガードレールを、切り替え項目どおりに、拒否または記録だけにしていること。"""
        recorded_only = {
            group: sorted(
                name
                for (owner, name), item in assigned.items()
                if owner == group and item.properties.get("enforcementMode") == "DoNotEnforce"
            )
            for group in ("platform", "landingzones")
        }
        if platform.toggles["guardrails_enforced"]:
            assert recorded_only == {"platform": [], "landingzones": []}
        else:
            # 記録だけにするのは、ライブラリが決めたもの。基盤と利用者とで同じ。
            assert recorded_only["platform"] == recorded_only["landingzones"]
            assert {"Enforce-Encrypt-CMK0", *AI_GUARDRAILS} <= set(recorded_only["platform"])
        # ほかの管理グループには、記録だけの割り当てを置かない。
        elsewhere = [
            key
            for key, item in assigned.items()
            if key[0] not in recorded_only
            and item.properties.get("enforcementMode") == "DoNotEnforce"
        ]
        assert elsewhere == []

    @pytest.mark.req("FR-GOV-10", "NFR-CST-01")
    def test_network_guardrails_need_only_what_the_platform_has(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """基盤の部品がないと満たせないガードレールは、部品があるときだけ有効にしていること。

        サブネットの経路表は、払い出しがいつも付けるので、ファイアウォールがなくても拒否にする。
        """
        ddos = "Modify" if platform.toggles["ddos_protection"] == "network" else "Disabled"
        for group in ("platform", "landingzones"):
            item = assigned[(group, "Enforce-GR-Network0")]
            assert item.parameter("subnetUdr") == "Deny", group
            assert item.parameter("vnetModifyDdos") == ddos, group

    @pytest.mark.req("FR-GOV-10", "FR-IAM-04")
    def test_ddos_assignments_can_join_the_plan(
        self,
        arm: ArmClient,
        platform: Platform,
        assigned: dict[tuple[str, str], Assigned],
        eventually: Callable[..., Any],
    ) -> None:
        """VNet を DDoS 保護プランに関連付ける割り当ての修復用の ID が、プランに参加できること。

        ライブラリはプランへのロールを出さないので、基盤が、プランだけを範囲にして与える
        （modules/policy の ddos_join_role_assignments）。
        VNet の本体は IPAM のプールを指しているので、書き戻すには、プールを使う権限
        （IPAM Pool User。ネットワークの管理を範囲にする）も要る。
        プランがない構成と、検証用の階層では与えない。
        """
        resources = naming.platform_resources(platform)
        plan = resources["ddos_protection_plan_id"].lower()
        manager = resources["network_manager_id"].lower()
        joins = [
            item
            for (_, name), item in assigned.items()
            if name.lower() in {"enable-ddos-vnet", "enforce-gr-network0"} and item.principal_id
        ]
        assert joins
        wanted = self.hierarchy_key == "root" and platform.toggles["ddos_protection"] == "network"
        expected = {
            (item.principal_id.lower(), role, scope)
            for item in joins
            for role, scope in ((NETWORK_CONTRIBUTOR, plan), (IPAM_POOL_USER, manager))
        }

        def check() -> None:
            held = held_on(arm, platform, joins, {plan, manager})
            assert held == (expected if wanted else set())

        eventually(check)

    @pytest.mark.req("FR-MGT-05", "FR-IAM-04")
    def test_vm_agent_assignments_can_use_the_shared_resources(
        self,
        arm: ArmClient,
        platform: Platform,
        assigned: dict[tuple[str, str], Assigned],
        eventually: Callable[..., Any],
    ) -> None:
        """仮想マシンの監視と変更履歴を配る割り当ての ID が、基盤のリソースを使えること。

        監視エージェントの ID を仮想マシンに付けるロールと、変更履歴のデータ収集ルールに
        関連付けるロール（modules/policy の vm_agent_role_assignments）。切り替え項目が無効の
        ときは割り当てがなく、検証用の階層ではロールを与えない。どちらも、何も持たないこと。
        """
        resources = naming.platform_resources(platform)
        shared = {
            resources["monitor_agent_identity_id"].lower(): roles.MANAGED_IDENTITY_OPERATOR,
            resources["data_collection_rule_ids"][
                "changetracking"
            ].lower(): roles.MONITORING_CONTRIBUTOR,
        }
        expected = {
            (item.principal_id.lower(), shared[value.lower()], value.lower())
            for item in assigned.values()
            if item.principal_id
            for parameter in (item.properties.get("parameters") or {}).values()
            if isinstance(value := parameter.get("value"), str) and value.lower() in shared
        }
        if platform.toggles["vm_insights"] or platform.toggles["change_tracking"]:
            assert expected

        def check() -> None:
            held = held_on(arm, platform, assigned.values(), shared)
            assert held == (expected if self.hierarchy_key == "root" else set())

        eventually(check)

    @pytest.mark.req("NFR-CST-01")
    def test_costly_assignments_follow_the_profile(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """費用のかかる機能を自動で有効にする割り当ては、切り替え項目が有効なときだけあること。"""
        names = {name for _, name in assigned}
        for gate in config.load_policy_gates(CONFIG_DIR):
            present = sorted(names & set(gate.assignments))
            if gate.is_open(platform.toggles):
                assert present == sorted(gate.assignments), gate.toggle
            else:
                assert present == [], gate.toggle

    @pytest.mark.req("FR-SEC-02", "NFR-CST-01")
    def test_assignments_the_platform_does_not_use_are_absent(
        self, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """使わないと決めた割り当て（サブスクリプションの設定を自動で変えるもの）がないこと。

        Defender for Cloud のプランと通知先、アクティビティログの送信、サービス正常性の通知は、
        Terraform が設定する。ポリシーには設定させない。
        """
        removed = set(config.load_removed_policy_assignments(CONFIG_DIR))

        assert {
            "Deploy-MDFC-Config-H224",
            "Deploy-AzActivity-Log",
            "Deploy-SvcHealth-BuiltIn",
        } <= removed
        assert sorted(key for key in assigned if key[1] in removed) == []

    @pytest.mark.req("FR-GOV-02")
    def test_assignments_carry_no_placeholder_values(
        self, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """割り当てのパラメーターと違反のメッセージに、ALZ ライブラリの仮の値が残っていないこと。"""
        found = {
            key: [
                value
                for part in ("parameters", "nonComplianceMessages")
                for _, value in plan.strings(item.properties.get(part), "")
                if plan.PLACEHOLDER.search(value)
            ]
            for key, item in assigned.items()
        }
        assert {key: values for key, values in found.items() if values} == {}

    @pytest.mark.req("FR-GOV-02", "FR-MGT-03")
    def test_assignments_point_at_the_platform_resources(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """割り当てが、命名規則どおりの基盤のリソース（ログの保存先など）を指すこと。"""
        resources = naming.platform_resources(platform)
        workspace = resources["log_analytics_workspace_id"]

        sql_auditing = assigned[("landingzones", "Deploy-AzSqlDb-Auditing")]
        assert sql_auditing.parameter("logAnalyticsWorkspaceId") == workspace

        dns = assigned[("corp", "Deploy-Private-DNS-Zones")]
        assert dns.parameter("dnsZoneSubscriptionId") == platform.subscriptions["connectivity"]
        assert dns.parameter("dnsZoneResourceGroupName") == resources["dns_resource_group_name"]
        assert dns.parameter("dnsZoneRegion") == platform.primary_region.name

        # AMBA のアラートは、Terraform が置く置き場所（名前、場所、タグが同じ）と、
        # management スタックが作る ID を使う（ADR-0044）。
        if platform.toggles["amba"]:
            settings = naming.subscription_settings(platform, platform.subscriptions["management"])
            vm = assigned[("landingzones", "Deploy-AMBA-VM")]
            assert (
                vm.parameter("ALZMonitorResourceGroupName")
                == (settings["amba_resource_group_id"].rsplit("/", 1)[-1])
            )
            assert vm.parameter("ALZMonitorResourceGroupLocation") == platform.primary_region.name
            assert vm.parameter("ALZMonitorResourceGroupTags") == platform.tags
            assert (
                vm.parameter("BYOUserAssignedManagedIdentityResourceId")
                == (resources["amba_identity_id"])
            )
            # 1 日の取り込み上限を置かないので、上限に達したときのアラートは作らない。
            management = assigned[("management", "Deploy-AMBA-Management")]
            assert management.parameter("LAWDailyCapLimitPolicyEffect") == "disabled"

    @pytest.mark.req("FR-NET-03")
    def test_landing_zone_networks_must_use_the_address_pools(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """利用者の VNet に、基盤の IPAM プール以外からアドレスを取らせないこと。"""
        item = assigned[("landingzones", "Deny-VNet-Without-Ipam")]
        manager = naming.platform_resources(platform)["network_manager_id"]

        assert item.parameter("networkManagerId") == manager
        assert item.parameter("effect") == "Deny"
        assert item.properties["enforcementMode"] == "Default"

    @pytest.mark.req("FR-GOV-08")
    def test_landing_zones_deploy_only_the_approved_models(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """利用者の Foundry に、基盤の設定で認めたモデルだけを置かせること。"""
        item = assigned[("landingzones", "Deny-AI-Unapproved-Model")]
        models = platform.ai_models

        assert item.parameter("allowedPublishers") == list(models.publishers)
        assert item.parameter("allowedAssetIds") == list(models.assets)
        limited = bool(models.publishers or models.assets)
        assert item.parameter("effect") == ("Deny" if limited else "Disabled")
        assert item.properties["enforcementMode"] == "Default"
        # 基盤の管理グループには掛けない（ポータルのモデルは、管理グループの階層の外にある）。
        assert [key for key in assigned if key[1] == "Deny-AI-Unapproved-Model"] == [
            ("landingzones", "Deny-AI-Unapproved-Model")
        ]

    @pytest.mark.req("FR-NET-15", "FR-NET-16")
    def test_spoke_private_dns_zones_are_limited_and_linked_to_every_hub(
        self,
        arm: ArmClient,
        platform: Platform,
        hierarchy: dict[str, Any],
        assigned: dict[tuple[str, str], Assigned],
        eventually: Callable[..., Any],
    ) -> None:
        """利用者の Private DNS ゾーンを、サービスが作るものだけにし、すべてのハブにリンクすること。

        リンクの割り当ては、ハブ（リージョン）ごとに 1 つ。修復用の ID は、landingzones で
        ゾーンを読み書きでき、そのハブの VNet にだけリンクできる。検証用の階層では、
        ハブの VNet のロールを割り当てない（修復が動かないため）。
        """
        deny = assigned[("landingzones", "Deny-Spoke-Dns-Zones")]
        assert deny.parameter("effect") == "Deny"
        assert deny.properties["enforcementMode"] == "Default"

        networks = naming.platform_resources(platform)["network_regions"]
        expected = {
            f"Deploy-Hub-Dns-Link-{region.short_name}": networks[region.name][
                "hub_virtual_network_id"
            ]
            for region in platform.regions.values()
        }
        links = {
            name: item
            for (group, name), item in assigned.items()
            if group == "landingzones" and name.startswith("Deploy-Hub-Dns-Link-")
        }
        assert {name: item.parameter("hubVirtualNetworkId") for name, item in links.items()} == (
            expected
        )
        assert [name for name, item in links.items() if item.principal_id is None] == []
        assert [
            name for name, item in links.items() if item.properties["enforcementMode"] != "Default"
        ] == []

        group = hierarchy["groups"]["landingzones"]["resource_id"].lower()

        def check() -> None:
            for name, item in links.items():
                rows = arm.graph(
                    "authorizationresources"
                    " | where type =~ 'microsoft.authorization/roleassignments'"
                    f" | where properties.principalId =~ '{item.principal_id}'"
                    " | project scope = tostring(properties.scope),"
                    " role = tostring(properties.roleDefinitionId)",
                    management_groups=[platform.tenant_id],
                )
                held = {
                    (row["scope"].lower(), row["role"].rsplit("/", 1)[-1].lower()) for row in rows
                }
                wanted = {(group, PRIVATE_DNS_ZONE_CONTRIBUTOR)}
                if self.hierarchy_key == "root":
                    wanted.add((expected[name].lower(), NETWORK_CONTRIBUTOR))
                assert held == wanted, name

        eventually(check)

    @pytest.mark.req("FR-NET-09", "FR-IAM-04")
    def test_private_endpoints_can_be_registered_in_every_zone(
        self,
        arm: ArmClient,
        platform: Platform,
        assigned: dict[tuple[str, str], Assigned],
        eventually: Callable[..., Any],
    ) -> None:
        """プライベートエンドポイントの名前を登録する ID が、どのゾーンにも登録できること。

        ライブラリは一部のゾーンの分しかロールを出さないので、基盤が、ゾーンの置き場所を範囲にして
        与える（modules/policy の dns_registration_role_assignments）。検証用の階層では与えない。
        """
        group = naming.platform_resources(platform)["dns_resource_group_id"].lower()
        items = [item for (_, name), item in assigned.items() if name == "Deploy-Private-DNS-Zones"]
        assert items
        expected = {
            (item.principal_id.lower(), PRIVATE_DNS_ZONE_CONTRIBUTOR, group)
            for item in items
            if item.principal_id
        }
        assert len(expected) == len(items)

        def check() -> None:
            held = held_on(arm, platform, items, {group})
            assert held == (expected if self.hierarchy_key == "root" else set())

        eventually(check)

    @pytest.mark.req("FR-GOV-06")
    def test_untagged_platform_resources_are_audited(
        self, platform: Platform, assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """基盤のサブスクリプションで、共通タグのないリソースとリソースグループを検出していること。"""
        assert "deployed_by" in platform.tags
        for name in ("Audit-Tag-DeployedBy", "Audit-Tag-DeployedBy-Rg"):
            item = assigned[("platform", name)]
            assert item.parameter("mandatoryTags") == ["deployed_by"]
            assert item.parameter("effect") == "Audit"
            assert item.properties["enforcementMode"] == "Default"

    @pytest.mark.req("FR-GOV-02")
    def test_custom_definitions_live_at_the_top_group(
        self, arm: ArmClient, hierarchy: dict[str, Any], assigned: dict[tuple[str, str], Assigned]
    ) -> None:
        """独自の定義は最上位の管理グループに置き、割り当ては自分の階層の定義だけを使うこと。"""
        top = hierarchy["top_resource_id"]
        definitions = "/providers/Microsoft.Authorization/"
        for name in (
            "Audit-Tags-Mandatory",
            "Audit-Tags-Mandatory-Rg",
            "Deny-Spoke-Private-DNS-Zones",
            "Deny-VNet-Without-Ipam",
            "Deploy-Private-DNS-Zone-Hub-Link",
        ):
            assert arm.get(f"{top}{definitions}policyDefinitions/{name}", DEFINITION_API)

        elsewhere = [
            (key, item.properties["policyDefinitionId"])
            for key, item in assigned.items()
            if "/managementgroups/" in item.properties["policyDefinitionId"].lower()
            and not item.properties["policyDefinitionId"].lower().startswith(top.lower() + "/")
        ]
        assert elsewhere == []

    @pytest.mark.req("FR-IAM-04", "FR-GOV-07")
    def test_remediation_identities_hold_only_allowed_roles(
        self,
        arm: ArmClient,
        platform: Platform,
        policy_roles: dict[str, str],
        assigned: dict[tuple[str, str], Assigned],
        eventually: Callable[..., Any],
    ) -> None:
        """修復に使うマネージド ID が、許可したロールだけを持ち、ロールを欠いていないこと。"""
        identities = {
            item.principal_id.lower(): key for key, item in assigned.items() if item.principal_id
        }
        assert identities, "修復用の ID を持つ割り当てがありません"

        def check() -> None:
            held: dict[tuple[str, str], set[str]] = {key: set() for key in identities.values()}
            principal_ids = sorted(identities)
            for start in range(0, len(principal_ids), 50):
                chunk = ", ".join(f"'{value}'" for value in principal_ids[start : start + 50])
                rows = arm.graph(
                    "authorizationresources"
                    " | where type =~ 'microsoft.authorization/roleassignments'"
                    f" | where properties.principalId in~ ({chunk})"
                    " | project principal = tostring(properties.principalId),"
                    " role = tostring(properties.roleDefinitionId)",
                    management_groups=[platform.tenant_id],
                )
                for row in rows:
                    key = identities[row["principal"].lower()]
                    held[key].add(row["role"].rsplit("/", 1)[-1].lower())

            outside = {key: sorted(roles - set(policy_roles)) for key, roles in held.items()}
            assert {key: roles for key, roles in outside.items() if roles} == {}

            # ポリシーが「修復に要る」と宣言しているロールがあるのに、何も持っていないもの。
            # ガードレール（Enforce-*）の一部は、ID を持つが修復にロールを求めない。
            without = sorted(
                key
                for key, roles in held.items()
                if not roles
                and not key[1].startswith("Enforce-")
                and not (self.hierarchy_key == "canary" and key[1] in ROLES_ONLY_ON_RESOURCES)
            )
            assert without == []

        eventually(check)

    @pytest.mark.req("FR-SEC-08")
    def test_benchmark_leaves_out_what_is_covered_elsewhere(
        self, arm: ArmClient, platform: Platform, hierarchy: dict[str, Any]
    ) -> None:
        """MCSB の割り当てから、config/policy.yaml に書いたポリシーと、ALZ と同じポリシーを
        除外していること。

        同じ違反を、Defender for Cloud の推奨事項と、ALZ の割り当ての非準拠の、2 か所に
        出さないため。
        除外は、ポリシーを選んで掛ける（MCSB の割り当ての全体は除外しない）。
        """
        top = hierarchy["top_id"]
        members = {
            version: benchmark_members(arm, naming.benchmark_initiative_id(version))
            for version in naming.BENCHMARK
        }
        assignments = {
            version: naming.management_group_resource_id(top)
            + f"/providers/Microsoft.Authorization/policyAssignments/{assignment}"
            for version, (assignment, _) in naming.BENCHMARK.items()
        }

        def placed(group: str) -> dict[str, dict[str, Any]]:
            group_id = top if group == "root" else hierarchy["groups"][group]["id"]
            path = (
                naming.management_group_resource_id(group_id)
                + "/providers/Microsoft.Authorization/policyExemptions"
            )
            return {
                item["name"]: item["properties"]
                for item in arm.list(path, POLICY_EXEMPTION_API, **{"$filter": "atExactScope()"})
            }

        found = {group: placed(group) for group in ("root", "platform", "landingzones", "corp")}

        # config/policy.yaml に書いたもの。版ごとに、その版にあるポリシーだけ。
        for item in config.benchmark_exemptions(platform, CONFIG_DIR):
            for group in item["management_groups"]:
                here = found.get(group) or placed(group)
                for version, references in members.items():
                    expected = sorted(
                        {ref for guid in item["policies"] for ref in references.get(guid, [])}
                    )
                    name = f"{item['name']}-{version}"
                    if not expected:
                        assert name not in here, (group, name)
                        continue
                    assert name in here, (group, name)
                    assert here[name]["policyAssignmentId"].lower() == assignments[version].lower()
                    assert sorted(here[name]["policyDefinitionReferenceIds"]) == expected

        # ALZ と同じポリシー。たとえば、landingzones の「ストレージ アカウントへの安全な転送を
        # 有効にする」（Deny-Storage-http）と、最上位の、監査のログを送る設定
        # （Deploy-Diag-LogsAudit）。
        secure_transfer = members["v2"]["404c3081-a854-4457-ae30-26a93ef643f9"]
        assert set(secure_transfer) <= set(
            found["landingzones"]["alz-overlap-v2"]["policyDefinitionReferenceIds"]
        )
        assert "alz-overlap-v2" in found["root"]

        # MCSB の割り当てを丸ごと除外しているものは、ない。
        whole = [
            (group, name)
            for group, items in found.items()
            for name, properties in items.items()
            if properties["policyAssignmentId"].lower()
            in {assignment.lower() for assignment in assignments.values()}
            and not properties.get("policyDefinitionReferenceIds")
        ]
        assert whole == []
