"""見本のデータのうち、予約のカタログと小売価格。予約の購入の申請と、エージェントの概算に答える中身。

金額は、2026 年 12 月の実環境の見積もり（円）から決めた、1 単位あたりの値。
見本なので、そのとおりとは限らない。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from alzkit.config import Platform

_CATALOG_PATH = re.compile(r"/subscriptions/[^/]+/providers/Microsoft\.Capacity/catalogs")
_METER = re.compile(r"meterId eq '([^']+)'")
_TERM = re.compile(r"reservationTerm eq '([^']+)'")
_TERMS = {"P1M": "1 Month", "P1Y": "1 Year", "P3Y": "3 Years"}
_SERVICE = re.compile(r"serviceName eq '((?:[^']|'')+)'")
_REGION = re.compile(r"armRegionName eq '([^']+)'")
_CONTAINS = re.compile(r"contains\(skuName, '((?:[^']|'')+)'\)")
_BOTH = ("Upfront", "Monthly")


@dataclass(frozen=True)
class Product:
    resource_type: str
    sku: str
    sku_name: str
    """小売価格の SKU の名前。"""
    prices: dict[str, float]
    """期間から、1 単位の金額（期間の全体、円）。"""
    regional: bool = True
    plans: tuple[str, ...] = _BOTH

    @property
    def meter(self) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"alzportal-demo/{self.sku}"))


PRODUCTS = [
    Product("VirtualMachines", "Standard_B2s", "B2s", {"P1Y": 29_870, "P3Y": 57_480}),
    Product("VirtualMachines", "Standard_D2s_v5", "D2s v5", {"P1Y": 106_584, "P3Y": 205_120}),
    Product("VirtualMachines", "Standard_D4s_v5", "D4s v5", {"P1Y": 213_168, "P3Y": 410_240}),
    Product(
        "SqlDatabases",
        "SQLDB_GP_Compute_Gen5",
        "General Purpose - Compute Gen5",
        {"P1Y": 155_736, "P3Y": 299_460},
    ),
    Product("FabricCapacity", "fabric_capacity_cu_hour", "Fabric Capacity", {"P1Y": 174_036}),
    Product(
        "OpenAIPTU",
        "openai_provisioned_managed_global",
        "Provisioned Managed Global",
        {"P1M": 41_364, "P1Y": 421_919},
    ),
    Product(
        "MDC",
        "mdc_25000_mdc_commit_units",
        "Defender for Cloud Commit Units 25000",
        {"P1Y": 3_420_542},
        regional=False,
        plans=("Upfront",),
    ),
]


CONSUMPTION = [
    # （サービス、製品、SKU、メーター、単位、円）。2026 年 12 月の東日本の小売価格に近い値。
    ("Azure App Service", "Azure App Service Basic Plan - Linux", "B1", "B1 App", "1 Hour", 2.8),
    (
        "Azure App Service",
        "Azure App Service Standard Plan - Linux",
        "S1",
        "S1 App",
        "1 Hour",
        14.6,
    ),
    (
        "Azure App Service",
        "Azure App Service Premium v3 Plan - Linux",
        "P0v3",
        "P0v3 App",
        "1 Hour",
        14.9549,
    ),
    (
        "Azure App Service",
        "Azure App Service Premium v3 Plan",
        "P0v3",
        "P0v3 App",
        "1 Hour",
        27.6825,
    ),
    (
        "Azure App Service",
        "Azure App Service Premium v4 Plan - Linux",
        "P0v4",
        "P0v4",
        "1 Hour",
        16.8641,
    ),
    (
        "Azure Database for PostgreSQL",
        "Azure Database for PostgreSQL Flexible Server Burstable BS Series Compute",
        "B1ms",
        "B1ms",
        "1 Hour",
        3.2,
    ),
    (
        "Azure Database for PostgreSQL",
        "Azure Database for PostgreSQL Flexible Server Burstable BS Series Compute",
        "B2s",
        "B2s",
        "1 Hour",
        12.7,
    ),
    (
        "Azure Database for PostgreSQL",
        "Azure Database for PostgreSQL Flexible Server Storage",
        "Storage",
        "Storage Data Stored",
        "1 GB/Month",
        20.7,
    ),
    ("Azure Static Web Apps", "Azure Static Web Apps", "Free", "Free App", "1/Month", 0.0),
    (
        "Azure Static Web Apps",
        "Azure Static Web Apps",
        "Standard",
        "Standard App",
        "1/Month",
        1380.0,
    ),
    ("Storage", "Blob Storage", "Hot LRS", "Hot LRS Data Stored", "1 GB/Month", 3.0),
    (
        "Azure Private Link",
        "Azure Private Link",
        "Standard",
        "Standard Private Endpoint",
        "1 Hour",
        1.53,
    ),
    ("Key Vault", "Key Vault", "Standard", "Operations", "10K", 4.6),
]
"""見本の、従量課金の小売価格。見本なので、そのとおりとは限らない。"""


class DemoPrices:
    """予約のカタログ（Azure Resource Manager）と、小売価格の API の代わりに答える。"""

    def __init__(self, platform: Platform) -> None:
        self._regions = list(platform.regions)

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        """答えられる問い合わせなら、答える。ほかは None。"""
        path = request.url.path
        if _CATALOG_PATH.fullmatch(path):
            return self._catalog(request)
        if path == "/api/retail/prices":
            return self._prices(request)
        return None

    def _catalog(self, request: httpx.Request) -> httpx.Response:
        kind = request.url.params.get("reservedResourceType", "")
        location = request.url.params.get("location")
        entries = [
            self._entry(product, location)
            for product in PRODUCTS
            if product.resource_type == kind and (location in self._regions) == product.regional
        ]
        # SQL Database は、古い版のカタログで読む。古い版は、一覧をそのまま配列で返す。
        body: Any = (
            entries if request.url.params.get("api-version") == "2019-04-01" else {"value": entries}
        )
        return httpx.Response(200, json=body)

    def _entry(self, product: Product, location: str | None) -> dict[str, Any]:
        return {
            "resourceType": product.resource_type,
            "name": product.sku,
            "billingPlans": {"p" + term[1:]: list(product.plans) for term in product.prices},
            "terms": list(product.prices),
            "locations": [location] if location else [],
            "skuProperties": [
                {"name": "MeterId", "value": product.meter},
                {"name": "SkuName", "value": product.sku_name},
            ],
        }

    def _prices(self, request: httpx.Request) -> httpx.Response:
        asked = request.url.params.get("$filter", "")
        if "priceType eq 'Consumption'" in asked:
            return self._consumption(asked)
        meter, term = _METER.search(asked), _TERM.search(asked)
        items = [
            {
                "meterId": product.meter,
                "skuName": product.sku_name,
                "armRegionName": region,
                "type": "Reservation",
                "reservationTerm": _TERMS[key],
                "currencyCode": "JPY",
                "unitPrice": price,
            }
            for product in PRODUCTS
            if meter and product.meter == meter.group(1)
            for key, price in product.prices.items()
            if term and _TERMS[key] == term.group(1)
            for region in (self._regions if product.regional else ["Global"])
        ]
        return httpx.Response(200, json={"Items": items})

    def _consumption(self, asked: str) -> httpx.Response:
        service, region = _SERVICE.search(asked), _REGION.search(asked)
        part = _CONTAINS.search(asked)
        items = [
            {
                "serviceName": name,
                "productName": product,
                "skuName": sku,
                "meterName": meter,
                "unitOfMeasure": unit,
                "retailPrice": price,
                "armRegionName": region.group(1),
                "type": "Consumption",
                "currencyCode": "JPY",
            }
            for name, product, sku, meter, unit, price in CONSUMPTION
            if service
            and region
            and region.group(1) in self._regions
            and name == service.group(1).replace("''", "'")
            and (not part or part.group(1).replace("''", "'") in sku)
        ]
        return httpx.Response(200, json={"Items": items})
