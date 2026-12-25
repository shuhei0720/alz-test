from __future__ import annotations

import json
import time
from dataclasses import dataclass

import httpx
import pytest

from alzkit.arm import ArmClient, ArmError, ArmOperationFailed, ArmWriter


@dataclass
class Token:
    token: str
    expires_on: int


class Credential:
    def __init__(self, lifetime: int = 3600) -> None:
        self.calls = 0
        self.lifetime = lifetime

    def get_token(self, *scopes: str) -> Token:
        assert scopes == ("https://management.azure.com/.default",)
        self.calls += 1
        return Token(f"token-{self.calls}", int(time.time()) + self.lifetime)


def _client(
    handler, credential: Credential | None = None, sleeps: list[float] | None = None
) -> ArmClient:
    return ArmClient(
        credential or Credential(),
        transport=httpx.MockTransport(handler),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def test_get_sends_token_and_api_version() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"name": "alz"})

    result = _client(handler).get(
        "/providers/Microsoft.Management/managementGroups/alz", "2023-04-01"
    )

    assert result == {"name": "alz"}
    assert seen[0].method == "GET"
    assert seen[0].url.host == "management.azure.com"
    assert seen[0].url.params["api-version"] == "2023-04-01"
    assert seen[0].headers["Authorization"] == "Bearer token-1"


def test_get_or_none_returns_none_only_for_404() -> None:
    status = {"value": 404}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status["value"], json={"error": {"code": "SomeCode"}})

    client = _client(handler)
    assert client.get_or_none("/x", "2020-01-01") is None

    status["value"] = 403
    with pytest.raises(ArmError) as raised:
        client.get_or_none("/x", "2020-01-01")
    assert raised.value.status_code == 403
    assert raised.value.code == "SomeCode"


def test_list_follows_next_link() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "page" not in request.url.params:
            next_link = "https://management.azure.com/subscriptions?api-version=2022-12-01&page=2"
            return httpx.Response(200, json={"value": [{"id": 1}], "nextLink": next_link})
        return httpx.Response(200, json={"value": [{"id": 2}]})

    assert list(_client(handler).list("/subscriptions", "2022-12-01")) == [{"id": 1}, {"id": 2}]


def test_throttled_request_is_retried_after_the_advised_delay() -> None:
    responses = [
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(503),
        httpx.Response(200, json={"ok": True}),
    ]
    sleeps: list[float] = []

    result = _client(lambda request: responses.pop(0), sleeps=sleeps).get("/x", "2020-01-01")

    assert result == {"ok": True}
    assert sleeps == [7.0, 4.0]


def test_delay_advised_in_a_header_of_the_service_is_followed() -> None:
    # Cost Management は、待つ秒数を、Retry-After ではなく独自の名前のヘッダーで返す。
    throttled = httpx.Response(
        429,
        headers={
            "x-ms-ratelimit-microsoft.costmanagement-clienttype-retry-after": "7",
            "x-ms-ratelimit-microsoft.costmanagement-entity-retry-after": "12",
            "x-ms-ratelimit-microsoft.costmanagement-qpu-remaining": "QueriesPerHour:595",
        },
    )
    responses = [throttled, httpx.Response(200, json={"ok": True})]
    sleeps: list[float] = []

    _client(lambda request: responses.pop(0), sleeps=sleeps).get("/x", "2020-01-01")

    assert sleeps == [12.0]


def test_cost_rows_are_named_by_their_columns_and_pages_are_followed() -> None:
    asked: list[tuple[str, dict]] = []

    def page(rows: list[list], next_link: str | None) -> httpx.Response:
        columns = [{"name": name} for name in ("Cost", "UsageDate", "Currency")]
        return httpx.Response(
            200, json={"properties": {"columns": columns, "rows": rows, "nextLink": next_link}}
        )

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append((str(request.url), json.loads(request.content)))
        if len(asked) == 1:
            return page([[120.5, 20261201, "JPY"]], "https://management.azure.com/next?page=2")
        return page([[80.0, 20261202, "JPY"]], None)

    body = {"type": "ActualCost", "timeframe": "MonthToDate"}
    rows = _client(handler).cost("/subscriptions/s1", body)

    assert rows == [
        {"Cost": 120.5, "UsageDate": 20261201, "Currency": "JPY"},
        {"Cost": 80.0, "UsageDate": 20261202, "Currency": "JPY"},
    ]
    assert asked[0][0].startswith(
        "https://management.azure.com/subscriptions/s1/providers/Microsoft.CostManagement/query?"
    )
    # 次のページも、同じ問い合わせの本文で読む。
    assert asked[1] == ("https://management.azure.com/next?page=2", body)


def test_retries_stop_at_the_limit() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(503)

    with pytest.raises(ArmError):
        _client(handler).get("/x", "2020-01-01")
    assert calls["count"] == 5


def _reset_once(response: httpx.Response) -> tuple[list[httpx.Request], object]:
    """1 回目は接続がリセットされ、2 回目からは `response` を返す。"""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            raise httpx.ReadError("[Errno 104] Connection reset by peer", request=request)
        return response

    return seen, handler


def test_reads_are_sent_again_when_the_connection_is_reset() -> None:
    seen, handler = _reset_once(httpx.Response(200, json={"ok": True}))
    sleeps: list[float] = []

    assert _client(handler, sleeps=sleeps).get("/x", "2020-01-01") == {"ok": True}
    assert len(seen) == 2
    assert sleeps == [2.0]


def test_read_only_posts_are_sent_again_when_the_connection_is_reset() -> None:
    seen, handler = _reset_once(httpx.Response(200, json={"data": [{"id": 1}]}))

    assert _client(handler).graph("resources | take 1") == [{"id": 1}]
    assert [request.method for request in seen] == ["POST", "POST"]


def test_operations_are_not_sent_again_when_the_connection_is_reset() -> None:
    # 操作（POST）は、Azure に届いたかが分からない。もう一度送ると、2 回実行されうる。
    seen, handler = _reset_once(httpx.Response(200, json={}))
    writer = ArmWriter(Credential(), transport=httpx.MockTransport(handler), sleep=lambda _: None)

    with pytest.raises(httpx.ReadError):
        writer.post("/x/start", "2020-01-01")
    assert len(seen) == 1


def test_operations_that_are_safe_to_repeat_are_sent_again_when_asked() -> None:
    seen, handler = _reset_once(httpx.Response(200, json={}))
    writer = ArmWriter(Credential(), transport=httpx.MockTransport(handler), sleep=lambda _: None)

    assert writer.post("/x/triggerEvaluation", "2020-01-01", resend=True) == {}
    assert [request.method for request in seen] == ["POST", "POST"]


def test_resets_stop_at_the_limit() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(httpx.ConnectError):
        _client(handler).get("/x", "2020-01-01")
    assert calls["count"] == 5


def test_client_errors_are_not_retried() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(403, text="not json")

    with pytest.raises(ArmError) as raised:
        _client(handler).get("/x", "2020-01-01")
    assert calls["count"] == 1
    assert raised.value.code == ""


def test_graph_pages_with_skip_token_and_scopes() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "$skipToken" not in body["options"]:
            return httpx.Response(200, json={"data": [{"n": 1}], "$skipToken": "next"})
        return httpx.Response(200, json={"data": [{"n": 2}]})

    rows = _client(handler).graph("resources | project n", management_groups=["alz"])

    assert rows == [{"n": 1}, {"n": 2}]
    assert bodies[0]["managementGroups"] == ["alz"]
    assert bodies[0]["options"] == {"resultFormat": "objectArray"}
    assert bodies[1]["options"]["$skipToken"] == "next"
    assert "subscriptions" not in bodies[0]


def test_query_posts_read_actions_and_follows_pages() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "$skiptoken" in request.url.params:
            return httpx.Response(200, json={"value": [{"n": 2}]})
        next_link = "https://management.azure.com/x/queryResults?api-version=1&$skiptoken=t"
        return httpx.Response(200, json={"value": [{"n": 1}], "@odata.nextLink": next_link})

    client = _client(handler)

    rows = list(client.query("/x/queryResults", "2019-10-01", **{"$filter": "a eq 'b'"}))

    assert rows == [{"n": 1}, {"n": 2}]
    assert [request.method for request in seen] == ["POST", "POST"]
    assert dict(seen[0].url.params) == {"api-version": "2019-10-01", "$filter": "a eq 'b'"}
    # 読み取り用のクライアントは、変更する操作を送らない。
    with pytest.raises(ValueError, match="commit"):
        list(client.query("/x/commit", "2026-03-01", {}))
    assert len(seen) == 2


def test_check_asks_without_changing_anything() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"contentEvaluationResult": {"policyEvaluations": []}})

    client = _client(handler)

    result = client.check("/x/checkPolicyRestrictions", "2024-10-01", {"resourceDetails": {}})

    assert result == {"contentEvaluationResult": {"policyEvaluations": []}}
    assert [(request.method, request.url.path) for request in seen] == [
        ("POST", "/x/checkPolicyRestrictions")
    ]
    with pytest.raises(ValueError, match="delete"):
        client.check("/x/delete", "2024-10-01", {})
    assert len(seen) == 1

    # デプロイの事前検証も、何も変更しない。
    client.check("/x/deployments/y/validate", "2024-11-01", {})
    assert seen[-1].url.path == "/x/deployments/y/validate"
    # 使用量の問い合わせ（get で始まる操作）も。割り当ては、受け付けない。
    client.check("/x/ipamPools/y/getPoolUsage", "2026-03-01", {})
    assert seen[-1].url.path == "/x/ipamPools/y/getPoolUsage"
    with pytest.raises(ValueError, match="allocateResourcePrefixes"):
        client.check("/x/ipamPools/y/allocateResourcePrefixes", "2026-03-01", {})
    assert len(seen) == 3


def test_error_keeps_the_response_text() -> None:
    """原因が入れ子になっているエラー（ポリシーによる拒否など）を、本文から調べられること。"""
    body = {
        "error": {
            "code": "InvalidTemplateDeployment",
            "details": [{"code": "RequestDisallowedByPolicy"}],
        }
    }
    client = _client(lambda request: httpx.Response(400, json=body))

    with pytest.raises(ArmError) as caught:
        client.check("/x/deployments/y/validate", "2024-11-01", {})

    assert caught.value.code == "InvalidTemplateDeployment"
    assert "RequestDisallowedByPolicy" in caught.value.text


def test_token_is_reused_until_close_to_expiry() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    fresh = Credential(lifetime=3600)
    client = _client(handler, fresh)
    client.get("/x", "2020-01-01")
    client.get("/x", "2020-01-01")
    assert fresh.calls == 1

    expiring = Credential(lifetime=60)
    client = _client(handler, expiring)
    client.get("/x", "2020-01-01")
    client.get("/x", "2020-01-01")
    assert expiring.calls == 2


def _writer(handler, sleeps: list[float] | None = None, **kwargs) -> ArmWriter:
    return ArmWriter(
        Credential(),
        transport=httpx.MockTransport(handler),
        sleep=(sleeps if sleeps is not None else []).append,
        **kwargs,
    )


def test_put_waits_for_the_async_operation_then_returns_the_resource() -> None:
    status_url = "https://management.azure.com/operations/1?api-version=2020-01-01"
    statuses = ["InProgress", "InProgress", "Succeeded"]
    calls: list[str] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "PUT":
            assert json.loads(request.content) == {"location": "japaneast"}
            return httpx.Response(201, json={}, headers={"Azure-AsyncOperation": status_url})
        if request.url.path == "/operations/1":
            return httpx.Response(200, json={"status": statuses.pop(0)})
        return httpx.Response(200, json={"name": "done"})

    result = _writer(handler, sleeps).put("/x", "2020-01-01", {"location": "japaneast"})

    assert result == {"name": "done"}
    assert calls == [
        "PUT /x",
        "GET /operations/1",
        "GET /operations/1",
        "GET /operations/1",
        "GET /x",
    ]
    assert sleeps == [5.0, 5.0]


def _missing(path: str) -> httpx.Response:
    error = {"code": "NotFound", "message": f"'{path}' not found"}
    return httpx.Response(404, json={"error": error})


def test_put_rereads_while_azure_says_the_written_resource_is_missing() -> None:
    """2026-12-25、実環境。受け付けられた書き込みの直後の読み取りが、404 になった。"""
    answers = [_missing("/x"), _missing("/x"), httpx.Response(200, json={"name": "done"})]
    calls: list[str] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(200, json={}) if request.method == "PUT" else answers.pop(0)

    result = _writer(handler, sleeps).put("/x", "2020-01-01", {"location": "japaneast"})

    assert result == {"name": "done"}
    # 書き込みは、やり直さない。
    assert calls == ["PUT", "GET", "GET", "GET"]
    assert sleeps == [5.0, 5.0]


def test_put_gives_up_on_a_written_resource_that_stays_missing() -> None:
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={}) if request.method == "PUT" else _missing("/x")

    with pytest.raises(ArmError) as refused:
        _writer(handler, sleeps).put("/x", "2020-01-01", {})

    assert refused.value.status_code == 404
    assert sum(sleeps) == 120.0


def test_put_does_not_wait_on_other_refusals_of_the_read() -> None:
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(200, json={})
        return httpx.Response(403, json={"error": {"code": "AuthorizationFailed", "message": "no"}})

    with pytest.raises(ArmError) as refused:
        _writer(handler, sleeps).put("/x", "2020-01-01", {})

    assert refused.value.status_code == 403
    assert sleeps == []


def test_failed_async_operation_raises_with_the_error_code() -> None:
    status_url = "https://management.azure.com/operations/1?api-version=2020-01-01"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(202, headers={"Azure-AsyncOperation": status_url})
        return httpx.Response(
            200, json={"status": "Failed", "error": {"code": "Denied", "message": "no"}}
        )

    with pytest.raises(ArmOperationFailed) as raised:
        _writer(handler).put("/x", "2020-01-01", {})
    assert raised.value.code == "Denied"


def test_accepted_request_without_status_url_polls_the_location() -> None:
    location = "https://management.azure.com/operationresults/1?api-version=2020-01-01"
    pending = [202, 202, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(202, headers={"Location": location})
        return httpx.Response(pending.pop(0), headers={"Location": location})

    sleeps: list[float] = []
    _writer(handler, sleeps).post("/x", "2020-01-01")

    assert pending == []
    assert len(sleeps) == 2


def test_polling_gives_up_after_the_timeout() -> None:
    status_url = "https://management.azure.com/operations/1?api-version=2020-01-01"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(202, headers={"Azure-AsyncOperation": status_url})
        return httpx.Response(200, json={"status": "InProgress"})

    with pytest.raises(TimeoutError):
        _writer(handler, poll_interval=5, poll_timeout=20).put("/x", "2020-01-01", {})


def test_register_provider_waits_until_registered() -> None:
    states = ["Registering", "Registering", "Registered"]
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(request.url.path)
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"registrationState": states.pop(0)})

    sleeps: list[float] = []
    _writer(handler, sleeps).register_provider("sub", "Microsoft.Storage")

    assert posted == ["/subscriptions/sub/providers/Microsoft.Storage/register"]
    assert states == []
    assert len(sleeps) == 2


def test_error_not_wrapped_in_error_is_read_too() -> None:
    # Entra ID の診断設定の API は、エラーを error で包まずに返す。
    unwrapped = httpx.Response(409, json={"code": "Conflict", "message": "Data sink used"})
    with pytest.raises(ArmError) as raised:
        _client(lambda request: unwrapped).get("/x", "2020-01-01")
    assert (raised.value.code, raised.value.message) == ("Conflict", "Data sink used")


def test_put_when_free_waits_only_while_azure_says_busy() -> None:
    busy = httpx.Response(409, json={"code": "Conflict", "message": "Data sink used"})
    other = httpx.Response(409, json={"error": {"code": "Conflict", "message": "Something else"}})
    done = httpx.Response(200, json={"id": "/x"})
    responses = [busy, busy, done, done]
    sleeps: list[float] = []
    writer = _writer(lambda request: responses.pop(0), sleeps, poll_interval=3.0)

    def still_used(error: ArmError) -> bool:
        return "Data sink" in error.message

    assert writer.put_when_free("/x", "2020-01-01", {}, still_used) == {"id": "/x"}
    assert sleeps == [3.0, 3.0]

    responses[:] = [other]
    with pytest.raises(ArmError, match="Something else"):
        writer.put_when_free("/x", "2020-01-01", {}, still_used)


def test_delete_treats_a_missing_resource_as_deleted_only_when_asked() -> None:
    """`missing_ok` のときだけ、もうないもの（404）を消えたものとして扱う。ほかの断りは上げる。"""

    def refused(status: int, code: str) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": code, "message": "-"}})

    gone = refused(404, "ResourceGroupNotFound")
    denied = refused(403, "AuthorizationFailed")

    _writer(lambda request: gone, []).delete("/x", "2020-01-01", missing_ok=True)
    with pytest.raises(ArmError, match="ResourceGroupNotFound"):
        _writer(lambda request: gone, []).delete("/x", "2020-01-01")
    with pytest.raises(ArmError, match="AuthorizationFailed"):
        _writer(lambda request: denied, []).delete("/x", "2020-01-01", missing_ok=True)
