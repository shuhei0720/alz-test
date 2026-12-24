"""管理グループの階層の仕様。本番の階層と検証用の階層で、同じ検査を使う。

test_management_groups.py と test_management_groups_canary.py が `HierarchySpec` を継承し、
対象の階層を決める。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

import pytest

from alzkit.arm import ArmClient

MANAGEMENT_GROUP_API = "2023-04-01"
GROUP_TYPE = "microsoft.management/managementgroups"
SUBSCRIPTION_TYPE = "microsoft.management/managementgroups/subscriptions"


def parents(items: list[dict[str, Any]], kind: str) -> dict[str, str]:
    """名前（管理グループ ID かサブスクリプション ID）から、親の管理グループ ID への対応。"""
    return {
        item["name"].lower(): item["properties"]["parent"]["id"].rsplit("/", 1)[-1].lower()
        for item in items
        if item["type"].lower() == kind
    }


class HierarchySpec:
    """`hierarchy_key` に root（本番）か canary（検証用）を入れて継承する。"""

    hierarchy_key: ClassVar[str]

    @pytest.fixture(scope="class")
    @classmethod
    def hierarchy(cls, hierarchies: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return hierarchies[cls.hierarchy_key]

    @pytest.mark.req("FR-GOV-01", "FR-GOV-03")
    def test_hierarchy_is_exactly_what_the_config_says(
        self,
        hierarchy: dict[str, Any],
        descendants: Callable[[str], list[dict[str, Any]]],
        eventually: Callable[..., Any],
    ) -> None:
        """最上位の下にある管理グループが、設定どおりの親子関係で、過不足なくあること。"""
        expected = {group["id"]: group["parent_id"] for group in hierarchy["groups"].values()}

        def check() -> None:
            assert parents(descendants(hierarchy["top_id"]), GROUP_TYPE) == expected

        eventually(check)

    @pytest.mark.req("FR-GOV-01")
    def test_groups_carry_their_display_names(
        self, arm: ArmClient, hierarchy: dict[str, Any]
    ) -> None:
        for group in hierarchy["groups"].values():
            live = arm.get(group["resource_id"], MANAGEMENT_GROUP_API)
            assert live["properties"]["displayName"] == group["display_name"], group["id"]
