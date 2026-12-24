"""画面とのやり取り。公開のリポジトリに置いても、ほかの人には読めず、頼めないこと。"""

from __future__ import annotations

import json

import httpx
import pytest

from alzkit.paths import RepoPaths
from alzsetup.channel import PACE, TO_PAGE, TO_RUN, Channel
from tests.setup_world import World
from tests.unit.setup.page import PageSide, client

pytestmark = pytest.mark.req("FR-SET-03")


@pytest.fixture
def world(repo: RepoPaths) -> World:
    return World(repo)


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_both_sides_read_each_other(world: World) -> None:
    page = PageSide(world)
    channel = Channel(client(world), page.key)
    assert channel.receive() is None

    assert channel.send({"state": "はじめ"}, "a")
    assert page.read() == {"state": "はじめ"}
    page.write("run", {"root_id": "alz"})
    command = channel.receive()
    assert command and (command.name, command.body) == ("run", {"root_id": "alz"})
    # 同じものは、2 度しない。
    assert channel.receive() is None


def test_messages_are_not_readable_in_the_repository(world: World) -> None:
    page = PageSide(world)
    channel = Channel(client(world), page.key)
    channel.send({"state": "秘密の値"}, "a")
    page.write("hello", {"pem": "鍵の中身"})
    stored = "".join(json.dumps(json.loads(data)) for data in world.files.values())
    for word in ("秘密の値", "鍵の中身", "hello"):
        assert word not in stored and json.dumps(word)[1:-1] not in stored


def test_strangers_and_old_messages_are_ignored(world: World) -> None:
    """ほかの鍵で書いたものと、番号が前より小さいもの（前に見たものの写し）は、受け取らない。"""
    page, stranger = PageSide(world), PageSide(world)
    channel = Channel(client(world), page.key)
    channel.send({}, "a")
    stranger.write("run", {})
    assert channel.receive() is None

    page.write("check", {}, number=5)
    copy = world.files[TO_RUN]
    assert channel.receive()
    page.write("run", {}, number=6)
    assert channel.receive()
    world.files[TO_RUN] = copy
    assert channel.receive() is None


def test_progress_is_sent_slowly_and_everything_else_at_once(world: World) -> None:
    """GitHub への書き込みには、回数の上限がある。"""
    page, clock = PageSide(world), Clock()
    channel = Channel(client(world), page.key, clock=clock)
    assert channel.send({"count": 1}, "始めた")
    assert not channel.send({"count": 2}, "始めた")
    assert page.read() == {"count": 1}
    clock.now = PACE
    assert channel.send({"count": 2}, "始めた")
    assert channel.send({"count": 3}, "止まった")
    assert page.read() == {"count": 3}


def test_message_left_by_an_earlier_run_is_replaced(world: World) -> None:
    page = PageSide(world)
    Channel(client(world), page.key).send({"from": "前の実行"}, "a")
    channel = Channel(client(world), page.key)
    assert not channel.send({"from": "いまの実行"}, "a")
    assert channel.send({"from": "いまの実行"}, "a")
    assert page.read() == {"from": "いまの実行"}


def test_nothing_is_left_in_the_repository(world: World) -> None:
    channel = Channel(client(world), PageSide(world).key)
    channel.close()
    assert not {TO_RUN, TO_PAGE} & set(world.files)


def test_lost_connections_are_tried_again_later(world: World) -> None:
    def offline(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    http = httpx.Client(base_url="https://x", transport=httpx.MockTransport(offline))
    channel = Channel(http, PageSide(world).key)
    assert channel.receive() is None
    assert not channel.send({}, "a")
    channel.close()
