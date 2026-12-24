"""API が返す文言の言語（ADR-0048）。

画面は、利用者が選んだ言語を `Accept-Language` で送る。API は、リクエストの間その言語を覚え
（`app.py` のミドルウェア）、`t(日本語, 英語)` で文言を選ぶ。日本語が正本。

- 画面に出る文言（エラー、検証の結果、状態の説明、フォームの項目名）は、`t` で両方を書く。
- 利用者のデータ（申請の中身、名前、Azure から読んだ値）は訳さない。
- 申請から作る PR の本文とコミットメッセージ、定期通知のメール、ログは、日本語のまま
  （リポジトリと基盤の言語）。
- 定期ジョブなど、リクエストの外では日本語。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

Language = Literal["ja", "en"]
LANGUAGES: tuple[Language, ...] = ("ja", "en")
DEFAULT: Language = "ja"

AZURE_LANGUAGE: dict[Language, str] = {"ja": "ja-JP", "en": "en-US"}
"""Azure に頼む文（推奨事項の名前など）の言語。"""

_current: ContextVar[Language] = ContextVar("alzportal_language", default=DEFAULT)


def parse(header: str | None) -> Language:
    """`Accept-Language` から、使う言語を選ぶ。先に書かれたものから、日本語か英語を探す。

    重み（`;q=`）は見ない。画面は 1 つだけ送り、ブラウザーは好みの順に並べて送る。
    """
    for part in (header or "").split(","):
        tag = part.split(";", 1)[0].strip().lower()
        if tag.startswith("ja"):
            return "ja"
        if tag.startswith("en"):
            return "en"
    return DEFAULT


def current() -> Language:
    return _current.get()


@contextmanager
def using(language: Language) -> Iterator[None]:
    """この中では、`language` の文言を返す。"""
    token = _current.set(language)
    try:
        yield
    finally:
        _current.reset(token)


def t(ja: str, en: str) -> str:
    """いまの言語の文言。"""
    return en if _current.get() == "en" else ja


def pick(texts: dict[Language, Any]) -> Any:
    """言語ごとに持つ値（表や一覧）から、いまの言語のものを選ぶ。"""
    return texts[_current.get()]
