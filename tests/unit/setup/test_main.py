"""片付けの入口（python -m alzsetup remove）が、止まった理由と、次にすることを出すか。"""

from __future__ import annotations

import pytest

from alzsetup import __main__ as entry


def test_refusal_is_also_shown_at_the_top_of_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub の実行の画面の先頭に出る。記録を開かなくても、理由が分かる。"""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    assert entry._refuse("基盤が残っています。\n100% 消してから、もう一度") == 1

    captured = capsys.readouterr()
    assert "基盤が残っています。" in captured.err
    assert captured.out == "::error::基盤が残っています。%0A100%25 消してから、もう一度\n"


def test_refusal_outside_github_is_plain(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    assert entry._refuse("取り消されました。") == 1

    assert capsys.readouterr().out == ""


def test_notice_is_shown_at_the_top_of_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    entry._notice("warning", "残しました。")

    assert capsys.readouterr().out == "::warning::残しました。\n"


def test_next_step_of_a_stopped_removal_names_the_same_input() -> None:
    (line,) = entry._next("alz", held=False)
    assert "remove に alz" in line and "もう一度実行" in line

    _, held = entry._next("alz", held=True)
    assert "最上位の権限" in held
