"""公開する画面（portal/site/）が、作業とポータルの決まりに合っていること。"""

from __future__ import annotations

import re

import pytest

from alzkit.paths import RepoPaths
from alzportal import github
from alzsetup import channel


@pytest.fixture
def client_code(repo: RepoPaths) -> str:
    folder = repo.root / "portal" / "site" / "setup"
    return "\n".join(
        (folder / name).read_text(encoding="utf-8") for name in ("github.ts", "channel.ts")
    )


@pytest.mark.req("FR-SET-02")
def test_app_gets_exactly_the_permissions_the_portal_uses(client_code: str) -> None:
    found = _permissions(client_code, "PORTAL_APP")
    assert found == {name: access for name, (access, _) in github.permissions().items()}


@pytest.mark.req("FR-SET-06")
def test_only_the_throwaway_app_can_change_the_protection(client_code: str) -> None:
    """乗っ取られたポータルに、`main` の保護を外させない。"""
    assert "administration" not in github.permissions()
    assert _permissions(client_code, "PROTECTION_APP") == {
        "administration": "write",
        "contents": "read",
        "metadata": "read",
    }


@pytest.mark.req("FR-SET-07")
def test_only_the_throwaway_app_can_rewrite_workflows(client_code: str) -> None:
    """乗っ取られたポータルに、検査を通ったことにさせない（ADR-0052）。"""
    assert "workflows" not in github.permissions()
    assert _permissions(client_code, "UPDATE_APP") == {
        "contents": "write",
        "metadata": "read",
        "workflows": "write",
    }


def _permissions(client_code: str, app: str) -> dict[str, str]:
    block = client_code.split(f"const {app}: Purpose = {{")[1].split("permissions: {")[1]
    return dict(re.findall(r'(\w+): "(\w+)"', block.split("}")[0]))


def test_both_sides_use_the_same_places(client_code: str) -> None:
    for word in (channel.TO_RUN, channel.TO_PAGE, channel.FILE, channel.MESSAGE):
        assert word in client_code


@pytest.mark.req("FR-SET-03", "FR-SET-06", "FR-SET-07")
@pytest.mark.parametrize("name", ["setup.html", "protect.html", "update.html"])
def test_setup_page_talks_only_to_github(repo: RepoPaths, name: str) -> None:
    """GitHub App の鍵を扱う画面。ほかのサイトへは、何も送れないようにする。"""
    page = (repo.root / "portal" / "site" / name).read_text(encoding="utf-8")
    policy = page.split('content="default-src')[1].split('"')[0]
    assert re.findall(r"https?://[^;\s]+", policy) == [
        "https://api.github.com",
        "https://github.com",
    ]
    assert "unsafe" not in policy
