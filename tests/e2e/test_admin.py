"""基盤管理者の「管理」。デプロイ、削除、進み具合、Entra ID のログ。見本のデータで動かす。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from alzkit import config
from tests.e2e.conftest import REPO
from tests.e2e.screens import REQUEST_MARK

pytestmark = pytest.mark.req("NFR-TST-07")

# 基盤のパイプラインが扱うスタック（ポータルのスタックは、ポータルのパイプラインが扱う）。
PLATFORM_STACKS = [
    stack
    for stack in config.load_stacks(Path(__file__).resolve().parents[2] / "config")
    if stack.layer != "portal"
]


# デプロイは、すべてのスタック。削除は、基盤を削除しても残すもの（常設部分、チーム、購入、
# ログの書き出し先）を除いたものと、最後の確認。
DEPLOY_STEPS = len(PLATFORM_STACKS)


DESTROY_STEPS = len([stack for stack in PLATFORM_STACKS if stack.removable]) + 1


DESTROY_ALL_STEPS = DESTROY_STEPS + len(
    [stack for stack in PLATFORM_STACKS if stack.removable_on_request]
)


# --- Entra ID のログ ------------------------------------------------


@pytest.mark.req("FR-MGT-04")
def test_administrator_sees_that_entra_id_logs_arrive(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")
    section = page.get_by_role("region", name="Entra ID のログ")
    table = section.get_by_role("table", name="Entra ID のログの届き方")
    rows = table.get_by_role("row")

    expect(rows).to_have_count(6)
    expect(rows.nth(1)).to_contain_text("監査ログ")
    expect(rows.nth(1)).to_contain_text("412 件")
    expect(table.get_by_role("row", name=re.compile("アプリのサインイン"))).to_contain_text("なし")
    # 届いているので、設定を促さない。
    expect(section.get_by_text("Entra ID のログが届いていません")).to_have_count(0)
    assert page.request.get("/api/platform/entra-logs").ok


@pytest.mark.req("FR-MGT-04")
def test_entra_id_logs_are_not_shown_to_users(page: Page) -> None:
    page.goto("/admin")
    expect(page.get_by_role("region", name="Entra ID のログ")).to_have_count(0)
    assert page.request.get("/api/platform/entra-logs").status == 403


# --- 管理 --------------------------------------------------------------------


@pytest.mark.req("FR-PRT-26", "NFR-SEC-01")
def test_administrator_sets_up_github_from_the_portal(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    sign_in("tanaka")
    platform_state("setup")
    page.goto("/")

    # 初期設定が残っていることを、ホームで知らせる。
    notice = page.get_by_text("初期設定が済んでいません")
    expect(notice).to_be_visible()
    page.get_by_role("link", name="管理の画面").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("管理")
    expect(page.get_by_role("row", name=re.compile("^contents"))).to_contain_text("読み書き")
    expect(page.get_by_role("link", name="GitHub でインストールする")).to_have_count(0)

    # 1. App を作る。GitHub の画面（見本では、すぐに戻ってくる）を通って、この画面に戻る。
    page.get_by_role("button", name="GitHub で App を作る").click()
    expect(page.get_by_text("GitHub App を作りました")).to_be_visible()
    expect(page.get_by_role("button", name="GitHub で App を作る")).to_have_count(0)

    # 2. リポジトリにインストールする。
    page.get_by_role("link", name="GitHub でインストールする").click()
    expect(page.get_by_text("済み", exact=True)).to_have_count(2)

    # 3. main を保護する。GitHub の画面で、リポジトリの管理者が行う（見本では、開くだけで済む）。
    unprotected = page.get_by_text("main が保護されていません")
    expect(unprotected).to_be_visible()
    link = page.get_by_role("link", name="main を保護する")
    expect(link).to_have_attribute("href", re.compile(r"/protect\.html#[\w-]+/[\w-]+$"))
    page.get_by_text("自分で設定するとき").click()
    with page.expect_download() as saved:
        page.get_by_role("link", name="ルールのファイルを保存する").click()
    assert saved.value.suggested_filename == "main.json"
    assert saved.value.path().read_bytes() == (REPO / ".github/rulesets/main.json").read_bytes()
    with page.expect_popup() as opened:
        page.get_by_role("link", name="GitHub のルールの画面を開く").click()
    opened.value.close()
    page.get_by_role("button", name="確かめ直す").click()
    expect(page.get_by_text("初期設定は済んでいます")).to_be_visible()
    expect(page.get_by_text("済み", exact=True)).to_have_count(3)
    expect(unprotected).to_have_count(0)

    page.get_by_role("link", name="ホーム", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_contain_text("こんにちは")
    expect(notice).to_have_count(0)
    expect(unprotected).to_have_count(0)


@pytest.mark.req("FR-PRT-26")
def test_setup_that_did_not_start_here_is_refused(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    sign_in("tanaka")
    platform_state("setup")

    # ほかの場所から、作成の結果だけを持ち込む。
    page.goto("/setup/github/callback?code=demo-code&state=someone-else")

    expect(page.get_by_text("GitHub App を作れませんでした")).to_be_visible()
    expect(page.get_by_role("button", name="GitHub で App を作る")).to_be_visible()


@pytest.mark.req("FR-SET-07")
def test_administrator_finds_the_template_update(page: Page, sign_in: Any) -> None:
    """ひな形の直しの取り込みは、「管理」から、公開の紹介ページの画面へ出る。"""
    sign_in("tanaka")
    page.goto("/admin")
    section = page.get_by_role("region", name="ひな形の更新")
    link = section.get_by_role("link", name="ひな形の直しを取り込む")
    # どのリポジトリに取り込むかを、渡す。ポータルは、取り込みに関わらない。
    expect(link).to_have_attribute("href", re.compile(r"/update\.html#[\w-]+/[\w-]+$"))
    expect(link).to_have_attribute("target", "_blank")


@pytest.mark.req("FR-PRT-26")
def test_users_have_no_administration(page: Page) -> None:
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(page.get_by_role("link", name="管理", exact=True)).to_have_count(0)

    page.goto("/admin")

    expect(page.get_by_text("基盤管理者だけが使えます")).to_be_visible()
    assert page.request.get("/api/setup").status == 403
    assert page.request.get("/api/platform/pipeline").status == 403
    started = page.request.post("/api/platform/deploy", data={}, headers=REQUEST_MARK)
    assert started.status == 403


@pytest.mark.req("FR-PRT-12", "FR-PRT-13", "FR-CICD-09")
def test_administrator_destroys_and_deploys_the_platform(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    sign_in("tanaka")
    page.goto("/admin")
    main = page.get_by_role("main")
    expect(main.get_by_text("デプロイ済み")).to_be_visible()
    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text("成功")
    history = page.get_by_role("table").filter(has=page.get_by_role("columnheader", name="だれが"))
    expect(history.get_by_role("row").nth(1)).to_contain_text("定期実行")

    # 削除は、最上位の管理グループ ID を入力するまで、始められない。
    page.get_by_role("button", name="基盤を削除する").click()
    dialog = page.get_by_role("dialog", name="基盤を削除しますか")
    start = dialog.get_by_role("button", name="削除を始める")
    expect(start).to_be_disabled()
    # 払い出しのネットワークのリソースグループに、利用者が置いたものは、一緒に消える。先に見せる。
    expect(dialog.get_by_text("利用者のリソースが 2 個あります")).to_be_visible()
    placed = dialog.get_by_role("list", name="削除で消える、利用者のリソース").get_by_role(
        "listitem"
    )
    expect(placed).to_have_count(2)
    expect(placed.first).to_contain_text("pip-sales-portal-ops")
    expect(placed.first).to_contain_text("sales-portal")
    dialog.get_by_role("textbox").fill("al")
    expect(start).to_be_disabled()
    dialog.get_by_role("textbox").fill("alz")
    start.click()

    # 動いている間は、進み具合が出て、次のものを始められない。
    expect(main.get_by_text("削除中")).to_be_visible()
    expect(page.get_by_role("heading", name="いまの削除")).to_be_visible()
    expect(page.get_by_role("button", name="基盤をデプロイする")).to_be_disabled()
    expect(page.get_by_role("button", name="基盤を削除する")).to_be_disabled()
    expect(page.get_by_role("complementary").get_by_text("削除中")).to_be_visible()
    steps = page.get_by_role("list").filter(has_text="残っているものがないことの確認")
    expect(steps.get_by_role("listitem").first).to_contain_text("払い出し")

    # 終わると、基盤がない状態になる。だれが起動したかが、履歴に残る。
    expect(main.get_by_text("未デプロイ")).to_be_visible(timeout=30_000)
    expect(page.get_by_role("heading", name="最後の削除")).to_contain_text("成功")
    expect(page.get_by_role("progressbar")).to_have_attribute("aria-valuenow", str(DESTROY_STEPS))
    newest = history.get_by_role("row").nth(1)
    expect(newest).to_contain_text("削除")
    expect(newest).to_contain_text("田中 恵")
    page.get_by_role("link", name="ホーム", exact=True).click()
    expect(page.get_by_text("基盤はデプロイされていません")).to_be_visible()

    # もう一度、デプロイする。
    page.get_by_role("link", name="管理の画面").click()
    page.get_by_role("button", name="基盤をデプロイする").click()
    page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
        "button", name="デプロイを始める"
    ).click()
    expect(main.get_by_text("デプロイ中")).to_be_visible()
    page.get_by_role("link", name="ホーム", exact=True).click()
    expect(page.get_by_text("基盤をデプロイしています")).to_be_visible()

    page.get_by_role("link", name="管理", exact=True).click()
    expect(main.get_by_text("デプロイ済み")).to_be_visible(timeout=30_000)
    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text("成功")
    expect(page.get_by_role("progressbar")).to_have_attribute("aria-valuenow", str(DEPLOY_STEPS))


@pytest.mark.req("FR-PRT-12")
def test_waiting_deploy_tells_what_it_waits_for(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """ほかの実行が動いている間に起動したデプロイは、順番を待つ。何を待っているかを、画面で知らせる。"""
    sign_in("tanaka")
    busy = page.request.post("/api/demo/pipeline", data={"busy": True}, headers=REQUEST_MARK)
    assert busy.ok
    page.goto("/admin")
    page.get_by_role("button", name="基盤をデプロイする").click()
    page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
        "button", name="デプロイを始める"
    ).click()

    expect(page.get_by_role("heading", name="いまのデプロイ")).to_contain_text("待ち")
    waiting = page.get_by_role("main").locator(".callout").filter(has_text="先に、")
    expect(waiting).to_contain_text("先に、「変更の反映」が動いています")
    expect(waiting).to_contain_text("先の実行（main へのマージ）が終わると")
    expect(waiting).to_contain_text("このデプロイが自動で始まります")
    expect(waiting).to_contain_text("先の実行は、いま「")
    expect(waiting.get_by_role("link", name="GitHub で見る")).to_be_visible()

    # 先の実行が終わると、知らせは消えて、デプロイが動き出す。
    expect(page.get_by_role("heading", name="いまのデプロイ")).to_contain_text(
        "実行中", timeout=30_000
    )
    expect(waiting).to_have_count(0)
    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text(
        "成功", timeout=30_000
    )


@pytest.mark.req("FR-PRT-12")
def test_deploy_held_for_approval_tells_where_to_approve(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """環境に承認者がいると、適用の前で止まる。GitHub で承認することを、画面で知らせる。"""

    def held(route: Any) -> None:
        # 見本の GitHub には、承認の設定がない。「承認待ち」と答えた場合の画面だけを確かめる。
        answer = route.fetch()
        body = answer.json()
        if body["shown"]:
            body["shown"]["approval"] = True
        route.fulfill(response=answer, json=body)

    sign_in("tanaka")
    page.route("**/api/platform/pipeline", held)
    try:
        page.goto("/admin")
        page.get_by_role("button", name="基盤をデプロイする").click()
        # 起動が済むのを待つ。前のデプロイにも「承認待ち」と答えているので、知らせは、
        # 起動の前でも出る。待たないと、起動の途中で、このテストの後片付け（状態を戻す）が始まる。
        with page.expect_response("**/api/platform/deploy") as started:
            page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
                "button", name="デプロイを始める"
            ).click()
        assert started.value.ok

        told = page.get_by_role("main").locator(".callout").filter(has_text="承認を待っています")
        expect(told).to_contain_text("GitHub で、承認を待っています")
        expect(told).to_contain_text("「Review deployments」で承認すると、進みます")
    finally:
        # 画面は 3 秒ごとに聞き直す。テストの後に、答えの書き換えが残らないようにする。
        page.unroute_all(behavior="ignoreErrors")


@pytest.mark.req("FR-PRT-12")
def test_failed_deploy_tells_why_and_what_to_do(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """失敗したら、どこで、なぜ失敗したかと、次にすることを、画面で知らせる。"""
    sign_in("tanaka")
    failing = page.request.post("/api/demo/pipeline", data={"fail": True}, headers=REQUEST_MARK)
    assert failing.ok
    page.goto("/admin")
    page.get_by_role("button", name="基盤をデプロイする").click()
    page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
        "button", name="デプロイを始める"
    ).click()

    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text(
        "失敗", timeout=30_000
    )
    # 失敗したスタックに、パイプラインが書いた理由が出る。
    reasons = page.get_by_role("list", name="ネットワーク の失敗した理由")
    expect(reasons).to_contain_text("connectivity の適用")
    expect(reasons).to_contain_text("AnotherOperationInProgress")
    told = page.get_by_role("main").locator(".callout").filter(has_text="途中で失敗しました")
    expect(told).to_contain_text("できているものは、そのまま残っています")
    expect(told).to_contain_text("自動のやり直しが始まります（2 回まで）")
    steps = told.get_by_role("listitem")
    expect(steps).to_have_count(3)
    expect(steps.nth(0)).to_contain_text("もう一度、デプロイを実行する")
    expect(steps.nth(1)).to_contain_text("「基盤の設定」で直してから")
    expect(steps.nth(2).get_by_role("link", name="ひな形のリポジトリの Issue")).to_have_attribute(
        "href", re.compile(r"^https://github\.com/[^/]+/[^/]+/issues/new/choose$")
    )
    expect(told).to_contain_text("料金はかかります")
    expect(told.get_by_role("link", name="基盤のデプロイと削除の手順")).to_be_visible()

    # 失敗しても、もう一度、始められる。スマホの幅でも、理由が、行の下に収まる。
    expect(page.get_by_role("button", name="基盤をデプロイする")).to_be_enabled()
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    # 後から、main へのマージで始まった実行が、残りを適用して成功したら、「もう一度デプロイ」とは
    # 言わない（画面は、動いている実行がなければ聞き直さないので、終わってから開き直す）。
    applying = page.request.post("/api/demo/pipeline", data={"busy": True}, headers=REQUEST_MARK)
    assert applying.ok
    for _ in range(120):
        if page.request.get("/api/platform/pipeline").json()["shown"]["recovered"]:
            break
        page.wait_for_timeout(500)
    page.reload()
    recovered = page.get_by_role("main").locator(".callout").filter(has_text="残りを適用しました")
    expect(recovered).to_contain_text("この後の「変更の反映」が、残りを適用しました")
    expect(recovered).to_contain_text("もう一度デプロイする必要はありません")
    expect(page.get_by_role("main")).not_to_contain_text("もう一度、デプロイを実行する")


@pytest.mark.req("FR-PRT-12")
def test_failed_change_tells_why_and_what_to_do(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """main へのマージで始まった実行が失敗したら、管理の画面に、理由と、次にすることが出る。"""
    sign_in("tanaka")
    platform_state("deployed")
    broken = page.request.post("/api/demo/pipeline", data={"broken": True}, headers=REQUEST_MARK)
    assert broken.ok
    page.goto("/admin")

    told = (
        page.get_by_role("main")
        .locator(".callout")
        .filter(has_text="「変更の反映」が、失敗しました")
    )
    expect(told).to_be_visible()
    reasons = told.get_by_role("list", name="ネットワーク の失敗した理由")
    expect(reasons).to_contain_text("AnotherOperationInProgress")
    steps = told.locator("ol > li")
    expect(steps).to_have_count(3)
    expect(steps.nth(0)).to_contain_text("「基盤をデプロイする」を押す")
    expect(steps.nth(1)).to_contain_text("「基盤の設定」で直してから")
    expect(steps.nth(2).get_by_role("link", name="ひな形のリポジトリの Issue")).to_be_visible()
    # 進み具合は、最後のデプロイのまま（成功している）。
    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text("成功")
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    page.set_viewport_size({"width": 1280, "height": 800})

    # デプロイし直すと、案内は消える（あとの実行が、main の内容をまとめて適用する）。
    page.get_by_role("button", name="基盤をデプロイする").click()
    page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
        "button", name="デプロイを始める"
    ).click()
    expect(told).to_be_hidden(timeout=30_000)


@pytest.mark.req("FR-PRT-12")
def test_progress_tells_when_it_cannot_be_read_again(
    page: Page, sign_in: Any, browser_errors: list[str]
) -> None:
    """進み具合を読み直せない間は、止まって見える。読めていないことと、理由を出す。読めると、消える。"""
    sign_in("tanaka")
    busy = page.request.post("/api/demo/pipeline", data={"busy": True}, headers=REQUEST_MARK)
    assert busy.ok
    page.goto("/admin")
    page.get_by_role("button", name="基盤をデプロイする").click()
    page.get_by_role("dialog", name="基盤をデプロイしますか").get_by_role(
        "button", name="デプロイを始める"
    ).click()
    current = page.get_by_role("heading", name="いまのデプロイ")
    expect(current).to_be_visible()

    refused = {"detail": "GitHub に接続できませんでした。少し待って、もう一度お試しください。"}

    def unreachable(route: Any) -> None:
        route.fulfill(status=502, json=refused)

    told = page.get_by_role("main").get_by_role("status").filter(has_text="最新の状態を")
    page.route("**/api/platform/pipeline", unreachable)
    try:
        expect(told).to_contain_text("最新の状態を、読めていません", timeout=30_000)
        expect(told).to_contain_text("GitHub に接続できませんでした")
        expect(told).to_contain_text("前に読めたときの内容です")
        expect(told.get_by_role("button", name="もう一度読み込む")).to_be_visible()
        # 前に読めた進み具合は、消さない。
        expect(current).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
    finally:
        page.unroute_all(behavior="ignoreErrors")

    # 読めるようになると、知らせは消えて、続きが出る。
    expect(told).to_have_count(0, timeout=30_000)
    expect(page.get_by_role("heading", name="最後のデプロイ")).to_contain_text(
        "成功", timeout=60_000
    )
    assert any("502" in error for error in browser_errors)
    browser_errors.clear()


@pytest.mark.req("FR-PRT-12", "FR-CICD-09")
def test_administrator_also_deletes_what_normally_stays(
    page: Page, sign_in: Any, platform_state: Any
) -> None:
    """基盤をやめるとき。ログの書き出し先とチームも、同じボタンから消せること。"""
    sign_in("tanaka")
    page.goto("/admin")
    page.get_by_role("button", name="基盤を削除する").click()
    dialog = page.get_by_role("dialog", name="基盤を削除しますか")
    choice = dialog.get_by_role("checkbox", name="ふだんは残すものも消す")
    # 選ばなければ、残る。何が消えるかは、選ぶ前に読める。
    expect(choice).not_to_be_checked()
    expect(choice).to_have_accessible_description(re.compile("ログの書き出し先.*チームのグループ"))
    choice.check()
    dialog.get_by_role("textbox").fill("alz")
    dialog.get_by_role("button", name="削除を始める").click()

    main = page.get_by_role("main")
    expect(main.get_by_text("未デプロイ")).to_be_visible(timeout=30_000)
    progress = page.get_by_role("progressbar")
    expect(progress).to_have_attribute("aria-valuenow", str(DESTROY_ALL_STEPS))


@pytest.mark.req("FR-PRT-12")
def test_closing_the_question_starts_nothing(page: Page, sign_in: Any) -> None:
    sign_in("tanaka")
    page.goto("/admin")

    page.get_by_role("button", name="基盤を削除する").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox").fill("alz")
    dialog.get_by_role("button", name="やめる").click()

    expect(dialog).to_have_count(0)
    expect(page.get_by_role("main").get_by_text("デプロイ済み")).to_be_visible()
    expect(page.get_by_role("button", name="基盤を削除する")).to_be_enabled()


# サインインの画面（別のサイト）。期限が切れると、組み込み認証は、API とページへの要求を、
# ここへ転送する。
SIGN_IN = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"


def _expire_sign_in(page: Page, pattern: str = "**/api/**") -> None:
    """サインインの期限が切れた後の、組み込み認証の答えをまねる（302 でサインインの画面へ）。"""
    page.route(
        f"{SIGN_IN}*",
        lambda route: route.fulfill(content_type="text/html", body="<title>Sign in</title>"),
    )
    page.route(pattern, lambda route: route.fulfill(status=302, headers={"Location": SIGN_IN}))


@pytest.mark.req("FR-PRT-01", "FR-PRT-12")
def test_pressing_after_the_sign_in_expired_says_so(page: Page, sign_in: Any) -> None:
    """期限が切れた後に押しても、ブラウザーの英語の失敗（Failed to fetch）ではなく、
    何が起きたかが分かる。
    """
    sign_in("tanaka")
    page.goto("/admin")
    main = page.get_by_role("main")
    expect(main.get_by_text("デプロイ済み")).to_be_visible()

    _expire_sign_in(page, "**/api/platform/deploy")
    page.get_by_role("button", name="基盤をデプロイする").click()
    dialog = page.get_by_role("dialog", name="基盤をデプロイしますか")
    dialog.get_by_role("button", name="デプロイを始める").click()

    expect(dialog.get_by_role("alert")).to_contain_text("サインインの期限が切れています")
    expect(dialog.get_by_role("alert")).to_contain_text("まだ実行していません")
    expect(dialog).not_to_contain_text("Failed to fetch")
    # 押した操作のために、画面を読み込み直さない（何を押したかが分からなくなる）。
    expect(page).not_to_have_url(re.compile("login.microsoftonline.com"))
    dialog.get_by_role("button", name="やめる").click()
    expect(main.get_by_text("デプロイ済み")).to_be_visible()


@pytest.mark.req("FR-PRT-01")
def test_reading_after_the_sign_in_expired_goes_to_sign_in(page: Page, sign_in: Any) -> None:
    """期限が切れた後に読みに行くと、サインインの画面へ移る。古い内容のまま、止まらない。"""
    sign_in("tanaka")
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()

    _expire_sign_in(page)
    # ページの読み込みも、組み込み認証が、サインインの画面へ転送する。
    page.route(
        re.compile(r"^http://[^/]+/[^.]*$"),
        lambda route: (
            route.fulfill(status=302, headers={"Location": SIGN_IN})
            if route.request.resource_type == "document"
            else route.fallback()
        ),
    )
    page.get_by_role("link", name="台帳", exact=True).click()

    expect(page).to_have_url(re.compile(r"^https://login\.microsoftonline\.com/"))


@pytest.mark.req("FR-PRT-12", "FR-PRT-26")
def test_platform_waits_for_the_setup(page: Page, sign_in: Any, platform_state: Any) -> None:
    sign_in("tanaka")
    platform_state("setup")
    page.goto("/admin")

    # 初期設定が先に出て、基盤のデプロイは、まだ押せない。
    expect(page.get_by_role("heading", level=2).first).to_have_text("初期設定")
    expect(page.get_by_text("初期設定（GitHub との連携）が済むと")).to_be_visible()
    expect(page.get_by_role("button", name="基盤をデプロイする")).to_have_count(0)
