"""費用のかかる部品を外す前の、切り離し。ADR-0047。

部品は、接続のスタック（ハブ）→ ポリシーのスタック → 払い出しのスタックの順に作り、
後のものが前のものを使う。外すときは逆で、使っている側が先に手放さないと、Azure が消すのを断る。
パイプラインは作る順に動くので、外す部品があるときだけ、接続のスタックの前に、ここで手放させる。

- DDoS 保護プラン: 関連付いた VNet があると消せない（Microsoft の文書）。
  関連付けはポリシー（Modify）が付け直すので、先にその効果を止めてから（policy）、
  払い出しの VNet（landing-zones）と、ハブの VNet（connectivity）を外す
- DNS Private Resolver: 転送ルールセットは、VNet のリンクがあると消せない。
  払い出しが作ったリンク（AI ワークロード用の VNet）を消す（landing-zones）
- ファイアウォール: ポリシーの下の、払い出しごとのルールのまとまり（rcg-lz-*）を消す
  （landing-zones）
- ゲートウェイ: スポークのピアリングが、ハブのゲートウェイを使わないようにする（connectivity）
- 切り替え項目で外す割り当て（AMBA など）: ポリシーのスタックが割り当てを消すまで、ポリシーは
  リソースを作り続ける。各スタックが片付けた後に作り直すので、先に強制をやめる（policy）。
  management のスタックの前に動く

それぞれ、そのリソースを作った ID で実行する。
何を手放すかは、切り替え項目と Azure の実際の状態で決まる。
外す部品がないときは何もしない（何度実行しても同じ）。手放したものは、後で動く各スタックの
Terraform が、なくなったものとして state から外す。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from alzkit import naming
from alzkit.api_versions import POLICY_ASSIGNMENT_API, ROLE_ASSIGNMENT_API
from alzkit.arm import ArmClient, ArmError, ArmWriter
from alzkit.arm import writer as arm_writer
from alzkit.config import Platform

# Terraform と同じ API バージョン（tests/unit/test_detach.py が確かめる）。
NETWORK_API = "2026-03-01"
FORWARDING_API = "2025-05-01"

# VNet を DDoS 保護プランに関連付ける割り当て
# （modules/policy/settings.tf の ddos_join_assignment_names）。
ENABLE_DDOS = "enable-ddos-vnet"
NETWORK_GUARDRAIL = "enforce-gr-network0"
# 払い出しごとのルールのまとまりの名前の頭（stacks/landing-zones/firewall.tf）。
LANDING_ZONE_RULES = "rcg-lz-"

# ポリシーの変更が Azure に行き渡るまで、関連付けを外しても付け直される。間隔をあけてやり直す。
RETRY_INTERVAL = 60.0
RETRY_TIMEOUT = 1800.0
BUSY_CODES = frozenset({"AnotherOperationInProgress", "RetryableError", "Conflict"})
# 基盤の削除では、ポリシーの割り当てと、ハブの適用除外を、この少し前に消している。割り当ての削除が
# Azure に行き渡るまでは、除外のなくなった拒否のポリシーが、ハブの VNet の更新を断ることがある。
DESTROY_BUSY_CODES = BUSY_CODES | {"RequestDisallowedByPolicy"}
# 接続構成の反映が終わったかを読む間隔。
DEPLOYMENT_POLL = 30.0


@dataclass(frozen=True)
class Step:
    """手放す 1 つの操作。`run` を呼ぶと実行する。"""

    description: str
    run: Callable[[], None]


def plan_id(platform: Platform) -> str:
    return naming.platform_resources(platform)["ddos_protection_plan_id"]


def ddos_removed(platform: Platform, *, destroy: bool = False) -> bool:
    """DDoS 保護プランを外す（切り替え項目が network でない）か、基盤ごと消すか。"""
    return destroy or platform.toggles["ddos_protection"] != "network"


# --- ポリシー（governance の ID）-----------------------------------------------------


def policy_steps(arm: ArmClient, platform: Platform, closed: Sequence[str]) -> list[Step]:
    """ポリシーが作るもの、付けるものを外す前に、その効果を止める。

    `closed` は、切り替え項目が無効なので割り当てない（ポリシーのスタックが、後で消す）
    割り当ての名前（config.closed_policy_assignments）。
    """
    return [*_closed_steps(arm, platform, closed), *_ddos_policy_steps(arm, platform)]


def _closed_steps(arm: ArmClient, platform: Platform, closed: Sequence[str]) -> list[Step]:
    """切り替え項目で外す割り当てを、強制しない。

    外すまでの間も、DeployIfNotExists などは、リソースの作成と更新のたびに作る。
    強制しなければ作らない。AMBA を外したとき、management のスタックが消したアラートを、
    接続のスタックが部品を消している間に作り直した（実環境で起きた）。
    """
    if not closed:
        return []
    names = ", ".join(f"'{name}'" for name in sorted(closed))
    query = " ".join(
        [
            "policyresources",
            "| where type =~ 'microsoft.authorization/policyassignments'",
            f"| where name in~ ({names})",
            "| where tostring(properties.enforcementMode) !~ 'DoNotEnforce'",
            "| project id",
            "| order by id asc",
        ]
    )
    steps: list[Step] = []
    for row in arm.graph(query, management_groups=[platform.root_id]):
        found = arm.get(row["id"], POLICY_ASSIGNMENT_API)
        body = _not_enforced(found)
        if body is not None:
            steps.append(
                Step(
                    f"外す割り当てを強制しない: {row['id']}",
                    _put(arm, row["id"], POLICY_ASSIGNMENT_API, body),
                )
            )
    return steps


def _ddos_policy_steps(arm: ArmClient, platform: Platform) -> list[Step]:
    """VNet をプランに関連付ける効果を止める。ポリシーのスタックが後で書く値と同じにする。

    - Enable-DDoS-VNET: 割り当てを強制しない（ポリシーのスタックが、後で割り当てごと消す）
    - Enforce-GR-Network0: DDoS の 1 本を Disabled にし、プランの ID を空にする
    - プランを範囲にしたロールの割り当て（修復用の ID がプランに参加する権限）を消す
    """
    if not ddos_removed(platform):
        return []
    ddos_plan = plan_id(platform)
    if arm.get_or_none(ddos_plan, NETWORK_API) is None:
        return []

    steps: list[Step] = []
    for assignment_id in _ddos_assignments(arm, platform):
        found = arm.get(assignment_id, POLICY_ASSIGNMENT_API)
        body = _released_assignment(found)
        if body is not None:
            steps.append(
                Step(
                    f"プランに関連付ける効果を止める: {assignment_id}",
                    _put(arm, assignment_id, POLICY_ASSIGNMENT_API, body),
                )
            )
    for role_assignment in arm.list(
        f"{ddos_plan}/providers/Microsoft.Authorization/roleAssignments",
        ROLE_ASSIGNMENT_API,
        **{"$filter": "atScope()"},
    ):
        if not role_assignment["id"].lower().startswith(ddos_plan.lower() + "/"):
            continue
        steps.append(
            Step(
                f"プランへの参加の権限を消す: {role_assignment['id']}",
                _delete(arm, role_assignment["id"], ROLE_ASSIGNMENT_API),
            )
        )
    return steps


def _ddos_assignments(arm: ArmClient, platform: Platform) -> list[str]:
    query = " ".join(
        [
            "policyresources",
            "| where type =~ 'microsoft.authorization/policyassignments'",
            f"| where name in~ ('{ENABLE_DDOS}', '{NETWORK_GUARDRAIL}')",
            "| project id",
            "| order by id asc",
        ]
    )
    return [row["id"] for row in arm.graph(query, management_groups=[platform.root_id])]


def _released_assignment(found: dict[str, Any]) -> dict[str, Any] | None:
    """効果を止めた割り当ての本体。もう止まっていれば None。"""
    if found["name"].lower() == ENABLE_DDOS:
        return _not_enforced(found)
    properties = dict(found["properties"])
    parameters = dict(properties.get("parameters") or {})
    released = {"vnetModifyDdos": {"value": "Disabled"}, "ddosPlanResourceId": {"value": ""}}
    if all(parameters.get(key) == value for key, value in released.items()):
        return None
    properties["parameters"] = {**parameters, **released}
    return _assignment_body(found, properties)


def _not_enforced(found: dict[str, Any]) -> dict[str, Any] | None:
    """強制しない割り当ての本体。もう強制していなければ None。"""
    properties = dict(found["properties"])
    if properties.get("enforcementMode") == "DoNotEnforce":
        return None
    properties["enforcementMode"] = "DoNotEnforce"
    return _assignment_body(found, properties)


def _assignment_body(found: dict[str, Any], properties: dict[str, Any]) -> dict[str, Any]:
    """割り当てを置き直す本体。ID（修復に使う）と場所は、そのまま残す。"""
    body: dict[str, Any] = {"properties": properties}
    for key in ("identity", "location"):
        if key in found:
            body[key] = found[key]
    return body


# --- 払い出し（vending の ID）-----------------------------------------------------


def landing_zone_steps(
    arm: ArmClient,
    platform: Platform,
    *,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = RETRY_TIMEOUT,
) -> list[Step]:
    """払い出しが作った、ハブの部品を使うものを手放す。"""
    resources = naming.platform_resources(platform)
    connectivity = f"/subscriptions/{platform.subscriptions['connectivity']}/".lower()
    steps: list[Step] = []

    for region in resources["network_regions"].values():
        if not platform.toggles["firewall"]:
            policy = region["firewall_policy_id"]
            if arm.get_or_none(policy, NETWORK_API) is not None:
                for group in arm.list(f"{policy}/ruleCollectionGroups", NETWORK_API):
                    if group["name"].startswith(LANDING_ZONE_RULES):
                        steps.append(
                            Step(
                                f"払い出しのファイアウォールのルールを消す: {group['id']}",
                                _delete(arm, group["id"], NETWORK_API),
                            )
                        )
        if not platform.toggles["dns_private_resolver"]:
            ruleset = region["forwarding_ruleset_id"]
            if arm.get_or_none(ruleset, FORWARDING_API) is not None:
                hub = region["hub_virtual_network_id"].lower()
                for link in arm.list(f"{ruleset}/virtualNetworkLinks", FORWARDING_API):
                    network = link["properties"]["virtualNetwork"]["id"].lower()
                    if network != hub:
                        steps.append(
                            Step(
                                f"転送ルールセットへのリンクを消す: {link['id']}",
                                _delete(arm, link["id"], FORWARDING_API),
                            )
                        )

    if ddos_removed(platform):
        for network_id in associated_networks(arm, platform):
            if not network_id.lower().startswith(connectivity):
                steps.append(_detach_network(arm, network_id, sleep=sleep, timeout=timeout))
    return steps


def associated_networks(arm: ArmClient, platform: Platform) -> list[str]:
    """DDoS 保護プランに関連付いた VNet（読める範囲）。"""
    plan = plan_id(platform).lower()
    query = " ".join(
        [
            "resources",
            "| where type =~ 'microsoft.network/virtualnetworks'",
            f"| where tolower(tostring(properties.ddosProtectionPlan.id)) == '{plan}'",
            "| project id",
            "| order by id asc",
        ]
    )
    return [row["id"] for row in arm.graph(query, management_groups=[platform.root_id])]


# --- ハブ（connectivity の ID）-----------------------------------------------------


def connectivity_steps(
    arm: ArmClient,
    platform: Platform,
    *,
    destroy: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = RETRY_TIMEOUT,
) -> tuple[list[Step], list[str]]:
    """ハブの部品を消す前に、ハブ（接続のスタック）が持つ使い方を外す。

    - ゲートウェイを外すとき: スポークにハブのゲートウェイを使わせない接続を、先に反映する
    - DDoS 保護プランを外すとき: ハブの VNet をプランから外す

    返すのは、手放す操作と、ほかにまだプランに関連付いている VNet
    （あれば、プランの削除が断られる）。
    """
    steps: list[Step] = []
    if not destroy:
        steps += _gateway_steps(arm, platform, sleep=sleep, timeout=timeout)
    if not ddos_removed(platform, destroy=destroy):
        return steps, []
    plan = arm.get_or_none(plan_id(platform), NETWORK_API)
    if plan is None:
        return steps, []
    connectivity = f"/subscriptions/{platform.subscriptions['connectivity']}/".lower()
    networks = [item["id"] for item in plan["properties"].get("virtualNetworks") or []]
    busy = DESTROY_BUSY_CODES if destroy else BUSY_CODES
    steps += [
        _detach_network(arm, network_id, sleep=sleep, timeout=timeout, busy=busy)
        for network_id in networks
        if network_id.lower().startswith(connectivity)
    ]
    others = [
        network_id for network_id in networks if not network_id.lower().startswith(connectivity)
    ]
    return steps, others


def hub_and_spoke_ids(platform: Platform) -> list[str]:
    """リージョンごとの接続構成（stacks/connectivity/network-manager.tf の hub_and_spoke）。"""
    manager = naming.platform_resources(platform)["network_manager_id"]
    return [
        f"{manager}/connectivityConfigurations/cc-{platform.root_id}-hub-and-spoke-{region.short_name}"
        for _, region in sorted(platform.regions.items())
    ]


def _gateway_steps(
    arm: ArmClient,
    platform: Platform,
    *,
    sleep: Callable[[float], None],
    timeout: float,
) -> list[Step]:
    """ゲートウェイを外すとき、スポークのピアリングに、ハブのゲートウェイを使わせなくする。

    ピアリングが「リモートゲートウェイを使う」ままだと、ゲートウェイを消せないことがある。
    Terraform では、接続構成の反映のやり直しと、ゲートウェイの削除の順が決まらない。
    そこで、接続のスタックが後で書くのと同じ内容（useHubGateway を False）を、先に反映する。
    """
    if platform.toggles["expressroute_gateway"] or platform.toggles["vpn_gateway"]:
        return []
    found = {
        config_id: arm.get_or_none(config_id, NETWORK_API)
        for config_id in hub_and_spoke_ids(platform)
    }
    using = [
        config_id
        for config_id, config in found.items()
        if config is not None
        and any(
            str(group.get("useHubGateway", "")).lower() == "true"
            for group in config["properties"].get("appliesToGroups") or []
        )
    ]
    if not using:
        return []
    existing = [config_id for config_id, config in found.items() if config is not None]

    def run() -> None:
        writer = arm_writer(arm)
        for config_id in using:
            config = found[config_id]
            properties = {
                key: value
                for key, value in config["properties"].items()
                if key not in ("provisioningState", "resourceGuid")
            }
            properties["appliesToGroups"] = [
                {**group, "useHubGateway": "False"} for group in properties["appliesToGroups"]
            ]
            writer.put(config_id, NETWORK_API, {"properties": properties})
        manager = naming.platform_resources(platform)["network_manager_id"]
        regions = sorted(platform.regions)
        before = _deployments(writer, manager, regions)
        writer.post(
            f"{manager}/commit",
            NETWORK_API,
            {
                "commitType": "Connectivity",
                "configurationIds": existing,
                "targetLocations": regions,
            },
        )
        _wait_until_deployed(writer, manager, regions, before, sleep=sleep, timeout=timeout)

    return [
        Step(
            "スポークに、ハブのゲートウェイを使わせない接続を反映する: "
            + ", ".join(config_id.rsplit("/", 1)[-1] for config_id in using),
            run,
        )
    ]


def _deployments(arm: ArmClient, manager: str, regions: list[str]) -> dict[str, dict[str, Any]]:
    """リージョンごとの、接続構成の最後の反映（状態と、反映した時刻）。"""
    return {
        item["region"]: item
        for item in arm.query(
            f"{manager}/listDeploymentStatus",
            NETWORK_API,
            {"regions": regions, "deploymentTypes": ["Connectivity"]},
        )
    }


def _wait_until_deployed(
    arm: ArmWriter,
    manager: str,
    regions: list[str],
    before: dict[str, dict[str, Any]],
    *,
    sleep: Callable[[float], None],
    timeout: float,
) -> None:
    """どのリージョンでも、新しい反映（反映した時刻が変わったもの）が終わるまで待つ。"""
    waited = 0.0
    while True:
        found = _deployments(arm, manager, regions)
        fresh = {
            region: item
            for region, item in found.items()
            if item.get("commitTime") != before.get(region, {}).get("commitTime")
        }
        failed = [region for region, item in fresh.items() if item["deploymentStatus"] == "Failed"]
        if failed:
            raise RuntimeError(f"接続構成の反映が失敗しました: {', '.join(failed)}")
        if all(fresh.get(region, {}).get("deploymentStatus") == "Deployed" for region in regions):
            return
        if waited >= timeout:
            raise TimeoutError(f"接続構成の反映が終わりませんでした: {sorted(fresh)}")
        sleep(DEPLOYMENT_POLL)
        waited += DEPLOYMENT_POLL


# --- 共通 ---------------------------------------------------------------------


def _detach_network(
    arm: ArmClient,
    network_id: str,
    *,
    sleep: Callable[[float], None],
    timeout: float,
    busy: frozenset[str] = BUSY_CODES,
) -> Step:
    def run() -> None:
        writer = arm_writer(arm)
        waited = 0.0
        while True:
            found = writer.get(network_id, NETWORK_API)
            if not _protected(found):
                return
            properties = {
                key: value
                for key, value in found["properties"].items()
                if key != "ddosProtectionPlan"
            }
            properties["enableDdosProtection"] = False
            body: dict[str, Any] = {"location": found["location"], "properties": properties}
            if found.get("tags"):
                body["tags"] = found["tags"]
            try:
                if not _protected(writer.put(network_id, NETWORK_API, body)):
                    return
            except ArmError as error:
                if error.code not in busy:
                    raise
            # ポリシーの効果を止めた直後は、まだ付け直される。
            if waited >= timeout:
                raise TimeoutError(f"DDoS 保護プランから外せませんでした: {network_id}")
            sleep(RETRY_INTERVAL)
            waited += RETRY_INTERVAL

    return Step(f"VNet を DDoS 保護プランから外す: {network_id}", run)


def _protected(network: dict[str, Any]) -> bool:
    properties = network.get("properties") or {}
    return bool(properties.get("ddosProtectionPlan") or properties.get("enableDdosProtection"))


def _put(arm: ArmClient, path: str, api_version: str, body: dict[str, Any]) -> Callable[[], None]:
    def run() -> None:
        arm_writer(arm).put(path, api_version, body)

    return run


def _delete(arm: ArmClient, path: str, api_version: str) -> Callable[[], None]:
    def run() -> None:
        arm_writer(arm).delete(path, api_version)

    return run
