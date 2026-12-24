"""検証用の階層の仕様。本番の階層より先に作り、ここで確かめる。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from hierarchy_checks import SUBSCRIPTION_TYPE, HierarchySpec, parents


class TestCanaryHierarchy(HierarchySpec):
    hierarchy_key = "canary"


@pytest.mark.req("FR-GOV-03")
def test_canary_hierarchy_holds_no_subscriptions(
    hierarchies: dict[str, dict[str, Any]], descendants: Callable[[str], list[dict[str, Any]]]
) -> None:
    """検証用の階層に、サブスクリプションを置いていないこと。階層とポリシーの確認だけに使う。"""
    live = parents(descendants(hierarchies["canary"]["top_id"]), SUBSCRIPTION_TYPE)

    assert live == {}
