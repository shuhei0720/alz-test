"""予約の購入の見積もり。

予約は、購入のスタック（stacks/purchases）が、予約の注文の別名（reservationOrderAliases）を作って買う。
plan の検査（tests/plan）とポータルは、新しく買う分の金額を、ここで出して上限と比べる。

- 見積もり（`quote`）: Azure の見積もり（calculatePrice）。予約の購入者のロールが、
  請求先のサブスクリプションに直接要る（上の階層から受け継いだロールでは断られる。実環境で確認）。
  購入用の ID だけが取れる
- 概算（`estimate`）: 予約のカタログにある料金メーターの、請求の通貨での小売価格。
  サブスクリプションの閲覧者で取れる。PR の plan（読み取り専用の ID）と、ポータルが使う。
  カタログの定価（米ドル）は使わない（AI モデルの予約などは、仮の値の 1 ドルが入っている）
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from alzkit.arm import ArmClient, ArmError, send
from alzkit.problems import Language

ALIAS_TYPE = "Microsoft.BillingBenefits/reservationOrderAliases"
CAPACITY_API = "2022-11-01"
# 新しい版のカタログが扱わない種類と、その版。この版は、一覧をそのまま配列で返す。
CATALOG_API = {"SqlDatabases": "2019-04-01"}
RETAIL_PRICES_URL = "https://prices.azure.com/api/retail/prices"
RETAIL_PRICES_API = "2023-01-01-preview"

# 払い出しの定義と、購入（予約の注文の別名）と、見積もり（Capacity）で、支払い方法の書き方が違う。
_BILLING = {"monthly": "P1M", "upfront": "Upfront"}
_BILLING_PLANS = {"P1M": "Monthly", "Upfront": "Upfront"}
# 期間の書き方。購入とカタログ（ISO 8601）と、小売価格。
_TERMS = {"P1M": "1 Month", "P1Y": "1 Year", "P3Y": "3 Years"}


class Unknown(Exception):
    """金額を出せない（カタログにない SKU、通貨が違うなど）。

    `str()` は日本語（plan の検査が出す）。`english` は、ポータルの画面に出す英語（ADR-0048）。
    """

    def __init__(self, message: str, *, english: str) -> None:
        super().__init__(message)
        self.english = english

    def message_in(self, language: Language) -> str:
        """`language` の文。"""
        return self.english if language == "en" else str(self)


@dataclass(frozen=True)
class Amount:
    amount: float
    currency: str
    estimated: bool
    """小売価格からの概算か（False なら Azure の見積もり）。"""


def body(name: str, subscription_id: str, item: Mapping[str, Any]) -> dict[str, Any]:
    """払い出しの定義の購入 1 件から、購入の本文を作る。購入のスタック（stacks/purchases）と同じ形。

    `name` は、予約の注文の別名と表示名（naming.purchase_name）。ポータルが、申請の概算に使う。
    """
    subscription = f"/subscriptions/{subscription_id}"
    properties: dict[str, Any] = {
        "displayName": name,
        "billingScopeId": subscription,
        "reservedResourceType": item["resource_type"],
        "term": item["term"],
        "billingPlan": _BILLING[item["billing"]],
        "quantity": item["quantity"],
        "appliedScopeType": "Single",
        "appliedScopeProperties": {"subscriptionId": subscription},
        "renew": False,
    }
    if item["resource_type"] == "VirtualMachines":
        properties["reservedResourceProperties"] = {"instanceFlexibility": "On"}
    location = {"location": item["location"]} if item.get("location") else {}
    return {"sku": {"name": item["sku"]}, **location, "properties": properties}


def purchase(body: Mapping[str, Any]) -> dict[str, Any]:
    """購入の本文（予約の注文の別名）から、見積もりと概算に要るものを取り出す。"""
    properties = body["properties"]
    return {
        "subscription": properties["billingScopeId"],
        "resource_type": properties["reservedResourceType"],
        "sku": body["sku"]["name"],
        "location": body.get("location"),
        "quantity": int(properties["quantity"]),
        "term": properties["term"],
        "billing_plan": properties["billingPlan"],
        "flexibility": properties.get("reservedResourceProperties", {}).get("instanceFlexibility"),
        "display_name": properties["displayName"],
    }


def quote(arm: ArmClient, body: Mapping[str, Any], currency: str) -> Amount:
    """Azure の見積もり（期間の全体の総額）。請求の通貨が `currency` と違えば `Unknown`。"""
    item = purchase(body)
    request: dict[str, Any] = {
        "sku": {"name": item["sku"]},
        **({"location": item["location"]} if item["location"] else {}),
        "properties": {
            "reservedResourceType": item["resource_type"],
            "billingScopeId": item["subscription"],
            "term": item["term"],
            "billingPlan": _BILLING_PLANS[item["billing_plan"]],
            "quantity": item["quantity"],
            "displayName": item["display_name"],
            "appliedScopeType": "Single",
            "appliedScopes": [item["subscription"]],
            "renew": False,
        },
    }
    if item["flexibility"]:
        request["properties"]["reservedResourceProperties"] = {
            "instanceFlexibility": item["flexibility"]
        }
    total = arm.check("/providers/Microsoft.Capacity/calculatePrice", CAPACITY_API, request)[
        "properties"
    ]["billingCurrencyTotal"]
    if total["currencyCode"] != currency:
        raise Unknown(
            f"Azure の見積もりの通貨（{total['currencyCode']}）が、"
            f"設定の通貨（{currency}）と違います",
            english=f"The currency of the Azure quote ({total['currencyCode']}) is not the "
            f"currency in the settings ({currency})",
        )
    return Amount(float(total["amount"]), currency, estimated=False)


def catalog(
    arm: ArmClient, subscription: str, resource_type: str, location: str | None
) -> list[dict[str, Any]]:
    """予約のカタログ（この種類の、買える SKU）。`subscription` は /subscriptions/<ID>。"""
    path = f"{subscription}/providers/Microsoft.Capacity/catalogs"
    params = {"reservedResourceType": resource_type}
    if location:
        params["location"] = location
    version = CATALOG_API.get(resource_type)
    if version:
        found: list[dict[str, Any]] = arm.get(path, version, **params)  # type: ignore[assignment]
        return found
    return list(arm.list(path, CAPACITY_API, **params))


def catalog_entry(arm: ArmClient, body: Mapping[str, Any]) -> dict[str, Any]:
    """予約のカタログの、この購入の項目。期間と支払い方法を、その SKU で買えるかも確かめる。"""
    item = purchase(body)
    entries = catalog(arm, item["subscription"], item["resource_type"], item["location"])
    where = item["location"] or "場所を問わない"
    wanted = item["sku"].lower()
    entry = next((entry for entry in entries if entry["name"].lower() == wanted), None)
    if entry is None:
        place = f"{where}の予約のカタログ（{item['resource_type']}）"
        area = f"{item['location']} " if item["location"] else ""
        raise Unknown(
            f"{item['sku']} は、{place}にありません",
            english=f"{item['sku']} is not in the {area}reservation catalog "
            f"({item['resource_type']})",
        )
    plans = (entry.get("billingPlans") or {}).get("p" + item["term"][1:])
    if not plans:
        raise Unknown(
            f"{item['sku']} は、期間 {item['term']} では買えません",
            english=f"{item['sku']} cannot be bought for the term {item['term']}",
        )
    if _BILLING_PLANS[item["billing_plan"]] not in plans:
        raise Unknown(
            f"{item['sku']} の {item['term']} は、この支払い方法では買えません",
            english=f"{item['sku']} for {item['term']} cannot be bought with this billing plan",
        )
    return entry


def retail_price(
    entry: Mapping[str, Any],
    body: Mapping[str, Any],
    currency: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> float:
    """カタログの項目の料金メーターの、請求の通貨での小売価格（1 単位、期間の全体）。"""
    item = purchase(body)
    properties = {prop["name"]: prop["value"] for prop in entry.get("skuProperties", [])}
    meter = properties.get("MeterId")
    if not meter:
        raise Unknown(
            f"{item['sku']} の料金メーターが、カタログにありません",
            english=f"The catalog has no price meter for {item['sku']}",
        )
    with httpx.Client(transport=transport, timeout=30) as http:
        response = send(
            http,
            "GET",
            RETAIL_PRICES_URL,
            headers=dict,
            resend=True,
            params={
                "api-version": RETAIL_PRICES_API,
                "currencyCode": f"'{currency}'",
                "$filter": (
                    f"meterId eq '{meter}' and type eq 'Reservation' "
                    f"and reservationTerm eq '{_TERMS[item['term']]}'"
                ),
            },
        )
        response.raise_for_status()
    found = [
        price
        for price in response.json().get("Items", [])
        if not price.get("armRegionName", "").startswith("US Gov")
    ]
    # 同じメーターを、複数のリージョンと SKU（事前購入の量など）で使い回すものがある。
    for key, value in (("armRegionName", item["location"]), ("skuName", properties.get("SkuName"))):
        narrowed = [price for price in found if value and price.get(key) == value]
        found = narrowed or found
    prices = {float(price["unitPrice"]) for price in found}
    if len(prices) != 1:
        raise Unknown(
            f"{item['sku']} の {item['term']} の小売価格が、1 つに決まりません",
            english=f"The retail price of {item['sku']} for {item['term']} cannot be narrowed "
            "down to one",
        )
    return prices.pop()


def estimate(
    arm: ArmClient,
    body: Mapping[str, Any],
    currency: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> Amount:
    """小売価格からの概算（期間の全体の総額。請求の通貨）。"""
    entry = catalog_entry(arm, body)
    price = retail_price(entry, body, currency, transport=transport)
    return Amount(round(price * purchase(body)["quantity"], 2), currency, estimated=True)


def total(
    arm: ArmClient,
    bodies: Iterable[Mapping[str, Any]],
    currency: str,
    *,
    authoritative: bool,
    transport: httpx.BaseTransport | None = None,
    attempts: int = 10,
    delay: float = 30,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Amount]:
    """新しく買う分それぞれの金額。

    `authoritative` なら Azure の見積もり（購入用の ID）、でなければ小売価格からの概算。
    購入用の ID のロールは、払い出しのスタックが付けた直前のことがあり、Azure に反映されるまで
    見積もりが断られる（実環境では 1〜2 分）。そのあいだは待ってやり直す。
    """
    bodies = list(bodies)
    if not authoritative:
        return [estimate(arm, body, currency, transport=transport) for body in bodies]
    amounts = []
    for body in bodies:
        for attempt in range(attempts):
            try:
                amounts.append(quote(arm, body, currency))
                break
            except ArmError as error:
                if error.code != "AuthorizationFailed" or attempt == attempts - 1:
                    raise
                sleep(delay)
    return amounts
