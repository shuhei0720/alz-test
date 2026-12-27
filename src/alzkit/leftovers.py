"""基盤を削除するときと、払い出しを取り消すときの、Terraform では消えないものの片付け。

スタックを消しても、次のものは残る。残ると、使われない権限や設定がテナントに残り、作り直したときの
妨げにもなる。

- Defender for Cloud が、有料のプランの間に自分で作ったもの: スキャン用の設定（securityOperators）、
  データの検出の設定（dataScanners）、SQL の保護のポリシーの割り当て、それぞれの ID への
  ロールの割り当て。プランを無料に戻しても、Defender は消さない（実環境で確かめた）
- 払い出したサブスクリプションのタグ（landing_zone）。払い出しのスタックは、今あるタグに重ねて
  書くので、スタックを消しても残る。予約を買った払い出しのものは、残す
- ログの書き出し先の、保持の設定。ふだんの削除では、書き出し先ごと残す。書き出し先も消すときは、
  先に保持の設定を消さないと、Azure がコンテナーを消すのを断る。ロックした設定は、だれにも消せない。
  そのときは、書き出し先を残したまま進む

パイプラインが、削除する各スタックの apply のジョブで、そのスタックの ID で実行する
（uv run alzkit leftovers）。どれも、毎回探して消すので、途中で止まってもやり直せる。
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from alzkit import naming
from alzkit.api_versions import POLICY_ASSIGNMENT_API, ROLE_ASSIGNMENT_API
from alzkit.arm import ArmClient
from alzkit.arm import writer as arm_writer
from alzkit.ci import LANDING_ZONES_STACK
from alzkit.config import Platform
from alzkit.detach import Step

SUBSCRIPTION_API = "2022-12-01"
TAGS_API = "2024-03-01"
PRICING_API = "2024-01-01"
OPERATOR_API = "2023-01-01-preview"
DATA_SCANNER_API = "2026-08-01"
STORAGE_API = "2026-09-01"

# どのスタックの ID が、どの基盤用サブスクリプションの所有者か（stacks/bootstrap/roles.tf）。
OWNED = {"management": ("management", "security"), "connectivity": ("connectivity",)}
# 料金がかからず、はじめから有効になっているプラン。
FREE_PLANS = frozenset({"Discovery", "FoundationalCspm"})
# Defender が、スキャン用の設定を置くプラン。
OPERATOR_PLANS = ("CloudPosture", "Containers", "StorageAccounts")
# Defender が置く、SQL の保護のポリシーの割り当て。
SQL_PROTECTION = "SqlVmAndArcSqlServersProtection"
# Defender の VM のスキャンのアプリだけに付くロール（VM Scanner Operator）。
VM_SCANNER_ROLE = "d24ecba3-c1f4-40fa-a7bb-4588a071e8fd"
LANDING_ZONE_TAG = "landing_zone"


def subscriptions(
    arm: ArmClient,
    platform: Platform,
    stack: str,
    instance: str,
    definitions: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """このスタックを消した後に片付ける、サブスクリプションの ID。

    取り消した払い出しのサブスクリプション（有効でないもの）は、変更できないので触らない。
    """
    if stack in OWNED:
        return sorted({platform.subscriptions[name] for name in OWNED[stack]})
    if stack != LANDING_ZONES_STACK:
        return []
    known = str(definitions.get(instance, {}).get("subscription_id", "")).lower()
    return [
        item["subscriptionId"]
        for item in arm.list("/subscriptions", SUBSCRIPTION_API)
        if item["state"] == "Enabled"
        and (
            item["subscriptionId"].lower() == known
            or (item.get("tags") or {}).get(LANDING_ZONE_TAG) == instance
        )
    ]


def withdrawn(stack: str, instance: str, definitions: Mapping[str, Mapping[str, Any]]) -> bool:
    """取り消した（removed: true）か、定義を消した払い出しか。ふだんの適用で片付けるもの。"""
    if stack != LANDING_ZONES_STACK:
        return False
    return instance not in definitions or bool(definitions[instance].get("removed", False))


def after(
    arm: ArmClient,
    platform: Platform,
    stack: str,
    instance: str,
    definitions: Mapping[str, Mapping[str, Any]],
) -> list[Step]:
    """スタックを消した後に、このスタックの ID で消すもの。タグは、探す手がかりなので最後に消す。"""
    found: list[Step] = []
    for subscription_id in subscriptions(arm, platform, stack, instance, definitions):
        found += defender(arm, subscription_id)
        # 予約のスタックは残り、サブスクリプションをタグで探す。ないと、予約を消す変更が出る。
        if stack == LANDING_ZONES_STACK and not definitions.get(instance, {}).get("purchases"):
            found += tag(arm, subscription_id, instance)
    return found


# --- Defender for Cloud ----------------------------------------------------------


def defender(arm: ArmClient, subscription_id: str) -> list[Step]:
    """Defender が残したもの。有料のプランが 1 つでも有効なら、使われているので、何も消さない。"""
    scope = f"/subscriptions/{subscription_id}"
    security = f"{scope}/providers/Microsoft.Security"
    authorization = f"{scope}/providers/Microsoft.Authorization"
    if any(
        plan["properties"]["pricingTier"] != "Free" and plan["name"] not in FREE_PLANS
        for plan in arm.get(f"{security}/pricings", PRICING_API)["value"]
    ):
        return []

    # 置いたもの（ID、API の版）と、その中の ID。ロールの割り当ては、その ID のもの。
    placed: list[tuple[str, str]] = []
    principals: set[str] = set()

    def place(item: Mapping[str, Any], api_version: str) -> None:
        placed.append((item["id"], api_version))
        principals.add(str((item.get("identity") or {}).get("principalId", "")))

    for plan in OPERATOR_PLANS:
        listed = arm.get_or_none(f"{security}/pricings/{plan}/securityOperators", OPERATOR_API)
        for item in (listed or {}).get("value", []):
            place(item, OPERATOR_API)
    for item in (arm.get_or_none(f"{security}/dataScanners", DATA_SCANNER_API) or {}).get(
        "value", []
    ):
        place(item, DATA_SCANNER_API)
    assignment = arm.get_or_none(
        f"{authorization}/policyAssignments/{SQL_PROTECTION}", POLICY_ASSIGNMENT_API
    )
    # 同じ名前でも、人が置いたものには触らない。
    if (
        assignment
        and (assignment["properties"].get("metadata") or {}).get("assignedBy") == "Security Center"
    ):
        place(assignment, POLICY_ASSIGNMENT_API)

    granted = [
        item["id"]
        for item in arm.list(f"{authorization}/roleAssignments", ROLE_ASSIGNMENT_API)
        if item["properties"]["scope"].lower().startswith(scope.lower())
        and (item["properties"]["principalId"] in principals or _vm_scanner(item, scope))
    ]
    # ID の手がかりがなくならないように、ロールの割り当てを先に消す。
    return [
        Step(item_id, partial(_delete, arm, item_id, api_version))
        for item_id, api_version in [
            *((item_id, ROLE_ASSIGNMENT_API) for item_id in granted),
            *placed,
        ]
    ]


def _vm_scanner(assignment: Mapping[str, Any], scope: str) -> bool:
    """Defender の VM のスキャンのアプリへの割り当て。いつも、サブスクリプションの全体に付く。

    利用者が、自分のスキャンの仕組みに、リソースグループなどの範囲で付けたものには触らない。
    """
    properties = assignment["properties"]
    return (
        properties["roleDefinitionId"].lower().endswith(VM_SCANNER_ROLE)
        and properties["scope"].lower() == scope.lower()
        and properties.get("principalType") == "ServicePrincipal"
    )


def _delete(arm: ArmClient, path: str, api_version: str, etag: str = "") -> None:
    arm_writer(arm).delete(path, api_version, missing_ok=True, etag=etag)


# --- 払い出しのタグ ----------------------------------------------------------------


def tag(arm: ArmClient, subscription_id: str, name: str) -> list[Step]:
    """払い出しの名前のタグ。利用者のタグは残す。"""
    path = f"/subscriptions/{subscription_id}/providers/Microsoft.Resources/tags/default"
    tags = arm.get(path, TAGS_API)["properties"].get("tags") or {}
    if tags.get(LANDING_ZONE_TAG) != name:
        return []
    body = {"operation": "Delete", "properties": {"tags": {LANDING_ZONE_TAG: name}}}
    return [
        Step(f"{path}: {LANDING_ZONE_TAG}", lambda: arm_writer(arm).patch(path, TAGS_API, body))
    ]


# --- ログの書き出し先の保持の設定 --------------------------------------------------------


def archive_locked(arm: ArmClient, platform: Platform) -> bool:
    """ログの書き出し先があって、保持の設定をロックしてあるか。ロックしたものは、だれにも消せない。"""
    return before(arm, platform, "log-archive")[1]


def before(arm: ArmClient, platform: Platform, stack: str) -> tuple[list[Step], bool]:
    """ログの書き出し先を消す前に消す、保持の設定。ロックしたものがあれば、何も消さず、真を返す。"""
    if stack != "log-archive":
        return [], False
    account = naming.platform_resources(platform)["log_archive_storage_account_id"]
    if arm.get_or_none(account, STORAGE_API) is None:
        return [], False
    unlocked: list[tuple[str, str]] = []
    for container in arm.list(f"{account}/blobServices/default/containers", STORAGE_API):
        path = f"{container['id']}/immutabilityPolicies/default"
        policy = arm.get(path, STORAGE_API)
        state = policy["properties"].get("state")
        if state == "Locked":
            return [], True
        # 設定のないコンテナーは、状態 Deleted を返す。
        if state == "Unlocked":
            unlocked.append((path, policy["etag"]))
    return [
        Step(path, partial(_delete, arm, path, STORAGE_API, etag)) for path, etag in unlocked
    ], False
