from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from alzkit import config, schema
from alzkit.paths import RepoPaths

# かな、漢字、全角の記号。
JAPANESE = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
# 画面と文書に出す文言。英語の訳は、同じ場所の x-en に、同じキーで置く（ADR-0048）。
TRANSLATED_KEYS = ("title", "description", "x-cost", "x-unavailable")


def test_all_schemas_load(repo: RepoPaths) -> None:
    schemas = schema.load_schemas(repo.schemas)
    assert {"platform.schema.json", "profile.schema.json", "toggles.schema.json"} <= set(schemas)


def test_every_toggle_has_a_label_for_forms(repo: RepoPaths) -> None:
    """ポータルのフォームと文書に使うため、全項目に題名と説明があること。"""
    for key, item in config.read_toggle_definitions(repo.schemas).items():
        assert item.get("title"), key
        assert item.get("description"), key


def _objects(node: Any, location: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """スキーマの中のオブジェクトを、位置（JSON Pointer）と一緒に返す。x-en の中は見ない。"""
    if isinstance(node, dict):
        yield location or "/", node
        for key, value in node.items():
            if key != "x-en":
                yield from _objects(value, f"{location}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _objects(value, f"{location}/{index}")


def test_every_japanese_text_has_an_english_translation(repo: RepoPaths) -> None:
    """題名、説明、費用（x-cost）の日本語に、x-en の英語の訳があること（ADR-0048）。"""
    problems = []
    translated = 0
    for name, root in schema.load_schemas(repo.schemas).items():
        for location, node in _objects(root):
            japanese = {
                key
                for key in TRANSLATED_KEYS
                if isinstance(node.get(key), str) and JAPANESE.search(node[key])
            }
            english = node.get("x-en")
            if english is None:
                if japanese:
                    problems.append(
                        f"{name}{location}: x-en がない（{', '.join(sorted(japanese))}）"
                    )
                continue
            if not isinstance(english, dict):
                problems.append(f"{name}{location}: x-en がオブジェクトでない")
                continue
            translated += 1
            if set(english) != japanese:
                problems.append(
                    f"{name}{location}: x-en のキー {sorted(english)} が、"
                    f"日本語のキー {sorted(japanese)} と違う"
                )
            for key, value in english.items():
                if not isinstance(value, str) or not value.strip():
                    problems.append(f"{name}{location}/x-en/{key}: 文字列でないか、空")
                elif JAPANESE.search(value):
                    problems.append(f"{name}{location}/x-en/{key}: 日本語が残っている")
    assert problems == []
    assert translated > 0


def test_repository_config_matches_schema(repo: RepoPaths) -> None:
    platform = config.read_yaml(repo.config / "platform.yaml")
    assert schema.validate(platform, "platform.schema.json", repo.schemas, "platform.yaml") == []
    settings = config.read_yaml(repo.config / "settings.yaml")
    assert schema.validate(settings, "settings.schema.json", repo.schemas, "settings.yaml") == []

    profiles = sorted((repo.config / "profiles").glob("*.yaml"))
    assert {path.stem for path in profiles} == {"free", "production"}
    for path in profiles:
        profile = config.read_yaml(path)
        assert schema.validate(profile, "profile.schema.json", repo.schemas, path.name) == []


@pytest.mark.parametrize(
    ("change", "location"),
    [
        ({"root_id": "Has-Upper"}, "/root_id"),
        ({"tenant_id": "not-a-guid"}, "/tenant_id"),
        ({"unknown_key": 1}, "/"),
        # 運用で変える設定は、別のファイル（settings.yaml）に書く。プロファイルも。
        ({"tags": {"deployed_by": "terraform"}}, "/"),
        ({"profile": "free"}, "/"),
    ],
)
def test_invalid_platform_is_rejected(repo: RepoPaths, change: dict, location: str) -> None:
    platform = {**config.read_yaml(repo.config / "platform.yaml"), **change}
    problems = schema.validate(platform, "platform.schema.json", repo.schemas, "platform.yaml")
    assert location in [problem.location for problem in problems]


@pytest.mark.parametrize(
    ("change", "location"),
    [
        ({"unknown_key": 1}, "/"),
        ({"tags": {"deployed_by": "manual"}}, "/tags/deployed_by"),
        ({"contacts": {"security": [], "platform_alerts": ["a@b.jp"]}}, "/contacts/security"),
        ({"reservations": [{"name": "Lab", "prefix": "10.9.0.0/24"}]}, "/reservations/0/name"),
        ({"profile": "cheap"}, "/profile"),
        ({"toggles": {"firewall_sku": "Huge"}}, "/toggles/firewall_sku"),
        ({"toggles": {"no_such_toggle": True}}, "/toggles"),
        # 種まきで決める設定（信頼するリポジトリなど）は、ここには書けない。
        ({"github": {"owner": "someone"}}, "/"),
    ],
)
def test_invalid_settings_are_rejected(repo: RepoPaths, change: dict, location: str) -> None:
    settings = {**config.read_yaml(repo.config / "settings.yaml"), **change}
    problems = schema.validate(settings, "settings.schema.json", repo.schemas, "settings.yaml")
    assert location in [problem.location for problem in problems]


@pytest.mark.parametrize(
    ("change", "location"),
    [({"firewall": "yes"}, "/toggles/firewall"), ({"no_such_toggle": True}, "/toggles")],
)
def test_invalid_profile_is_rejected(repo: RepoPaths, change: dict, location: str) -> None:
    profile = config.read_yaml(repo.config / "profiles" / "free.yaml")
    profile["toggles"].update(change)
    problems = schema.validate(profile, "profile.schema.json", repo.schemas, "free.yaml")
    assert [problem.location for problem in problems] == [location]


def test_schemas_are_read_again_when_their_content_changes(repo: RepoPaths, tmp_path: Path) -> None:
    """検証器は使い回すが、スキーマの中身が変われば、作り直すこと。"""
    shutil.copytree(repo.schemas, tmp_path / "schemas")
    schemas = tmp_path / "schemas"
    assert schema.validate({}, "seed.schema.json", schemas, "seed.yaml")

    # 同じ場所の、同じ名前のスキーマを、何でも通すものに書き換える。
    anything = {"$schema": Draft202012Validator.META_SCHEMA["$id"], "$id": "seed.schema.json"}
    (schemas / "seed.schema.json").write_text(json.dumps(anything), encoding="utf-8")
    assert schema.validate({}, "seed.schema.json", schemas, "seed.yaml") == []

    # 読んだものを書き換えても、次に読むものには響かない。
    schema.load_schemas(schemas)["seed.schema.json"]["type"] = "string"
    assert schema.validate({}, "seed.schema.json", schemas, "seed.yaml") == []
