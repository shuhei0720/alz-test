"""払い出した VNet の、Azure でのいまの様子。サブネットの申請を、出す前に確かめるのに使う。

サブネットは、作った後は利用者に任せている（stacks/landing-zones/network.tf）。利用者が、中に
リソースを置いたり、自分でサブネットを足したりする。定義（YAML）だけでは、消してよいか、
足すサブネットが入るかが分からないので、Azure の VNet を読んで確かめる。
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import amba, naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal.directory import Directory
from alzportal.i18n import t

NETWORK_API = "2026-03-01"

# 払い出しのネットワークのリソースグループにある、すべてのリソース。{groups} に、リソースグループの
# ID（小文字）を並べる。先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
GROUP_RESOURCES_QUERY = """// alzportal:network-group-resources
resources
| extend group_id = tolower(strcat('/subscriptions/', subscriptionId,
                                   '/resourceGroups/', resourceGroup))
| where group_id in ({groups})
| project id, name, type = tolower(type), group_id, tags"""

# サブネットの中で、使われていることを表す項目。どれかがあると、Azure はサブネットを消せない。
_USES = (
    "ipConfigurations",
    "privateEndpoints",
    "serviceAssociationLinks",
    "resourceNavigationLinks",
    "applicationGatewayIPConfigurations",
    "ipConfigurationProfiles",
)


@dataclass(frozen=True)
class Placed:
    """払い出しのネットワークのリソースグループに、利用者が置いたリソース。"""

    landing_zone: str
    resource_group: str
    name: str
    type: str
    id: str


class Spokes:
    def __init__(self, platform: Platform, arm: ArmClient, directory: Directory) -> None:
        self._platform = platform
        self._arm = arm
        self._directory = directory

    def virtual_network(
        self, name: str, definition: Mapping[str, Any], region: str
    ) -> dict[str, Any] | None:
        """払い出しの、そのリージョンの VNet。まだないとき（適用の前、基盤がないとき）は None。

        読めないときは、`ArmError` を投げる。
        """
        subscription = definition.get("subscription_id") or next(
            (item.id for item in self._directory.all() if item.landing_zone == name), None
        )
        if not subscription:
            return None
        found = naming.landing_zone(self._platform, name, definition, subscription)["networks"]
        if region not in found:
            return None
        return self._arm.get_or_none(found[region]["virtual_network_id"], NETWORK_API)

    def placed(self) -> list[Placed]:
        """払い出しのネットワークのリソースグループにある、基盤が作ったもの以外のリソース。

        基盤を消すと、払い出しのスタックが、このリソースグループを中のものごと消す
        （stacks/landing-zones/network.tf）。消す前に、基盤管理者に見せる。基盤が作ったもの
        （VNet、NSG、経路表）と、AMBA のポリシーが作ったアラートのルールは、数えない。
        読めないときは、`ArmError` を投げる。
        """
        subscriptions = {
            item.landing_zone: item.id for item in self._directory.all() if item.landing_zone
        }
        groups: dict[str, str] = {}
        made: set[str] = set()
        for name, definition in sorted(self._directory.definitions().items()):
            subscription = definition.get("subscription_id") or subscriptions.get(name)
            if not subscription:
                continue
            found = naming.landing_zone(self._platform, name, definition, subscription)
            for network in found["networks"].values():
                groups[network["resource_group_id"].lower()] = name
                made |= {network[key].lower() for key in _MADE}
        if not groups:
            return []
        query = GROUP_RESOURCES_QUERY.format(groups=", ".join(repr(group) for group in groups))
        found = [
            Placed(
                landing_zone=groups[row["group_id"]],
                resource_group=row["group_id"].rsplit("/", 1)[-1],
                name=row["name"],
                type=row["type"],
                id=row["id"],
            )
            for row in self._directory.graph(query)
            if row["id"].lower() not in made
            and not amba.made_by_amba(row)
            and row["group_id"] in groups
        ]
        return sorted(found, key=lambda item: (item.landing_zone, item.resource_group, item.id))


# 払い出しのスタックが、ネットワークのリソースグループに作るもの（naming.landing_zone の項目）。
_MADE = ("virtual_network_id", "security_group_id", "route_table_id")


def in_use(network: Mapping[str, Any], subnet: str) -> str:
    """サブネットを使っているもの（人が読める形）。使われていなければ空文字。"""
    for found in network.get("properties", {}).get("subnets", []):
        if found["name"].lower() != subnet.lower():
            continue
        properties = found.get("properties", {})
        counts = {key: len(properties.get(key) or []) for key in _USES}
        parts = [label.format(count=counts[key]) for key, label in _labels().items() if counts[key]]
        return t("、", ", ").join(parts)
    return ""


def _labels() -> dict[str, str]:
    return {
        "ipConfigurations": t("IP 構成（NIC など）{count} 個", "{count} IP configurations (NICs)"),
        "privateEndpoints": t("プライベートエンドポイント {count} 個", "{count} private endpoints"),
        "serviceAssociationLinks": t(
            "サービスとの関連付け {count} 個", "{count} service association links"
        ),
        "resourceNavigationLinks": t(
            "リソースからのリンク {count} 個", "{count} resource navigation links"
        ),
        "applicationGatewayIPConfigurations": t(
            "Application Gateway の IP 構成 {count} 個",
            "{count} Application Gateway IP configurations",
        ),
        "ipConfigurationProfiles": t(
            "IP 構成のプロファイル {count} 個", "{count} IP configuration profiles"
        ),
    }


def free_space(network: Mapping[str, Any]) -> list[ipaddress.IPv4Network]:
    """VNet の範囲のうち、どのサブネットにも使われていない範囲。

    利用者が作ったサブネットも、使っている範囲に数える。
    """
    properties = network.get("properties", {})
    spaces = [
        ipaddress.ip_network(prefix)
        for prefix in properties.get("addressSpace", {}).get("addressPrefixes") or []
    ]
    free = list(ipaddress.collapse_addresses(space for space in spaces if space.version == 4))
    for subnet in properties.get("subnets", []):
        found = subnet.get("properties", {})
        prefixes = found.get("addressPrefixes") or (
            [found["addressPrefix"]] if found.get("addressPrefix") else []
        )
        for prefix in prefixes:
            used = ipaddress.ip_network(prefix)
            if used.version == 4:
                free = without(free, used)
    return free


def fits(free: Iterable[ipaddress.IPv4Network], sizes: Iterable[int]) -> bool:
    """この大きさ（プレフィックス長）の範囲が、すべて空きに入るか。"""
    return take(free, sizes) is not None


def take(
    free: Iterable[ipaddress.IPv4Network], sizes: Iterable[int]
) -> list[ipaddress.IPv4Network] | None:
    """この大きさ（プレフィックス長）の範囲を、空きから取った残り。入らなければ None。

    範囲は、大きさにそろった区切りから取る。大きいものから、入るうちでいちばん小さい空きに入れる
    （区切りがそろっているので、これで入らなければ、どう並べても入らない）。
    """
    blocks = list(free)
    for size in sorted(sizes):
        candidates = [block for block in blocks if block.prefixlen <= size]
        if not candidates:
            return None
        block = max(candidates, key=lambda found: (found.prefixlen, -int(found.network_address)))
        blocks.remove(block)
        taken = next(block.subnets(new_prefix=size))
        blocks += list(block.address_exclude(taken))
    return blocks


def without(
    free: Iterable[ipaddress.IPv4Network], used: ipaddress.IPv4Network
) -> list[ipaddress.IPv4Network]:
    """空きから、決まった範囲（アドレスの予約など）を除いた残り。"""
    kept: list[ipaddress.IPv4Network] = []
    for block in free:
        if used.supernet_of(block):
            continue
        if block.supernet_of(used):
            kept += list(block.address_exclude(used))
        else:
            kept.append(block)
    return kept


def largest(free: Iterable[ipaddress.IPv4Network]) -> int | None:
    """いちばん大きい空きの、プレフィックス長。空きがなければ None。"""
    return min((block.prefixlen for block in free), default=None)
