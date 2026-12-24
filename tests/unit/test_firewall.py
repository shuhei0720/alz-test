"""ファイアウォールのルールの決まり（alzkit.firewall）。"""

from __future__ import annotations

from typing import Any

import pytest

from alzkit import firewall

OUTBOUND_WEB = {
    "name": "shop-api",
    "description": "決済の API",
    "type": "application",
    "fqdns": ["api.pay.example.com"],
}
OUTBOUND_PORT = {
    "name": "smtp",
    "description": "メールの送信",
    "type": "network",
    "protocols": ["TCP"],
    "fqdns": ["smtp.example.com"],
    "ports": ["587"],
}
INBOUND = {
    "name": "from-onprem",
    "description": "オンプレミスからの HTTPS",
    "type": "network",
    "direction": "inbound",
    "sources": ["192.168.0.0/16"],
    "protocols": ["TCP"],
    "ports": ["443"],
}


def _messages(*rules: dict[str, Any], landing_zone: bool = True) -> list[str]:
    return [
        f"{problem.location} {problem.message}"
        for problem in firewall.check_rules(
            list(rules), "config/x.yaml", "/firewall_rules", landing_zone=landing_zone
        )
    ]


@pytest.mark.req("FR-NET-18")
def test_rules_of_each_kind_pass() -> None:
    assert _messages(OUTBOUND_WEB, OUTBOUND_PORT, INBOUND) == []
    common = {**OUTBOUND_PORT, "sources": ["10.0.0.0/8"]}
    assert _messages(common, landing_zone=False) == []


@pytest.mark.req("FR-NET-18")
@pytest.mark.parametrize(
    ("rule", "location", "words"),
    [
        # application は名前で書き、Https か Http だけ。受け付けるのは outbound だけ。
        ({**OUTBOUND_WEB, "fqdns": None}, "/0", "fqdns か fqdn_tags"),
        ({**OUTBOUND_WEB, "addresses": ["10.0.0.1"]}, "/0/addresses", "名前"),
        ({**OUTBOUND_WEB, "protocols": ["TCP"]}, "/0/protocols", "Https か Http"),
        ({**OUTBOUND_WEB, "direction": "inbound", "sources": ["10.0.0.0/8"]}, "/0/direction", ""),
        # application のポートは 1 つずつ（Azure Firewall は、範囲と * を受け付けない）。
        ({**OUTBOUND_WEB, "ports": ["8000-8080"]}, "/0/ports", "1 つずつ"),
        ({**OUTBOUND_WEB, "ports": ["*"]}, "/0/ports", "1 つずつ"),
        # network はプロトコルとポートが要り、宛先が要る。FQDN タグは使えない。
        ({**OUTBOUND_PORT, "protocols": None}, "/0/protocols", "プロトコル"),
        ({**OUTBOUND_PORT, "protocols": ["Https"]}, "/0/protocols", "TCP"),
        ({**OUTBOUND_PORT, "ports": None}, "/0/ports", "*"),
        ({**OUTBOUND_PORT, "fqdns": None}, "/0", "addresses か fqdns"),
        ({**OUTBOUND_PORT, "fqdn_tags": ["WindowsUpdate"]}, "/0/fqdn_tags", ""),
        # 払い出しの outbound の送信元は、その払い出しの VNet（書けない）。
        ({**OUTBOUND_PORT, "sources": ["10.0.0.0/8"]}, "/0/sources", "VNet"),
        # 払い出しの inbound は、送信元が要り、宛先は書けない（その払い出しの VNet）。
        ({**INBOUND, "sources": None}, "/0/sources", "送信元"),
        ({**INBOUND, "addresses": ["10.1.0.0/24"]}, "/0", "宛先"),
        # 値の書き方。
        ({**OUTBOUND_PORT, "fqdns": None, "addresses": ["10.0.0.300"]}, "/0/addresses/0", "CIDR"),
        ({**INBOUND, "sources": ["10.0.0.1/24"]}, "/0/sources/0", "CIDR"),
        ({**OUTBOUND_PORT, "ports": ["0"]}, "/0/ports/0", "65535"),
        ({**OUTBOUND_PORT, "ports": ["9000-8000"]}, "/0/ports/0", "小さい順"),
    ],
)
def test_wrong_rules_name_the_place_and_the_reason(
    rule: dict[str, Any], location: str, words: str
) -> None:
    rule = {key: value for key, value in rule.items() if value is not None}
    messages = _messages(rule)

    assert any(
        message.startswith(f"/firewall_rules{location} ") and words in message
        for message in messages
    ), messages


@pytest.mark.req("FR-NET-18")
def test_service_tags_are_accepted_as_addresses() -> None:
    rule = {**OUTBOUND_PORT, "fqdns": None, "addresses": ["AzureMonitor", "10.0.0.0/24"]}
    assert _messages({key: value for key, value in rule.items() if value is not None}) == []


@pytest.mark.req("FR-NET-18")
def test_common_rules_have_no_direction_and_names_are_unique() -> None:
    assert any("/0/direction" in message for message in _messages(INBOUND, landing_zone=False))
    assert any(
        "/1/name" in message and "重なって" in message
        for message in _messages(OUTBOUND_WEB, OUTBOUND_WEB)
    )


@pytest.mark.req("FR-NET-18")
def test_one_policy_holds_a_limited_number_of_landing_zone_rules() -> None:
    def zone(**changes: Any) -> dict[str, Any]:
        return {
            "management_group": "corp",
            "networks": {"japaneast": {"size": 24}},
            "firewall_rules": [OUTBOUND_WEB],
            **changes,
        }

    limit = firewall.RULE_COLLECTION_GROUP_LIMIT - 1  # 1 つは共通ルール
    zones = {f"lz{index:03}": zone() for index in range(limit)}
    # ルールのない払い出しと、corp でない払い出しは、まとまりを使わない。
    zones["quiet"] = zone(firewall_rules=[])
    zones["web"] = zone(management_group="online")
    # ほかのリージョンは、別のポリシー。
    zones["west"] = zone(networks={"japanwest": {"size": 24}})
    sources = {name: f"config/landing-zones/{name}.yaml" for name in [*zones, "over"]}

    # AI ワークロード用の VNet は、ルールを書かなくても、基盤のルールでまとまりを使う。
    zones["agents"] = zone(firewall_rules=[], networks={"japanwest": {"size": 21, "ai": True}})
    sources["agents"] = "config/landing-zones/agents.yaml"

    assert list(firewall.check_rule_collection_limit(zones, sources)) == []
    assert firewall.rule_collection_groups(zones)["japanwest"] == ["west", "agents"]

    zones["over"] = zone()
    problems = list(firewall.check_rule_collection_limit(zones, sources))
    assert [problem.source for problem in problems] == ["config/landing-zones/over.yaml"]
    assert "japaneast" in problems[0].message
