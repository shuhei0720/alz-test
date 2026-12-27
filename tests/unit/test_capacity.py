"""データの容量を、適用のあいだだけ動かす処理（alzkit.capacity）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from alzkit import capacity
from alzkit.arm import ArmWriter
from alzkit.plan import Change

ID = (
    "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg-data-data"
    "/providers/Microsoft.Fabric/capacities/fabricdata0a1b2c3d"
)
WEEKDAYS = {"services": {"data": {"capacity": "F2", "hours": {"start": 9, "stop": 18}}}}
ALWAYS = {"services": {"data": {"capacity": "F2"}}}


class Token:
    token = "token"
    expires_on = 9999999999


class Credential:
    def get_token(self, *scopes: str) -> Token:
        return Token()


class Fabric:
    """容量の状態だけを持つ Azure。動かすときも止めるときも、途中の状態を 1 回はさむ。"""

    def __init__(self, state: str) -> None:
        self.states = [state]
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            action = request.url.path.rsplit("/", 1)[1]
            self.asked.append(action)
            self.states = {"resume": ["Resuming", "Active"], "suspend": ["Pausing", "Paused"]}[
                action
            ]
            return httpx.Response(202)
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return httpx.Response(200, json={"properties": {"state": state}})


def _arm(fabric: Fabric) -> ArmWriter:
    return ArmWriter(
        Credential(),
        transport=httpx.MockTransport(fabric),
        sleep=lambda _: None,
    )


def _capacity(*actions: str) -> Change:
    kind = f"{capacity.CAPACITY_TYPE}@2023-11-01"
    before = None if actions == ("create",) else {"id": ID, "type": kind}
    return Change(
        "module.data[0].azapi_resource.capacity", "azapi_resource", actions, before, {"type": kind}
    )


def _workspace(*actions: str) -> Change:
    address = 'module.data[0].fabric_workspace.team["sales"]'
    return Change(address, "fabric_workspace", actions, None, {})


@pytest.mark.req("FR-VND-14")
@pytest.mark.parametrize(
    ("state", "changes", "definition", "asked", "sleeps"),
    [
        # 夜に、チームを足す。動かして、後で止める。
        ("Paused", [_capacity("no-op"), _workspace("create")], WEEKDAYS, ["resume"], True),
        # 夜に、大きさを変える。
        ("Paused", [_capacity("update")], WEEKDAYS, ["resume"], True),
        # 容量に触らない適用と、消すだけの適用では、起こさない。
        ("Paused", [_capacity("no-op"), _workspace("no-op")], WEEKDAYS, [], False),
        ("Paused", [_capacity("no-op"), _workspace("delete")], WEEKDAYS, [], False),
        # 動いている昼間。
        ("Active", [_capacity("no-op"), _workspace("create")], WEEKDAYS, [], False),
        # 止まる途中なら、止まるのを待ってから動かす。
        ("Pausing", [_capacity("update")], WEEKDAYS, ["resume"], True),
        # いつも動かす容量が止まっていたら、動かしたままにする。
        ("Paused", [_capacity("no-op")], ALWAYS, ["resume"], False),
        # 初めて作るとき。まだない。
        ("Active", [_capacity("create"), _workspace("create")], WEEKDAYS, [], False),
        # データの一式のない払い出し。
        ("Active", [], {"services": {"ai": {}}}, [], False),
    ],
)
def test_the_capacity_runs_only_while_it_is_needed(
    state: str, changes: list[Change], definition: dict[str, Any], asked: list[str], sleeps: bool
) -> None:
    fabric = Fabric(state)
    if state == "Pausing":
        fabric.states = ["Pausing", "Paused"]
    with _arm(fabric) as arm:
        woken = capacity.wake(arm, changes, definition)
        assert fabric.asked == asked
        assert woken == (ID if sleeps else None)
        if woken:
            capacity.sleep(arm, woken)
    assert fabric.asked == asked + (["suspend"] if sleeps else [])
