"""Defender for Cloud の設定の検査。サブスクリプションを受け持つスタックの仕様から使う。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform

PRICING_API = "2026-07-01"
CONTACT_API = "2023-12-01-preview"
ASSIGNMENT_API = "2026-07-01"
# Defender for Cloud が、サブスクリプションに自動で割り当てる MCSB。基盤が消す。
DEFAULT_BENCHMARK = "SecurityCenterBuiltIn"
# 料金がかからず、はじめから有効になっているプラン。
FREE_PLANS = {"Discovery", "FoundationalCspm"}


def paid_plans(arm: ArmClient, subscription_id: str) -> dict[str, Mapping[str, Any]]:
    """有効になっている有料プラン。Azure 側のプランの名前 => 設定の内容。"""
    return {
        item["name"]: item["properties"]
        for item in arm.list(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Security/pricings", PRICING_API
        )
        if item["properties"]["pricingTier"] != "Free" and item["name"] not in FREE_PLANS
    }


def contact_emails(arm: ArmClient, subscription_id: str) -> list[str]:
    """通知先のメールアドレス。設定がなければ空。"""
    return sorted(
        address
        for contact in arm.list(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Security/securityContacts",
            CONTACT_API,
        )
        for address in contact["properties"].get("emails", "").split(";")
        if address
    )


def problems(
    arm: ArmClient,
    platform: Platform,
    subscription_id: str,
    definition: Mapping[str, Any] | None = None,
    *,
    only_these_plans: bool = True,
    benchmark: bool = True,
) -> list[str]:
    """プランと通知先のうち、設定どおりでないところ。なければ空。

    `definition` は払い出しの定義。基盤用サブスクリプションでは渡さない。
    `only_these_plans` が偽なら、設定にないプランが有効でも問題にしない
    （払い出したサブスクリプションでは、利用者が自分で足したプランに基盤は触らない）。
    `benchmark` が偽なら、自動で割り当てられた MCSB を確かめない。基盤用サブスクリプションでは、
    policy のスタックが消すので、それより前に動くスタックの検査では確かめない
    （削除の後のデプロイし直しでは、まだ残っている）。
    """
    expected = naming.defender_plans(platform, definition)
    live = paid_plans(arm, subscription_id)
    found = [f"プラン {name} が有効になっていない" for name in sorted(set(expected) - set(live))]
    if only_these_plans:
        found += [f"設定にないプラン {name} が有効" for name in sorted(set(live) - set(expected))]

    for name in sorted(set(expected) & set(live)):
        plan, properties = expected[name], live[name]
        if plan["sub_plan"] and properties.get("subPlan") != plan["sub_plan"]:
            found.append(f"プラン {name} の段階が {properties.get('subPlan')}")
        switches = {
            item["name"]: item["isEnabled"] == "True" for item in properties.get("extensions", [])
        }
        found += [
            f"プラン {name} の {extension} が設定と違う"
            for extension, enabled in plan["extensions"].items()
            if switches.get(extension) != enabled
        ]

    if contact_emails(arm, subscription_id) != sorted(
        naming.defender_contacts(platform, definition)
    ):
        found.append("通知先が設定と違う")
    # MCSB は、最上位の管理グループの割り当てだけ。サブスクリプションに残っていると、
    # 二重に評価され、基盤全体の適用除外も効かない。
    if benchmark and arm.get_or_none(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/policyAssignments/"
        f"{DEFAULT_BENCHMARK}",
        ASSIGNMENT_API,
    ):
        found.append(f"自動で割り当てられた MCSB（{DEFAULT_BENCHMARK}）が残っている")
    return found
