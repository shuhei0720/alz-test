"""費用、セキュリティ、準拠、推奨事項。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import DATA_LAB, PHONE, SALES, assert_room_for_fingers, open_subscription

pytestmark = pytest.mark.req("NFR-TST-07")


@pytest.mark.req("FR-PRT-14", "FR-PRT-16")
def test_home_card_leads_to_the_numbers_of_a_subscription(page: Page) -> None:
    page.goto("/")
    sales = page.get_by_role("article", name="営業ポータル")
    expect(sales).to_contain_text(re.compile(r"スコア\s*62%"))
    expect(sales).to_contain_text(re.compile(r"非準拠\s*2 件"))

    sales.get_by_role("link", name="費用と準拠を見る").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("営業ポータル")
    summary = page.get_by_role("list", name="要約")
    expect(summary.get_by_role("link", name=re.compile("今月の費用"))).to_contain_text(
        "月末の見込み"
    )
    expect(summary.get_by_role("link", name=re.compile("セキュアスコア"))).to_contain_text("62%")
    # 札を押すと、その内容に替わる。
    summary.get_by_role("link", name=re.compile("ポリシーの非準拠")).click()
    expect(page.get_by_role("heading", name="ポリシーの非準拠（2 件）")).to_be_visible()
    contents = page.get_by_role("navigation", name="表示する内容")
    expect(contents.get_by_role("link", name="準拠")).to_have_attribute("aria-current", "page")


@pytest.mark.req("FR-PRT-14")
def test_costs_are_shown_by_day_and_broken_down(page: Page) -> None:
    open_subscription(page, SALES)
    costs = page.get_by_role("region", name=re.compile("の費用$"))
    expect(costs.get_by_text("ここまでの費用")).to_be_visible()
    expect(costs.get_by_text("前月の同じ日までは")).to_be_visible()
    expect(costs.get_by_text(re.compile("見込み .+ ／ 予算 ￥30,000"))).to_be_visible()
    expect(costs.get_by_text("費用は、まだ出ていません")).to_have_count(0)

    # 日ごとの推移は、グラフでも、表でも読める。
    expect(costs.get_by_role("img", name=re.compile("日ごとの費用"))).to_be_visible()
    costs.get_by_role("button", name="表で見る").click()
    expect(costs.get_by_role("rowheader", name=re.compile("月1日$"))).to_be_visible()

    # 内訳は、サービス、リソースグループ、リソース、タグで分けられる。
    expect(costs.get_by_role("rowheader", name="Azure App Service")).to_be_visible()
    costs.get_by_role("button", name="リソースグループ").click()
    expect(costs.get_by_role("rowheader", name="rg-sales-app")).to_be_visible()
    costs.get_by_role("button", name="リソース", exact=True).click()
    expect(costs.get_by_role("rowheader", name=re.compile("^app-sales"))).to_have_count(2)
    costs.get_by_role("button", name="タグ").click()
    expect(costs.get_by_label("タグの名前")).to_have_value("env")
    expect(costs.get_by_role("rowheader", name="prod")).to_be_visible()

    # 前月は、1 か月の全体。見込みは出ない。
    costs.get_by_role("button", name=re.compile("^前月")).click()
    expect(costs.get_by_text("1 か月の費用")).to_be_visible()
    expect(costs.get_by_text("月末の見込み")).to_have_count(0)
    expect(costs.get_by_role("button", name=re.compile("^前月"))).to_have_attribute(
        "aria-pressed", "true"
    )


@pytest.mark.req("FR-PRT-14")
def test_a_subscription_that_azure_does_not_count_yet_says_so(page: Page) -> None:
    """作ったばかりのサブスクリプションは、費用が 0 と出る。その理由を、画面が言う。"""

    def not_counted(route: Any) -> None:
        response = route.fetch()
        body = response.json()
        body["counted"] = False
        route.fulfill(response=response, json=body)

    page.route(f"**/api/subscriptions/{SALES}/costs*", not_counted)
    try:
        open_subscription(page, SALES)
        costs = page.get_by_role("region", name=re.compile("の費用$"))
        expect(costs.get_by_text("費用は、まだ出ていません")).to_be_visible()
        expect(costs.get_by_text(re.compile("出るまで 1〜2 日かかります"))).to_be_visible()
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-14", "FR-PRT-19")
def test_chart_is_read_with_the_keyboard(page: Page) -> None:
    open_subscription(page, SALES)
    chart = page.get_by_role("img", name=re.compile("日ごとの費用"))

    chart.focus()
    page.keyboard.press("ArrowRight")

    expect(chart.get_by_role("status")).to_contain_text(re.compile(r"￥[\d,]+\d+月1日"))


@pytest.mark.req("FR-PRT-15")
def test_allocation_shows_the_formula_and_each_share(page: Page, sign_in: Any) -> None:
    page.goto("/")
    page.get_by_role("navigation", name="メニュー").get_by_role("link", name="費用").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の費用と配賦")
    expect(page.get_by_text("負担額 ＝ 基盤の費用 ×")).to_be_visible()
    shares = page.get_by_role("table", name="払い出しごとの負担額")
    # 自分が見られるサブスクリプションの分だけ。
    expect(shares.get_by_role("rowheader")).to_have_text(["データ分析基盤", "営業ポータル"])
    expect(page.get_by_text("あなたのサブスクリプションの負担")).to_be_visible()
    expect(page.get_by_text("費用を読めていないサブスクリプションがあります")).to_have_count(0)
    # 基盤の費用の内訳。
    by_subscription = page.get_by_role("table", name="基盤の費用（サブスクリプションごと）")
    expect(by_subscription.get_by_role("rowheader", name="常設部分用")).to_be_visible()
    by_service = page.get_by_role("table", name="基盤の費用（サービスごと）")
    expect(by_service.get_by_role("rowheader", name="Log Analytics")).to_be_visible()
    shares.get_by_role("link", name="営業ポータル").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("営業ポータル")

    # 基盤管理者は、全体を見る。
    sign_in("tanaka")
    page.goto("/costs")
    expect(shares.get_by_role("rowheader")).to_have_count(3)
    expect(page.get_by_text("あなたのサブスクリプションの負担")).to_have_count(0)


@pytest.mark.req("FR-PRT-15")
def test_allocation_says_when_a_subscription_could_not_be_read(page: Page) -> None:
    """費用を読めていない払い出しがあっても、配賦は出す。0 として計算したことを、画面が言う。"""

    def unread(route: Any) -> None:
        response = route.fetch()
        body = response.json()
        body["unread"] = 1
        route.fulfill(response=response, json=body)

    page.route("**/api/costs?*", unread)
    try:
        page.goto("/costs")
        expect(page.get_by_text("費用を読めていないサブスクリプションがあります")).to_be_visible()
        expect(
            page.get_by_text(re.compile("1 件のサブスクリプションの費用を、まだ読めていません"))
        ).to_be_visible()
        expect(page.get_by_role("table", name="払い出しごとの負担額")).to_be_visible()
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-16")
def test_security_shows_the_score_and_how_to_raise_it(page: Page) -> None:
    open_subscription(page, SALES, "security")
    expect(page.get_by_role("heading", name="セキュアスコア")).to_be_visible()
    expect(page.get_by_text("31 ／ 50 点")).to_be_visible()
    controls = page.get_by_role("table", name="コントロールごとの得点")
    expect(controls.get_by_role("rowheader").first).to_have_text("アクセスと権限を管理する")

    # 名前、説明、対策の手順は、日本語。
    found = page.get_by_role("region", name=re.compile("満たしていない推奨事項（3 件）"))
    first = found.get_by_role("listitem").first
    expect(first).to_contain_text("重大度 高")
    first.get_by_text(
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    ).click()

    expect(first.get_by_role("heading", name="対策の手順")).to_be_visible()
    expect(first.get_by_text("ストレージ アカウントを開きます。")).to_be_visible()
    expect(first.get_by_role("link", name="stsalesdoc")).to_have_attribute(
        "href", re.compile(f"portal\\.azure\\.com/#@/resource/subscriptions/{SALES}/")
    )
    expect(first.get_by_role("link", name="Azure ポータルで、この推奨事項を開く")).to_be_visible()
    # 訳のないものは、英語のまま。
    expect(found.get_by_text("Diagnostic logs in App Service should be enabled")).to_be_visible()


@pytest.mark.req("FR-PRT-16", "FR-PRT-07", "FR-GOV-04")
def test_recommendation_leads_to_an_exemption_request_for_its_policy(
    page: Page, sign_in: Any
) -> None:
    open_subscription(page, SALES, "security")
    found = page.get_by_role("region", name=re.compile("満たしていない推奨事項"))
    expect(found).to_contain_text("v1 と v2 の両方にあるものは、まとめて除外します")
    first = found.get_by_role("listitem").first
    first.locator("summary").click()

    # 推奨事項のもとの MCSB のポリシーを、除外する行が入ったフォームへ。
    first.get_by_role("link", name="この推奨事項の適用除外を申請する").click()
    expect(page).to_have_url(
        re.compile(r"/requests/new/exemption\?landing_zone=sales-portal&mcsb=8c6a50c6-")
    )
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    expect(page.get_by_role("textbox", name="名前必須").last).to_have_value("mcsb-8c6a50c6")
    expect(page.get_by_role("textbox", name="MCSB のポリシー 1").last).to_have_value(
        re.compile("^8c6a50c6-")
    )

    # 読み取りだけの人には、申請への案内を出さない。
    open_subscription(page, DATA_LAB, "security")
    expect(page.get_by_text("まとめて除外します")).to_have_count(0)
    expect(page.get_by_role("link", name="この推奨事項の適用除外を申請する")).to_have_count(0)

    # ポリシーから出たものでない推奨事項は、申請では除外できない。
    sign_in("tanaka")
    open_subscription(page, DATA_LAB, "security")
    vulnerability = page.get_by_role("listitem").filter(has_text="脆弱性の検出結果")
    vulnerability.locator("summary").click()
    expect(vulnerability).to_contain_text("ポータルの申請では除外できません")


@pytest.mark.req("FR-PRT-16", "FR-PRT-07")
def test_compliance_names_what_an_exemption_request_needs(page: Page) -> None:
    open_subscription(page, SALES, "compliance")
    # MCSB のものは出さない（セキュリティのタブの推奨事項に出る）。
    noncompliant = page.get_by_role("region", name=re.compile("ポリシーの非準拠"))
    expect(noncompliant.get_by_role("heading", level=3)).to_have_count(2)
    expect(noncompliant.get_by_text("Microsoft Cloud Security Benchmark v2")).to_have_count(0)
    storage = page.get_by_role("region", name="Enforce recommended guardrails for Storage Account")
    expect(storage).to_contain_text("拒否")
    expect(storage).to_contain_text("landingzones/Enforce-GR-Storage0")
    storage.get_by_text(
        "ストレージ アカウントでは、パブリック ネットワーク アクセスを無効にする必要がある"
    ).click()
    expect(storage.get_by_text("Recommended guardrails must be enforced")).to_be_visible()
    expect(storage.get_by_text("Deny-Storage-Public")).to_be_visible()
    expect(storage.get_by_role("link", name="stsalesdoc")).to_be_visible()

    in_force = page.get_by_role("region", name="効いている適用除外（3 件）")
    expect(in_force.get_by_role("rowheader")).to_have_text(
        ["disks-without-customer-key", "gateway-subnet-without-nsg", "custom-roles"]
    )
    # MCSB のポリシーを除外したものは、ポリシーの名前で出す。
    expect(in_force.get_by_role("row").filter(has_text="custom-roles")).to_contain_text(
        "Microsoft Cloud Security Benchmark（v1・v2）: カスタム RBAC ロールの使用状況を監査する"
    )
    # 期限のないものは「なし」。
    forever = in_force.get_by_role("row").filter(has_text="gateway-subnet-without-nsg")
    expect(forever.get_by_role("cell").last).to_have_text("なし")

    storage.get_by_role("link", name="適用除外を申請する").click()
    expect(page).to_have_url(re.compile(r"/requests/new/exemption\?landing_zone=sales-portal$"))

    # 読み取りだけの人には、申請への案内を出さない。
    open_subscription(page, DATA_LAB, "compliance")
    expect(page.get_by_text("landingzones/Enforce-Encrypt-CMK0")).to_be_visible()
    expect(page.get_by_role("link", name="適用除外を申請する")).to_have_count(0)


@pytest.mark.req("FR-PRT-16")
def test_advisor_lists_suggestions_by_impact(page: Page) -> None:
    open_subscription(page, DATA_LAB, "advisor")
    found = page.get_by_role("region", name="Azure Advisor の推奨事項（2 件）")
    first = found.get_by_role("listitem").first
    expect(first).to_contain_text("影響 高")
    expect(first).to_contain_text("費用")

    first.get_by_text("Right-size or shutdown underutilized virtual machines").first.click()

    expect(first.get_by_role("heading", name="対策")).to_be_visible()
    expect(first.get_by_role("link", name="vm-batch-02")).to_be_visible()


@pytest.mark.req("FR-PRT-18")
def test_subscription_of_someone_else_is_not_shown(page: Page, sign_in: Any) -> None:
    sign_in("suzuki")
    page.goto(f"/subscriptions/{SALES}")

    expect(page.get_by_text("サブスクリプションが見つかりません")).to_be_visible()
    expect(page.get_by_role("list", name="要約")).to_have_count(0)


@pytest.mark.req("FR-PRT-11")
def test_costs_and_findings_wait_for_the_platform(page: Page, platform_state: Any) -> None:
    platform_state("none")

    page.goto("/")
    expect(page.get_by_role("article", name="営業ポータル")).to_be_visible()
    expect(page.get_by_role("link", name="費用と準拠を見る")).to_have_count(0)
    page.goto(f"/subscriptions/{SALES}")
    expect(
        page.get_by_text("費用、セキュリティ、準拠の表示は、基盤がある間だけ使えます。")
    ).to_be_visible()
    expect(page.get_by_role("navigation", name="表示する内容")).to_have_count(0)
    page.goto("/costs")
    expect(page.get_by_text("費用の表示は、基盤がある間だけ使えます。")).to_be_visible()


@pytest.mark.req("FR-PRT-19", "FR-PRT-16")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_findings_without_scrolling_sideways(page: Page) -> None:
    open_subscription(page, SALES, "security")
    # 表は、行を 1 枚の札にする。
    assert page.get_by_role("table", name="コントロールごとの得点").locator("thead").is_hidden()

    for tab in ("security", "compliance", "advisor"):
        open_subscription(page, SALES, tab)
        for item in page.locator("details.finding > summary").all():
            item.tap()
        assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
        assert_room_for_fingers(page)
