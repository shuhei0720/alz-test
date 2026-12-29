"""申請。出す、確かめる、承認する、取り下げる。見本のデータで、本物のブラウザーで動かす。"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.screens import PHONE, REASON, REQUEST_MARK, assert_room_for_fingers, cards

pytestmark = pytest.mark.req("NFR-TST-07")


def _request_budget(page: Page) -> str:
    """佐藤が、営業ポータルの予算の変更を申請する。申請の番号を返す。"""
    page.goto("/requests/new/budget?landing_zone=sales-portal")
    page.get_by_label("月の予算").fill("50000")
    page.get_by_label("申請の理由").fill("利用者が増えたので、予算を上げたい。")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("予算の変更（営業ポータル）")
    return page.url.rsplit("/", 1)[1]


@pytest.mark.req("FR-PRT-06")
def test_failed_check_tells_why_it_failed(page: Page, platform_state: Any) -> None:
    platform_state("deployed")
    page.request.post("/api/demo/checks", data={"fail": True}, headers=REQUEST_MARK)

    _request_budget(page)

    # パイプラインが書いた落ちた理由が、申請の画面に出る。GitHub のログを開かなくてよい。
    main = page.get_by_role("main")
    reasons = main.get_by_role("list", name="Plan の落ちた理由")
    expect(reasons).to_contain_text(
        "landing-zones sales-portal の plan: Failed to retrieve resource", timeout=15_000
    )
    expect(reasons).to_contain_text("RESPONSE 503: 503 Service Unavailable")
    # 理由を書いていない検査（静的検査）は、ログへのリンクだけ。
    expect(main.get_by_role("list", name="Static checks の落ちた理由")).to_have_count(0)


@pytest.mark.req("FR-PRT-03")
def test_request_that_does_not_move_tells_what_to_do(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """検査中や適用中のまま進まないとき（承認待ち、始まらない）は、次にすることを出す。"""
    platform_state("deployed")
    number = _request_budget(page)
    main = page.get_by_role("main")
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    stuck = {"state": "checking", "stuck": "late"}

    def patched(route: Any) -> None:
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), **stuck})

    page.route(f"**/api/requests/{number}", patched)
    try:
        # 検査が始まらない: 申請した人は、取り下げて、出し直す。
        page.goto(f"/requests/{number}")
        told = main.locator(".callout").filter(has_text="検査が、まだ始まっていません")
        expect(told).to_contain_text("この申請を取り下げて、出し直してください")
        expect(told.get_by_role("link")).to_have_count(0)

        # 適用が始まらない: 基盤管理者には、管理の画面からのデプロイと、Actions の確かめ方。
        sign_in("tanaka")
        stuck.update(state="applying", stuck="late")
        page.goto(f"/requests/{number}")
        told = main.locator(".callout").filter(has_text="適用が、まだ始まっていません")
        expect(told).to_contain_text("「基盤をデプロイする」を押すと")
        expect(told.get_by_role("link", name="管理")).to_have_attribute("href", "/admin")
        expect(told.get_by_role("link", name="リポジトリの Actions")).to_have_attribute(
            "href", re.compile(r"^https://github\.com/[^/]+/[^/]+/actions$")
        )

        # GitHub の環境の承認待ち: どこで承認するか。
        stuck.update(state="applying", stuck="approval", url="https://github.example/run/7")
        page.goto(f"/requests/{number}")
        told = main.locator(".callout").filter(has_text="GitHub で、承認を待っています")
        expect(told).to_contain_text("「Review deployments」で承認すると、進みます")
        expect(told.get_by_role("link", name="GitHub で見る")).to_have_attribute(
            "href", "https://github.example/run/7"
        )
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
    finally:
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-06")
def test_failed_apply_tells_why_and_is_retried_from_the_portal(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    page.request.post("/api/demo/apply", data={"fail": True}, headers=REQUEST_MARK)
    number = _request_budget(page)
    main = page.get_by_role("main")
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    sign_in("tanaka")
    page.goto(f"/requests/{number}")
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()

    # 適用が失敗すると、失敗したところと理由、次にすることが出る。GitHub を開かなくてよい。
    expect(main.get_by_text("適用の途中で、失敗しました")).to_be_visible(timeout=15_000)
    told = main.get_by_text("できているものは、そのまま残っています。")
    expect(told).to_contain_text("自動のやり直しが始まります（2 回まで）")
    expect(main.get_by_role("heading", name="失敗したところ")).to_be_visible()
    reasons = main.get_by_role("list", name="sales-portal / Apply の落ちた理由")
    expect(reasons).to_contain_text(
        "landing-zones sales-portal の適用: Failed to create/update resource"
    )
    expect(reasons).to_contain_text("RESPONSE 429: 429 Too Many Requests")

    # 申請した人には、理由は見えるが、やり直すボタンはない。
    sign_in("sato")
    page.goto(f"/requests/{number}")
    expect(main.get_by_text("基盤管理者が、原因を確かめて、やり直します。")).to_be_visible()
    expect(reasons).to_be_visible()
    expect(page.get_by_role("button", name="失敗したところをやり直す")).to_have_count(0)

    # 基盤管理者が、画面からやり直す。通ると、完了になる。
    sign_in("tanaka")
    page.goto(f"/requests/{number}")
    main.get_by_role("button", name="失敗したところをやり直す").click()
    page.get_by_role("dialog", name="失敗したところを、やり直しますか").get_by_role(
        "button", name="失敗したところをやり直す"
    ).click()
    expect(main.get_by_text("Azure に適用しています")).to_be_visible()
    expect(main.get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)
    expect(main.get_by_role("heading", name="失敗したところ")).to_have_count(0)


@pytest.mark.req("FR-PRT-02", "FR-PRT-03", "FR-PRT-05", "FR-PRT-06", "FR-PRT-09")
def test_user_requests_a_subnet_and_an_administrator_approves_it(
    page: Page, sign_in: Any, platform_state: Any, browser_errors: list[str]
) -> None:
    platform_state("deployed")
    page.goto("/")
    main = page.get_by_role("main")

    # 自分のサブスクリプションから、申請を始める。フォームには、いまの内容が入っている。
    cards(page).filter(has_text="営業ポータル").get_by_role("link", name="申請する").click()
    page.get_by_role("link", name="VNet の払い出しと拡張").click()
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    expect(page.get_by_label("VNet の大きさ")).to_have_value("24")
    subnets = page.get_by_role("group", name="サブネット").get_by_role("listitem")
    expect(subnets).to_have_count(2)
    expect(subnets.nth(1).get_by_label("名前")).to_have_value("snet-data")
    # 払い出したサブネットは、名前と大きさを変えられない（外すことはできる）。
    expect(subnets.nth(1).get_by_label("名前")).not_to_be_editable()
    expect(subnets.nth(1).get_by_label("大きさ")).not_to_be_editable()
    expect(subnets.nth(1).get_by_role("button", name="外す")).to_be_enabled()
    expect(page.get_by_text("外せるのは、中が空のときだけ。")).to_be_visible()

    # 足りないところは、どこを直すかが、その欄と、上のまとめに出る。
    page.get_by_role("button", name="サブネットを足す").click()
    expect(subnets.nth(2).get_by_label("名前")).to_be_editable()
    subnets.nth(2).get_by_label("名前").fill("snet-batch")
    page.get_by_role("button", name="申請を出す").click()
    summary = page.get_by_role("alert")
    expect(summary).to_contain_text("直すところが、2 つあります")
    expect(summary).to_contain_text(
        "ネットワーク › japaneast › サブネット › 3 つ目 › 大きさ: 入力が要ります"
    )
    expect(summary).to_contain_text("申請の理由: 10〜2000 文字で書いてください")
    expect(summary).to_be_focused()
    expect(subnets.nth(2).get_by_label("大きさ")).to_have_attribute("aria-invalid", "true")
    assert any("422" in error for error in browser_errors)
    browser_errors.clear()

    # 直して出すと、すぐに申請の画面になる。検査に通ると、承認を待つ。
    subnets.nth(2).get_by_label("大きさ").fill("27")
    page.get_by_label("申請の理由").fill(REASON)
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "VNet の払い出しと拡張（営業ポータル）"
    )
    expect(main.get_by_text("佐藤 花子（あなた）")).to_be_visible()
    changes = page.get_by_role("table", name="変わるところ")
    expect(changes.get_by_role("row").nth(1)).to_contain_text("名前: snet-batch、大きさ: 27")
    expect(main.get_by_text(REASON)).to_be_visible()
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )
    expect(
        page.get_by_role("list", name="申請の進み具合").get_by_role("listitem").nth(2)
    ).to_have_attribute("aria-current", "step")
    # 利用者には、承認のボタンがない。
    expect(page.get_by_role("button", name="承認する")).to_have_count(0)
    page.get_by_role("link", name="ホーム", exact=True).click()
    expect(page.get_by_role("heading", name="進行中の申請")).to_be_visible()

    # 基盤管理者は、ホームで知り、一覧から開いて、承認する。
    sign_in("tanaka")
    page.goto("/")
    expect(main.get_by_text("あなたの対応を待っている申請が、1 件あります")).to_be_visible()
    main.get_by_role("link", name="申請の一覧").click()
    waiting = page.get_by_role("table", name="対応を待っているもの")
    expect(waiting.get_by_role("row").nth(1)).to_contain_text("佐藤 花子")
    waiting.get_by_role("link", name="VNet の払い出しと拡張（営業ポータル）").click()
    checks = page.get_by_role("list").filter(has_text="Static checks")
    expect(checks).to_contain_text("合格")
    # PR では動かないジョブ（適用など）は、検査に出さない。出すと、承認の前に、済んだように見える。
    expect(checks.get_by_role("listitem")).to_have_count(2)
    expect(checks).not_to_contain_text("Apply")
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()
    expect(main.get_by_text("Azure に適用しています")).to_be_visible()
    expect(page.get_by_role("button", name="承認する")).to_have_count(0)

    # 適用が終わると、完了になる。
    expect(main.get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)
    sign_in("sato")
    page.goto("/requests")
    row = page.get_by_role("table", name="あなたの申請").get_by_role("row").nth(1)
    expect(row).to_contain_text("完了")
    # 次の申請のフォームには、変わった後の内容が入っている。
    page.goto("/requests/new/network?landing_zone=sales-portal")
    expect(page.get_by_role("group", name="サブネット").get_by_role("listitem")).to_have_count(3)


@pytest.mark.req("FR-VND-10")
def test_user_requests_a_reservation_and_sees_its_estimate(
    page: Page, sign_in: Any, platform_state: Any, browser_errors: list[str]
) -> None:
    platform_state("deployed")
    page.goto("/requests/new/purchase?landing_zone=sales-portal")
    main = page.get_by_role("main")

    # 取り消せないことが、先に出る。買ったものは、見せるだけ。
    expect(main.get_by_text("承認されると、そのまま買います")).to_be_visible()
    bought = page.get_by_role("region", name="これまでに買った予約")
    expect(bought).to_contain_text("web-vms")
    expect(bought).to_contain_text("Standard_D2s_v5")

    # 種類とリージョンを選ぶと、SKU の欄に、カタログの SKU が出る。
    page.get_by_role("button", name="買う予約を足す").click()
    item = page.get_by_role("group", name="買う予約").get_by_role("listitem").first
    item.get_by_label("名前").fill("chat-ptu")
    item.get_by_label("リソースの種類").select_option("OpenAIPTU")
    item.get_by_label("リージョン").select_option("japaneast")
    sku = item.get_by_label("SKU")
    expect(page.locator(f"#{sku.get_attribute('list')} option")).to_have_attribute(
        "value", "openai_provisioned_managed_global"
    )
    sku.fill("openai_provisioned_managed_global")
    item.get_by_label("数").fill("8")
    item.get_by_label("期間").select_option("P1M")
    item.get_by_label("支払い方法").select_option("upfront")
    item.get_by_label("理由").fill("問い合わせの回答の生成に使う。1 か月の負荷を見る。")

    # 出す前に、概算を出せる。上限を超えると、そう出る。
    page.get_by_role("button", name="概算を出す").click()
    estimate = page.get_by_role("table", name="予約ごとの概算")
    expect(estimate).to_contain_text("330,912")
    expect(main.get_by_text("1 回の申請の上限を超えています")).to_be_visible()
    page.get_by_label("申請の理由").fill("推論の負荷が読めるようになったので、予約にしたい。")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("alert")).to_contain_text("上限（300,000 JPY）を超えています")
    assert any("422" in error for error in browser_errors)
    browser_errors.clear()

    # 減らして出すと、申請の画面に、受け付けたときの概算が出る。
    item.get_by_label("数").fill("5")
    page.get_by_role("button", name="申請を出す").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("予約の購入（営業ポータル）")
    expect(page.get_by_role("table", name="予約ごとの概算")).to_contain_text("206,820")
    expect(main.get_by_text("検査に通りました。基盤管理者が承認すると")).to_be_visible(
        timeout=15_000
    )

    # 基盤管理者は、取り消せない購入だと知ってから、承認する。
    sign_in("tanaka")
    page.reload()
    page.get_by_role("button", name="承認する").click()
    dialog = page.get_by_role("dialog", name="この申請を承認しますか")
    expect(dialog).to_contain_text("予約を買います。取り消せません。")
    dialog.get_by_role("button", name="やめる").click()


@pytest.mark.req("FR-PRT-02", "FR-PRT-07", "FR-VND-01")
def test_person_without_subscriptions_gets_one_through_a_request(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("yamada")
    page.goto("/requests/new")
    page.get_by_role("link", name="サブスクリプションの払い出し").click()

    page.get_by_label("名前", exact=False).first.fill("press-site")
    page.get_by_label("表示名").fill("広報サイト")
    page.get_by_label("責任者").fill("yamada@example.com")
    page.get_by_label("払い出し先").select_option("online")
    page.get_by_label("既存のサブスクリプション").fill("aaaaaaaa-0000-4000-8000-000000000009")
    page.get_by_label("月の予算").fill("20000")
    page.get_by_role("button", name="使う人を足す").click()
    person = page.get_by_role("group", name="使う人").get_by_role("listitem").first
    person.get_by_label("オブジェクト ID").fill("44444444-4444-4444-8444-444444444444")
    person.get_by_label("相手の種類").select_option("User")
    person.get_by_label("ロール").select_option("owner")
    page.get_by_label("申請の理由").fill("広報サイトを、新しく作るため。")
    page.get_by_role("button", name="申請を出す").click()

    expect(page.get_by_role("heading", level=1)).to_have_text(
        "サブスクリプションの払い出し（広報サイト）"
    )
    expect(page.get_by_role("table", name="変わるところ")).to_contain_text("広報サイト")
    expect(page.get_by_text("承認を待っています")).to_be_visible(timeout=15_000)
    number = page.url.rsplit("/", 1)[1]
    # 既存のサブスクリプションの準備は、基盤管理者がする。申請した人には、出さない。
    expect(page.get_by_role("list", name="準備のコマンド")).to_have_count(0)

    # 基盤管理者が承認して、適用が終わると、自分のサブスクリプションとして出る。
    sign_in("tanaka")
    approved = page.request.post(f"/api/requests/{number}/approve", headers=REQUEST_MARK)
    assert approved.ok, approved.text()
    sign_in("yamada")
    page.reload()
    expect(page.get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)
    page.get_by_role("link", name="ホーム", exact=True).click()
    card = cards(page).filter(has_text="広報サイト")
    expect(card).to_contain_text("所有者")
    expect(card).to_contain_text("Online")


@pytest.mark.req("FR-PRT-02", "FR-PRT-07", "FR-VND-01")
@pytest.mark.browser_context_args(**PHONE)
def test_new_subscription_is_created_when_no_existing_one_is_written(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """既存のサブスクリプションを書かなければ、新しく作る。作った後の権限が効くまで待つので、
    適用に長くかかることと、予算が後から付くことを、画面が知らせる。"""
    platform_state("deployed")
    sign_in("yamada")
    page.goto("/requests/new")
    page.get_by_role("link", name="サブスクリプションの払い出し").tap()
    expect(page.get_by_text("省略すると、新しく作る。")).to_be_visible()

    page.get_by_label("名前", exact=False).first.fill("event-site")
    page.get_by_label("表示名").fill("催しのサイト")
    page.get_by_label("責任者").fill("yamada@example.com")
    page.get_by_label("払い出し先").select_option("online")
    page.get_by_label("月の予算").fill("20000")
    page.get_by_role("button", name="使う人を足す").tap()
    person = page.get_by_role("group", name="使う人").get_by_role("listitem").first
    person.get_by_label("オブジェクト ID").fill("44444444-4444-4444-8444-444444444444")
    person.get_by_label("相手の種類").select_option("User")
    person.get_by_label("ロール").select_option("owner")
    page.get_by_label("申請の理由").fill("催しのサイトを、新しく作るため。")
    page.get_by_role("button", name="申請を出す").tap()
    expect(page.get_by_text("承認を待っています")).to_be_visible(timeout=15_000)
    number = page.url.rsplit("/", 1)[1]

    # 新しく作るので、基盤管理者にも、承認の前の準備は出ない。
    sign_in("tanaka")
    page.goto(f"/requests/{number}")
    page.get_by_role("button", name="承認する").tap()
    page.get_by_role("dialog").get_by_role("button", name="承認する").tap()
    expect(page.get_by_text("Azure に適用しています")).to_be_visible(timeout=15_000)
    expect(page.get_by_text("権限が効くのが遅いと 2 時間ほどかかります")).to_be_visible()
    expect(page.get_by_role("list", name="準備のコマンド")).to_have_count(0)

    sign_in("yamada")
    page.reload()
    expect(page.get_by_text("適用が終わりました")).to_be_visible(timeout=15_000)
    expect(page.get_by_text("作ってから 48 時間たった後の、毎日の実行で付きます")).to_be_visible()
    page.goto("/")
    card = cards(page).filter(has_text="event-site")
    expect(card).to_contain_text("所有者")
    expect(card).to_contain_text("Online")


EXISTING = {
    "name": "press-site",
    "display_name": "広報サイト",
    "owner": "yamada@example.com",
    "management_group": "online",
    "subscription_id": "aaaaaaaa-0000-4000-8000-000000000009",
    "budget": 20000,
    "access": [
        {
            "principal_id": "44444444-4444-4444-8444-444444444444",
            "principal_type": "User",
            "role": "owner",
        }
    ],
}


@pytest.mark.req("FR-VND-02", "FR-PRT-06")
@pytest.mark.browser_context_args(**PHONE)
def test_administrator_prepares_an_existing_subscription_from_the_request(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """既存のサブスクリプションを使う払い出しは、承認の前に、準備が要る。文書を開いて、コマンドを
    書き換えなくて済むように、申請の画面に、値を入れ終えたコマンドを出す。スマホでも読めて、
    コピーできる。"""
    platform_state("deployed")
    sign_in("yamada")
    page.goto("/")
    sent = page.request.post(
        "/api/requests",
        headers=REQUEST_MARK,
        data={
            "kind": "subscription",
            "landing_zone": "",
            "value": EXISTING,
            "reason": "広報サイトを、新しく作るため。",
        },
    )
    assert sent.ok, sent.text()
    number = sent.json()["id"]

    sign_in("tanaka")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(f"/requests/{number}")
    expect(page.get_by_text("承認の前に、サブスクリプションの準備をしてください")).to_be_visible()
    commands = page.get_by_role("list", name="準備のコマンド").get_by_role("listitem")
    expect(commands).to_have_count(2)
    expect(commands.nth(0)).to_contain_text("最上位の管理グループの下に移す")
    expect(commands.nth(0)).to_contain_text(
        "az account management-group subscription add --name alz"
        " --subscription aaaaaaaa-0000-4000-8000-000000000009"
    )
    expect(commands.nth(1)).to_contain_text("所有者にする")
    expect(commands.nth(1)).to_contain_text("az identity show --name id-alz-cicd-vending")
    expect(commands.nth(1)).to_contain_text(
        "--role Owner --scope /subscriptions/aaaaaaaa-0000-4000-8000-000000000009"
    )
    expect(page.get_by_role("link", name="Azure Cloud Shell")).to_have_attribute(
        "href", "https://shell.azure.com"
    )
    # 長いコマンドでも、横にはみ出さず、ボタンは、指で押せる。
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert_room_for_fingers(page)

    page.get_by_role("button", name="コマンドをコピー").tap()
    expect(page.get_by_role("button", name="コピーしました")).to_be_visible()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.startswith("az account management-group subscription add --name alz ")
    assert copied.count("\n") == 1 and "az role assignment create" in copied.split("\n")[1]

    # 承認すると、準備の案内は消える。
    expect(page.get_by_text("承認を待っています")).to_be_visible(timeout=15_000)
    page.get_by_role("button", name="承認する").tap()
    page.get_by_role("dialog").get_by_role("button", name="承認する").tap()
    expect(page.get_by_text("Azure に適用しています")).to_be_visible(timeout=15_000)
    expect(page.get_by_role("list", name="準備のコマンド")).to_have_count(0)


@pytest.mark.req("FR-PRT-05", "FR-PRT-06")
def test_administrator_sends_a_request_back_with_the_reason(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    number = _request_budget(page)

    sign_in("tanaka")
    page.goto(f"/requests/{number}")
    # 検査が終わる前でも、差し戻せる。承認は、できない。
    page.get_by_role("button", name="差し戻す").click()
    dialog = page.get_by_role("dialog", name="この申請を差し戻しますか")
    send_back = dialog.get_by_role("button", name="差し戻す")
    expect(send_back).to_be_disabled()
    dialog.get_by_role("textbox").fill("金額の根拠を、理由に書いてください。")
    send_back.click()

    expect(dialog).to_have_count(0)
    expect(page.get_by_role("main").get_by_text("差し戻されました")).to_be_visible()
    expect(page.get_by_role("button", name="差し戻す")).to_have_count(0)
    # 申請した人には、理由が見える。出し直せる。
    sign_in("sato")
    page.goto(f"/requests/{number}")
    expect(
        page.get_by_role("main").get_by_text("金額の根拠を、理由に書いてください。")
    ).to_be_visible()
    expect(page.get_by_role("list", name="申請の進み具合")).to_have_count(0)
    assert _request_budget(page) != number


def test_requester_withdraws_before_the_decision(page: Page, platform_state: Any) -> None:
    platform_state("deployed")
    number = _request_budget(page)

    page.get_by_role("button", name="取り下げる").click()
    page.get_by_role("dialog", name="この申請を取り下げますか").get_by_role(
        "button", name="取り下げる"
    ).click()

    expect(page.get_by_role("main").get_by_text("取り下げました")).to_be_visible()
    expect(page.get_by_role("button", name="取り下げる")).to_have_count(0)
    page.get_by_role("link", name="申請", exact=True).first.click()
    row = page.get_by_role("table", name="あなたの申請").get_by_role("row").nth(1)
    expect(row).to_contain_text(number)
    expect(row).to_contain_text("取り下げ")


@pytest.mark.req("FR-PRT-02")
def test_person_asks_and_an_administrator_answers(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    platform_state("deployed")
    sign_in("yamada")
    page.goto("/requests/new")
    page.get_by_role("link", name="問い合わせ").click()
    page.get_by_label("件名").fill("使い始めるには")
    page.get_by_label("内容").fill("最初に、何を申請すればよいですか。")
    page.get_by_role("button", name="問い合わせを送る").click()

    expect(page.get_by_role("heading", level=1)).to_have_text("使い始めるには")
    expect(page.get_by_text("まだ、答えていません。")).to_be_visible()
    number = page.url.rsplit("/", 1)[1]

    sign_in("tanaka")
    page.goto("/requests")
    page.get_by_role("table", name="対応を待っているもの").get_by_role(
        "link", name="使い始めるには"
    ).click()
    page.get_by_role("textbox", name="答え").fill(
        "サブスクリプションの払い出しを、申請してください。"
    )
    page.get_by_role("button", name="答える").click()
    expect(page.get_by_role("main").get_by_text("田中 恵")).to_be_visible()

    sign_in("yamada")
    page.goto(f"/requests/{number}")
    expect(page.get_by_text("サブスクリプションの払い出しを、申請してください。")).to_be_visible()
    expect(page.get_by_role("main").get_by_text("回答済み")).to_be_visible()


@pytest.mark.req("FR-PRT-07")
def test_requests_are_offered_only_where_the_person_has_a_role(page: Page) -> None:
    page.goto("/")

    # 佐藤は、データ分析基盤を、読めるだけ。申請の入り口は、出ない。
    expect(
        cards(page).filter(has_text="営業ポータル").get_by_role("link", name="申請する")
    ).to_be_visible()
    expect(
        cards(page).filter(has_text="データ分析基盤").get_by_role("link", name="申請する")
    ).to_have_count(0)
    # 行き先を書き換えても、選べるものに戻る。
    page.goto("/requests/new/budget?landing_zone=data-lab")
    expect(page.get_by_label("対象の払い出し")).to_have_value("sales-portal")
    expect(page.get_by_label("対象の払い出し").get_by_role("option")).to_have_count(1)


@pytest.mark.req("FR-PRT-06", "FR-PRT-11")
def test_settings_changed_before_the_deployment_are_not_called_applied(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """基盤がない間の設定の申請は、Azure を変えない。「適用が終わった」と言わない。"""
    platform_state("none")
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("link", name="基盤の設定を変える").click()
    page.get_by_role("group", name="月ごとの予算").get_by_label("管理用").fill("4000")
    page.get_by_label("申請の理由").fill("ログの量が増えたので、予算を見直す。")
    page.get_by_role("button", name="申請を出す").click()

    main = page.get_by_role("main")
    expect(main.get_by_text("検査に通りました。")).to_be_visible(timeout=15_000)
    page.get_by_role("button", name="承認する").click()
    page.get_by_role("dialog", name="この申請を承認しますか").get_by_role(
        "button", name="承認する"
    ).click()
    expect(main.get_by_text("設定を変えています")).to_be_visible()
    expect(main.get_by_text("Azure には何も作りません。")).to_be_visible()
    expect(main.get_by_text("設定を変えました（基盤はデプロイされていません）")).to_be_visible(
        timeout=15_000
    )
    expect(main.get_by_text("適用が終わりました")).to_have_count(0)
    main.locator(".callout").get_by_role("link", name="管理").click()
    expect(page.get_by_role("button", name="基盤をデプロイする")).to_be_visible()


@pytest.mark.req("FR-PRT-11")
def test_requests_close_while_there_is_no_platform(page: Page, platform_state: Any) -> None:
    platform_state("none")

    # 一覧は、開ける。新しく出せるのは、問い合わせと、基盤の設定を変える申請だけ。
    page.goto("/requests")
    expect(page.get_by_text("いまは、申請を受け付けていません")).to_be_visible()
    expect(page.get_by_role("heading", name="あなたの申請")).to_be_visible()
    page.get_by_role("link", name="新しい申請を出す").click()
    expect(page.get_by_text("VNet の払い出しと拡張")).to_be_visible()
    expect(page.get_by_role("link", name="VNet の払い出しと拡張")).to_have_count(0)
    expect(page.get_by_role("link", name="問い合わせ")).to_be_visible()
    expect(page.get_by_text("アドレスの予約と解放も、申請できます。")).to_be_visible()
    expect(page.get_by_role("link", name="アドレスの予約と解放")).to_be_visible()
    page.goto("/requests/new/budget?landing_zone=sales-portal")
    expect(page.get_by_text("基盤がデプロイされていません。")).to_be_visible()
    expect(page.get_by_role("button", name="申請を出す")).to_have_count(0)
    page.goto("/")
    expect(cards(page).first).to_be_visible()
    expect(page.get_by_role("link", name="申請する")).to_have_count(0)
