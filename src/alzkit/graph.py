"""Microsoft Graph のクライアント。

種まき（`alzkit seed`）が、ポータルのサインイン用のアプリ登録と、ID への Graph の権限に使う。
ポータルは、チームのグループのメンバーを読み書きするのに使う（alzportal.teams）。
Entra ID のオブジェクトは、Azure Resource Manager では作れない。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from alzkit.arm import Bearer, TokenCredential, send

GRAPH_ENDPOINT = "https://graph.microsoft.com/v1.0"
# v1.0 にない設定だけ、beta で読み書きする（パスに、この URL を付けて渡す）。
GRAPH_BETA = "https://graph.microsoft.com/beta"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"


class GraphError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        self.status_code = response.status_code
        try:
            error = response.json()["error"]
            self.code = error["code"]
            self.message = error.get("message", "")
        except (ValueError, KeyError, TypeError):
            self.code = ""
            self.message = ""
        super().__init__(
            f"{response.request.method} {response.request.url} -> "
            f"{response.status_code} {self.code} {self.message}".rstrip()
        )


class GraphClient:
    def __init__(
        self,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        max_attempts: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._bearer = Bearer(credential, GRAPH_SCOPE)
        self._http = httpx.Client(base_url=GRAPH_ENDPOINT, transport=transport, timeout=60)
        self._max_attempts = max_attempts
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GraphClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(self, path: str, **params: str) -> dict[str, Any]:
        return self._request("GET", path, params=params).json()

    def get_or_none(self, path: str, **params: str) -> dict[str, Any] | None:
        """`get` と同じ。オブジェクトがなければ None。"""
        try:
            return self.get(path, **params)
        except GraphError as error:
            if error.status_code == 404:
                return None
            raise

    def list(self, path: str, **params: str) -> list[dict[str, Any]]:
        """一覧を、次ページをたどって全部返す。"""
        items: list[dict[str, Any]] = []
        response = self._request("GET", path, params=params)
        while True:
            page = response.json()
            items += page.get("value", [])
            next_link = page.get("@odata.nextLink")
            if not next_link:
                return items
            response = self._request("GET", next_link)

    def upsert(self, path: str, body: dict[str, Any]) -> None:
        """あれば更新し、なければ作る。`path` は、別名のキー（uniqueName など）で指す。"""
        self._request("PATCH", path, json=body, headers={"Prefer": "create-if-missing"})

    def patch(self, path: str, body: dict[str, Any]) -> None:
        self._request("PATCH", path, json=body)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """本文のない答え（204、参照の追加など）は、空の辞書にする。"""
        response = self._request("POST", path, json=body)
        return response.json() if response.content else {}

    def delete(self, path: str) -> None:
        self._request("DELETE", path)

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        extra = kwargs.pop("headers", {})
        # 待ってやり直すのは、読み取りだけ（混雑の応答と、通信の切断）。書き込みは、届いていたときに
        # 二重になる（メンバーの追加は、2 回目が「すでにいる」で断られる）ので、1 回だけ送る。
        read = method == "GET"
        response = send(
            self._http,
            method,
            url,
            headers=lambda: {"Authorization": self._bearer(), **extra},
            resend=read,
            max_attempts=self._max_attempts if read else 1,
            sleep=self._sleep,
            **kwargs,
        )
        if response.is_error:
            raise GraphError(response)
        return response
