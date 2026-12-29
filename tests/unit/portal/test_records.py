"""ポータルの記録（テーブル）。"""

from __future__ import annotations

import json

import httpx
import pytest

from alzportal import demo
from alzportal.demo_azure import DemoCredential
from alzportal.demo_personas import BY_KEY
from alzportal.records import TABLE_API, Records, RecordsError

TANAKA = BY_KEY["tanaka"].principal
SATO = BY_KEY["sato"].principal


@pytest.mark.req("FR-PRT-08")
def test_events_are_kept_and_read_newest_first(table: demo.DemoTable) -> None:
    now = [1_800_000_000.0]
    records = Records(
        table.URL,
        "records",
        DemoCredential(),
        transport=table.transport(),
        clock=lambda: now[0],
    )
    table.rows.clear()

    records.add_event(TANAKA, "deploy", "11111111")
    now[0] += 60
    records.add_event(SATO, "destroy", "22222222")

    newest, oldest = records.events()
    assert (newest.who, newest.what, newest.target) == ("佐藤 花子", "destroy", "22222222")
    assert (oldest.who, oldest.what, oldest.target) == ("田中 恵", "deploy", "11111111")
    assert newest.at == "2027-01-15T08:01:00+00:00"
    # だれの操作かは、名前が変わっても追えるように、ID でも残す。
    assert table.rows[0]["WhoId"] == TANAKA.object_id


def test_two_events_in_the_same_moment_are_both_kept(table: demo.DemoTable) -> None:
    records = Records(
        table.URL,
        "records",
        DemoCredential(),
        transport=table.transport(),
        clock=lambda: 1.0,
    )
    table.rows.clear()

    records.add_event(TANAKA, "deploy", "1")
    records.add_event(TANAKA, "deploy", "2")

    assert len({row["RowKey"] for row in table.rows}) == 2


@pytest.mark.req("NFR-SEC-01")
def test_requests_carry_the_identity_token_and_the_api_version() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": []})

    records = Records(
        "https://account.table.core.windows.net",
        "records",
        DemoCredential(),
        transport=httpx.MockTransport(handle),
    )

    assert records.events(limit=5) == []

    (request,) = seen
    assert request.url.path == "/records()"
    assert request.url.params["$top"] == "5"
    assert request.headers["Authorization"] == "Bearer demo"
    assert request.headers["x-ms-version"] == TABLE_API
    assert request.headers["Accept"] == "application/json;odata=nometadata"


@pytest.mark.req("FR-PRT-08")
def test_failure_does_not_repeat_what_was_being_written() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"echo": json.loads(request.content)})

    records = Records(
        "https://account.table.core.windows.net",
        "records",
        DemoCredential(),
        transport=httpx.MockTransport(handle),
    )

    with pytest.raises(RecordsError) as raised:
        records.add_event(TANAKA, "deploy", "1")

    assert str(raised.value) == "POST /records -> 403"


def test_rows_are_added_once_read_and_partly_rewritten(table: demo.DemoTable) -> None:
    records = Records(table.URL, "records", DemoCredential(), transport=table.transport())
    table.rows.clear()

    assert records.add("request", "270115-0001", {"Who": "佐藤 花子", "Pull": 0}) is True
    # 同じ名前の行は、足さない（上書きしない）。
    assert records.add("request", "270115-0001", {"Who": "ほかの人"}) is False
    records.merge("request", "270115-0001", {"Pull": 12})

    found = records.get("request", "270115-0001")
    assert found is not None
    assert (found["Who"], found["Pull"]) == ("佐藤 花子", 12)
    assert records.get("request", "270115-9999") is None
    assert records.get("event", "270115-0001") is None
    with pytest.raises(RecordsError):
        records.merge("request", "270115-9999", {"Pull": 1})


def test_row_is_put_whole_whether_or_not_it_was_there(table: demo.DemoTable) -> None:
    records = Records(table.URL, "records", DemoCredential(), transport=table.transport())
    table.rows.clear()

    records.put("cost", "s1", {"At": 1, "V0": "a", "V1": "b"})
    # 置き直すと、前の欄は残らない。
    records.put("cost", "s1", {"At": 2, "V0": "c"})

    found = records.get("cost", "s1")
    assert found is not None
    assert (found["At"], found["V0"], "V1" in found) == (2, "c", False)


def test_rows_of_one_kind_are_read_to_the_end() -> None:
    """1 回に返るのは 1,000 行まで。続きの位置がヘッダーで返る間、読み続ける。"""
    asked: list[dict[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        if "NextRowKey" not in request.url.params:
            following = {
                "x-ms-continuation-NextPartitionKey": "request",
                "x-ms-continuation-NextRowKey": "270115-0002",
            }
            return httpx.Response(
                200, json={"value": [{"RowKey": "270115-0001"}]}, headers=following
            )
        return httpx.Response(200, json={"value": [{"RowKey": "270115-0002"}]})

    records = Records(
        "https://account.table.core.windows.net",
        "records",
        DemoCredential(),
        transport=httpx.MockTransport(handle),
    )

    assert [row["RowKey"] for row in records.rows("request")] == ["270115-0001", "270115-0002"]
    assert asked == [
        {"$filter": "PartitionKey eq 'request'"},
        {
            "$filter": "PartitionKey eq 'request'",
            "NextPartitionKey": "request",
            "NextRowKey": "270115-0002",
        },
    ]


def test_row_is_rewritten_with_merge_whatever_its_version() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    records = Records(
        "https://account.table.core.windows.net",
        "records",
        DemoCredential(),
        transport=httpx.MockTransport(handle),
    )

    records.merge("request", "270115-0001", {"Decision": "approved"})
    records.add("request", "270115-0002", {"Who": "佐藤 花子"})

    merge, add = seen
    assert merge.method == "MERGE"
    assert merge.url.path == "/records(PartitionKey='request',RowKey='270115-0001')"
    assert merge.headers["If-Match"] == "*"
    assert json.loads(merge.content) == {"Decision": "approved"}
    assert (add.method, add.url.path) == ("POST", "/records")
    assert add.headers["Prefer"] == "return-no-content"
    assert json.loads(add.content)["RowKey"] == "270115-0002"


def test_only_the_first_rows_are_read_when_limited(table: demo.DemoTable) -> None:
    records = Records(table.URL, "records", DemoCredential(), transport=table.transport())
    for key in ("3", "1", "2"):
        records.put("notify", key, {"State": "done"})

    assert [row["RowKey"] for row in records.rows("notify", 2)] == ["1", "2"]
    assert [row["RowKey"] for row in records.rows("notify")] == ["1", "2", "3"]
