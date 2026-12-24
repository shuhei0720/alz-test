"""検証用の階層のポリシーの仕様。本番の階層より先に適用し、ここで確かめる。"""

from __future__ import annotations

from policy_checks import PolicySpec


class TestCanaryPolicy(PolicySpec):
    hierarchy_key = "canary"
