"""IP アドレスの管理。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.screens import PHONE, REASON, assert_room_for_fingers

pytestmark = pytest.mark.req("NFR-TST-07")


def _pool(page: Page, title: str) -> Any:
    """呼び名でプールを 1 つ選ぶ（下のプールを中に持つので、いちばん内側を取る）。"""
    return page.get_by_role("heading", name=title, exact=True).locator("xpath=ancestor::li[1]")


@pytest.mark.req("FR-PRT-28")
def test_addresses_show_the_room_and_who_uses_what(page: Page) -> None:
    page.goto("/")
    page.get_by_role("link", name="IP アドレス", exact=True).click()

    expect(page).to_have_url(re.compile("/addresses$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("IP アドレス")
    # 払い出しに使える空きは、リージョンごとに、数と、いちばん大きい空きで出す。
    room = page.get_by_role("list", name="リージョンごとの空き").get_by_role("listitem")
    expect(room).to_have_count(2)
    expect(room.filter(has_text="japaneast")).to_contain_text("31,424 個")
    expect(room.filter(has_text="japaneast")).to_contain_text("/19（8,192 個）")
    expect(room.filter(has_text="japanwest")).to_contain_text("/18（16,384 個）")

    # プールは、上から下へ入れ子で並ぶ。数字は文で、位置は帯で出す。
    top = _pool(page, "japaneast のアドレス")
    expect(top.get_by_role("heading", name="japaneast の払い出し用（スポーク）")).to_be_visible()
    spokes = _pool(page, "japaneast の払い出し用（スポーク）")
    expect(spokes).to_contain_text("10.10.128.0/17")
    expect(spokes).to_contain_text("32,768 個のうち、1,344 個（4%）を使っています。")
    expect(spokes).to_contain_text("空きは 31,424 個、いちばん大きい空きは /19。")
    expect(spokes.get_by_role("img", name="範囲の 4% を使っています")).to_be_visible()
    expect(spokes).to_contain_text("ipam-alz-jpe-landingzones")
    # 空いている範囲は、開いて確かめる。
    expect(spokes.get_by_text("10.10.128.64/26")).to_be_hidden()
    spokes.get_by_text("空いている範囲（11 個）").click()
    expect(spokes.get_by_text("10.10.128.64/26")).to_be_visible()

    # 割り当て済みの VNet は、基盤のものと、自分が見られるサブスクリプションのものだけ。
    expect(page.get_by_role("heading", name="割り当て済みの VNet（4 件）")).to_be_visible()
    vnets = page.get_by_role("table", name="割り当て済みの VNet")
    sales = vnets.get_by_role("row", name=re.compile("vnet-sales-portal-jpe"))
    expect(sales).to_contain_text("営業ポータル")
    expect(sales).to_contain_text("10.10.129.0/24")
    expect(sales).to_contain_text("256 個")
    expect(sales).to_contain_text("japaneast の払い出し用（スポーク）")
    expect(vnets.get_by_role("row", name=re.compile("vnet-alz-hub-jpe"))).to_contain_text("接続用")
    expect(vnets).not_to_contain_text("recruit")
    expect(
        page.get_by_text(
            "ほかに、あなたが見られないサブスクリプションへの割り当てが 1 件あります。"
        )
    ).to_be_visible()

    # Azure の外で使う範囲は、予約として分けて出す。
    reserved = page.get_by_role("table", name="予約した範囲")
    osaka = reserved.get_by_role("row", name=re.compile("onprem-osaka"))
    expect(osaka).to_contain_text("大阪の事業所で使っている範囲")
    expect(osaka).to_contain_text("10.10.252.0/22")


@pytest.mark.req("FR-PRT-28", "FR-PRT-18")
def test_administrator_sees_every_allocation(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/addresses")

    expect(page.get_by_role("heading", name="割り当て済みの VNet（5 件）")).to_be_visible()
    expect(page.get_by_text("すべての割り当てです。")).to_be_visible()
    vnets = page.get_by_role("table", name="割り当て済みの VNet")
    expect(vnets.get_by_role("row", name=re.compile("vnet-recruit-site-jpe"))).to_be_visible()
    expect(page.get_by_text("あなたが見られないサブスクリプション")).to_have_count(0)


@pytest.mark.req("FR-PRT-28", "FR-PRT-11")
def test_addresses_wait_for_the_platform(page: Page, platform_state: Any) -> None:
    platform_state("none")
    page.goto("/addresses")

    expect(page.get_by_text("アドレスの表示は、基盤がある間だけ使えます。")).to_be_visible()
    expect(page.get_by_role("list", name="リージョンごとの空き")).to_have_count(0)


@pytest.mark.req("FR-PRT-28", "FR-PRT-03")
def test_network_request_tells_how_large_a_network_can_be(page: Page) -> None:
    page.goto("/addresses")
    page.get_by_role("link", name="VNet の払い出しを申請する").click()
    expect(page).to_have_url(re.compile("/requests/new$"))

    page.goto("/requests/new/network?landing_zone=sales-portal")
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    expect(page.get_by_text("いま払い出せるのは、/19（アドレス 8,192 個）まで。")).to_be_visible()


@pytest.mark.req("FR-VND-06", "FR-PRT-03")
def test_network_request_keeps_the_kind_of_a_given_vnet(page: Page) -> None:
    page.goto("/requests/new/network?landing_zone=sales-portal")

    # 払い出した japaneast は、普通の VNet。「AI ワークロード用」は、押せず、理由が出る。
    east = page.locator("#field-networks-japaneast-ai")
    expect(east).to_be_disabled()
    expect(east).not_to_be_checked()
    expect(
        page.get_by_text(
            "この VNet は、普通の VNet として払い出してあるので、ここでは変えられない。"
        )
    ).to_be_visible()
    # まだ VNet のないリージョンでは、選べる。
    page.get_by_role("checkbox", name="japanwest").check()
    expect(page.locator("#field-networks-japanwest-ai")).to_be_enabled()


@pytest.mark.req("FR-VND-11", "FR-VND-12", "FR-PRT-03")
def test_user_requests_ai_services_and_the_team_sees_where_to_connect(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("sato")
    main = page.get_by_role("main")
    page.goto("/teams/sales-portal")
    ai = page.get_by_role("region", name="AI", exact=True)
    expect(ai).to_contain_text("まだ使っていません")

    page.goto("/requests/new/service?landing_zone=sales-portal")
    expect(page.get_by_role("heading", level=1)).to_have_text("AI の一式")
    # 使っていなくてもかかる費用が、選ぶ前に出る。
    services = page.get_by_role("group", name="AI の一式", exact=True)
    expect(services).to_contain_text("使っていなくても、月 3.7 万円ほど")
    # 見本の構成には、ファイアウォールがない。会社で共有するものは選べず、理由が出る。
    expect(services.get_by_label("会社で共有する")).to_be_disabled()
    expect(services).to_contain_text("ファイアウォール")

    # AI ワークロード用の VNet と、使うチームを書く。
    page.get_by_role("checkbox", name="japanwest").check()
    page.locator("#field-networks-japanwest-size").fill("21")
    page.locator("#field-networks-japanwest-ai").check()
    services.get_by_role("button", name="モデルを足す").click()
    services.get_by_label("モデルの名前").fill("gpt-6-luna")
    services.get_by_role("button", name="使うチームを足す").click()
    services.get_by_role("combobox", name="チーム").select_option("sales-portal")
    services.get_by_label("月の費用の上限（米ドル）").fill("50")
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )

    sign_in("tanaka")
    page.reload()
    _approve_vending(page)

    # チームの画面に、つなぐ先が出る。
    sign_in("sato")
    page.goto("/teams/sales-portal")
    expect(ai).to_contain_text("50 米ドル")
    expect(ai).to_contain_text("gpt-6-luna")
    expect(ai).to_contain_text(
        "https://aif-0a1b2c3d.services.ai.azure.com/api/projects/sales-portal"
    )
    expect(ai).to_contain_text("https://apim-ai-0a1b2c3d.azure-api.net/openai/v1")
    expect(ai).to_contain_text("crai0a1b2c3d.azurecr.io")


@pytest.mark.req("FR-VND-12", "FR-PRT-03")
def test_team_request_for_ai_tells_why_it_cannot_be_used_yet(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("sato")
    page.goto("/teams/sales-portal")
    page.get_by_role("link", name="「AI を使う」").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("AI を使う")
    expect(page.get_by_label("対象のチーム")).to_have_value("sales-portal")
    expect(page.get_by_role("checkbox", name="AI を使う")).to_be_disabled()
    expect(page.get_by_text("会社で共有する AI が、まだありません。")).to_be_visible()


@pytest.mark.req("FR-VND-14", "FR-VND-15", "FR-PRT-03")
def test_shared_data_services_are_requested_and_a_team_starts_to_use_them(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """データの一式を作り、チームが使い始めて、自分の場所を見るまで。"""
    platform_state("deployed")
    sign_in("sato")
    main = page.get_by_role("main")
    page.goto("/teams/sales-portal")
    data = page.get_by_role("region", name="データ", exact=True)
    expect(data).to_contain_text("まだ使っていません")
    # 会社で共有するものがまだないので、チームの申請は、理由を言って選ばせない。
    page.get_by_role("link", name="「データを使う」").click()
    expect(page.get_by_role("checkbox", name="データを使う")).to_be_disabled()
    expect(page.get_by_text("会社で共有するデータの一式が、まだありません。")).to_be_visible()

    page.goto("/requests/new/data_service?landing_zone=sales-portal")
    expect(page.get_by_role("heading", level=1)).to_have_text("データの一式")
    services = page.get_by_role("group", name="データの一式", exact=True)
    services.get_by_label("会社で共有する").check()
    services.get_by_label("容量の大きさ").select_option("F2")
    services.get_by_role("checkbox", name="動かす時間").check()
    services.get_by_label("動かし始める（時）").fill("9")
    services.get_by_label("止める（時）").fill("18")
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    # Fabric の設定は、基盤管理者がする。申請した人には、出さない。
    commands = page.get_by_role("list", name="準備のコマンド").get_by_role("listitem")
    expect(commands).to_have_count(0)

    sign_in("tanaka")
    page.reload()
    expect(commands).to_have_count(2)
    expect(commands.nth(0).get_by_role("link")).to_have_attribute(
        "href", "https://app.fabric.microsoft.com"
    )
    expect(commands.nth(1)).to_contain_text("tenantsettings/ServicePrincipalAccessGlobalAPIs")
    _approve_vending(page)

    # チームが、使い始める。
    sign_in("sato")
    page.goto("/requests/new/team_data?team=sales-portal")
    page.get_by_role("checkbox", name="データを使う").check()
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    sign_in("tanaka")
    page.reload()
    _approve_vending(page)

    sign_in("sato")
    page.goto("/teams/sales-portal")
    expect(data).to_contain_text("(sales-portal)")
    expect(data).to_contain_text("F2")
    expect(data).to_contain_text("平日の 9 時から 18 時まで")


@pytest.mark.req("FR-VND-16", "FR-VND-17", "FR-PRT-03")
def test_shared_databricks_is_requested_with_its_first_setup_and_a_team_starts_to_use_it(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """Databricks の一式を作り、最初の設定の手順を見て、チームが自分の場所を見るまで。"""
    platform_state("deployed")
    sign_in("sato")
    main = page.get_by_role("main")
    page.goto("/teams/sales-portal")
    databricks = page.get_by_role("region", name="Databricks", exact=True)
    expect(databricks).to_contain_text("まだ使っていません")
    page.get_by_role("link", name="「Databricks を使う」").click()
    expect(page.get_by_role("checkbox", name="Databricks を使う")).to_be_disabled()
    expect(page.get_by_text("会社で共有する Databricks が、まだありません。")).to_be_visible()

    page.goto("/requests/new/databricks_service?landing_zone=sales-portal")
    expect(page.get_by_role("heading", level=1)).to_have_text("Databricks の一式")
    services = page.get_by_role("group", name="Databricks の一式", exact=True)
    services.get_by_label("会社で共有する").check()
    services.get_by_label("SQL の計算の大きさ").select_option("2X-Small")
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    # 最初の設定は、基盤管理者がする。申請した人には、出さない。
    soon = main.get_by_text("会社で初めての Databricks です。")
    expect(soon).to_have_count(0)

    sign_in("tanaka")
    page.reload()
    expect(soon).to_be_visible()

    # 適用が、人の設定を待っている。
    def held(route: Route) -> None:
        answer = route.fetch()
        found = answer.json()
        found |= {
            "state": "applying",
            "stuck": "databricks",
            "databricks": {
                "url": "https://adb-1234567890123456.7.azuredatabricks.net",
                "name": "id-alz-cicd-vending",
                "application_id": "d0000000-0000-4000-8000-000000000001",
            },
        }
        route.fulfill(response=answer, json=found)

    number = page.url.rsplit("/", 1)[1]
    page.route(f"**/api/requests/{number}", held)
    page.reload()
    expect(main.get_by_text("Databricks の最初の設定を、いましてください")).to_be_visible()
    steps = main.locator("ol.commands > li")
    expect(steps).to_have_count(3)
    expect(steps.nth(0).get_by_role("link")).to_have_attribute(
        "href", "https://adb-1234567890123456.7.azuredatabricks.net"
    )
    # ワークスペースの権限がない管理者には、断りの画面が出る。止まらずに、次へ進めること。
    expect(steps.nth(0)).to_contain_text("Unable to view page")
    expect(steps.nth(1).get_by_role("link")).to_have_attribute(
        "href", "https://accounts.azuredatabricks.net"
    )
    expect(steps.nth(1)).to_contain_text("d0000000-0000-4000-8000-000000000001")
    expect(steps.nth(2)).to_contain_text("id-alz-cicd-vending（2 で開いたもの。")
    page.unroute(f"**/api/requests/{number}")
    page.reload()
    _approve_vending(page)

    # チームが、使い始める。
    sign_in("sato")
    page.goto("/requests/new/team_databricks?team=sales-portal")
    page.get_by_role("checkbox", name="Databricks を使う").check()
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    sign_in("tanaka")
    page.reload()
    _approve_vending(page)

    sign_in("sato")
    page.goto("/teams/sales-portal")
    expect(databricks).to_contain_text("sales_portal")
    expect(databricks.get_by_role("link", name="ワークスペースを開く")).to_have_attribute(
        "href", "https://adb-1234567890123456.7.azuredatabricks.net"
    )


def _approve_vending(page: Page) -> None:
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()
    expect(page.get_by_role("main").get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)


@pytest.mark.req("FR-PRT-19", "FR-PRT-28")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_addresses_without_scrolling_sideways(page: Page) -> None:
    page.goto("/addresses")
    vnets = page.get_by_role("table", name="割り当て済みの VNet")
    expect(vnets).to_be_visible()
    # 表は、行を 1 枚の札にする。
    assert vnets.locator("thead").is_hidden()
    assert page.get_by_role("table", name="予約した範囲").locator("thead").is_hidden()

    # 空いている範囲をすべて開いても、横には動かない。
    for item in page.locator("details.pool__free > summary").all():
        item.tap()
    expect(
        _pool(page, "japaneast の払い出し用（スポーク）").get_by_text("10.10.128.64/26")
    ).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)
