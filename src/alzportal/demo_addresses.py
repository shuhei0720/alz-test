"""見本のデータのうち、アドレスのプール。IPAM の代わりに答える中身。

プールは、設定と命名規則から決まるもの。割り当ては、見本の VNet から組み立てる（構成図と同じもの）。
予約は、適用された基盤の設定（reservations）に従う。
プールと予約の説明は、Azure にある値（connectivity のスタックが書くもの）と、基盤の設定に
書いたもの。データなので、訳さない（ADR-0048）。
"""

from __future__ import annotations

import dataclasses
import ipaddress
from typing import Any

from alzkit import naming
from alzkit.config import Platform

Network = ipaddress.IPv4Network

RESERVATION = "onprem-osaka"
"""見本の予約。大阪の事業所で使っている範囲を、払い出しに使わないようにしてある、という想定。"""
_SINCE = "2026-10-01T09:00:00.0000000Z"


def reservations(platform: Platform) -> list[dict[str, str]]:
    """はじめからある予約。主なリージョンの払い出し用のプールの、最後の /22。"""
    pool = naming.pool_prefixes(platform.primary_region.address_space)["landingzones"]
    last = list(pool.subnets(new_prefix=22))[-1]
    return [
        {"name": RESERVATION, "prefix": str(last), "description": "大阪の事業所で使っている範囲"}
    ]


Reserved = list[dict[str, str]]


class Pools:
    def __init__(self, platform: Platform) -> None:
        self._platform = platform
        names = naming.platform_resources(platform)
        regions = names["network_regions"]
        root = names["ipam_root_pool_id"]
        whole = [found["ipam_pools"]["region"]["address_prefix"] for found in regions.values()]
        self._pools = [_pool(root, "", "基盤が管理するアドレスの全体", whole)]
        for region, found in regions.items():
            pools = found["ipam_pools"]
            top = pools["region"]["id"]
            self._pools += [
                _pool(top, root, f"{region} のアドレス", [pools["region"]["address_prefix"]]),
                _pool(
                    pools["platform"]["id"],
                    top,
                    f"{region} の基盤用（ハブなど）",
                    [pools["platform"]["address_prefix"]],
                ),
                _pool(
                    pools["landingzones"]["id"],
                    top,
                    f"{region} の払い出し用（スポーク）",
                    [pools["landingzones"]["address_prefix"]],
                ),
            ]

    def list(self) -> list[dict[str, Any]]:
        return self._pools

    def associated(
        self, name: str, vnets: list[dict[str, Any]], reserved: Reserved
    ) -> list[dict[str, Any]]:
        """プールに結び付いたリソース。VNet は、下にプールを持たないプールだけが持つ。

        予約は、範囲から決まるプールが持つ（基盤用でも払い出し用でもない範囲は、リージョンのプール）。
        """
        pool = self._find(name)
        space = _networks(pool["properties"]["addressPrefixes"])
        found = []
        if not self._children(pool):
            found = [
                _item(pool["id"], vnet["id"], prefix, "")
                for vnet in vnets
                for prefix in vnet["prefixes"] or []
                if any(ipaddress.IPv4Network(prefix).subnet_of(block) for block in space)
            ]
        placed = naming.platform_resources(
            dataclasses.replace(self._platform, reservations=reserved)
        )["reservations"]
        return found + [
            _item(pool["id"], item["id"], item["address_prefix"], item["description"])
            for item in placed.values()
            if item["pool_id"] == pool["id"]
        ]

    def usage(self, name: str, vnets: list[dict[str, Any]], reserved: Reserved) -> dict[str, Any]:
        pool = self._find(name)
        space = _networks(pool["properties"]["addressPrefixes"])
        children = self._children(pool)
        taken = _networks(
            [prefix for child in children for prefix in child["properties"]["addressPrefixes"]]
            + [
                prefix
                for item in self.associated(name, vnets, reserved)
                for prefix in item["addressPrefixes"]
            ]
        )
        free = _subtract(space, taken)
        return {
            "addressPrefixes": [str(block) for block in space],
            "allocatedAddressPrefixes": [str(block) for block in taken],
            "availableAddressPrefixes": [str(block) for block in free],
            "reservedAddressPrefixes": [],
            "childPools": [
                {
                    "resourceId": child["id"],
                    "addressPrefixes": child["properties"]["addressPrefixes"],
                }
                for child in children
            ],
            # IPAM は、数を文字列で返す。
            "totalNumberOfIPAddresses": str(_count(space)),
            "numberOfAllocatedIPAddresses": str(_count(taken)),
            "numberOfReservedIPAddresses": "0",
            "numberOfAvailableIPAddresses": str(_count(free)),
        }

    def _find(self, name: str) -> dict[str, Any]:
        return next(pool for pool in self._pools if pool["name"].lower() == name.lower())

    def _children(self, pool: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            other for other in self._pools if other["properties"]["parentPoolName"] == pool["name"]
        ]


def _pool(pool_id: str, parent_id: str, description: str, prefixes: list[str]) -> dict[str, Any]:
    return {
        "id": pool_id,
        "name": pool_id.rsplit("/", 1)[-1],
        "properties": {
            "description": description,
            "parentPoolName": parent_id.rsplit("/", 1)[-1],
            "addressPrefixes": prefixes,
        },
    }


def _item(pool_id: str, resource_id: str, prefix: str, description: str) -> dict[str, Any]:
    return {
        "poolId": pool_id,
        "resourceId": resource_id,
        "addressPrefixes": [prefix],
        "description": description,
        "createdAt": _SINCE,
        "totalNumberOfIPAddresses": str(ipaddress.IPv4Network(prefix).num_addresses),
        "numberOfReservedIPAddresses": "0",
        "reservedPrefixes": [],
        "reservationExpiresAt": None,
    }


def _networks(prefixes: list[str]) -> list[Network]:
    return sorted(
        (ipaddress.IPv4Network(prefix) for prefix in prefixes),
        key=lambda block: int(block.network_address),
    )


def _subtract(space: list[Network], taken: list[Network]) -> list[Network]:
    """`space` から `taken` を除いた残り。大きいまとまりにして、アドレスの若い順に返す。"""
    free = list(space)
    for used in taken:
        rest: list[Network] = []
        for block in free:
            if used.subnet_of(block):
                rest += [] if used == block else block.address_exclude(used)
            else:
                rest.append(block)
        free = rest
    return sorted(free, key=lambda block: int(block.network_address))


def _count(blocks: list[Network]) -> int:
    return sum(block.num_addresses for block in blocks)
