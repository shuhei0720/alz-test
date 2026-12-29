"""台帳。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import PHONE, SALES, assert_room_for_fingers, days_left, exemption_ledger

pytestmark = pytest.mark.req("NFR-TST-07")


def _ledger(page: Page) -> Any:
    return page.get_by_role("table", name="サブスクリプションの台帳")


# --- 台帳 --------------------------------------------------------------------


@pytest.mark.req("FR-PRT-30")
def test_administrator_finds_a_subscription_in_the_ledger(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/")
    page.get_by_role("navigation", name="メニュー").get_by_role("link", name="台帳").click()

    ledger = _ledger(page)
    for name in ("営業ポータル", "データ分析基盤", "採用サイト", "管理用"):
        expect(ledger.get_by_role("button", name=name, exact=True)).to_be_visible()
    # 探す。名前、ID、責任者、チームで当たる。
    page.get_by_role("searchbox", name="台帳の中を探す").fill("suzuki@")
    expect(ledger.get_by_role("button", name="採用サイト", exact=True)).to_be_visible()
    expect(ledger.get_by_role("button", name="営業ポータル", exact=True)).to_have_count(0)
    page.get_by_role("searchbox", name="台帳の中を探す").fill("")
    page.get_by_label("区分").select_option(label="基盤用")
    expect(ledger.get_by_role("button", name="営業ポータル", exact=True)).to_have_count(0)
    expect(ledger.get_by_role("button", name="管理用", exact=True)).to_be_visible()
    page.get_by_label("区分").select_option(label="すべて")

    # 行を開くと、定義の中身が出る。
    row = ledger.get_by_role("button", name="営業ポータル", exact=True)
    row.click()
    expect(row).to_have_attribute("aria-expanded", "true")
    expect(ledger.get_by_role("link", name="チーム sales-portal")).to_be_visible()
    expect(ledger.get_by_text("Standard_D2s_v5 × 2（1 年）")).to_be_visible()
    expect(ledger.get_by_text("gateway-subnet-without-nsg（期限なし）")).to_be_visible()
    ledger.get_by_role("link", name="サブスクリプションの画面").click()
    expect(page).to_have_url(re.compile(f"/subscriptions/{SALES}$"))


@pytest.mark.req("FR-PRT-30", "FR-PRT-18")
def test_person_sees_only_their_subscriptions_in_the_ledger(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger")

    ledger = _ledger(page)
    expect(ledger.get_by_role("button", name="営業ポータル", exact=True)).to_be_visible()
    expect(ledger.get_by_role("button", name="データ分析基盤", exact=True)).to_be_visible()
    expect(ledger.get_by_role("button", name="採用サイト", exact=True)).to_have_count(0)
    expect(ledger.get_by_role("button", name="管理用", exact=True)).to_have_count(0)
    expect(page.get_by_text("2 件を表示しています（全部で 2 件）。")).to_be_visible()


@pytest.mark.req("FR-PRT-02", "FR-PRT-30")
def test_person_changes_the_owner_from_the_ledger(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger")
    _ledger(page).get_by_role("button", name="営業ポータル", exact=True).click()

    # 項目ごとに、それを変える申請へ進める。台帳は、直接は書き換えない。
    page.get_by_role("link", name="責任者を変える").click()
    expect(page).to_have_url(re.compile(r"/requests/new/details\?landing_zone=sales-portal$"))
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    expect(page.get_by_label("表示名")).to_have_value("営業ポータル")
    expect(page.get_by_label("月の予算")).to_have_count(0)
    page.get_by_label("責任者").fill("suzuki@example.com")
    page.get_by_label("申請の理由").fill("担当を引き継いだので、責任者を変えたい。")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "表示名と責任者の変更（営業ポータル）"
    )
    expect(page.get_by_role("main")).to_contain_text("suzuki@example.com")


@pytest.mark.req("FR-PRT-30")
def test_ledger_is_saved_as_csv(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")
    page.get_by_label("払い出し先").select_option(label="社内向け")
    expect(page.get_by_text("2 件を表示しています")).to_be_visible()

    with page.expect_download() as download:
        page.get_by_role("button", name="CSV で保存").click()

    text = Path(download.value.path()).read_text(encoding="utf-8")
    # 表計算ソフトが日本語を読めるよう、BOM で始める。表示している行だけを書く。
    assert text.startswith("\ufeff表示名,払い出しの名前,サブスクリプション ID")
    lines = text.splitlines()
    assert len(lines) == 3
    assert any(line.startswith("営業ポータル,sales-portal,") for line in lines)
    assert not any(line.startswith("採用サイト") for line in lines)


@pytest.mark.req("FR-PRT-30", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_ledger_as_cards(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")

    ledger = _ledger(page)
    expect(ledger).to_be_visible()
    assert ledger.locator("thead").is_hidden()
    ledger.get_by_role("button", name="営業ポータル", exact=True).tap()
    expect(ledger.get_by_role("link", name="チーム sales-portal")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


SALES_ZONE = "sales-portal.internal"


AKS_ZONE = "3f9a1c2e.privatelink.japaneast.azmk8s.io"


POSTGRES_ZONE = "lab-db.private.postgres.database.azure.com"


def _zones(page: Page) -> Any:
    return page.get_by_role("table", name="Private DNS ゾーンの台帳")


# --- 台帳: Private DNS ゾーン ----------------------------------


@pytest.mark.req("FR-PRT-31")
def test_administrator_reads_every_private_dns_zone(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")
    page.get_by_role("navigation", name="台帳の種類").get_by_role("link", name="DNS ゾーン").click()
    expect(page).to_have_url(re.compile(r"/ledger/dns$"))

    zones = _zones(page)
    for name in (SALES_ZONE, AKS_ZONE, POSTGRES_ZONE, "privatelink.blob.core.windows.net"):
        expect(zones.get_by_role("button", name=name, exact=True)).to_be_visible()
    # サービスが作ったゾーンのうち、ハブへのリンクが足りないもの。
    aks = zones.get_by_role("row").filter(has=page.get_by_role("button", name=AKS_ZONE))
    expect(aks).to_contain_text("サービスが作ったもの")
    expect(aks).to_contain_text("足りない: japanwest")

    # 区分で絞る。
    page.get_by_role("combobox", name="区分").select_option(label="申請で作ったもの")
    expect(zones.get_by_role("button", name=AKS_ZONE)).to_have_count(0)
    row = zones.get_by_role("button", name=SALES_ZONE, exact=True)
    row.click()
    expect(row).to_have_attribute("aria-expanded", "true")
    expect(zones.get_by_text("4 件（SOA を除く）")).to_be_visible()
    expect(zones.get_by_text("vnet-alz-hub-jpw（japanwest のハブ）")).to_be_visible()
    expect(zones.get_by_text("vnet-sales-portal-jpe", exact=True)).to_be_visible()


@pytest.mark.req("FR-PRT-31", "FR-PRT-18")
def test_person_sees_the_shared_zones_and_their_own(page: Page, sign_in: Any) -> None:
    sign_in("suzuki")
    page.goto("/ledger/dns")

    zones = _zones(page)
    expect(zones.get_by_role("button", name=AKS_ZONE)).to_be_visible()
    expect(zones.get_by_role("button", name=SALES_ZONE)).to_have_count(0)
    # 共有のゾーンは見える。ほかの払い出しの VNet は、名前を出さずに数だけ。
    zones.get_by_role("button", name="privatelink.blob.core.windows.net").click()
    expect(zones.get_by_text("ほかの払い出しの VNet 2 件")).to_be_visible()
    expect(zones.get_by_text("vnet-sales-portal-jpe")).to_have_count(0)


@pytest.mark.req("FR-PRT-31", "FR-NET-17", "FR-PRT-02")
def test_person_requests_a_private_dns_zone_from_the_ledger(
    page: Page, sign_in: Any, platform_state: Any, browser_errors: list[str]
) -> None:
    platform_state("deployed")
    sign_in("sato")
    page.goto("/ledger/dns")
    zones = _zones(page)
    zones.get_by_role("button", name=SALES_ZONE, exact=True).click()
    zones.get_by_role("link", name="この払い出しにゾーンを足す").click()

    expect(page).to_have_url(re.compile(r"/requests/new/dns\?landing_zone=sales-portal$"))
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    now = page.get_by_role("region", name="いまあるゾーン")
    expect(now).to_contain_text(SALES_ZONE)

    # ほかの払い出しのゾーンと重なる名前は、出せない。
    page.get_by_role("button", name="作るゾーンを足す").click()
    page.get_by_label("作るゾーン 1", exact=True).fill(f"api.{SALES_ZONE}")
    page.get_by_label("申請の理由").fill("注文の API を、社内の名前で呼べるようにしたい。")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("alert")).to_contain_text(f"ゾーン {SALES_ZONE} と重なります")
    assert any("422" in error for error in browser_errors)
    browser_errors.clear()

    page.get_by_label("作るゾーン 1", exact=True).fill("orders.internal")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Private DNS ゾーンの作成（営業ポータル）"
    )
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes).to_contain_text("orders.internal")


@pytest.mark.req("FR-PRT-31", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_dns_ledger_as_cards(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger/dns")

    zones = _zones(page)
    expect(zones).to_be_visible()
    assert zones.locator("thead").is_hidden()
    zones.get_by_role("button", name=SALES_ZONE, exact=True).tap()
    expect(zones.get_by_role("link", name="Azure ポータルで開く")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


def _firewall(page: Page) -> Any:
    return page.get_by_role("table", name="ファイアウォールのルールの台帳")


# --- 台帳: ファイアウォールのルール ----------------------------------------


@pytest.mark.req("FR-PRT-34")
def test_administrator_reads_every_firewall_rule(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")
    tabs = page.get_by_role("navigation", name="台帳の種類")
    tabs.get_by_role("link", name="ファイアウォール").click()
    expect(page).to_have_url(re.compile(r"/ledger/firewall$"))

    # free には、ファイアウォールがない。ルールは定義に残り、効いていない。
    expect(page.get_by_text("この基盤には、いま Azure Firewall がありません")).to_be_visible()
    expect(page.get_by_role("link", name="共通ルールを変える")).to_be_visible()
    expect(page.get_by_text("japaneast 1 件、japanwest 0 件")).to_be_visible()
    rules = _firewall(page)
    for name in ("windows-update", "time", "payment-api", "partner-sftp"):
        expect(rules.get_by_role("button", name=name, exact=True)).to_be_visible()
    sftp = rules.get_by_role("row").filter(has=page.get_by_role("button", name="partner-sftp"))
    expect(sftp).to_contain_text("営業ポータル")
    expect(sftp).to_contain_text("効いていない")

    # 区分で絞る。
    page.get_by_role("combobox", name="区分").select_option(label="払い出しのルール")
    expect(rules.get_by_role("button", name="windows-update")).to_have_count(0)
    row = rules.get_by_role("button", name="partner-sftp", exact=True)
    row.click()
    expect(row).to_have_attribute("aria-expanded", "true")
    details = rules.get_by_role("definition")
    expect(details.filter(has_text="TCP / 22")).to_be_visible()
    expect(details.filter(has_text="203.0.113.10")).to_be_visible()


@pytest.mark.req("FR-PRT-34", "FR-NET-18", "FR-PRT-02")
def test_person_requests_a_firewall_rule_from_the_ledger(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("sato")
    page.goto("/ledger/firewall")
    rules = _firewall(page)
    # 共通ルールは見られるが、変えられない。
    expect(page.get_by_role("link", name="共通ルールを変える")).to_have_count(0)
    rules.get_by_role("button", name="windows-update", exact=True).click()
    expect(rules.get_by_role("link", name="共通ルールを変える")).to_have_count(0)
    page.get_by_role("link", name="営業ポータル のルールを申請する").click()

    expect(page).to_have_url(re.compile(r"/requests/new/firewall\?landing_zone=sales-portal$"))
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    common = page.get_by_role("region", name="共通ルールで、もう通っている通信")
    expect(common).to_contain_text("windows-update")

    # いまあるルールの後ろに、1 つ足す。
    page.get_by_role("button", name="ファイアウォールのルール（穴あけ）を足す").click()
    added = page.locator("li.form__item").filter(
        has=page.get_by_text("ファイアウォールのルール（穴あけ） 3", exact=True)
    )
    added.get_by_label(re.compile(r"^名前")).fill("partner-api")
    added.get_by_label(re.compile(r"^目的")).fill("取引先の在庫の API を呼ぶ")
    added.get_by_label(re.compile(r"^種類")).select_option("application")
    added.get_by_role("button", name="宛先の名前を足す").click()
    added.get_by_label("宛先の名前 1", exact=True).fill("api.partner.example.com")
    page.get_by_label("申請の理由").fill("取引先の在庫を、画面に出したい。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text(
        "ファイアウォールの穴あけ（営業ポータル）"
    )
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes).to_contain_text("partner-api")


@pytest.mark.req("FR-PRT-34", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_firewall_ledger_as_cards(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger/firewall")

    rules = _firewall(page)
    expect(rules).to_be_visible()
    assert rules.locator("thead").is_hidden()
    rules.get_by_role("button", name="payment-api", exact=True).tap()
    expect(rules.get_by_role("link", name="この払い出しのルールを変える")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


# --- 台帳: 適用除外 --------------------------------------------------------


@pytest.mark.req("FR-PRT-32")
def test_administrator_reads_every_exemption(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")
    page.get_by_role("navigation", name="台帳の種類").get_by_role("link", name="適用除外").click()
    expect(page).to_have_url(re.compile(r"/ledger/exemptions$"))

    table = exemption_ledger(page)
    disks = table.get_by_role("row").filter(has_text="disks-without-customer-key")
    expect(disks).to_contain_text("営業ポータル")
    expect(disks).to_contain_text("landingzones/Enforce-Encrypt-CMK0")
    expect(disks).to_contain_text("有効")
    expect(disks).to_contain_text(days_left(180))
    # 基盤全体のもの（MCSB）も、同じ表に出る。
    expect(table.get_by_role("button", name="alz-overlap", exact=True)).to_be_visible()

    page.get_by_role("combobox", name="範囲").select_option(label="基盤全体のもの")
    expect(table.get_by_role("button", name="disks-without-customer-key")).to_have_count(0)
    overlap = table.get_by_role("button", name="alz-overlap", exact=True)
    overlap.click()
    expect(overlap).to_have_attribute("aria-expanded", "true")
    expect(table.get_by_text("ALZ の割り当てと重なるもの")).to_be_visible()
    # 基盤全体のものは、利用者の申請では変えない。
    expect(table.get_by_role("link", name="変える・外す・期限を延ばす")).to_have_count(0)


@pytest.mark.req("FR-PRT-32", "FR-PRT-18")
def test_person_changes_an_exemption_from_the_ledger(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger/exemptions")
    table = exemption_ledger(page)
    table.get_by_role("button", name="gateway-subnet-without-nsg").click()
    expect(table.get_by_text("rg-sales-network")).to_be_visible()

    table.get_by_role("link", name="変える・外す・期限を延ばす").click()
    expect(page).to_have_url(re.compile(r"/requests/new/exemption\?landing_zone=sales-portal$"))
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")

    # 営業ポータルに権限のない人には、営業ポータルの適用除外は出ない。
    sign_in("suzuki")
    page.goto("/ledger/exemptions")
    expect(
        exemption_ledger(page).get_by_role("button", name="alz-overlap", exact=True)
    ).to_be_visible()
    expect(
        exemption_ledger(page).get_by_role("button", name="disks-without-customer-key")
    ).to_have_count(0)


@pytest.mark.req("FR-PRT-32", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_exemption_ledger_as_cards(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger/exemptions")

    table = exemption_ledger(page)
    expect(table).to_be_visible()
    assert table.locator("thead").is_hidden()
    table.get_by_role("button", name="disks-without-customer-key").tap()
    expect(table.get_by_role("link", name="変える・外す・期限を延ばす")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


def _access(page: Page) -> Any:
    return page.get_by_role("table", name="権限の台帳")


# --- 台帳: 権限 ------------------------------------------------------------


@pytest.mark.req("FR-PRT-33")
def test_administrator_finds_access_granted_outside_the_code(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger")
    page.get_by_role("navigation", name="台帳の種類").get_by_role("link", name="権限").click()
    expect(page).to_have_url(re.compile(r"/ledger/access$"))

    table = _access(page)
    team = table.get_by_role("row").filter(has_text="チーム sales-portal").first
    expect(team).to_contain_text("払い出しの定義")
    # IaC の外で付けたものと、相手が消えたものを、数で知らせる。
    tiles = page.get_by_role("list", name="気にするものの数")
    expect(tiles).to_contain_text("IaC の外")
    expect(tiles).to_contain_text("相手がいない")

    page.get_by_role("combobox", name="付けたもの").select_option(label="IaC の外")
    takahashi = table.get_by_role("button", name="高橋 健")
    takahashi.click()
    expect(takahashi).to_have_attribute("aria-expanded", "true")
    expect(table.get_by_text("takahashi@example.com")).to_be_visible()
    expect(table.get_by_text("IaC の外で付けたものです", exact=False)).to_be_visible()
    # 基盤の管理グループのものも、基盤管理者には出る。
    expect(table.get_by_role("button", name="田中 恵")).to_be_visible()
    expect(table.get_by_text("管理グループ alz", exact=True)).to_be_visible()

    page.get_by_role("combobox", name="付けたもの").select_option(label="すべて")
    page.get_by_role("combobox", name="状態").select_option(label="相手がいない")
    expect(table.get_by_role("row").filter(has_text="採用サイト")).to_contain_text("相手がいない")


@pytest.mark.req("FR-PRT-33", "FR-IAM-08")
def test_access_ledger_names_the_team_application_of_the_definition(
    page: Page, sign_in: Any
) -> None:
    sign_in("sato")
    page.goto("/ledger/access")
    table = _access(page)

    row = table.get_by_role("row").filter(has_text="アプリ sales-portal/web").first
    expect(row).to_contain_text("払い出しの定義")
    row.get_by_role("button", name="アプリ sales-portal/web").click()
    expect(table.get_by_text("アプリ sales-portal/webに共同作成者").first).to_be_visible()
    table.get_by_role("link", name="チームの画面").first.click()
    expect(page).to_have_url(re.compile(r"/teams/sales-portal$"))


@pytest.mark.req("FR-PRT-33", "FR-PRT-18")
def test_person_changes_access_from_the_ledger(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/ledger/access")
    table = _access(page)
    # 利用者には、基盤の管理グループのものは出ない。
    expect(page.get_by_text("管理グループから受け継ぐ権限", exact=False)).to_be_visible()
    expect(table.get_by_text("管理グループ alz", exact=True)).to_have_count(0)
    expect(table.get_by_role("button", name="田中 恵")).to_have_count(0)
    # カスタムの Private DNS ゾーンのレコードの権限も、使う人から付く。
    expect(table.get_by_text("Private DNS ゾーン sales-portal.internal").first).to_be_visible()

    owner = table.get_by_role("row").filter(has_text="営業ポータル").filter(has_text="Owner")
    owner.get_by_role("button", name="佐藤 花子").click()
    entry = "オブジェクト ID 11111111-1111-4111-8111-111111111111に所有者"
    expect(table.get_by_text(entry).first).to_be_visible()
    table.get_by_role("link", name="使う人を変える").first.click()
    expect(page).to_have_url(re.compile(r"/requests/new/access\?landing_zone=sales-portal$"))
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")

    # 採用サイトに権限のない人には、採用サイトの権限は出ない。
    page.goto("/ledger/access")
    expect(_access(page)).to_be_visible()
    expect(_access(page).get_by_text("採用サイト")).to_have_count(0)


@pytest.mark.req("FR-PRT-33", "FR-PRT-19")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_access_ledger_as_cards(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/ledger/access")

    table = _access(page)
    expect(table).to_be_visible()
    assert table.locator("thead").is_hidden()
    table.get_by_role("button", name="id-alz-cicd-vending").first.tap()
    expect(table.get_by_text("ID の元のリソース")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)
