"""GitHub App の秘密鍵。キーコンテナー（Azure Key Vault）に置き、取り出さない。

ポータルがすることは 3 つ。鍵があるかを読む、GitHub から受け取った鍵を取り込む、署名を依頼する。
取り込んだ鍵の秘密の部分は、だれも取り出せない（キーコンテナーが返さない）。
ポータルの ID が持つのも、この 3 つの操作だけ（種まきが作るロール）。
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from alzkit.arm import Bearer, TokenCredential

VAULT_SCOPE = "https://vault.azure.net/.default"
KEY_API = "2025-07-01"
KEY_NAME = "github-app"


class VaultError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        # 本文は載せない。鍵の中身を含むリクエストの写しが、エラーに入らないようにする。
        super().__init__(
            f"{response.request.method} {response.request.url.path} -> {response.status_code}"
        )


@dataclass(frozen=True)
class Key:
    id: str
    """版まで含む、鍵の ID（`https://<キーコンテナー>/keys/github-app/<版>`）。"""
    tags: dict[str, str]
    """鍵に付けた札（GitHub App の ID と名前）。"""


class Signer(Protocol):
    """GitHub App の鍵の置き場所。ポータルではキーコンテナー、初期設定の作業ではメモリー。"""

    def read(self) -> Key | None: ...
    def import_pem(self, pem: str, tags: Mapping[str, str]) -> None: ...
    def sign(self, key: Key, message: bytes) -> bytes: ...


class SigningKey:
    def __init__(
        self,
        vault_uri: str,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._bearer = Bearer(credential, VAULT_SCOPE)
        # どの画面も、初期設定が済んでいるかを見る。応えないときに、画面を長く待たせない。
        self._http = httpx.Client(base_url=vault_uri, transport=transport, timeout=10)

    def read(self) -> Key | None:
        """いまの版の鍵。秘密の部分は、返ってこない。鍵がなければ None。"""
        response = self._request("GET", f"/keys/{KEY_NAME}")
        if response.status_code == 404:
            return None
        found = self._checked(response).json()
        return Key(found["key"]["kid"], dict(found.get("tags") or {}))

    def import_pem(self, pem: str, tags: Mapping[str, str]) -> None:
        """PEM 形式の RSA の秘密鍵を取り込む。同じ名前の鍵があれば、新しい版になる。"""
        key = load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, RSAPrivateKey):
            raise ValueError("RSA の秘密鍵ではありません")
        body = {"key": {**jwk(key), "key_ops": ["sign"]}, "tags": dict(tags)}
        self._checked(self._request("PUT", f"/keys/{KEY_NAME}", json=body))

    def sign(self, key: Key, message: bytes) -> bytes:
        """`message` の RS256 の署名（SHA-256 のハッシュ値への、RSASSA-PKCS1-v1_5 の署名）。"""
        body = {"alg": "RS256", "value": _encode(hashlib.sha256(message).digest())}
        # 署名は、版を指定して依頼する（キーコンテナーの決まり）。
        path = f"{urlsplit(key.id).path}/sign"
        return _decode(self._checked(self._request("POST", path, json=body)).json()["value"])

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return self._http.request(
            method,
            path,
            params={"api-version": KEY_API},
            headers={"Authorization": self._bearer()},
            **kwargs,
        )

    @staticmethod
    def _checked(response: httpx.Response) -> httpx.Response:
        if response.is_error:
            raise VaultError(response)
        return response


def jwk(key: RSAPrivateKey) -> dict[str, str]:
    """キーコンテナーが受け取る形（JSON Web Key）。"""
    private = key.private_numbers()
    public = private.public_numbers
    numbers = {
        "n": public.n,
        "e": public.e,
        "d": private.d,
        "p": private.p,
        "q": private.q,
        "dp": private.dmp1,
        "dq": private.dmq1,
        "qi": private.iqmp,
    }
    return {"kty": "RSA"} | {
        name: _encode(value.to_bytes((value.bit_length() + 7) // 8, "big"))
        for name, value in numbers.items()
    }


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
