"""CI 用の ID のロールの設計（tests/spec/role_designs.py）が、想定外の割り当てを見つけるか。"""

from __future__ import annotations

import re

import pytest
import role_designs

from alzkit import roles
from alzkit.paths import RepoPaths

MINE = "/subscriptions/vended"
PLATFORM = "/subscriptions/platform"
AI = f"{MINE}/resourcegroups/rg-shop-ai/providers"
COSMOS = "microsoft.documentdb/databaseaccounts"
STORAGE = "microsoft.storage/storageaccounts"
OWNED = {(MINE, roles.OWNER)}


def _unexpected(*others: tuple[str, str]) -> list[tuple[str, str]]:
    return role_designs.unexpected_vending_roles(OWNED | set(others), {PLATFORM})


@pytest.mark.req("FR-IAM-03", "FR-VND-11")
def test_vending_may_hold_the_roles_that_build_ai_services_where_it_is_the_owner() -> None:
    made = [
        (f"{AI}/{STORAGE}/stai1", roles.STORAGE_BLOB_DATA_CONTRIBUTOR),
        (f"{AI}/{COSMOS}/cosmos-ai-1", role_designs.AI_BUILDER_ROLES[COSMOS]),
    ]
    assert _unexpected(*made) == []
    # 所有者ではないサブスクリプションでは、持たない。
    assert role_designs.unexpected_vending_roles(made, set()) == sorted(made)


@pytest.mark.req("FR-IAM-03")
@pytest.mark.parametrize(
    "assignment",
    [
        (PLATFORM, roles.OWNER),
        ("/subscriptions/other", roles.CONTRIBUTOR),
        (f"{MINE}/resourcegroups/rg-shop-ai", roles.STORAGE_BLOB_DATA_CONTRIBUTOR),
        (
            f"{MINE}/resourcegroups/rg-app/providers/{STORAGE}/st",
            roles.STORAGE_BLOB_DATA_CONTRIBUTOR,
        ),
        (f"{AI}/{COSMOS}/cosmos-ai-1", roles.STORAGE_BLOB_DATA_CONTRIBUTOR),
        (f"{AI}/{STORAGE}/stai1", roles.OWNER),
        ("/providers/microsoft.management/managementgroups/alz", roles.OWNER),
    ],
)
def test_any_other_role_of_vending_is_told(assignment: tuple[str, str]) -> None:
    assert _unexpected(assignment) == [assignment]


def test_the_ai_module_gives_only_the_designed_roles(repo: RepoPaths) -> None:
    """modules/ai-service に、パイプラインの ID のロールを足したら、設計も直すこと。"""
    module = repo.root / "modules" / "ai-service"
    foundry = (module / "foundry.tf").read_text(encoding="utf-8")
    block = foundry.split('resource "azapi_resource" "deployer" {', 1)[1].split("\n}\n", 1)[0]
    main = (module / "main.tf").read_text(encoding="utf-8")
    given = {
        re.search(rf'\b{role} += "([0-9a-f-]+)"', main)[1]  # type: ignore[index]
        for role in re.findall(r'role = "(\w+)"', block)
    }
    assert given == set(role_designs.AI_BUILDER_ROLES.values())
