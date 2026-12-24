"""サインインした人。

サインインは Container Apps の組み込み認証が行う。アプリには、認証済みの人の情報が
`X-MS-CLIENT-PRINCIPAL` ヘッダー（JSON を Base64 にしたもの）で届く。外からこのヘッダーを付けても、
組み込み認証が取り除く。組み込み認証を通らずに届いたリクエストのヘッダーは、信じない（`from_sign_in`）。
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from alzportal.i18n import t

PRINCIPAL_HEADER = "x-ms-client-principal"
ADMIN_ROLE = "admin"

# 組み込み認証は、クレームの名前を長い形式に置き換えることがある。両方を受け付ける。
OBJECT_ID_CLAIMS = ("http://schemas.microsoft.com/identity/claims/objectidentifier", "oid")
NAME_CLAIMS = ("name", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name")
EMAIL_CLAIMS = (
    "preferred_username",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
)
ROLE_CLAIMS = ("roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role")
# オブジェクト ID は、Azure への問い合わせの条件に入れる。GUID の形のものだけを通す。
OBJECT_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Principal:
    object_id: str
    name: str
    email: str
    admin: bool
    """基盤管理者か（アプリ登録のアプリロール `admin`）。"""


class NotSignedIn(Exception):
    """認証済みの人の情報がない、または読めない。"""


def parse_principal(header: str | None) -> Principal:
    if not header:
        raise NotSignedIn(t("サインインの情報がありません", "No sign-in information"))
    try:
        data = json.loads(base64.b64decode(header, validate=True))
        claims: dict[str, list[str]] = {}
        for claim in data["claims"]:
            claims.setdefault(str(claim["typ"]), []).append(str(claim["val"]))
    except (binascii.Error, ValueError, KeyError, TypeError) as error:
        raise NotSignedIn(
            t("サインインの情報を読めません", "The sign-in information cannot be read")
        ) from error

    object_id = _first(claims, OBJECT_ID_CLAIMS).lower()
    if not OBJECT_ID.fullmatch(object_id):
        raise NotSignedIn(
            t(
                "サインインの情報に、オブジェクト ID がありません",
                "The sign-in information has no object ID",
            )
        )
    roles = {role for name in ROLE_CLAIMS for role in claims.get(name, [])}
    email = _first(claims, EMAIL_CLAIMS)
    return Principal(
        object_id=object_id,
        name=_first(claims, NAME_CLAIMS) or email or object_id,
        email=email,
        admin=ADMIN_ROLE in roles,
    )


def encode_principal(principal: Principal) -> str:
    """`parse_principal` が読める形にする。見本のデータでの起動とテストが使う。"""
    claims = [
        {"typ": OBJECT_ID_CLAIMS[0], "val": principal.object_id},
        {"typ": "name", "val": principal.name},
        {"typ": "preferred_username", "val": principal.email},
    ]
    if principal.admin:
        claims.append({"typ": "roles", "val": ADMIN_ROLE})
    data = {"auth_typ": "aad", "claims": claims, "name_typ": "name", "role_typ": "roles"}
    return base64.b64encode(json.dumps(data).encode()).decode()


def _first(claims: dict[str, list[str]], names: tuple[str, ...]) -> str:
    for name in names:
        if claims.get(name):
            return claims[name][0]
    return ""


def from_sign_in(scope: Mapping[str, Any], headers: Mapping[str, str]) -> str | None:
    """サインインした人の情報のヘッダー。組み込み認証を通ってきたリクエストのものだけを返す。

    組み込み認証は、同じレプリカの中の別のコンテナー（サイドカー）で動き、検証を済ませたリクエストを
    アプリへ渡す。そのとき、外から付けられた同じ名前のヘッダーは取り除かれている。
    サイドカーからの接続は、相手のアドレスが自分のアドレスと同じになる。違うものは、サイドカーを
    通らずに届いたリクエスト（組み込み認証がまだない・外された、同じ環境のほかのアプリから直接）なので、
    ヘッダーを信じない。
    """
    client, server = scope.get("client"), scope.get("server")
    if not client or not server or client[0] != server[0]:
        return None
    return headers.get(PRINCIPAL_HEADER)
