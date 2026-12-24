"""利用者ごとの、エージェントを使える量（FR-AGT-13、docs/adr/ADR-0036-agents-on-foundry-projects.md）。

量は、使ったトークン数をモデルの単価で円に換算して数える。枠は 2 つ。

- 短い枠: `config/settings.yaml` の `agents.window_hours` 時間で、`window_yen` 円まで
- 週の枠: 7 日で、`weekly_yen` 円まで

どちらも、枠の外で最初に質問したときから数え、その時間がたつと 0 に戻る。どちらかを使い切ると、
戻るまで質問を受け付けない。使い切る前に始めた回答は、最後まで返し、使った分を足す（枠を超えてよい）。
基盤管理者には掛けないが、使った分は数える。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from alzkit.config import AgentLimits

WEEK_HOURS = 7 * 24
WARN = 80
"""使った割合がこれを超えたら、画面で知らせる（%）。"""


@dataclass(frozen=True)
class Window:
    key: str
    """`window`（短い枠）か `weekly`（週の枠）。"""
    hours: int
    limit: int
    """使える量（円）。"""
    used: float
    started: datetime | None
    """枠が始まった時刻。枠の外なら None。"""

    @property
    def resets(self) -> datetime | None:
        return self.started + timedelta(hours=self.hours) if self.started else None

    @property
    def percent(self) -> int:
        return min(100, math.floor(self.used / self.limit * 100)) if self.limit else 100

    @property
    def exhausted(self) -> bool:
        return self.used >= self.limit

    def described(self) -> dict[str, Any]:
        resets = self.resets
        return {
            "key": self.key,
            "hours": self.hours,
            "limit": self.limit,
            "used": round(self.used, 2),
            "percent": self.percent,
            "resets": resets.isoformat(timespec="seconds") if resets else None,
        }


_FIELDS = {"window": ("WindowStart", "WindowYen"), "weekly": ("WeekStart", "WeekYen")}


def windows(row: Mapping[str, Any] | None, limits: AgentLimits, now: datetime) -> list[Window]:
    """`now` の時点の、2 つの枠。`row` は、記録に残した枠（なければ None）。"""
    row = row or {}
    found = []
    for key, hours, limit in (
        ("window", limits.window_hours, limits.window_yen),
        ("weekly", WEEK_HOURS, limits.weekly_yen),
    ):
        start_field, used_field = _FIELDS[key]
        started = datetime.fromisoformat(row[start_field]) if row.get(start_field) else None
        if started is None or now >= started + timedelta(hours=hours):
            found.append(Window(key, hours, limit, 0.0, None))
        else:
            found.append(Window(key, hours, limit, float(row.get(used_field) or 0), started))
    return found


def added(current: list[Window], yen: float, asked: datetime) -> dict[str, Any]:
    """使った分を足した枠（記録に書く欄）。枠の外なら、質問した時刻から新しい枠を始める。"""
    fields: dict[str, Any] = {}
    for window in current:
        start_field, used_field = _FIELDS[window.key]
        started = window.started or asked
        fields[start_field] = started.astimezone(UTC).isoformat(timespec="seconds")
        # テーブルが小数（Edm.Double）として受け取るよう、いつも小数で書く。
        fields[used_field] = float(round(window.used + yen, 6))
    return fields


def blocking(current: list[Window]) -> Window | None:
    """使い切った枠。2 つとも使い切っていれば、戻るのが遅いほう。"""
    exhausted = [window for window in current if window.exhausted]
    return max(exhausted, key=lambda window: window.resets or _NEVER, default=None)


_NEVER = datetime.min.replace(tzinfo=UTC)
