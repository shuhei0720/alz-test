"""ポリシーの割り当ての検査。"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import pytest

from alzkit import config, naming, plan

REPO_ROOT = Path(__file__).resolve().parents[2]

AMBA_RULE_TYPES = frozenset(
    {
        "microsoft.insights/metricalerts",
        "microsoft.insights/scheduledqueryrules",
        "microsoft.insights/activitylogalerts",
    }
)


@pytest.mark.req("FR-GOV-02")
def test_policy_assignments_carry_no_placeholder_values(changes: list[plan.Change]) -> None:
    """ポリシーの割り当てに、ALZ ライブラリの仮の値（placeholder など）が残っていないこと。"""
    found = plan.placeholder_values(changes)

    assert not found, (
        "ライブラリの仮の値が残っています。modules/policy/settings.tf で、この基盤の値を渡すか、"
        "使われないパラメーターとして落としてください:\n"
        + "\n".join(f"  {item.address} {item.path} = {item.value}" for item in found[:20])
    )


# modules/policy の割り当てのキー（<管理グループ>/<割り当て名>）と、そのロールのキー
# （<割り当てのキー>/<ロール>@<範囲>）。
_KEY = re.compile(r'\["([^"]+)"\]$')
_ROLE_KEY = re.compile(r"^(?P<assignment>.+)/[0-9a-f-]{36}@")
_RESOURCE = re.compile(r"^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/.+$", re.IGNORECASE)


@pytest.mark.req("FR-GOV-02", "FR-IAM-04", "FR-MGT-05")
def test_policy_identities_hold_a_role_on_every_resource_they_point_at(
    changes: list[plan.Change], stack: str | None, destroying: bool
) -> None:
    """修復用の ID が、割り当ての値で指す基盤のリソースの、どれにもロールを持つこと。

    修復は、作るリソースから基盤のリソース（監視エージェントの ID、データ収集ルール、DDoS 保護プラン
    など）を参照する。参照先のロールがないと、Azure が修復を断る。ライブラリは、参照先のロールを
    出さないことがあり、修復が動くまで気付けない（production、2026-12-20）。足りないものは、
    modules/policy で足す。Private DNS ゾーンは、ID ではなく置き場所（リソースグループ）で指すので、
    置き場所の全体にロールを持つことを確かめる（一部のゾーンの分だけでは、残りの登録が断られる）。
    """
    if stack != "policy":
        pytest.skip("本番の階層のポリシーのスタックだけが対象")
    if destroying:
        pytest.skip("基盤の削除では、割り当てもロールも削除する")
    held: dict[str, list[str]] = defaultdict(list)
    pointed: dict[str, set[str]] = {}
    for change in changes:
        key = _KEY.search(change.address)
        if key is None or change.after is None or change.mode != "managed":
            continue
        if change.arm_type == plan.ROLE_ASSIGNMENT_TYPE:
            if role := _ROLE_KEY.match(key.group(1)):
                held[role["assignment"]].append(str(change.after["parent_id"]).lower())
        elif change.arm_type == plan.POLICY_ASSIGNMENT_TYPE and change.after.get("identity"):
            parameters = change.after["body"]["properties"].get("parameters") or {}
            pointed[key.group(1)] = {
                value for _, value in plan.strings(parameters, "") if _RESOURCE.match(value)
            }
            if "dnsZoneResourceGroupName" in parameters:
                subscription, group = (
                    parameters[name]["value"]
                    for name in ("dnsZoneSubscriptionId", "dnsZoneResourceGroupName")
                )
                pointed[key.group(1)].add(f"/subscriptions/{subscription}/resourceGroups/{group}")
    missing = sorted(
        f"{key} -> {resource}"
        for key, resources in pointed.items()
        for resource in resources
        if not any(f"{resource.lower()}/".startswith(f"{scope}/") for scope in held[key])
    )

    assert any(pointed.values())
    assert not missing, "参照先のロールがない、修復用の ID があります:\n" + "\n".join(missing)


def _amba_rules(value: object) -> list[dict]:
    """ポリシーの定義のデプロイのテンプレートにある、AMBA のアラートのルール。"""
    if isinstance(value, list):
        return [rule for item in value for rule in _amba_rules(item)]
    if not isinstance(value, dict):
        return []
    found = [rule for item in value.values() for rule in _amba_rules(item)]
    if str(value.get("type", "")).lower() in AMBA_RULE_TYPES and "_deployed_by_amba" in (
        value.get("tags") or {}
    ):
        found.append(value)
    return found


def _is_service_health(rule: dict) -> bool:
    """サービス正常性のルール。AMBA のものは割り当てない（Terraform が置く。ADR-0029）。"""
    conditions = rule.get("properties", {}).get("condition", {}).get("allOf", [])
    return {"field": "category", "equals": "ServiceHealth"} in conditions


@pytest.mark.req("FR-MGT-03")
def test_amba_alerts_carry_a_description_the_notification_recognises(
    changes: list[plan.Change],
) -> None:
    """AMBA のポリシーが作るアラートのルールの説明が、通知（アラート処理ルール）の条件に合うこと。

    合わないルールのアラートは、だれにも届かない。ライブラリの更新で、説明の決まりから外れた
    ルールが増えたら、ここで分かる（modules/config の amba_alert_descriptions に足す）。
    """
    missing = sorted(
        f"{change.address}: {rule.get('properties', {}).get('description')!r}"
        for change in changes
        if change.arm_type == "Microsoft.Authorization/policyDefinitions" and change.after
        for rule in _amba_rules(change.after.get("body"))
        if not _is_service_health(rule)
        and not any(
            marker in str(rule.get("properties", {}).get("description", ""))
            for marker in naming.AMBA_ALERT_DESCRIPTIONS
        )
    )

    assert not missing, "通知の条件に合わない AMBA のルールがあります:\n" + "\n".join(missing)


HUB_EXEMPTION = "hub-subnets-without-route-table"


@pytest.mark.req("FR-GOV-10")
def test_hub_subnets_are_exempted_once_for_the_whole_connectivity_subscription(
    changes: list[plan.Change], stack: str | None, destroying: bool
) -> None:
    """ハブのサブネットの経路表の適用除外が、接続用サブスクリプション全体に 1 つだけあること。

    外すのは、Enforce-GR-Network0 の経路表のポリシー 1 本だけ。リソースグループごとの除外
    （前の作り）は、残らないこと。リージョンを足したとき、新しいハブのサブネットは、接続のスタックが
    このスタックより先に作るので、除外は、リソースグループより広い範囲に、先にある必要がある。

    基盤の削除では、確かめない。適用除外も、ほかのものと一緒に消える（plan に、後の姿がない）。
    """
    if stack not in ("policy", "policy-canary"):
        pytest.skip("ポリシーのスタックの plan だけ")
    if destroying:
        pytest.skip("基盤の削除では、適用除外も削除する")
    connectivity = (
        f"/subscriptions/{config.load(REPO_ROOT / 'config').subscriptions['connectivity']}"
    )
    remaining = [
        change.after
        for change in changes
        if change.arm_type == "Microsoft.Authorization/policyExemptions"
        and change.after
        and change.after.get("name") == HUB_EXEMPTION
    ]

    if stack == "policy-canary":
        # 検証用の階層には、サブスクリプションを置かない。
        assert remaining == []
        return
    assert [item["parent_id"].lower() for item in remaining] == [connectivity.lower()]
    properties = remaining[0]["body"]["properties"]
    assert properties["policyDefinitionReferenceIds"] == ["Deny-Subnet-Without-Udr"]
    assert properties["exemptionCategory"] == "Mitigated"
    assignment = properties.get("policyAssignmentId")
    if assignment is not None:  # 割り当てを同じ plan で作るときは、まだ分からない
        assert assignment.lower().endswith("/policyassignments/enforce-gr-network0")
