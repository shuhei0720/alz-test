"""検査が落ちた理由を、GitHub Actions の注釈にする（alzkit.annotations）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from alzkit import annotations
from alzkit.__main__ import main
from alzkit.cli.checks import report
from alzkit.problems import Problem

# terraform plan の標準エラー（色付き）。前提の確かめ（precondition）で落ちたもの。
# 色の指定（ANSI のエスケープ）。
_RED, _BOLD, _GRAY, _LINE, _OFF = "\x1b[31m", "\x1b[1m", "\x1b[90m", "\x1b[4m", "\x1b[0m"
# 行の頭の「│」。
_BAR = f"{_RED}│{_OFF} {_OFF}"
_PRECONDITION = "".join(
    f"{line}\n"
    for line in (
        f"{_RED}╷{_OFF}{_OFF}",
        f"{_BAR}{_BOLD}{_RED}Error: {_OFF}{_OFF}{_BOLD}Resource precondition failed{_OFF}",
        _BAR,
        f'{_BAR}{_OFF}  with azapi_resource.exemption["x"],',
        f'{_BAR}{_OFF}  on exemptions.tf line 175, in resource "azapi_resource" "exemption":',
        f"{_BAR} 175:       condition     = {_LINE}length(each.value.policies) == 0{_OFF}",
        f"{_BAR}    {_GRAY}├────────────────{_OFF}",
        f"{_BAR}{_OFF}    {_GRAY}│{_OFF} {_BOLD}each.value.policies{_OFF}"
        " is list of string with 1 element",
        f"{_BAR}{_OFF}",
        f"{_BAR}適用除外 x の policies に、割り当てにない名前があります。書ける名前:",
        f"{_BAR}A",
        f"{_BAR}B",
        f"{_RED}╵{_OFF}{_OFF}",
    )
)

_NOT_FOUND = """╷
│ Error: Resource not found
│
│   with data.azapi_resource.exempted_assignment["root/Missing"],
│   on exemptions.tf line 30, in data "azapi_resource" "exempted_assignment":
│   30: data "azapi_resource" "exempted_assignment" {
│
│ The resource was not found.
╵
"""

_WARNING = """╷
│ Warning: Deprecated attribute
│
│ The attribute is deprecated.
╵
"""


@pytest.mark.req("FR-PRT-06")
def test_terraform_errors_keep_the_summary_and_the_explanation() -> None:
    """要約と、利用者が読む説明を取り出す。ソースの位置と抜き書き、色、警告は除く。"""
    found = annotations.terraform_errors(_PRECONDITION + _WARNING + _NOT_FOUND)
    assert found == [
        (
            "Resource precondition failed",
            "適用除外 x の policies に、割り当てにない名前があります。書ける名前:\nA\nB",
        ),
        ("Resource not found", "The resource was not found."),
    ]


def test_annotations_escape_what_github_reads_as_syntax() -> None:
    """改行と % は本文で、: と , は見出しで、GitHub の決まりで書き換える。"""
    line = annotations.error("100% 足りない\n次の行", title="plan: 失敗, 理由", file="a.yaml")
    assert line == "::error file=a.yaml,title=plan%3A 失敗%2C 理由::100%25 足りない%0A次の行"
    assert annotations.warning("注意") == "::warning::注意"


def test_long_messages_are_cut() -> None:
    line = annotations.error("あ" * (annotations.MAX_MESSAGE + 10))
    assert line.endswith("…")
    assert len(line.removeprefix("::error::")) == annotations.MAX_MESSAGE


@pytest.mark.req("FR-PRT-06")
def test_failed_plan_is_written_as_annotations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """パイプラインが、plan の標準エラーから、エラーごとに 1 つの注釈を出す（terraform.yaml）。"""
    errors = tmp_path / "plan.err"
    errors.write_text(_PRECONDITION + _NOT_FOUND, encoding="utf-8")
    assert (
        main(["ci", "annotate-terraform", str(errors), "--title", "landing-zones x の plan"]) == 0
    )
    assert capsys.readouterr().out.splitlines() == [
        "::error title=landing-zones x の plan%3A Resource precondition failed::"
        "適用除外 x の policies に、割り当てにない名前があります。書ける名前:%0AA%0AB",
        "::error title=landing-zones x の plan%3A Resource not found::The resource was not found.",
    ]


@pytest.mark.req("FR-PRT-06")
def test_validation_problems_are_annotations_only_in_github_actions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """設定の検証（alzkit validate）の問題は、GitHub Actions の中でだけ、注釈にもなる。"""
    problems = [
        Problem("config/landing-zones/x.yaml", "/budget", "予算は 1 以上にする"),
        Problem("config/settings.yaml", "/tags", "仮の値が残っている", level="warning"),
    ]
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert report(problems, "") == 1
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert report(problems, "") == 1
    assert capsys.readouterr().out.splitlines() == [
        "::error file=config/landing-zones/x.yaml,title=/budget::予算は 1 以上にする",
        "::warning file=config/settings.yaml,title=/tags::仮の値が残っている",
    ]


def test_crash_is_written_as_an_annotation_in_github_actions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """alzkit が途中で落ちた理由は、GitHub Actions の中でだけ、注釈にもなる（実行の画面に出る）。"""

    def crash(argv: list[str] | None) -> int:
        raise TimeoutError("Azure が答えない")

    monkeypatch.setattr("alzkit.__main__._main", crash)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(TimeoutError):
        main(["detach", "policy"])
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(TimeoutError):
        main(["detach", "policy"])
    assert capsys.readouterr().out.splitlines() == [
        "::error title=alzkit detach policy が、途中で失敗しました::TimeoutError: Azure が答えない"
    ]


def test_failed_checks_are_written_as_annotations_in_the_last_round(tmp_path: Path) -> None:
    """plan の検査と実環境テストが落ちた理由は、注釈になる。確かめ直す前の回では、書かない。"""
    notes = Path(__file__).resolve().parents[1] / "spec"
    hooks = "from failure_notes import pytest_runtest_makereport, pytest_terminal_summary\n"
    failing = 'def test_hub():\n    """ハブがある"""\n    assert False, "ハブがない"\n'
    for kind in ("plan", "spec"):
        (tmp_path / kind).mkdir()
        (tmp_path / kind / "conftest.py").write_text(hooks, encoding="utf-8")
        (tmp_path / kind / "test_hub.py").write_text(failing, encoding="utf-8")

    def run(kind: str, **extra: str) -> str:
        env = {**os.environ, "PYTHONPATH": str(notes), "GITHUB_ACTIONS": "true", **extra}
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", kind]
        return subprocess.run(command, env=env, cwd=tmp_path, capture_output=True, text=True).stdout

    assert "::error title=plan の検査%3A ハブがある::AssertionError: ハブがない" in run("plan")
    assert "::error title=実環境テスト%3A ハブがある::AssertionError: ハブがない" in run("spec")
    assert "::error" not in run("spec", FAILURE_NOTES="off")
    assert "::error" not in run("spec", GITHUB_ACTIONS="false")
