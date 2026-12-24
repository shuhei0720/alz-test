"""サブスクリプションごとの共通の設定のうち、アクティビティログの送信、サービス正常性の通知、
AMBA のアラートの通知の検査。

サブスクリプションを受け持つスタックの仕様から使う。Defender for Cloud は defender_checks にある。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform

DIAGNOSTIC_API = "2021-05-01-preview"
GROUP_API = "2021-04-01"
ACTION_GROUP_API = "2023-01-01"
ALERT_API = "2026-01-01"
PROCESSING_RULE_API = "2021-08-08"

# アクティビティログを送る設定は、置いたあとも、消したあとも、Azure が最大で 30 分ほど
# 古い内容を返すことがある（docs/adr/ADR-0029-subscription-settings-by-terraform.md）。
# この検査を使うテストは、この秒数まで、間隔を空けて確かめ直す。
SETTLES_WITHIN = 35 * 60


def _activity_log_problems(
    arm: ArmClient, setting_id: str, workspace: str, label: str
) -> list[str]:
    setting = arm.get_or_none(setting_id, DIAGNOSTIC_API)
    if setting is None:
        return [f"アクティビティログを{label}へ送る設定がない"]
    properties = setting["properties"]
    found = []
    if (properties.get("workspaceId") or "").lower() != workspace.lower():
        found.append(f"アクティビティログの送り先が、{label}ではない")
    enabled = {item["category"] for item in properties.get("logs", []) if item["enabled"]}
    if enabled != set(naming.ACTIVITY_LOG_CATEGORIES):
        found.append(f"アクティビティログのうち、{label}へ送っている種類が違う: {sorted(enabled)}")
    return found


def _sentinel_problems(arm: ArmClient, platform: Platform, setting_id: str) -> list[str]:
    """Sentinel（切り替え項目 sentinel）へも送ること。無効なら、送る設定がないこと。"""
    if platform.toggles["sentinel"]:
        workspace = naming.platform_resources(platform)["sentinel_workspace_id"]
        return _activity_log_problems(arm, setting_id, workspace, "Sentinel のワークスペース")
    if arm.get_or_none(setting_id, DIAGNOSTIC_API) is not None:
        return ["Sentinel が無効なのに、アクティビティログを Sentinel へ送る設定が残っている"]
    return []


def _service_health_problems(
    arm: ArmClient, subscription_id: str, settings: Mapping[str, str], emails: list[str]
) -> list[str]:
    alert = arm.get_or_none(settings["service_health_alert_id"], ALERT_API)
    group = arm.get_or_none(settings["service_health_action_group_id"], ACTION_GROUP_API)
    if alert is None or group is None:
        return ["サービス正常性の通知がない"]
    properties = alert["properties"]
    found = []
    if properties["enabled"] is not True:
        found.append("サービス正常性の通知が無効")
    if [scope.lower() for scope in properties["scopes"]] != [f"/subscriptions/{subscription_id}"]:
        found.append("サービス正常性の通知が、このサブスクリプションを見ていない")
    # 種類（障害、メンテナンスなど）で絞っていないこと。
    conditions = [
        (item.get("field"), item.get("equals")) for item in properties["condition"]["allOf"]
    ]
    if conditions != [("category", "ServiceHealth")]:
        found.append(f"サービス正常性の通知の条件が違う: {conditions}")
    targets = [item["actionGroupId"].lower() for item in properties["actions"]["actionGroups"]]
    if targets != [settings["service_health_action_group_id"].lower()]:
        found.append("サービス正常性の通知の送り先が違う")
    receivers = sorted(item["emailAddress"] for item in group["properties"]["emailReceivers"])
    if group["properties"]["enabled"] is not True or receivers != sorted(emails):
        found.append("サービス正常性の通知先が設定と違う")
    return found


def _amba_problems(arm: ArmClient, platform: Platform, settings: Mapping[str, str]) -> list[str]:
    """AMBA（切り替え項目 amba）のアラートの置き場所と、その通知。無効なら、置き場所がないこと。

    アラートのルールは、ポリシーが作る（ここでは見ない。作られるのは、対象のリソースが
    できたときか、修復のあと）。
    """
    group = arm.get_or_none(settings["amba_resource_group_id"], GROUP_API)
    if not platform.toggles["amba"]:
        return ["AMBA が無効なのに、アラートの置き場所が残っている"] if group is not None else []
    rule = arm.get_or_none(settings["amba_alert_processing_rule_id"], PROCESSING_RULE_API)
    if group is None or rule is None:
        return ["AMBA のアラートの置き場所か、その通知がない"]
    properties = rule["properties"]
    found = []
    if properties["enabled"] is not True:
        found.append("AMBA のアラートの通知が無効")
    targets = [
        target.lower()
        for action in properties["actions"]
        if action["actionType"] == "AddActionGroups"
        for target in action["actionGroupIds"]
    ]
    if targets != [settings["service_health_action_group_id"].lower()]:
        found.append("AMBA のアラートの送り先が、サービス正常性の通知と違う")
    # 利用者が自分で作ったアラートには付けない（AMBA のルールの説明で見分ける）。
    conditions = [
        (item["field"], item["operator"], item["values"])
        for item in properties.get("conditions", [])
    ]
    if conditions != [("Description", "Contains", list(naming.AMBA_ALERT_DESCRIPTIONS))]:
        found.append(f"AMBA のアラートの通知の条件が違う: {conditions}")
    return found


def problems(
    arm: ArmClient,
    platform: Platform,
    subscription_id: str,
    definition: Mapping[str, Any] | None = None,
) -> list[str]:
    """アクティビティログの送信、サービス正常性の通知、AMBA の通知のうち、設定どおりでないところ。

    `definition` は払い出しの定義。基盤用サブスクリプションでは渡さない。
    """
    settings = naming.subscription_settings(platform, subscription_id)
    emails = naming.service_health_contacts(platform, definition)
    workspace = naming.platform_resources(platform)["log_analytics_workspace_id"]
    return [
        *_activity_log_problems(
            arm, settings["activity_log_setting_id"], workspace, "運用ログのワークスペース"
        ),
        *_sentinel_problems(arm, platform, settings["sentinel_setting_id"]),
        *_service_health_problems(arm, subscription_id, settings, emails),
        *_amba_problems(arm, platform, settings),
    ]


def leftovers(arm: ArmClient, platform: Platform, subscription_id: str) -> list[str]:
    """残っている設定。削除や取り消しのあとは、空のはず。"""
    settings = naming.subscription_settings(platform, subscription_id)
    made = {
        "アクティビティログを送る設定": (settings["activity_log_setting_id"], DIAGNOSTIC_API),
        "アクティビティログを Sentinel へ送る設定": (
            settings["sentinel_setting_id"],
            DIAGNOSTIC_API,
        ),
        "サービス正常性の通知": (settings["service_health_resource_group_id"], GROUP_API),
        "AMBA のアラートの置き場所": (settings["amba_resource_group_id"], GROUP_API),
    }
    return [
        label
        for label, (resource_id, api_version) in made.items()
        if arm.get_or_none(resource_id, api_version) is not None
    ]
