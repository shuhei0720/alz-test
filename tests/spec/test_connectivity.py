"""connectivity スタックの仕様。ネットワークの管理、アドレスのプール、ハブ、Private DNS ゾーン。

uv run pytest tests/spec/test_connectivity.py --live
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from pathlib import Path
from typing import Any

import defender_checks
import flow_log_checks
import pytest
import subscription_checks

from alzkit import amba, ci, config, naming, roles
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.credential import default_credential
from alzkit.paths import RepoPaths

NETWORK_API = "2026-03-01"
DNS_ZONE_API = "2024-06-01"
RESOLVER_API = "2025-05-01"
RESOURCES_API = "2025-04-01"
IDENTITY_API = "2024-11-30"
PATHS = RepoPaths(Path(__file__).resolve().parents[2])

# 切り替え項目が無効なら、接続用サブスクリプションに 1 つもあってはいけない種類。
COSTLY_TYPES = {
    "microsoft.network/azurefirewalls": ("firewall",),
    "microsoft.network/firewallpolicies": ("firewall",),
    "microsoft.network/bastionhosts": ("bastion",),
    "microsoft.network/dnsresolvers": ("dns_private_resolver",),
    "microsoft.network/virtualnetworkgateways": ("expressroute_gateway", "vpn_gateway"),
}
# インターネットから受け付けないポート。
DENIED_PORTS = {"22", "3389", "5985", "5986", "445"}
# ファイアウォールの IP は、AzureFirewallSubnet の何番目か（modules/config の firewall_host）。
FIREWALL_HOST = 4


@pytest.fixture(scope="module")
def resources(platform: Platform) -> dict[str, Any]:
    return naming.platform_resources(platform)


@pytest.fixture(scope="module")
def manager(arm: ArmClient, resources: dict[str, Any]) -> dict[str, Any]:
    return arm.get(resources["network_manager_id"], NETWORK_API)


@pytest.fixture(scope="module")
def pools(arm: ArmClient, resources: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """アドレスのプール。名前から、プロパティを引く。"""
    found = arm.list(f"{resources['network_manager_id']}/ipamPools", NETWORK_API)
    return {pool["name"]: pool["properties"] for pool in found}


def _name(resource_id: str) -> str:
    return resource_id.rsplit("/", 1)[-1]


@pytest.mark.req("FR-NET-04", "FR-NET-07")
def test_network_manager_covers_the_whole_hierarchy(
    platform: Platform, manager: dict[str, Any], hierarchies: dict[str, dict[str, Any]]
) -> None:
    """管理する範囲は、本番の階層の全体。払い出したサブスクリプションの VNet も入る。"""
    properties = manager["properties"]
    assert manager["location"] == platform.primary_region.name
    scopes = properties["networkManagerScopes"]
    assert [scope.lower() for scope in scopes["managementGroups"]] == [
        hierarchies["root"]["top_resource_id"].lower()
    ]
    assert not scopes.get("subscriptions")
    # ルーティングは、ファイアウォールがないときも扱えるようにしておく（費用はかからない）。
    assert set(properties["networkManagerScopeAccesses"]) == {
        "Connectivity",
        "Routing",
        "SecurityAdmin",
    }


@pytest.mark.req("FR-NET-02")
def test_address_pools_form_three_levels(
    platform: Platform, resources: dict[str, Any], pools: dict[str, dict[str, Any]]
) -> None:
    """プールは、全体、リージョン、用途の 3 段。範囲は設定から決まる。"""
    regions = resources["network_regions"]
    root = _name(resources["ipam_root_pool_id"])
    expected = {root: ("", sorted(region.address_space for region in platform.regions.values()))}
    for region in regions.values():
        by_purpose = region["ipam_pools"]
        region_pool = _name(by_purpose["region"]["id"])
        expected[region_pool] = (root, [by_purpose["region"]["address_prefix"]])
        for purpose in ("platform", "landingzones"):
            expected[_name(by_purpose[purpose]["id"])] = (
                region_pool,
                [by_purpose[purpose]["address_prefix"]],
            )

    actual = {
        name: (pool.get("parentPoolName") or "", sorted(pool["addressPrefixes"]))
        for name, pool in pools.items()
    }
    assert actual == expected


@pytest.mark.req("FR-PRT-28")
def test_reservations_are_exactly_the_configured_ones(
    arm: ArmClient, resources: dict[str, Any], pools: dict[str, dict[str, Any]]
) -> None:
    """アドレスの予約は、設定に書いたものだけ。範囲から決まるプールの下にある。"""
    manager = resources["network_manager_id"]
    found = {
        item["id"].lower(): item["properties"]
        for name in pools
        for item in arm.list(f"{manager}/ipamPools/{name}/staticCidrs", NETWORK_API)
    }
    wanted = resources["reservations"]

    assert set(found) == {item["id"].lower() for item in wanted.values()}
    for item in wanted.values():
        properties = found[item["id"].lower()]
        assert properties["addressPrefixes"] == [item["address_prefix"]]
        assert properties["description"] == item["description"]


@pytest.mark.req("FR-NET-01", "FR-NET-02")
def test_every_region_has_a_hub_with_an_address_from_the_platform_pool(
    arm: ArmClient, resources: dict[str, Any]
) -> None:
    for name, region in resources["network_regions"].items():
        hub = arm.get(region["hub_virtual_network_id"], NETWORK_API)
        assert hub["location"] == name
        space = hub["properties"]["addressSpace"]
        allocations = space["ipamPoolPrefixAllocations"]
        assert [item["pool"]["id"].lower() for item in allocations] == [
            region["ipam_pools"]["platform"]["id"].lower()
        ]
        # 手で書いたアドレスがないこと。すべて、プールから割り当てたもの。
        assert space["addressPrefixes"] == allocations[0]["allocatedAddressPrefixes"]
        pool = ipaddress.IPv4Network(region["ipam_pools"]["platform"]["address_prefix"])
        for prefix in space["addressPrefixes"]:
            assert ipaddress.IPv4Network(prefix).subnet_of(pool), (name, prefix)


@pytest.mark.req("FR-GOV-06")
def test_hubs_and_their_route_tables_carry_the_platform_tags(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """ハブ VNet と、GatewaySubnet の経路表に、基盤のタグ（設定の tags）があること。

    どちらも作った後の本体を差分の対象にしないので、タグだけを、タグの API で書き続ける
    （stacks/connectivity/main.tf の hub_tags）。経路表は、ゲートウェイとファイアウォールが
    ある構成だけにある。
    """
    for name, region in resources["network_regions"].items():
        hub = arm.get(region["hub_virtual_network_id"], NETWORK_API)
        assert platform.tags.items() <= (hub.get("tags") or {}).items(), name
        group = region["hub_virtual_network_id"].split("/providers/")[0]
        for table in arm.list(f"{group}/providers/Microsoft.Network/routeTables", NETWORK_API):
            if table["id"].lower() == region["gateway_route_table_id"].lower():
                assert platform.tags.items() <= (table.get("tags") or {}).items(), table["name"]


@pytest.mark.req("FR-NET-13", "NFR-CST-01")
def test_every_hub_keeps_flow_logs(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """ハブごとに、そのリージョンのストレージへフローログを書く。

    Traffic Analytics は、切り替え項目による。
    """
    found = [
        problem
        for name, region in resources["network_regions"].items()
        for problem in flow_log_checks.problems(
            arm, platform, region["hub_virtual_network_id"], name
        )
    ]
    assert found == []


@pytest.mark.req("FR-NET-12", "NFR-CST-01")
def test_parts_that_are_switched_off_do_not_exist(arm: ArmClient, platform: Platform) -> None:
    """切り替え項目が無効な部品（ファイアウォール、ゲートウェイなど）が、1 つもないこと。"""
    subscription = f"/subscriptions/{platform.subscriptions['connectivity']}"
    found = {item["type"].lower() for item in arm.list(f"{subscription}/resources", RESOURCES_API)}
    switched_off = {
        resource_type
        for resource_type, toggles in COSTLY_TYPES.items()
        if not any(platform.toggles[toggle] for toggle in toggles)
    }
    if platform.toggles["ddos_protection"] == "none":
        switched_off.add("microsoft.network/ddosprotectionplans")

    assert found & switched_off == set()


@pytest.mark.req("FR-NET-08", "FR-NET-12")
def test_parts_that_are_switched_on_exist_and_are_set_up(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """切り替え項目が有効な部品が、すべてのリージョンのハブにあり、設計どおりに設定されていること。

    ファイアウォールは test_firewall_has_a_management_nic_a_fixed_address_and_a_dns_proxy が、
    無効な部品がないことは test_parts_that_are_switched_off_do_not_exist が確かめる。
    """
    toggles = platform.toggles
    parts = ("bastion", "expressroute_gateway", "vpn_gateway", "dns_private_resolver")
    if not any(toggles[part] for part in parts) and toggles["ddos_protection"] != "network":
        pytest.skip("ハブの部品を置かない構成（free）")
    root = platform.root_id
    for name, region in resources["network_regions"].items():
        short = platform.regions[name].short_name
        network = f"{region['resource_group_id']}/providers/Microsoft.Network"
        hub = region["hub_virtual_network_id"].lower()
        if toggles["bastion"]:
            bastion = arm.get(f"{network}/bastionHosts/bas-{root}-{short}", NETWORK_API)
            assert bastion["sku"]["name"] == toggles["bastion_sku"]
            properties = bastion["properties"]
            assert _subnet(properties["ipConfigurations"][0]) == f"{hub}/subnets/azurebastionsubnet"
            # 手元の SSH や RDP の道具からつなぐ機能は、Standard 以上で有効にする。
            assert bool(properties.get("enableTunneling")) is (toggles["bastion_sku"] != "Basic")
        for kind, toggle, gateway_type in (
            ("er", "expressroute_gateway", "ExpressRoute"),
            ("vpn", "vpn_gateway", "Vpn"),
        ):
            if not toggles[toggle]:
                continue
            gateway_id = f"{network}/virtualNetworkGateways/vgw-{root}-{kind}-{short}"
            gateway = arm.get(gateway_id, NETWORK_API)["properties"]
            assert gateway["gatewayType"] == gateway_type
            assert gateway["provisioningState"] == "Succeeded"
            assert _subnet(gateway["ipConfigurations"][0]) == f"{hub}/subnets/gatewaysubnet"
            if kind == "vpn":
                assert (gateway["vpnType"], gateway["enableBgp"]) == ("RouteBased", True)
        if toggles["dns_private_resolver"]:
            resolver = f"{network}/dnsResolvers/dnspr-{root}-{short}"
            found = arm.get(resolver, RESOLVER_API)["properties"]
            assert found["virtualNetwork"]["id"].lower() == hub
            inbound = arm.get(f"{resolver}/inboundEndpoints/in", RESOLVER_API)
            address = inbound["properties"]["ipConfigurations"][0]
            assert address["subnet"]["id"].lower() == f"{hub}/subnets/snet-dns-in"
            outbound = arm.get(f"{resolver}/outboundEndpoints/out", RESOLVER_API)["properties"]
            assert outbound["subnet"]["id"].lower() == f"{hub}/subnets/snet-dns-out"
            ruleset = region["forwarding_ruleset_id"]
            rules = {item["name"] for item in arm.list(f"{ruleset}/forwardingRules", RESOLVER_API)}
            assert rules == {rule["name"] for rule in platform.dns_forwarding_rules}
            link = arm.get(f"{ruleset}/virtualNetworkLinks/hub-{short}", RESOLVER_API)
            assert link["properties"]["virtualNetwork"]["id"].lower() == hub
            # ファイアウォールの DNS プロキシは、受け口へ問い合わせる（Resolver は、
            # ファイアウォールと一緒にしか使えない。設定の検証が断る）。
            policy = arm.get(region["firewall_policy_id"], NETWORK_API)["properties"]
            assert policy["dnsSettings"]["servers"] == [address["privateIpAddress"]]
    if toggles["ddos_protection"] == "network":
        assert arm.get(resources["ddos_protection_plan_id"], NETWORK_API)


def _subnet(configuration: dict[str, Any]) -> str:
    return configuration["properties"]["subnet"]["id"].lower()


@pytest.fixture
def firewall(platform: Platform) -> None:
    if not platform.toggles["firewall"]:
        pytest.skip("ファイアウォールを置かない構成（free）")


@pytest.mark.req("FR-NET-08", "FR-NET-18")
@pytest.mark.usefixtures("firewall")
def test_firewall_has_a_management_nic_a_fixed_address_and_a_dns_proxy(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """ゾーンは書かない（Azure が、使えるゾーンでゾーン冗長に置く）。1 つのゾーンには置かない。"""
    for region in resources["network_regions"].values():
        found = arm.get(region["firewall_id"], NETWORK_API)
        properties = found["properties"]
        assert len(found.get("zones") or []) != 1
        assert properties["sku"]["tier"] == platform.toggles["firewall_sku"]
        # 払い出しのスタックは、ファイアウォールを読まずに、この位置の IP を使う。
        subnet = properties["ipConfigurations"][0]["properties"]["subnet"]["id"]
        prefix = ipaddress.ip_network(arm.get(subnet, NETWORK_API)["properties"]["addressPrefix"])
        address = properties["ipConfigurations"][0]["properties"]["privateIPAddress"]
        assert address == str(prefix[FIREWALL_HOST])
        assert properties["managementIpConfiguration"]["properties"]["subnet"]["id"].endswith(
            "/subnets/AzureFirewallManagementSubnet"
        )
        assert properties["firewallPolicy"]["id"].lower() == region["firewall_policy_id"].lower()

        policy = arm.get(region["firewall_policy_id"], NETWORK_API)["properties"]
        assert policy["dnsSettings"]["enableProxy"] is True
        assert policy["threatIntelMode"] == "Deny"
        groups = {
            group["name"]
            for group in arm.list(
                f"{region['firewall_policy_id']}/ruleCollectionGroups", NETWORK_API
            )
        }
        assert (f"rcg-{platform.root_id}-common" in groups) is bool(platform.firewall_rules)


@pytest.mark.req("FR-NET-05")
@pytest.mark.usefixtures("firewall")
def test_corp_spokes_send_their_default_route_to_the_firewall(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    routing = f"{resources['network_manager_id']}/routingConfigurations/rtc-{platform.root_id}"
    assert arm.get(routing, NETWORK_API)["properties"]["routeTableUsageMode"] == "UseExisting"
    for name, region in resources["network_regions"].items():
        short = platform.regions[name].short_name
        collection = f"{routing}/ruleCollections/rc-{platform.root_id}-to-firewall-{short}"
        properties = arm.get(collection, NETWORK_API)["properties"]
        assert [group["networkGroupId"].lower() for group in properties["appliesTo"]] == [
            region["network_group_ids"]["corp"].lower()
        ]
        assert properties["disableBgpRoutePropagation"] == "True"

        firewall = arm.get(region["firewall_id"], NETWORK_API)["properties"]
        address = firewall["ipConfigurations"][0]["properties"]["privateIPAddress"]
        rule = arm.get(f"{collection}/rules/default-to-firewall", NETWORK_API)["properties"]
        assert rule["destination"] == {"type": "AddressPrefix", "destinationAddress": "0.0.0.0/0"}
        assert rule["nextHop"] == {"nextHopType": "VirtualAppliance", "nextHopAddress": address}


@pytest.mark.req("FR-SEC-02")
def test_defender_plans_and_contacts_follow_the_config(arm: ArmClient, platform: Platform) -> None:
    """接続用サブスクリプションで、有効なプランと通知先が、設定どおりであること。

    自動で割り当てられた MCSB は、policy のスタックが消すので、そちらの検査で確かめる。
    """
    subscription_id = platform.subscriptions["connectivity"]
    assert defender_checks.problems(arm, platform, subscription_id, benchmark=False) == []


@pytest.mark.req("FR-MGT-03", "FR-MGT-06")
def test_activity_log_and_service_health_are_set_up(
    arm: ArmClient, platform: Platform, eventually: Callable[..., Any]
) -> None:
    """アクティビティログを運用ログの保存先へ送り、サービス正常性の知らせが基盤の担当に届くこと。"""
    subscription_id = platform.subscriptions["connectivity"]

    def check() -> None:
        assert subscription_checks.problems(arm, platform, subscription_id) == []

    eventually(check, timeout=subscription_checks.SETTLES_WITHIN, interval=60)


@pytest.mark.req("FR-NET-01", "FR-NET-04")
def test_corp_spokes_connect_only_to_the_hub_of_their_region(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    """corp のグループの VNet は、同じリージョンのハブにつながる。スポークどうしは、つながない。"""
    manager_id = resources["network_manager_id"]
    groups = {
        group["id"].lower(): group["properties"]
        for group in arm.list(f"{manager_id}/networkGroups", NETWORK_API)
    }
    expected_groups = {
        group_id.lower()
        for region in resources["network_regions"].values()
        for group_id in region["network_group_ids"].values()
    }
    assert set(groups) == expected_groups
    assert {group["memberType"] for group in groups.values()} == {"VirtualNetwork"}

    configurations = [
        item["properties"]
        for item in arm.list(f"{manager_id}/connectivityConfigurations", NETWORK_API)
    ]
    use_gateway = platform.toggles["expressroute_gateway"] or platform.toggles["vpn_gateway"]
    actual = {
        (
            configuration["connectivityTopology"],
            tuple(hub["resourceId"].lower() for hub in configuration["hubs"]),
            tuple(
                (
                    group["networkGroupId"].lower(),
                    group["groupConnectivity"],
                    group["useHubGateway"],
                )
                for group in configuration["appliesToGroups"]
            ),
        )
        for configuration in configurations
    }
    assert actual == {
        (
            "HubAndSpoke",
            (region["hub_virtual_network_id"].lower(),),
            ((region["network_group_ids"]["corp"].lower(), "None", str(use_gateway)),),
        )
        for region in resources["network_regions"].values()
    }


@pytest.mark.req("FR-NET-07")
def test_management_ports_are_denied_from_the_internet_on_every_spoke(
    arm: ArmClient, resources: dict[str, Any]
) -> None:
    """管理用のポートへのインターネットからの接続を、すべてのスポークで拒否すること。"""
    manager_id = resources["network_manager_id"]
    configurations = list(arm.list(f"{manager_id}/securityAdminConfigurations", NETWORK_API))
    assert len(configurations) == 1
    collections = list(arm.list(f"{configurations[0]['id']}/ruleCollections", NETWORK_API))
    assert len(collections) == 1
    applied = {
        group["networkGroupId"].lower() for group in collections[0]["properties"]["appliesToGroups"]
    }
    assert applied == {
        group_id.lower()
        for region in resources["network_regions"].values()
        for group_id in region["network_group_ids"].values()
    }

    denied: set[str] = set()
    for rule in arm.list(f"{collections[0]['id']}/rules", NETWORK_API):
        properties = rule["properties"]
        assert (properties["access"], properties["direction"]) == ("Deny", "Inbound"), rule["name"]
        assert [
            (source["addressPrefixType"], source["addressPrefix"])
            for source in properties["sources"]
        ] == [("ServiceTag", "Internet")], rule["name"]
        denied.update(properties["destinationPortRanges"])
    assert denied == DENIED_PORTS


@pytest.mark.req("FR-NET-17")
def test_custom_dns_zones_belong_to_landing_zones(
    arm: ArmClient,
    platform: Platform,
    resources: dict[str, Any],
    eventually: Callable[..., Any],
) -> None:
    """カスタムの Private DNS ゾーンの置き場所には、払い出しの定義に書いたゾーンだけがあること。

    ゾーンのタグ landing_zone が、そのゾーンを定義に書いた払い出しの名前になっていること。
    ゾーンのほかにあってよいのは、VNet へのリンクと、AMBA のアラートのルール（ADR-0044）だけ。
    ゾーンは払い出しのスタックが作る。基盤のデプロイでは、このテストの後に払い出しを適用するので、
    まだ適用していない払い出しのゾーンは求めない。
    """
    group = resources["custom_dns_resource_group_id"]
    credential = default_credential(platform.tenant_id)
    expected = {
        zone.lower(): name
        for name, definition in config.read_landing_zones(PATHS.config).items()
        if ci.deployed(platform, credential, ci.LANDING_ZONES_STACK, name)
        for zone in definition.get("private_dns_zones", [])
    }
    links = "microsoft.network/privatednszones/virtualnetworklinks"

    def check() -> None:
        found = [
            item
            for item in arm.list(f"{group}/resources", RESOURCES_API)
            if item["type"].lower() != links and not amba.made_by_amba(item)
        ]
        assert {item["type"].lower() for item in found} <= {"microsoft.network/privatednszones"}
        assert {
            item["name"].lower(): (item.get("tags") or {}).get("landing_zone") for item in found
        } == expected

    eventually(check)


@pytest.mark.req("FR-NET-17", "FR-IAM-03")
def test_vending_identity_manages_only_the_custom_dns_zones(
    arm: ArmClient,
    platform: Platform,
    resources: dict[str, Any],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """払い出しの ID が、カスタムのゾーンの置き場所で、ゾーンを作り、レコードの登録を渡せること。

    持つのは、このスタックが与える 2 つ（ゾーンを作るロールと、条件つきのロールの割り当て）だけ。
    割り当ててよいのは、レコードの登録のロールと閲覧者だけ（所有者は渡せない）。
    """
    group = resources["custom_dns_resource_group_id"].lower()
    custom_roles = naming.custom_role_ids(platform)
    vending = arm.get(naming.cicd_identity_id(platform, "vending"), IDENTITY_API)
    principal_id = vending["properties"]["principalId"]

    def check() -> None:
        found = {item.role: item for item in granted(principal_id) if item.scope.lower() == group}
        assert set(found) == {custom_roles["vending_dns"], roles.RBAC_ADMINISTRATOR}
        assert not found[custom_roles["vending_dns"]].condition
        condition = found[roles.RBAC_ADMINISTRATOR].condition or ""
        assert custom_roles["dns_records"] in condition
        assert roles.READER in condition
        assert roles.OWNER not in condition

    eventually(check)


@pytest.mark.req("FR-NET-09")
def test_private_dns_zones_are_in_one_place(arm: ArmClient, resources: dict[str, Any]) -> None:
    """Private Link 用のゾーンは 1 組だけ。DNS 用のリソースグループにあり、ほかの種類のものはない。

    ゾーンのほかにあってよいのは、払い出した VNet へのリンク（払い出しのスタックが作る）と、
    AMBA のアラートのルール（ADR-0044）だけ。
    ポリシーが登録先にするゾーンがすべてあることは、ポリシーの仕様（test_policy.py）で確かめる。
    """
    group = resources["dns_resource_group_id"]
    links = "microsoft.network/privatednszones/virtualnetworklinks"
    found = [
        item
        for item in arm.list(f"{group}/resources", RESOURCES_API)
        if item["type"].lower() != links and not amba.made_by_amba(item)
    ]
    assert {item["type"].lower() for item in found} == {"microsoft.network/privatednszones"}
    zones = list(arm.list(f"{group}/providers/Microsoft.Network/privateDnsZones", DNS_ZONE_API))
    assert len(zones) == len(found)
    assert all(
        zone["name"].startswith("privatelink.") or ".privatelink." in zone["name"] for zone in zones
    )
