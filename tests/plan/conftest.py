"""plan の検査。`terraform show -json` の出力を渡して実行する。

    terraform show -json tfplan > tfplan.json
    uv run pytest tests/plan --plan-json tfplan.json

`--plan-json` は複数回指定できる。指定がなければ全テストをスキップする。

- `--stack <名前>`: plan を作ったスタック。スタックごとの検査は、これで対象を決める。
- `--instance <名前>`: 払い出しのスタックの plan なら、その払い出しの名前。
- `--destroy`: 基盤の削除の plan。削除を止める検査は行わない。
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from alzkit import annotations, config, naming, plan

REPO_ROOT = Path(__file__).resolve().parents[2]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--plan-json",
        action="append",
        default=[],
        type=Path,
        help="terraform show -json の出力ファイル（複数回指定できる）",
    )
    parser.addoption("--stack", default=None, help="plan を作ったスタックの名前")
    parser.addoption("--instance", default="", help="払い出しの名前（払い出しのスタックだけ）")
    parser.addoption("--destroy", action="store_true", help="基盤の削除の plan として検査する")


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "changes" in metafunc.fixturenames:
        paths: list[Path] = metafunc.config.getoption("--plan-json")
        metafunc.parametrize(
            "changes", paths, indirect=True, ids=[path.as_posix() for path in paths]
        )


@pytest.fixture
def changes(request: pytest.FixtureRequest) -> list[plan.Change]:
    return plan.load_changes(request.param)


@pytest.fixture(scope="session")
def allowlist() -> list[plan.Allowance]:
    return plan.load_allowlist(REPO_ROOT / "config" / "destroy-allowlist.yaml")


@pytest.fixture(scope="session")
def toggles() -> dict:
    """いまの切り替え項目の値（プロファイルに、基盤の設定で変えた項目を重ねたもの）。"""
    return dict(config.load(REPO_ROOT / "config").toggles)


@pytest.fixture(scope="session")
def stack(request: pytest.FixtureRequest) -> str | None:
    return request.config.getoption("--stack")


@pytest.fixture(scope="session")
def instance(request: pytest.FixtureRequest) -> str | None:
    return request.config.getoption("--instance") or None


@pytest.fixture(scope="session")
def destroying(request: pytest.FixtureRequest) -> bool:
    return request.config.getoption("--destroy")


@pytest.fixture(scope="session")
def removing(instance: str | None) -> bool:
    """払い出しの定義で、取り消し（removed: true）を指定しているか。"""
    files = config.read_landing_zone_files(REPO_ROOT / "config")
    return instance is not None and files.get(instance, {}).get("removed", False)


@pytest.fixture(scope="session")
def stacks() -> dict[str, config.Stack]:
    return {item.name: item for item in config.load_stacks(REPO_ROOT / "config")}


@pytest.fixture(scope="session")
def custom_role_ids() -> dict[str, str]:
    """bootstrap スタックが作るロールの ID。"""
    return naming.custom_role_ids(config.load(REPO_ROOT / "config"))


@pytest.fixture(scope="session")
def policy_roles() -> dict[str, str]:
    return config.load_policy_roles(REPO_ROOT / "config")


# --- 落ちた理由を、ジョブの結果（注釈）に書く ----------------------------------
# ポータルは、申請の PR の検査が落ちたとき、注釈を読んで、落ちた理由として出す
# （alzkit.annotations）。
# 見出しは、検査の説明（docstring）の 1 行目。本文は、落ちたところの短い文。

_FAILED = pytest.StashKey[list[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.failed and annotations.enabled():
        function = getattr(item, "function", None)
        doc = ((function.__doc__ if function else None) or "").strip().splitlines()
        title = f"plan の検査: {doc[0] if doc else item.name}"
        crash = getattr(report.longrepr, "reprcrash", None)
        message = crash.message if crash is not None else str(report.longrepr)
        item.config.stash.setdefault(_FAILED, []).append(annotations.error(message, title=title))
    return report


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    for line in terminalreporter.config.stash.get(_FAILED, []):
        terminalreporter.write_line(line)
