"""ポータルの記録。ストレージのテーブル（`records`）に置く。

区切り（PartitionKey）で、種類を分ける。操作の記録（`event`。だれが、いつ、何をしたか）、
申請（`request`。中身は requests.py が決める）、費用の集計（`cost`。中身は costs.py が決める）、
定期通知（`notice`、`notify`、`score-<サブスクリプション ID>`。中身は notices.py が決める）。
申請者の氏名や理由のように、リポジトリに出さないものは、ここにだけ置く（FR-PRT-08）。

エージェントとの相談（中身は agents/conversations.py が決める。FR-AGT-11〜13）。

- `agent-history-<エージェント>-<オブジェクト ID>`: その人の相談の一覧。行は相談の ID
- `agent-conversation-<相談の ID>`: 相談の中身。行 `0000` は見出し（だれの、どのエージェントと
  プロジェクトの相談か、最後の応答の ID）。`0001` からは、1 回ずつの質問と答え（使ったツール、
  トークン数、円、モデル、版、評価）
- `agent-usage`: 使える量の 2 つの枠（始まった時刻と、使った円）。行は、利用者のオブジェクト ID
- `agent-ledger-<年月>`: 回答ごとの、使った量（だれが、どのエージェントとモデルで、何トークン、
  何円）。基盤管理者の利用状況に使う
- `agent-proposal`: 構成の相談が出した推奨の構成。行は、推奨の構成の ID
- `agent-feedback`: 利用者が付けた評価。行は `<相談の ID>-<回数>`

利用者が読めるのは、自分の相談と推奨の構成だけ。基盤管理者は、全員の分を読める。

認証は、ポータルのマネージド ID だけ。ストレージのアクセスキーは、無効にしてある。
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from alzkit.arm import Bearer, TokenCredential
from alzportal.auth import Principal

TABLE_SCOPE = "https://storage.azure.com/.default"
TABLE_API = "2025-11-05"
EVENT = "event"
REQUEST = "request"

# 行の名前（RowKey）は、新しいものほど小さくする。テーブルは名前の順に返すので、新しい順に読める。
_END_OF_TIME = 10**13


def newest_first(now: float) -> str:
    """新しいものほど小さくなる、行の名前。同じ 1 ミリ秒の中の 2 つも、別の名前になる。"""
    return f"{_END_OF_TIME - int(now * 1000):013d}-{secrets.token_hex(4)}"


class RecordsError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        # 本文は載せない。記録の中身（氏名など）の写しが、エラーに入らないようにする。
        super().__init__(
            f"{response.request.method} {response.request.url.path} -> {response.status_code}"
        )


@dataclass(frozen=True)
class Event:
    at: str
    """いつ（UTC）。"""
    who: str
    """だれが（表示名）。"""
    what: str
    """何をしたか（`deploy`、`destroy` など）。"""
    target: str
    """何に対して。基盤のデプロイと削除では、パイプラインの実行の番号。"""


class Records:
    def __init__(
        self,
        account_url: str,
        table: str,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._bearer = Bearer(credential, TABLE_SCOPE)
        self._clock = clock
        self._table = table
        self._http = httpx.Client(base_url=account_url, transport=transport, timeout=10)

    def add_event(self, who: Principal, what: str, target: str = "") -> None:
        """操作を 1 件、書き足す。書いたものは、変えない。"""
        now = self._clock()
        entity = {
            "PartitionKey": EVENT,
            "RowKey": newest_first(now),
            "At": datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
            "Who": who.name,
            "WhoId": who.object_id,
            "What": what,
            "Target": target,
        }
        headers = {"Prefer": "return-no-content"}
        self._checked(self._request("POST", f"/{self._table}", json=entity, headers=headers))

    def events(self, limit: int = 50) -> list[Event]:
        """新しい順に、`limit` 件まで。"""
        params = {"$filter": f"PartitionKey eq '{EVENT}'", "$top": str(limit)}
        response = self._checked(self._request("GET", f"/{self._table}()", params=params))
        found = response.json()["value"]
        return [Event(row["At"], row["Who"], row["What"], row["Target"]) for row in found]

    # --- 行（申請など）。行の名前で読み書きする --------------------------------

    def add(self, partition: str, key: str, fields: dict[str, Any]) -> bool:
        """行を足す。同じ名前の行が、すでにあれば False（何も書かない）。"""
        entity = {"PartitionKey": partition, "RowKey": key, **fields}
        headers = {"Prefer": "return-no-content"}
        response = self._request("POST", f"/{self._table}", json=entity, headers=headers)
        if response.status_code == 409:
            return False
        self._checked(response)
        return True

    def put(self, partition: str, key: str, fields: dict[str, Any]) -> None:
        """行を置く。同じ名前の行があれば、まるごと置き換える。"""
        entity = {"PartitionKey": partition, "RowKey": key, **fields}
        self._checked(self._request("PUT", self._row(partition, key), json=entity))

    def get(self, partition: str, key: str) -> dict[str, Any] | None:
        response = self._request("GET", self._row(partition, key))
        if response.status_code == 404:
            return None
        found: dict[str, Any] = self._checked(response).json()
        return found

    def merge(self, partition: str, key: str, fields: dict[str, Any]) -> None:
        """行の一部を書き換える。渡さなかった欄は、そのまま残る。"""
        response = self._request(
            "MERGE", self._row(partition, key), json=fields, headers={"If-Match": "*"}
        )
        self._checked(response)

    def rows(self, partition: str, limit: int | None = None) -> list[dict[str, Any]]:
        """区切りの中の行。行の名前の順。`limit` を渡すと、先頭からその数まで。"""
        found: list[dict[str, Any]] = []
        params = {"$filter": f"PartitionKey eq '{partition}'"}
        if limit is not None:
            params["$top"] = str(limit)
        while True:
            response = self._checked(self._request("GET", f"/{self._table}()", params=params))
            found += response.json()["value"]
            if limit is not None and len(found) >= limit:
                return found[:limit]
            # 1 回に返るのは 1,000 行まで。続きがあれば、次の位置がヘッダーで返る。
            following = {
                name: response.headers.get(f"x-ms-continuation-{name}")
                for name in ("NextPartitionKey", "NextRowKey")
            }
            if not following["NextPartitionKey"]:
                return found
            params = {**params, **{name: value for name, value in following.items() if value}}

    def _row(self, partition: str, key: str) -> str:
        return f"/{self._table}(PartitionKey='{partition}',RowKey='{key}')"

    def _request(
        self, method: str, path: str, *, headers: dict[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        return self._http.request(
            method,
            path,
            headers={
                "Authorization": self._bearer(),
                "x-ms-version": TABLE_API,
                # 付けないと、テーブルは XML で答える。
                "Accept": "application/json;odata=nometadata",
                **(headers or {}),
            },
            **kwargs,
        )

    @staticmethod
    def _checked(response: httpx.Response) -> httpx.Response:
        if response.is_error:
            raise RecordsError(response)
        return response
