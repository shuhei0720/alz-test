"""検証で見つけた問題の文の言語（ADR-0048）。

ポータルは、申請の内容を CI と同じ検証（`alzkit.validate.validate_config`）にかけ、見つけた問題を
申請の画面に出す（`alzportal.forms.Forms.problems`）。予約の概算で金額を出せないわけ
（`alzkit.purchases.Unknown`）も、画面に出す。これらには、英語を書く。CLI と CI は、日本語を出す。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from alzkit.problems import Problem

SOURCE = Path(__file__).resolve().parents[2] / "src" / "alzkit"
JAPANESE = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")

ON_THE_SCREEN = (
    "validate.py",
    "validate_landing_zones.py",
    "schema.py",
    "firewall.py",
    "purchases.py",
)
"""問題の文がポータルの画面に出るファイル。

`validate_config` が使う検証のうち、`library.py`（lib/ の生成物）の問題は、ポータルが出さない
（設定のファイル（config/）の問題だけを出す）。`dns.py` の文は、test_dns.py が確かめる。
"""
BILINGUAL = {"Problem", "problem", "Unknown"}
"""英語（`english=`）を書く呼び出し。`problem` は、firewall.py の中で Problem を作る関数。"""


def test_problem_gives_its_message_in_the_language_asked() -> None:
    problem = Problem("config/settings.yaml", "/regions", "重なっています", english="Overlaps")

    assert problem.message_in("ja") == "重なっています"
    assert problem.message_in("en") == "Overlaps"
    # CLI と CI は、日本語を出す。
    assert str(problem) == "[error] config/settings.yaml:/regions: 重なっています"
    # 英語がなければ、日本語。
    assert Problem("docs/a.md", "", "ありません").message_in("en") == "ありません"


def _missing_english(name: str) -> tuple[list[str], int]:
    """英語のない呼び出しと、英語に日本語が残っている呼び出し。調べた呼び出しの数も返す。"""
    tree = ast.parse((SOURCE / name).read_text(encoding="utf-8"))
    missing = []
    calls = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        called = (
            function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        )
        if called not in BILINGUAL:
            continue
        calls += 1
        english = next((item.value for item in node.keywords if item.arg == "english"), None)
        if english is None or (isinstance(english, ast.Constant) and not english.value):
            missing.append(f"{name}:{node.lineno}: 英語（english=）がない")
            continue
        texts = [
            inner.value
            for inner in ast.walk(english)
            if isinstance(inner, ast.Constant) and isinstance(inner.value, str)
        ]
        if any(JAPANESE.search(text) for text in texts):
            missing.append(f"{name}:{node.lineno}: 英語に日本語が残っている")
    return missing, calls


@pytest.mark.parametrize("name", ON_THE_SCREEN)
def test_every_problem_shown_on_the_portal_has_english(name: str) -> None:
    missing, calls = _missing_english(name)

    assert missing == []
    assert calls > 0
