"""IP アドレスの管理。プールの使用量と空き、割り当て、予約。"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal.addresses import Addresses
from alzportal.demo_addresses import RESERVATION
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_personas import BY_KEY
from alzportal.directory import Directory

from .conftest import sign_in

pytestmark = pytest.mark.req("FR-PRT-28")

SATO = BY_KEY["sato"].principal
YAMADA = BY_KEY["yamada"].principal
ADMIN = BY_KEY["tanaka"].principal


def test_pools_come_in_their_hierarchy_with_usage_and_free_ranges(addresses: Addresses) -> None:
    pools = addresses.view(SATO)["pools"]

    # 上のプールが先。その下は、アドレスの若い順。
    assert [(pool["name"], pool["parent"]) for pool in pools] == [
        ("ipam-alz-jpe", ""),
        ("ipam-alz-jpe-platform", "ipam-alz-jpe"),
        ("ipam-alz-jpe-landingzones", "ipam-alz-jpe"),
        ("ipam-alz-jpw", ""),
        ("ipam-alz-jpw-platform", "ipam-alz-jpw"),
        ("ipam-alz-jpw-landingzones", "ipam-alz-jpw"),
    ]
    spokes = pools[2]
    assert spokes["description"] == "japaneast の払い出し用（スポーク）"
    assert spokes["prefixes"] == ["10.10.128.0/17"]
    # VNet 2 つ（/26 と /24）と、予約（/22）。
    assert (spokes["total"], spokes["allocated"], spokes["available"]) == (32768, 1344, 31424)
    assert spokes["free"][:2] == ["10.10.128.64/26", "10.10.128.128/25"]
    # いちばん大きい空きは /19。これより大きい VNet は、取れない。
    assert spokes["largest"] == 19
    # 使用量は、数として返す（IPAM は、文字列で返す）。
    assert all(isinstance(pool["total"], int) for pool in pools)


def test_region_pool_keeps_the_rest_free(addresses: Addresses) -> None:
    """リージョンのプールの空きは、用途に分けていない残り。"""
    region = addresses.view(SATO)["pools"][0]

    assert (region["available"], region["largest"]) == (65536 - 4096 - 32768, 18)


def test_pool_that_is_handed_out_entirely_has_no_free_range(
    platform: Platform, azure: DemoAzure, directory: Directory
) -> None:
    inner = azure.transport()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getPoolUsage"):
            return httpx.Response(200, json={"numberOfAvailableIPAddresses": "0"})
        return inner.handle_request(request)

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handle))
    full = Addresses(platform, arm, directory, remember=60).view(SATO)["pools"][0]

    assert (full["available"], full["free"], full["largest"]) == (0, [], None)


@pytest.mark.req("FR-PRT-18")
def test_allocations_are_shown_for_the_shared_parts_and_own_subscriptions(
    addresses: Addresses,
) -> None:
    mine = addresses.view(SATO)
    nothing = addresses.view(YAMADA)
    everything = addresses.view(ADMIN)

    # ハブ（基盤の共有部分）は、だれにでも見せる。払い出しの VNet は、見られるものだけ。
    assert [(row["name"], row["subscription"]) for row in mine["allocations"]] == [
        ("vnet-alz-hub-jpe", "接続用"),
        ("vnet-sales-portal-jpe", "営業ポータル"),
        ("vnet-alz-hub-jpw", "接続用"),
        ("vnet-data-lab-jpw", "データ分析基盤"),
    ]
    assert mine["hidden"] == 1
    assert [row["name"] for row in nothing["allocations"]] == [
        "vnet-alz-hub-jpe",
        "vnet-alz-hub-jpw",
    ]
    assert nothing["hidden"] == 3
    assert len(everything["allocations"]) == 5
    assert everything["hidden"] == 0
    # 使用量と空きは、だれにでも同じものを見せる。
    assert mine["pools"] == nothing["pools"] == everything["pools"]


def test_allocation_tells_the_pool_the_range_and_the_size(addresses: Addresses) -> None:
    spoke = next(
        row for row in addresses.view(SATO)["allocations"] if row["name"] == "vnet-sales-portal-jpe"
    )

    assert spoke["pool"] == "ipam-alz-jpe-landingzones"
    assert spoke["prefixes"] == ["10.10.129.0/24"]
    assert spoke["addresses"] == 256
    assert spoke["since"].startswith("2026-10-01")


def test_reservations_are_listed_apart_from_virtual_networks(addresses: Addresses) -> None:
    found = addresses.view(YAMADA)

    # 予約（Azure の外で使っている範囲）は、だれにでも見せる。
    (reservation,) = found["reservations"]
    assert reservation["name"] == RESERVATION
    assert reservation["pool"] == "ipam-alz-jpe-landingzones"
    assert reservation["prefixes"] == ["10.10.252.0/22"]
    assert reservation["addresses"] == 1024
    assert reservation["description"] == "大阪の事業所で使っている範囲"
    assert RESERVATION not in [row["name"] for row in found["allocations"]]


def test_room_tells_how_large_a_network_each_region_can_still_give(addresses: Addresses) -> None:
    room = addresses.room()
    assert {region: {**found, "free": None} for region, found in room.items()} == {
        "japaneast": {
            "name": "ipam-alz-jpe-landingzones",
            "available": 31424,
            "largest": 19,
            "free": None,
        },
        "japanwest": {
            "name": "ipam-alz-jpw-landingzones",
            "available": 32512,
            "largest": 18,
            "free": None,
        },
    }
    # 空いている範囲そのものも返す（進行中の申請と合わせて、入るかを数えるため）。
    assert room["japaneast"]["free"][0] == "10.10.128.64/26"
    total = sum(2 ** (32 - int(prefix.split("/")[1])) for prefix in room["japaneast"]["free"])
    assert total == room["japaneast"]["available"]


def test_nothing_is_listed_before_the_network_is_built(
    addresses: Addresses, azure: DemoAzure
) -> None:
    # 階層はあるが、接続用のスタックを、まだデプロイしていない。
    azure.changed = lambda: {"connectivity": False, "landing-zones": False}

    found = addresses.view(ADMIN)

    assert found == {"pools": [], "allocations": [], "hidden": 0, "reservations": [], "regions": {}}


def test_pools_are_read_once_while_remembered(
    platform: Platform, azure: DemoAzure, directory: Directory
) -> None:
    asked: list[str] = []
    inner = azure.transport()

    def handle(request: httpx.Request) -> httpx.Response:
        if "/ipamPools" in request.url.path:
            asked.append(f"{request.method} {request.url.path.rsplit('/', 1)[-1]}")
        return inner.handle_request(request)

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handle))
    addresses = Addresses(platform, arm, directory, remember=60)

    addresses.view(SATO)
    addresses.view(ADMIN)

    # 一覧が 1 回。プール 6 つに、使用量と、結び付いたリソースを 1 回ずつ。どれも、読むだけの操作。
    assert len(asked) == 13
    assert asked.count("GET ipamPools") == 1
    assert asked.count("POST getPoolUsage") == asked.count("POST listAssociatedResources") == 6
    addresses.forget()
    addresses.view(SATO)
    assert len(asked) == 26


def test_addresses_are_served_to_anyone_signed_in(client: TestClient) -> None:
    found = sign_in(client, "yamada").get("/api/addresses")

    assert found.status_code == 200
    assert set(found.json()) == {"pools", "allocations", "hidden", "reservations", "regions"}


@pytest.mark.req("FR-PRT-11")
def test_addresses_wait_for_the_platform(client: TestClient, azure: DemoAzure) -> None:
    azure.state = "none"

    assert sign_in(client, "sato").get("/api/addresses").status_code == 409
