"""予約の購入の見積もり（alzkit.purchases）。Azure と小売価格の API は、作り物で置き換える。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from alzkit import purchases
from alzkit.arm import ArmError

SUBSCRIPTION = "/subscriptions/00000000-0000-0000-0000-000000000001"


def _body(**changes: Any) -> dict[str, Any]:
    """購入のスタックが作る、予約の注文の別名の本文。"""
    properties = {
        "displayName": "alz-shop-web-vm",
        "billingScopeId": SUBSCRIPTION,
        "reservedResourceType": "VirtualMachines",
        "term": "P1Y",
        "billingPlan": "P1M",
        "quantity": 2,
        "appliedScopeType": "Single",
        "appliedScopeProperties": {"subscriptionId": SUBSCRIPTION},
        "renew": False,
        "reservedResourceProperties": {"instanceFlexibility": "On"},
        **changes,
    }
    return {"sku": {"name": "Standard_D2s_v5"}, "location": "japaneast", "properties": properties}


def _denied() -> ArmError:
    request = httpx.Request("POST", "https://management.azure.com/x")
    response = httpx.Response(
        403, request=request, json={"error": {"code": "AuthorizationFailed", "message": "no"}}
    )
    return ArmError(response)


class FakeArm:
    """見積もり（calculatePrice）と、予約のカタログだけを返す。"""

    def __init__(
        self,
        *,
        total: dict[str, Any] | None = None,
        catalog: list[dict[str, Any]] | None = None,
        denials: int = 0,
    ) -> None:
        self.total = total or {"amount": 213168, "currencyCode": "JPY"}
        self.catalog = catalog if catalog is not None else []
        self.denials = denials
        self.checks: list[dict[str, Any]] = []
        self.reads: list[tuple[str, str, dict[str, str]]] = []

    def check(self, path: str, api_version: str, body: dict[str, Any]) -> dict[str, Any]:
        assert path == "/providers/Microsoft.Capacity/calculatePrice"
        self.checks.append(body)
        if self.denials:
            self.denials -= 1
            raise _denied()
        return {"properties": {"billingCurrencyTotal": self.total}}

    def list(self, path: str, api_version: str, **params: str) -> list[dict[str, Any]]:
        self.reads.append((path, api_version, params))
        return self.catalog

    def get(self, path: str, api_version: str, **params: str) -> list[dict[str, Any]]:
        # 古い版のカタログは、一覧を配列のまま返す。
        self.reads.append((path, api_version, params))
        return self.catalog


METER = "5014c5a1-1252-5169-9b39-31397eef15ad"


def _catalog(
    name: str = "Standard_D2s_v5",
    *,
    plans: dict[str, list[str]] | None = None,
    meter: str | None = METER,
    sku_name: str | None = None,
) -> dict[str, Any]:
    properties = [{"name": "MeterId", "value": meter}] if meter else []
    if sku_name:
        properties.append({"name": "SkuName", "value": sku_name})
    return {
        "name": name,
        "billingPlans": plans or {"p1Y": ["Upfront", "Monthly"], "p3Y": ["Upfront", "Monthly"]},
        # 定価は使わない（AI モデルの予約などは、仮の値が入っている）。
        "msrp": {"p1Y": {"amount": 1.0, "currencyCode": "USD"}},
        "skuProperties": properties,
    }


def _prices(*items: dict[str, Any]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """小売価格の API。メーター、種類、期間、通貨で絞った結果として、渡した項目を返す。"""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Items": list(items)})

    return httpx.MockTransport(handle), seen


def _price(amount: float, region: str = "japaneast", sku: str = "D2s v5") -> dict[str, Any]:
    return {"unitPrice": amount, "armRegionName": region, "skuName": sku}


@pytest.mark.req("FR-VND-10")
def test_quote_asks_azure_with_the_same_contents_as_the_purchase() -> None:
    arm = FakeArm()

    amount = purchases.quote(arm, _body(), "JPY")  # type: ignore[arg-type]

    assert amount == purchases.Amount(213168.0, "JPY", estimated=False)
    (request,) = arm.checks
    assert request["sku"] == {"name": "Standard_D2s_v5"}
    assert request["location"] == "japaneast"
    properties = request["properties"]
    # 見積もりと購入で、支払い方法の書き方が違う。
    assert properties["billingPlan"] == "Monthly"
    assert properties["quantity"] == 2
    assert properties["term"] == "P1Y"
    assert properties["appliedScopes"] == [SUBSCRIPTION]
    assert properties["reservedResourceProperties"] == {"instanceFlexibility": "On"}


def test_quote_for_a_purchase_without_a_region_sends_no_location() -> None:
    arm = FakeArm()
    body = _body(reservedResourceType="MDC", billingPlan="Upfront")
    del body["location"]
    del body["properties"]["reservedResourceProperties"]

    purchases.quote(arm, body, "JPY")  # type: ignore[arg-type]

    (request,) = arm.checks
    assert "location" not in request
    assert "reservedResourceProperties" not in request["properties"]


@pytest.mark.req("FR-VND-10")
def test_quote_in_another_currency_is_refused() -> None:
    arm = FakeArm(total={"amount": 1340, "currencyCode": "USD"})

    with pytest.raises(purchases.Unknown, match="通貨"):
        purchases.quote(arm, _body(), "JPY")  # type: ignore[arg-type]


@pytest.mark.req("FR-VND-10")
def test_estimate_uses_the_retail_price_of_the_catalog_meter() -> None:
    arm = FakeArm(catalog=[_catalog("Standard_D4s_v5", meter="other"), _catalog()])
    transport, seen = _prices(_price(106593.65))

    amount = purchases.estimate(arm, _body(), "JPY", transport=transport)  # type: ignore[arg-type]

    # 1 台 1 年の小売価格 × 2 台。
    assert amount == purchases.Amount(213187.3, "JPY", estimated=True)
    ((path, version, params),) = arm.reads
    assert path == f"{SUBSCRIPTION}/providers/Microsoft.Capacity/catalogs"
    assert version == purchases.CAPACITY_API
    assert params == {"reservedResourceType": "VirtualMachines", "location": "japaneast"}
    (request,) = seen
    assert request.url.params["currencyCode"] == "'JPY'"
    assert request.url.params["$filter"] == (
        f"meterId eq '{METER}' and type eq 'Reservation' and reservationTerm eq '1 Year'"
    )


def test_estimate_of_sql_databases_reads_the_older_catalog() -> None:
    """新しい版のカタログは、SQL Database を扱わない。"""
    arm = FakeArm(catalog=[_catalog("SQLDB_GP_Compute_Gen5")])
    transport, _ = _prices(_price(155754.005, sku="vCore"))
    body = _body(reservedResourceType="SqlDatabases")
    body["sku"] = {"name": "SQLDB_GP_Compute_Gen5"}

    amount = purchases.estimate(arm, body, "JPY", transport=transport)  # type: ignore[arg-type]

    assert amount.amount == 311508.01
    ((_, version, _),) = arm.reads
    assert version == purchases.CATALOG_API["SqlDatabases"]


def test_estimate_narrows_a_shared_meter_to_the_region_and_the_sku() -> None:
    """事前購入は、1 つのメーターを、量の違う SKU と、政府向けのリージョンで使い回す。"""
    arm = FakeArm(catalog=[_catalog("mdc_25000_mdc_commit_units", sku_name="25,000 DCUs")])
    transport, _ = _prices(
        _price(715927.5, "Global", "5,000 DCUs"),
        _price(3420542.5, "US Gov", "25,000 DCUs"),
        _price(3420542.5, "Global", "25,000 DCUs"),
        _price(1400036.0, "Global", "10,000 DCUs"),
    )
    body = _body(reservedResourceType="MDC", billingPlan="Upfront", quantity=1)
    del body["location"]
    body["sku"] = {"name": "mdc_25000_mdc_commit_units"}

    amount = purchases.estimate(arm, body, "JPY", transport=transport)  # type: ignore[arg-type]

    assert amount.amount == 3420542.5
    ((_, _, params),) = arm.reads
    assert params == {"reservedResourceType": "MDC"}


@pytest.mark.req("FR-VND-10")
@pytest.mark.parametrize(
    ("catalog", "changes", "message"),
    [
        ([], {}, "予約のカタログ"),
        ([_catalog(plans={"p3Y": ["Upfront"]})], {}, "期間 P1Y では買えません"),
        ([_catalog(plans={"p1Y": ["Upfront"]})], {}, "この支払い方法では買えません"),
        ([_catalog(meter=None)], {}, "料金メーター"),
    ],
)
def test_estimate_refuses_what_the_catalog_does_not_sell(
    catalog: list, changes: dict, message: str
) -> None:
    transport, _ = _prices(_price(1.0))

    with pytest.raises(purchases.Unknown, match=message):
        purchases.estimate(  # type: ignore[arg-type]
            FakeArm(catalog=catalog), _body(**changes), "JPY", transport=transport
        )


def test_estimate_without_one_retail_price_is_unknown() -> None:
    arm = FakeArm(catalog=[_catalog()])
    for prices in ([], [_price(1.0, "japaneast", "a"), _price(2.0, "japaneast", "b")]):
        transport, _ = _prices(*prices)
        with pytest.raises(purchases.Unknown, match="1 つに決まりません"):
            purchases.estimate(arm, _body(), "JPY", transport=transport)  # type: ignore[arg-type]


@pytest.mark.req("FR-VND-10")
def test_total_waits_until_the_purchasing_role_takes_effect() -> None:
    """払い出しのスタックが付けたばかりのロールは、Azure に反映されるまで断られる。"""
    arm = FakeArm(denials=2)
    waits: list[float] = []

    amounts = purchases.total(
        arm,  # type: ignore[arg-type]
        [_body()],
        "JPY",
        authoritative=True,
        delay=30,
        sleep=waits.append,
    )

    assert [amount.amount for amount in amounts] == [213168.0]
    assert waits == [30, 30]


def test_total_gives_up_after_the_last_attempt() -> None:
    arm = FakeArm(denials=5)

    with pytest.raises(ArmError):
        purchases.total(
            arm,  # type: ignore[arg-type]
            [_body()],
            "JPY",
            authoritative=True,
            attempts=3,
            sleep=lambda _: None,
        )
    assert len(arm.checks) == 3


@pytest.mark.req("FR-VND-10")
def test_total_without_the_purchasing_identity_estimates_from_retail_prices() -> None:
    """PR の plan（読み取り専用の ID）は、Azure の見積もりを取れないので、小売価格から概算する。"""
    arm = FakeArm(catalog=[_catalog()])
    transport, _ = _prices(_price(106593.65))

    amounts = purchases.total(
        arm,  # type: ignore[arg-type]
        [_body(), _body(quantity=1)],
        "JPY",
        authoritative=False,
        transport=transport,
    )

    assert [(amount.amount, amount.estimated) for amount in amounts] == [
        (213187.3, True),
        (106593.65, True),
    ]
    assert arm.checks == []


@pytest.mark.req("FR-VND-10")
def test_body_from_the_definition_matches_the_purchase_stack() -> None:
    item = {
        "name": "web-vm",
        "resource_type": "VirtualMachines",
        "sku": "Standard_D2s_v5",
        "location": "japaneast",
        "quantity": 2,
        "term": "P1Y",
        "billing": "monthly",
        "reason": "Web サーバー 2 台を、1 年は止めずに動かす。",
    }

    found = purchases.body("alz-shop-web-vm", SUBSCRIPTION.rsplit("/", 1)[1], item)

    # 購入のスタック（stacks/purchases/main.tf）と同じ本文。
    assert found == _body()
    # リージョンを書かない種類は、location を送らない。仮想マシンのほかは、柔軟性を付けない。
    defender = {**item, "resource_type": "MDC", "billing": "upfront"}
    del defender["location"]
    found = purchases.body("alz-shop-defender", "x", defender)
    assert "location" not in found
    assert "reservedResourceProperties" not in found["properties"]
    assert found["properties"]["billingPlan"] == "Upfront"
