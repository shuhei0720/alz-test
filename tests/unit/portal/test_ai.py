"""チームが使える AI の接続先。"""

from __future__ import annotations

from typing import Any

import pytest

from alzportal.ai import Place, places

SHARED = {
    "display_name": "社内 AI",
    "services": {"ai": {"shared": True, "models": [{"name": "gpt-6-luna"}]}},
}
DEDICATED = {
    "display_name": "研究用",
    "services": {
        "ai": {
            "models": [{"name": "gpt-6"}],
            "gateway": False,
            "registry": False,
            "users": [{"team": "sales", "monthly_limit_usd": 30}],
        }
    },
}
TEAMS = {"sales": {"ai": {"monthly_limit_usd": 100}}, "factory": {}}


@pytest.mark.req("FR-VND-12")
def test_places_a_team_can_use_with_their_endpoints() -> None:
    """共有のものと専用のものが、つなぐ先と一緒に出ること。まだ作られていないものは、空で出ること。"""
    asked: list[str] = []

    def graph(query: str) -> list[dict[str, Any]]:
        asked.append(query)
        return [
            {"name": name, "type": kind, "resource_group": "rg-ai-shared-ai"}
            for name, kind in (
                ("aif-1", "microsoft.cognitiveservices/accounts"),
                ("apim-1", "microsoft.apimanagement/service"),
            )
        ]

    zones = {"ai-shared": SHARED, "lab": DEDICATED, "old": {**DEDICATED, "removed": True}}
    assert places("sales", TEAMS, zones, graph) == [
        Place(
            landing_zone="ai-shared",
            display_name="社内 AI",
            shared=True,
            monthly_limit_usd=100,
            models=["gpt-6-luna"],
            project="https://aif-1.services.ai.azure.com/api/projects/sales",
            gateway="https://apim-1.azure-api.net/openai/v1",
            registry="",
        ),
        Place(
            landing_zone="lab",
            display_name="研究用",
            shared=False,
            monthly_limit_usd=30,
            models=["gpt-6"],
            project="",
            gateway=None,
            registry=None,
        ),
    ]
    assert "in ('rg-ai-shared-ai', 'rg-lab-ai')" in asked[0]
    # 使っていないチームでは、Azure に聞かない。
    assert places("factory", TEAMS, zones, graph) == []
    assert len(asked) == 1
