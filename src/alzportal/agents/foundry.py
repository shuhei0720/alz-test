"""Foundry のエージェントを呼ぶ（docs/adr/ADR-0036-agents-on-foundry-projects.md）。

- 版: 定義の中身から計算した札（ハッシュ）が同じ版を探し、なければ作る。呼ぶときは、版を指定する。
- 応答: エージェントが、ポータルの関数（ツール）を呼んだら、ポータルで実行して結果を返し、
  答えが出るまで続ける。使ったトークン数は、そのすべての応答の合計。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from alzkit.arm import Bearer, TokenCredential

log = logging.getLogger("alzportal")

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
AGENTS_API = "v1"
TIMEOUT = 180.0
"""1 回の回答にかけてよい秒数。ツールの呼び出しを含めて。"""
ANSWERING_ROUNDS = 2
"""答えを出す関数（呼び出しの上限に数えないもの）を呼べる回の数。出し直しの 1 回を含む。"""
RETRY_STATUS = {500, 502, 503, 504}
ATTEMPTS = 3
CROWDED_WAIT = 10.0
"""処理量の上限に掛かったとき（429）に、Azure が待つ時間を返さなかったら待つ秒数。"""
PER_ROUND = 4
"""1 回の応答で実行する、ポータルの関数の数。超えた分は断り、上限の回数には数えない。

一度に多くを呼ぶと、上限を、要らないものに使い切ってしまう（評価で、16 件を一度に呼んだ）。
"""

Run = Callable[[str, dict[str, Any]], str]
"""ポータルの関数を実行する。名前と引数を受け取り、結果（JSON の文字列）を返す。"""


@dataclass(frozen=True)
class Usage:
    """使ったトークン数。`input_tokens` は、キャッシュから読んだ分と、書いた分を含む。"""

    input_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cached_tokens + other.cached_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.output_tokens + other.output_tokens,
        )

    @classmethod
    def of(cls, response: Mapping[str, Any]) -> Usage:
        usage = response.get("usage") or {}
        details = usage.get("input_tokens_details") or {}
        return cls(
            int(usage.get("input_tokens") or 0),
            int(details.get("cached_tokens") or 0),
            int(details.get("cache_write_tokens") or 0),
            int(usage.get("output_tokens") or 0),
        )


@dataclass(frozen=True)
class ToolCall:
    name: str
    server: str
    """MCP サーバーの名前（`azure`、`learn`）。ポータルの関数なら `portal`。"""
    failed: bool = False


@dataclass(frozen=True)
class Answer:
    text: str
    response_id: str
    usage: Usage
    tools: tuple[ToolCall, ...]


class FoundryError(Exception):
    """答えが出なかった。それまでに使ったトークン数（`usage`）も、利用の量に数える。"""

    def __init__(self, message: str, *, status: int = 0, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.usage = usage or Usage()


class Crowded(FoundryError):
    """モデルの処理量の上限に掛かった。少し待てば、聞ける。"""


class Blocked(FoundryError):
    """コンテンツフィルターが止めた（プロンプトへの攻撃、間接の攻撃など）。"""


class NoProject(FoundryError):
    """プロジェクトがない（払い出しのスタックが、まだ作っていない）。"""


@dataclass
class _Loop:
    """1 回の回答の途中の状態。"""

    deadline: float
    usage: Usage = Usage()
    tools: list[ToolCall] = field(default_factory=list)
    calls: int = 0
    done: dict[tuple[str, str], str] = field(default_factory=dict)
    """実行した関数の結果。同じ引数で、もう一度呼ばれたら、これを返す（数えない）。"""


class Foundry:
    def __init__(
        self,
        endpoint: str,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._bearer = Bearer(credential, FOUNDRY_SCOPE)
        self._http = httpx.Client(base_url=endpoint, transport=transport, timeout=TIMEOUT)
        self._clock = clock
        self._sleep = sleep
        self._versions: dict[tuple[str, str, str], str] = {}
        self._lock = threading.Lock()

    # --- 版 -----------------------------------------------------------------

    def version(self, project: str, name: str, definition: dict[str, Any], digest: str) -> str:
        """札が `digest` の版。なければ作る。分かった版は、覚えておく。"""
        key = (project, name, digest)
        with self._lock:
            if key in self._versions:
                return self._versions[key]
            path = f"/api/projects/{project}/agents/{name}/versions"
            found = next(
                (
                    item["version"]
                    for item in self._listed(path)
                    if (item.get("metadata") or {}).get("hash") == digest
                ),
                None,
            )
            if found is None:
                body = {"definition": definition, "metadata": {"hash": digest}}
                found = str(self._call("POST", path, body, self._clock() + 60)["version"])
                log.info("エージェントの版を作った: %s/%s %s", project, name, found)
            self._versions[key] = found
            return found

    def _listed(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        params: dict[str, str] = {"limit": "100"}
        while True:
            page = self._call("GET", path, None, self._clock() + 60, params)
            items += page.get("data", [])
            if not page.get("has_more") or not page.get("last_id"):
                return items
            params = {**params, "after": str(page["last_id"])}

    # --- 応答 ---------------------------------------------------------------

    def answer(
        self,
        project: str,
        reference: dict[str, str],
        question: list[dict[str, Any]],
        *,
        previous: str | None,
        run: Run,
        max_tool_calls: int,
        max_output_tokens: int,
        uncounted: frozenset[str] = frozenset(),
        closing: str = "",
    ) -> Answer:
        """質問に答える。ポータルの関数の呼び出しには、`run` の結果を返す。

        ポータルの関数を、`max_tool_calls` 回まで実行する。超えたら、いまある情報で答えるよう返す。
        1 回の応答では `PER_ROUND` 件まで（超えた分は断り、数えない）。同じ引数での 2 回目は、
        前の結果を返す（数えない）。
        `uncounted` の関数（調べるのではなく、答えを出すもの）は数えず、1 回の応答で 1 回まで
        実行する。

        上限に達したら、ツールを使わせない（`tool_choice` を none に）。断られても呼び続ける
        モデルがあるので、こうして必ず答えに行き着かせる。`closing` の関数（相談の、推奨の構成を
        出すもの）は、その前に 1 回、指名して呼ばせる。受け取らなかったとき
        （`{"saved": false}`）は、もう 1 回だけ。
        """
        loop = _Loop(deadline=self._clock() + TIMEOUT)
        limits = {"max_tool_calls": max_tool_calls, "max_output_tokens": max_output_tokens}
        body: dict[str, Any] = {"agent_reference": reference, "input": question, **limits}
        if previous:
            body["previous_response_id"] = previous
        path = f"/api/projects/{project}/openai/v1/responses"
        # 上限を超えた後に、もう一度だけ、答えをまとめる機会を渡す。
        # 答えを出す関数を呼ぶ回の分も足す。
        forced = 0
        """`closing` の関数を指名した回の数。"""
        for _ in range(max_tool_calls + 2 + (ANSWERING_ROUNDS if uncounted else 0)):
            response = self._respond(path, body, loop)
            calls = [item for item in response.get("output", []) if item["type"] == "function_call"]
            if not calls:
                return Answer(_text(response), response["id"], loop.usage, tuple(loop.tools))
            outputs = []
            this_round = answered = 0
            rejected = False
            for call in calls:
                key = (call["name"], call.get("arguments") or "")
                if key in loop.done:
                    output, failed = loop.done[key], False
                elif call["name"] in uncounted:
                    answered += 1
                    output, failed = self._run(run, call, ONE_ANSWER if answered > 1 else "")
                    rejected = rejected or (call["name"] == closing and _rejected(output))
                elif this_round >= PER_ROUND:
                    output, failed = self._run(run, call, CROWDED_ROUND)
                else:
                    this_round += 1
                    loop.calls += 1
                    over = loop.calls > max_tool_calls
                    output, failed = self._run(run, call, _over(uncounted) if over else "")
                if not failed:
                    loop.done[key] = output
                loop.tools.append(ToolCall(call["name"], "portal", failed))
                outputs.append(
                    {"type": "function_call_output", "call_id": call["call_id"], "output": output}
                )
            body = {
                "agent_reference": reference,
                "input": outputs,
                "previous_response_id": response["id"],
                **limits,
            }
            if loop.calls >= max_tool_calls:
                again = forced == 0 or (rejected and forced < ANSWERING_ROUNDS)
                if closing and again:
                    body["tool_choice"] = {"type": "function", "name": closing}
                    forced += 1
                else:
                    body["tool_choice"] = "none"
                    forced = ANSWERING_ROUNDS
        raise FoundryError("答えをまとめられませんでした", usage=loop.usage)

    def complete(
        self,
        project: str,
        model: str,
        instructions: str,
        content: str,
        schema: dict[str, Any],
        *,
        max_output_tokens: int,
    ) -> tuple[dict[str, Any], Usage]:
        """エージェントを通さず、モデルに直接聞く（評価の採点）。答えは `schema` の形の JSON。"""
        body = {
            "model": model,
            "instructions": instructions,
            "input": content,
            "max_output_tokens": max_output_tokens,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "answer",
                    "schema": schema,
                    "strict": True,
                }
            },
        }
        path = f"/api/projects/{project}/openai/v1/responses"
        response = self._call("POST", path, body, self._clock() + TIMEOUT)
        used = Usage.of(response)
        try:
            found = json.loads(_text(response))
        except ValueError:
            raise FoundryError("答えが JSON ではありませんでした", usage=used) from None
        if not isinstance(found, dict):
            raise FoundryError("答えが JSON のオブジェクトではありませんでした", usage=used)
        return found, used

    def _respond(self, path: str, body: dict[str, Any], loop: _Loop) -> dict[str, Any]:
        try:
            response = self._call("POST", path, body, loop.deadline)
        except FoundryError as error:
            error.usage = loop.usage
            raise
        loop.usage += Usage.of(response)
        for item in response.get("output", []):
            if item["type"] == "mcp_call":
                loop.tools.append(
                    ToolCall(
                        item.get("name", ""), item.get("server_label", ""), bool(item.get("error"))
                    )
                )
        details = response.get("incomplete_details") or {}
        if details.get("reason") == "content_filter":
            raise Blocked("コンテンツフィルターが止めました", usage=loop.usage)
        if response.get("status") == "failed":
            error = response.get("error") or {}
            raise FoundryError(f"応答が失敗しました: {error.get('code', '')}", usage=loop.usage)
        return response

    @staticmethod
    def _run(run: Run, call: dict[str, Any], refusal: str) -> tuple[str, bool]:
        """関数を実行する。`refusal` があれば、実行せずに、それを返す（呼び出しの上限）。"""
        if refusal:
            return json.dumps({"error": refusal}, ensure_ascii=False), True
        try:
            arguments = json.loads(call.get("arguments") or "{}")
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            return json.dumps({"error": "引数が JSON のオブジェクトではありません"}), True
        try:
            return run(call["name"], arguments), False
        except Exception:
            # 中身（利用者の情報を含むかもしれない）は返さない。何が起きたかは、記録に残す。
            log.exception("ポータルのツール %s が失敗", call["name"])
            text = "ツールを実行できませんでした。ほかの方法で答えてください。"
            return json.dumps({"error": text}, ensure_ascii=False), True

    # --- 通信 ---------------------------------------------------------------

    def _call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        deadline: float,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        for attempt in range(1, ATTEMPTS + 1):
            left = deadline - self._clock()
            if left <= 0:
                raise FoundryError("時間内に答えが出ませんでした", status=504)
            try:
                response = self._http.request(
                    method,
                    path,
                    params={**_api_version(path), **(params or {})},
                    json=body,
                    headers={"Authorization": self._bearer()},
                    timeout=left,
                )
            except httpx.TimeoutException:
                raise FoundryError("時間内に答えが出ませんでした", status=504) from None
            except httpx.TransportError as error:
                raise FoundryError(f"Foundry につながりません: {type(error).__name__}") from None
            if response.status_code in RETRY_STATUS and attempt < ATTEMPTS:
                self._sleep(2.0**attempt)
                continue
            # 処理量の上限（1 分あたりのトークン数）は、ツールを何度も使う回答の途中で
            # 掛かることがある（回ごとに、それまでの会話をすべて送り直すため）。
            # 期限までに戻るなら、待って聞き直す。
            if response.status_code == 429 and attempt < ATTEMPTS:
                wait = _retry_after(response)
                if self._clock() + wait < deadline:
                    self._sleep(wait)
                    continue
            if response.is_error:
                raise _error(response)
            found: dict[str, Any] = response.json()
            return found
        raise AssertionError("ここには来ない")


def _retry_after(response: httpx.Response) -> float:
    """429 のとき、Azure が示す、待つ秒数。"""
    for name in ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests"):
        try:
            seconds = float(response.headers.get(name, ""))
        except ValueError:
            continue
        if seconds > 0:
            return min(seconds, 60.0)
    return CROWDED_WAIT


def _api_version(path: str) -> dict[str, str]:
    """エージェントの API には版を付ける。応答の API（`/openai/v1/`）は、版を付けると断られる。"""
    return {} if "/openai/v1/" in path else {"api-version": AGENTS_API}


def _error(response: httpx.Response) -> FoundryError:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    code = str(error.get("code") or "")
    # 本文は、記録にだけ残す（利用者の質問の写しが入ることがある）。
    log.warning(
        "Foundry: %s %s -> %s %s",
        response.request.method,
        response.request.url.path,
        response.status_code,
        code,
    )
    if response.status_code == 429:
        return Crowded("混み合っています", status=429)
    if code == "content_filter" or "ResponsibleAIPolicyViolation" in response.text:
        return Blocked("コンテンツフィルターが止めました", status=response.status_code)
    if response.status_code == 404 and "/agents/" in response.request.url.path:
        return NoProject("エージェントの置き場所がありません", status=404)
    return FoundryError(f"Foundry が断りました: {response.status_code} {code}", status=502)


CROWDED_ROUND = (
    f"1 回の応答で呼べる関数は {PER_ROUND} 件までです。"
    "答えに要るものだけを、次の応答で呼んでください。"
)


ONE_ANSWER = "答えを出す関数は、1 回の応答で 1 回までです。"


def _rejected(output: str) -> bool:
    """答えを出す関数が、受け取らなかったか（中身の誤りを返した）。"""
    try:
        found = json.loads(output)
    except ValueError:
        return False
    return isinstance(found, dict) and found.get("saved") is False


def _over(uncounted: frozenset[str]) -> str:
    """呼び出しの上限を超えたときに返す文。答えを出す関数は、まだ呼べることを伝える。"""
    text = (
        "ツールの呼び出しの上限に達しました。"
        "これ以上は調べず、いまある情報で答えをまとめてください。"
    )
    if uncounted:
        text += f"答えを出す関数（{'、'.join(sorted(uncounted))}）は、まだ呼べます。"
    return text


def _text(response: Mapping[str, Any]) -> str:
    """答えの文。最後の答え（`final_answer`）があれば、それだけ。"""
    messages = [item for item in response.get("output", []) if item["type"] == "message"]
    final = [item for item in messages if item.get("phase") == "final_answer"] or messages
    return "\n\n".join(
        part.get("text", "")
        for item in final
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    ).strip()
