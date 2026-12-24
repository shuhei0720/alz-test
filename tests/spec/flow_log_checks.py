"""VNet のフローログの検査（ADR-0041）。

VNet を受け持つスタック（接続と払い出し）の仕様から使う。
書き込み先のストレージは、管理のスタックの仕様が確かめる。
"""

from __future__ import annotations

from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform

FLOW_LOG_API = "2026-03-01"
# Traffic Analytics に送る間隔（分）。10 分ごとは 1.5 倍の料金。
TRAFFIC_ANALYTICS_INTERVAL = 60


def problems(arm: ArmClient, platform: Platform, virtual_network_id: str, region: str) -> list[str]:
    """VNet のフローログが、設計どおりでないところ。"""
    resources = naming.platform_resources(platform)
    flow_log = arm.get_or_none(naming.flow_log_id(virtual_network_id, region), FLOW_LOG_API)
    label = virtual_network_id.rsplit("/", 1)[-1]
    if flow_log is None:
        return [f"{label}: フローログがない"]
    properties: dict[str, Any] = flow_log["properties"]
    storage = resources["network_regions"][region]["flow_log_storage_account_id"]
    found = []
    if properties["targetResourceId"].lower() != virtual_network_id.lower():
        found.append(f"{label}: フローログの対象が違う")
    if properties["storageId"].lower() != storage.lower():
        found.append(f"{label}: 書き込み先が、そのリージョンのストレージではない")
    if properties.get("enabled") is not True:
        found.append(f"{label}: フローログが無効")
    if properties.get("format") != {"type": "JSON", "version": 2}:
        found.append(f"{label}: 形式がバージョン 2 ではない: {properties.get('format')}")
    # 保持は、ストレージのライフサイクル管理のルールで行う（フローログごとの設定は使わない）。
    if (properties.get("retentionPolicy") or {}).get("enabled"):
        found.append(f"{label}: フローログの保持の設定が有効")

    analytics = (properties.get("flowAnalyticsConfiguration") or {}).get(
        "networkWatcherFlowAnalyticsConfiguration"
    ) or {}
    if platform.toggles["traffic_analytics"]:
        if analytics.get("enabled") is not True:
            found.append(f"{label}: Traffic Analytics が無効")
        workspace = (analytics.get("workspaceResourceId") or "").lower()
        if workspace != resources["log_analytics_workspace_id"].lower():
            found.append(f"{label}: Traffic Analytics の送り先が、運用ログのワークスペースではない")
        if analytics.get("trafficAnalyticsInterval") != TRAFFIC_ANALYTICS_INTERVAL:
            found.append(
                f"{label}: Traffic Analytics の間隔が {TRAFFIC_ANALYTICS_INTERVAL} 分ではない"
            )
    elif analytics.get("enabled"):
        found.append(f"{label}: 切り替え項目は無効なのに、Traffic Analytics が有効")
    return found
