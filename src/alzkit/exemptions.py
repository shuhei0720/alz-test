"""払い出しの定義に書いた、ポリシーの適用除外（config/landing-zones/<名前>.yaml の exemptions）。

期限は任意。期限を書いたものは、期限の日の終わり（協定世界時）まで効き、過ぎたものは、次の実行で消える。
期限のないものは、定義から外すまで効く。作るのは stacks/landing-zones。ここには、期限の規則と、
MCSB のポリシー（mcsb）を書いたものを、Azure に作る適用除外に分ける規則を置く。
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import naming

# 期限までこの日数以内になったら、知らせる。
WARN_DAYS = 30


def today() -> datetime.date:
    """きょう（協定世界時）。期限は、協定世界時の日付で数える。"""
    return datetime.datetime.now(datetime.UTC).date()


def expires(item: Mapping[str, Any]) -> datetime.date | None:
    """期限の日。期限を書いていなければ None。"""
    written = item.get("expires")
    return datetime.date.fromisoformat(written) if written else None


def active(definition: Mapping[str, Any], on: datetime.date) -> list[Mapping[str, Any]]:
    """`on` の日に効かせる適用除外。Terraform（stacks/landing-zones/exemptions.tf）と同じ規則。

    廃止した払い出しには作らない（廃止用の管理グループには、元の割り当てが掛からない）。
    """
    if definition.get("decommissioned", False):
        return []
    return [
        item
        for item in definition.get("exemptions", [])
        if (last := expires(item)) is None or last >= on
    ]


def names(item: Mapping[str, Any]) -> list[str]:
    """Azure に作るかもしれない適用除外の名前。mcsb を書いたものは、MCSB の版ごとに 1 つ。"""
    if "mcsb" not in item:
        return [item["name"]]
    return [naming.benchmark_exemption_name(item["name"], version) for version in naming.BENCHMARK]


def expanded(
    item: Mapping[str, Any], members: Mapping[str, Mapping[str, list[str]]]
) -> list[dict[str, Any]]:
    """Azure に作る適用除外。Terraform（stacks/landing-zones/exemptions.tf）と同じ規則。

    assignment を書いたものは、そのまま 1 つ。mcsb を書いたものは、MCSB の版ごとに 1 つで、
    名前は <名前>-<版>、対象は、その版の割り当てのうち、書いたポリシーの参照 ID。その版に、書いた
    ポリシーが 1 つもなければ、作らない。`members` は、版ごとの、ポリシーの定義の名前
    （GUID、小文字）=> 参照 ID。
    """
    if "mcsb" not in item:
        return [dict(item)]
    rest = {key: value for key, value in item.items() if key not in ("name", "mcsb")}
    found = []
    for version, (assignment, _) in naming.BENCHMARK.items():
        references = sorted(
            {
                reference
                for guid in item["mcsb"]
                for reference in members.get(version, {}).get(guid.lower(), [])
            }
        )
        if references:
            found.append(
                {
                    **rest,
                    "name": naming.benchmark_exemption_name(item["name"], version),
                    "assignment": f"{naming.ROOT_GROUP}/{assignment}",
                    "policies": references,
                }
            )
    return found


@dataclass(frozen=True)
class Due:
    """期限が近いか、過ぎた適用除外。"""

    landing_zone: str
    name: str
    expires: datetime.date
    days_left: int
    """期限までの日数。期限の日は 0。過ぎていれば負。"""

    def __str__(self) -> str:
        state = "期限切れ。もう効いていない" if self.days_left < 0 else f"あと {self.days_left} 日"
        return f"{self.landing_zone} の {self.name}: 期限 {self.expires.isoformat()}（{state}）"


def due(
    definitions: Mapping[str, Mapping[str, Any]], on: datetime.date, within: int = WARN_DAYS
) -> list[Due]:
    """期限まで `within` 日以内か、期限を過ぎた適用除外。期限の早い順。

    期限のないものと、廃止した払い出しのもの（`active` が作らない）は、含めない。
    """
    found = [
        Due(name, item["name"], last, (last - on).days)
        for name, definition in definitions.items()
        if not definition.get("decommissioned", False)
        for item in definition.get("exemptions", [])
        if (last := expires(item)) is not None
    ]
    return sorted(
        (item for item in found if item.days_left <= within),
        key=lambda item: (item.expires, item.landing_zone, item.name),
    )
