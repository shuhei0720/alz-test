"""見本のアプリ（samples/）の、確認の結果の判定。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.req("NFR-TST-05")


def _judge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("judge", REPO / "samples" / "judge.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _output(line: str) -> dict:
    """az vm run-command invoke の応答の形。"""
    message = f"Enable succeeded: \n[stdout]\nwaiting\n{line}\n\n[stderr]\n"
    return {"value": [{"code": "ProvisioningState/succeeded", "message": message}]}


GOOD = {"web": 1, "dns": "10.10.128.68", "write": "201", "read": 1, "internet": "000"}


def test_everything_as_expected_passes() -> None:
    judge = _judge()
    found = judge.checks(judge.parse(_output(json.dumps(GOOD))))
    assert all(ok for _, ok, _ in found)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("web", 0),
        # パブリックなアドレスに解決された（プライベート エンドポイントを通っていない）。
        ("dns", "20.60.1.1"),
        ("dns", ""),
        ("write", "403"),
        ("read", 0),
        # インターネットに出られた。
        ("internet", "200"),
    ],
)
def test_anything_unexpected_fails(key: str, value: object) -> None:
    judge = _judge()
    found = judge.checks(judge.parse(_output(json.dumps({**GOOD, key: value}))))
    assert not all(ok for _, ok, _ in found)


def test_missing_result_stops_with_the_output() -> None:
    judge = _judge()
    with pytest.raises(SystemExit, match="確認の結果が見つかりません"):
        judge.parse(_output("no json here"))
