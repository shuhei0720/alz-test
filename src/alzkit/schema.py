"""JSON Schema による検証。

スキーマは `schemas/*.schema.json` に置き、ファイル名を `$id` にする。
別のスキーマはファイル名で参照する（例: `toggles.schema.json#/$defs/all_partial`）。
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from alzkit.problems import Problem


@dataclass(frozen=True)
class _Loaded:
    """読んで確かめたスキーマの一式と、そこから作った検証器。"""

    schemas: dict[str, dict[str, Any]]
    registry: Registry
    validators: dict[str, Draft202012Validator] = field(default_factory=dict)


# スキーマを読んで確かめるのは、検証そのものより時間がかかる。同じ中身なら、作ったものを使い回す。
# キーは中身から作る（場所ではない）。ポータルとテストは、スキーマを別の場所に写してから検証する。
_LOADED: dict[bytes, _Loaded] = {}
_KEPT = 4


def _load(schemas_dir: Path) -> _Loaded:
    texts = {path.name: path.read_bytes() for path in sorted(schemas_dir.glob("*.schema.json"))}
    digest = hashlib.sha256()
    for name, text in texts.items():
        digest.update(f"{name}\0{len(text)}\0".encode())
        digest.update(text)
    key = digest.digest()
    loaded = _LOADED.get(key)
    if loaded is None:
        schemas: dict[str, dict[str, Any]] = {}
        for name, text in texts.items():
            schema = json.loads(text)
            if schema.get("$id") != name:
                raise ValueError(f"{name}: $id はファイル名と同じにしてください")
            Draft202012Validator.check_schema(schema)
            schemas[name] = schema
        registry = Registry().with_resources(
            (name, Resource.from_contents(schema)) for name, schema in schemas.items()
        )
        loaded = _Loaded(schemas, registry)
        while len(_LOADED) >= _KEPT:
            _LOADED.pop(next(iter(_LOADED)))
        _LOADED[key] = loaded
    return loaded


def load_schemas(schemas_dir: Path) -> dict[str, dict[str, Any]]:
    """`schemas_dir` の全スキーマを、ファイル名をキーにして読む。返すのは写しで、書き換えてよい。"""
    return copy.deepcopy(_load(schemas_dir).schemas)


def build_validator(name: str, schemas_dir: Path) -> Draft202012Validator:
    loaded = _load(schemas_dir)
    if name not in loaded.schemas:
        raise KeyError(f"スキーマ {name} が {schemas_dir} にありません")
    if name not in loaded.validators:
        loaded.validators[name] = Draft202012Validator(
            loaded.schemas[name], registry=loaded.registry
        )
    return loaded.validators[name]


def validate(instance: Any, name: str, schemas_dir: Path, source: str) -> list[Problem]:
    """`instance` をスキーマ `name` で検証し、違反を位置の順に返す。

    文は、jsonschema の文（英語）をそのまま使う。日本語と英語で同じ。
    """
    validator = build_validator(name, schemas_dir)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(map(str, e.absolute_path)))
    return [
        Problem(
            source=source,
            location="/" + "/".join(str(part) for part in error.absolute_path),
            message=error.message,
            english=error.message,
        )
        for error in errors
    ]
