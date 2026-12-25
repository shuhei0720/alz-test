"""Azure Resource Manager のクライアント。

- `ArmClient`: 読み取りだけ（GET と Resource Graph の検索）。実環境テストはこれを使う。
  Terraform を通さずに Azure の実際の状態を見るため。
- `ArmWriter`: 変更もできる。種まき（`alzkit seed`）と、ポリシーの修復
  （`alzkit policy remediate`）が使う。
"""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

import httpx

ARM_ENDPOINT = "https://management.azure.com"
ARM_SCOPE = "https://management.azure.com/.default"
RESOURCE_GRAPH_API_VERSION = "2024-04-01"
PROVIDER_API_VERSION = "2022-12-01"
COST_API_VERSION = "2025-03-01"
LOGS_API_VERSION = "2017-10-01"
RETRY_STATUS = {429, 500, 502, 503, 504}
# 書いたばかりのリソースが、読めるようになるまで待つ秒数の上限。
WRITTEN_TIMEOUT = 120.0
# 通信が途中で切れたとき（接続のリセットなど）に、やり直してよい要求。
# ARM の PUT と DELETE は、同じ要求を繰り返しても結果が変わらない。
# POST は、読み取りの操作など、呼ぶ側が安全と分かるときだけ。
RESEND_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE"})
LONG_RUNNING_DONE = {"succeeded", "failed", "canceled"}


class AccessToken(Protocol):
    token: str
    expires_on: int


class TokenCredential(Protocol):
    def get_token(self, *scopes: str) -> AccessToken: ...


class Bearer:
    """1 つの宛先（スコープ）のトークン。呼ぶと、Authorization に入れる文字列を返す。

    取ったトークンは、期限の 5 分前まで使い回す。Azure、Graph、テーブル、キーコンテナーなどの
    クライアントが、それぞれ 1 つずつ持つ。
    """

    def __init__(self, credential: TokenCredential, scope: str) -> None:
        self._credential = credential
        self._scope = scope
        self._token: AccessToken | None = None

    def __call__(self) -> str:
        if self._token is None or self._token.expires_on - time.time() < 300:
            self._token = self._credential.get_token(self._scope)
        return f"Bearer {self._token.token}"


class ArmError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        self.status_code = response.status_code
        self.text = response.text
        """応答の本文。入れ子になった原因（ポリシーによる拒否など）を調べるときに使う。"""
        try:
            body = response.json()
            # ほとんどの API は error で包む。包まずに返す API もある（Entra ID の診断設定など）。
            error = body.get("error", body)
            self.code = error["code"]
            self.message = error.get("message", "")
        except (ValueError, KeyError, TypeError, AttributeError):
            self.code = ""
            self.message = ""
        super().__init__(
            f"{response.request.method} {response.request.url} -> "
            f"{response.status_code} {self.code} {self.message}".rstrip()
        )


class ArmClient:
    def __init__(
        self,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        max_attempts: int = 5,
        sleep: Any = time.sleep,
        language: str | None = None,
    ) -> None:
        """`language` は、Azure に頼む文の言語（ja-JP など）。

        訳があるもの（Defender for Cloud の推奨事項、組み込みのポリシーの定義など）だけ、
        その言語で返る。
        Resource Graph の検索結果は、いつも英語。
        """
        self._bearer = Bearer(credential, ARM_SCOPE)
        self._http = httpx.Client(base_url=ARM_ENDPOINT, transport=transport, timeout=60)
        self._language = language
        self._max_attempts = max_attempts
        self._sleep = sleep

    def speaking(self, language: str) -> ArmClient:
        """同じサインインと接続のまま、Azure に頼む文の言語だけを変えたクライアント。

        ポータルが、画面の言語（ADR-0048）で推奨事項の名前などを読むのに使う。
        接続は元のクライアントと共有するので、閉じるのは元のクライアントだけでよい。
        """
        other = copy.copy(self)
        other._language = language
        return other

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ArmClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- 公開メソッド -------------------------------------------------------

    def get(self, path: str, api_version: str, **params: str) -> dict[str, Any]:
        """リソース ID などのパスを GET する。"""
        return self._request("GET", path, params={"api-version": api_version, **params}).json()

    def get_or_none(self, path: str, api_version: str) -> dict[str, Any] | None:
        """`get` と同じ。リソースがなければ None。"""
        try:
            return self.get(path, api_version)
        except ArmError as error:
            if error.status_code == 404:
                return None
            raise

    def list(self, path: str, api_version: str, **params: str) -> Iterator[dict[str, Any]]:
        """一覧を、次ページをたどりながら 1 件ずつ返す。"""
        response = self._request("GET", path, params={"api-version": api_version, **params})
        while True:
            page = response.json()
            yield from page.get("value", [])
            next_link = page.get("nextLink")
            if not next_link:
                return
            response = self._request("GET", next_link)

    def query(
        self, path: str, api_version: str, body: dict[str, Any] | None = None, **params: str
    ) -> Iterator[dict[str, Any]]:
        """POST で問い合わせる一覧（準拠状況など）を、次ページをたどりながら 1 件ずつ返す。

        何も変更しない操作（名前が list か query で始まるもの）だけを受け付ける。
        """
        action = path.rsplit("/", 1)[-1]
        if not action.startswith(("list", "query")):
            raise ValueError(f"読み取りの操作ではありません: {action}")
        response = self._request(
            "POST", path, params={"api-version": api_version, **params}, json=body, resend=True
        )
        while True:
            page = response.json()
            yield from page.get("value", [])
            next_link = page.get("nextLink") or page.get("@odata.nextLink")
            if not next_link:
                return
            # 次ページのリンクは、問い合わせの条件を含んでいる。パラメーターを足すと、条件が消える。
            response = self._request("POST", next_link, json=body, resend=True)

    def check(self, path: str, api_version: str, body: dict[str, Any]) -> dict[str, Any]:
        """POST で、1 件の答えを問い合わせる（この内容のリソースを、ポリシーが拒否するかなど）。

        何も変更しない操作だけを受け付ける。
        名前が check か get で始まるものと、デプロイの事前検証（validate）と、
        予約の見積もり（calculatePrice）。
        """
        action = path.rsplit("/", 1)[-1]
        if not (action.startswith(("check", "get")) or action in ("validate", "calculatePrice")):
            raise ValueError(f"読み取りの操作ではありません: {action}")
        return self._request(
            "POST", path, params={"api-version": api_version}, json=body, resend=True
        ).json()

    def logs(self, workspace_id: str, query: str, timespan: str) -> list[dict[str, Any]]:
        """Log Analytics のワークスペースを KQL で検索し、列の名前を付けた行を返す。

        Azure Resource Manager を通す（`workspaces/query`。API の版は 2017-10-01 だけ）。
        `timespan` は ISO 8601 の期間（P1D など）。読むだけで、何も変えない。
        """
        response = self._request(
            "POST",
            f"{workspace_id}/query",
            params={"api-version": LOGS_API_VERSION},
            json={"query": query, "timespan": timespan},
            resend=True,
        )
        rows: list[dict[str, Any]] = []
        for table in response.json().get("tables", []):
            names = [column["name"] for column in table["columns"]]
            rows += [dict(zip(names, row, strict=True)) for row in table["rows"]]
        return rows

    def cost(self, scope: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        """費用の集計を Cost Management に問い合わせ、列の名前を付けた行を返す。次ページもたどる。

        呼び出しの回数に、厳しい上限がある。続けて呼ぶと 429 が返り、待つ秒数は
        独自のヘッダーで知らされる。
        """
        response = self._request(
            "POST",
            f"{scope}/providers/Microsoft.CostManagement/query",
            params={"api-version": COST_API_VERSION},
            json=body,
            resend=True,
        )
        rows: list[dict[str, Any]] = []
        while True:
            properties = response.json()["properties"]
            names = [column["name"] for column in properties["columns"]]
            rows += [dict(zip(names, row, strict=True)) for row in properties["rows"]]
            next_link = properties.get("nextLink")
            if not next_link:
                return rows
            response = self._request("POST", next_link, json=body, resend=True)

    def graph(
        self,
        query: str,
        *,
        subscriptions: list[str] | None = None,
        management_groups: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Resource Graph を検索し、全ページの行を返す。"""
        body: dict[str, Any] = {"query": query, "options": {"resultFormat": "objectArray"}}
        if subscriptions:
            body["subscriptions"] = subscriptions
        if management_groups:
            body["managementGroups"] = management_groups

        rows: list[dict[str, Any]] = []
        while True:
            page = self._request(
                "POST",
                "/providers/Microsoft.ResourceGraph/resources",
                params={"api-version": RESOURCE_GRAPH_API_VERSION},
                json=body,
                resend=True,
            ).json()
            rows += page.get("data", [])
            skip_token = page.get("$skipToken")
            if not skip_token:
                return rows
            body["options"] = {**body["options"], "$skipToken": skip_token}

    # --- 内部 ---------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": self._bearer()}
        if self._language:
            headers["Accept-Language"] = self._language
        return headers

    def _request(
        self, method: str, url: str, *, resend: bool | None = None, etag: str = "", **kwargs: Any
    ) -> httpx.Response:
        if resend is None:
            resend = method in RESEND_METHODS
        match = {"If-Match": etag} if etag else {}
        response = send(
            self._http,
            method,
            url,
            headers=lambda: {**self._headers(), **match},
            resend=resend,
            max_attempts=self._max_attempts,
            sleep=self._sleep,
            **kwargs,
        )
        if response.is_error:
            raise ArmError(response)
        return response


def send(
    http: httpx.Client,
    method: str,
    url: str | httpx.URL,
    *,
    headers: Callable[[], dict[str, str]],
    resend: bool,
    max_attempts: int = 5,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> httpx.Response:
    """要求を送る。混雑の応答（429、5xx）と、通信の切断は、待ってやり直す。

    通信が途中で切れたときにやり直すのは、`resend` のときだけ（繰り返しても結果が変わらない要求）。
    `headers` は、試すたびに呼ぶ（待つ間にトークンの期限が来ても、取り直せる）。
    エラーの応答も、そのまま返す。例外にするのは、呼ぶ側。
    """
    for attempt in range(1, max_attempts + 1):
        try:
            response = http.request(method, url, headers=headers(), **kwargs)
        except httpx.TransportError:
            # 2026-12-20、修復の完了待ちの GET が、接続のリセットで落ちた。
            if not resend or attempt == max_attempts:
                raise
            sleep(2.0**attempt)
            continue
        if response.status_code not in RETRY_STATUS or attempt == max_attempts:
            break
        sleep(_retry_delay(response, attempt))
    return response


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    # 待つ秒数は、Retry-After か、サービスごとの名前のヘッダー
    # （x-ms-ratelimit-microsoft.costmanagement-entity-retry-after など）で返る。長いほうに従う。
    waits = [
        float(value)
        for name, value in response.headers.items()
        if name.lower().endswith("retry-after") and value.isdigit()
    ]
    return min(max(waits, default=2.0**attempt), 60.0)


class ArmWriter(ArmClient):
    """変更もできるクライアント。完了まで時間のかかる操作は、終わるまで待つ。"""

    def __init__(
        self,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        max_attempts: int = 5,
        sleep: Any = time.sleep,
        poll_interval: float = 5.0,
        poll_timeout: float = 1800.0,
    ) -> None:
        super().__init__(credential, transport=transport, max_attempts=max_attempts, sleep=sleep)
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout

    def put(self, path: str, api_version: str, body: dict[str, Any]) -> dict[str, Any]:
        """リソースを作成または更新し、完了後の状態を返す。"""
        response = self._request("PUT", path, params={"api-version": api_version}, json=body)
        self._wait(response)
        return self._read_written(path, api_version)

    def _read_written(self, path: str, api_version: str) -> dict[str, Any]:
        """書いたばかりのリソースを読む。「ない」（404）と返る間は、間隔をあけて読み直す。

        Azure は、書き込みを受け付けた後も、しばらく「ない」と答えることがある（2026-12-25、実環境。
        テナントで初めて書いた管理グループの設定が、直後の読み取りで 404 になり、種まきが止まった。
        数十秒後には読めた）。受け付けられた書き込みの後の 404 は、反映待ち。
        """
        waited = 0.0
        while True:
            try:
                return self.get(path, api_version)
            except ArmError as error:
                if error.status_code != 404 or waited >= WRITTEN_TIMEOUT:
                    raise
            self._sleep(self._poll_interval)
            waited += self._poll_interval

    def put_when_free(
        self,
        path: str,
        api_version: str,
        body: dict[str, Any],
        busy: Callable[[ArmError], bool],
    ) -> dict[str, Any]:
        """`put` と同じ。ただし `busy` に当たる断りの間は、間隔をあけてやり直す。

        消したばかりのものを、Azure がしばらく使用中と扱うとき（Entra ID の診断設定の送り先など）。
        """
        waited = 0.0
        while True:
            try:
                return self.put(path, api_version, body)
            except ArmError as error:
                if not busy(error) or waited >= self._poll_timeout:
                    raise
            self._sleep(self._poll_interval)
            waited += self._poll_interval

    def post(
        self,
        path: str,
        api_version: str,
        body: dict[str, Any] | None = None,
        *,
        resend: bool = False,
        **params: str,
    ) -> dict[str, Any]:
        """操作（ポリシーの評価のやり直し、準拠状況の検索など）を実行し、終わるまで待つ。

        通信が途中で切れたときに送り直すのは、`resend` のときだけ。操作は、Azure に届いたかが
        分からないので、2 回実行されても結果が変わらないものにだけ使う。
        """
        response = self._request(
            "POST", path, params={"api-version": api_version, **params}, json=body, resend=resend
        )
        self._wait(response)
        return response.json() if response.content else {}

    def patch(self, path: str, api_version: str, body: dict[str, Any]) -> None:
        """リソースの一部を変え、終わるまで待つ。"""
        self._wait(self._request("PATCH", path, params={"api-version": api_version}, json=body))

    def delete(
        self, path: str, api_version: str, *, missing_ok: bool = False, etag: str = ""
    ) -> None:
        """リソースを消し、終わるまで待つ。

        `missing_ok` のときは、もうないもの（404）を、消えたものとして扱う。
        Resource Graph で探したものは、消えた後もしばらく結果に残るので、消す時点では、
        リソースグループごとなくなっていることがある。
        `etag` は、読んだときから変わっていないことを、Azure が求めるもの（保持の設定）に渡す。
        """
        try:
            response = self._request("DELETE", path, params={"api-version": api_version}, etag=etag)
        except ArmError as error:
            if missing_ok and error.status_code == 404:
                return
            raise
        self._wait(response)

    def begin(self, path: str, api_version: str, body: dict[str, Any] | None = None) -> None:
        """操作（ジョブの起動など）を始める。終わるのを待たない。"""
        self._request("POST", path, params={"api-version": api_version}, json=body)

    def begin_delete(self, path: str, api_version: str) -> None:
        """リソースを消し始める。終わるのを待たない。"""
        self._request("DELETE", path, params={"api-version": api_version})

    def register_provider(self, subscription_id: str, namespace: str) -> None:
        """リソースプロバイダーを登録し、登録が終わるまで待つ。"""
        path = f"/subscriptions/{subscription_id}/providers/{namespace}"
        # 登録は、何度頼んでも同じ。
        self._request(
            "POST", f"{path}/register", params={"api-version": PROVIDER_API_VERSION}, resend=True
        )
        self.wait_for(
            path, PROVIDER_API_VERSION, lambda found: found.get("registrationState") == "Registered"
        )

    def wait_for(
        self, path: str, api_version: str, done: Callable[[dict[str, Any]], bool]
    ) -> dict[str, Any]:
        """リソースが `done` を満たすまで、間隔をあけて読み直す。満たしたときの状態を返す。"""
        waited = 0.0
        while True:
            found = self.get(path, api_version)
            if done(found):
                return found
            if waited >= self._poll_timeout:
                raise TimeoutError(f"{path} が {self._poll_timeout:.0f} 秒で完了しませんでした")
            self._sleep(self._poll_interval)
            waited += self._poll_interval

    def _wait(self, response: httpx.Response) -> None:
        """時間のかかる操作の完了を待つ。失敗で終わったら例外にする。"""
        status_url = response.headers.get("Azure-AsyncOperation")
        location = response.headers.get("Location")
        if status_url:
            self._poll(status_url, by_status_field=True)
        elif response.status_code == 202 and location:
            self._poll(location, by_status_field=False)

    def _poll(self, url: str, *, by_status_field: bool) -> None:
        waited = 0.0
        while True:
            response = self._request("GET", url)
            if by_status_field:
                body = response.json() if response.content else {}
                status = str(body.get("status", "")).lower()
                if status in LONG_RUNNING_DONE:
                    if status != "succeeded":
                        raise ArmOperationFailed(url, body)
                    return
            elif response.status_code != 202:
                return
            if waited >= self._poll_timeout:
                raise TimeoutError(f"{url} が {self._poll_timeout:.0f} 秒で完了しませんでした")
            delay = _retry_delay(response, 1) if "Retry-After" in response.headers else None
            delay = min(delay or self._poll_interval, self._poll_interval)
            self._sleep(delay)
            waited += delay


def writer(arm: ArmClient) -> ArmWriter:
    """変更できるクライアントであることを確かめて返す。読むだけのもの（dry-run）なら、断る。"""
    if not isinstance(arm, ArmWriter):
        raise TypeError("変更には ArmWriter が要ります（--dry-run では実行しない）")
    return arm


class ArmOperationFailed(Exception):
    def __init__(self, url: str, body: dict[str, Any]) -> None:
        error = body.get("error") or {}
        self.code = error.get("code", "")
        self.message = error.get("message", "")
        super().__init__(f"{url} -> {body.get('status')} {self.code} {self.message}".rstrip())
