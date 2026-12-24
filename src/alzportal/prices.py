"""予約の購入の申請の、概算と、選べる SKU（FR-VND-10）。

エージェントが推奨の構成の月額を概算する、従量課金の小売価格も読む。

申請を受け付けるときに、新しく買う分を、小売価格から概算して、1 回の申請の上限と比べる。
Azure の見積もりは、購入用の ID にしか取れない。承認のあと、買う直前の plan が、見積もりで比べ直す。

- カタログと小売価格は、ポータルの ID（閲覧者）で読める
- カタログは、払い出しのサブスクリプションのものを読む（まだなければ、管理用のサブスクリプション）
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from alzkit import naming, purchases
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal import i18n
from alzportal.cache import TtlCache
from alzportal.directory import Subscription
from alzportal.i18n import t

GLOBAL_TYPES = ("CosmosDb", "Databricks", "AzureDataExplorer", "MDC")
"""リージョンを書かない種類（schemas/landing-zone.schema.json の purchase と同じ）。"""
REGIONAL_TYPES = (
    "VirtualMachines",
    "AppService",
    "SqlDatabases",
    "PostgreSql",
    "MySql",
    "RedisCache",
    "ManagedDisk",
    "DedicatedHost",
    "FabricCapacity",
    "OpenAIPTU",
    "SqlDataWarehouse",
    "DataFactory",
    "BlockBlob",
    "AzureFiles",
    "NetAppStorage",
)
"""リージョンを書く種類。"""


RETAIL_ROWS = 10
"""従量課金の小売価格を、1 回に返す件数。"""
HOURS_A_MONTH = 730


class Unsupported(ValueError):
    """選べない種類か、基盤にないリージョン。"""


@dataclass(frozen=True)
class Priced:
    name: str
    amount: float | None
    """概算（期間の全体。請求の通貨）。出せなければ None。"""
    problem: str = ""
    """出せなかったわけ（カタログにない SKU、その SKU で選べない期間など）。画面の言語で書く。"""


@dataclass(frozen=True)
class Estimate:
    currency: str
    limit: int
    """1 回の申請で新しく買う分の、合計の上限。"""
    total: float
    items: list[Priced]

    @property
    def over(self) -> bool:
        return self.total > self.limit


class Prices:
    def __init__(
        self,
        platform: Platform,
        arm: ArmClient,
        subscriptions: Callable[[], list[Subscription]],
        *,
        transport: httpx.BaseTransport | None = None,
        remember: float = 3600,
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._subscriptions = subscriptions
        self._transport = transport
        """小売価格の API への通信。見本のデータでは、差し替える。"""
        # カタログは、めったに変わらない。種類とリージョンごとに、1 時間覚えておく。
        self._catalogs = TtlCache(remember)

    def estimate(self, landing_zone: str, items: Iterable[Mapping[str, Any]]) -> Estimate:
        """新しく買う分の概算。Azure に聞けなければ ArmError か httpx.HTTPError。"""
        limit = self._platform.purchase_limit
        subscription = self._subscription(landing_zone)
        priced = []
        for item in items:
            name = naming.purchase_name(self._platform, landing_zone, item["name"])
            body = purchases.body(name, subscription, item)
            try:
                amount = purchases.estimate(
                    self._arm, body, limit.currency, transport=self._transport
                )
            except purchases.Unknown as error:
                priced.append(Priced(item["name"], None, error.message_in(i18n.current())))
            else:
                priced.append(Priced(item["name"], amount.amount))
        total = round(sum(item.amount or 0 for item in priced), 2)
        return Estimate(limit.currency, limit.limit, total, priced)

    def skus(self, landing_zone: str, resource_type: str, location: str | None) -> list[str]:
        """この種類（とリージョン）で買える SKU の名前。"""
        regional = resource_type in REGIONAL_TYPES
        if not (regional or resource_type in GLOBAL_TYPES):
            raise Unsupported(t("選べない種類です", "This type cannot be chosen"))
        if regional and not location:
            # リージョンを選ぶまでは、選べる SKU はない。
            return []
        if regional and location not in self._platform.regions:
            raise Unsupported(_choose_region())
        where = location if regional else None
        subscription = f"/subscriptions/{self._subscription(landing_zone)}"

        def load() -> list[str]:
            entries = purchases.catalog(self._arm, subscription, resource_type, where)
            return sorted({entry["name"] for entry in entries}, key=str.lower)

        found: list[str] = self._catalogs.get((subscription, resource_type, where), load)
        return found

    def retail(self, service: str, sku: str, region: str) -> dict[str, Any]:
        """従量課金の小売価格（エージェントが、推奨の構成の月額を概算する）。

        `service` は小売価格のサービスの名前（Azure App Service など）、`sku` は SKU の名前の一部。
        時間単位のものには、月 730 時間の額を添える。Azure に聞けなければ httpx.HTTPError。
        """
        if region not in self._platform.regions:
            raise Unsupported(_choose_region())
        key = ("retail", service.strip(), sku.strip(), region)
        found: dict[str, Any] = self._catalogs.get(key, lambda: self._retail(service, sku, region))
        return found

    def _retail(self, service: str, sku: str, region: str) -> dict[str, Any]:
        def quoted(text: str) -> str:
            return text.strip().replace("'", "''")

        asked = (
            f"serviceName eq '{quoted(service)}' and armRegionName eq '{region}' "
            "and priceType eq 'Consumption'"
        )
        if sku.strip():
            asked += f" and contains(skuName, '{quoted(sku)}')"
        currency = self._platform.purchase_limit.currency
        with httpx.Client(transport=self._transport, timeout=30) as http:
            response = http.get(
                purchases.RETAIL_PRICES_URL,
                params={
                    "api-version": purchases.RETAIL_PRICES_API,
                    "currencyCode": f"'{currency}'",
                    "$filter": asked,
                },
            )
            response.raise_for_status()
        found = response.json()
        items = sorted(
            found.get("Items", []), key=lambda item: (item["productName"], item["skuName"])
        )
        rows = [
            {
                "product": item["productName"],
                "sku": item["skuName"],
                "meter": item["meterName"],
                "unit": item["unitOfMeasure"],
                "price": item["retailPrice"],
                **(
                    {"monthly": round(item["retailPrice"] * HOURS_A_MONTH)}
                    if item["unitOfMeasure"] == "1 Hour"
                    else {}
                ),
            }
            for item in items[:RETAIL_ROWS]
        ]
        more = len(items) > RETAIL_ROWS or bool(found.get("NextPageLink"))
        return {"currency": currency, "rows": rows, "more": more}

    def _subscription(self, landing_zone: str) -> str:
        """カタログを読むサブスクリプション。払い出しのもの。まだなければ、管理用のもの。"""
        for subscription in self._subscriptions():
            if subscription.landing_zone == landing_zone:
                return subscription.id
        return self._platform.subscriptions["management"]


def _choose_region() -> str:
    return t("基盤のリージョンを選んでください", "Choose a region of the platform")
