"""エージェントのモデルの版、廃止の予定、単価を確かめる（docs/adr/ADR-0036）。

週 1 回、Updates のワークフローが動かす（`uv run alzkit models check`）。
見つけたものは Issue になる。

- 新しい版: 固定している版より新しい、一般提供の版がある
  （同じ名前のモデル、Global Standard で使えるもの）
- 後継のモデル: 同じ系統（名前の最後の語。gpt-6.1-sol なら sol）で、番号が大きいモデルがある
- 廃止の予定: 固定している版の廃止の日まで、90 日を切った
- 単価: `config/agents.yaml` の単価が、小売価格（Global Standard、短いコンテキスト、円）と違う

替えるときは、`config/agents.yaml` を書き換える PR を作る。
評価（tests/agents/）に合格しないと、ポータルは配られない。
モデルの一覧は Azure から読む（読み取りだけ。CI の `plan` の ID で動く）。
小売価格は公開の API から読む。
"""

from __future__ import annotations

import datetime
import math
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from alzkit.arm import ArmClient
from alzkit.config import AgentModel
from alzkit.purchases import RETAIL_PRICES_API, RETAIL_PRICES_URL

MODELS_API = "2025-06-01"
SKU = "GlobalStandard"
RETIRING_DAYS = 90
SERVICE = "Foundry Models"
PRODUCT = "Azure OpenAI"
CURRENCY = "JPY"

# 小売価格のメーターの名前（空白と記号を除き、小文字にしたもの）の、モデルの後ろの部分。
# 短いコンテキスト（ShortCo、ShCo）の、Global Standard（Std Gl）の単価。
_KINDS = {
    "input": "inp",
    "cached_input": "cdinp",
    "cache_write": "cdwr",
    "output": "opt",
}
_METER = re.compile(
    r"^(?P<model>[a-z0-9]+?)(?:shortco|shco)(?P<kind>cdinp|cdwr|inp|opt)stdgl1mtokens$"
)


_FAMILY = re.compile(r"^(?P<prefix>[a-z]+-)(?P<number>\d+(?:\.\d+)*)-(?P<word>[a-z]+)$")


@dataclass(frozen=True)
class Offered:
    """Azure が、Global Standard で出しているモデルの版。"""

    name: str
    version: str
    available: bool
    """一般提供か（プレビューや、廃止に向かっている版ではない）。"""
    retires: datetime.date | None
    """廃止の日（推論が止まる日）。"""


@dataclass(frozen=True)
class Finding:
    """知らせること。"""

    model: str
    text: str


def offered(arm: ArmClient, subscription_id: str, location: str) -> list[Offered]:
    """`location` で、Global Standard で出しているモデルの版。一覧には、同じ版が何度も出る。"""
    path = (
        f"/subscriptions/{subscription_id}/providers/Microsoft.CognitiveServices"
        f"/locations/{location}/models"
    )
    found: dict[tuple[str, str], Offered] = {}
    for item in arm.list(path, MODELS_API):
        model = item.get("model") or {}
        sku = next((sku for sku in model.get("skus", []) if sku.get("name") == SKU), None)
        if sku is None or not model.get("name") or not model.get("version"):
            continue
        retires = sku.get("deprecationDate") or (model.get("deprecation") or {}).get("inference")
        found[(model["name"], model["version"])] = Offered(
            name=model["name"],
            version=model["version"],
            available=model.get("lifecycleStatus") == "GenerallyAvailable",
            retires=_date(retires),
        )
    return sorted(found.values(), key=lambda item: (item.name, item.version))


def check(
    models: Iterable[AgentModel],
    catalog: Iterable[Offered],
    prices: dict[str, dict[str, set[float]]],
    today: datetime.date,
) -> list[Finding]:
    """固定しているモデルの、新しい版、後継のモデル、廃止の予定、単価の違い。"""
    catalog = list(catalog)
    available = [item for item in catalog if item.available]
    findings: list[Finding] = []
    for model in models:
        current = next(
            (item for item in catalog if (item.name, item.version) == (model.name, model.version)),
            None,
        )
        if current is None:
            findings.append(
                Finding(model.name, f"版 {model.version} が、Global Standard にありません")
            )
        newer = [
            item.version
            for item in available
            if item.name == model.name and item.version > model.version
        ]
        if newer:
            findings.append(
                Finding(model.name, f"新しい版 {max(newer)} があります（いまは {model.version}）")
            )
        successors = sorted({item.name for item in available if _succeeds(item.name, model.name)})
        if successors:
            findings.append(Finding(model.name, f"後継のモデルがあります: {'、'.join(successors)}"))
        if current and current.retires and (current.retires - today).days < RETIRING_DAYS:
            findings.append(
                Finding(
                    model.name,
                    f"版 {model.version} は {current.retires.isoformat()} に廃止されます",
                )
            )
        findings.extend(_price_differences(model, prices.get(meter_model(model.name), {})))
    return findings


def _succeeds(candidate: str, name: str) -> bool:
    """`candidate` が、`name` と同じ系統で、番号が大きいか。

    例: gpt-6.2-sol は gpt-6.1-sol の後継。
    """
    new, old = _FAMILY.match(candidate), _FAMILY.match(name)
    if not new or not old or (new["prefix"], new["word"]) != (old["prefix"], old["word"]):
        return False
    return _number(new["number"]) > _number(old["number"])


def _number(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _price_differences(model: AgentModel, retail: dict[str, set[float]]) -> Iterator[Finding]:
    if not retail:
        yield Finding(model.name, "小売価格が見つかりません")
        return
    for kind in _KINDS:
        written = getattr(model.price, kind)
        found = retail.get(kind, set())
        if len(found) != 1:
            yield Finding(model.name, f"小売価格の {kind} の単価が、1 つに決まりません")
            continue
        actual = next(iter(found))
        if not math.isclose(written, actual, rel_tol=1e-9):
            yield Finding(
                model.name, f"{kind} の単価が違います（設定 {written} 円、小売価格 {actual} 円）"
            )


def meter_model(name: str) -> str:
    """小売価格のメーターでの、モデルの書き方。例: gpt-6.1-terra → 61terra。"""
    return _normalized(name.removeprefix("gpt-"))


def retail_prices(
    location: str, *, transport: httpx.BaseTransport | None = None
) -> dict[str, dict[str, set[float]]]:
    """`location` での、モデルの単価（100 万トークンあたりの円）。

    メーターのモデルの部分（`meter_model`）から、単価の種類（input など）と、その値への対応。
    同じものに違う値があれば、値は 2 つ以上になる。
    """
    found: dict[str, dict[str, set[float]]] = {}
    url: str | None = RETAIL_PRICES_URL
    params: dict[str, str] | None = {
        "api-version": RETAIL_PRICES_API,
        "currencyCode": f"'{CURRENCY}'",
        "$filter": (
            f"serviceName eq '{SERVICE}' and armRegionName eq '{location}' "
            f"and startswith(productName, '{PRODUCT}')"
        ),
    }
    kinds = {value: key for key, value in _KINDS.items()}
    with httpx.Client(transport=transport, timeout=60) as http:
        while url:
            page = _get(http, url, params)
            for item in page.get("Items", []):
                matched = _METER.match(_normalized(item.get("meterName", "")))
                if matched and item.get("type") == "Consumption":
                    prices = found.setdefault(matched["model"], {})
                    prices.setdefault(kinds[matched["kind"]], set()).add(float(item["retailPrice"]))
            url, params = page.get("NextPageLink"), None
    return found


def _get(http: httpx.Client, url: str, params: dict[str, str] | None) -> dict[str, Any]:
    """小売価格の API は、続けて呼ぶと 429 を返す。

    Retry-After（なければ 10 秒）待って、3 回まで試す。
    """
    for attempt in range(3):
        response = http.get(url, params=params)
        if response.status_code != 429 or attempt == 2:
            break
        wait = response.headers.get("Retry-After", "")
        # 秒数でないもの（日時）は、既定の秒数にする。
        time.sleep(float(wait) if wait.isdigit() else 10.0)
    response.raise_for_status()
    return response.json()


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _date(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value[:10]) if value else None
