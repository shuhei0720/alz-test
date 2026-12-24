"""Terraform のモジュールとスタックの静的検査。

CI と手元で同じ手順を実行するために、手順をここに置く。Azure には接続しない。

1. リポジトリ全体の書式（`terraform fmt -check`）
2. スタックごとに `init -backend=false` と `validate`（スタックが使うモジュールも一緒に検査される）
3. `tflint`
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from alzkit.paths import RepoPaths

Runner = Callable[[list[str], Path], int]


@dataclass(frozen=True)
class Step:
    directory: Path
    command: list[str]


def discover(paths: RepoPaths) -> list[Path]:
    """検査の対象。`stacks/` の直下で `terraform.tf` を持つディレクトリ。"""
    return sorted(marker.parent for marker in (paths.root / "stacks").glob("*/terraform.tf"))


def plan_steps(paths: RepoPaths, *, tflint: bool) -> list[Step]:
    """実行する手順を順に並べる。"""
    steps = [Step(paths.root, ["terraform", "fmt", "-check", "-recursive", "-diff"])]
    for directory in discover(paths):
        steps.append(Step(directory, ["terraform", "init", "-backend=false", "-input=false"]))
        steps.append(Step(directory, ["terraform", "validate"]))
    if tflint:
        config = (paths.root / ".tflint.hcl").as_posix()
        steps.append(Step(paths.root, ["tflint", "--recursive", f"--config={config}"]))
    return steps


def environment() -> dict[str, str]:
    """Terraform を動かすときの環境変数。"""
    # プロバイダーは 1 回だけダウンロードして、スタックの間で使い回す（速く、通信の失敗にも強い）。
    default = Path.home() / ".terraform.d" / "plugin-cache"
    cache = Path(os.environ.get("TF_PLUGIN_CACHE_DIR") or default)
    cache.mkdir(parents=True, exist_ok=True)
    return {
        **os.environ,
        "TF_IN_AUTOMATION": "1",
        "CHECKPOINT_DISABLE": "1",
        "TF_PLUGIN_CACHE_DIR": cache.as_posix(),
    }


def _run(command: list[str], directory: Path) -> int:
    return subprocess.run(command, cwd=directory, env=environment(), check=False).returncode


def check(paths: RepoPaths, runner: Runner = _run, which: Callable = shutil.which) -> int:
    """すべての手順を実行する。失敗があっても最後まで実行し、失敗があれば 1 を返す。"""
    if which("terraform") is None:
        print("terraform が見つかりません")
        return 1

    tflint = which("tflint") is not None
    if not tflint and os.environ.get("CI"):
        print("CI では tflint が必要です")
        return 1

    failed: list[Step] = []
    for step in plan_steps(paths, tflint=tflint):
        print(f"== {paths.relative(step.directory)}: {' '.join(step.command)}", flush=True)
        if runner(step.command, step.directory) != 0:
            failed.append(step)

    if not tflint:
        print("tflint が見つからないので、tflint の検査は実行していません")
    for step in failed:
        print(f"失敗: {paths.relative(step.directory)}: {' '.join(step.command)}")
    return 1 if failed else 0
