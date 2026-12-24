"""紹介ページ（portal/site/）。GitHub Pages に置く静的なページで、誰でも開ける。"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.test_screens import PHONE, _assert_room_for_fingers

# 紹介ページが見せる録画（portal/public/media/）。上から順に。
INTRO_RECORDINGS = [
    "consult",
    "request",
    "diagram",
    "dashboard",
    "phone",
    "approve",
    "deploy",
    "settings",
    "recommendations",
    "notice-investigation",
]
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uff01-\uff60]")


@pytest.mark.req("FR-PRT-35")
def test_intro_shows_the_real_screens_and_leads_to_the_setup(page: Page, site: str) -> None:
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    page.goto(site)

    expect(page).to_have_title(re.compile("セルフサービスポータルの紹介"))
    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Azure を使い始めるまでを、ポータルだけで。"
    )
    assert page.locator("html").get_attribute("lang") == "ja"
    expect(page.locator('meta[name="description"]')).to_have_attribute(
        "content", re.compile("ポータル")
    )
    for name in ("main", "banner", "contentinfo"):
        expect(page.get_by_role(name)).to_have_count(1)
    pictures = page.get_by_role("img")
    expect(pictures).to_have_count(len(INTRO_RECORDINGS))
    for index, name in enumerate(INTRO_RECORDINGS):
        picture = pictures.nth(index)
        picture.scroll_into_view_if_needed()
        expect(picture).to_have_js_property("complete", True)
        assert picture.evaluate("image => image.naturalWidth") > 0, name
        assert picture.evaluate("image => image.currentSrc").endswith(f"/media/{name}.gif")
    # 動いている録画は、止められる（最後の絵に替える）。
    first = page.get_by_role("figure").first
    first.get_by_role("button", name="止める").click()
    expect(pictures.first).to_have_attribute("src", "./media/consult.png")
    expect(first.get_by_role("button", name="再生する")).to_be_visible()
    # 文書へのリンクは、GitHub の上の、日本語の文書。
    documents = page.locator('a[href*="/blob/main/docs/"]')
    expect(documents.first).to_be_attached()
    for href in documents.evaluate_all("links => links.map(link => link.href)"):
        assert href.endswith(".md") and not href.endswith(".en.md"), href

    # ほかのサイトを読まない。
    assert [url for url in asked if not url.startswith(f"{site}/")] == []

    start = page.get_by_role("link", name="はじめる")
    expect(start).to_have_count(3)
    start.last.click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Azure Landing Zones の初期設定")


@pytest.mark.req("FR-PRT-35", "FR-PRT-19")
@pytest.mark.browser_context_args(locale="en-US")
def test_intro_follows_the_language_of_the_screen(page: Page, site: str) -> None:
    page.goto(site)

    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Get started on Azure, all from one portal."
    )
    expect(page).to_have_title(re.compile("^Self-service portal"))
    assert page.locator("html").get_attribute("lang") == "en"
    expect(page.locator('meta[name="description"]')).to_have_attribute(
        "content", re.compile("portal")
    )
    # 英語の画面には、英語の画面で撮った録画を出す。
    pictures = page.get_by_role("img")
    expect(pictures).to_have_count(len(INTRO_RECORDINGS))
    for index, name in enumerate(INTRO_RECORDINGS):
        picture = pictures.nth(index)
        picture.scroll_into_view_if_needed()
        expect(picture).to_have_attribute("src", f"./media/{name}.en.gif")
        expect(picture).to_have_js_property("complete", True)
        assert picture.evaluate("image => image.naturalWidth") > 0, name
    # 日本語は、言語を選ぶ箱の「日本語」だけ。読み上げる説明（alt）も、英語。
    shown = page.evaluate(
        """() => {
            const copy = document.body.cloneNode(true);
            copy.querySelectorAll("[lang]:not([lang=en])").forEach(element => element.remove());
            const spoken = [...copy.querySelectorAll("[alt], [aria-label]")]
                .map(element => element.getAttribute("alt") ?? element.getAttribute("aria-label"));
            return [copy.textContent, ...spoken].join(" ");
        }"""
    )
    assert not JAPANESE.findall(shown)
    for href in page.locator('a[href*="/blob/main/docs/"]').evaluate_all(
        "links => links.map(link => link.href)"
    ):
        assert href.endswith(".en.md"), href
    expect(page.get_by_role("link", name="Get started")).to_have_count(3)

    page.get_by_label("Language").select_option("ja")
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Azure を使い始めるまでを、ポータルだけで。"
    )
    expect(page).to_have_title(re.compile("セルフサービスポータルの紹介"))
    assert page.locator("html").get_attribute("lang") == "ja"
    expect(page.get_by_role("img").first).to_have_attribute("src", "./media/consult.gif")


@pytest.mark.req("FR-PRT-35", "FR-PRT-19")
@pytest.mark.browser_context_args(reduced_motion="reduce")
def test_intro_holds_still_for_people_who_reduce_motion(page: Page, site: str) -> None:
    page.goto(site)

    pictures = page.get_by_role("img")
    expect(pictures).to_have_count(len(INTRO_RECORDINGS))
    for index, name in enumerate(INTRO_RECORDINGS):
        expect(pictures.nth(index)).to_have_attribute("src", f"./media/{name}.png")
    first = pictures.first
    first.scroll_into_view_if_needed()
    expect(first).to_have_js_property("complete", True)
    assert first.evaluate("image => image.naturalWidth") > 0
    # 見たい人は、押せば動かせる。
    figure = page.get_by_role("figure").first
    figure.get_by_role("button", name="再生する").click()
    expect(first).to_have_attribute("src", "./media/consult.gif")
    expect(figure.get_by_role("button", name="止める")).to_be_focused()


@pytest.mark.req("FR-PRT-35", "FR-PRT-19")
def test_keyboard_alone_reads_the_intro(page: Page, site: str) -> None:
    page.goto(site)
    expect(page.get_by_role("heading", level=1)).to_be_visible()

    # 最初の Tab は、目次を飛ばして本文へ移るリンク。
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="本文へ移動")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()
    # 目次から、節へ移れる。
    contents = page.get_by_role("navigation", name="このページの目次")
    contents.get_by_role("link", name="よくある質問").focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("/#faq$"))
    expect(page.get_by_role("heading", name="よくある質問", level=2)).to_be_in_viewport()


@pytest.mark.req("FR-PRT-35", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_intro_without_scrolling_sideways(page: Page, site: str) -> None:
    page.goto(site)

    expect(page.get_by_role("heading", level=1)).to_be_visible()
    for name in ("はじめる", "GitHub"):
        expect(page.get_by_role("link", name=re.compile(name)).first).to_be_visible()
    # よくある質問は、押すと答えが開く。
    question = page.locator("details").first
    question.locator("summary").tap()
    expect(question).to_have_js_property("open", True)
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    _assert_room_for_fingers(page)


@pytest.mark.req("FR-PRT-35", "FR-PRT-19")
@pytest.mark.browser_context_args(color_scheme="dark")
def test_dark_setting_gives_a_dark_intro(page: Page, site: str) -> None:
    page.goto(site)
    expect(page.get_by_role("heading", level=1)).to_be_visible()

    red, green, blue = page.evaluate(
        "getComputedStyle(document.body).backgroundColor.match(/\\d+/g).map(Number)"
    )

    assert max(red, green, blue) < 60
