"""文書と、学習資料。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import PHONE, assert_room_for_fingers

pytestmark = pytest.mark.req("NFR-TST-07")

# --- 文書 --------------------------------------------------------------------


@pytest.mark.req("FR-PRT-10")
def test_documents_are_grouped_and_readable(page: Page) -> None:
    page.goto("/")
    page.get_by_role("link", name="文書", exact=True).click()

    expect(page).to_have_url(re.compile("/docs$"))
    expect(page.get_by_role("link", name="文書", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    guides = page.get_by_role("region", name="利用者ガイド")
    expect(guides.get_by_role("link")).not_to_have_count(0)

    guides.get_by_role("link", name="ポータルの使い方").click()

    expect(page).to_have_url(re.compile("/docs/GUIDE-001$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("ポータルの使い方")
    expect(page.get_by_role("article")).to_contain_text("GUIDE-001")


@pytest.mark.req("FR-PRT-10")
def test_links_between_documents_stay_in_the_portal(page: Page) -> None:
    page.goto("/docs/GUIDE-001")

    # 同じ文書へのリンクは、いくつあってもよい。どれも、ポータルの中で開く。
    page.get_by_role("article").get_by_role("link", name="OPS-001").first.click()

    expect(page).to_have_url(re.compile("/docs/OPS-001$"))
    expect(page.get_by_role("heading", level=1)).to_contain_text("初期設定の手順")


@pytest.mark.req("FR-PRT-10")
def test_document_opens_from_its_address(page: Page) -> None:
    """文書の URL を人に渡せる。開き直しても、同じ文書が出る。"""
    page.goto("/docs/DES-007")
    expect(page.get_by_role("heading", level=1)).to_have_text("詳細設計書（ポータル）")

    page.reload()

    expect(page.get_by_role("heading", level=1)).to_have_text("詳細設計書（ポータル）")


@pytest.mark.req("FR-PRT-10")
def test_headings_list_jumps_to_the_section(page: Page) -> None:
    page.goto("/docs/DES-007")
    target = page.get_by_role("heading", name="11. パイプラインとテスト")
    expect(target).not_to_be_in_viewport()

    page.get_by_role("navigation", name="この文書の見出し").get_by_role(
        "link", name="11. パイプラインとテスト"
    ).click()

    expect(target).to_be_in_viewport()


@pytest.mark.req("FR-PRT-10")
def test_diagrams_are_drawn_and_can_be_enlarged(page: Page) -> None:
    page.goto("/docs/DES-007")
    figure = page.locator(".diagram").first
    expect(figure.locator("svg").first).to_be_visible()

    # 文字の幅を測りそこなうと、行が重なる。行の間隔が、文字の大きさより広いことを確かめる。
    gap, size = figure.locator("svg text:has(tspan + tspan)").first.evaluate(
        """text => {
            const [first, second] = text.querySelectorAll("tspan");
            return [second.getAttribute("y") - first.getAttribute("y"),
                    parseFloat(getComputedStyle(text).fontSize)];
        }"""
    )
    assert gap >= size

    figure.get_by_role("button", name="図を大きく表示").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.req("FR-PRT-10")
def test_search_finds_documents_by_their_text(page: Page) -> None:
    page.goto("/docs")
    box = page.get_by_role("searchbox", name="文書を探す")

    box.fill("インターネットへのフォールバック")
    hits = page.get_by_role("region", name="見つかった文書")
    expect(hits.get_by_role("link").first).to_contain_text("ADR-0006")
    hits.get_by_role("link").first.click()
    expect(page.get_by_role("heading", level=1)).to_contain_text("フォールバック")

    box.fill("どこにも書いていないことば")
    expect(page.get_by_text("見つかりませんでした")).to_be_visible()


QUIZ_BLOCK = re.compile(r"^```quiz\n(.*?)^```", re.DOTALL | re.MULTILINE)


RECORDING = re.compile(r"!\[([^\]]*)\]\(\.\./\.\./portal/public/media/([\w-]+)\.gif\)")


MEDIA = Path(__file__).resolve().parents[2] / "portal" / "public" / "media"


def _chapters(page: Page, language: str = "ja") -> list[dict[str, Any]]:
    """学習資料の章（ID の順）。"""
    response = page.request.get("/api/docs", headers={"Accept-Language": language})
    assert response.ok, response.text()
    chapters = [item for item in response.json() if item["kind"] == "learn"]
    assert chapters, "学習資料の章（docs/learn/）がありません"
    return chapters


def _first_chapter_with(page: Page, pattern: re.Pattern[str], keep: Any = bool) -> Any:
    """本文に `pattern` の合うところ（`keep` が選ぶもの）がある最初の章と、合ったところ。"""
    for chapter in _chapters(page):
        response = page.request.get(f"/api/docs/{chapter['id']}", headers={"Accept-Language": "ja"})
        for found in pattern.finditer(response.json()["markdown"]):
            if keep(found):
                return chapter, found
    pytest.fail(f"{pattern.pattern} に合うところのある章がありません")


def _plain(line: str) -> str:
    """問題の 1 行の、画面に出る形。行の頭の記号を除き、コードの ` を除く。"""
    return line[2:].strip().replace("`", "")


# --- 学習資料 ----------------------------------------------------------------


@pytest.mark.req("FR-PRT-36")
def test_administrator_opens_the_course_from_the_admin_page(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")
    chapters = _chapters(page)
    page.get_by_role("link", name="基盤管理者の学習資料").click()

    expect(page).to_have_url(re.compile("/learn$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤管理者の学習資料")
    menu = page.get_by_role("navigation", name="メニュー")
    expect(menu.get_by_role("link", name="学習", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    # 章は ID の順に、番号、題、ひとことの説明、時間、読み終えたかどうかを並べる。
    listed = page.get_by_role("region", name="章の一覧").get_by_role("listitem")
    expect(listed).to_have_count(len(chapters))
    first = listed.first
    expect(first).to_contain_text("第 1 章")
    expect(first.get_by_role("link")).to_have_text(chapters[0]["title"])
    expect(first).to_contain_text(chapters[0].get("summary", ""))
    if "minutes" in chapters[0]:
        expect(first).to_contain_text(f"約 {chapters[0]['minutes']} 分")
    expect(first).to_contain_text("未読")
    expect(page.get_by_text(f"{len(chapters)} 章のうち 0 章を読み終えました。")).to_be_visible()

    first.get_by_role("link").click()

    expect(page).to_have_url(re.compile(f"/learn/{chapters[0]['id']}$"))
    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    expect(page.get_by_role("article")).to_contain_text("第 1 章")
    side = page.get_by_role("navigation", name="章の一覧")
    expect(side.get_by_role("link")).to_have_count(len(chapters))
    expect(side.get_by_role("link").first).to_have_attribute("aria-current", "page")


@pytest.mark.req("FR-PRT-36")
def test_course_is_in_the_menu_of_administrators_and_opens_for_everyone(page: Page) -> None:
    """メニューに出すのは基盤管理者だけ。中身は公開のリポジトリの文書と同じなので、だれでも読める。"""
    page.goto("/")
    menu = page.get_by_role("navigation", name="メニュー")
    expect(menu.get_by_role("link", name="文書", exact=True)).to_be_visible()
    expect(menu.get_by_role("link", name="学習", exact=True)).to_have_count(0)

    page.goto("/learn")

    expect(page.get_by_role("heading", level=1)).to_have_text("基盤管理者の学習資料")


@pytest.mark.req("FR-PRT-36", "FR-PRT-10")
def test_documents_list_the_course_and_open_chapters_in_it(page: Page) -> None:
    page.goto("/docs")
    chapters = _chapters(page)
    course = page.get_by_role("region", name="学習資料", exact=True)
    expect(course.get_by_role("link")).to_have_count(len(chapters))

    course.get_by_role("link").first.click()

    expect(page).to_have_url(re.compile(f"/learn/{chapters[0]['id']}$"))
    # 文書の URL で開いても、学習の画面に移る。
    page.goto(f"/docs/{chapters[-1]['id']}")
    expect(page).to_have_url(re.compile(f"/learn/{chapters[-1]['id']}$"))
    expect(page.get_by_role("checkbox", name="この章を読み終えた")).to_be_visible()


@pytest.mark.req("FR-PRT-36")
def test_quiz_says_whether_the_answer_is_right_and_remembers_it(page: Page) -> None:
    page.goto("/learn")
    chapter, found = _first_chapter_with(page, QUIZ_BLOCK)
    lines = [line for line in found.group(1).splitlines() if line.strip()]
    question = _plain(lines[0])
    wrong = next(_plain(line) for line in lines if line.startswith("- "))
    right = next(_plain(line) for line in lines if line.startswith("+ "))
    page.goto(f"/learn/{chapter['id']}")

    quiz = page.locator("form").filter(has=page.get_by_role("group", name=question)).first
    result = quiz.locator("[aria-live=polite]")
    quiz.get_by_role("radio", name=wrong, exact=True).check()
    quiz.get_by_role("button", name="答えを確かめる").click()
    # 正しいかどうかは、色だけでなく文で出す。説明も出る。
    expect(result).to_contain_text("違います。")
    expect(result.locator(".quiz__explanation")).not_to_be_empty()

    # 選び直すと、前の結果は消える。キーボードだけでも、もう一度確かめられる。
    quiz.get_by_role("radio", name=right, exact=True).check()
    expect(result).to_be_empty()
    quiz.get_by_role("button", name="答えを確かめる").press("Enter")

    expect(result).to_contain_text("正解です。")
    # 正解したことは、このブラウザーに覚えておく。
    page.reload()
    again = page.locator("form").filter(has=page.get_by_role("group", name=question)).first
    expect(again).to_contain_text("前に正解しました")


@pytest.mark.req("FR-PRT-36")
@pytest.mark.browser_context_args(reduced_motion="reduce")
def test_recordings_hold_still_for_people_who_reduce_motion(page: Page) -> None:
    page.goto("/learn")
    # 撮ってある録画（静止画のあるもの）を使う章。
    chapter, found = _first_chapter_with(
        page, RECORDING, lambda found: (MEDIA / f"{found.group(2)}.png").is_file()
    )
    alt, name = found.group(1).replace("`", ""), found.group(2)
    page.goto(f"/learn/{chapter['id']}")

    figure = page.locator("figure").filter(has_text=alt).first
    picture = figure.locator("img")
    picture.scroll_into_view_if_needed()
    expect(picture).to_have_js_property("complete", True)
    assert picture.evaluate("image => image.naturalWidth") > 0
    assert picture.evaluate("image => image.currentSrc").endswith(f"/media/{name}.png")

    # 頼んだときだけ動かす。
    figure.get_by_role("button", name="動きを再生する").click()
    expect(picture).to_have_attribute("src", f"/media/{name}.gif")
    figure.get_by_role("button", name="動きを止める").click()
    expect(picture).to_have_attribute("src", f"/media/{name}.png")

    # 押すと、大きく表示する。
    figure.get_by_role("button", name="画面の録画を大きく表示").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.req("FR-PRT-36")
def test_marking_a_chapter_done_moves_the_course_on(page: Page) -> None:
    page.goto("/learn")
    chapters = _chapters(page)
    total = len(chapters)
    expect(page.get_by_text(f"{total} 章のうち 0 章を読み終えました。")).to_be_visible()
    page.get_by_role("link", name=f"最初の章から読む: 第 1 章 {chapters[0]['title']}").click()

    done = page.get_by_role("checkbox", name="この章を読み終えた")
    expect(done).not_to_be_checked()
    done.check()
    side = page.get_by_role("navigation", name="章の一覧")
    expect(side.get_by_role("link", name=re.compile("（読み終えた）"))).to_have_count(1)
    page.get_by_role("navigation", name="前後の章").get_by_role("link", name="章の一覧").click()

    expect(page.get_by_text(f"{total} 章のうち 1 章を読み終えました。")).to_be_visible()
    listed = page.get_by_role("region", name="章の一覧").get_by_role("listitem")
    expect(listed.first).to_contain_text("読み終えた")
    if total > 1:
        expect(listed.nth(1)).to_contain_text("未読")
        expect(
            page.get_by_role("link", name=f"続きを読む: 第 2 章 {chapters[1]['title']}")
        ).to_be_visible()
    else:
        expect(page.get_by_text("すべての章を読み終えました。")).to_be_visible()
    # 進み具合は章の ID ごとに覚えているので、言語を変えても同じ。
    page.get_by_label("表示する言語").select_option("en")
    expect(page.get_by_text(f"1 of {total} chapters done.")).to_be_visible()


@pytest.mark.req("FR-PRT-36")
@pytest.mark.browser_context_args(locale="en-US")
def test_course_follows_the_language_of_the_screen(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/learn")
    chapters = _chapters(page, "en")

    expect(page.get_by_role("heading", level=1)).to_have_text("Platform administrator course")
    menu = page.get_by_role("navigation", name="Menu")
    expect(menu.get_by_role("link", name="Course", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    listed = page.get_by_role("region", name="Chapters").get_by_role("listitem")
    expect(listed).to_have_count(len(chapters))
    expect(listed.first).to_contain_text("Chapter 1")
    expect(listed.first.get_by_role("link")).to_have_text(chapters[0]["title"])
    expect(page.get_by_text(f"0 of {len(chapters)} chapters done.")).to_be_visible()

    listed.first.get_by_role("link").click()

    # 英語版がないとき、訳が古いときは、文書の画面と同じ知らせを出す。
    notice = page.get_by_role("article").get_by_role("note")
    if chapters[0]["language"] == "ja":
        expect(notice).to_contain_text("This document has no English version yet.")
    elif chapters[0]["stale"]:
        expect(notice).to_contain_text("The Japanese original changed after this translation")
    else:
        expect(notice).to_have_count(0)
    expect(page.get_by_role("checkbox", name="Finished reading this chapter")).not_to_be_checked()
    assert page.locator("html").get_attribute("lang") == "en"


@pytest.mark.req("FR-PRT-36", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_course_without_scrolling_sideways(page: Page) -> None:
    page.goto("/learn")
    chapters = _chapters(page)
    expect(page.get_by_role("region", name="章の一覧").get_by_role("listitem")).to_have_count(
        len(chapters)
    )
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)

    page.goto(f"/learn/{chapters[0]['id']}")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    # 章の一覧は、本文の前にたたんである。開くと、ほかの章へ移れる。
    contents = page.get_by_role("navigation", name="章の一覧")
    expect(contents).to_be_hidden()
    page.locator("summary").filter(has_text="章の一覧").tap()
    expect(contents.get_by_role("link")).to_have_count(len(chapters))
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    # 読み終えた印は、指で押せる大きさ。
    done = page.get_by_role("checkbox", name="この章を読み終えた")
    box = page.locator("label").filter(has=done).bounding_box()
    assert box and box["height"] >= 40

    contents.get_by_role("link").last.tap()

    expect(page).to_have_url(re.compile(f"/learn/{chapters[-1]['id']}$"))
