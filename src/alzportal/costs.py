"""費用。サブスクリプションごとの実費と内訳、基盤の費用の配賦。

Cost Management は、呼び出しの回数に厳しい上限がある（続けて数回で 429 が返る）。そこで、

- サブスクリプション 1 つにつき、問い合わせは 2 回だけ（日ごとの合計と、リソースとサービスごとの
  月の合計）。
  サービス別、リソースグループ別、リソース別、タグ別の内訳は、その結果から、ここで集計する
- 結果は、テーブルに置いて使い回す。ポータルが止まって起き直しても、読み直さない
- 古くなった分は、裏で 1 つずつ読み直す。画面には、その間、前の結果を出す

配賦の式は docs/adr/ADR-0015-platform-cost-allocation.md にある。
"""

from __future__ import annotations

import calendar
import json
import logging
import math
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any

from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzportal.auth import Principal
from alzportal.directory import PLATFORM_LABELS, Directory, LandingZones, Subscription
from alzportal.i18n import t
from alzportal.records import Records

log = logging.getLogger("alzportal")

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
TAGS_QUERY = """// alzportal:tags
resources
| where isnotempty(tags)
| project id = tolower(id), tags"""

COST = "cost"
"""テーブルの区切り。行の名前は、サブスクリプションの ID。"""
FRESH = 6 * 3600
"""読んだ結果を使い回す秒数。費用のデータは、1 日に数回しか変わらない。"""
RETRY = 600
"""読めなかったサブスクリプションを、次に試すまでの秒数。"""
KEPT = 200
"""月ごとに、リソースの単位で覚えておく数（費用の大きい順）。残りは、サービスごとにまとめる。"""
SHOWN = 10
"""内訳に並べる数。残りは「その他」にまとめる。"""
READY = "ready"
PENDING = "pending"
FAILED = "failed"

# テーブルの 1 つの欄に入る文字は、32,000 まで。
_CHUNK = 30_000
# 小数のない通貨。ほかは、小数 2 桁で丸める。
_NO_DECIMALS = {"JPY", "KRW", "VND", "CLP", "ISK", "HUF", "TWD"}
_GROUP = re.compile(r"/resourcegroups/([^/]+)")


class Costs:
    def __init__(
        self,
        platform: Platform,
        arm: ArmClient,
        records: Records,
        directory: Directory,
        landing_zones: LandingZones,
        *,
        fresh: float = FRESH,
        run: Callable[[Callable[[], None]], Any] | None = None,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._records = records
        self._directory = directory
        self._landing_zones = landing_zones
        self._fresh = fresh
        self._today = today
        self._clock = clock
        # 読み直しは、1 つずつ。Cost Management の上限に当たらないようにする。
        # テストと、見本のデータでの起動は、`run` を渡して、その場で読ませる。
        self._run = run or ThreadPoolExecutor(max_workers=1, thread_name_prefix="costs").submit
        self._lock = threading.Lock()
        self._memory: dict[str, dict[str, Any]] = {}
        self._queued: set[str] = set()
        self._failed: dict[str, float] = {}

    # --- 画面に返すもの -------------------------------------------------------

    def summary(self, subscription: Subscription) -> dict[str, Any]:
        """ホームに出す要約。今月のここまでの費用、月末の見込み、予算。"""
        record = self._record(subscription.id)
        if record is None:
            return {"state": self._state(subscription.id)}
        current = self._months()[0]
        total = _total(record, current)
        return {
            "state": READY,
            "currency": record["currency"],
            "total": total,
            "forecast": self._forecast(total),
            "budget": self._budget(subscription),
        }

    def view(self, subscription: Subscription, month: str = "", tag: str = "") -> dict[str, Any]:
        """サブスクリプション 1 つの費用（FR-PRT-14）。`month` は、今月か前月（YYYY-MM）。"""
        record = self._record(subscription.id)
        if record is None:
            return {"state": self._state(subscription.id)}
        current, previous = self._months()
        month = month if month in (current, previous) else current
        today = self._today()
        total = _total(record, month)
        if month == current:
            # 前月との比較は、同じ日までの分どうしで比べる。月の途中の額を、前月の全体と比べない。
            compared = _total(record, previous, until=today.day)
            last_day = today.day
        else:
            compared = None
            last_day = calendar.monthrange(*_year_month(month))[1]
        items = [item for item in record["items"] if item[0] == month]
        tags: dict[str, dict[str, str]] = record["tags"]
        by = {
            "service": _breakdown(items, lambda item: item[2] or _other()),
            "resource_group": _breakdown(items, _resource_group),
            "resource": _breakdown(items, lambda item: item[1] or _folded()),
        }
        if tag:
            no_tag = t("（このタグがないもの）", "(without this tag)")
            by["tag"] = _breakdown(items, lambda item: tags.get(item[1], {}).get(tag) or no_tag)
        return {
            "state": READY,
            "as_of": _iso(record["at"]),
            "currency": record["currency"],
            "months": [current, previous],
            "month": month,
            "total": total,
            "compared": compared,
            "previous_total": _total(record, previous),
            "forecast": self._forecast(total) if month == current else None,
            "budget": self._budget(subscription),
            "days": [
                {"date": day, "cost": record["days"].get(day, 0.0)}
                for day in (f"{month}-{number:02d}" for number in range(1, last_day + 1))
            ],
            "by": by,
            "tag": tag,
            "tag_keys": sorted({key for found in tags.values() for key in found}),
            "allocation": self._share(subscription, month),
            # Azure の費用の集計に、まだ出ていない（作ったばかり）。額は 0 で、画面がそう断る。
            "counted": record.get("counted", True),
        }

    def allocation(self, principal: Principal, month: str = "") -> dict[str, Any]:
        """基盤の費用と、その配賦（FR-PRT-15）。配賦先は、この人が見られるものだけを返す。"""
        current, previous = self._months()
        month = month if month in (current, previous) else current
        found = self._allocated(month)
        if found is None:
            ids = self._platform_subscriptions().values()
            failed = any(self._state(subscription_id) == FAILED for subscription_id in ids)
            return {"state": FAILED if failed else PENDING}
        visible = {subscription.id for subscription in self._directory.visible_to(principal)}
        return {
            "state": READY,
            "months": [current, previous],
            "month": month,
            # 今月は、ここまでの実費で計算した見込み。月が替わると、前月の分として確定する。
            "provisional": month == current,
            **found,
            "rows": [row for row in found["rows"] if principal.admin or row["id"] in visible],
        }

    # --- 配賦 -----------------------------------------------------------------

    def _share(self, subscription: Subscription, month: str) -> dict[str, Any] | None:
        """このサブスクリプションに配賦される額。払い出したものでなければ、配賦しない。"""
        if subscription.kind != "landing-zone":
            return None
        found = self._allocated(month)
        if found is None:
            return {"state": PENDING}
        row = next((row for row in found["rows"] if row["id"] == subscription.id), None)
        if row is None:
            # 配賦を計算したあとに、払い出された。次に計算するまで、額は出せない。
            return {"state": PENDING}
        return {
            "state": READY,
            "amount": row["allocated"],
            "share": row["share"],
            "platform_total": found["platform"]["total"],
        }

    def _allocated(self, month: str) -> dict[str, Any] | None:
        """基盤の費用の内訳と、払い出しごとの配賦額。

        基盤の費用が読めていないか、まだ読んでいる途中のものがあれば None。
        払い出したものの費用が、1 度も読めずに失敗しているときは、待たない。その分を 0 として
        計算し、件数を `unread` で返す。作ったばかりのサブスクリプションは、権限が効くまで
        読めない（30 分ほど）。そこで待つと、1 つ払い出すたびに、全員の配賦が出なくなる。
        """
        platform = self._platform_subscriptions()
        landing = self._landing()
        records = {
            subscription_id: self._record(subscription_id)
            for subscription_id in [*platform.values(), *(s.id for s in landing)]
        }
        unread = {s.id for s in landing if records[s.id] is None and self._state(s.id) == FAILED}
        ready = {
            subscription_id: record
            for subscription_id, record in records.items()
            if record is not None
        }
        if len(ready) + len(unread) < len(records):
            return None
        currency = next(iter(ready.values()))["currency"]
        by_subscription = [
            {"name": label, "cost": _total(ready[subscription_id], month)}
            for label, subscription_id in platform.items()
        ]
        services: dict[str, float] = defaultdict(float)
        for subscription_id in platform.values():
            for item in ready[subscription_id]["items"]:
                if item[0] == month:
                    services[item[2] or _other()] += item[3]
        total = sum(row["cost"] for row in by_subscription)
        costs = {s.id: _total(ready[s.id], month) if s.id in ready else 0.0 for s in landing}
        base = sum(max(cost, 0.0) for cost in costs.values())
        amounts = allocate(total, costs, _decimals(currency))
        return {
            "currency": currency,
            "platform": {
                "total": total,
                "subscriptions": by_subscription,
                "services": _top(services),
            },
            "base": base,
            # 割り振り方。費用に比例、等分（全員の費用が 0 の月）、配賦しない（払い出しが 0 件）。
            "rule": "none" if not landing else "proportional" if base > 0 else "equal",
            # 費用を読めていない払い出しの数。その分は、0 として計算した。
            "unread": len(unread),
            "rows": [
                {
                    "id": s.id,
                    "name": s.display_name,
                    "cost": costs[s.id],
                    "share": (max(costs[s.id], 0.0) / base) if base > 0 else 1 / len(landing),
                    "allocated": amounts[s.id],
                }
                for s in landing
            ],
        }

    def _platform_subscriptions(self) -> dict[str, str]:
        """基盤の費用に数えるサブスクリプション。呼び名から ID。基盤用と、常設部分用。"""
        platform = self._platform
        found = {
            PLATFORM_LABELS.get(role, role): subscription_id
            for role, subscription_id in platform.subscriptions.items()
        }
        # 常設部分を、基盤用のどれかと同じサブスクリプションに置いているなら、二重に数えない。
        if platform.control_plane_subscription_id not in found.values():
            found[t("常設部分用", "Always-on part")] = platform.control_plane_subscription_id
        return found

    def _landing(self) -> list[Subscription]:
        return [s for s in self._directory.all() if s.kind == "landing-zone"]

    # --- 覚えている費用 -------------------------------------------------------

    def _record(self, subscription_id: str) -> dict[str, Any] | None:
        """覚えている費用。古ければ、読み直しを頼む。まだ 1 度も読めていなければ None。"""
        found = self._remembered(subscription_id) or self._stored(subscription_id)
        if found is None or self._clock() - found["at"] > self._fresh:
            self._ask(subscription_id)
            # テストと、見本のデータでの起動は、ここで読み終えている。
            found = self._remembered(subscription_id) or found
        return found

    def _remembered(self, subscription_id: str) -> dict[str, Any] | None:
        """メモリーにある費用。月が替わる前に読んだものは、今月と前月の組が合わないので、使わない。"""
        with self._lock:
            found = self._memory.get(subscription_id)
        return found if found and found["months"] == list(self._months()) else None

    def _state(self, subscription_id: str) -> str:
        with self._lock:
            return FAILED if subscription_id in self._failed else PENDING

    def _ask(self, subscription_id: str) -> None:
        """読み直しを、列に入れる。もう入っているか、少し前に失敗したものは、入れない。"""
        with self._lock:
            failed = self._failed.get(subscription_id)
            if subscription_id in self._queued or (failed and self._clock() - failed < RETRY):
                return
            self._queued.add(subscription_id)
        self._run(lambda: self._refresh(subscription_id))

    def _refresh(self, subscription_id: str) -> None:
        try:
            record = self._read(subscription_id)
            with self._lock:
                self._memory[subscription_id] = record
                self._failed.pop(subscription_id, None)
            try:
                self._records.put(COST, subscription_id, _pack(record))
            except Exception as error:
                # 読めた費用は、捨てない。保存できなかった分は、次に起動したときに、読み直す。
                log.warning("費用を保存できなかった（%s）: %s", subscription_id, error)
        except Exception as error:
            # 裏で動くので、ここで止める。画面には「読めませんでした」と出し、しばらくして試し直す。
            log.error("費用を読めなかった（%s）: %s", subscription_id, error)
            with self._lock:
                self._failed[subscription_id] = self._clock()
        finally:
            with self._lock:
                self._queued.discard(subscription_id)

    def _stored(self, subscription_id: str) -> dict[str, Any] | None:
        row = self._records.get(COST, subscription_id)
        if row is None:
            return None
        with self._lock:
            self._memory[subscription_id] = _unpack(row)
        return self._remembered(subscription_id)

    def _read(self, subscription_id: str) -> dict[str, Any]:
        """Azure から、今月と前月の費用を読む。"""
        current, previous = self._months()
        scope = f"/subscriptions/{subscription_id}"
        period = {
            "from": f"{previous}-01T00:00:00Z",
            "to": f"{self._today().isoformat()}T23:59:59Z",
        }
        counted = True
        try:
            daily = self._arm.cost(scope, _question(period, "Daily"))
            monthly = self._arm.cost(
                scope, _question(period, "Monthly", "ResourceId", "ServiceName")
            )
        except ArmError as error:
            if not _not_counted_yet(error):
                raise
            # 読めなかったことにすると、基盤の費用と配賦が、1〜2 日のあいだ、全員に出なくなる。
            # 費用のないものとして覚え、いつもの間隔で読み直す。
            daily, monthly, counted = [], [], False
        days = {_day(row["UsageDate"]): float(row["Cost"]) for row in daily}
        items = _fold(
            [
                str(row["BillingMonth"])[:7],
                str(row.get("ResourceId") or "").lower(),
                str(row.get("ServiceName") or ""),
                float(row["Cost"]),
            ]
            for row in monthly
        )
        kept = {item[1] for item in items}
        tags = {
            row["id"]: row["tags"]
            for row in self._arm.graph(TAGS_QUERY, subscriptions=[subscription_id])
            if row["id"] in kept
        }
        currencies = {row["Currency"] for row in [*daily, *monthly]}
        return {
            "at": self._clock(),
            "months": [current, previous],
            # 費用が 1 件もないと、通貨は分からない。請求の通貨は 1 つという前提で、ほかから借りる。
            "currency": currencies.pop() if currencies else self._known_currency(),
            "days": days,
            "items": items,
            "tags": tags,
            "counted": counted,
        }

    def _known_currency(self) -> str:
        with self._lock:
            return next((record["currency"] for record in self._memory.values()), "JPY")

    # --- 小さな道具 -----------------------------------------------------------

    def _months(self) -> tuple[str, str]:
        """今月と前月（YYYY-MM）。"""
        today = self._today()
        year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        return f"{today.year}-{today.month:02d}", f"{year}-{month:02d}"

    def _forecast(self, total: float) -> float:
        """月末の見込み。ここまでの 1 日あたりの平均が、月末まで続くとして計算する。"""
        today = self._today()
        return total / today.day * calendar.monthrange(today.year, today.month)[1]

    def _budget(self, subscription: Subscription) -> int | None:
        if subscription.kind == "landing-zone":
            budget = self._landing_zones().get(subscription.landing_zone, {}).get("budget")
            return int(budget) if budget else None
        for role, subscription_id in self._platform.subscriptions.items():
            if subscription_id == subscription.id:
                return self._platform.budgets.get(role)
        return None


def allocate(total: float, costs: Mapping[str, float], decimals: int) -> dict[str, float]:
    """基盤の費用 `total` を、費用に比例して割り振る（ADR-0015）。

    - 全員の費用が 0 なら、等分する
    - 通貨の最小の単位に丸める。丸めた後の合計が `total` に合うよう、端数の大きい順に 1 単位ずつ足す
    """
    if not costs:
        return {}
    weights = {name: max(cost, 0.0) for name, cost in costs.items()}
    base = sum(weights.values())
    unit = 10**decimals
    exact = {
        name: total * unit * (weight / base if base > 0 else 1 / len(costs))
        for name, weight in weights.items()
    }
    units = {name: math.floor(value) for name, value in exact.items()}
    left = round(total * unit) - sum(units.values())
    by_fraction = sorted(exact, key=lambda name: exact[name] - units[name], reverse=True)
    for name in by_fraction[:left]:
        units[name] += 1
    return {name: value / unit for name, value in units.items()}


def _not_counted_yet(error: ArmError) -> bool:
    """費用の集計（Cost Management）が、このサブスクリプションを、まだ知らないか。

    作ったばかりのサブスクリプションは、1〜2 日のあいだ、404 で断られる。断る文は、時間とともに
    変わる（2026-12-25、実環境で確認）。文には頼らず、404 で見分ける。

    - 作って 1 時間後: 「Given subscription … doesn't have valid WebDirect/AIRS offer type.」
    - 作って 3 時間後: 「GtmDimensionDataProvider.GetAzureSubscriptionsById returns null or
      empty list …」

    権限がない（403）、回数の上限（429）、Azure の側の失敗（5xx）は、ここに入れない。
    読めなかったことにして、しばらくして読み直す。
    """
    return error.status_code == 404


def _question(period: dict[str, str], granularity: str, *dimensions: str) -> dict[str, Any]:
    return {
        "type": "ActualCost",
        "timeframe": "Custom",
        "timePeriod": period,
        "dataset": {
            "granularity": granularity,
            "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": name} for name in dimensions],
        },
    }


def _fold(rows: Iterable[list[Any]]) -> list[list[Any]]:
    """月ごとに、費用の大きい `KEPT` 件だけをリソースの単位で残し、残りはサービスごとにまとめる。"""
    by_month: dict[str, list[list[Any]]] = defaultdict(list)
    for row in rows:
        by_month[row[0]].append(row)
    kept: list[list[Any]] = []
    for month, found in sorted(by_month.items()):
        found.sort(key=lambda row: row[3], reverse=True)
        kept += found[:KEPT]
        rest: dict[str, float] = defaultdict(float)
        for row in found[KEPT:]:
            rest[row[2]] += row[3]
        kept += [[month, "", service, cost] for service, cost in sorted(rest.items())]
    return kept


def _breakdown(items: list[list[Any]], name: Callable[[list[Any]], str]) -> list[dict[str, Any]]:
    totals: dict[str, float] = defaultdict(float)
    for item in items:
        totals[name(item)] += item[3]
    return _top(totals)


def _top(totals: Mapping[str, float]) -> list[dict[str, Any]]:
    """費用の大きい順に `SHOWN` 件。残りは「その他」にまとめる。"""
    ranked = sorted(totals.items(), key=lambda pair: pair[1], reverse=True)
    rows = [{"name": name, "cost": cost} for name, cost in ranked[:SHOWN]]
    rest = sum(cost for _, cost in ranked[SHOWN:])
    if len(ranked) > SHOWN:
        folded = len(ranked) - SHOWN
        name = t(
            f"{_other()}（{folded} 件）",
            f"{_other()} ({folded} {'item' if folded == 1 else 'items'})",
        )
        # 画面は、まとめた行を `folded` で見分ける（色を抑える）。
        rows.append({"name": name, "cost": rest, "folded": True})
    return rows


def _other() -> str:
    """名前のないもの（サービスの名前がない費用）と、まとめた残りの呼び名。"""
    return t("その他", "Other")


def _folded() -> str:
    """リソースの単位で覚えておかなかった費用（`KEPT` より後）。"""
    return t("（その他のリソース）", "(other resources)")


def _resource_group(item: list[Any]) -> str:
    if not item[1]:
        return _folded()
    found = _GROUP.search(item[1])
    return (
        found.group(1)
        if found
        else t("（リソースグループに入らないもの）", "(not in a resource group)")
    )


def _total(record: Mapping[str, Any], month: str, until: int = 31) -> float:
    """その月の、`until` 日までの費用の合計。"""
    return sum(
        cost
        for day, cost in record["days"].items()
        if day.startswith(month) and int(day[8:]) <= until
    )


def _decimals(currency: str) -> int:
    return 0 if currency in _NO_DECIMALS else 2


def _year_month(month: str) -> tuple[int, int]:
    return int(month[:4]), int(month[5:])


def _day(usage_date: Any) -> str:
    """Cost Management の日付（20261127 という数）を、2026-11-27 にする。"""
    text = str(usage_date)
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}"


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds")


def _pack(record: Mapping[str, Any]) -> dict[str, Any]:
    """テーブルの 1 行にする。長い文字列は 1 つの欄に入らないので、切って並べる。"""
    text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    parts = [text[start : start + _CHUNK] for start in range(0, len(text), _CHUNK)]
    return {"Parts": len(parts), **{f"V{number}": part for number, part in enumerate(parts)}}


def _unpack(row: Mapping[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = json.loads(
        "".join(row[f"V{number}"] for number in range(row["Parts"]))
    )
    return record
