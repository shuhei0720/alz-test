"""本番の階層のポリシーの仕様。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import defender_checks
import pytest
from conftest import exemptions_from_platform_policies
from policy_checks import (
    DEFINITION_API,
    PolicySpec,
    comparable,
    list_assigned,
    would_be_denied,
)

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform

ROLE_ASSIGNMENT_API = "2022-04-01"
DNS_ZONE_API = "2024-06-01"
NETWORK_API = "2026-03-01"


def _sends_to_workspace(platform: Platform) -> list[tuple[str, str]]:
    """ログの保存先へ送る設定を、修復で作る割り当て（管理グループの名前、割り当ての名前）。"""
    logs = (
        "Deploy-Diag-LogsCat" if platform.toggles["resource_logs_all"] else "Deploy-Diag-LogsAudit"
    )
    return [("", logs), ("landingzones", "Deploy-AzSqlDb-Auditing")]


class TestPolicy(PolicySpec):
    hierarchy_key = "root"


@pytest.mark.req("FR-GOV-03")
def test_real_hierarchy_carries_what_was_verified_on_the_canary(
    arm: ArmClient, hierarchies: dict[str, dict[str, Any]]
) -> None:
    """本番の階層の割り当てが、検証用の階層で確かめたものと同じであること。"""
    live = {
        key: {
            item.key: comparable(item, hierarchy["top_id"])
            for item in list_assigned(arm, hierarchy)
        }
        for key, hierarchy in hierarchies.items()
    }

    assert sorted(live["root"]) == sorted(live["canary"])
    different = [key for key in live["root"] if live["root"][key] != live["canary"][key]]
    assert different == []


@pytest.mark.req("FR-GOV-07", "FR-MGT-01")
def test_remediation_identities_can_use_the_log_workspace(
    arm: ArmClient,
    platform: Platform,
    hierarchies: dict[str, dict[str, Any]],
    eventually: Callable[..., Any],
) -> None:
    """ログの保存先へ送る設定を修復するポリシーの ID が、保存先を対象にしたロールを持つこと。

    ロールがないと、修復タスクは保存先を参照できずに失敗する。
    """
    workspace = naming.platform_resources(platform)["log_analytics_workspace_id"]
    assigned = {item.key: item for item in list_assigned(arm, hierarchies["root"])}
    principals = {key: assigned[key].principal_id for key in _sends_to_workspace(platform)}
    assert all(principals.values()), principals

    def check() -> None:
        on_workspace = {
            item["properties"]["principalId"].lower()
            for item in arm.list(
                f"{workspace}/providers/Microsoft.Authorization/roleAssignments",
                ROLE_ASSIGNMENT_API,
                **{"$filter": "atScope()"},
            )
            if item["properties"]["scope"].lower() == workspace.lower()
        }
        missing = [key for key, value in principals.items() if value.lower() not in on_workspace]
        assert missing == []

    eventually(check)


@pytest.mark.req("FR-SEC-02", "NFR-CST-01")
def test_policy_leaves_the_defender_settings_alone(arm: ArmClient, platform: Platform) -> None:
    """ポリシーを適用して修復した後も、Defender for Cloud のプランと通知先が、設定どおりであること。

    有効なプランは、設定に書いたものだけ。ポリシーが、ほかのプランを有効にしていないこと。
    自動で割り当てられた MCSB（SecurityCenterBuiltIn）が、どの基盤用サブスクリプションにも
    残っていないこと（このスタックが、最上位に MCSB を割り当てた後に消す）。
    """
    found = {
        name: defender_checks.problems(arm, platform, subscription_id)
        for name, subscription_id in platform.subscriptions.items()
    }
    assert {name: problems for name, problems in found.items() if problems} == {}


@pytest.mark.req("FR-GOV-10", "NFR-CST-01")
def test_hub_networks_are_protected_by_the_ddos_plan(arm: ArmClient, platform: Platform) -> None:
    """DDoS 保護プランを置く構成では、ハブの VNet が、プランに関連付いていること。

    ハブの VNet は、ポリシーより先にできる。関連付けるのは、このスタックの修復（Modify）。
    関連付かないままだと、守られていないのに、プランの費用だけがかかる。
    """
    if platform.toggles["ddos_protection"] != "network":
        pytest.skip("DDoS 保護プランを置かない構成（free）")
    resources = naming.platform_resources(platform)
    plan = resources["ddos_protection_plan_id"].lower()
    for name, region in resources["network_regions"].items():
        hub = arm.get(region["hub_virtual_network_id"], NETWORK_API)["properties"]
        assert hub.get("enableDdosProtection") is True, name
        assert hub["ddosProtectionPlan"]["id"].lower() == plan, name


@pytest.mark.req("FR-GOV-02", "FR-GOV-10")
def test_platform_resources_pass_the_enforced_guardrails(
    arm: ArmClient,
    platform: Platform,
    hierarchies: dict[str, dict[str, Any]],
    eventually: Callable[..., Any],
) -> None:
    """基盤のリソースが、拒否で強制しているポリシーに違反していないこと。

    違反していると、いまは動いていても、次に更新するときに拒否される。
    作った直後は、適用除外がまだ効いていないときの評価が、少しの間残ることがある。
    """
    subscriptions = list(platform.subscriptions.values())

    def check() -> None:
        assert would_be_denied(arm, hierarchies["root"], subscriptions) == []

    eventually(check)


@pytest.mark.req("FR-GOV-10", "FR-NET-13")
def test_platform_subscriptions_carry_only_the_designed_exemptions(
    arm: ArmClient, platform: Platform, hierarchies: dict[str, dict[str, Any]]
) -> None:
    """基盤用のサブスクリプションの中にある、基盤のポリシーの適用除外が、設計どおりであること。

    ログの保存先と書き出し先のストレージの、信頼済みの Azure サービスの例外
    （ADR-0041、ADR-0042）と、ハブのサブネットの経路表（接続用サブスクリプション全体。部品が
    ない free でも置く）。どれも、そのポリシー 1 本だけを外す。
    """
    resources = naming.platform_resources(platform)
    platform_group = naming.management_group_resource_id(
        hierarchies["root"]["groups"]["platform"]["id"]
    )

    def designed(scope: str, name: str, assignment: str, policy: str) -> tuple[str, ...]:
        return (
            f"{scope}/providers/Microsoft.Authorization/policyExemptions/{name}".lower(),
            f"{platform_group}/providers/Microsoft.Authorization/policyAssignments/{assignment}".lower(),
            policy,
        )

    expected = {
        designed(
            resources["logs_resource_group_id"],
            "log-storage-trusted-services",
            "Enforce-GR-Storage0",
            "Deny-Storage-NetworkAclsBypass",
        ),
        designed(
            resources["log_archive_resource_group_id"],
            "log-archive-trusted-services",
            "Enforce-GR-Storage0",
            "Deny-Storage-NetworkAclsBypass",
        ),
        # 範囲は、接続用サブスクリプション全体（リージョンを足したときに、サブネットより先に
        # 外れているように）。
        designed(
            f"/subscriptions/{platform.subscriptions['connectivity']}",
            "hub-subnets-without-route-table",
            "Enforce-GR-Network0",
            "Deny-Subnet-Without-Udr",
        ),
    }
    found = {
        (
            item["id"].lower(),
            item["properties"]["policyAssignmentId"].lower(),
            *item["properties"].get("policyDefinitionReferenceIds", []),
        )
        for subscription_id in platform.subscriptions.values()
        for item in exemptions_from_platform_policies(arm, subscription_id)
    }
    assert found == expected


@pytest.mark.req("FR-NET-09")
def test_dns_policy_registers_into_zones_that_exist(
    arm: ArmClient, platform: Platform, hierarchies: dict[str, dict[str, Any]]
) -> None:
    """Private Endpoint のレコードを登録するポリシーの登録先と、実際にあるゾーンが、一致すること。

    ゾーンが足りないと、修復（レコードの登録）が失敗する。ALZ ライブラリを更新してゾーンが増えたら、
    ここで気づく。
    """
    assigned = {item.key: item for item in list_assigned(arm, hierarchies["root"])}
    dns = assigned[("corp", "Deploy-Private-DNS-Zones")]
    parameters = arm.get(dns.properties["policyDefinitionId"], DEFINITION_API)["properties"][
        "parameters"
    ]
    region = dns.parameter("dnsZoneRegion")
    code = parameters["dnzZoneRegionShortNames"]["defaultValue"][region]
    targeted = {
        name.replace("{regionName}", region).replace("{regionCode}", code)
        for name in parameters["dnsZoneNames"]["defaultValue"].values()
        if name  # 名前が空の項目は、ゾーンを使わないサービス
    }

    group = naming.platform_resources(platform)["dns_resource_group_id"]
    existing = {
        zone["name"]
        for zone in arm.list(f"{group}/providers/Microsoft.Network/privateDnsZones", DNS_ZONE_API)
    }
    assert sorted(targeted - existing) == []
    assert sorted(existing - targeted) == []
