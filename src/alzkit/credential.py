"""Azure の資格情報。

- GitHub Actions では、OIDC トークンをマネージド ID のトークンに交換する。シークレットは使わない。
  どの ID になるかは環境変数 `AZURE_CLIENT_ID` で決まる。
- 手元では `az login` のサインインを使う。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

import httpx

from alzkit.arm import TokenCredential, send
from alzkit.naming import ENTRA_TOKEN_EXCHANGE_AUDIENCE


def github_oidc_token(
    environ: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """実行中のジョブの OIDC トークンを GitHub から受け取る。

    パイプラインの Python の手順は、どれも最初にここを通る。
    混雑の応答と通信の切断は、待ってやり直す。
    """
    # GitHub が渡す URL には、すでに問い合わせ文字列がある。それを残して audience を足す。
    url = httpx.URL(environ["ACTIONS_ID_TOKEN_REQUEST_URL"]).copy_merge_params(
        {"audience": ENTRA_TOKEN_EXCHANGE_AUDIENCE}
    )
    headers = {"Authorization": f"Bearer {environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"}
    with httpx.Client(transport=transport, timeout=30) as http:
        response = send(http, "GET", url, headers=lambda: headers, resend=True, sleep=sleep)
    response.raise_for_status()
    return response.json()["value"]


def in_github_actions(environ: Mapping[str, str]) -> bool:
    return "ACTIONS_ID_TOKEN_REQUEST_URL" in environ and "AZURE_CLIENT_ID" in environ


def default_credential(tenant_id: str, environ: Mapping[str, str] | None = None) -> TokenCredential:
    environ = os.environ if environ is None else environ
    if in_github_actions(environ):
        from azure.identity import ClientAssertionCredential

        return ClientAssertionCredential(
            tenant_id=tenant_id,
            client_id=environ["AZURE_CLIENT_ID"],
            func=lambda: github_oidc_token(environ),
        )

    from azure.identity import AzureCliCredential

    return AzureCliCredential(tenant_id=tenant_id)
