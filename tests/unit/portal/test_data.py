"""チームが使えるデータの一式と、そのワークスペース。"""

from __future__ import annotations

from typing import Any

import pytest

from alzportal.data import Place, places

SHARED = {
    "display_name": "社内データ",
    "services": {
        "data": {"shared": True, "capacity": "F4", "hours": {"start": 8, "stop": 20}},
    },
}
DEDICATED = {
    "display_name": "分析用",
    "services": {"data": {"capacity": "F2", "users": [{"team": "sales"}]}},
}
TEAMS = {"sales": {"display_name": "営業", "data": True}, "factory": {"display_name": "工場"}}


@pytest.mark.req("FR-VND-15")
def test_places_a_team_can_use_with_their_state() -> None:
    """共有のものと専用のものが、ワークスペースの名前と、動いているかと一緒に出ること。"""
    asked: list[str] = []

    def graph(query: str) -> list[dict[str, Any]]:
        asked.append(query)
        return [{"name": "fabric1", "state": "Paused", "resource_group": "rg-data-shared-data"}]

    zones = {"data-shared": SHARED, "lab": DEDICATED, "old": {**DEDICATED, "removed": True}}
    assert places("sales", TEAMS, zones, graph) == [
        Place(
            landing_zone="data-shared",
            display_name="社内データ",
            shared=True,
            capacity="F4",
            hours=(8, 20),
            workspace="営業 (data-shared)",
            state="paused",
        ),
        Place(
            landing_zone="lab",
            display_name="分析用",
            shared=False,
            capacity="F2",
            hours=None,
            workspace="営業 (lab)",
            state="waiting",
        ),
    ]
    assert "in ('rg-data-shared-data', 'rg-lab-data')" in asked[0]
    # 使っていないチームでは、Azure に聞かない。
    assert places("factory", TEAMS, zones, graph) == []
    assert len(asked) == 1
