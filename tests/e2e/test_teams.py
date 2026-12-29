"""チーム。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import PHONE, REQUEST_MARK, assert_room_for_fingers, cards

pytestmark = pytest.mark.req("NFR-TST-07")


def _members(page: Page) -> Any:
    return page.get_by_role("table", name="メンバー", exact=True)


@pytest.mark.req("FR-PRT-29", "FR-IAM-07")
def test_team_admin_adds_and_removes_a_member(page: Page, platform_state: Any) -> None:
    page.goto("/")
    page.get_by_role("link", name="チーム", exact=True).click()
    card = page.get_by_role("article", name="営業ポータルの開発チーム")
    expect(card).to_contain_text("チームの管理者")
    expect(card).to_contain_text("3 人")
    card.get_by_role("link", name="営業ポータルの開発チーム").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("営業ポータルの開発チーム")
    expect(_members(page).get_by_role("row")).to_have_count(4)
    # 使えるサブスクリプションと、アプリの登録（クライアント ID）が出る。
    expect(page.get_by_role("table", name="使えるサブスクリプション")).to_contain_text("共同作成者")
    expect(page.get_by_role("article", name="営業ポータル")).to_contain_text(
        "GitHub Actions: contoso/sales-portal の環境 production"
    )

    # 名前の頭で探して、足す。申請はいらない。
    page.get_by_role("searchbox", name="名前かサインインの名前").fill("nakamura")
    page.get_by_role("button", name="中村 由美 を足す").click()
    expect(_members(page)).to_contain_text("中村 由美")
    history = page.get_by_role("table", name="メンバーの変更の履歴")
    expect(history).to_contain_text("中村 由美（nakamura@example.com） を足した")
    expect(history).to_contain_text("佐藤 花子")

    # 外すときは、確かめてから。
    _members(page).get_by_role("button", name="中村 由美 を外す").click()
    page.get_by_role("dialog", name="中村 由美 をチームから外しますか").get_by_role(
        "button", name="外す"
    ).click()
    expect(_members(page)).not_to_contain_text("中村 由美")
    expect(history).to_contain_text("中村 由美（nakamura@example.com） を外した")
    platform_state("deployed")


@pytest.mark.req("FR-PRT-29")
def test_people_see_only_their_own_teams(
    page: Page, sign_in: Any, browser_errors: list[str]
) -> None:
    sign_in("suzuki")
    page.goto("/teams")
    expect(cards(page)).to_have_count(1)
    expect(page.get_by_role("article", name="採用サイトのチーム")).to_be_visible()

    page.goto("/teams/sales-portal")
    expect(page.get_by_text("チームが見つかりません")).to_be_visible()
    browser_errors.clear()

    sign_in("yamada")
    page.goto("/teams")
    expect(page.get_by_text("入っているチームは、まだありません")).to_be_visible()


@pytest.mark.req("FR-PRT-29")
def test_administrator_sees_every_team(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/teams")

    expect(cards(page)).to_have_count(2)
    expect(page.get_by_role("article", name="採用サイトのチーム")).to_contain_text("基盤管理者")
    page.goto("/teams/recruit")
    expect(page.get_by_role("searchbox", name="名前かサインインの名前")).to_be_visible()


@pytest.mark.req("FR-PRT-29", "FR-IAM-07")
def test_access_can_be_given_to_a_team(page: Page) -> None:
    page.goto("/requests/new/access?landing_zone=sales-portal")

    team = page.get_by_role("combobox", name="チーム").last
    expect(team).to_have_value("sales-portal")
    expect(team.get_by_role("option", name="採用サイトのチーム（recruit）")).to_be_attached()


@pytest.mark.req("FR-PRT-29", "FR-IAM-08")
def test_access_can_be_given_to_a_team_application(page: Page) -> None:
    page.goto("/requests/new/access?landing_zone=sales-portal")

    # 見本の営業ポータルは、チームのアプリに共同作成者を付けている（2 つ目の使う人）。
    application = page.get_by_role("combobox", name="アプリ").nth(1)
    expect(application).to_have_value("sales-portal/web")
    name = "営業ポータルの開発チーム の 営業ポータル（sales-portal/web）"
    expect(application.get_by_role("option", name=name)).to_be_attached()


@pytest.mark.req("FR-PRT-19", "FR-PRT-29")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_manages_members_without_scrolling_sideways(page: Page) -> None:
    page.goto("/teams/sales-portal")
    expect(_members(page)).to_be_visible()
    # 表は、行を 1 枚の札にする。
    assert _members(page).locator("thead").is_hidden()
    page.get_by_role("searchbox", name="名前かサインインの名前").fill("na")
    expect(page.get_by_role("button", name="中村 由美 を足す")).to_be_visible()

    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


def _items(group: Any) -> Any:
    """フォームの一覧（fieldset）の、じかの項目。中の一覧の項目は含めない。"""
    return group.locator(":scope > ol > li")


@pytest.mark.req("FR-IAM-10", "FR-PRT-29")
def test_team_admin_registers_an_application_and_gets_its_client_id(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("sato")
    page.goto("/teams/sales-portal")
    page.get_by_role("link", name="アプリの登録を申請する").click()

    # 対象のチームは、選んだまま。いまのアプリの登録が、入っている。
    expect(page.get_by_role("heading", level=1)).to_have_text("アプリの登録")
    expect(page.get_by_label("対象のチーム")).to_have_value("sales-portal")
    applications = _items(page.get_by_role("group", name="アプリの登録"))
    expect(applications).to_have_count(1)
    page.get_by_role("button", name="アプリの登録を足す").click()
    added = applications.nth(1)
    # 欄の名前には、「必須」「任意」が続く。
    added.get_by_role("textbox", name=re.compile("^名前")).fill("api")
    added.get_by_role("textbox", name=re.compile("^表示名")).fill("営業ポータルの API")
    added.get_by_role("button", name="フェデレーション資格情報を足す").click()
    credential = _items(added.get_by_role("group", name="フェデレーション資格情報")).first
    credential.get_by_role("textbox", name=re.compile("^名前")).fill("web-app")
    credential.get_by_label("マネージド ID").fill("12345678-1234-4123-8123-123456789abc")
    page.get_by_label("申請の理由").fill("API を、別のアプリとして登録したい。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text(
        "アプリの登録（営業ポータルの開発チーム）"
    )
    expect(page.get_by_role("link", name="営業ポータルの開発チーム")).to_be_visible()
    expect(page.get_by_role("table", name="変わるところ")).to_contain_text("営業ポータルの API")
    expect(page.get_by_text("承認を待っています")).to_be_visible(timeout=15_000)
    number = page.url.rsplit("/", 1)[1]

    # 承認されて、適用が終わると、クライアント ID が出る。
    sign_in("tanaka")
    approved = page.request.post(f"/api/requests/{number}/approve", headers=REQUEST_MARK)
    assert approved.ok, approved.text()
    sign_in("sato")
    page.reload()
    expect(page.get_by_text("Entra ID に適用されました")).to_be_visible(timeout=15_000)
    page.get_by_role("link", name="営業ポータルの開発チーム").click()
    card = page.get_by_role("article", name="営業ポータルの API")
    expect(card).not_to_contain_text("まだ作られていません")
    expect(card).to_contain_text("マネージド ID: 12345678-1234-4123-8123-123456789abc")


@pytest.mark.req("FR-IAM-10", "FR-PRT-29")
def test_person_requests_a_new_team_and_runs_it_once_applied(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    # 山田さんは、どのチームにも入っていない。チームの作成は、だれでも申請できる。
    sign_in("yamada")
    page.goto("/teams")
    expect(page.get_by_text("入っているチームは、まだありません")).to_be_visible()
    page.get_by_role("link", name="チームの作成を申請する").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("チームの作成")
    admin = page.get_by_role("textbox", name="チームの管理者 1")
    expect(admin).to_have_value("yamada@example.com")
    page.get_by_label("名前", exact=False).first.fill("press")
    page.get_by_role("textbox", name=re.compile("^表示名")).fill("広報チーム")
    page.get_by_label("申請の理由").fill("広報サイトを作るチームを、用意したい。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("チームの作成（広報チーム）")
    expect(page.get_by_text("承認を待っています")).to_be_visible(timeout=15_000)
    number = page.url.rsplit("/", 1)[1]

    sign_in("tanaka")
    approved = page.request.post(f"/api/requests/{number}/approve", headers=REQUEST_MARK)
    assert approved.ok, approved.text()
    sign_in("yamada")
    page.reload()
    expect(page.get_by_text("Entra ID に適用されました")).to_be_visible(timeout=15_000)
    page.get_by_role("link", name="広報チーム").click()

    # 申請した人が、チームの管理者。メンバーを、すぐに足せる。
    expect(page.get_by_role("heading", level=1)).to_have_text("広報チーム")
    expect(page.get_by_text("メンバーは、まだいません。")).to_be_visible()
    expect(page.get_by_role("searchbox", name="名前かサインインの名前")).to_be_visible()


@pytest.mark.req("FR-IAM-11")
def test_team_admin_gets_a_new_account_and_sees_its_password_only_once(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("sato")
    page.goto("/teams/sales-portal")
    page.get_by_role("link", name="アカウントの作成", exact=True).click()

    expect(page.get_by_role("heading", level=1)).to_have_text("アカウントの作成")
    expect(page.get_by_label("対象のチーム")).to_have_value("sales-portal")
    page.get_by_role("textbox", name=re.compile("^表示名")).fill("木村 拓也")
    page.get_by_role("textbox", name=re.compile("^サインインの名前")).fill("kimura")
    page.get_by_label("申請の理由").fill("営業ポータルの開発に、新しく入る人のアカウントが要る。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("アカウントの作成（木村 拓也）")
    expect(page.get_by_role("table", name="変わるところ")).to_contain_text("kimura@example.com")
    expect(page.get_by_text("承認を待っています")).to_be_visible()
    number = page.url.rsplit("/", 1)[1]

    sign_in("tanaka")
    page.reload()
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()
    # 承認した人には、パスワードは出ない。
    expect(page.get_by_text("受け取りを待っています")).to_be_visible()

    sign_in("sato")
    page.goto(f"/requests/{number}")
    page.get_by_role("button", name="アカウントを作って、パスワードを受け取る").click()
    shown = page.get_by_role("definition").filter(has_text=re.compile(r"^\w{4}(-\w{4}){3}$"))
    expect(shown).to_have_count(1)
    expect(page.get_by_role("definition").filter(has_text="kimura@example.com")).to_be_visible()

    # 離れると、二度と出ない。画面の中のリンクで離れる前にも、確かめる。やめれば、残る。
    asked: list[str] = []

    def stay(dialog: Any) -> None:
        asked.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", stay)
    page.locator(".crumbs").get_by_role("link", name="申請").click()
    assert asked == ["この画面を離れると、パスワードは二度と出ません。離れますか？"]
    expect(page).to_have_url(re.compile(f"/requests/{number}$"))
    expect(shown).to_have_count(1)

    # 閉じる、読み込み直す前にも、確かめられる。
    page.once("dialog", lambda dialog: dialog.accept())
    page.reload()
    expect(page.get_by_text("アカウントを作りました")).to_be_visible()
    expect(shown).to_have_count(0)
    expect(page.get_by_text("チームに入れました")).to_be_visible()
    page.get_by_role("link", name="チームの画面").click()
    members = page.get_by_role("table", name="メンバー", exact=True)
    expect(members).to_contain_text("木村 拓也")
    # だれが足したかは、履歴に残る。
    expect(page.get_by_role("table", name="メンバーの変更の履歴")).to_contain_text("木村 拓也")
