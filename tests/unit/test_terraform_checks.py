from __future__ import annotations

import sys
from pathlib import Path

import pytest

from alzkit import terraform
from alzkit.paths import RepoPaths


def _stack(root: Path, relative: str) -> Path:
    directory = root / relative
    directory.mkdir(parents=True)
    (directory / "terraform.tf").write_text("terraform {}\n", encoding="utf-8")
    return directory


def _commands(steps: list[terraform.Step], root: Path) -> list[tuple[str, str]]:
    return [(step.directory.relative_to(root).as_posix(), " ".join(step.command)) for step in steps]


def test_discover_finds_stacks_only(tmp_path: Path) -> None:
    stack = _stack(tmp_path, "stacks/bootstrap")
    _stack(tmp_path, "stacks/bootstrap/.terraform/modules/config")
    _stack(tmp_path, "modules/config")

    assert terraform.discover(RepoPaths(tmp_path)) == [stack]


def test_repository_stacks_are_discovered(repo: RepoPaths) -> None:
    assert repo.root / "stacks" / "bootstrap" in terraform.discover(repo)


def test_steps_format_then_validate_each_stack(tmp_path: Path) -> None:
    _stack(tmp_path, "stacks/a")
    _stack(tmp_path, "stacks/b")
    paths = RepoPaths(tmp_path)

    assert _commands(terraform.plan_steps(paths, tflint=False), tmp_path) == [
        (".", "terraform fmt -check -recursive -diff"),
        ("stacks/a", "terraform init -backend=false -input=false"),
        ("stacks/a", "terraform validate"),
        ("stacks/b", "terraform init -backend=false -input=false"),
        ("stacks/b", "terraform validate"),
    ]

    with_tflint = terraform.plan_steps(paths, tflint=True)
    assert with_tflint[-1].command[:2] == ["tflint", "--recursive"]
    assert with_tflint[-1].directory == tmp_path


def test_check_runs_every_step_and_fails_when_any_step_fails(tmp_path: Path) -> None:
    _stack(tmp_path, "stacks/a")
    _stack(tmp_path, "stacks/b")
    seen: list[list[str]] = []

    def runner(command: list[str], directory: Path) -> int:
        seen.append(command)
        return 1 if directory.name == "a" and command[1] == "validate" else 0

    result = terraform.check(RepoPaths(tmp_path), runner, which=lambda name: f"/bin/{name}")

    assert result == 1
    # 失敗した後の手順も実行している。
    assert len(seen) == len(terraform.plan_steps(RepoPaths(tmp_path), tflint=True))


def test_check_passes_when_every_step_passes(tmp_path: Path) -> None:
    _stack(tmp_path, "stacks/a")

    assert (
        terraform.check(RepoPaths(tmp_path), lambda *_: 0, which=lambda name: f"/bin/{name}") == 0
    )


def test_check_needs_terraform(tmp_path: Path) -> None:
    assert terraform.check(RepoPaths(tmp_path), lambda *_: 0, which=lambda _: None) == 1


def test_missing_tflint_is_an_error_only_in_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stack(tmp_path, "stacks/a")
    commands: list[str] = []

    def runner(command: list[str], directory: Path) -> int:
        commands.append(command[0])
        return 0

    def only_terraform(name: str) -> str | None:
        return "/bin/terraform" if name == "terraform" else None

    monkeypatch.delenv("CI", raising=False)
    assert terraform.check(RepoPaths(tmp_path), runner, which=only_terraform) == 0
    assert "tflint" not in commands

    monkeypatch.setenv("CI", "true")
    assert terraform.check(RepoPaths(tmp_path), runner, which=only_terraform) == 1


def test_steps_share_one_download_of_the_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """スタックごとにプロバイダーをダウンロードしない（通信が 1 回失敗するだけで検査が落ちる）。"""
    cache = tmp_path / "providers"
    monkeypatch.setenv("TF_PLUGIN_CACHE_DIR", cache.as_posix())
    script = "import os, sys; sys.exit(not os.path.isdir(os.environ['TF_PLUGIN_CACHE_DIR']))"

    assert terraform._run([sys.executable, "-c", script], tmp_path) == 0
    assert cache.is_dir()
