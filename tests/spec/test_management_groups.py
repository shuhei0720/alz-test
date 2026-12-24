"""本番の階層と、基盤用サブスクリプションの配置の仕様。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from hierarchy_checks import SUBSCRIPTION_TYPE, HierarchySpec, parents

from alzkit import naming, roles
from alzkit.arm import ArmClient
from alzkit.config import Platform


class TestHierarchy(HierarchySpec):
    hierarchy_key = "root"


@pytest.mark.req("FR-GOV-01")
def test_platform_subscriptions_sit_in_their_groups(
    platform: Platform,
    hierarchies: dict[str, dict[str, Any]],
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    """基盤用サブスクリプションが、設定どおりの管理グループの直下にあること。"""
    hierarchy = hierarchies["root"]
    expected = {
        subscription_id.lower(): group["id"]
        for group in hierarchy["groups"].values()
        for subscription_id in group["subscriptions"].values()
    }
    assert set(expected) == {value.lower() for value in platform.subscriptions.values()}

    def check() -> None:
        live = parents(descendants(hierarchy["top_id"]), SUBSCRIPTION_TYPE)
        assert {key: live.get(key) for key in expected} == expected

    eventually(check)


@pytest.mark.req("FR-GOV-01")
def test_no_resource_sits_directly_in_groups_that_only_group_others(
    hierarchies: dict[str, dict[str, Any]],
    descendants: Callable[[str], list[dict[str, Any]]],
) -> None:
    """子を持つ管理グループ（platform、landingzones）の直下に、サブスクリプションを置かないこと。"""
    hierarchy = hierarchies["root"]
    has_children = {group["parent_id"] for group in hierarchy["groups"].values()}
    live = parents(descendants(hierarchy["top_id"]), SUBSCRIPTION_TYPE)

    misplaced = {
        subscription_id: parent
        for subscription_id, parent in live.items()
        if parent in has_children and parent != hierarchy["top_id"]
    }
    assert misplaced == {}


@pytest.mark.req("FR-IAM-04")
def test_only_the_bootstrap_identity_owns_the_groups_it_created(
    arm: ArmClient,
    platform: Platform,
    granted: Callable[[str], list[Any]],
) -> None:
    """管理グループを作った ID（bootstrap）以外の CI 用の ID が、所有者になっていないこと。

    管理グループを作った ID は、Azure の仕様でその管理グループの所有者になる。
    それ以外の経路で所有者が増えていないことを確かめる。
    """
    for name in ("plan", "governance"):
        identity = arm.get(naming.cicd_identity_id(platform, name), "2023-01-31")
        owned = [
            item.scope
            for item in granted(identity["properties"]["principalId"])
            if item.role in {roles.OWNER, roles.USER_ACCESS_ADMINISTRATOR}
        ]
        assert owned == [], name
