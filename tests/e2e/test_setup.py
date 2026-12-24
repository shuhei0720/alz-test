"""紹介ページと、初期設定の画面。偽の GitHub と Azure（tests/setup_world.py）で、最後まで進める。

画面も作業（alzsetup.session）も本物で、GitHub のブランチを通した暗号のやり取りも、そのまま動かす。
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from alzkit.paths import RepoPaths
from tests.e2e.conftest import REPO
from tests.setup_world import SECTION, SUBSCRIPTIONS, World


@pytest.fixture(autouse=True)
def missing_files(browser_errors: list[str]) -> Iterator[None]:
    """作業がまだ書いていないものと、終わって消したものは、404 が正しい。"""
    yield
    browser_errors[:] = [text for text in browser_errors if "status of 404" not in text]


def _open(page: Page, site: str, case: str = "") -> World:
    world = World(RepoPaths(REPO), pace=0.1, case=case)
    world.site = site
    world.browser(page)
    page.goto(f"{site}/setup.html")
    return world


def _connect_repository(page: Page) -> None:
    page.get_by_role("button", name="GitHub App を作る").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="GitHub で入れる").click()
    page.get_by_role("link", name="Install").click()
    page.get_by_role("button", name=re.compile("を使う$")).click()


def _sign_in(page: Page) -> None:
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    with page.expect_popup():
        page.get_by_role("link", name="Microsoft の画面を開く").click()


def _choose_subscriptions(page: Page) -> None:
    ids = {name: key for key, name in SUBSCRIPTIONS.items()}
    subscriptions = page.get_by_role("group", name="サブスクリプション")
    for role, name in {
        "ポータルとパイプライン": "contoso-portal",
        "管理": "contoso-management",
        "接続": "contoso-connectivity",
        "セキュリティ": "contoso-security",
    }.items():
        subscriptions.get_by_label(role, exact=True).select_option(value=ids[name])


def _run(page: Page) -> None:
    page.get_by_role("button", name="確かめて、次へ").click()
    page.get_by_role("button", name="実行する").click()


@pytest.mark.req("FR-SET-01", "FR-SET-02", "FR-SET-04")
def test_setup_from_the_introduction_to_the_portal(page: Page, site: str) -> None:
    world = _open(page, site)
    page.goto(site)
    page.get_by_role("banner").get_by_role("link", name="はじめる").click()
    _connect_repository(page)
    _sign_in(page)

    # 選び忘れは、送る前に、その場所で知らせる。
    page.get_by_role("button", name="確かめて、次へ").click(timeout=30_000)
    expect(page.get_by_text("直すところがあります")).to_be_visible(timeout=30_000)

    _choose_subscriptions(page)
    _run(page)
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)
    expect(page.get_by_role("link", name="ポータルを開く")).to_have_attribute(
        "href", re.compile("^https://ca-alz-portal")
    )
    assert world.committed
    # 終わったら、鍵をブラウザーに残さない。
    kept = page.evaluate("localStorage.getItem('alzsetup')")
    assert "PRIVATE KEY" not in kept and '"keys"' not in kept


@pytest.mark.req("FR-SET-04")
def test_work_continues_while_the_page_is_closed(page: Page, site: str) -> None:
    """閉じて開き直すと、続きから見られる。閉じている間に終わっていれば、ポータルへ案内する。"""
    world = _open(page, site)
    _connect_repository(page)
    _sign_in(page)
    _choose_subscriptions(page)
    page.reload()
    _choose_subscriptions(page)
    _run(page)
    expect(page.get_by_text("常設部分を作る")).to_be_visible(timeout=30_000)
    page.goto("about:blank")
    for _ in range(300):
        if world.runs[0]["status"] == "completed":
            break
        page.wait_for_timeout(100)
    page.goto(f"{site}/setup.html")
    expect(page.get_by_role("link", name="ポータルを開く")).to_have_attribute(
        "href", re.compile("^https://ca-alz-portal"), timeout=30_000
    )


@pytest.mark.req("FR-SET-04")
def test_stopped_work_is_started_again(page: Page, site: str) -> None:
    """GitHub の側で作業が止まったら、同じ GitHub App とリポジトリで、始め直せる。"""
    world = _open(page, site)
    _connect_repository(page)
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    world.stop()
    page.get_by_role("button", name="もう一度始める").click(timeout=30_000)
    _sign_in(page)
    expect(page.get_by_role("button", name="確かめて、次へ")).to_be_visible(timeout=30_000)


def test_earlier_run_is_stopped_only_when_asked(page: Page, site: str) -> None:
    world = _open(page, site)
    _connect_repository(page)
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    # 途中のものを忘れたブラウザー（別の端末など）から、もう一度始める。
    page.evaluate("localStorage.clear()")
    page.reload()
    _connect_repository(page)
    expect(page.get_by_text("前に始めた「Setup」が、まだ動いています")).to_be_visible()
    assert [run["status"] for run in world.runs] == ["in_progress"]
    page.get_by_role("button", name="止めて、始め直す").click()
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    assert [run["status"] for run in world.runs] == ["in_progress", "completed"]


@pytest.mark.req("FR-SET-04")
def test_person_merges_the_settings_when_main_is_protected(page: Page, site: str) -> None:
    """保護された main には、直接は書けない。PR を作る画面へ案内し、マージを待つ。"""
    _open(page, site, "protected")
    _connect_repository(page)
    _sign_in(page)
    _choose_subscriptions(page)
    _run(page)
    ask = page.get_by_text("プル リクエストを作ってください", exact=True)
    expect(ask).to_be_visible(timeout=60_000)
    with page.expect_popup() as opened:
        page.get_by_role("link", name="プル リクエストを作る").click()
    opened.value.get_by_role("link", name="Merge pull request").click()
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)


@pytest.mark.req("FR-SET-04")
def test_settings_are_chosen_again_after_a_failure(page: Page, site: str) -> None:
    """やり直しても通らない答えは、前の答えを残したまま、選び直せる。"""
    _open(page, site, "refused")
    _connect_repository(page)
    _sign_in(page)
    _choose_subscriptions(page)
    billing = page.get_by_label("新しいサブスクリプションの請求先")
    billing.select_option(value=SECTION)
    _run(page)
    expect(page.get_by_text("請求先の所有者が要ります")).to_be_visible(timeout=60_000)
    page.get_by_role("button", name="設定を選び直す").click()
    expect(billing).to_have_value(SECTION, timeout=30_000)
    billing.select_option(value="")
    _run(page)
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)


@pytest.mark.req("FR-SET-02")
def test_person_chooses_the_tenant(page: Page, site: str) -> None:
    _open(page, site, "tenants")
    _connect_repository(page)
    _sign_in(page)
    page.get_by_role("button", name="Fabrikam").click(timeout=30_000)
    expect(page.get_by_text("Fabrikam にサインインしています")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-SET-02", "FR-PRT-19")
def test_setup_speaks_english_on_a_phone(page: Page, site: str) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    _open(page, site)
    page.get_by_label("表示する言語").select_option("en")
    expect(page.get_by_role("heading", name="Azure Landing Zones setup")).to_be_visible()
    page.get_by_role("button", name="Create the GitHub App").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="Install on GitHub").click()
    page.get_by_role("link", name="Install").click()
    page.get_by_role("button", name=re.compile("^Use ")).click()
    expect(page.get_by_role("link", name="Open the Microsoft page")).to_be_visible(timeout=30_000)
    # 横にはみ出さない。
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
