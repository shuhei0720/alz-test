"""検証で見つけた問題の表現。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Level = Literal["error", "warning"]
Language = Literal["ja", "en"]


@dataclass(frozen=True)
class Problem:
    """検証で見つけた 1 件の問題。"""

    source: str
    """問題のあるファイル（リポジトリのルートからの相対パス）。"""

    location: str
    """ファイル内の位置。設定は `/regions/japaneast` の形、文書は行番号など。"""

    message: str
    level: Level = "error"
    english: str = ""
    """`message` の英語。ポータルの画面に出る問題にだけ書く（ADR-0048）。

    CLI と CI は、日本語（`message`）を出す。
    """

    def __str__(self) -> str:
        where = f"{self.source}:{self.location}" if self.location else self.source
        return f"[{self.level}] {where}: {self.message}"

    def message_in(self, language: Language) -> str:
        """`language` の文。英語がなければ、日本語。"""
        return (self.english or self.message) if language == "en" else self.message


def has_errors(problems: list[Problem]) -> bool:
    return any(p.level == "error" for p in problems)


def repeated[T](values: Iterable[T]) -> list[T]:
    """2 回以上出てくる値。はじめて出てきた順。"""
    return [value for value, count in Counter(values).items() if count > 1]
