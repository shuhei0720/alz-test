"""purchases スタックの仕様。予約を買う ID が、購入のある払い出しのサブスクリプションでだけ
買えること。

    uv run pytest tests/spec/test_purchases.py --live [--instance <名前>]

買った予約そのものは、ここでは確かめない。予約は、請求先のサブスクリプションの閲覧者では読めない
（予約の閲覧者のロールは、テナントの範囲でしか付けられない）。買えたかどうかは、apply が確かめる
（予約の注文の別名の作成は、購入が終わるまで待ち、失敗すれば apply が失敗する）。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from alzkit import config, naming, roles
from alzkit.arm import ArmClient
from alzkit.config import Platform, Stack
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])
IDENTITY_API = "2024-11-30"
PROVIDERS_API = "2021-04-01"

DEFINITIONS = config.read_landing_zones(PATHS.config)
BUYING = sorted(name for name, definition in DEFINITIONS.items() if definition.get("purchases"))


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """購入のある払い出しごとに、同じテストを実行する。"""
    only = metafunc.config.getoption("--instance")
    if "name" in metafunc.fixturenames:
        metafunc.parametrize("name", [name for name in BUYING if only in ("", name)])


def _purchasing(stacks: list[Stack]) -> str:
    return next(stack.identity for stack in stacks if stack.name == "purchases")


@pytest.mark.req("FR-VND-09")
def test_purchasing_identity_can_buy_only_where_a_definition_buys(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    landing_zone_subscriptions: dict[str, str],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """購入用の ID は、購入のある払い出しのサブスクリプションに、予約の購入者のロールを直接持つ。

    ほかに持つのは、自分の state の置き場所だけ。購入のない払い出しと、基盤の
    サブスクリプションでは、何も買えない。
    """
    identity = _purchasing(stacks)
    principal_id = arm.get(naming.cicd_identity_id(platform, identity), IDENTITY_API)["properties"][
        "principalId"
    ]
    control = naming.control_plane(platform)
    state = (
        f"{control.state_storage_account_id}/blobServices/default/containers/"
        f"{naming.state_container('purchases')}"
    ).lower()
    buying = {
        f"/subscriptions/{landing_zone_subscriptions[name]}".lower()
        for name in BUYING
        if name in landing_zone_subscriptions
    }

    def check() -> None:
        found = {item.key for item in granted(principal_id)}
        assert {(scope, roles.RESERVATION_PURCHASER) for scope in buying} <= found
        assert found - {(scope, roles.RESERVATION_PURCHASER) for scope in buying} == {
            (state, roles.STORAGE_BLOB_DATA_CONTRIBUTOR)
        }

    eventually(check)


@pytest.mark.req("FR-VND-09")
def test_subscription_that_buys_can_see_the_reservation_catalog(
    arm: ArmClient, name: str, landing_zone_subscriptions: dict[str, str]
) -> None:
    """予約のカタログを読み、予約を買うためのリソースプロバイダーが、登録されていること。"""
    assert name in landing_zone_subscriptions, "サブスクリプションが見つかりません"
    subscription = f"/subscriptions/{landing_zone_subscriptions[name]}"
    for namespace in ("Microsoft.Capacity", "Microsoft.BillingBenefits"):
        provider = arm.get(f"{subscription}/providers/{namespace}", PROVIDERS_API)
        assert provider["registrationState"] in ("Registered", "Registering"), namespace
