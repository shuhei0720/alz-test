from __future__ import annotations

import datetime
from typing import Any

import httpx
import pytest

from alzkit import models
from alzkit.arm import ArmClient
from alzkit.config import AgentModel, Price

from .conftest import FakeCredential

TODAY = datetime.date(2026, 12, 19)
PRICE = Price(input=159.095, cached_input=7.95475, cache_write=198.86875, output=795.475)
TERRA = AgentModel(name="gpt-6.1-terra", version="2026-10-26", capacity=100, price=PRICE)
RETAIL = {
    "61terra": {
        "input": {159.095},
        "cached_input": {7.95475},
        "cache_write": {198.86875},
        "output": {795.475},
    }
}


def offered(name: str, version: str, *, retires: str = "2027-10-26", ga: bool = True):
    return models.Offered(name, version, ga, datetime.date.fromisoformat(retires))


def texts(found: list[models.Finding]) -> list[str]:
    return [f"{item.model}: {item.text}" for item in found]


def catalog_item(name: str, version: str, status: str, sku: str = "GlobalStandard") -> dict:
    return {
        "kind": "OpenAI",
        "model": {
            "name": name,
            "version": version,
            "lifecycleStatus": status,
            "skus": [{"name": sku, "deprecationDate": "2027-10-26T00:00:00Z"}],
        },
    }


@pytest.mark.req("NFR-OPS-09")
def test_nothing_to_report_while_the_pinned_version_is_current() -> None:
    """固定している版が最新で、廃止まで 90 日以上あり、単価が小売価格と同じなら、知らせないこと。"""
    catalog = [offered("gpt-6.1-terra", "2026-10-26"), offered("gpt-6-luna", "2026-09-22")]

    assert models.check([TERRA], catalog, RETAIL, TODAY) == []


@pytest.mark.req("NFR-OPS-09")
def test_a_newer_generally_available_version_is_reported() -> None:
    """同じモデルに、一般提供の新しい版が出たら知らせること。プレビューの版は知らせないこと。"""
    catalog = [
        offered("gpt-6.1-terra", "2026-10-26"),
        offered("gpt-6.1-terra", "2027-01-15"),
        offered("gpt-6.1-terra", "2027-02-01", ga=False),
    ]

    assert texts(models.check([TERRA], catalog, RETAIL, TODAY)) == [
        "gpt-6.1-terra: 新しい版 2027-01-15 があります（いまは 2026-10-26）"
    ]


@pytest.mark.req("NFR-OPS-09")
def test_a_successor_in_the_same_family_is_reported() -> None:
    """同じ系統（名前の最後の語）で番号の大きいモデルが出たら、後継として知らせること。"""
    catalog = [
        offered("gpt-6.1-terra", "2026-10-26"),
        offered("gpt-6.2-terra", "2026-12-01"),
        offered("gpt-6.10-terra", "2026-12-15"),
        offered("gpt-6.3-sol", "2026-12-11"),
        offered("gpt-6-terra", "2026-08-01"),
        offered("gpt-6.4-terra", "2026-12-18", ga=False),
    ]

    assert texts(models.check([TERRA], catalog, RETAIL, TODAY)) == [
        "gpt-6.1-terra: 後継のモデルがあります: gpt-6.10-terra、gpt-6.2-terra"
    ]


@pytest.mark.req("NFR-OPS-09")
def test_retirement_within_90_days_is_reported() -> None:
    """固定している版の廃止まで 90 日を切ったら、知らせること。"""
    soon = TODAY + datetime.timedelta(days=89)
    later = TODAY + datetime.timedelta(days=90)

    assert texts(
        models.check(
            [TERRA], [offered(TERRA.name, TERRA.version, retires=soon.isoformat())], RETAIL, TODAY
        )
    ) == [f"gpt-6.1-terra: 版 2026-10-26 は {soon.isoformat()} に廃止されます"]
    assert (
        models.check(
            [TERRA], [offered(TERRA.name, TERRA.version, retires=later.isoformat())], RETAIL, TODAY
        )
        == []
    )


@pytest.mark.req("NFR-OPS-09")
def test_a_version_that_is_no_longer_offered_is_reported() -> None:
    """固定している版が、Global Standard の一覧から消えたら知らせること。"""
    assert texts(models.check([TERRA], [], RETAIL, TODAY)) == [
        "gpt-6.1-terra: 版 2026-10-26 が、Global Standard にありません"
    ]


@pytest.mark.req("FR-AGT-13")
def test_prices_that_differ_from_the_retail_price_are_reported() -> None:
    """利用の上限を数える単価が、小売価格と違えば知らせること。決まらないものも知らせること。"""
    retail = {
        "61terra": {
            "input": {160.0},
            "cached_input": {7.95475, 8.0},
            "output": {795.475},
        }
    }
    catalog = [offered(TERRA.name, TERRA.version)]

    assert texts(models.check([TERRA], catalog, retail, TODAY)) == [
        "gpt-6.1-terra: input の単価が違います（設定 159.095 円、小売価格 160.0 円）",
        "gpt-6.1-terra: 小売価格の cached_input の単価が、1 つに決まりません",
        "gpt-6.1-terra: 小売価格の cache_write の単価が、1 つに決まりません",
    ]
    assert texts(models.check([TERRA], catalog, {}, TODAY)) == [
        "gpt-6.1-terra: 小売価格が見つかりません"
    ]


def test_meter_names_are_matched_however_they_are_spelled() -> None:
    """メーターの名前の書き方は揃っていない（6.1-sol、61 terra、ShortCo、ShCo）。

    どれも同じに読むこと。
    """
    items = [
        ("6-luna ShortCo Inp Std Gl 1M Tokens", 15.9095),
        ("61 terra ShortCo Opt std Gl 1M Tokens", 795.475),
        ("6.1-sol ShortCo Cd Inp Std Gl 1M Tokens", 15.9095),
        ("6.2-sol ShCo Cd Wr Std Gl 1M Tokens", 397.7375),
        # 長いコンテキスト、12 時間のキャッシュ、データゾーンなどは使わない。
        ("6-luna LongCo Inp Std Gl 1M Tokens", 31.819),
        ("61 terra ShortCo CdWr12h Std Gl 1M Tokens", 300.0),
        ("6-luna ShortCo Inp PP Gl 1M Tokens", 1.0),
    ]
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        page = [
            {"meterName": name, "retailPrice": price, "type": "Consumption"}
            for name, price in items
        ]
        if "$skip" in str(request.url):
            return httpx.Response(200, json={"Items": page[4:], "NextPageLink": None})
        return httpx.Response(
            200, json={"Items": page[:4], "NextPageLink": f"{models.RETAIL_PRICES_URL}?$skip=4"}
        )

    prices = models.retail_prices("japaneast", transport=httpx.MockTransport(handle))

    assert prices == {
        "6luna": {"input": {15.9095}},
        "61terra": {"output": {795.475}},
        "61sol": {"cached_input": {15.9095}},
        "62sol": {"cache_write": {397.7375}},
    }
    first = seen[0].url.params
    assert first["currencyCode"] == "'JPY'"
    assert "armRegionName eq 'japaneast'" in first["$filter"]
    assert [models.meter_model(name) for name in ("gpt-6-luna", "gpt-6.1-terra")] == [
        "6luna",
        "61terra",
    ]


def test_the_retail_price_api_is_retried_when_it_is_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    """小売価格の API が 429 を返したら、待ってやり直すこと。"""
    waits: list[float] = []
    monkeypatch.setattr(models.time, "sleep", waits.append)
    answers = iter(
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json={"Items": [], "NextPageLink": None}),
        ]
    )

    prices = models.retail_prices(
        "japaneast", transport=httpx.MockTransport(lambda request: next(answers))
    )

    assert prices == {}
    assert waits == [2.0]


def test_the_catalog_keeps_one_entry_per_version_on_global_standard() -> None:
    """モデルの一覧は、同じ版が何度も出る。

    版ごとに 1 つにし、Global Standard のないものは除くこと。
    """
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        value: list[dict[str, Any]] = [
            catalog_item("gpt-6.1-terra", "2026-10-26", "GenerallyAvailable"),
            catalog_item("gpt-6.1-terra", "2026-10-26", "GenerallyAvailable"),
            catalog_item("gpt-6.4-terra", "2026-12-18", "Preview"),
            catalog_item("gpt-6-luna", "2026-09-22", "GenerallyAvailable", sku="Standard"),
        ]
        return httpx.Response(200, json={"value": value})

    with ArmClient(FakeCredential(), transport=httpx.MockTransport(handle)) as arm:
        found = models.offered(arm, "00000000-0000-0000-0000-000000000000", "japaneast")

    assert found == [
        models.Offered("gpt-6.1-terra", "2026-10-26", True, datetime.date(2027, 10, 26)),
        models.Offered("gpt-6.4-terra", "2026-12-18", False, datetime.date(2027, 10, 26)),
    ]
    assert seen == [
        "/subscriptions/00000000-0000-0000-0000-000000000000/providers/"
        "Microsoft.CognitiveServices/locations/japaneast/models"
    ]
