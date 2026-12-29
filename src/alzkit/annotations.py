"""GitHub Actions の注釈（`::error::`）。検査が落ちた理由を、ジョブの結果に書く。

注釈は、検査（チェックラン）の結果に残り、API で読める。ポータルは、申請の PR の検査が落ちたとき、
これを読んで、落ちた理由として出す（src/alzportal/request_progress.py の `_reasons`）。
ログの全体は長く、利用者には読みにくいので、理由だけを、ここで短く切り出す。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable

MAX_MESSAGE = 1500
"""1 つの注釈の文の長さの上限（文字）。長いものは、末尾を切る。"""

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_SOURCE = re.compile(r"^\s*(on .+ line \d+|with \S+,)")


def enabled() -> bool:
    """GitHub Actions の中で動いているか。"""
    return os.environ.get("GITHUB_ACTIONS") == "true"


def error(message: str, *, title: str = "", file: str = "") -> str:
    """エラーの注釈の 1 行。"""
    return _command("error", message, title=title, file=file)


def warning(message: str, *, title: str = "", file: str = "") -> str:
    """警告の注釈の 1 行。"""
    return _command("warning", message, title=title, file=file)


def terraform_blocks(text: str) -> list[list[str]]:
    """Terraform の出力（標準エラー）の枠の中身を、行のリストで、枠ごとに返す。

    ╷
    │ Error: 要約
    │
    │   on main.tf line 1, in resource "x" "y":
    │    1: ...
    │
    │ 詳しい説明
    ╵
    """
    found: list[list[str]] = []
    block: list[str] | None = None
    for raw in _ANSI.sub("", text).splitlines():
        line = raw.rstrip()
        if line.startswith("╷"):
            block = []
        elif line.startswith("╵"):
            if block is not None:
                found.append(block)
            block = None
        elif block is not None:
            block.append(line[1:].removeprefix(" ") if line.startswith("│") else line)
    return found


def terraform_errors(text: str) -> list[tuple[str, str]]:
    """Terraform の出力（標準エラー）から、エラーを (要約, 詳しい説明) で取り出す。

    ソースの位置と、その抜き書き（on ... line）は、利用者に要らないので除く
    （`with <リソース>,` から始まることもある）。
    """
    return [parsed for block in terraform_blocks(text) if (parsed := _diagnostic(block))]


def _diagnostic(lines: list[str]) -> tuple[str, str] | None:
    if not lines or not lines[0].startswith("Error: "):
        return None
    summary = lines[0].removeprefix("Error: ").strip()
    paragraphs: list[list[str]] = [[]]
    for line in lines[1:]:
        if line.strip():
            paragraphs[-1].append(line)
        elif paragraphs[-1]:
            paragraphs.append([])
    kept = [
        "\n".join(paragraph)
        for paragraph in paragraphs
        if paragraph and not _SOURCE.match(paragraph[0])
    ]
    return summary, "\n\n".join(kept).strip()


def _command(kind: str, message: str, *, title: str, file: str) -> str:
    properties = ",".join(
        f"{key}={_escape_property(value)}"
        for key, value in (("file", file), ("title", title))
        if value
    )
    head = f"::{kind} {properties}" if properties else f"::{kind}"
    return f"{head}::{_escape(_shorten(message))}"


def _shorten(message: str) -> str:
    message = message.strip()
    return message if len(message) <= MAX_MESSAGE else message[: MAX_MESSAGE - 1] + "…"


def _escape(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape(value).replace(":", "%3A").replace(",", "%2C")


def lines(items: Iterable[tuple[str, str]], title: str) -> list[str]:
    """Terraform のエラーごとの注釈。要約を見出しに、詳しい説明を本文にする。"""
    return [
        error(detail or summary, title=f"{title}: {summary}" if detail else title)
        for summary, detail in items
    ]
