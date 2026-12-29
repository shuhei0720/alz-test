"""landing-zones スタックの仕様。払い出したサブスクリプションの配置、使う人、予算、ネットワーク。

    uv run pytest tests/spec/test_landing_zones.py --live [--instance <名前>]

定義（config/landing-zones/<名前>.yaml）ごとに確かめる。取り消した払い出し（removed: true）は、
作ったものが残っていないことを確かめる。
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from pathlib import Path
from typing import Any

import defender_checks
import flow_log_checks
import pytest
import service_checks
import subscription_checks
from conftest import benchmark_members, exemptions_from_platform_policies
from policy_checks import would_be_denied

from alzkit import ci, config, exemptions, leftovers, naming, roles, seed_resources, services
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform, Stack
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])

NETWORK_API = "2026-03-01"
DNS_ZONE_API = "2024-06-01"
RESOLVER_API = "2022-07-01"
BUDGET_API = "2026-06-01"
POLICY_CHECK_API = "2024-10-01"
DEPLOYMENT_API = "2024-11-01"
ROLE_ASSIGNMENT_API = "2022-04-01"
PROVIDERS_API = "2021-04-01"
FEATURES_API = "2021-07-01"
TAGS_API = "2024-03-01"

ROLES = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}
DEFINITIONS = config.read_landing_zones(PATHS.config)
TEAMS = config.read_teams(PATHS.config)
REMOVED = sorted(set(config.read_landing_zone_files(PATHS.config)) - set(DEFINITIONS))


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """払い出しごとに、同じテストを実行する。"""
    only = metafunc.config.getoption("--instance")
    if "name" in metafunc.fixturenames:
        metafunc.parametrize("name", [name for name in DEFINITIONS if only in ("", name)])
    if "removed" in metafunc.fixturenames:
        metafunc.parametrize("removed", [name for name in REMOVED if only in ("", name)])


@pytest.fixture
def definition(name: str) -> dict[str, Any]:
    return DEFINITIONS[name]


@pytest.fixture
def subscription_id(name: str, landing_zone_subscriptions: dict[str, str]) -> str:
    assert name in landing_zone_subscriptions, "サブスクリプションが見つかりません"
    return landing_zone_subscriptions[name]


@pytest.fixture
def zone(platform: Platform, name: str, definition: dict, subscription_id: str) -> dict[str, Any]:
    """払い出しのリソースの名前と ID（命名規則から決まる、あるべき姿）。"""
    return naming.landing_zone(
        platform, name, services.with_exemptions(name, definition), subscription_id
    )


def _platform_subnets(network: dict[str, Any]) -> list[dict[str, Any]]:
    """基盤が作るサブネット。AI ワークロード用の VNet では、AI 用のものが先に並ぶ。"""
    ai = list(naming.AI_NETWORK["subnets"]) if network.get("ai") else []
    return [*ai, *network.get("subnets", [])]


@pytest.mark.req("FR-VND-03", "FR-VND-08")
def test_subscription_sits_in_its_management_group(
    subscription_id: str,
    zone: dict[str, Any],
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    """払い出し先の管理グループにあること。廃止したものは、廃止用の管理グループにあること。"""

    def check() -> None:
        found = [item["name"].lower() for item in descendants(zone["management_group_id"])]
        assert subscription_id.lower() in found

    eventually(check)


@pytest.mark.req("FR-VND-03", "FR-IAM-07")
def test_people_in_the_definition_hold_their_roles(
    arm: ArmClient,
    definition: dict,
    subscription_id: str,
    access_principals: Callable[[dict], list[tuple[str, str]]],
    eventually: Callable[..., Any],
) -> None:
    """定義の access の人とチーム（チームのグループ）が、サブスクリプションにロールを持つこと。

    チームのアプリ（そのサービスプリンシパル）も含む。
    """
    scope = f"/subscriptions/{subscription_id}"
    expected = {(principal_id, ROLES[role]) for principal_id, role in access_principals(definition)}

    def check() -> None:
        found = arm.list(
            f"{scope}/providers/Microsoft.Authorization/roleAssignments",
            ROLE_ASSIGNMENT_API,
            **{"$filter": "atScope()"},
        )
        live = {
            (
                item["properties"]["principalId"],
                item["properties"]["roleDefinitionId"].rsplit("/", 1)[-1].lower(),
            )
            for item in found
            if item["properties"]["scope"].lower() == scope.lower()
        }
        assert expected <= live

    eventually(check)


@pytest.mark.req("FR-VND-03", "FR-IAM-08")
def test_team_applications_in_the_definition_hold_their_roles(
    arm: ArmClient,
    definition: dict,
    subscription_id: str,
    application_principal_id: Callable[[str], str],
    eventually: Callable[..., Any],
) -> None:
    """定義の access のチームのアプリ（<チーム>/<アプリ>）の、サービスプリンシパルが、
    サブスクリプションにロールを持つこと。相手の種類はサービスプリンシパル。
    """
    applications = [
        item
        for item in definition.get("access", [])
        if "application" in item and "team" not in item
    ]
    if not applications:
        pytest.skip("チームのアプリに権限を付ける払い出しだけが対象")
    scope = f"/subscriptions/{subscription_id}"
    expected = {
        (application_principal_id(item["application"]), "ServicePrincipal", ROLES[item["role"]])
        for item in applications
    }

    def check() -> None:
        found = arm.list(
            f"{scope}/providers/Microsoft.Authorization/roleAssignments",
            ROLE_ASSIGNMENT_API,
            **{"$filter": "atScope()"},
        )
        live = {
            (
                item["properties"]["principalId"],
                item["properties"]["principalType"],
                item["properties"]["roleDefinitionId"].rsplit("/", 1)[-1].lower(),
            )
            for item in found
            if item["properties"]["scope"].lower() == scope.lower()
        }
        assert expected <= live

    eventually(check)


@pytest.mark.req("FR-AGT-05", "FR-AGT-10")
def test_agent_project_reads_only_this_subscription(
    arm: ArmClient,
    platform: Platform,
    name: str,
    definition: dict,
    subscription_id: str,
    eventually: Callable[..., Any],
) -> None:
    """相談と問い合わせのエージェントは、プロジェクトの ID で、このサブスクリプションだけを読む。

    廃止した払い出しには、プロジェクトを置かない。
    """
    path = f"{naming.portal(platform).foundry_id}/projects/{naming.agent_project(name)}"
    project = arm.get_or_none(path, seed_resources.COGNITIVE_SERVICES_API)
    if definition.get("decommissioned", False):
        assert project is None
        return
    assert project is not None, "エージェントのプロジェクトがありません"
    connection = arm.get(
        f"{path}/connections/{seed_resources.ARM_MCP_CONNECTION}",
        seed_resources.COGNITIVE_SERVICES_API,
    )
    # 鍵を持たない。プロジェクトの ID で、ARM MCP サーバーに入る。
    assert connection["properties"]["authType"] == "ProjectManagedIdentity"
    assert connection["properties"]["target"] == seed_resources.ARM_MCP_URL
    principal_id = project["identity"]["principalId"]
    scope = f"/subscriptions/{subscription_id}"

    def check() -> None:
        found = arm.list(
            f"{scope}/providers/Microsoft.Authorization/roleAssignments",
            ROLE_ASSIGNMENT_API,
            **{"$filter": f"principalId eq '{principal_id}'"},
        )
        assert [
            (item["properties"]["scope"].lower(), item["properties"]["roleDefinitionId"][-36:])
            for item in found
        ] == [(scope.lower(), roles.READER)]

    eventually(check)


@pytest.mark.req("FR-VND-03")
def test_budget_notifies_the_owner(arm: ArmClient, definition: dict, zone: dict[str, Any]) -> None:
    """予算は責任者に知らせる。月末の見込みと、実際の費用の両方を見る。

    新しく作ったサブスクリプションには、作ってから 48 時間たった後の適用で付く。Azure が、それまで
    予算を作らせず、読ませないこともあるため（stacks/landing-zones/main.tf の budget_wait）。
    """
    try:
        properties = arm.get(zone["budget_id"], BUDGET_API)["properties"]
    except ArmError as error:
        if "subscription_id" in definition or not 400 <= error.status_code < 500:
            raise
        pytest.skip(
            "新しく作ったサブスクリプションの予算は、作ってから 48 時間たった後の適用で付く"
        )

    assert properties["amount"] == definition["budget"]
    assert properties["timeGrain"] == "Monthly"
    notifications = list(properties["notifications"].values())
    assert {(item["thresholdType"], item["threshold"]) for item in notifications} >= {
        ("Forecasted", 100),
        ("Actual", 100),
    }
    for notification in notifications:
        assert notification["enabled"] is True
        assert notification["contactEmails"] == [definition["owner"]]


@pytest.mark.req("FR-SEC-02", "FR-VND-03")
def test_defender_plans_and_contacts_follow_the_definition(
    arm: ArmClient, platform: Platform, definition: dict, subscription_id: str
) -> None:
    """有効なプランが、定義（なければ全体の既定）どおりで、通知が責任者にも届くこと。

    利用者が自分で足したプランには、基盤は触らない。ここでも問題にしない。
    """
    assert (
        defender_checks.problems(arm, platform, subscription_id, definition, only_these_plans=False)
        == []
    )


@pytest.mark.req("FR-MGT-03", "FR-MGT-09", "FR-VND-03")
def test_activity_log_and_service_health_are_set_up(
    arm: ArmClient,
    platform: Platform,
    definition: dict,
    subscription_id: str,
    eventually: Callable[..., Any],
) -> None:
    """アクティビティログを運用ログの保存先へ送り、サービス正常性の知らせが責任者に届くこと。"""

    def check() -> None:
        assert subscription_checks.problems(arm, platform, subscription_id, definition) == []

    eventually(check, timeout=subscription_checks.SETTLES_WITHIN, interval=60)


@pytest.mark.req("FR-VND-03")
def test_resource_providers_are_registered(
    arm: ArmClient, stacks: list[Stack], subscription_id: str
) -> None:
    stack = next(stack for stack in stacks if stack.name == "landing-zones")
    for namespace in stack.resource_providers:
        provider = arm.get(f"/subscriptions/{subscription_id}/providers/{namespace}", PROVIDERS_API)
        assert provider["registrationState"] in ("Registered", "Registering"), namespace


@pytest.mark.req("FR-VND-03")
def test_virtual_machines_can_meet_the_compute_guardrail(
    arm: ArmClient, subscription_id: str
) -> None:
    """ガードレール（Deny-VmAndVmss-Encryption-Host）が求める、ホストでの暗号化の機能が登録してあること。

    ないと、利用者は仮想マシンを 1 台も作れない。
    """
    feature = arm.get(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Features/featureProviders/"
        "Microsoft.Compute/subscriptionFeatureRegistrations/EncryptionAtHost",
        FEATURES_API,
    )
    assert feature["properties"]["state"] == "Registered"


@pytest.mark.req("FR-NET-13", "NFR-CST-01")
def test_every_network_keeps_flow_logs(
    arm: ArmClient, platform: Platform, zone: dict[str, Any]
) -> None:
    """VNet ごとに、そのリージョンのストレージへフローログを書く。

    Traffic Analytics は、切り替え項目による。
    """
    found = [
        problem
        for region, network in zone["networks"].items()
        for problem in flow_log_checks.problems(
            arm, platform, network["virtual_network_id"], region
        )
    ]
    assert found == []


@pytest.mark.req("FR-VND-04", "FR-NET-02")
def test_networks_take_their_address_from_the_landing_zone_pool(
    arm: ArmClient, definition: dict, zone: dict[str, Any]
) -> None:
    """VNet のアドレスは、払い出し用のプールから、指定した大きさで割り当てられていること。

    広げると、Azure は同じ場所で広げるか、離れた範囲を足す（docs/adr/ADR-0046）。範囲が
    2 つ以上でも、合わせた大きさが定義の大きさで、どれもプールの中にあればよい。
    """
    for region, network in zone["networks"].items():
        live = arm.get(network["virtual_network_id"], NETWORK_API)
        space = live["properties"]["addressSpace"]
        ranges = [ipaddress.ip_network(prefix) for prefix in space["addressPrefixes"]]
        pool = ipaddress.ip_network(network["pool"]["address_prefix"])

        assert live["location"] == region
        assert ranges, region
        size = definition["networks"][region]["size"]
        assert sum(item.num_addresses for item in ranges) == 2 ** (32 - size), ranges
        assert all(item.subnet_of(pool) for item in ranges), ranges
        assert [item["pool"]["id"].lower() for item in space["ipamPoolPrefixAllocations"]] == [
            network["pool"]["id"].lower()
        ]


def _address_spaces(
    platform: Platform, subscription_id: str
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """VNet のアドレス空間の書き方。作れるものと、ポリシーが拒否するもの。"""
    region = platform.primary_region.name
    pools = naming.platform_resources(platform)["network_regions"][region]["ipam_pools"]
    pool, other_pool = pools["landingzones"], pools["platform"]
    taken = str(next(ipaddress.ip_network(pool["address_prefix"]).subnets(new_prefix=24)))
    second = str(next(ipaddress.ip_network(other_pool["address_prefix"]).subnets(new_prefix=24)))
    elsewhere = "192.168.250.0/24"
    from_pool = {"pool": {"id": pool["id"]}, "numberOfIpAddresses": "256"}
    from_other_pool = {"pool": {"id": other_pool["id"]}, "numberOfIpAddresses": "256"}
    # 利用者が、自分のサブスクリプションに作った Network Manager のプール。
    own_pool = (
        f"/subscriptions/{subscription_id}/resourceGroups/rg-own/providers/Microsoft.Network"
        "/networkManagers/avnm-own/ipamPools/pool-own"
    )
    allowed = {
        "プールから取る": {"ipamPoolPrefixAllocations": [from_pool]},
        "プールから取った VNet を、読んだ内容のまま更新する": {
            "addressPrefixes": [taken],
            "ipamPoolPrefixAllocations": [{**from_pool, "allocatedAddressPrefixes": [taken]}],
        },
        "2 つのプールから取った VNet を、読んだ内容のまま更新する": {
            "addressPrefixes": [taken, second],
            "ipamPoolPrefixAllocations": [
                {**from_pool, "allocatedAddressPrefixes": [taken]},
                {**from_other_pool, "allocatedAddressPrefixes": [second]},
            ],
        },
    }
    denied = {
        "プールから取ったアドレスに、手で書いたアドレスを足す": {
            "addressPrefixes": [taken, elsewhere],
            "ipamPoolPrefixAllocations": [{**from_pool, "allocatedAddressPrefixes": [taken]}],
        },
        "手で書いたアドレス": {"addressPrefixes": [elsewhere]},
        "基盤のものではないプール": {
            "ipamPoolPrefixAllocations": [{**from_pool, "pool": {"id": own_pool}}]
        },
        "作るときに、プールと、手で書いたアドレスの両方を書く": {
            "addressPrefixes": [elsewhere],
            "ipamPoolPrefixAllocations": [from_pool],
        },
    }
    return allowed, denied


def _skip_unless_address_policy_applies(definition: dict) -> None:
    """sandbox と、廃止したものは対象外（ほかとつながらないので、アドレスが重なっても困らない）。"""
    if definition["management_group"] == "sandbox" or definition.get("decommissioned"):
        pytest.skip("corp と online だけが対象")


@pytest.mark.req("FR-NET-03")
def test_networks_outside_the_pool_are_denied(
    arm: ArmClient,
    platform: Platform,
    definition: dict,
    subscription_id: str,
    eventually: Callable[..., Any],
) -> None:
    """プールから取ったアドレスに、手で書いたアドレスを足した VNet は、ポリシーが拒否すること。

    Azure に「この内容の VNet を作れるか」を問い合わせて確かめる。実際には作らない。
    この問い合わせ（checkPolicyRestrictions）は、読み取りの権限で使えるが、渡した内容だけで拒否が
    決まる場合しか答えない。書いていない項目が決め手になる場合（プールの指定がない、など）は、
    `test_networks_outside_the_pool_are_denied_at_deployment` が、デプロイの事前検証で確かめる。
    """
    _skip_unless_address_policy_applies(definition)
    allowed, denied = _address_spaces(platform, subscription_id)
    mixed = "プールから取ったアドレスに、手で書いたアドレスを足す"

    def refused(address_space: dict[str, Any]) -> bool:
        result = arm.check(
            f"/subscriptions/{subscription_id}/providers/Microsoft.PolicyInsights"
            "/checkPolicyRestrictions",
            POLICY_CHECK_API,
            {
                "resourceDetails": {
                    "apiVersion": NETWORK_API,
                    "resourceContent": {
                        "type": "Microsoft.Network/virtualNetworks",
                        "location": platform.primary_region.name,
                        "properties": {"addressSpace": address_space},
                    },
                }
            },
        )
        return any(
            item["policyInfo"]["policyAssignmentId"].endswith("/Deny-VNet-Without-Ipam")
            for item in result["contentEvaluationResult"]["policyEvaluations"]
        )

    def check() -> None:
        assert refused(denied[mixed])
        assert [label for label, space in allowed.items() if refused(space)] == []

    # 割り当てた直後は、効き始めるまで時間がかかる。
    eventually(check, timeout=900)


@pytest.mark.preflight
@pytest.mark.req("FR-NET-03", "NFR-TST-03")
def test_networks_outside_the_pool_are_denied_at_deployment(
    arm: ArmClient, platform: Platform, definition: dict, subscription_id: str, zone: dict[str, Any]
) -> None:
    """プール以外からアドレスを取る VNet のデプロイを、ポリシーが拒否すること。

    デプロイの事前検証（validate）で確かめる。実際のデプロイと同じ判定を受け、何も作らない。
    デプロイできる権限が要るので、`--preflight` を付けたときだけ実行する。
    """
    _skip_unless_address_policy_applies(definition)
    region = platform.primary_region.name
    if region not in zone["networks"]:
        pytest.skip("VNet を持つ払い出しで確かめる")
    allowed, denied = _address_spaces(platform, subscription_id)

    def refused(address_space: dict[str, Any]) -> bool:
        template = {
            "$schema": (
                "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"
            ),
            "contentVersion": "1.0.0.0",
            "resources": [
                {
                    "type": "Microsoft.Network/virtualNetworks",
                    "apiVersion": NETWORK_API,
                    "name": "vnet-policy-check",
                    "location": region,
                    "properties": {"addressSpace": address_space},
                }
            ],
        }
        try:
            arm.check(
                f"{zone['networks'][region]['resource_group_id']}"
                "/providers/Microsoft.Resources/deployments/policy-check/validate",
                DEPLOYMENT_API,
                {"properties": {"mode": "Incremental", "template": template}},
            )
        except ArmError as error:
            if "RequestDisallowedByPolicy" not in error.text:
                raise
            return "Deny-VNet-Without-Ipam" in error.text
        return False

    assert [label for label, space in denied.items() if not refused(space)] == []
    assert [label for label, space in allowed.items() if refused(space)] == []


@pytest.mark.req("FR-NET-15")
def test_only_service_made_private_dns_zones_are_allowed(
    arm: ArmClient,
    platform: Platform,
    definition: dict,
    subscription_id: str,
    eventually: Callable[..., Any],
) -> None:
    """利用者のサブスクリプションには、サービス（AKS、PostgreSQL、MySQL）が作る名前の
    Private DNS ゾーンだけを置けること。

    ほかの名前（基盤が持つ Private Link 用のゾーンと同じ名前を含む）は、ポリシーが拒否する。
    事前の判定（checkPolicyRestrictions）で確かめる。何も作らない。
    """
    if definition["management_group"] == "sandbox" or definition.get("decommissioned"):
        pytest.skip("landingzones の下のサブスクリプションだけが対象")
    region = platform.primary_region.name
    # 名前 → 拒否されるはずか
    expected = {
        "contoso.internal": True,
        "privatelink.blob.core.windows.net": True,
        f"privatelink.{region}.azmk8s.io": True,
        "privatelink.postgres.database.azure.com": True,
        f"cluster.privatelink.{region}.azmk8s.io": False,
        f"cluster.private.{region}.azmk8s.io": False,
        "server.private.postgres.database.azure.com": False,
        "server.private.mysql.database.azure.com": False,
    }

    def denied(zone_name: str) -> bool:
        result = arm.check(
            f"/subscriptions/{subscription_id}/providers/Microsoft.PolicyInsights"
            "/checkPolicyRestrictions",
            POLICY_CHECK_API,
            {
                "resourceDetails": {
                    "apiVersion": DNS_ZONE_API,
                    "resourceContent": {
                        "type": "Microsoft.Network/privateDnsZones",
                        "name": zone_name,
                        "location": "global",
                    },
                }
            },
        )
        return any(
            item["policyInfo"]["policyAssignmentId"].endswith("/Deny-Spoke-Dns-Zones")
            for item in result["contentEvaluationResult"]["policyEvaluations"]
        )

    def check() -> None:
        assert {zone_name: denied(zone_name) for zone_name in expected} == expected

    # 割り当てた直後は、効き始めるまで時間がかかる。
    eventually(check, timeout=900)


@pytest.mark.req("FR-VND-04")
def test_platform_made_subnets_are_private_and_filtered(
    arm: ArmClient, definition: dict, zone: dict[str, Any]
) -> None:
    """基盤が作るサブネットは、定義の大きさで、VNet の範囲の中に、重ならずにある。

    範囲は、Azure が IPAM の割り当てとして選ぶ（docs/adr/ADR-0046）。
    前からあるものは、範囲を計算して作った。
    NSG を付け、既定の送信アクセスは使わない。AI ワークロード用の VNet では、エージェントと
    MCP サーバーのサブネットも作り、Container Apps の環境に委任する（FR-VND-06）。
    """
    for region, network in zone["networks"].items():
        wanted = _platform_subnets(definition["networks"][region])
        if not wanted:
            continue
        live = arm.get(network["virtual_network_id"], NETWORK_API)["properties"]
        ranges = [
            ipaddress.ip_network(prefix) for prefix in live["addressSpace"]["addressPrefixes"]
        ]
        subnets = {item["name"]: item["properties"] for item in live["subnets"]}
        made = []
        for subnet in wanted:
            properties = subnets[subnet["name"]]
            found = properties.get("addressPrefixes") or [properties["addressPrefix"]]
            # 基盤が作るのは、範囲 1 つ。作った後は利用者に任せるので、範囲を足していてもよい。
            prefixes = [ipaddress.ip_network(item) for item in found]
            made.extend(prefixes)

            assert any(prefix.prefixlen == subnet["size"] for prefix in prefixes), subnet["name"]
            assert all(any(prefix.subnet_of(item) for item in ranges) for prefix in prefixes), (
                subnet["name"]
            )
            assert properties["defaultOutboundAccess"] is False
            delegations = [
                item["properties"]["serviceName"] for item in properties.get("delegations", [])
            ]
            assert delegations == ([subnet["delegation"]] if subnet.get("delegation") else []), (
                subnet["name"]
            )
            assert (
                properties["networkSecurityGroup"]["id"].lower()
                == network["security_group_id"].lower()
            )
        overlaps = [
            (first, second)
            for index, first in enumerate(made)
            for second in made[index + 1 :]
            if first.overlaps(second)
        ]
        assert overlaps == [], region


@pytest.mark.req("FR-GOV-10", "FR-VND-04")
def test_what_the_platform_made_passes_the_enforced_guardrails(
    arm: ArmClient,
    subscription_id: str,
    zone: dict[str, Any],
    hierarchies: dict[str, dict[str, Any]],
) -> None:
    """払い出しで基盤が作ったもの（VNet、サブネット、NSG）が、拒否で強制しているポリシーに違反していないこと。

    違反していると、次の払い出しや作り直しが拒否される。利用者が自分で作ったものは、ここでは見ない。
    """
    made = tuple(
        network[key].lower()
        for network in zone["networks"].values()
        for key in ("virtual_network_id", "security_group_id")
    )
    violations = [
        found
        for found in would_be_denied(arm, hierarchies["root"], [subscription_id])
        if found[0].lower().startswith(made)
    ]
    assert violations == []


@pytest.mark.req("FR-GOV-04")
def test_exemptions_are_exactly_what_the_definition_says(
    arm: ArmClient,
    name: str,
    definition: dict,
    subscription_id: str,
    zone: dict[str, Any],
    eventually: Callable[..., Any],
) -> None:
    """基盤のポリシーの適用除外が、定義にあって効いているもの（期限内か、期限なし）と、
    基盤が作るサービスに要るものに、過不足なく一致すること。

    定義を通さずに作ったものがあれば、失敗する。期限を過ぎたものと、廃止した払い出しのものは、残らない。
    期限を書いたものだけに、Azure の期限が付く。
    """
    written = exemptions.active(services.with_exemptions(name, definition), exemptions.today())
    # MCSB のポリシー（mcsb）を書いたものは、版ごとの割り当てに分かれる。
    # どの版に入っているかを読む。
    members = (
        {
            version: benchmark_members(arm, naming.benchmark_initiative_id(version))
            for version in naming.BENCHMARK
        }
        if any("mcsb" in item for item in written)
        else {}
    )
    expected = {
        zone["exemptions"][item["name"]]["id"].lower(): {
            "assignment": zone["exemptions"][item["name"]]["assignment_id"].lower(),
            "policies": sorted(item.get("policies", [])),
            "category": item["category"],
            "reason": item["reason"],
            # 期限の日の終わり（協定世界時）まで。期限を書いていなければ、なし。
            "expires": f"{item['expires']}T23:59:59Z" if item.get("expires") else None,
        }
        for written_item in written
        for item in exemptions.expanded(written_item, members)
    }

    def check() -> None:
        found = {
            item["id"].lower(): {
                "assignment": item["properties"]["policyAssignmentId"].lower(),
                "policies": sorted(item["properties"].get("policyDefinitionReferenceIds", [])),
                "category": item["properties"]["exemptionCategory"].lower(),
                "reason": item["properties"].get("description"),
                "expires": item["properties"].get("expiresOn"),
            }
            for item in exemptions_from_platform_policies(arm, subscription_id)
        }
        assert found == expected

    eventually(check)


@pytest.mark.req("FR-GOV-10")
def test_people_in_the_definition_cannot_exempt_policies_themselves(
    definition: dict,
    granted: Callable[[str], list[Any]],
    access_principals: Callable[[dict], list[tuple[str, str]]],
) -> None:
    """使う人が、サブスクリプションより上（管理グループ）に、閲覧者のほかのロールを持たないこと。

    管理グループのポリシーの適用除外を作るには、その割り当てを対象に指定する権限が、管理グループに要る。
    サブスクリプションの所有者だけでは作れない（実環境で確かめた。docs/adr/ADR-0033）。
    """
    for principal_id, _ in access_principals(definition):
        above = [
            found
            for found in granted(principal_id)
            if not found.scope.lower().startswith("/subscriptions/") and found.role != roles.READER
        ]
        assert above == [], principal_id


@pytest.mark.req("FR-NET-01", "FR-NET-04")
def test_only_corp_networks_are_connected_to_the_hub(
    arm: ArmClient, definition: dict, zone: dict[str, Any], eventually: Callable[..., Any]
) -> None:
    """corp の VNet は、同じリージョンのハブにつながる。online と sandbox は、つながらない。

    ネットワークグループに入れると、AVNM がピアリングを張る。張り終わるまで、数分かかることがある。
    広げた VNet でも、ピアリングは同期済み（両側が、いまの範囲を知っている）。
    AVNM は同期しないので、払い出しのスタックが同期する（network.tf の hub_peering_sync）。
    """
    for network in zone["networks"].values():
        if network["member_id"]:
            member = arm.get(network["member_id"], NETWORK_API)
            assert (
                member["properties"]["resourceId"].lower() == network["virtual_network_id"].lower()
            )

        def check(network: dict[str, Any] = network) -> None:
            live = arm.get(network["virtual_network_id"], NETWORK_API)["properties"]
            peers = {
                item["properties"]["remoteVirtualNetwork"]["id"].lower(): item["properties"]
                for item in live.get("virtualNetworkPeerings", [])
            }
            if definition["management_group"] == "corp":
                assert set(peers) == {network["hub_virtual_network_id"].lower()}
                assert all(item["peeringState"] == "Connected" for item in peers.values())
                assert all(item["peeringSyncLevel"] == "FullyInSync" for item in peers.values())
            else:
                assert peers == {}

        eventually(check, timeout=900, interval=30)


@pytest.mark.req("FR-NET-10")
def test_networks_outside_corp_use_the_azure_dns(
    arm: ArmClient, definition: dict, zone: dict[str, Any]
) -> None:
    """online と sandbox の VNet の DNS サーバーは、Azure の既定（空）であること。

    ハブにつながらないので、ファイアウォールの DNS プロキシには届かない。corp から移した VNet も、
    払い出しのスタックが既定に戻す（network.tf の azapi_update_resource.network）。
    """
    if definition["management_group"] == "corp":
        pytest.skip("corp の DNS は、test_corp_networks_go_through_the_firewall_when_there_is_one")
    for region, network in zone["networks"].items():
        live = arm.get(network["virtual_network_id"], NETWORK_API)["properties"]
        assert (live.get("dhcpOptions") or {}).get("dnsServers", []) == [], region


@pytest.mark.req("FR-GOV-06", "FR-VND-04")
def test_platform_made_network_resources_carry_the_platform_tags(
    arm: ArmClient, platform: Platform, name: str, subscription_id: str, zone: dict[str, Any]
) -> None:
    """VNet、NSG、経路表に、基盤のタグ（設定の tags）があること。

    NSG は、サブネットがなくても VNet ごとにある。

    本体は作った後は利用者に任せるので、タグだけを、タグの API で書き続ける（network.tf の tags）。
    サブスクリプションには、払い出しの名前のタグ（landing_zone）があること。予約の購入とポータルが、
    新しく作ったサブスクリプションを、このタグで見分ける。
    """
    for network in zone["networks"].values():
        for key in ("virtual_network_id", "security_group_id", "route_table_id"):
            tags = arm.get(network[key], NETWORK_API).get("tags") or {}
            assert platform.tags.items() <= tags.items(), key
    subscription = arm.get(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Resources/tags/default",
        TAGS_API,
    )
    assert subscription["properties"].get("tags", {}).get("landing_zone") == name


@pytest.mark.req("FR-NET-09", "FR-NET-10")
def test_corp_networks_resolve_private_link_names(
    arm: ArmClient, platform: Platform, definition: dict, zone: dict[str, Any]
) -> None:
    """ファイアウォールがない構成では、corp の VNet を、すべてのゾーンに直接リンクしていること。

    ゾーンにない名前は、インターネットの DNS に問い合わせる（フォールバック）。
    AI ワークロード用の VNet は、ファイアウォールがあっても直接リンクする（FR-VND-06）。
    """
    linked = {
        region: network
        for region, network in zone["networks"].items()
        if not platform.toggles["firewall"] or definition["networks"][region].get("ai")
    }
    if definition["management_group"] != "corp" or not linked:
        pytest.skip(
            "ゾーンに直接リンクするのは、ファイアウォールがない構成か AI ワークロード用の corp だけ"
        )
    group = naming.platform_resources(platform)["dns_resource_group_id"]
    zones = list(arm.list(f"{group}/providers/Microsoft.Network/privateDnsZones", DNS_ZONE_API))
    assert zones

    for network in linked.values():
        for item in zones:
            link = arm.get(
                f"{item['id']}/virtualNetworkLinks/{network['dns_link_name']}", DNS_ZONE_API
            )
            properties = link["properties"]
            assert (
                properties["virtualNetwork"]["id"].lower() == network["virtual_network_id"].lower()
            )
            assert properties["registrationEnabled"] is False
            assert properties["resolutionPolicy"] == "NxDomainRedirect"


@pytest.mark.req("FR-NET-05", "FR-NET-10")
def test_corp_networks_go_through_the_firewall_when_there_is_one(
    arm: ArmClient,
    platform: Platform,
    name: str,
    definition: dict,
    zone: dict[str, Any],
    eventually: Callable[..., Any],
) -> None:
    """corp の VNet の DNS は、ファイアウォールがあればその DNS プロキシ、なければ Azure の既定。

    DNS と大きさを書いたあとも、範囲は IPAM の割り当てのままであること（書き戻しで範囲を失わない）。
    払い出しのサブネットには、プロファイルによらず、基盤の経路表が付くこと
    （AVNM が作る経路表ではない）。
    ファイアウォールがあれば、その経路表の既定の経路がファイアウォールを向くこと
    （経路は AVNM のルーティング構成が足す）。なければ、既定の経路が残っていないこと
    （ルーティング構成を外したとき、AVNM が足した経路を消す）。
    """
    if definition["management_group"] != "corp" or not zone["networks"]:
        pytest.skip("ハブにつながる corp の VNet だけが対象")
    shared = naming.platform_resources(platform)["network_regions"]
    for region, network in zone["networks"].items():
        live = arm.get(network["virtual_network_id"], NETWORK_API)["properties"]
        servers = (live.get("dhcpOptions") or {}).get("dnsServers", [])
        space = live["addressSpace"]
        allocated = [
            prefix
            for allocation in space.get("ipamPoolPrefixAllocations", [])
            for prefix in allocation.get("allocatedAddressPrefixes", [])
        ]
        assert space["addressPrefixes"], region
        assert set(space["addressPrefixes"]) <= set(allocated), region
        vended = {subnet["name"] for subnet in _platform_subnets(definition["networks"][region])}
        for subnet in live.get("subnets", []):
            if subnet["name"] in vended:
                table = (subnet["properties"].get("routeTable") or {}).get("id", "")
                assert table.lower() == network["route_table_id"].lower(), subnet["name"]
        if not platform.toggles["firewall"]:
            assert servers == [], region
            table = arm.get(network["route_table_id"], NETWORK_API)["properties"]
            prefixes = [route["properties"]["addressPrefix"] for route in table.get("routes", [])]
            assert "0.0.0.0/0" not in prefixes, region
            continue
        firewall = arm.get(shared[region]["firewall_id"], NETWORK_API)["properties"]
        address = firewall["ipConfigurations"][0]["properties"]["privateIPAddress"]
        # AI ワークロード用の VNet は、DNS を Azure の既定のままにする（FR-VND-06）。
        ai = definition["networks"][region].get("ai", False)
        assert servers == ([] if ai else [address]), region

        if platform.toggles["expressroute_gateway"] or platform.toggles["vpn_gateway"]:
            # オンプレミスからの通信も、ファイアウォールを通る。広げて範囲が増えた VNet でも、
            # どの範囲にも、この払い出しの GatewaySubnet の経路がある（docs/adr/ADR-0046）。
            gateway = arm.get(shared[region]["gateway_route_table_id"], NETWORK_API)["properties"]
            short = platform.regions[region].short_name
            routes = [
                route["properties"]
                for route in gateway.get("routes", [])
                if route["name"] == f"{name}-{short}"
                or route["name"].startswith(f"{name}-{short}-")
            ]
            assert {route.get("nextHopIpAddress") for route in routes} == {address}, region
            covered = ipaddress.collapse_addresses(
                ipaddress.ip_network(route["addressPrefix"]) for route in routes
            )
            ranges = ipaddress.collapse_addresses(
                ipaddress.ip_network(prefix) for prefix in space["addressPrefixes"]
            )
            assert list(covered) == list(ranges), region

        def default_route(network: dict[str, Any] = network, address: str = address) -> None:
            table = arm.get(network["route_table_id"], NETWORK_API)["properties"]
            hops = {
                route["properties"]["addressPrefix"]: route["properties"].get("nextHopIpAddress")
                for route in table.get("routes", [])
            }
            assert hops.get("0.0.0.0/0") == address, hops

        eventually(default_route)


@pytest.mark.req("FR-NET-05")
def test_no_network_manager_route_table_is_left_alone(arm: ArmClient, subscription_id: str) -> None:
    """どのサブネットにも付いていない、AVNM が作った経路表が残っていないこと。

    AVNM は、経路表の付いていないサブネットに、自分の経路表（`AVNM_Managed_…`）を作って付ける。
    サブネットを基盤の経路表に付け替えると、AVNM の経路表は、ルーティング構成を外しても消えずに、
    古い経路を持ったまま残る（2026-12-20、production から free に戻したときに見つかった）。
    """
    left = [
        table["id"]
        for table in arm.list(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Network/routeTables",
            NETWORK_API,
        )
        if table["name"].startswith("AVNM_Managed_") and not table["properties"].get("subnets")
    ]
    assert left == []


@pytest.mark.req("FR-VND-06")
def test_ai_networks_follow_the_forwarding_rules(
    arm: ArmClient, platform: Platform, definition: dict, zone: dict[str, Any]
) -> None:
    """AI ワークロード用の VNet を、DNS Private Resolver の転送ルールセットにリンクしている。

    エージェントは、DNS を Azure の既定のままにした VNet から、オンプレミスなどの名前を、
    ハブと同じ転送ルールで引く。
    """
    regions = [region for region in zone["networks"] if definition["networks"][region].get("ai")]
    if not regions or not platform.toggles["dns_private_resolver"]:
        pytest.skip("AI ワークロード用の VNet と、DNS Private Resolver があるときだけ")
    shared = naming.platform_resources(platform)["network_regions"]
    for region in regions:
        network = zone["networks"][region]
        link = arm.get(
            f"{shared[region]['forwarding_ruleset_id']}/virtualNetworkLinks/"
            f"{network['dns_link_name']}",
            RESOLVER_API,
        )
        assert (
            link["properties"]["virtualNetwork"]["id"].lower()
            == network["virtual_network_id"].lower()
        )


@pytest.mark.req("FR-VND-11", "FR-VND-12", "FR-VND-13")
def test_ai_services_are_closed_and_follow_the_definition(
    arm: ArmClient, name: str, definition: dict, subscription_id: str
) -> None:
    """AI の一式が、閉域だけで、鍵を使わずにつながり、定義のモデルと、チームの場所があるか。"""
    ai = definition.get("services", {}).get("ai")
    if ai is None:
        pytest.skip("AI の一式がある払い出しだけ")
    group = f"/subscriptions/{subscription_id}/resourceGroups/{naming.ai_resource_group(name)}"
    limits = {
        team: use["monthly_limit_usd"] for team, use in services.ai_users(definition, TEAMS).items()
    }
    problems = service_checks.closed_problems(arm, group, ai)
    problems += service_checks.ai_problems(arm, group, ai, limits)
    assert not problems, "\n".join(problems)


@pytest.mark.req("FR-VND-14")
def test_data_services_follow_the_definition(
    arm: ArmClient, name: str, definition: dict, subscription_id: str
) -> None:
    data = definition.get("services", {}).get("data")
    if data is None:
        pytest.skip("データの一式がある払い出しだけ")
    group = f"/subscriptions/{subscription_id}/resourceGroups/{naming.data_resource_group(name)}"
    problems = service_checks.data_problems(arm, group, data)
    assert not problems, "\n".join(problems)


@pytest.mark.req("FR-VND-16")
def test_databricks_is_serverless_and_its_files_are_closed(
    arm: ArmClient, name: str, definition: dict, subscription_id: str
) -> None:
    if "databricks" not in definition.get("services", {}):
        pytest.skip("Databricks の一式がある払い出しだけ")
    group = naming.databricks_resource_group(name)
    problems = service_checks.databricks_problems(
        arm,
        f"/subscriptions/{subscription_id}/resourceGroups/{group}",
        services.team_users("databricks", definition, TEAMS),
    )
    assert not problems, "\n".join(problems)


@pytest.mark.req("FR-NET-17")
def test_custom_dns_zones_are_linked_and_shared_with_the_people(
    arm: ArmClient,
    platform: Platform,
    name: str,
    definition: dict,
    zone: dict[str, Any],
    access_principals: Callable[[dict], list[tuple[str, str]]],
    eventually: Callable[..., Any],
) -> None:
    """定義のカスタムの Private DNS ゾーンが、接続用サブスクリプションの専用のリソースグループに
    あり、すべてのハブと、この払い出しの VNet にだけリンクしていること。

    使う人のうち、所有者と共同作成者はレコードを登録でき（dns_records）、閲覧者は読めること。
    ゾーンには、ほかの誰にもロールを割り当てていないこと。
    """
    zones = definition.get("private_dns_zones", [])
    if not zones:
        pytest.skip("カスタムのゾーンを持つ払い出しだけが対象")
    resources = naming.platform_resources(platform)
    group = resources["custom_dns_resource_group_id"]
    networks = {
        network["hub_virtual_network_id"].lower()
        for network in resources["network_regions"].values()
    } | {network["virtual_network_id"].lower() for network in zone["networks"].values()}
    records = naming.custom_role_ids(platform)["dns_records"]
    expected = {
        (principal_id, roles.READER if role == "reader" else records)
        for principal_id, role in access_principals(definition)
    }

    def check() -> None:
        for zone_name in zones:
            zone_id = f"{group}/providers/Microsoft.Network/privateDnsZones/{zone_name}"
            item = arm.get(zone_id, DNS_ZONE_API)
            assert (item.get("tags") or {}).get("landing_zone") == name, zone_name
            links = list(arm.list(f"{zone_id}/virtualNetworkLinks", DNS_ZONE_API))
            assert {
                link["properties"]["virtualNetwork"]["id"].lower() for link in links
            } == networks, zone_name
            assert [
                link["name"] for link in links if link["properties"]["registrationEnabled"]
            ] == []
            found = arm.list(
                f"{zone_id}/providers/Microsoft.Authorization/roleAssignments",
                ROLE_ASSIGNMENT_API,
                **{"$filter": "atScope()"},
            )
            live = {
                (
                    assignment["properties"]["principalId"],
                    assignment["properties"]["roleDefinitionId"].rsplit("/", 1)[-1].lower(),
                )
                for assignment in found
                if assignment["properties"]["scope"].lower() == zone_id.lower()
            }
            assert live == expected, zone_name

    eventually(check)


@pytest.mark.req("FR-VND-07")
def test_removed_landing_zone_leaves_nothing(
    removed: str,
    platform: Platform,
    landing_zone_subscriptions: dict[str, str],
    landing_zone_leftovers: Callable[[str], list[str]],
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    """取り消した払い出しのために作ったものが、残っていないこと。

    サブスクリプションそのものは消さない。最上位の管理グループの直下に戻る。
    """
    if removed not in landing_zone_subscriptions:
        pytest.skip("サブスクリプションが作られる前に取り消した")
    root = naming.management_group_ids(platform)["root"]
    subscription_id = landing_zone_subscriptions[removed].lower()

    def check() -> None:
        parents = {
            item["name"].lower(): item["properties"]["parent"]["id"].rsplit("/", 1)[-1].lower()
            for item in descendants(root)
        }
        assert landing_zone_leftovers(removed) == []
        assert parents.get(subscription_id) == root

    eventually(check)


@pytest.mark.req("FR-VND-07")
def test_removed_landing_zone_keeps_no_subscription_setting(
    removed: str,
    arm: ArmClient,
    platform: Platform,
    landing_zone_subscriptions: dict[str, str],
    eventually: Callable[..., Any],
) -> None:
    """取り消した払い出しの、サブスクリプションの設定が残っていないこと。

    アクティビティログを送る設定、サービス正常性の通知、Defender が自分で作ったもの、名前のタグ。
    """
    if removed not in landing_zone_subscriptions:
        pytest.skip("サブスクリプションが作られる前に取り消した")
    subscription_id = landing_zone_subscriptions[removed]
    files = config.read_landing_zone_files(PATHS.config)

    def check() -> None:
        left = leftovers.after(arm, platform, ci.LANDING_ZONES_STACK, removed, files)
        assert [step.description for step in left] == []
        assert subscription_checks.leftovers(arm, platform, subscription_id) == []

    eventually(check, timeout=subscription_checks.SETTLES_WITHIN, interval=60)
