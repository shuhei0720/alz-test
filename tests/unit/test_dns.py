"""Private DNS ゾーンの名前の決まり（alzkit.dns）。"""

from __future__ import annotations

import re

import pytest

from alzkit import config, dns
from alzkit.paths import RepoPaths

JAPANESE = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")


@pytest.mark.req("FR-NET-17")
@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("shop.internal", "shop.internal", True),
        ("Shop.Internal", "shop.internal", True),
        ("app.shop.internal", "shop.internal", True),
        ("shop.internal", "app.shop.internal", True),
        ("shop.internal", "myshop.internal", False),
        ("shop.internal", "sales.internal", False),
        ("blob.core.windows.net", "privatelink.blob.core.windows.net", True),
    ],
)
def test_names_overlap_when_one_sits_under_the_other(
    first: str, second: str, expected: bool
) -> None:
    assert dns.overlaps(first, second) is expected


@pytest.mark.req("FR-NET-17")
def test_custom_zone_problems_name_the_reason() -> None:
    def problem(name: str, **taken: str) -> str | None:
        return dns.custom_zone_problem(
            name,
            suffixes=["internal", "contoso.example"],
            shared=["privatelink.blob.core.windows.net"],
            taken={zone.replace("_", "."): owner for zone, owner in taken.items()},
        )

    assert problem("shop.internal") is None
    assert problem("app.shop.contoso.example") is None
    assert "次のどれかの下" in (problem("shop.example.com") or "")
    # 末尾そのものは、その下ではない。
    assert problem("contoso.example") is not None
    assert "privatelink" in (problem("privatelink.shop.internal") or "")
    assert "sales に同じ名前" in (problem("shop.internal", shop_internal="sales") or "")
    assert "sales のゾーン shop.internal と重なります" in (
        problem("app.shop.internal", shop_internal="sales") or ""
    )
    assert "末尾が、基盤の設定" in (
        dns.custom_zone_problem("shop.internal", suffixes=[], shared=[], taken={}) or ""
    )


@pytest.mark.parametrize(
    ("name", "suffixes", "taken"),
    [
        ("privatelink.shop.internal", ["internal"], {}),
        ("shop.internal", [], {}),
        ("shop.example.com", ["internal"], {}),
        ("blob.core.windows.net", ["windows.net"], {}),
        ("shop.internal", ["internal"], {"shop.internal": "sales"}),
        ("app.shop.internal", ["internal"], {"shop.internal": "sales"}),
    ],
)
def test_custom_zone_problems_are_also_told_in_english(
    name: str, suffixes: list[str], taken: dict[str, str]
) -> None:
    """ポータルの画面に出す英語（ADR-0048）。言語を選ばなければ、日本語。"""
    shared = ["privatelink.blob.core.windows.net"]

    japanese = dns.custom_zone_problem(name, suffixes=suffixes, shared=shared, taken=taken)
    english = dns.custom_zone_problem(
        name, suffixes=suffixes, shared=shared, taken=taken, language="en"
    )

    assert japanese is not None and JAPANESE.search(japanese)
    assert english is not None and not JAPANESE.search(english)


@pytest.mark.req("FR-NET-09")
def test_shared_zones_take_the_primary_region(repo: RepoPaths) -> None:
    """共有のゾーンの名前の、リージョンの部分を、主リージョンの名前と略号に置き換えること。"""
    platform = config.load(repo.config)
    names = dns.shared_zone_names(repo.config, platform.primary_region.name)

    assert "privatelink.japaneast.azmk8s.io" in names
    assert "privatelink.jpe.backup.windowsazure.com" in names
    assert not [name for name in names if "{" in name]
    assert len(names) == len(set(names))


@pytest.mark.req("FR-VND-06")
def test_shared_zones_hold_what_the_agent_service_resolves(repo: RepoPaths) -> None:
    """AI 用の VNet は、共有のゾーンに直接リンクして、Agent Service の名前を引く（ADR-0045）。"""
    platform = config.load(repo.config)
    names = set(dns.shared_zone_names(repo.config, platform.primary_region.name))

    assert {
        "privatelink.cognitiveservices.azure.com",
        "privatelink.openai.azure.com",
        "privatelink.services.ai.azure.com",
        "privatelink.search.windows.net",
        "privatelink.documents.azure.com",
        "privatelink.blob.core.windows.net",
    } <= names
