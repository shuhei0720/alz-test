from __future__ import annotations

import httpx

from alzkit import credential


def test_github_oidc_token_is_requested_for_the_entra_audience() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": "jwt"})

    environ = {
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example/token?api-version=2.0",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
    }
    token = credential.github_oidc_token(environ, transport=httpx.MockTransport(handler))

    assert token == "jwt"
    assert seen[0].url.params["audience"] == "api://AzureADTokenExchange"
    assert seen[0].url.params["api-version"] == "2.0"
    assert seen[0].headers["Authorization"] == "Bearer request-token"


def test_github_oidc_token_is_requested_again_after_the_connection_drops() -> None:
    """パイプラインの Python の手順は、どれも最初にここを通る。1 回の切断で落とさない。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("connection reset by peer", request=request)
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"value": "jwt"})

    environ = {
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example/token?api-version=2.0",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
    }
    sleeps: list[float] = []
    token = credential.github_oidc_token(
        environ, transport=httpx.MockTransport(handler), sleep=sleeps.append
    )

    assert token == "jwt"
    assert len(calls) == 3
    assert sleeps == [2.0, 4.0]


def test_github_actions_is_detected_only_with_a_client_id() -> None:
    url = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example/token"}

    assert credential.in_github_actions({**url, "AZURE_CLIENT_ID": "id"}) is True
    assert credential.in_github_actions(url) is False
    assert credential.in_github_actions({}) is False


def test_default_credential_uses_the_job_identity_in_github_actions() -> None:
    environ = {
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example/token",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
        "AZURE_CLIENT_ID": "11111111-1111-1111-1111-111111111111",
    }
    made = credential.default_credential("22222222-2222-2222-2222-222222222222", environ)
    assert type(made).__name__ == "ClientAssertionCredential"

    local = credential.default_credential("22222222-2222-2222-2222-222222222222", {})
    assert type(local).__name__ == "AzureCliCredential"
