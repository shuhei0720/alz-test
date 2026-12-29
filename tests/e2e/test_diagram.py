"""構成図。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import NARROW, PHONE, REQUEST_MARK, SALES, assert_room_for_fingers

pytestmark = pytest.mark.req("NFR-TST-07")


@pytest.mark.req("FR-PRT-20", "FR-PRT-22", "FR-PRT-25", "FR-AGT-10")
def test_diagram_shows_the_shared_parts_and_own_subscriptions(page: Page) -> None:
    page.goto("/")
    page.get_by_role("link", name="構成図", exact=True).click()
    picture = page.get_by_role("region", name="階層の図")

    # 基盤の共有部分と、自分が見られるサブスクリプション。ほかの人のものは、出ない。
    expect(picture.get_by_role("button", name=re.compile("管理グループ Corp"))).to_be_visible()
    expect(picture.get_by_role("button", name=re.compile("ハブ VNet"))).to_have_count(2)
    expect(picture.get_by_role("button", name=re.compile("営業ポータル"))).to_have_count(2)
    expect(picture.get_by_text("採用サイト")).to_have_count(0)

    # 要素を選ぶと、その情報が出て、そこから申請に進める。
    picture.get_by_role("button", name=re.compile("サブスクリプション 営業ポータル")).click()
    chosen = page.get_by_role("region", name="選んだ要素")
    expect(chosen.get_by_role("heading", name="営業ポータル")).to_be_visible()
    expect(chosen).to_contain_text("所有者")
    expect(chosen).to_contain_text(SALES)
    # 費用、スコア、件数も出て、くわしい画面へ進める。
    expect(chosen).to_contain_text(re.compile(r"今月の費用.+月末の見込み"))
    expect(chosen).to_contain_text(re.compile(r"セキュアスコア\s*62%"))
    expect(chosen).to_contain_text(re.compile(r"ポリシーの非準拠\s*2 件"))
    expect(chosen.get_by_role("link", name="費用と準拠をくわしく見る")).to_have_attribute(
        "href", f"/subscriptions/{SALES}"
    )
    # エージェントへの相談は、このサブスクリプションを選んだ状態で開く。
    chosen.get_by_role("link", name="このサブスクリプションについて相談する").click()
    expect(page.get_by_label("サブスクリプション")).to_have_value(SALES)
    page.go_back()
    picture.get_by_role("button", name=re.compile("サブスクリプション 営業ポータル")).click()
    chosen.get_by_role("link", name="このサブスクリプションについて申請する").click()
    expect(page).to_have_url(re.compile(r"/requests/new\?landing_zone=sales-portal$"))

    # ネットワークの切り口。スポークが、どのハブにつながっているか。
    page.goto("/diagram")
    page.get_by_role("navigation", name="切り口").get_by_role("link", name="ネットワーク").click()
    network = page.get_by_role("region", name="ネットワークの図")
    spoke = network.get_by_role("button", name=re.compile("スポーク VNet 営業ポータル"))
    expect(spoke).to_contain_text("ハブと接続済み")
    spoke.click()
    expect(chosen).to_contain_text("vnet-alz-hub-jpe")
    # 見ているのが読み取りだけの人なら、申請への案内は出ない。
    network.get_by_role("button", name=re.compile("スポーク VNet データ分析基盤")).click()
    expect(chosen.get_by_role("heading", name="データ分析基盤")).to_be_visible()
    expect(chosen.get_by_role("link")).to_have_count(0)


@pytest.mark.req("FR-PRT-21", "FR-PRT-24")
def test_diagram_can_be_searched_filtered_resized_and_listed(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/diagram")
    picture = page.get_by_role("region", name="階層の図")
    expect(picture.get_by_role("button", name=re.compile("管理グループ Corp"))).to_be_visible()

    # 状態は、色だけでなく、記号と文字でも出る。数の札が、凡例と、絞り込みを兼ねる。
    states = page.get_by_role("group", name="状態で絞り込む")
    drifted = states.get_by_role("button", name=re.compile("差分あり"))
    expect(drifted).to_contain_text("1")
    drifted.click()
    expect(page.get_by_role("main").get_by_role("status")).to_contain_text("1 個が当てはまります")
    expect(picture.locator("[data-hit]")).to_have_count(1)
    expect(picture.locator("[data-hit]")).to_contain_text("運用ログの保存先")
    page.get_by_role("button", name="絞り込みをやめる").click()

    # 名前でも、アドレスでも探せる。
    page.get_by_role("searchbox", name="構成図の中を探す").fill("10.20.")
    expect(picture.locator("[data-hit]")).to_have_count(2)
    page.get_by_role("searchbox", name="構成図の中を探す").fill("")

    # 拡大と縮小。
    def zoom() -> float:
        size = picture.locator("ul").first.evaluate("list => getComputedStyle(list).zoom")
        return float(size)

    page.get_by_role("button", name="縮小").click()
    assert zoom() < 1
    page.get_by_role("button", name=re.compile("元の大きさに戻す")).click()
    assert zoom() == 1

    # 同じ内容を、一覧表でも見られる。
    page.get_by_role("navigation", name="切り口").get_by_role("link", name="スタック").click()
    page.get_by_role("button", name="一覧で見る").click()
    listed = page.get_by_role("table", name="スタックの一覧")
    row = listed.get_by_role("row").filter(has_text="運用ログの保存先")
    expect(row).to_contain_text("差分あり")
    expect(row).to_contain_text("ログ基盤と通知")
    row.get_by_role("button", name="運用ログの保存先").click()
    chosen = page.get_by_role("region", name="選んだ要素")
    expect(chosen).to_contain_text("設定と実環境に、まだ反映されていない差分があります。")
    # 実行のページへの案内は、基盤管理者にだけ出る。
    expect(chosen.get_by_role("link", name="もとになった実行を GitHub で見る")).to_be_visible()

    # 大きく表示しても、同じ操作ができる。
    page.get_by_role("button", name="大きく表示").click()
    large = page.get_by_role("dialog", name="構成図")
    expect(large.get_by_role("table", name="スタックの一覧")).to_be_visible()
    large.get_by_role("button", name="元の画面に戻る").click()
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.req("FR-PRT-21", "FR-PRT-23")
def test_diagram_follows_a_deploy_without_reloading(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    sign_in("tanaka")
    platform_state("none")
    page.goto("/diagram")
    main = page.get_by_role("main")
    expect(main.get_by_text("基盤は、まだデプロイされていません")).to_be_visible()
    states = page.get_by_role("group", name="状態で絞り込む")
    expect(states.get_by_role("button", name=re.compile("正常"))).to_contain_text("1")
    picture = page.get_by_role("region", name="階層の図")
    platform = picture.get_by_role("button", name=re.compile("管理グループ Platform"))
    expect(platform).to_contain_text("未デプロイ")

    started = page.request.post("/api/platform/deploy", data={}, headers=REQUEST_MARK)
    assert started.ok, started.text()
    page.reload()

    # 動いている間は、短い間隔で読み直す。画面を読み込み直さなくても、できたものが増えていく。
    expect(main.get_by_role("status")).to_contain_text("パイプラインが動いています")
    expect(platform).to_contain_text("正常", timeout=30_000)
    expect(states.get_by_role("button", name=re.compile("未デプロイ"))).to_contain_text(
        "0", timeout=30_000
    )
    expect(main.get_by_role("status")).not_to_contain_text("パイプラインが動いています")
    # 終わったら、枠の「基盤の状態」も変わる。
    expect(page.get_by_role("complementary").get_by_text("デプロイ済み")).to_be_visible()
    expect(main.get_by_text("基盤は、まだデプロイされていません")).to_have_count(0)


@pytest.mark.req("FR-PRT-19", "FR-PRT-24")
@pytest.mark.browser_context_args(**PHONE)
def test_phone_reads_the_diagram_without_scrolling_sideways(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/diagram?view=network")
    picture = page.get_by_role("region", name="ネットワークの図")
    spoke = picture.get_by_role("button", name=re.compile("スポーク VNet 営業ポータル"))
    expect(spoke).to_be_visible()

    # 箱は、幅に合わせて縦に積まれる。図の中も、横に動かさずに読める。
    assert picture.evaluate("area => area.scrollWidth <= area.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0

    # 選んだ要素の情報は、画面の下に出る。
    spoke.tap()
    chosen = page.get_by_role("region", name="選んだ要素")
    expect(chosen).to_be_in_viewport()
    box = chosen.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= NARROW["viewport"]["width"]
    assert_room_for_fingers(page)

    # 大きく表示すると、画面いっぱいに使う。
    page.get_by_role("button", name="大きく表示").tap()
    large = page.get_by_role("dialog", name="構成図")
    expect(large).to_be_visible()
    box = large.bounding_box()
    assert box and box["width"] == NARROW["viewport"]["width"]
    assert_room_for_fingers(page)
    large.get_by_role("button", name="元の画面に戻る").tap()
    expect(page.get_by_role("dialog")).to_have_count(0)
