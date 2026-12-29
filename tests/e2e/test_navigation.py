"""画面の移り方、スマートフォン、キーボード、英語の画面。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import contextlib
import json
import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import DATA_LAB, NARROW, PHONE, REASON, SALES, assert_room_for_fingers, cards

pytestmark = pytest.mark.req("NFR-TST-07")

# --- 行き先がないとき --------------------------------------------------------


@pytest.mark.req("FR-PRT-10")
def test_sidebar_and_article_foot_lead_to_other_documents(page: Page) -> None:
    page.goto("/")

    # サイドバーのカテゴリーから、その種類の一覧へ。
    page.get_by_role("navigation", name="カテゴリー").get_by_role(
        "link", name="設計", exact=True
    ).click()
    design = page.get_by_role("region", name="設計", exact=True)
    expect(design).to_be_in_viewport()
    design.get_by_role("link", name=re.compile("DES-002")).click()
    expect(page.get_by_role("article")).to_contain_text("DES-002")

    # 記事の末尾から、同じ種類の前後の文書へ。
    around = page.get_by_role("navigation", name="前後の文書")
    expect(around.get_by_role("link")).to_have_count(3)
    around.get_by_role("link").last.click()
    expect(page.get_by_role("article")).to_contain_text("DES-003")
    page.get_by_role("navigation", name="前後の文書").get_by_role("link", name="一覧").click()
    expect(page).to_have_url(re.compile(r"/docs#design$"))


def test_unknown_address_leads_back_home(page: Page) -> None:
    page.goto("/nowhere")
    expect(page.get_by_text("ページが見つかりません")).to_be_visible()

    page.get_by_role("link", name="ホームへ戻る").click()

    expect(page.get_by_role("heading", level=1)).to_contain_text("こんにちは")


def test_unknown_document_says_so(page: Page, browser_errors: list[str]) -> None:
    page.goto("/docs/DES-999")

    expect(page.get_by_role("alert")).to_contain_text("文書が見つかりません")
    # API が 404 を返したことを、ブラウザーがコンソールに書く。これは正しい動き。
    assert all("404" in error for error in browser_errors)
    browser_errors.clear()


# --- 使いやすさ --------------------------------------------------------------


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**NARROW)
def test_narrow_screen_folds_the_menu(page: Page) -> None:
    page.goto("/")
    menu = page.get_by_role("link", name="文書", exact=True)
    expect(menu).to_be_hidden()
    expect(cards(page)).to_have_count(2)

    page.get_by_role("button", name="メニューを開く").click()
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()

    page.get_by_role("button", name="メニューを開く").click()
    menu.click()

    expect(page).to_have_url(re.compile("/docs$"))
    expect(menu).to_be_hidden()


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**NARROW)
@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/docs",
        "/docs/DES-007",
        "/docs/REQ-001",
        "/learn",
        "/admin",
        "/diagram",
        "/diagram?view=network",
        "/diagram?view=stacks&show=list",
        "/requests",
        "/requests/new",
        "/requests/new/network?landing_zone=sales-portal",
        "/requests/new/exemption?landing_zone=sales-portal",
        "/requests/new/retire?landing_zone=sales-portal",
        "/requests/new/firewall?landing_zone=sales-portal",
        "/requests/new/subscription",
        "/requests/new/access?landing_zone=sales-portal",
        "/requests/new/budget?landing_zone=sales-portal",
        "/requests/new/details?landing_zone=sales-portal",
        "/requests/new/defender?landing_zone=sales-portal",
        "/requests/new/purchase?landing_zone=sales-portal",
        "/requests/new/dns?landing_zone=sales-portal",
        "/requests/new/settings",
        "/requests/new/toggles",
        "/requests/new/benchmark",
        "/requests/new/firewall_common",
        "/requests/new/reservation",
        "/requests/new/team",
        "/requests/new/team_change?team=sales-portal",
        "/requests/new/application?team=sales-portal",
        "/requests/new/account?team=sales-portal",
        "/admin/recommendations",
        f"/subscriptions/{DATA_LAB}",
        f"/subscriptions/{SALES}?tab=security",
        f"/subscriptions/{SALES}?tab=compliance",
        f"/subscriptions/{DATA_LAB}?tab=advisor",
        "/costs",
        "/addresses",
        "/ledger",
        "/ledger/dns",
        "/ledger/firewall",
        "/ledger/exemptions",
        "/ledger/access",
        "/consult",
        "/consult?agent=inquiry",
        "/admin/investigate",
    ],
)
def test_narrow_screen_does_not_scroll_sideways(page: Page, sign_in: Any, path: str) -> None:
    sign_in("tanaka")
    page.goto(path)
    expect(page.get_by_role("heading", level=1)).to_be_visible()

    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")

    assert overflow <= 0


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_keeps_the_menu_at_hand_while_reading(page: Page) -> None:
    page.goto("/docs/DES-007")
    # 図を描き終えるまでは、文書の長さが変わる。描き終えてから、位置を比べる。
    expect(page.locator(".diagram svg").first).to_be_visible()
    expect(page.locator(".diagram.skeleton")).to_have_count(0)
    page.evaluate("window.scrollTo(0, 3000)")
    before = page.evaluate("window.scrollY")
    assert before > 0

    # 長い文書の途中でも、題字の帯は上に残っていて、メニューを開ける。
    # tap() は、押す前に要素を画面の中へ動かそうとして、上に残る帯では位置をずらす。
    # 指と同じに、場所を押す。
    button = page.get_by_role("button", name="メニューを開く").bounding_box()
    assert button
    page.touchscreen.tap(button["x"] + button["width"] / 2, button["y"] + button["height"] / 2)
    home = page.get_by_role("navigation", name="メニュー").get_by_role("link", name="ホーム")
    expect(home).to_be_in_viewport()
    # メニューは本文に重ねて出す。読んでいた位置は動かない。
    assert page.evaluate("window.scrollY") == before

    home.tap()

    # 移った先の画面は、先頭から読む。
    expect(page.get_by_role("heading", level=1)).to_contain_text("こんにちは")
    page.wait_for_function("window.scrollY === 0")


def _scrolls_to(page: Page, top: int) -> None:
    """読む位置が `top` になるのを待つ（画面を描き終えてから動くので、少しかかる）。"""
    for _ in range(50):
        if page.evaluate("window.scrollY") == top:
            return
        page.wait_for_timeout(100)
    assert page.evaluate("window.scrollY") == top


@pytest.mark.req("FR-PRT-10")
def test_going_back_to_a_document_returns_to_where_it_was_read(page: Page) -> None:
    page.goto("/docs/GUIDE-001")
    heading = page.get_by_role("heading", level=1)
    title = heading.inner_text()
    # 文書の終わりのほうにある、ほかの文書へのリンクから移る。
    link = page.get_by_role("article").locator("a[href^='/docs/']").last
    link.scroll_into_view_if_needed()
    reading = page.evaluate("window.scrollY")
    assert reading > 1000

    link.click()
    expect(heading).not_to_have_text(title)
    _scrolls_to(page, 0)

    # 戻ると、先頭ではなく、読んでいた位置に戻る。
    page.go_back()
    expect(heading).to_have_text(title)
    _scrolls_to(page, reading)


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reaches_a_section_from_the_top_of_the_document(page: Page) -> None:
    page.goto("/docs/DES-007")
    target = page.get_by_role("heading", name="11. パイプラインとテスト")
    expect(target).not_to_be_in_viewport()

    page.locator("summary").filter(has_text="この文書の見出し").tap()
    page.get_by_role("navigation", name="この文書の見出し").get_by_role(
        "link", name="11. パイプラインとテスト"
    ).tap()

    expect(target).to_be_in_viewport()
    # 上に残る帯の下に、見出しが隠れない。
    masthead = page.locator(".masthead").bounding_box()
    heading = target.bounding_box()
    assert masthead and heading
    assert heading["y"] >= masthead["y"] + masthead["height"]


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_shows_tables_as_cards(page: Page) -> None:
    page.goto("/docs/DES-007")
    table = page.get_by_role("article").locator("table").first
    expect(table).to_be_visible()

    # 列の見出しは出さず、行ごとの札にして、欄の前に見出しを付ける。横には動かさない。
    expect(table.locator("thead")).to_be_hidden()
    headers = table.locator("thead th").all_text_contents()
    labels = (
        table.locator("tbody tr")
        .first.locator("td")
        .evaluate_all("cells => cells.map(cell => getComputedStyle(cell, '::before').content)")
    )
    assert labels[1:] == [f'"{header}"' for header in headers[1:]]
    widths = table.locator("tbody td").evaluate_all(
        "cells => cells.map(cell => cell.getBoundingClientRect().right)"
    )
    assert max(widths) <= NARROW["viewport"]["width"]


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_enlarges_diagrams_to_a_readable_size(page: Page) -> None:
    page.goto("/docs/DES-007")
    figure = page.locator(".diagram").first
    expect(figure.locator("svg").first).to_be_visible()

    figure.get_by_role("button", name="図を大きく表示").tap()

    # 画面いっぱいに開き、図は縮めずに出す。はみ出す分は、指で動かして見る。
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    box = dialog.bounding_box()
    assert box and box["width"] == NARROW["viewport"]["width"]
    area = dialog.locator(".diagram__large")
    scale = area.locator("svg").evaluate(
        "svg => svg.getBoundingClientRect().width / svg.viewBox.baseVal.width"
    )
    assert scale >= 0.99
    assert area.evaluate("area => area.scrollWidth > area.clientWidth")

    dialog.get_by_role("button", name="閉じる").tap()
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/docs",
        "/docs/DES-007",
        "/admin",
        "/diagram",
        "/diagram?view=network&show=list",
        "/requests",
        "/requests/new",
        "/requests/new/network?landing_zone=sales-portal",
        "/requests/new/defender?landing_zone=sales-portal",
        "/requests/new/retire?landing_zone=sales-portal",
        "/requests/new/firewall?landing_zone=sales-portal",
        "/requests/new/subscription",
        "/requests/new/access?landing_zone=sales-portal",
        "/requests/new/budget?landing_zone=sales-portal",
        "/requests/new/details?landing_zone=sales-portal",
        "/requests/new/purchase?landing_zone=sales-portal",
        "/requests/new/dns?landing_zone=sales-portal",
        "/requests/new/settings",
        "/requests/new/toggles",
        "/requests/new/benchmark",
        "/requests/new/firewall_common",
        "/requests/new/reservation",
        "/requests/new/team",
        "/requests/new/team_change?team=sales-portal",
        "/requests/new/application?team=sales-portal",
        "/requests/new/account?team=sales-portal",
        "/admin/recommendations",
        f"/subscriptions/{SALES}",
        "/costs",
        "/addresses",
        "/ledger",
        "/ledger/dns",
        "/ledger/firewall",
        "/ledger/exemptions",
        "/ledger/access",
        "/consult",
        "/consult?agent=inquiry",
        "/admin/investigate",
    ],
)
def test_phone_gives_fingers_room(page: Page, sign_in: Any, path: str) -> None:
    sign_in("tanaka")
    page.goto(path)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.get_by_role("button", name="メニューを開く").tap()

    assert_room_for_fingers(page)


@pytest.mark.req("FR-PRT-19", "FR-PRT-12")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_starts_and_follows_a_destroy(page: Page, sign_in: Any, platform_state: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")

    # 確かめの窓は、画面に収まり、指で押せる。
    page.get_by_role("button", name="基盤を削除する").tap()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    box = dialog.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert_room_for_fingers(page)
    dialog.get_by_role("textbox").fill("alz")
    dialog.get_by_role("button", name="削除を始める").tap()

    # 進み具合は、横にはみ出さずに読める。
    expect(page.get_by_role("heading", name="いまの削除")).to_be_visible()
    expect(page.get_by_role("progressbar")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)
    expect(page.get_by_role("main").get_by_text("未デプロイ")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-PRT-19", "FR-PRT-06")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_sends_a_request_and_reads_its_progress(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    page.goto("/requests/new/network?landing_zone=sales-portal")

    # フォームは、横にはみ出さず、指で押せる。
    page.get_by_role("button", name="サブネットを足す").tap()
    added = page.get_by_role("group", name="サブネット").get_by_role("listitem").nth(2)
    added.get_by_label("名前").fill("snet-batch")
    added.get_by_label("大きさ").fill("27")
    page.get_by_label("申請の理由").fill(REASON)
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)
    page.get_by_role("button", name="申請を出す").tap()

    # 申請の画面。進み具合と、変わるところ（札の形）が、幅に収まる。
    expect(page.get_by_role("list", name="申請の進み具合")).to_be_visible()
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes).to_contain_text("snet-batch")
    assert changes.locator("thead").is_hidden()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)

    # 確かめの窓も、画面に収まる。
    page.get_by_role("button", name="取り下げる").tap()
    dialog = page.get_by_role("dialog")
    box = dialog.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert_room_for_fingers(page)
    dialog.get_by_role("button", name="取り下げる").tap()
    expect(page.get_by_role("main").get_by_text("取り下げました")).to_be_visible()

    # 一覧も、札の形で読める。
    page.goto("/requests")
    listed = page.get_by_role("table", name="あなたの申請")
    expect(listed).to_contain_text("取り下げ")
    assert listed.locator("thead").is_hidden()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0


@pytest.mark.req("FR-PRT-19")
def test_keyboard_alone_reaches_the_documents(page: Page) -> None:
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()

    # 最初の Tab は、メニューを飛ばして本文へ移るリンク。
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="本文へ移動")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()

    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    # メニューの項目が増えても通るように、回数は多めに取る。
    for _ in range(20):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.textContent.trim()") == "文書":
            break
    page.keyboard.press("Enter")

    expect(page).to_have_url(re.compile("/docs$"))


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(color_scheme="dark")
def test_dark_setting_gives_dark_screens(page: Page) -> None:
    page.goto("/docs/DES-007")
    expect(page.locator(".diagram svg").first).to_be_visible()

    red, green, blue = page.evaluate(
        "getComputedStyle(document.body).backgroundColor.match(/\\d+/g).map(Number)"
    )

    assert max(red, green, blue) < 60


def test_every_screen_has_one_main_heading_and_a_title(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    paths = (
        "/",
        "/diagram",
        "/docs",
        "/docs/GUIDE-001",
        "/learn",
        "/admin",
        "/requests",
        "/requests/new",
        "/requests/new/settings",
        "/requests/new/benchmark",
        "/admin/recommendations",
        f"/subscriptions/{SALES}",
        f"/subscriptions/{SALES}?tab=compliance",
        "/costs",
        "/addresses",
        "/ledger",
        "/ledger/dns",
        "/ledger/firewall",
        "/ledger/exemptions",
        "/ledger/access",
        "/consult",
        "/admin/investigate",
        "/teams",
        "/teams/sales-portal",
    )
    titles = set()
    for path in paths:
        page.goto(path)
        heading = page.get_by_role("heading", level=1)
        expect(heading).to_have_count(1)
        # タブと履歴で画面を見分けられるよう、題名は、画面の見出しとサイトの名前にする。
        # ホームは、サイトの名前だけ。
        title = "セルフサービスポータル"
        if path != "/":
            title = f"{' '.join(heading.inner_text().split())} | {title}"
        expect(page).to_have_title(title)
        titles.add(title)
    assert len(titles) > len(paths) / 2
    assert page.locator("html").get_attribute("lang") == "ja"

    # 題名も、画面の言語に合わせる。
    page.get_by_label("表示する言語").select_option("en")
    expect(page).to_have_title(re.compile(r".+ \| Self-service portal$"))


# 英語の画面で見る場所。見本の人ごと。申請のフォームは、/requests/new の一覧から全部たどる。
ENGLISH_SCREENS = [
    "/",
    "/diagram",
    "/ledger",
    "/ledger/dns",
    "/ledger/firewall",
    "/ledger/exemptions",
    "/ledger/access",
    "/costs",
    "/addresses",
    "/teams",
    "/teams/sales-portal",
    "/requests",
    "/consult",
    "/docs",
    "/learn",
    f"/subscriptions/{SALES}",
]


ENGLISH_ADMIN_SCREENS = ["/admin", "/admin/recommendations", "/admin/investigate"]


JAPANESE_RUN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uff01-\uff60]+")


# --- 英語の画面の訳し漏れ ----------------------------------------------------


@pytest.mark.req("FR-PRT-19")
@pytest.mark.browser_context_args(locale="en-US")
@pytest.mark.parametrize("persona", ["sato", "tanaka"])
def test_english_screens_show_japanese_only_in_data(page: Page, sign_in: Any, persona: str) -> None:
    """英語の画面に出る日本語は、API が返したデータの中のものだけであること。

    画面の文言の訳し漏れを見つける。申請の中身、名前、英語版のない文書など、
    利用者のデータは訳さない（ADR-0048）ので、API の返した値に含まれる日本語は、データとして許す。
    言語を選ぶ箱の「日本語」は、lang="ja" なので見ない。
    """
    sign_in(persona)
    returned: list[str] = []

    def keep(response: Any) -> None:
        if "/api/" not in response.url:
            return
        # JSON でない応答は、文字列のまま。本文を読めない応答（転送など）には、データがない。
        with contextlib.suppress(Exception):
            returned.append(json.dumps(response.json(), ensure_ascii=False))
            return
        with contextlib.suppress(Exception):
            returned.append(response.text())

    page.on("response", keep)
    page.goto("/requests/new")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    forms = page.locator('main a[href^="/requests/new/"]').evaluate_all(
        "links => [...new Set(links.map(link => link.getAttribute('href')))]"
    )
    assert forms
    screens = [*ENGLISH_SCREENS, *(ENGLISH_ADMIN_SCREENS if persona == "tanaka" else []), *forms]

    missed: dict[str, str] = {}
    for path in screens:
        page.goto(path)
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        # 文字の塊（テキストのノード）ごとに見る。隣のデータとつながって、
        # データにない並びにならないように。
        pieces = page.evaluate(
            """() => {
                const pieces = [];
                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                for (let node = walker.nextNode(); node; node = walker.nextNode()) {
                    if (node.parentElement?.closest("[lang]:not([lang=en])")) continue;
                    pieces.push(node.data);
                }
                for (const element of document.body.querySelectorAll(
                    "[alt], [aria-label], [placeholder], [title]"
                )) {
                    if (element.closest("[lang]:not([lang=en])")) continue;
                    for (const name of ["alt", "aria-label", "placeholder", "title"]) {
                        const value = element.getAttribute(name);
                        if (value) pieces.push(value);
                    }
                }
                return pieces;
            }"""
        )
        data = "\n".join(returned)
        for piece in pieces:
            for run in JAPANESE_RUN.findall(piece):
                if run not in data:
                    missed.setdefault(run, path)
    assert missed == {}, missed
