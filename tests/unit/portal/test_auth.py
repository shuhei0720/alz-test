from __future__ import annotations

import base64
import json

import pytest

from alzportal.auth import (
    PRINCIPAL_HEADER,
    NotSignedIn,
    Principal,
    encode_principal,
    from_sign_in,
    parse_principal,
)

pytestmark = pytest.mark.req("FR-PRT-01", "NFR-SEC-01")

OBJECT_ID = "11111111-1111-4111-8111-111111111111"


def _header(claims: list[dict[str, str]]) -> str:
    return base64.b64encode(json.dumps({"claims": claims}).encode()).decode()


def test_reads_what_it_writes() -> None:
    principal = Principal(OBJECT_ID, "佐藤 花子", "sato@example.com", admin=False)

    assert parse_principal(encode_principal(principal)) == principal


def test_admin_comes_from_app_role() -> None:
    principal = Principal(OBJECT_ID, "田中 恵", "tanaka@example.com", admin=True)

    assert parse_principal(encode_principal(principal)).admin is True


def test_other_roles_do_not_make_an_admin() -> None:
    header = _header([{"typ": "oid", "val": OBJECT_ID}, {"typ": "roles", "val": "reader"}])

    assert parse_principal(header).admin is False


def test_accepts_long_claim_names() -> None:
    """組み込み認証は、クレームの名前を長い形式に置き換えることがある。"""
    header = _header(
        [
            {
                "typ": "http://schemas.microsoft.com/identity/claims/objectidentifier",
                "val": OBJECT_ID.upper(),
            },
            {
                "typ": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn",
                "val": "sato@example.com",
            },
            {
                "typ": "http://schemas.microsoft.com/ws/2008/06/identity/claims/role",
                "val": "admin",
            },
        ]
    )

    principal = parse_principal(header)

    assert principal == Principal(OBJECT_ID, "sato@example.com", "sato@example.com", admin=True)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "これは Base64 ではない",
        base64.b64encode(b"not json").decode(),
        base64.b64encode(b"{}").decode(),
        _header([{"typ": "name", "val": "名前だけ"}]),
        # オブジェクト ID は、Azure への問い合わせの条件に入れる。GUID でないものは通さない。
        _header([{"typ": "oid", "val": "x') or assignedTo('y"}]),
    ],
)
def test_rejects_what_it_cannot_trust(header: str | None) -> None:
    with pytest.raises(NotSignedIn):
        parse_principal(header)


@pytest.mark.parametrize(
    "client",
    [("127.0.0.1", 41000), ("10.0.0.21", 41000)],
    ids=["ループバックで届いた", "レプリカ自身のアドレスから届いた"],
)
def test_header_is_read_when_the_request_came_from_inside_the_replica(
    client: tuple[str, int],
) -> None:
    scope = {"client": client, "server": (client[0], 8000)}

    assert from_sign_in(scope, {PRINCIPAL_HEADER: "x"}) == "x"
    assert from_sign_in(scope, {}) is None


@pytest.mark.parametrize(
    "scope",
    [
        {"client": ("10.0.0.9", 41000), "server": ("10.0.0.21", 8000)},
        {"client": None, "server": ("10.0.0.21", 8000)},
        {"client": ("10.0.0.21", 41000), "server": None},
        {},
    ],
    ids=["ほかのアドレスから届いた", "相手が分からない", "自分が分からない", "どちらも分からない"],
)
def test_header_is_not_read_when_the_request_came_from_elsewhere(scope: dict) -> None:
    assert from_sign_in(scope, {PRINCIPAL_HEADER: "x"}) is None
