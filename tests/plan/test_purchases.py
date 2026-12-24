"""予約の購入が、決めた範囲に収まっていること。購入のスタックの plan だけが対象。

- 買ったものは、変えることも消すこともできない（取り消せない取引）
- 新しく買う分の合計が、上限（config/settings.yaml の purchases）を超えない。
  PR の plan（読み取り専用の ID）では小売価格からの概算で、apply の直前の plan（購入用の ID）では
  Azure の見積もりで比べる
"""

from __future__ import annotations

import os

import pytest

from alzkit import config, plan, purchases
from alzkit.arm import ArmClient
from alzkit.credential import default_credential

from .conftest import REPO_ROOT

PURCHASES_STACK = "purchases"


def _purchases(changes: list[plan.Change]) -> list[plan.Change]:
    return [
        change
        for change in changes
        if change.terraform_type == plan.ACTION_RESOURCE and change.arm_type == purchases.ALIAS_TYPE
    ]


@pytest.mark.req("FR-VND-10")
def test_purchases_are_never_changed_or_removed(
    changes: list[plan.Change], stack: str | None
) -> None:
    """購入の項目を、変えたり消したりする plan を通さないこと。"""
    if stack != PURCHASES_STACK:
        pytest.skip("購入のスタックだけが対象")
    found = [
        change.address
        for change in _purchases(changes)
        if set(change.actions) - {"create", "no-op", "read"}
    ]
    assert not found, (
        "買ったものは、変えることも消すこともできません（予約は取り消せない取引）。"
        "買い足すときは、新しい項目を足してください:\n" + "\n".join(f"  {item}" for item in found)
    )


@pytest.mark.req("FR-VND-10")
def test_new_purchases_stay_within_the_limit(changes: list[plan.Change], stack: str | None) -> None:
    """新しく買う分の合計が、上限を超えないこと。"""
    if stack != PURCHASES_STACK:
        pytest.skip("購入のスタックだけが対象")
    new = [change for change in _purchases(changes) if "create" in change.actions]
    if not new:
        return
    platform = config.load(REPO_ROOT / "config")
    limit = platform.purchase_limit
    # GitHub Actions の apply のジョブ（購入用の ID）だけが、Azure の見積もりを取れる。
    client_id = os.environ.get("AZURE_CLIENT_ID")
    authoritative = client_id not in (None, config.load_plan_client_id(REPO_ROOT / "config"))
    with ArmClient(default_credential(platform.tenant_id)) as arm:
        try:
            amounts = purchases.total(
                arm,
                [change.after["body"] for change in new if change.after],
                limit.currency,
                authoritative=authoritative,
            )
        except purchases.Unknown as error:
            # カタログにない SKU、その SKU で選べない期間や支払い方法など。直してもらう。
            pytest.fail(f"予約の金額を出せません: {error}")
    spent = sum(amount.amount for amount in amounts)
    how = "Azure の見積もり" if authoritative else "小売価格からの概算"
    lines = "\n".join(
        f"  {change.address}: {amount.amount:,.0f} {amount.currency}"
        for change, amount in zip(new, amounts, strict=True)
    )
    assert spent <= limit.limit, (
        f"新しく買う分の合計（{how}）が {spent:,.0f} {limit.currency} で、"
        f"上限の {limit.limit:,} {limit.currency} を超えます。数を減らすか、"
        "基盤の設定で上限を変えてください:\n" + lines
    )
