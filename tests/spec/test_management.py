"""management スタックの仕様。運用ログの保存先、仮想マシンの監視の準備、通知、予算。

uv run pytest tests/spec/test_management.py --live
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import defender_checks
import pytest
import storage_checks
import subscription_checks

from alzkit import amba, config, naming, seed_resources
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])

RESOURCE_GROUP_API = "2025-04-01"
WORKSPACE_API = "2026-03-01"
TABLE_API = "2026-03-01"
IDENTITY_API = "2024-11-30"
RULE_API = "2024-03-11"
BUDGET_API = "2026-06-01"
GROUP_DIAGNOSTIC_API = "2021-05-01-preview"

# 切り替え項目が有効なときだけ作るデータ収集ルール。
RULE_TOGGLES = {"changetracking": "change_tracking"}


@pytest.fixture(scope="module")
def resources(platform: Platform) -> dict[str, Any]:
    return naming.platform_resources(platform)


@pytest.fixture(scope="module")
def logging() -> config.Logging:
    return config.load_logging(PATHS.config)


@pytest.fixture(scope="module")
def workspace(arm: ArmClient, resources: dict[str, Any]) -> dict[str, Any]:
    return arm.get(resources["log_analytics_workspace_id"], WORKSPACE_API)


@pytest.mark.req("FR-MGT-01", "NFR-CST-04")
def test_workspace_sits_in_the_management_subscription_and_bills_by_usage(
    platform: Platform, workspace: dict[str, Any], logging: config.Logging
) -> None:
    management = f"/subscriptions/{platform.subscriptions['management']}/"
    assert workspace["id"].lower().startswith(management.lower())
    assert workspace["location"] == platform.primary_region.name

    properties = workspace["properties"]
    # 使った分だけ払う。予約の割引（コミットメント）は、使わなくても費用がかかる。
    assert properties["sku"]["name"].lower() == "pergb2018"
    assert properties["retentionInDays"] == logging.retention_days
    # 1 日あたりの取り込み上限は設けない。上限に達すると、その日の残りのログが失われる。
    assert properties["workspaceCapping"]["dailyQuotaGb"] == -1


@pytest.mark.req("NFR-SEC-04")
def test_workspace_accepts_only_entra_id(workspace: dict[str, Any]) -> None:
    features = workspace["properties"]["features"]
    assert features["disableLocalAuth"] is True
    # 利用者は、自分が読めるリソースのログだけを検索できる。
    assert features["enableLogAccessUsingOnlyResourcePermissions"] is True


@pytest.mark.req("FR-MGT-02")
def test_audit_tables_are_kept_for_the_long_term(
    arm: ArmClient, resources: dict[str, Any], logging: config.Logging
) -> None:
    assert logging.long_term_retention, "長期保管するテーブルが 1 つもない"
    for table, days in logging.long_term_retention.items():
        properties = arm.get(
            f"{resources['log_analytics_workspace_id']}/tables/{table}", TABLE_API
        )["properties"]
        assert properties["totalRetentionInDays"] == days, table


@pytest.mark.req("FR-MGT-05")
def test_monitor_agent_identity_is_ready(arm: ArmClient, resources: dict[str, Any]) -> None:
    identity = arm.get(resources["monitor_agent_identity_id"], IDENTITY_API)
    assert identity["properties"]["principalId"]


@pytest.mark.req("FR-MGT-03", "NFR-CST-01")
def test_amba_identity_or_cleanup_follows_the_toggle(
    arm: ArmClient,
    platform: Platform,
    resources: dict[str, Any],
    eventually: Callable[..., Any],
) -> None:
    """AMBA が有効なら、ログ検索のアラートの ID があること。無効なら、ID がなく、
    AMBA のポリシーが作ったルールが、置き場所（払い出しの分は、そのスタックが消す）の外に
    残っていないこと。
    """
    identity = arm.get_or_none(resources["amba_identity_id"], IDENTITY_API)
    if platform.toggles["amba"]:
        assert identity is not None and identity["properties"]["principalId"]
        return
    assert identity is None
    placement = f"/resourcegroups/{resources['subscription_settings']['amba_resource_group_name']}/"

    def check() -> None:
        left = [rule for rule, _ in amba.rules(arm, platform) if placement not in rule.lower()]
        assert left == []

    eventually(check)


@pytest.mark.req("FR-MGT-05", "NFR-CST-01")
def test_data_collection_rules_follow_the_profile(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    workspace_id = resources["log_analytics_workspace_id"].lower()
    for name, rule_id in resources["data_collection_rule_ids"].items():
        toggle = RULE_TOGGLES.get(name)
        rule = arm.get_or_none(rule_id, RULE_API)
        if toggle is not None and not platform.toggles[toggle]:
            assert rule is None, f"{name}: {toggle} が無効なのに、ルールがある"
            continue
        assert rule is not None, name
        destinations = rule["properties"]["destinations"]["logAnalytics"]
        assert [item["workspaceResourceId"].lower() for item in destinations] == [workspace_id]


@pytest.mark.req("FR-SEC-02")
@pytest.mark.parametrize("name", ["management", "security"])
def test_defender_plans_and_contacts_follow_the_config(
    name: str, arm: ArmClient, platform: Platform
) -> None:
    """管理用とセキュリティ用のサブスクリプションで、有効なプランと通知先が、設定どおりであること。

    自動で割り当てられた MCSB は、policy のスタックが消すので、そちらの検査で確かめる。
    """
    subscription_id = platform.subscriptions[name]
    assert defender_checks.problems(arm, platform, subscription_id, benchmark=False) == []


@pytest.mark.req("FR-MGT-03", "FR-MGT-06")
@pytest.mark.parametrize("name", ["management", "security"])
def test_activity_log_and_service_health_are_set_up(
    name: str, arm: ArmClient, platform: Platform, eventually: Callable[..., Any]
) -> None:
    """アクティビティログを運用ログの保存先へ送り、サービス正常性の知らせが基盤の担当に届くこと。"""

    def check() -> None:
        assert subscription_checks.problems(arm, platform, platform.subscriptions[name]) == []

    eventually(check, timeout=subscription_checks.SETTLES_WITHIN, interval=60)


@pytest.mark.req("NFR-CST-06")
def test_platform_subscriptions_have_budgets_that_notify(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    contacts = sorted(platform.contacts["platform_alerts"])
    for name, budget_id in resources["budget_ids"].items():
        budget = arm.get(budget_id, BUDGET_API)["properties"]
        assert budget["amount"] == platform.budgets[name], name
        assert budget["timeGrain"] == "Monthly", name

        notifications = [item for item in budget["notifications"].values() if item["enabled"]]
        for item in notifications:
            assert sorted(item["contactEmails"]) == contacts, name
        kinds = {(item["thresholdType"], int(item["threshold"])) for item in notifications}
        # 超過の見込みと、実際の超過の両方を通知する。
        assert ("Forecasted", 100) in kinds, name
        assert ("Actual", 100) in kinds, name


@pytest.mark.req("FR-MGT-04")
def test_management_group_activity_goes_to_the_workspace(
    arm: ArmClient, hierarchies: dict[str, dict[str, Any]], resources: dict[str, Any]
) -> None:
    """管理グループでの操作（ポリシーやロールの割り当てなど）の記録が、保存先へ送られること。"""
    root = hierarchies["root"]
    groups = [root["top_resource_id"]] + [group["resource_id"] for group in root["groups"].values()]
    workspace = resources["log_analytics_workspace_id"].lower()

    def categories(group: str) -> set[str]:
        return {
            log["category"]
            for setting in arm.list(
                f"{group}/providers/Microsoft.Insights/diagnosticSettings", GROUP_DIAGNOSTIC_API
            )
            if (setting["properties"].get("workspaceId") or "").lower() == workspace
            for log in setting["properties"]["logs"]
            if log["enabled"]
        }

    incomplete = {
        group: sorted(found)
        for group in groups
        if (found := categories(group)) != {"Administrative", "Policy"}
    }
    assert incomplete == {}


@pytest.mark.req("FR-GOV-06")
def test_resources_carry_the_common_tags(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    group = arm.get(resources["logs_resource_group_id"], RESOURCE_GROUP_API)
    assert platform.tags.items() <= group.get("tags", {}).items()

    found = list(arm.list(f"{resources['logs_resource_group_id']}/resources", RESOURCE_GROUP_API))
    assert found, "リソースグループが空"
    untagged = [
        item["id"]
        for item in found
        if not platform.tags.items() <= item.get("tags", {}).items()
        and not _made_by_traffic_analytics(item)
        and not amba.made_by_amba(item)
    ]
    assert untagged == []


def _made_by_traffic_analytics(item: dict[str, Any]) -> bool:
    """Traffic Analytics が、ワークスペースのリソースグループに作るもの（タグなし。ADR-0041）。"""
    return item["name"].startswith("NWTA-") and item["type"].lower() in {
        "microsoft.insights/datacollectionrules",
        "microsoft.insights/datacollectionendpoints",
    }


STORAGE_API = "2026-09-01"
FLOW_LOG_CONTAINER = "insights-logs-flowlogflowevent"


@pytest.mark.req("FR-NET-13")
def test_flow_log_storage_is_closed_and_keeps_logs_for_90_days(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """リージョンごとのフローログの書き込み先。

    公開アクセスなし、共有キーなし、記録は 90 日で消す。
    """
    for name, region in resources["network_regions"].items():
        storage_id = region["flow_log_storage_account_id"]
        storage = arm.get(storage_id, STORAGE_API)
        assert storage["location"] == name
        # Network Watcher は、信頼済みの Azure サービスの例外で書く。
        # ほかの穴は、Defender for Cloud のスキャナーだけ。
        storage_checks.assert_closed(storage, platform.tenant_id)

        blob = arm.get(f"{storage_id}/blobServices/default", STORAGE_API)
        assert blob["properties"]["containerDeleteRetentionPolicy"] == {"enabled": True, "days": 7}

        policy = arm.get(f"{storage_id}/managementPolicies/default", STORAGE_API)
        (rule,) = policy["properties"]["policy"]["rules"]
        assert rule["enabled"] is True
        assert rule["definition"]["filters"]["prefixMatch"] == [f"{FLOW_LOG_CONTAINER}/"]
        delete = rule["definition"]["actions"]["baseBlob"]["delete"]
        assert delete == {"daysAfterModificationGreaterThan": 90}


@pytest.mark.req("FR-MGT-02")
def test_audit_tables_are_exported_to_the_archive_when_enabled(
    arm: ArmClient, platform: Platform, resources: dict[str, Any], logging: config.Logging
) -> None:
    """不変ストレージへの書き出し（ADR-0042）。切り替え項目が有効なときだけ、ルールが 1 本ある。"""
    rules = list(arm.list(f"{resources['log_analytics_workspace_id']}/dataExports", WORKSPACE_API))
    if not platform.toggles["log_immutable_export"]:
        assert rules == []
        return

    (rule,) = rules
    properties = rule["properties"]
    assert properties["enable"] is True
    assert sorted(properties["tableNames"]) == sorted(logging.long_term_retention)
    destination = properties["destination"]["resourceId"]
    assert destination.lower() == resources["log_archive_storage_account_id"].lower()


@pytest.mark.req("NFR-CST-01")
def test_replication_follows_the_profile(platform: Platform, workspace: dict[str, Any]) -> None:
    replication = workspace["properties"].get("replication") or {}
    assert bool(replication.get("enabled")) is platform.toggles["log_replication"]


SENTINEL_API = "2025-09-01"


@pytest.mark.req("FR-SEC-01", "NFR-CST-01")
def test_sentinel_follows_the_profile(
    arm: ArmClient,
    platform: Platform,
    hierarchies: dict[str, dict[str, Any]],
    resources: dict[str, Any],
) -> None:
    """Sentinel は、セキュリティ用サブスクリプションの専用のワークスペースに置く（有効なとき）。"""
    workspace = arm.get_or_none(resources["sentinel_workspace_id"], WORKSPACE_API)
    if not platform.toggles["sentinel"]:
        assert workspace is None
        return

    assert workspace is not None
    properties = workspace["properties"]
    # 90 日までは、Sentinel を有効にしたワークスペースの保持に費用が掛からない。
    assert properties["retentionInDays"] == 90
    assert properties["sku"]["name"].lower() == "pergb2018"
    assert properties["features"]["disableLocalAuth"] is True
    onboarding = f"{resources['sentinel_workspace_id']}/providers/Microsoft.SecurityInsights"
    assert arm.get(f"{onboarding}/onboardingStates/default", SENTINEL_API)
    # Azure が入れるソリューション（SecurityInsights）にも、共通のタグを付け直してある。
    group = resources["security_resource_group_id"]
    found = list(arm.list(f"{group}/resources", RESOURCE_GROUP_API))
    untagged = [
        item["id"]
        for item in found
        if not platform.tags.items() <= item.get("tags", {}).items() and not amba.made_by_amba(item)
    ]
    assert untagged == []

    # 管理グループでの操作の記録も、Sentinel へ送る。
    root = hierarchies["root"]
    groups = [root["top_resource_id"]] + [group["resource_id"] for group in root["groups"].values()]
    name = resources["subscription_settings"]["sentinel_setting_name"]
    missing = [
        group
        for group in groups
        if arm.get_or_none(
            f"{group}/providers/Microsoft.Insights/diagnosticSettings/{name}", GROUP_DIAGNOSTIC_API
        )
        is None
    ]
    assert missing == []


@pytest.mark.req("FR-MGT-04", "FR-SEC-01")
def test_entra_id_logs_go_to_workspaces_that_follow_the_profile(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """Entra ID のログを送る設定（テナント全体）が、いまの切り替えに合っていること。

    運用ログのワークスペースへは、いつも送る。Sentinel のワークスペースへは、sentinel が有効な
    ときだけ送る。送り先は、どれも実在するワークスペース。
    """
    found = list(
        arm.list(f"{seed_resources.ENTRA_DIAGNOSTICS_SCOPE}/diagnosticSettings", "2017-04-01")
    )
    names = resources["subscription_settings"]
    sends_to = {
        item["name"]: str(item["properties"].get("workspaceId") or "").lower() for item in found
    }
    expected = {names["activity_log_setting_name"]: resources["log_analytics_workspace_id"]}
    if platform.toggles["sentinel"]:
        expected[names["sentinel_setting_name"]] = resources["sentinel_workspace_id"]
    ours = {names["activity_log_setting_name"], names["sentinel_setting_name"]}
    assert {name: sent for name, sent in sends_to.items() if name in ours} == {
        name: workspace.lower() for name, workspace in expected.items()
    }
    missing = [
        workspace
        for workspace in sends_to.values()
        if workspace and arm.get_or_none(workspace, WORKSPACE_API) is None
    ]
    assert missing == []
