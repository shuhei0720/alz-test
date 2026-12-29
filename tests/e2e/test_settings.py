"""基盤の設定と構成、アドレスの予約。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import PHONE, assert_room_for_fingers

pytestmark = pytest.mark.req("NFR-TST-07")


def _approve(page: Page) -> None:
    """開いている申請を、基盤管理者として承認する。検査が終わるのを待つ。"""
    main = page.get_by_role("main")
    expect(main.get_by_text("検査に通りました。")).to_be_visible(timeout=15_000)
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()
    expect(main.get_by_text("基盤のパイプラインが、適用しています。")).to_be_visible()
    expect(main.get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)


@pytest.mark.req("FR-PRT-28", "FR-PRT-05", "FR-PRT-06")
def test_person_reserves_a_range_and_an_administrator_approves_it(
    page: Page, sign_in: Any, platform_state: Any, browser_errors: list[str]
) -> None:
    platform_state("deployed")
    # 山田さんは、サブスクリプションを持っていない。アドレスの予約は、だれでも申請できる。
    sign_in("yamada")
    page.goto("/addresses")
    main = page.get_by_role("main")
    main.get_by_role("link", name="アドレスの予約と解放").click()

    # 対象の払い出しは、選ばない。フォームには、いまの予約が入っている。
    expect(page.get_by_role("heading", level=1)).to_have_text("アドレスの予約と解放")
    expect(page.get_by_label("対象の払い出し")).to_have_count(0)
    reservations = page.get_by_role("group", name="アドレスの予約").get_by_role("listitem")
    expect(reservations).to_have_count(1)
    expect(reservations.nth(0).get_by_label("名前")).to_have_value("onprem-osaka")

    # VNet が使っている範囲は、予約できない。どこを直すかが、その欄と、上のまとめに出る。
    page.get_by_role("button", name="アドレスの予約を足す").click()
    added = reservations.nth(1)
    added.get_by_label("名前").fill("onprem-nagoya")
    added.get_by_label("範囲").fill("10.10.128.0/23")
    added.get_by_label("使いみち").fill("名古屋の事業所で使っている範囲")
    page.get_by_label("申請の理由").fill("名古屋の事業所とつなぐ前に、範囲を空けておきたい。")
    page.get_by_role("button", name="申請を出す").click()
    summary = page.get_by_role("alert")
    expect(summary).to_contain_text(
        "アドレスの予約 › 2 つ目 › 範囲: この範囲は、もう使われています。"
    )
    expect(added.get_by_label("範囲")).to_have_attribute("aria-invalid", "true")
    assert any("422" in error for error in browser_errors)
    browser_errors.clear()

    # 空いている範囲に直して出す。申請は、基盤の設定の変更になる。
    added.get_by_label("範囲").fill("10.20.200.0/22")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("アドレスの予約と解放")
    expect(main.get_by_role("definition").filter(has_text="基盤の設定")).to_be_visible()
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes.get_by_role("row").nth(1)).to_contain_text(
        "名前: onprem-nagoya、範囲: 10.20.200.0/22"
    )
    request = page.url

    # 基盤管理者が承認すると、基盤のパイプラインが適用する。終わると、予約に出る。
    sign_in("tanaka")
    page.goto(request)
    _approve(page)
    page.goto("/addresses")
    nagoya = page.get_by_role("table", name="予約した範囲").get_by_role(
        "row", name=re.compile("onprem-nagoya")
    )
    expect(nagoya).to_contain_text("10.20.200.0/22")
    expect(nagoya).to_contain_text("名古屋の事業所で使っている範囲")
    expect(nagoya).to_contain_text("japanwest の払い出し用（スポーク）")


@pytest.mark.req("FR-PRT-27")
def test_administrator_changes_the_platform_settings(
    page: Page, sign_in: Any, platform_state: Any, browser_errors: list[str]
) -> None:
    platform_state("deployed")
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("link", name="基盤の設定を変える").click()

    # フォームには、いまの設定が入っている。
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の設定")
    budgets = page.get_by_role("group", name="月ごとの予算")
    expect(budgets.get_by_label("管理用")).to_have_value("3000")
    regions = page.get_by_role("group", name="リージョン").get_by_role("listitem")
    expect(regions).to_have_count(2)
    expect(regions.nth(1)).to_contain_text("japanwest")
    tags = page.get_by_role("group", name="共通タグ")
    expect(tags).to_contain_text("terraform（決まった値。変えられません）")

    # 名前を決めて、タグを足す。同じ名前は、足せない。
    name = tags.get_by_label("足す共通タグの名前")
    name.fill("deployed_by")
    expect(tags.get_by_text("同じ名前が、もうあります")).to_be_visible()
    expect(tags.get_by_role("button", name="共通タグを足す")).to_be_disabled()
    name.fill("cost_center")
    tags.get_by_role("button", name="共通タグを足す").click()
    tags.get_by_label("cost_center", exact=True).fill("it-001")
    budgets.get_by_label("管理用").fill("4000")

    # デプロイ済みのリージョンの、アドレス空間は、変えられない。
    regions.nth(1).get_by_label("アドレス空間").fill("10.30.0.0/16")
    page.get_by_label("申請の理由").fill("ログの量が増えたので、予算を見直す。")
    page.get_by_role("button", name="申請を出す").click()
    summary = page.get_by_role("alert")
    expect(summary).to_contain_text("リージョン › japanwest: デプロイ済みのリージョンの、")
    assert any("422" in error for error in browser_errors)
    browser_errors.clear()
    regions.nth(1).get_by_label("アドレス空間").fill("10.20.0.0/16")
    page.get_by_role("button", name="申請を出す").click()

    # 変わるところだけが、申請になる。承認すると、基盤のパイプラインが適用する。
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の設定")
    changes = page.get_by_role("table", name="変わるところ").get_by_role("row")
    expect(changes).to_have_count(3)
    expect(changes.nth(1)).to_contain_text("月ごとの予算 › 管理用")
    expect(changes.nth(2)).to_contain_text("共通タグ › cost_center")
    _approve(page)
    expect(page.get_by_role("main").get_by_text("基盤の設定が変わりました。")).to_be_visible()

    # 次に開くと、変わった後の内容が入っている。
    page.goto("/requests/new/settings")
    expect(page.get_by_role("group", name="月ごとの予算").get_by_label("管理用")).to_have_value(
        "4000"
    )
    expect(
        page.get_by_role("group", name="共通タグ").get_by_label("cost_center", exact=True)
    ).to_have_value("it-001")


@pytest.mark.req("FR-PRT-27", "FR-PRT-07")
def test_platform_settings_are_for_administrators(page: Page) -> None:
    page.goto("/requests/new")

    expect(page.get_by_role("link", name="アドレスの予約と解放")).to_be_visible()
    expect(page.get_by_role("link", name="基盤の設定")).to_have_count(0)
    page.goto("/requests/new/settings")
    expect(page.get_by_text("この種類の申請は、ありません")).to_be_visible()


@pytest.mark.req("FR-PRT-27", "FR-PRT-11")
def test_platform_settings_are_decided_before_the_deploy(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    sign_in("tanaka")
    platform_state("none")
    page.goto("/requests/new")
    page.get_by_role("link", name="基盤の設定").click()

    # 基盤がない間は、いまあるリージョンのアドレス空間も、決め直せる。
    regions = page.get_by_role("group", name="リージョン").get_by_role("listitem")
    regions.nth(1).get_by_label("アドレス空間").fill("10.30.0.0/16")
    page.get_by_label("申請の理由").fill("デプロイの前に、アドレス空間を決め直す。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の設定")
    changes = page.get_by_role("table", name="変わるところ").get_by_role("row")
    expect(changes.nth(1)).to_contain_text("リージョン › japanwest › アドレス空間")
    expect(changes.nth(1)).to_contain_text("10.30.0.0/16")


@pytest.mark.req("FR-PRT-27")
def test_what_was_typed_stays_when_reading_again_behind_the_screen_fails(
    page: Page, sign_in: Any, browser_errors: list[str]
) -> None:
    sign_in("tanaka")
    page.goto("/requests/new/settings")
    reason = page.get_by_label("申請の理由")
    reason.fill("途中まで書いた理由。")

    # つながり直すと、画面は、フォームを裏で読み直す。それが失敗しても、書いたものは消さない。
    page.route(
        "**/api/requests/form*",
        lambda route: route.fulfill(status=403, json={"detail": "いまは読めません。"}),
    )
    with page.expect_response("**/api/requests/form*") as failed:
        page.evaluate(
            "window.dispatchEvent(new Event('offline')); window.dispatchEvent(new Event('online'))"
        )
    assert failed.value.status == 403

    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の設定")
    expect(reason).to_have_value("途中まで書いた理由。")
    browser_errors.clear()


@pytest.mark.req("FR-PRT-19", "FR-PRT-27")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_fills_the_settings_without_scrolling_sideways(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/requests/new/settings")
    tags = page.get_by_role("group", name="共通タグ")

    # 名前を決めて足す欄も、指で使える。
    tags.get_by_label("足す共通タグの名前").fill("cost_center")
    tags.get_by_role("button", name="共通タグを足す").tap()
    expect(tags.get_by_label("cost_center", exact=True)).to_be_visible()
    page.get_by_role("group", name="リージョン").get_by_label("足すリージョンの名前").fill(
        "southeastasia"
    )
    page.get_by_role("button", name="リージョンを足す").tap()
    expect(page.get_by_role("group", name="リージョン").get_by_role("listitem")).to_have_count(3)

    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


@pytest.mark.req("FR-PRT-27")
def test_administrator_chooses_the_composition_of_the_platform(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("link", name="基盤の構成を変える").click()

    # いまのプロファイルと、その値が入っている。
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の構成")
    profile = page.get_by_label("プロファイル")
    expect(profile).to_have_value("free")
    toggles = page.get_by_role("group", name="切り替え項目")
    # 切り替え項目は、いつも書く（書くかどうかを選ぶ欄はない）。
    expect(toggles.get_by_role("checkbox", name="切り替え項目")).to_have_count(0)
    plans = toggles.get_by_role("group", name="Defender for Cloud の有料プラン")
    expect(plans.get_by_role("checkbox", name="key_vault")).to_be_checked()
    expect(plans.get_by_role("checkbox", name="cspm")).not_to_be_checked()

    # 費用のかかる項目には、何に費用がかかるかが出る。
    expect(toggles).to_contain_text("費用がかかる: Azure Firewall の時間料金と、通したデータの量")

    # プロファイルを選び直すと、そのプロファイルの値が入る。
    profile.select_option("production")
    expect(plans.get_by_role("checkbox", name="cspm")).to_be_checked()
    expect(toggles.get_by_role("checkbox", name="VM Insights")).to_be_checked()
    expect(toggles.get_by_role("checkbox", name="Azure Firewall", exact=True)).to_be_checked()
    expect(toggles.get_by_role("checkbox", name="Microsoft Sentinel", exact=True)).to_be_checked()
    expect(toggles.get_by_role("checkbox", name="Traffic Analytics", exact=True)).to_be_checked()
    expect(
        toggles.get_by_role("checkbox", name="不変ストレージへのログ書き出し", exact=True)
    ).to_be_checked()

    # いまは有効にできない項目は、選べず、理由が出る。
    expect(toggles.get_by_role("checkbox", name="仮想マシンの自動バックアップ")).to_be_disabled()
    expect(toggles).to_contain_text("いまは選べません: ")

    # 項目ごとに変える。
    toggles.get_by_role("checkbox", name="変更履歴とインベントリ").uncheck()
    page.get_by_label("申請の理由").fill("本番に近い構成で、ログの集め方を確かめる。")
    page.get_by_role("button", name="申請を出す").click()

    # 変わるところは、どの値になるかで出る。
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の構成")
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes).to_contain_text("プロファイル")
    expect(changes).to_contain_text("切り替え項目 › VM Insights")
    expect(changes).not_to_contain_text("変更履歴とインベントリ")
    # デプロイ済みの基盤には、承認するとすぐに適用される。取り消せないロックは、承認の前に知らせる。
    lock = page.get_by_text("この構成は、ログの書き出し先を、365 日のあいだ、消せなくします")
    expect(lock).to_be_visible()
    _approve(page)
    expect(lock).to_have_count(0)

    # 次に開くと、選んだ構成が入っている。
    page.goto("/requests/new/toggles")
    expect(page.get_by_label("プロファイル")).to_have_value("production")
    expect(toggles.get_by_role("checkbox", name="VM Insights")).to_be_checked()
    expect(toggles.get_by_role("checkbox", name="変更履歴とインベントリ")).not_to_be_checked()

    # この構成のデプロイは、ログの書き出し先をロックする。取り消せないことを、押す前に知らせる。
    page.goto("/admin")
    page.get_by_role("button", name="基盤をデプロイする").click()
    dialog = page.get_by_role("dialog", name="基盤をデプロイしますか")
    expect(dialog).to_contain_text("ログの書き出し先を、365 日のあいだ、消せなくします")
    expect(dialog).to_contain_text("ロックは取り消せません")
    dialog.get_by_role("link", name="「基盤の構成を変える」").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤の構成")


@pytest.mark.req("FR-PRT-12")
def test_deploy_dialog_stays_quiet_when_nothing_is_locked(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("button", name="基盤をデプロイする").click()
    dialog = page.get_by_role("dialog", name="基盤をデプロイしますか")
    expect(dialog.get_by_role("button", name="デプロイを始める")).to_be_enabled()
    expect(dialog).not_to_contain_text("取り消せない設定がないかを確かめています")
    expect(dialog).not_to_contain_text("ロック")


@pytest.mark.req("FR-PRT-19", "FR-PRT-27")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_chooses_the_composition_without_scrolling_sideways(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/requests/new/toggles")
    toggles = page.get_by_role("group", name="切り替え項目")
    toggles.get_by_role("checkbox", name="VM Insights").tap()
    expect(toggles.get_by_role("checkbox", name="VM Insights")).to_be_checked()

    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)


@pytest.mark.req("FR-SEC-08")
def test_administrator_exempts_a_recommendation_across_the_platform(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("link", name="推奨事項を見る").click()

    # すべてのサブスクリプションの推奨事項を、推奨事項ごとにまとめて出す。
    expect(page.get_by_role("heading", level=1)).to_have_text("推奨事項（基盤全体）")
    found = page.get_by_role("region", name=re.compile("満たしていない推奨事項"))
    first = found.locator("details").first
    expect(first).to_contain_text(
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    )
    expect(first).to_contain_text("サブスクリプション 2 件・リソース 2 件")
    first.locator("summary").click()
    expect(first.get_by_role("link", name="営業ポータル")).to_be_visible()
    expect(first.get_by_role("link", name="データ分析基盤")).to_be_visible()

    # いま置いてある、基盤全体の適用除外。どこで決めたものかが分かる。
    exempted = page.get_by_role("region", name=re.compile("基盤全体の適用除外"))
    expect(exempted).to_contain_text("custom-roles")
    expect(exempted).to_contain_text("基盤の設計")
    expect(exempted).to_contain_text("alz-overlap")
    expect(exempted).to_contain_text("ALZ と重なる")
    custom = exempted.locator("details", has_text="custom-roles")
    custom.locator("summary").click()
    expect(custom).to_contain_text("カスタム RBAC ロールの使用状況を監査する")
    expect(custom).to_contain_text("承知のうえで受け入れる")

    # 推奨事項から、基盤全体の適用除外の申請へ。もとの MCSB のポリシーが入っている。
    first.get_by_role("link", name="基盤全体で除外する").click()
    expect(page).to_have_url(re.compile(r"/requests/new/benchmark\?mcsb=8c6a50c6-"))
    expect(page.get_by_role("heading", level=1)).to_have_text("基盤全体の適用除外")
    expect(page.get_by_role("textbox", name="名前必須").last).to_have_value("mcsb-8c6a50c6")
    expect(page.get_by_role("textbox", name="ポリシーの定義の名前（GUID） 1").last).to_have_value(
        re.compile("^8c6a50c6-")
    )
    page.get_by_role("combobox", name="区分必須").last.select_option("waiver")
    page.get_by_role("textbox", name="理由必須", exact=True).fill(
        "共有キーで読むツールを、すべてのシステムで使っている。"
    )
    page.get_by_label("申請の理由").fill("全社で使うツールが、共有キーを使う。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("基盤全体の適用除外")
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes).to_contain_text("基盤全体の適用除外（MCSB）")
    expect(changes).to_contain_text("mcsb-8c6a50c6")


@pytest.mark.req("FR-SEC-08", "FR-PRT-07")
def test_platform_recommendations_are_for_administrators(page: Page, sign_in: Any) -> None:
    sign_in("sato")
    page.goto("/admin/recommendations")

    expect(page.get_by_text("基盤管理者だけが使えます")).to_be_visible()
    page.goto("/requests/new/benchmark")
    expect(page.get_by_text("この種類の申請は、ありません")).to_be_visible()


@pytest.mark.req("FR-PRT-19", "FR-SEC-08")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_platform_recommendations(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin/recommendations")
    found = page.get_by_role("region", name=re.compile("満たしていない推奨事項"))
    first = found.locator("details").first
    first.locator("summary").tap()

    expect(first.get_by_role("link", name="基盤全体で除外する")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)
