"""lib/ に置く、ALZ プロバイダー用のライブラリ。

アーキテクチャ定義（どの管理グループに、どのポリシーのまとまりを適用するか）は、
`config/management-groups.yaml` から生成する。本番の階層と検証用の階層で、同じ内容になる。

    uv run alzkit lib generate   # 作り直す
    uv run alzkit validate       # 古くなっていないかを確かめる
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alzkit import config, naming
from alzkit.config import Hierarchy, Platform
from alzkit.paths import RepoPaths
from alzkit.problems import Problem

ARCHITECTURE_SCHEMA = (
    "https://raw.githubusercontent.com/Azure/Azure-Landing-Zones-Library/"
    "main/schemas/architecture_definition.json"
)
ARCHITECTURE_DIR = "architecture_definitions"
ARCHITECTURE_SUFFIX = ".alz_architecture_definition.json"


def architecture(platform: Platform, hierarchy: Hierarchy, hierarchy_key: str) -> dict[str, Any]:
    """階層 1 つ分のアーキテクチャ定義。`hierarchy_key` は root（本番）か canary（検証用）。"""
    resolved = naming.hierarchies(platform, hierarchy)[hierarchy_key]
    groups: list[dict[str, Any]] = [
        {
            "id": resolved["top_id"],
            "display_name": naming.management_group_display_name(
                hierarchy_key, platform.root_display_name
            ),
            "archetypes": list(hierarchy.root_archetypes),
            "parent_id": None,
            # 最上位の管理グループは、種まきが作る。
            "exists": True,
        }
    ]
    groups += [
        {
            "id": group["id"],
            "display_name": group["display_name"],
            "archetypes": list(hierarchy.group(name).archetypes),
            "parent_id": group["parent_id"],
            "exists": False,
        }
        for name, group in resolved["groups"].items()
    ]
    return {
        "$schema": ARCHITECTURE_SCHEMA,
        "name": resolved["architecture_name"],
        "management_groups": groups,
    }


def expected_files(paths: RepoPaths) -> dict[Path, str]:
    """生成するファイルと、その内容。"""
    platform = config.load(paths.config)
    hierarchy = config.load_hierarchy(paths.config)
    files: dict[Path, str] = {}
    for hierarchy_key, top_id in naming.management_group_ids(platform).items():
        definition = architecture(platform, hierarchy, hierarchy_key)
        path = (
            paths.lib
            / ARCHITECTURE_DIR
            / f"{naming.architecture_name(top_id)}{ARCHITECTURE_SUFFIX}"
        )
        files[path] = json.dumps(definition, indent=2, ensure_ascii=False) + "\n"
    return files


def generate(paths: RepoPaths) -> list[Path]:
    """生成するファイルを書き、要らなくなった生成物を消す。変えたファイルを返す。"""
    expected = expected_files(paths)
    changed = []
    for path, content in expected.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            changed.append(path)
    for path in _existing(paths):
        if path not in expected:
            path.unlink()
            changed.append(path)
    return changed


def check(paths: RepoPaths) -> list[Problem]:
    """生成物が、設定と合っているかを確かめる。"""
    hint = "uv run alzkit lib generate で作り直してください"
    expected = expected_files(paths)
    problems = []
    for path, content in expected.items():
        source = paths.relative(path)
        if not path.is_file():
            problems.append(Problem(source, "", f"ファイルがありません。{hint}"))
        elif path.read_text(encoding="utf-8") != content:
            problems.append(
                Problem(source, "", f"config/management-groups.yaml と合っていません。{hint}")
            )
    for path in _existing(paths):
        if path not in expected:
            problems.append(
                Problem(paths.relative(path), "", f"設定にない階層の定義が残っています。{hint}")
            )
    return problems


def _existing(paths: RepoPaths) -> list[Path]:
    return sorted((paths.lib / ARCHITECTURE_DIR).glob(f"*{ARCHITECTURE_SUFFIX}"))
