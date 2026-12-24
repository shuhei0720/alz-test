"""IP アドレスの管理（FR-PRT-28）。

ネットワークの管理（AVNM）の IPAM から、アドレスのプールの階層、使用量と空き、
割り当て済みの VNet、予約した範囲を読む。使用量と空きは、ポータルが計算しない。
IPAM が返す数字を出す。

IPAM は、VNet への割り当ても、予約（Azure の外で使っている範囲。staticCidrs）も、
プールに「結び付いたリソース」として返す。予約も、割り当て済みに数える（実環境で確かめた）。
"""

from __future__ import annotations

import ipaddress
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.directory import Directory

IPAM_API = "2026-03-01"


class Addresses:
    def __init__(
        self, platform: Platform, arm: ArmClient, directory: Directory, *, remember: float = 60
    ) -> None:
        self._arm = arm
        self._directory = directory
        resources = naming.platform_resources(platform)
        self._pools_path = f"{resources['network_manager_id']}/ipamPools"
        # 払い出しの VNet が、アドレスをもらうプール。リージョンごとに 1 つ。
        self._vending_pools = {
            region: found["ipam_pools"]["landingzones"]["id"].lower()
            for region, found in resources["network_regions"].items()
        }
        self._remembered = TtlCache(remember)

    def forget(self) -> None:
        self._remembered.clear()

    def view(self, principal: Principal) -> dict[str, Any]:
        """プールと、割り当て。割り当ては、基盤のものと、この人が見られるサブスクリプションのものだけ。"""
        found = self._read()
        subscriptions = {subscription.id: subscription for subscription in self._directory.all()}
        visible = {subscription.id for subscription in self._directory.visible_to(principal)}
        shown = []
        for item in found["allocations"]:
            subscription = subscriptions.get(item["subscription_id"])
            shared = subscription is not None and subscription.kind == "platform"
            if principal.admin or shared or item["subscription_id"] in visible:
                name = subscription.display_name if subscription else item["subscription_id"]
                shown.append({**item, "subscription": name})
        return {
            "pools": found["pools"],
            "allocations": shown,
            # ほかの人のサブスクリプションへの割り当て。数だけを知らせる。
            "hidden": len(found["allocations"]) - len(shown),
            "reservations": found["reservations"],
            "regions": found["regions"],
        }

    def allocations(self) -> list[dict[str, Any]]:
        """VNet への割り当て。だれに見せてよいかは、呼ぶ側が決める（台帳）。"""
        found: list[dict[str, Any]] = self._read()["allocations"]
        return found

    def room(self) -> dict[str, dict[str, Any]]:
        """リージョンごとの、払い出しに使える空き。VNet の申請が、大きさを選ぶのに使う。"""
        regions: dict[str, dict[str, Any]] = self._read()["regions"]
        return regions

    def free(self) -> dict[str, list[str]]:
        """プールの範囲から、その中の空いている範囲。アドレスの予約の申請が、空きを確かめるのに使う。"""
        return {
            pool["prefixes"][0]: pool["free"]
            for pool in self._read()["pools"]
            if len(pool["prefixes"]) == 1
        }

    # --- 内部 -----------------------------------------------------------------

    def _read(self) -> dict[str, Any]:
        def load() -> dict[str, Any]:
            try:
                pools = list(self._arm.list(self._pools_path, IPAM_API))
            except ArmError as error:
                # ネットワークの管理が、まだない（接続用のスタックをデプロイしていない）。
                if error.status_code != 404:
                    raise
                pools = []
            with ThreadPoolExecutor(max_workers=8) as pool:
                details = list(pool.map(self._details, pools))
            described = [
                _pool(found, usage) for found, (usage, _) in zip(pools, details, strict=True)
            ]
            by_id = {found["id"].lower(): row for found, row in zip(pools, described, strict=True)}
            associated = [
                _associated(found["name"], item)
                for found, (_, items) in zip(pools, details, strict=True)
                for item in items
            ]
            associated.sort(key=lambda row: _order(row["prefixes"]))
            return {
                "pools": sorted(described, key=lambda row: _order(row["prefixes"])),
                "allocations": [row for row in associated if not row["reserved"]],
                "reservations": [row for row in associated if row["reserved"]],
                "regions": {
                    region: {
                        key: by_id[pool_id][key] for key in ("name", "available", "largest", "free")
                    }
                    for region, pool_id in self._vending_pools.items()
                    if pool_id in by_id
                },
            }

        found: dict[str, Any] = self._remembered.get("pools", load)
        return found

    def _details(self, pool: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """プール 1 つの、使用量と、結び付いたリソース（VNet と予約）。"""
        path = pool["id"]
        usage = self._arm.check(f"{path}/getPoolUsage", IPAM_API, {})
        associated = list(self._arm.query(f"{path}/listAssociatedResources", IPAM_API))
        return usage, associated


def _pool(pool: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
    properties = pool.get("properties", {})
    free = sorted(usage.get("availableAddressPrefixes") or [], key=_first)
    return {
        "name": pool["name"],
        "parent": properties.get("parentPoolName") or "",
        "description": properties.get("description") or "",
        "prefixes": sorted(properties.get("addressPrefixes") or [], key=_first),
        "total": int(usage.get("totalNumberOfIPAddresses") or 0),
        "allocated": int(usage.get("numberOfAllocatedIPAddresses") or 0),
        "reserved": int(usage.get("numberOfReservedIPAddresses") or 0),
        "available": int(usage.get("numberOfAvailableIPAddresses") or 0),
        "free": free,
        # いちばん大きい空きの、プレフィックス長。これより大きい VNet は、取れない。
        "largest": min((ipaddress.ip_network(prefix).prefixlen for prefix in free), default=None),
    }


def _associated(pool: str, item: dict[str, Any]) -> dict[str, Any]:
    resource_id = item["resourceId"]
    parts = resource_id.split("/")
    return {
        "pool": pool,
        "id": resource_id,
        "name": parts[-1],
        # 予約は、プールの下のリソース（staticCidrs）。VNet は、それぞれのサブスクリプションにある。
        "reserved": parts[-2].lower() == "staticcidrs",
        "description": item.get("description") or "",
        "subscription_id": parts[2] if len(parts) > 2 and parts[1] == "subscriptions" else "",
        "prefixes": sorted(item.get("addressPrefixes") or [], key=_first),
        "addresses": int(item.get("totalNumberOfIPAddresses") or 0),
        "since": item.get("createdAt") or "",
    }


def _first(prefix: str) -> tuple[int, int, int]:
    network = ipaddress.ip_network(prefix)
    return (network.version, int(network.network_address), network.prefixlen)


def _order(prefixes: list[str]) -> tuple[int, int, int]:
    """アドレスの若い順。同じ始まりなら、大きい範囲（親のプール）を先に。"""
    return _first(prefixes[0]) if prefixes else (0, 0, 0)
