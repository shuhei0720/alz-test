"""紹介ページと、初期設定の画面。偽の GitHub と Azure（tests/setup_world.py）で、最後まで進める。

画面も作業（alzsetup.session）も本物で、GitHub のブランチを通した暗号のやり取りも、そのまま動かす。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from alzkit.paths import RepoPaths
from tests.e2e.conftest import REPO
from tests.setup_world import REPOSITORY, SECTION, SUBSCRIPTIONS, World


@pytest.fixture(autouse=True)
def missing_files(browser_errors: list[str]) -> Iterator[None]:
    """作業がまだ書いていないものと、終わって消したものは、404 が正しい。"""
    yield
    browser_errors[:] = [text for text in browser_errors if "status of 404" not in text]


def _open(page: Page, site: str, case: str = "") -> World:
    world = World(RepoPaths(REPO), pace=0.1, case=case)
    world.site = site
    world.browser(page)
    page.goto(f"{site}/setup.html")
    return world


def _connect_repository(page: Page) -> None:
    page.get_by_role("button", name="GitHub App を作る").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="GitHub で入れる").click()
    page.get_by_role("link", name="Install").click()
    page.get_by_role("button", name=re.compile("を使う$")).click()


def _protect(page: Page) -> None:
    page.get_by_role("button", name="GitHub で始める").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="Install").click()
    expect(page.get_by_text("main を保護しました")).to_be_visible()


def _rules(world: World) -> list[dict[str, Any]]:
    return [{key: rule[key] for key in rule if key != "id"} for rule in world.rulesets]


MAIN_RULES = json.loads((REPO / ".github/rulesets/main.json").read_text(encoding="utf-8"))
LEFT = "element => element.getBoundingClientRect().left"


def _sign_in(page: Page) -> None:
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    with page.expect_popup():
        page.get_by_role("link", name="Microsoft の画面を開く").click()


BILLING = "新しいサブスクリプションの請求先"
DOMAIN = "ポータルから作るアカウントのドメイン"


def _choose_settings(page: Page) -> None:
    """選ぶまで進めないものを、選ぶ。ドメインは、選んでいなければ「使わない」にする。"""
    _choose_subscriptions(page)
    domain = page.get_by_label(DOMAIN)
    if domain.input_value() == "unset":
        domain.select_option(value="")


def _choose_subscriptions(page: Page) -> None:
    ids = {name: key for key, name in SUBSCRIPTIONS.items()}
    subscriptions = page.get_by_role("group", name="サブスクリプション")
    for role, name in {
        "ポータルとパイプライン": "contoso-portal",
        "管理": "contoso-management",
        "接続": "contoso-connectivity",
        "セキュリティ": "contoso-security",
    }.items():
        subscriptions.get_by_label(role, exact=True).select_option(value=ids[name])


def _run(page: Page) -> None:
    page.get_by_role("button", name="確かめて、次へ").click()
    page.get_by_role("button", name="実行する").click()


@pytest.mark.req("FR-SET-01", "FR-SET-02", "FR-SET-04", "FR-SET-06")
def test_setup_from_the_introduction_to_the_portal(page: Page, site: str) -> None:
    world = _open(page, site)
    page.goto(site)
    page.get_by_role("banner").get_by_role("link", name="はじめる").click()
    _connect_repository(page)
    _sign_in(page)

    # 選び忘れは、送る前に、その場所で知らせる。
    page.get_by_role("button", name="確かめて、次へ").click(timeout=30_000)
    expect(page.get_by_text("直すところがあります")).to_be_visible(timeout=30_000)

    _choose_settings(page)

    # リージョンは、実物で確かめた組だけ（見本の Azure には、ほかのリージョンもある）。
    values = "(select) => [...select.options].map((option) => option.value).filter(Boolean)"
    assert page.get_by_label("主リージョン").evaluate(values) == ["japaneast"]
    second = page.get_by_label("2 つ目のリージョンも使う")
    second.check()
    assert page.get_by_label("副リージョン").evaluate(values) == ["japanwest"]
    second.uncheck()

    _run(page)
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)
    expect(page.get_by_role("link", name="ポータルを開く")).to_have_attribute(
        "href", re.compile("^https://ca-alz-portal")
    )
    assert world.committed
    # 終わったら、鍵をブラウザーに残さない。
    kept = page.evaluate("localStorage.getItem('alzsetup')")
    assert "PRIVATE KEY" not in kept and '"keys"' not in kept

    # 別の環境の初期設定を間違えて始めても、戻れる。
    page.get_by_role("button", name="別の環境の初期設定を始める").click()
    expect(page.get_by_text("はじめる前に、用意するもの")).to_be_visible()
    page.reload()
    page.get_by_role("button", name="前の画面に戻る").click()

    # 続けて、main を保護する。
    page.get_by_role("link", name="main を保護する").click()
    _protect(page)
    assert _rules(world) == [MAIN_RULES]
    expect(page.get_by_role("link", name="ポータルを開く")).to_have_attribute(
        "href", re.compile("^https://ca-alz-portal")
    )


@pytest.mark.req("FR-SET-06")
def test_main_is_protected_with_a_throwaway_app(page: Page, site: str) -> None:
    """ポータルの「管理」から開いたとき。終わると、App は外れ、鍵は残らない。何度しても同じ。"""
    world = _open(page, site)
    for _ in range(2):
        page.goto("about:blank")
        page.goto(f"{site}/protect.html#{REPOSITORY.owner}/{REPOSITORY.repository}")
        _protect(page)
        assert _rules(world) == [MAIN_RULES]
        assert not world.installed
        assert "PRIVATE KEY" not in page.evaluate("sessionStorage.getItem('alzprotect')")
    expect(page.get_by_role("link", name="GitHub の画面で消す")).to_have_attribute(
        "href", re.compile("/organizations/contoso-sample/settings/apps/alz-protect-.+/advanced$")
    )


@pytest.mark.req("FR-SET-06")
def test_protection_can_be_tried_again(page: Page, site: str) -> None:
    """違うリポジトリに入れたら、そこには何もせずに、入れ直してもらう。"""
    world = _open(page, site)
    page.goto(f"{site}/protect.html")
    expect(page.get_by_text("保護するリポジトリが、分かりません")).to_be_visible()

    page.goto("about:blank")
    page.goto(f"{site}/protect.html#{REPOSITORY.owner}/another")
    page.get_by_role("button", name="GitHub で始める").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="Install").click()
    expect(page.get_by_role("alert")).to_contain_text("contoso-sample/another に入っていません")
    page.get_by_role("button", name="もう一度試す").click()
    expect(page.get_by_role("alert")).to_contain_text("contoso-sample/another に入っていません")
    expect(page.get_by_role("link", name="GitHub で入れる")).to_be_visible()
    assert not world.rulesets


@pytest.mark.req("FR-SET-04")
def test_work_continues_while_the_page_is_closed(page: Page, site: str) -> None:
    """閉じて開き直すと、続きから見られる。閉じている間に終わっていれば、ポータルへ案内する。"""
    world = _open(page, site)
    _connect_repository(page)
    _sign_in(page)
    _choose_settings(page)
    page.reload()
    _choose_settings(page)
    _run(page)
    expect(page.get_by_text("常設部分を作る")).to_be_visible(timeout=30_000)
    page.goto("about:blank")
    for _ in range(300):
        if world.runs[0]["status"] == "completed":
            break
        page.wait_for_timeout(100)
    page.goto(f"{site}/setup.html")
    expect(page.get_by_role("link", name="ポータルを開く")).to_have_attribute(
        "href", re.compile("^https://ca-alz-portal"), timeout=30_000
    )


@pytest.mark.req("FR-SET-04")
def test_stopped_work_is_started_again(page: Page, site: str) -> None:
    """GitHub の側で作業が止まったら、同じ GitHub App とリポジトリで、始め直せる。"""
    world = _open(page, site)
    _connect_repository(page)
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    world.stop()
    page.get_by_role("button", name="もう一度始める").click(timeout=30_000)
    _sign_in(page)
    expect(page.get_by_role("button", name="確かめて、次へ")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-SET-06")
def test_work_that_never_starts_tells_where_to_look(page: Page, site: str) -> None:
    """作業が始まらないまま待ち続けない。確かめる場所と、始め直すボタンを出す。"""
    page.clock.install()
    world = _open(page, site, case="queued")
    _connect_repository(page)
    expect(page.get_by_text("作業の準備をしています")).to_be_visible()
    expect(page.get_by_text("作業が、まだ始まりません")).to_have_count(0)

    page.clock.fast_forward("05:01")

    late = page.get_by_role("alert").filter(has_text="作業が、まだ始まりません")
    expect(late).to_contain_text("「Setup」の実行があるかを確かめてください")
    actions = late.get_by_role("link", name="リポジトリの Actions（GitHub）")
    expect(actions).to_have_attribute(
        "href",
        f"https://github.com/{REPOSITORY.owner}/{REPOSITORY.repository}/actions/workflows/setup.yaml",
    )
    # 始め直すと、順番待ちの実行があることを知らせて、止めて始め直すかを聞く。
    late.get_by_role("button", name="もう一度始める").click()
    expect(page.get_by_text("前に始めた「Setup」が、まだ動いています")).to_be_visible()
    assert [run["status"] for run in world.runs] == ["queued"]


def test_earlier_run_is_stopped_only_when_asked(page: Page, site: str) -> None:
    world = _open(page, site)
    _connect_repository(page)
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    # 途中のものを忘れたブラウザー（別の端末など）から、もう一度始める。
    page.evaluate("localStorage.clear()")
    page.reload()
    _connect_repository(page)
    expect(page.get_by_text("前に始めた「Setup」が、まだ動いています")).to_be_visible()
    assert [run["status"] for run in world.runs] == ["in_progress"]
    page.get_by_role("button", name="止めて、始め直す").click()
    expect(page.get_by_text("SAMPLE123")).to_be_visible(timeout=30_000)
    assert [run["status"] for run in world.runs] == ["in_progress", "completed"]


@pytest.mark.req("FR-SET-04")
def test_person_merges_the_settings_when_main_is_protected(page: Page, site: str) -> None:
    """保護された main には、直接は書けない。PR を作る画面へ案内し、マージを待つ。"""
    _open(page, site, "protected")
    _connect_repository(page)
    _sign_in(page)
    _choose_settings(page)
    _run(page)
    ask = page.get_by_text("プル リクエストを作ってください", exact=True)
    expect(ask).to_be_visible(timeout=60_000)
    with page.expect_popup() as opened:
        page.get_by_role("link", name="プル リクエストを作る").click()
    opened.value.get_by_role("link", name="Merge pull request").click()
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)


@pytest.mark.req("FR-SET-02")
def test_billing_scope_and_domain_are_not_left_unchosen(page: Page, site: str) -> None:
    """「使わない」が既定だと、気づかずに進んで、後で新しいサブスクリプションを作れない。"""
    _open(page, site)
    _connect_repository(page)
    _sign_in(page)
    _choose_subscriptions(page)
    # 1 つしかない請求先は、はじめから選んである。
    expect(page.get_by_label(BILLING)).to_have_value(SECTION)
    domain = page.get_by_label(DOMAIN)
    expect(domain.locator("option:checked")).to_have_text("選んでください")
    page.get_by_role("button", name="確かめて、次へ").click()
    expect(page.get_by_text("直すところがあります")).to_be_visible(timeout=30_000)
    field = page.locator(".form__field").filter(has=domain)
    expect(field.locator(".form__error")).to_have_text("選んでください")
    expect(page.get_by_role("button", name="実行する")).to_have_count(0)
    # 「使わない」も、選んだことになる。選んだ後は、選んでいない状態に戻せない。
    domain.select_option(value="")
    expect(domain.get_by_role("option", name="選んでください")).to_have_count(0)
    page.get_by_role("button", name="確かめて、次へ").click()
    expect(page.get_by_role("button", name="実行する")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-SET-04")
def test_settings_are_chosen_again_after_a_failure(page: Page, site: str) -> None:
    """やり直しても通らない答えは、前の答えを残したまま、選び直せる。"""
    _open(page, site, "refused")
    _connect_repository(page)
    _sign_in(page)
    _choose_settings(page)
    billing = page.get_by_label("新しいサブスクリプションの請求先")
    billing.select_option(value=SECTION)
    _run(page)
    expect(page.get_by_text("請求先の所有者が要ります")).to_be_visible(timeout=60_000)
    # スマホの幅では、段の状態を、名前の下に出す（番号の細い列に落とさない）。
    page.set_viewport_size({"width": 390, "height": 800})
    step = page.get_by_role("listitem").filter(has_text="常設部分を作る")
    name = step.get_by_text("常設部分を作る")
    state = step.get_by_text("止まりました", exact=True)
    assert state.evaluate(LEFT) == name.evaluate(LEFT)
    page.get_by_role("button", name="設定を選び直す").click()
    expect(billing).to_have_value(SECTION, timeout=30_000)
    billing.select_option(value="")
    _run(page)
    expect(page.get_by_text("ポータルができました")).to_be_visible(timeout=60_000)


@pytest.mark.req("FR-SET-02")
def test_person_chooses_the_tenant(page: Page, site: str) -> None:
    _open(page, site, "tenants")
    _connect_repository(page)
    _sign_in(page)
    page.get_by_role("button", name="Fabrikam").click(timeout=30_000)
    expect(page.get_by_text("Fabrikam にサインインしています")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-SET-02")
def test_personal_account_is_told_why_it_signs_in_twice(page: Page, site: str) -> None:
    """個人の Microsoft アカウント。テナントに向けた 2 回目のコードに、理由を添える。"""
    _open(page, site, "personal")
    _connect_repository(page)
    _sign_in(page)
    again = page.get_by_text("もう一度、サインインしてください")
    expect(again).to_be_visible(timeout=30_000)
    expect(page.get_by_text("Contoso は、このテナントに向けたサインイン")).to_be_visible()
    expect(page.get_by_text("SAMPLE456")).to_be_visible()
    with page.expect_popup():
        page.get_by_role("link", name="Microsoft の画面を開く").click()
    signed_in = page.get_by_text("見本 個人（someone@outlook.example）で、Contoso にサインイン")
    expect(signed_in).to_be_visible(timeout=30_000)
    expect(again).to_be_hidden()
    # 届かないユーザー名（…#EXT#…）も、申し込みのときのアドレスも、通知先に入れない。
    expect(page.get_by_label("通知先のメールアドレス")).to_have_value("", timeout=30_000)


@pytest.mark.req("FR-SET-02")
def test_person_writes_the_tenant_when_it_cannot_be_decided(page: Page, site: str) -> None:
    _open(page, site, "lost")
    _connect_repository(page)
    _sign_in(page)
    told = page.get_by_role("alert").filter(has_text="使うテナントを決められませんでした")
    expect(told).to_be_visible(timeout=30_000)
    # テナントを書く欄は、はじめから開いている。
    page.get_by_label("テナント（分かるときだけ）").fill("contoso.onmicrosoft.com")
    page.get_by_role("button", name="新しいコードを出す").click()
    expect(page.get_by_text("SAMPLE456")).to_be_visible(timeout=30_000)
    with page.expect_popup():
        page.get_by_role("link", name="Microsoft の画面を開く").click()
    expect(page.get_by_text("にサインインしています")).to_be_visible(timeout=30_000)


@pytest.mark.req("FR-SET-02", "FR-PRT-19")
def test_setup_speaks_english_on_a_phone(page: Page, site: str) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    _open(page, site)
    page.get_by_label("表示する言語").select_option("en")
    expect(page.get_by_role("heading", name="Azure Landing Zones setup")).to_be_visible()
    page.get_by_role("button", name="Create the GitHub App").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="Install on GitHub").click()
    page.get_by_role("link", name="Install").click()
    page.get_by_role("button", name=re.compile("^Use ")).click()
    expect(page.get_by_role("link", name="Open the Microsoft page")).to_be_visible(timeout=30_000)
    # 横にはみ出さない。
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
