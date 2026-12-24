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
    block = client_code.split("const PERMISSIONS = {")[1].split("}")[0]
    found = dict(re.findall(r'(\w+): "(\w+)"', block))
    assert found == {name: access for name, (access, _) in github.permissions().items()}


def test_both_sides_use_the_same_places(client_code: str) -> None:
    for word in (channel.TO_RUN, channel.TO_PAGE, channel.FILE, channel.MESSAGE):
        assert word in client_code


@pytest.mark.req("FR-SET-03")
def test_setup_page_talks_only_to_github(repo: RepoPaths) -> None:
    """GitHub App の鍵を扱う画面。ほかのサイトへは、何も送れないようにする。"""
    page = (repo.root / "portal" / "site" / "setup.html").read_text(encoding="utf-8")
    policy = page.split('content="default-src')[1].split('"')[0]
    assert re.findall(r"https?://[^;\s]+", policy) == [
        "https://api.github.com",
        "https://github.com",
    ]
    assert "unsafe" not in policy
