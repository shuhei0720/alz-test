"""前提の確認。以降の実環境テストが正しい環境を見ていることを確かめる。"""

from __future__ import annotations

import pytest

from alzkit.arm import ArmClient
from alzkit.config import Platform

SUBSCRIPTIONS_API = "2022-12-01"


@pytest.mark.req("NFR-TST-02")
def test_credential_can_see_the_configured_tenant(arm: ArmClient, platform: Platform) -> None:
    tenant_ids = [tenant["tenantId"] for tenant in arm.list("/tenants", SUBSCRIPTIONS_API)]
    assert platform.tenant_id in tenant_ids


@pytest.mark.req("NFR-TST-02")
def test_platform_subscriptions_are_enabled(arm: ArmClient, platform: Platform) -> None:
    for purpose, subscription_id in platform.subscriptions.items():
        subscription = arm.get(f"/subscriptions/{subscription_id}", SUBSCRIPTIONS_API)

        assert subscription["state"] == "Enabled", purpose
        assert subscription["tenantId"] == platform.tenant_id, purpose


@pytest.mark.req("NFR-TST-02")
def test_control_plane_subscription_is_enabled(arm: ArmClient, platform: Platform) -> None:
    subscription = arm.get(
        f"/subscriptions/{platform.control_plane_subscription_id}", SUBSCRIPTIONS_API
    )

    assert subscription["state"] == "Enabled"
    assert subscription["tenantId"] == platform.tenant_id
