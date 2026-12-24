"""Graph のクライアントが、読み取りだけを、待ってやり直すことの確認。"""

from __future__ import annotations

import httpx
import pytest

from alzkit.graph import GraphClient, GraphError

from .conftest import FakeCredential


def _client(handler, sleeps: list[float]) -> GraphClient:
    return GraphClient(
        FakeCredential(), transport=httpx.MockTransport(handler), sleep=sleeps.append
    )


def test_a_read_is_sent_again_after_the_connection_drops() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadError("connection reset by peer", request=request)
        return httpx.Response(200, json={"id": "group-1"})

    sleeps: list[float] = []
    with _client(handler, sleeps) as graph:
        assert graph.get("groups/group-1") == {"id": "group-1"}

    assert len(calls) == 2
    assert sleeps == [2.0]


def test_a_read_waits_as_long_as_graph_asks_when_it_is_busy() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json={})]
    sleeps: list[float] = []
    with _client(lambda request: answers.pop(0), sleeps) as graph:
        assert graph.get("groups/group-1") == {}

    assert sleeps == [3.0]


def test_a_read_gives_up_after_five_attempts() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("connection refused", request=request)

    sleeps: list[float] = []
    with _client(handler, sleeps) as graph, pytest.raises(httpx.ConnectError):
        graph.get("groups/group-1")

    assert len(calls) == 5
    assert sleeps == [2.0, 4.0, 8.0, 16.0]


def test_a_missing_object_is_not_waited_for() -> None:
    """「ない」は、答え。待つかどうかは、呼ぶ側が決める（作った直後の読み取りなど）。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})

    sleeps: list[float] = []
    with _client(handler, sleeps) as graph:
        assert graph.get_or_none("groups/group-1") is None

    assert len(calls) == 1
    assert sleeps == []


def test_a_write_is_not_sent_again_after_the_connection_drops() -> None:
    """届いていたら、二重になる（メンバーの追加は、2 回目が「すでにいる」で断られる）。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadError("connection reset by peer", request=request)

    sleeps: list[float] = []
    with _client(handler, sleeps) as graph, pytest.raises(httpx.ReadError):
        graph.post("groups/group-1/members/$ref", {"@odata.id": "directoryObjects/user-1"})

    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("method", ["post", "patch", "upsert"])
def test_a_write_is_not_sent_again_when_graph_is_busy(method: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, json={"error": {"code": "serviceNotAvailable"}})

    sleeps: list[float] = []
    with _client(handler, sleeps) as graph, pytest.raises(GraphError) as raised:
        getattr(graph, method)("groups/group-1", {"description": "x"})

    assert raised.value.status_code == 503
    assert len(calls) == 1
    assert sleeps == []
