"""チームが使える Databricks と、その入口。"""

from __future__ import annotations

from typing import Any

import pytest

from alzportal.databricks import Place, places

SHARED = {
    "display_name": "社内の分析",
    "services": {"databricks": {"shared": True, "sql_size": "Small"}},
}
DEDICATED = {
    "display_name": "研究用",
    "services": {"databricks": {"sql_size": "2X-Small", "users": [{"team": "sales-east"}]}},
}
TEAMS = {
    "sales-east": {"display_name": "東日本営業", "databricks": True},
    "factory": {"display_name": "工場"},
}


@pytest.mark.req("FR-VND-17")
def test_places_a_team_can_use_with_the_address() -> None:
    """共有のものと専用のものが、データの場所と SQL の計算の名前、入口と一緒に出ること。"""
    asked: list[str] = []

    def graph(query: str) -> list[dict[str, Any]]:
        asked.append(query)
        return [{"url": "adb-1.2.azuredatabricks.net", "resource_group": "rg-analytics-databricks"}]

    zones = {"analytics": SHARED, "lab": DEDICATED, "old": {**DEDICATED, "removed": True}}
    assert places("sales-east", TEAMS, zones, graph) == [
        Place(
            landing_zone="analytics",
            display_name="社内の分析",
            shared=True,
            sql_size="Small",
            warehouse="sales-east",
            catalog="sales_east",
            url="https://adb-1.2.azuredatabricks.net",
        ),
        Place(
            landing_zone="lab",
            display_name="研究用",
            shared=False,
            sql_size="2X-Small",
            warehouse="sales-east",
            catalog="lab_sales_east",
            url="",
        ),
    ]
    assert "in ('rg-analytics-databricks', 'rg-lab-databricks')" in asked[0]
    # 使っていないチームでは、Azure に聞かない。
    assert places("factory", TEAMS, zones, graph) == []
    assert len(asked) == 1
