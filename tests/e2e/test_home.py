"""ホームと、お知らせ・定期通知。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import (
    REQUEST_MARK,
    SALES,
    cards,
    days_left,
    exemption_ledger,
    open_subscription,
)

pytestmark = pytest.mark.req("NFR-TST-07")

# --- ホーム ------------------------------------------------------------------


@pytest.mark.req("FR-PRT-18")
def test_user_sees_own_subscriptions_with_roles(page: Page) -> None:
    page.goto("/")

    expect(page.get_by_role("heading", level=1)).to_have_text("佐藤 花子 さん、こんにちは")
    expect(cards(page)).to_have_count(2)
    sales = page.get_by_role("article", name="営業ポータル")
    expect(sales).to_contain_text("所有者")
    expect(sales).to_contain_text(SALES)
    expect(page.get_by_role("article", name="データ分析基盤")).to_contain_text("閲覧者")
    expect(sales.get_by_role("link", name="Azure ポータルで開く")).to_have_attribute(
        "href", re.compile(f"portal\\.azure\\.com/.*/subscriptions/{SALES}/overview")
    )


@pytest.mark.req("FR-PRT-18")
def test_switching_the_person_switches_what_is_shown(page: Page) -> None:
    page.goto("/")

    page.get_by_label("役", exact=True).select_option("suzuki")

    expect(page.get_by_role("heading", level=1)).to_have_text("鈴木 一郎 さん、こんにちは")
    expect(cards(page)).to_have_count(1)
    # リソースグループにだけロールを持つ営業ポータルは、出ない。
    expect(page.get_by_role("article", name="採用サイト")).to_contain_text("共同作成者")


def test_person_without_subscriptions_is_told_why(page: Page, sign_in: Any) -> None:
    sign_in("yamada")
    page.goto("/")

    expect(page.get_by_text("表示できるサブスクリプションがありません")).to_be_visible()
    expect(cards(page)).to_have_count(0)


@pytest.mark.req("FR-PRT-18")
def test_admin_sees_every_subscription(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/")

    expect(page.get_by_role("heading", name="すべてのサブスクリプション")).to_be_visible()
    expect(cards(page)).to_have_count(6)
    expect(page.get_by_role("article", name="管理用")).to_contain_text("基盤管理者として表示")
    expect(page.get_by_text("基盤管理者", exact=True)).to_be_visible()


@pytest.mark.req("FR-PRT-11")
def test_portal_works_without_the_platform(page: Page, platform_state: Any) -> None:
    page.goto("/")
    expect(page.get_by_text("基盤はデプロイされていません")).to_have_count(0)

    page.get_by_label("基盤", exact=True).select_option("none")

    expect(page.get_by_text("基盤はデプロイされていません")).to_be_visible()
    expect(page.get_by_text("いまは申請を受け付けていません")).to_be_visible()
    # サブスクリプションと文書は、基盤がなくても見られる。
    expect(cards(page)).to_have_count(2)
    page.get_by_role("link", name="文書", exact=True).click()
    page.get_by_role("link", name="ポータルの使い方").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("ポータルの使い方")


# --- 定期通知 ----------------------------------------------------------------


@pytest.mark.req("FR-PRT-17")
def test_home_notices_list_high_risks_with_new_ones_marked(page: Page) -> None:
    page.goto("/")
    notices = page.get_by_role("region", name="お知らせ")
    expect(notices).to_contain_text("に確かめたもの")

    # 新しい項目の多いものから。前回のお知らせになかった項目に、印が付く。
    groups = notices.get_by_role("region")
    expect(groups).to_have_count(2)
    expect(groups.first).to_have_accessible_name("データ分析基盤")
    expect(groups.first).to_contain_text("新しいもの 2 件")
    sales = notices.get_by_role("region", name="営業ポータル")
    expect(sales).to_contain_text("新しいもの 1 件")
    shared_key = sales.get_by_role("listitem").filter(has_text="共有キーによるアクセス")
    expect(shared_key).to_contain_text("セキュリティ・リソース 1 件")
    expect(shared_key.get_by_text("新", exact=True)).to_have_count(0)
    guardrail = sales.get_by_role("listitem").filter(has_text="guardrails for Storage")
    expect(guardrail.get_by_text("新", exact=True)).to_be_visible()

    # 項目から、対策の手順のあるタブへ。
    guardrail.get_by_role("link").click()
    expect(page).to_have_url(re.compile(f"/subscriptions/{SALES}\\?tab=compliance$"))
    expect(page.get_by_role("heading", name="ポリシーの非準拠（2 件）")).to_be_visible()


@pytest.mark.req("FR-PRT-17", "FR-PRT-32")
def test_home_notices_tell_an_exemption_near_its_end(page: Page, sign_in: Any) -> None:
    sign_in("suzuki")
    page.goto("/")
    recruit = page.get_by_role("region", name="お知らせ").get_by_role("region", name="採用サイト")
    exemption = recruit.get_by_role("listitem").filter(has_text="campaign-site-without-cmk")
    expect(exemption).to_contain_text(
        re.compile(rf"適用除外・期限 \d{{4}}-\d{{2}}-\d{{2}}（{days_left(20).pattern}）")
    )

    # 項目から、期限の分かる適用除外の台帳へ。
    exemption.get_by_role("link").click()
    expect(page).to_have_url(re.compile(r"/ledger/exemptions$"))
    row = exemption_ledger(page).get_by_role("row").filter(has_text="campaign-site-without-cmk")
    expect(row).to_contain_text(days_left(20))


def test_broken_page_keeps_the_frame_and_tells_what_to_do(
    page: Page, sign_in: Any, browser_errors: list[str]
) -> None:
    """画面の表示で例外が出ても、真っ白にしない。枠を残し、ほかの画面へ移れる。"""
    sign_in("tanaka")
    # ポータルが知らない形の答え。画面の部品が、例外を出す。
    page.route(
        "**/api/platform/pipeline",
        lambda route: route.fulfill(json={"runs": None, "shown": None, "broken": None}),
    )
    try:
        page.goto("/admin")
        told = page.get_by_role("main").get_by_role("alert")
        expect(told).to_contain_text("この画面を表示できませんでした")
        expect(told.get_by_role("link", name="ひな形のリポジトリの Issue")).to_be_visible()
        expect(told.get_by_role("button", name="読み込み直す")).to_be_visible()
        assert browser_errors
        browser_errors.clear()

        # 枠は残っている。ほかの画面へ移ると、元に戻る。
        page.get_by_role("navigation").first.get_by_role("link", name="ホーム").click()
        expect(told).to_be_hidden()
        expect(page.get_by_role("main").get_by_role("heading", level=1)).to_be_visible()
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-11")
def test_portal_opens_while_azure_cannot_be_read(page: Page, sign_in: Any) -> None:
    """Azure が読めない間も、枠は開いて、何が起きているかを知らせる。読めるようになると、消える。"""
    sign_in("tanaka")
    unreadable = True

    def session(route: Any) -> None:
        response = route.fetch()
        body = response.json()
        body["platform"]["azure_readable"] = not unreadable
        route.fulfill(response=response, json=body)

    page.route("**/api/session", session)
    try:
        page.clock.install()
        page.goto("/admin")
        told = (
            page.get_by_role("main").locator(".callout").filter(has_text="Azure から読み取れません")
        )
        expect(told).to_contain_text("文書、申請の一覧、基盤のデプロイの進み具合は、見られます")
        # 枠も、Azure を読まない画面も、使える。
        expect(page.get_by_role("button", name="基盤をデプロイする")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390

        unreadable = False
        page.clock.fast_forward("00:31")
        expect(told).to_be_hidden()
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-17", "FR-PRT-11")
def test_notices_wait_for_the_platform(page: Page, platform_state: Any) -> None:
    platform_state("none")
    page.goto("/")

    expect(page.get_by_text("基盤はデプロイされていません")).to_be_visible()
    expect(page.get_by_role("region", name="お知らせ")).to_have_count(0)


@pytest.mark.req("FR-PRT-17", "FR-PRT-16")
def test_security_shows_how_the_score_has_moved(page: Page) -> None:
    open_subscription(page, SALES, "security")
    trend = page.get_by_role("figure").filter(has_text="セキュアスコアの推移（%）")
    expect(trend.get_by_role("img", name=re.compile("セキュアスコアの推移"))).to_be_visible()
    # 値は、文でも読める。
    expect(trend).to_contain_text(
        re.compile(r"の \d+% から、.+の 62% へ、\d+ ポイント上がりました")
    )

    trend.get_by_role("button", name="表で見る").click()

    rows = trend.get_by_role("table").get_by_role("row")
    expect(rows).to_have_count(10)
    expect(rows.last).to_contain_text("62%")


@pytest.mark.req("FR-PRT-17")
def test_administrator_runs_the_notices_now_and_sends_a_test_mail(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")
    section = page.get_by_role("region", name="定期通知")
    expect(section).to_contain_text("毎週月曜の朝 8 時すぎ（日本時間）")
    expect(section).to_contain_text("landingzones/Enforce-GR-Storage0")
    expect(section).to_contain_text("差出人 DoNotReply@demo.azurecomm.net")
    runs = section.get_by_role("table")
    expect(runs.get_by_role("row").nth(1)).to_contain_text("定期")
    expect(runs.get_by_role("row").nth(1)).to_contain_text("6 個のうち 3 個に、合わせて 6 件")

    section.get_by_role("button", name="いますぐ実行する").click()
    dialog = page.get_by_role("dialog", name="定期通知を、いますぐ実行しますか")
    expect(dialog).to_contain_text("メールも届きます")
    dialog.get_by_role("button", name="実行する").click()

    expect(dialog).to_have_count(0)
    newest = runs.get_by_role("row").nth(1)
    expect(newest).to_contain_text("手動（田中 恵）")
    expect(newest).to_contain_text("完了")
    expect(newest).to_contain_text("メール 2 通")

    mail = section.get_by_role("form", name="試しのメール")
    mail.get_by_role("textbox", name="宛先").fill("ops@example.com")
    mail.get_by_role("button", name="送る").click()
    expect(mail.get_by_role("status")).to_contain_text("送りました")


@pytest.mark.req("FR-PRT-17")
def test_failed_notice_run_tells_what_to_do(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")

    def failed(route: Any) -> None:
        answer = route.fetch()
        body = answer.json()
        body["runs"][0].update(state="failed", error="TimeoutError")
        route.fulfill(response=answer, json=body)

    page.route("**/api/platform/notifications", failed)
    try:
        page.goto("/admin")
        newest = page.get_by_role("region", name="定期通知").get_by_role("row").nth(1)
        expect(newest).to_contain_text("失敗")
        expect(newest).to_contain_text("途中で失敗しました（TimeoutError）")
        expect(newest).to_contain_text("「いますぐ実行する」で、もう一度試せます")
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-17")
def test_notification_settings_are_not_shown_to_users(page: Page) -> None:
    found = page.request.get("/api/platform/notifications")
    assert found.status == 403
    run = page.request.post("/api/platform/notifications/run", data={}, headers=REQUEST_MARK)
    assert run.status == 403
