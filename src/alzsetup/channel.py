"""画面とのやり取り。画面（ブラウザー）と、この実行（GitHub Actions）は、直接はつながらない。

利用者のリポジトリのブランチを 2 本、郵便受けに使う。どちらも、ファイルを 1 つだけ書き換える。

    setup/to-run     画面が書き、この実行が読む。すること 1 つ（id、name、body）
    setup/to-page    この実行が書き、画面が読む。いまの状態と、最後にしたことの答え

中身は暗号にする。公開のリポジトリでは、ブランチは誰でも読めるため。画面とこの実行が、その場で
鍵の組を作り、公開鍵だけを渡し合い（画面の分は、ワークフローの入力で届く）、共通の鍵を作る
（ECDH P-256、HKDF-SHA256、AES-256-GCM）。同じ決まりが portal/site/setup/channel.ts にもある。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ec import (
    ECDH,
    SECP256R1,
    EllipticCurvePublicKey,
    generate_private_key,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

log = logging.getLogger("alzsetup")

TO_RUN, TO_PAGE = "setup/to-run", "setup/to-page"
FILE = "message.json"
MESSAGE = "chore: 初期設定の画面とのやり取り（終わると消える）"
# 進み具合だけの変化を、画面に送る間隔（秒）。GitHub の書き込みは、1 時間に 500 回まで。
PACE = 10


@dataclass(frozen=True)
class Command:
    """画面から頼まれたこと。"""

    id: int
    name: str
    body: dict[str, Any]
    language: str


class Channel:
    def __init__(
        self,
        repository: httpx.Client,
        page_key: str,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`repository` は、`/repos/<所有者>/<名前>` を指すクライアント。

        `page_key` は、画面の公開鍵（圧縮しない形の Base64）。
        """
        self._http = repository
        self._clock = clock
        page = EllipticCurvePublicKey.from_encoded_point(SECP256R1(), base64.b64decode(page_key))
        own = generate_private_key(SECP256R1())
        shared = own.exchange(ECDH(), page)
        self._incoming, self._outgoing = (AESGCM(_key(shared, name)) for name in (TO_RUN, TO_PAGE))
        self._own_key = base64.b64encode(
            own.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        ).decode()
        self._etag = ""
        self._last = 0
        """最後に受け取った番号。同じものを、2 度しない。"""
        self._file = ""
        """画面へのファイルの、いまの中身の ID。書き換えに要る。"""
        self._sent = ""
        self._urgent: object = None
        self._sent_at = float("-inf")

    def receive(self) -> Command | None:
        """新しく頼まれたこと。なければ None。つながらないときも None（次に読む）。"""
        # 変わっていなければ 304 が返り、GitHub の回数の上限に数えられない。
        response = self._request(
            "GET",
            params={"ref": TO_RUN},
            headers={
                "Accept": "application/vnd.github.raw+json",
                **({"If-None-Match": self._etag} if self._etag else {}),
            },
        )
        if response is None or response.status_code != 200:
            return None
        self._etag = response.headers.get("etag", "")
        try:
            message = response.json()
            data = self._incoming.decrypt(
                base64.b64decode(message["iv"]), base64.b64decode(message["data"]), None
            )
        except (ValueError, KeyError, TypeError, InvalidTag):
            # 前の画面が置いたもの。
            return None
        command = Command(**json.loads(data))
        if command.id <= self._last:
            return None
        self._last = command.id
        return command

    def send(self, message: dict[str, Any], urgent: object) -> bool:
        """いまの状態と答えを、画面に送る。同じものは送らない。送り終わっていれば True。

        `urgent` が前と同じなら、進み具合だけの変化として、`PACE` 秒の間をあける。
        """
        text = json.dumps(message, ensure_ascii=False)
        if text == self._sent:
            return True
        if urgent == self._urgent and self._clock() - self._sent_at < PACE:
            return False
        iv = os.urandom(12)
        data = self._outgoing.encrypt(iv, text.encode(), None)
        content = json.dumps({"key": self._own_key, "iv": _b64(iv), "data": _b64(data)})
        body = {"message": MESSAGE, "branch": TO_PAGE, "content": _b64(content.encode())}
        if self._file:
            body["sha"] = self._file
        response = self._request("PUT", json=body)
        if response is not None and response.is_success:
            self._file = response.json()["content"]["sha"]
            self._sent, self._urgent, self._sent_at = text, urgent, self._clock()
            return True
        if response is not None and response.status_code in (409, 422):
            # 前の実行が置いたものがある。中身の ID を読んで、次に書き換える。
            found = self._request("GET", params={"ref": TO_PAGE})
            if found is not None and found.is_success:
                self._file = found.json()["sha"]
        return False

    def close(self) -> None:
        """ブランチを 2 本とも消す。"""
        for branch in (TO_RUN, TO_PAGE):
            try:
                self._http.delete(f"/git/refs/heads/{branch}")
            except httpx.HTTPError as error:
                log.warning("ブランチ %s を消せない: %s", branch, type(error).__name__)

    def _request(self, method: str, **kwargs: Any) -> httpx.Response | None:
        try:
            return self._http.request(method, f"/contents/{FILE}", **kwargs)
        except httpx.HTTPError as error:
            log.warning("GitHub につながらない: %s", type(error).__name__)
            return None


def _key(shared: bytes, direction: str) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=b"", info=direction.encode()).derive(shared)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()
