"""データの一式（Microsoft Fabric）の容量を、適用のあいだだけ動かす（docs/adr/ADR-0054）。

止めている容量では、大きさの変更も、ワークスペースの作成と変更も断られる（消すことはできる。
2026-12-27、実環境で確認）。平日だけ動かす容量に、夜や休日の適用が来たら、適用の前に動かし、
終わったら止める。いつも動かす容量が止まっていたら、動かしたままにする。
"""

from collections.abc import Iterable, Mapping
from typing import Any

from alzkit.arm import ArmClient, writer
from alzkit.plan import FABRIC_TYPES, Change

CAPACITY_TYPE = "Microsoft.Fabric/capacities"
API_VERSION = "2023-11-01"


def existing(changes: Iterable[Change]) -> str | None:
    """もうある容量のリソース ID。plan にない（まだ作っていない）なら None。"""
    for change in changes:
        if change.arm_type == CAPACITY_TYPE and change.mode == "managed" and change.before:
            return str(change.before["id"])
    return None


def needs_running(changes: Iterable[Change]) -> bool:
    """容量が動いていないと、断られる変更があるか。"""
    return any(
        change.writes
        and (change.arm_type == CAPACITY_TYPE or change.terraform_type in FABRIC_TYPES)
        for change in changes
        if change.mode == "managed"
    )


def always_on(definition: Mapping[str, Any]) -> bool:
    """いつも動かす容量か。"""
    data = definition.get("services", {}).get("data")
    return data is not None and "hours" not in data


def wake(arm: ArmClient, changes: Iterable[Change], definition: Mapping[str, Any]) -> str | None:
    """適用に要るなら、止まっている容量を動かす。適用の後に止めるべき容量の ID を返す。"""
    changes = list(changes)
    capacity = existing(changes)
    keep = always_on(definition)
    if capacity is None or not (keep or needs_running(changes)):
        return None
    found = arm.wait_for(capacity, API_VERSION, _settled)
    if found["properties"]["state"] != "Paused":
        return None
    writer(arm).post(f"{capacity}/resume", API_VERSION)
    arm.wait_for(capacity, API_VERSION, _is_active)
    return None if keep else capacity


def sleep(arm: ArmClient, capacity: str) -> None:
    """適用のために動かした容量を、止める。"""
    writer(arm).post(f"{capacity}/suspend", API_VERSION)


def _settled(capacity: Mapping[str, Any]) -> bool:
    return capacity["properties"]["state"] in ("Active", "Paused")


def _is_active(capacity: Mapping[str, Any]) -> bool:
    return bool(capacity["properties"]["state"] == "Active")
