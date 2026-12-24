"""落ちた検査の理由を、ジョブの結果（注釈）に書く。

tests/plan と tests/spec の conftest.py が読み込む。

ポータルと、GitHub の実行の画面は、失敗したジョブの注釈を、落ちた理由として出す
（alzkit.annotations）。見出しは、検査の説明（docstring）の 1 行目。本文は、落ちたところの短い文。

実環境テストは、落ちたものを、間隔を空けて確かめ直す（.github/actions/live-spec）。
確かめ直しで通るものまで書かないように、最後の回だけ書く（それまでの回は、
`FAILURE_NOTES=off` で動かす）。
"""

from __future__ import annotations

import os
from collections.abc import Generator

import pytest

from alzkit import annotations

_NOTES = pytest.StashKey[list[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.failed and annotations.enabled() and os.environ.get("FAILURE_NOTES") != "off":
        function = getattr(item, "function", None)
        doc = ((function.__doc__ if function else None) or "").strip().splitlines()
        kind = "plan の検査" if item.path.parent.name == "plan" else "実環境テスト"
        crash = getattr(report.longrepr, "reprcrash", None)
        message = crash.message if crash is not None else str(report.longrepr)
        note = annotations.error(message, title=f"{kind}: {doc[0] if doc else item.name}")
        item.config.stash.setdefault(_NOTES, []).append(note)
    return report


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    for line in terminalreporter.config.stash.get(_NOTES, []):
        terminalreporter.write_line(line)
