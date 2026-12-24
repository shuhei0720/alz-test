"""アカウントの作成。申請が承認されたあと、ポータルの ID が Graph で行う。

- 名前は、リポジトリに出さない。申請は PR にせず、ポータルの記録にだけ置く
- アカウントは、承認のあと、申請した人が「受け取る」ときに作る。はじめのパスワードは、
  その応答で 1 回だけ見せ、どこにも保存しない。本人が、はじめのサインインで変える
- 作った人は、チームのグループに入れる（ポータルの ID が所有者のグループ）
- ポータルの ID の権限は、`User.Create`（作るだけ。いる人は変えられない）
- ゲストの招待は、しない（要るときは、基盤管理者が Entra 管理センターで招待する）
"""

from __future__ import annotations

import logging
import secrets

from alzkit.graph import GraphClient, GraphError
from alzportal.i18n import t
from alzportal.teams import Person

log = logging.getLogger("alzportal")

_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz"
"""パスワードに使う文字。読み違えやすい文字（I、l、O、o）は入れない。"""
_DIGITS = "23456789"


class Accounts:
    def __init__(self, graph: GraphClient) -> None:
        self._graph = graph

    def taken(self, upn: str) -> bool:
        """このサインインの名前の人が、テナントにいるか。Graph を読めなければ、いないとする
        （作るときに、Graph が断る）。"""
        return self._found("userPrincipalName", upn)

    def create(self, display_name: str, upn: str) -> tuple[Person, str]:
        """アカウントを作る。作った人と、はじめのパスワード。"""
        password = new_password()
        found = self._graph.post(
            "users",
            {
                "accountEnabled": True,
                "displayName": display_name,
                "mailNickname": upn.split("@", 1)[0],
                "userPrincipalName": upn,
                "passwordProfile": {"password": password, "forceChangePasswordNextSignIn": True},
            },
        )
        return Person(str(found["id"]), display_name, upn), password

    def _found(self, field: str, value: str) -> bool:
        quoted = value.replace("'", "''")
        try:
            found = self._graph.get(
                "users", **{"$filter": f"{field} eq '{quoted}'", "$select": "id", "$top": "1"}
            )
        except GraphError as error:
            log.warning("テナントの人を確かめられませんでした: %s", error)
            return False
        return bool(found.get("value"))


def new_password() -> str:
    """はじめのパスワード。4 文字ずつ、ハイフンで区切る（19 文字。大文字、小文字、数字、記号）。"""
    alphabet = _LETTERS + _DIGITS
    while True:
        text = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))
        if (
            any(char.isupper() for char in text)
            and any(char.islower() for char in text)
            and any(char.isdigit() for char in text)
        ):
            return text


def refusal(error: GraphError, doing: str) -> str:
    """Graph に断られたときに、画面に出す文。

    `doing` は、していたこと。いまの言語で書く（「アカウントを作成」、「create the account」）。
    """
    if error.status_code == 403:
        return t(
            f"Entra ID が、ポータルに{doing}させませんでした（{error.message}）。"
            "基盤管理者に知らせてください。",
            f"Entra ID did not let the portal {doing} ({error.message}). "
            "Tell a platform administrator.",
        )
    return t(
        f"{doing}できませんでした（{error.message}）。少し待って、もう一度試してください。",
        f"Could not {doing} ({error.message}). Wait a moment and try again.",
    )


def conflict(error: GraphError) -> bool:
    """同じサインインの名前の人が、もういる。"""
    return error.status_code == 400 and "already exists" in error.message
