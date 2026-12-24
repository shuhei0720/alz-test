"""ファイアウォールのルール（schemas/firewall-rules.schema.json の形）の決まり。

形（項目の名前と値の書き方）はスキーマが確かめる。ここでは、種類ごとに書ける項目の組み合わせと、
一覧の中での重なりを確かめる。Azure Firewall の形に直すのは modules/firewall-rules（Terraform）。
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from alzkit import naming
from alzkit.problems import Problem

APPLICATION_PROTOCOLS = frozenset({"Https", "Http"})
NETWORK_PROTOCOLS = frozenset({"TCP", "UDP", "ICMP", "Any"})

# 1 つのポリシーに置けるルールのまとまりの数（2022 年 7 月より後に作ったポリシー）。
# 共通ルールで 1 つ使い、残りを払い出しごとに 1 つずつ使う。
RULE_COLLECTION_GROUP_LIMIT = 90

_ADDRESS = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}(/[0-9]{1,2})?$")


def _bad_address(value: str) -> bool:
    if not _ADDRESS.fullmatch(value):
        return False  # サービスタグ（AzureMonitor など）
    try:
        ipaddress.IPv4Network(value)
    except ValueError:
        return True
    return False


def _bad_port(value: str) -> bool:
    if value == "*":
        return False
    numbers = [int(part) for part in value.split("-")]
    return any(not 1 <= number <= 65535 for number in numbers) or numbers != sorted(numbers)


def check_rules(
    rules: Sequence[Mapping[str, Any]], source: str, pointer: str, *, landing_zone: bool
) -> list[Problem]:
    """ルールの一覧を確かめる。`landing_zone` は、払い出しのルールか（共通ルールなら False）。"""
    problems: list[Problem] = []

    def problem(index: int, key: str, message: str, *, english: str) -> None:
        where = f"{pointer}/{index}" + (f"/{key}" if key else "")
        problems.append(Problem(source, where, message, english=english))

    seen: set[str] = set()
    for index, rule in enumerate(rules):
        if rule["name"] in seen:
            problem(
                index,
                "name",
                f"ルールの名前 '{rule['name']}' が重なっています",
                english=f"The rule name '{rule['name']}' is used more than once",
            )
        seen.add(rule["name"])
        inbound = rule.get("direction") == "inbound"
        protocols = set(rule.get("protocols", []))
        if "direction" in rule and not landing_zone:
            problem(
                index,
                "direction",
                "向きは、払い出しのルールだけに書きます",
                english="Write direction only in the rules of a landing zone",
            )
        if rule["type"] == "application":
            if inbound:
                problem(
                    index,
                    "direction",
                    "inbound は network のルールだけです",
                    english="inbound is only for network rules",
                )
            if not ({"fqdns", "fqdn_tags"} & rule.keys()):
                problem(
                    index,
                    "",
                    "application のルールには、fqdns か fqdn_tags を書いてください",
                    english="Write fqdns or fqdn_tags in an application rule",
                )
            if "addresses" in rule:
                problem(
                    index,
                    "addresses",
                    "application のルールの宛先は、名前（fqdns）で書きます",
                    english="Write the destinations of an application rule as names (fqdns)",
                )
            if any(port == "*" or "-" in port for port in rule.get("ports", [])):
                problem(
                    index,
                    "ports",
                    "application のルールのポートは、1 つずつ番号で書きます"
                    "（範囲と * は、network のルールだけ）",
                    english="Write each port of an application rule as a single number "
                    "(ranges and * are only for network rules)",
                )
            if protocols - APPLICATION_PROTOCOLS:
                problem(
                    index,
                    "protocols",
                    "application のプロトコルは Https か Http です",
                    english="The protocols of an application rule must be Https or Http",
                )
        else:
            if not protocols:
                problem(
                    index,
                    "protocols",
                    "network のルールには、プロトコルを書いてください",
                    english="Write the protocols in a network rule",
                )
            elif protocols - NETWORK_PROTOCOLS:
                problem(
                    index,
                    "protocols",
                    "network のプロトコルは TCP、UDP、ICMP、Any です",
                    english="The protocols of a network rule must be TCP, UDP, ICMP or Any",
                )
            if "ports" not in rule:
                problem(
                    index,
                    "ports",
                    "network のルールには、ポートを書いてください（すべては *）",
                    english="Write the ports in a network rule (* for all)",
                )
            if "fqdn_tags" in rule:
                problem(
                    index,
                    "fqdn_tags",
                    "FQDN タグは application のルールだけです",
                    english="FQDN tags are only for application rules",
                )
            if inbound:
                if {"addresses", "fqdns"} & rule.keys():
                    problem(
                        index,
                        "",
                        "inbound の宛先は、この払い出しの VNet です（宛先は書きません）",
                        english="The destination of an inbound rule is the VNet of this landing "
                        "zone (do not write destinations)",
                    )
            elif not ({"addresses", "fqdns"} & rule.keys()):
                problem(
                    index,
                    "",
                    "network のルールには、addresses か fqdns を書いてください",
                    english="Write addresses or fqdns in a network rule",
                )
        if landing_zone and "sources" in rule and not inbound:
            problem(
                index,
                "sources",
                "outbound の送信元は、この払い出しの VNet です（送信元は inbound だけに書きます）",
                english="The source of an outbound rule is the VNet of this landing zone "
                "(write sources only in inbound rules)",
            )
        if landing_zone and inbound and "sources" not in rule:
            problem(
                index,
                "sources",
                "inbound のルールには、送信元を書いてください",
                english="Write the sources in an inbound rule",
            )
        for key in ("sources", "addresses"):
            for item, value in enumerate(rule.get(key, [])):
                if _bad_address(value):
                    problems.append(
                        Problem(
                            source,
                            f"{pointer}/{index}/{key}/{item}",
                            f"'{value}' は CIDR ではありません",
                            english=f"'{value}' is not a CIDR",
                        )
                    )
        for item, value in enumerate(rule.get("ports", [])):
            if _bad_port(value):
                problems.append(
                    Problem(
                        source,
                        f"{pointer}/{index}/ports/{item}",
                        f"'{value}' は 1〜65535 のポート、小さい順の範囲、* のどれかにしてください",
                        english=f"Make '{value}' a port from 1 to 65535, a range in ascending "
                        "order, or *",
                    )
                )
    return problems


def rule_collection_groups(landing_zones: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    """リージョンごとに、ルールのまとまりを持つ払い出し。

    ルールを書いた corp の払い出しと、AI ワークロード用の VNet（基盤がルールを足す）。
    """
    found: dict[str, list[str]] = {}
    for name, definition in landing_zones.items():
        if definition.get("management_group") != naming.HUB_CONNECTED_GROUP:
            continue
        for region, network in definition.get("networks", {}).items():
            if definition.get("firewall_rules") or network.get("ai"):
                found.setdefault(region, []).append(name)
    return found


def check_rule_collection_limit(
    landing_zones: Mapping[str, Mapping[str, Any]], source_of: Mapping[str, str]
) -> Iterable[Problem]:
    """ポリシー 1 つに置けるルールのまとまりの数を、超えないこと。"""
    for region, names in sorted(rule_collection_groups(landing_zones).items()):
        if len(names) + 1 > RULE_COLLECTION_GROUP_LIMIT:
            last = sorted(names)[-1]
            yield Problem(
                source_of[last],
                "/firewall_rules",
                f"{region} のファイアウォールのポリシーに置ける払い出しのルールは "
                f"{RULE_COLLECTION_GROUP_LIMIT - 1} 件までです（{len(names)} 件あります）",
                english=f"The firewall policy in {region} can hold the rules of up to "
                f"{RULE_COLLECTION_GROUP_LIMIT - 1} landing zones (there are {len(names)})",
            )
