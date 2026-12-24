"""bootstrap の plan のロールが、実機検査と同じ設計（tests/spec/role_designs.py）どおりであること。

実機検査（tests/spec/test_bootstrap.py）は apply の後にしか動かない。ロールの操作や割り当てを
足して、設計を直し忘れると、マージの後で落ち、後ろの段がすべて止まる。ここで、PR の plan で落とす。
"""

from __future__ import annotations

import re
from typing import Any

import pytest
import role_designs

from alzkit import config, naming, plan

from .conftest import REPO_ROOT

BOOTSTRAP_STACK = "bootstrap"
_KEY = re.compile(r'\["([^"]+)"\]$')


def _key(change: plan.Change) -> str:
    found = _KEY.search(change.address)
    assert found, change.address
    return found.group(1)


def _properties(change: plan.Change) -> dict[str, Any]:
    body = (change.after or {}).get("body") or {}
    return body.get("properties") or {}


def _kept(changes: list[plan.Change], arm_type: str) -> list[plan.Change]:
    """plan の後に残るもの（作る、変える、変えないもの。消すものは除く）。"""
    return [
        change
        for change in changes
        if change.mode == "managed"
        and change.terraform_type == "azapi_resource"
        and change.arm_type == arm_type
        and change.after is not None
    ]


@pytest.mark.req("FR-IAM-03", "FR-IAM-04")
def test_custom_roles_have_the_designed_actions(
    changes: list[plan.Change], stack: str | None, toggles: dict
) -> None:
    """bootstrap が作るロールが、設計にあるロールだけで、操作が設計どおりであること。"""
    if stack != BOOTSTRAP_STACK:
        pytest.skip("bootstrap のスタックだけが対象")
    found = {
        _key(change): _properties(change)["permissions"][0]["actions"]
        for change in _kept(changes, plan.ROLE_DEFINITION_TYPE)
    }

    assert sorted(found) == sorted(naming.CUSTOM_ROLE_KEYS)
    problems = [
        problem
        for key, actions in found.items()
        for problem in role_designs.custom_role_problems(key, actions, toggles)
    ]
    assert problems == [], "設計（tests/spec/role_designs.py）と違うロール:\n" + "\n".join(problems)


@pytest.mark.req("FR-IAM-03", "FR-IAM-04")
def test_identities_get_exactly_the_designed_roles(
    changes: list[plan.Change], stack: str | None
) -> None:
    """bootstrap が ID ごとに与えるロール割り当てが、設計と同じであること。

    割り当ての名前は <ID>/<範囲のキー>/<ロール>。範囲とロールは、plan の時点で決まる。
    """
    if stack != BOOTSTRAP_STACK:
        pytest.skip("bootstrap のスタックだけが対象")
    platform = config.load(REPO_ROOT / "config")
    designed = role_designs.bootstrap_assignments(
        platform, config.load_stacks(REPO_ROOT / "config")
    )
    found: dict[str, set[tuple[str, str]]] = {}
    for change in _kept(changes, plan.ROLE_ASSIGNMENT_TYPE):
        identity = _key(change).split("/", 1)[0]
        role = str(_properties(change)["roleDefinitionId"]).rsplit("/", 1)[-1].lower()
        found.setdefault(identity, set()).add((str(change.after["parent_id"]).lower(), role))

    for identity in sorted(set(found) | {name for name, items in designed.items() if items}):
        wanted = designed.get(identity, set())
        planned = found.get(identity, set())
        assert planned == wanted, (
            f"{identity}: 設計（tests/spec/role_designs.py）と違う割り当て\n"
            f"  設計にないもの: {sorted(planned - wanted)}\n"
            f"  plan にないもの: {sorted(wanted - planned)}"
        )
