"""予約の購入の申請。買い足すだけのフォーム、受け付けるときの概算と上限、選べる SKU。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit import schema
from alzkit.arm import ArmClient, ArmError
from alzkit.paths import RepoPaths
from alzportal import demo
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.demo_purchases import PRODUCTS
from alzportal.forms import Forms, Invalid
from alzportal.prices import GLOBAL_TYPES, REGIONAL_TYPES, Prices, Unsupported
from alzportal.records import REQUEST
from alzportal.request_kinds import KINDS
from alzportal.requests import Requests
from alzportal.vault import jwk

from .conftest import sign_in

SATO = BY_KEY["sato"].principal
KIND = {kind.key: kind for kind in KINDS}
BOUGHT = LANDING_ZONES["sales-portal"]["purchases"]
REASON = "推論の負荷が読めるようになったので、従量課金より安い予約にしたい。"
PTU = {
    "name": "chat-ptu",
    "resource_type": "OpenAIPTU",
    "sku": "openai_provisioned_managed_global",
    "location": "japaneast",
    "quantity": 5,
    "term": "P1M",
    "billing": "upfront",
    "reason": "問い合わせの回答の生成に使う。1 か月の負荷を見て、続けるかを決める。",
}
FABRIC = {
    "name": "lake",
    "resource_type": "FabricCapacity",
    "sku": "fabric_capacity_cu_hour",
    "location": "japaneast",
    "quantity": 2,
    "term": "P1Y",
    "billing": "monthly",
    "reason": "分析の基盤を、1 年は止めずに動かす。",
}
DEFENDER = {
    "name": "defender",
    "resource_type": "MDC",
    "sku": "mdc_25000_mdc_commit_units",
    "quantity": 1,
    "term": "P1Y",
    "billing": "upfront",
    "reason": "Defender for Cloud の 1 年分を、前もって買う。",
}


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _price(sku: str, term: str) -> float:
    return next(product.prices[term] for product in PRODUCTS if product.sku == sku)


# --- フォーム -------------------------------------------------------------


@pytest.mark.req("FR-VND-10")
def test_purchase_form_adds_and_never_shows_what_was_bought(requests: Requests) -> None:
    form = requests.form("purchase", "sales-portal")

    # 買ったものは、フォームに入れず、見せるだけ。
    assert form["value"] == {}
    assert form["existing"] == {"purchases": BOUGHT}
    item = form["schema"]["properties"]["purchases"]["items"]["properties"]
    assert item["location"]["enum"] == ["japaneast", "japanwest"]


@pytest.mark.req("FR-VND-10")
def test_purchase_is_added_after_what_was_bought(forms: Forms) -> None:
    current = LANDING_ZONES["sales-portal"]

    merged = forms.merged(KIND["purchase"], current, {"purchases": [PTU]})

    assert merged["purchases"] == [*BOUGHT, PTU]
    # 足すものがなければ、何も変わらない。
    assert forms.merged(KIND["purchase"], current, {}) == current


@pytest.mark.req("FR-VND-10")
def test_problems_point_at_the_added_purchase(forms: Forms) -> None:
    current = LANDING_ZONES["sales-portal"]
    tokyo = {**PTU, "location": "japaneast"}
    definition = forms.merged(KIND["purchase"], current, {"purchases": [tokyo, BOUGHT[0]]})

    problems = forms.problems(KIND["purchase"], "sales-portal", definition, current)

    # 名前の重なりは、一覧の位置で知らせる。
    assert problems == [{"location": "/purchases", "message": "名前 'web-vms' が重複しています"}]


@pytest.mark.req("FR-VND-10")
def test_kinds_without_a_region_refuse_one(forms: Forms) -> None:
    with pytest.raises(Invalid) as raised:
        forms.accepted(KIND["purchase"], {"purchases": [{**DEFENDER, "location": "japaneast"}]})

    assert raised.value.problems == [
        {"location": "/purchases/0/location", "message": "この種類では、書けません"}
    ]


def test_kinds_of_purchase_match_the_schema(repo: RepoPaths) -> None:
    purchase = schema.load_schemas(repo.schemas)["landing-zone.schema.json"]["$defs"]["purchase"]

    assert set(purchase["properties"]["resource_type"]["enum"]) == {
        *REGIONAL_TYPES,
        *GLOBAL_TYPES,
    }
    assert purchase["allOf"][0]["if"]["properties"]["resource_type"]["enum"] == list(GLOBAL_TYPES)


# --- 受け付ける -----------------------------------------------------------


@pytest.mark.req("FR-VND-10")
def test_purchase_request_carries_the_estimate(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    found = requests.submit(SATO, "purchase", "sales-portal", {"purchases": [PTU]}, REASON)

    amount = _price(PTU["sku"], "P1M") * 5
    assert found.estimate is not None
    assert (found.estimate.total, found.estimate.limit) == (amount, 300000)
    assert [(item.name, item.amount) for item in found.estimate.items] == [("chat-ptu", amount)]
    # 金額は、記録と PR の本文にもある。
    row = next(row for row in table.rows if row.get("RowKey") == found.id)
    assert json.loads(row["Estimate"])["total"] == amount
    (pull,) = hub.pulls.values()
    assert f"{amount:,.0f} JPY" in pull["body"]
    assert "`chat-ptu`" in pull["body"]
    assert next(change.after for change in found.changes).startswith("名前: chat-ptu")


@pytest.mark.req("FR-VND-10")
def test_purchase_over_the_limit_is_refused_before_the_pull_request(
    requests: Requests, hub: DemoGitHub
) -> None:
    with pytest.raises(Invalid) as raised:
        requests.submit(SATO, "purchase", "sales-portal", {"purchases": [FABRIC]}, REASON)

    (problem,) = raised.value.problems
    assert problem["location"] == "/purchases"
    assert "上限（300,000 JPY）を超えています" in problem["message"]
    assert hub.pulls == {}


@pytest.mark.req("FR-VND-10")
def test_purchase_that_cannot_be_priced_is_refused(requests: Requests) -> None:
    wrong_term = {**PTU, "term": "P3Y"}
    wrong_sku = {**PTU, "name": "other", "sku": "Standard_NoSuchSku"}

    with pytest.raises(Invalid) as raised:
        requests.submit(
            SATO, "purchase", "sales-portal", {"purchases": [wrong_term, wrong_sku]}, REASON
        )

    assert raised.value.problems == [
        {
            "location": "/purchases/0/sku",
            "message": "openai_provisioned_managed_global は、期間 P3Y では買えません",
        },
        {
            "location": "/purchases/1/sku",
            "message": "Standard_NoSuchSku は、japaneastの予約のカタログ（OpenAIPTU）にありません",
        },
    ]


@pytest.mark.req("FR-VND-10")
def test_purchase_goes_on_when_azure_cannot_be_asked(requests: Requests, hub: DemoGitHub) -> None:
    def broken(landing_zone: str, items: list[Any]) -> Any:
        asked = httpx.Request("GET", "https://management.azure.com/x/catalogs")
        raise ArmError(httpx.Response(403, json={"error": {"code": "Denied"}}, request=asked))

    requests._estimate_of = broken

    found = requests.submit(SATO, "purchase", "sales-portal", {"purchases": [PTU]}, REASON)

    # 金額は、承認の前の検査（plan）が確かめる。
    assert found.estimate is None
    (pull,) = hub.pulls.values()
    assert "概算: 出せませんでした" in pull["body"]


def test_other_requests_carry_no_estimate(requests: Requests, hub: DemoGitHub) -> None:
    found = requests.submit(SATO, "budget", "sales-portal", {"budget": 40000}, REASON)

    assert found.estimate is None
    (pull,) = hub.pulls.values()
    assert "概算" not in pull["body"]


# --- 概算と SKU -----------------------------------------------------------


@pytest.mark.req("FR-VND-10")
def test_estimate_before_sending(requests: Requests) -> None:
    found = requests.estimate("sales-portal", {"purchases": [PTU, DEFENDER]})

    assert [item.amount for item in found.items] == [
        _price(PTU["sku"], "P1M") * 5,
        _price(DEFENDER["sku"], "P1Y"),
    ]
    assert found.over
    with pytest.raises(Invalid, match="問題"):
        requests.estimate("sales-portal", {})


def test_catalog_is_read_from_the_landing_zone_or_the_management_subscription(
    prices: Prices, directory: Any, platform: Any
) -> None:
    sales = next(item for item in directory.all() if item.landing_zone == "sales-portal")

    assert prices._subscription("sales-portal") == sales.id
    assert prices._subscription("not-yet") == platform.subscriptions["management"]


@pytest.mark.req("FR-VND-10")
def test_skus_come_from_the_catalog(prices: Prices) -> None:
    assert prices.skus("sales-portal", "VirtualMachines", "japaneast") == [
        "Standard_B2s",
        "Standard_D2s_v5",
        "Standard_D4s_v5",
    ]
    # リージョンを書かない種類は、リージョンを見ない。
    assert prices.skus("sales-portal", "MDC", "japaneast") == ["mdc_25000_mdc_commit_units"]
    with pytest.raises(Unsupported):
        prices.skus("sales-portal", "Savings", "japaneast")
    # リージョンを選ぶまでは、ない。
    assert prices.skus("sales-portal", "VirtualMachines", None) == []
    with pytest.raises(Unsupported):
        prices.skus("sales-portal", "VirtualMachines", "westus")


def test_skus_are_remembered(platform: Any, directory: Any, azure: DemoAzure) -> None:
    asked: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/catalogs"):
            asked.append(request.url.path)
        return azure._handle(request)

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(counting))
    prices = Prices(platform, arm, directory.all)

    prices.skus("sales-portal", "VirtualMachines", "japaneast")
    prices.skus("sales-portal", "VirtualMachines", "japaneast")

    assert len(asked) == 1


# --- API ------------------------------------------------------------------


@pytest.mark.req("FR-VND-10")
def test_api_offers_skus_and_estimates_to_those_who_may_request(client: TestClient) -> None:
    sign_in(client, "sato")
    query = {"landing_zone": "sales-portal", "resource_type": "OpenAIPTU", "location": "japaneast"}

    skus = client.get("/api/purchases/skus", params=query)
    estimate = client.post(
        "/api/purchases/estimate",
        json={"landing_zone": "sales-portal", "value": {"purchases": [PTU]}},
    )
    wrong = client.get("/api/purchases/skus", params={**query, "location": "westus"})

    assert skus.status_code == 200
    assert skus.json() == ["openai_provisioned_managed_global"]
    assert estimate.status_code == 200
    assert estimate.json()["total"] == _price(PTU["sku"], "P1M") * 5
    assert estimate.json()["total"] <= estimate.json()["limit"]
    assert wrong.status_code == 422
    # 申請できない人には、出さない（山田さんは、営業ポータルの権限を持たない）。
    sign_in(client, "yamada")
    assert client.get("/api/purchases/skus", params=query).status_code == 403


def test_api_returns_the_estimate_with_the_request(client: TestClient) -> None:
    sign_in(client, "sato")

    sent = client.post(
        "/api/requests",
        json={
            "kind": "purchase",
            "landing_zone": "sales-portal",
            "value": {"purchases": [PTU]},
            "reason": REASON,
        },
    )
    shown = client.get(f"/api/requests/{sent.json()['id']}")

    assert sent.status_code == 200, sent.text
    assert shown.json()["estimate"]["items"][0]["name"] == "chat-ptu"


def test_estimate_survives_in_the_records(requests: Requests, table: demo.DemoTable) -> None:
    found = requests.submit(SATO, "purchase", "sales-portal", {"purchases": [PTU]}, REASON)
    requests.forget()

    again = requests.get(SATO, found.id)

    assert again is not None
    assert again.estimate == found.estimate
    assert any(row["PartitionKey"] == REQUEST and "Estimate" in row for row in table.rows)


def test_api_refuses_in_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "sato")
    query = {"landing_zone": "sales-portal", "resource_type": "OpenAIPTU", "location": "westus"}

    wrong = client.get("/api/purchases/skus", params=query, headers={"Accept-Language": "en"})
    unknown = client.get(
        "/api/purchases/skus",
        params={**query, "resource_type": "Nothing"},
        headers={"Accept-Language": "en"},
    )

    assert (wrong.status_code, wrong.json()["detail"]) == (422, "Choose a region of the platform")
    assert unknown.json()["detail"] == "This type cannot be chosen"


def test_api_tells_why_a_purchase_cannot_be_priced_in_the_language_of_the_screen(
    client: TestClient,
) -> None:
    """金額を出せないわけ（予約のカタログ）は、画面の言語で返す。日本語は、これまでと同じ。"""
    sign_in(client, "sato")
    wrong_term = {**PTU, "term": "P3Y"}
    wrong_sku = {**PTU, "name": "other", "sku": "Standard_NoSuchSku"}
    value = {"purchases": [wrong_term, wrong_sku]}
    body = {"kind": "purchase", "landing_zone": "sales-portal", "value": value, "reason": REASON}
    in_english = {"Accept-Language": "en"}

    japanese = client.post("/api/requests", json=body)
    english = client.post("/api/requests", json=body, headers=in_english)
    estimate = client.post(
        "/api/purchases/estimate",
        json={"landing_zone": "sales-portal", "value": value},
        headers=in_english,
    )

    assert (japanese.status_code, english.status_code) == (422, 422)
    assert japanese.json()["problems"] == [
        {
            "location": "/purchases/0/sku",
            "message": "openai_provisioned_managed_global は、期間 P3Y では買えません",
        },
        {
            "location": "/purchases/1/sku",
            "message": "Standard_NoSuchSku は、japaneastの予約のカタログ（OpenAIPTU）にありません",
        },
    ]
    expected = [
        "openai_provisioned_managed_global cannot be bought for the term P3Y",
        "Standard_NoSuchSku is not in the japaneast reservation catalog (OpenAIPTU)",
    ]
    assert [problem["message"] for problem in english.json()["problems"]] == expected
    assert [item["problem"] for item in estimate.json()["items"]] == expected
