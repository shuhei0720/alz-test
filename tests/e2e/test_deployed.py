"""デプロイしたポータルを、画面から確かめる。

読み取り専用の CI 用の ID（`plan`）としてサインインする。この ID は、テナント全体の閲覧者なので、
基盤用と払い出しのサブスクリプションが、閲覧者として見える。人ではないので、基盤管理者にはなれない。

確かめるのは、見本のデータでは確かめられないこと。サインイン、権限の判定、Azure の読み取りが、
実物で動くこと。画面の操作そのものは、見本のデータで動かすほかのファイルが確かめる。
"""

from __future__ import annotations

import ipaddress
import re
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect

from alzkit import config, naming

REQUEST_MARK = {"x-alzportal-request": "1"}

pytestmark = [pytest.mark.deployed, pytest.mark.req("NFR-TST-07", "FR-CICD-12")]

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.req("FR-PRT-01", "FR-PRT-18")
def test_signed_in_identity_sees_the_subscriptions_it_can_read(page: Page) -> None:
    platform = config.load(REPO / "config")
    page.goto("/")

    expect(page.get_by_role("heading", level=1)).to_contain_text("こんにちは")
    cards = page.get_by_role("main").get_by_role("article")
    # 基盤用のサブスクリプションは、基盤をデプロイしていなくても、最上位の管理グループの下にある。
    expect(cards.filter(has_text=platform.subscriptions["management"])).to_have_count(1)
    expect(cards.filter(has_text=platform.subscriptions["management"])).to_contain_text("閲覧者")
    # CI 用の ID は、基盤管理者ではない。見本のデータの切り替えも出ない。
    expect(page.get_by_text("基盤管理者", exact=True)).to_have_count(0)
    expect(page.get_by_text("見本のデータで表示しています")).to_have_count(0)


@pytest.mark.req("FR-PRT-11")
def test_platform_state_is_read_from_azure(page: Page) -> None:
    page.goto("/")

    state = page.get_by_role("region", name="基盤の状態")
    expect(state).to_contain_text(config.load(REPO / "config").profile)
    # 基盤のデプロイや削除の最中に動くこともある。4 つの状態のどれでもよい。
    expect(state).to_contain_text(re.compile("デプロイ済み|未デプロイ|デプロイ中|削除中"))


@pytest.mark.req("FR-PRT-20", "FR-PRT-21", "FR-PRT-25")
def test_diagram_is_drawn_from_azure(page: Page) -> None:
    platform = config.load(REPO / "config")
    page.goto("/diagram")
    picture = page.get_by_role("region", name="階層の図")

    # 最上位の管理グループは、常設部分にある。基盤をデプロイしていなくても、実物を読める。
    groups = picture.get_by_role("button", name=re.compile("^管理グループ"))
    expect(groups.first).to_contain_text(platform.root_id)
    expect(groups.first).to_contain_text("正常")
    # その下は、設定にあるものを、あってもなくても描く（なければ「未デプロイ」）。
    expect(groups.nth(1)).to_contain_text(
        re.compile("正常|未デプロイ|デプロイ中|削除中|差分あり|失敗")
    )
    # 閲覧者として見えるサブスクリプションが、図に出る。
    expect(
        picture.get_by_role("button", name=re.compile("^サブスクリプション 管理用"))
    ).to_be_visible()

    found = page.request.get("/api/diagram").json()
    assert [view["key"] for view in found["views"]] == ["hierarchy", "network", "stacks"]
    # もとになった実行へのリンクは、基盤管理者にだけ返す。
    assert all(element["url"] == "" for element in found["elements"])

    # production だけの部品は、切り替え項目で有効なときだけ描く。
    firewalls = [element for element in found["elements"] if element["kind"] == "firewall"]
    assert len(firewalls) == (len(platform.regions) if platform.toggles["firewall"] else 0)
    # 基盤のデプロイや削除の最中に動くこともある。その間は、まだないか、作りかけで IP がない。
    # ファイアウォールのプライベート IP は、AzureFirewallSubnet の 5 番目のアドレス。
    ready = [element for element in firewalls if element["state"] == "ok"]
    assert all(element["detail"].endswith(".4") for element in ready)


@pytest.mark.req("FR-PRT-14", "FR-PRT-15", "FR-PRT-16", "FR-PRT-11")
def test_costs_and_findings_are_read_from_azure(page: Page) -> None:
    """費用、配賦、スコア、非準拠、推奨事項を、ポータルの ID で Azure から読める。

    費用は、裏で読む（Azure が、問い合わせの回数を絞るため）。読み終わるまで「集計中」になる。
    ポータルの ID へのロールが効く前に読むと失敗になり、ポータルは 10 分おいて読み直す。
    """
    platform = config.load(REPO / "config")
    management = platform.subscriptions["management"]
    if not page.request.get("/api/session").json()["platform"]["deployed"]:
        # 基盤がない間は、費用と準拠を出さない。
        assert page.request.get("/api/insights").json() == {}
        assert page.request.get("/api/costs").status == 409
        assert page.request.get(f"/api/subscriptions/{management}/costs").status == 409
        return

    deadline = time.monotonic() + 1500
    while True:
        allocation = page.request.get("/api/costs").json()
        if allocation["state"] == "ready" or time.monotonic() >= deadline:
            break
        time.sleep(15)

    # 基盤の費用には、階層の外にある常設部分用のサブスクリプションも入る。
    assert allocation["state"] == "ready"
    counted = {row["name"] for row in allocation["platform"]["subscriptions"]}
    assert "管理用" in counted
    if platform.control_plane_subscription_id not in platform.subscriptions.values():
        assert "常設部分用" in counted
    # 配賦額を足すと、基盤の費用になる。返るのは、この ID が見られる払い出しの分だけ。
    # 作ったばかりのサブスクリプションは、権限が効くまで、この ID には見えないので、
    # 見えている分の割合を掛けて比べる（すべて見えていれば、割合は 1）。丸めの分だけ、ずれる。
    if allocation["rule"] != "none":
        rows = allocation["rows"]
        seen = sum(row["share"] for row in rows)
        shared = sum(row["allocated"] for row in rows)
        assert shared == pytest.approx(
            allocation["platform"]["total"] * seen, abs=max(1, len(rows))
        )

    costs = page.request.get(f"/api/subscriptions/{management}/costs").json()
    assert costs["state"] == "ready"
    assert costs["currency"] == allocation["currency"]
    assert len(costs["days"]) >= 1
    summary = page.request.get("/api/insights").json()[management]
    assert summary["cost"]["state"] == "ready"
    assert {"score", "high", "noncompliant", "advisor"} <= set(summary)
    for kind, key in (
        ("security", "recommendations"),
        ("compliance", "groups"),
        ("advisor", "recommendations"),
    ):
        found = page.request.get(f"/api/subscriptions/{management}/{kind}")
        assert found.status == 200, kind
        assert isinstance(found.json()[key], list), kind

    page.goto(f"/subscriptions/{management}")
    tiles = page.get_by_role("list", name="要約")
    expect(tiles).to_contain_text("今月の費用")
    expect(tiles).not_to_contain_text("集計中")
    expect(page.get_by_role("figure").first).to_be_visible()


@pytest.mark.req("FR-PRT-28")
def test_addresses_are_read_from_the_network_manager(page: Page) -> None:
    """アドレスのプール、使用量と空き、割り当てを、ポータルの ID で IPAM から読める。

    使用量を読む操作は、閲覧者のロールに入らない。ポータルの ID には、その操作だけのロールを
    割り当てている。ロールが効く前に読むと読めないので、間を空けて確かめ直す。
    """
    platform = config.load(REPO / "config")
    if not page.request.get("/api/session").json()["platform"]["deployed"]:
        # 基盤がない間は、アドレスを出さない。
        assert page.request.get("/api/addresses").status == 409
        return

    shared = naming.platform_resources(platform)["network_regions"]
    # ハブは、基盤の VNet。だれにでも見せる。
    hubs = {resources["hub_virtual_network_id"].lower() for resources in shared.values()}
    deadline = time.monotonic() + 900
    while True:
        found = page.request.get("/api/addresses")
        view = found.json() if found.status == 200 else {"pools": [], "allocations": []}
        pools = {pool["name"]: pool for pool in view["pools"]}
        # 基盤のデプロイの最中に動くこともある。プールがあるなら、ハブができるまで待つ。
        built = not pools or hubs <= {item["id"].lower() for item in view["allocations"]}
        if (found.status == 200 and built) or time.monotonic() >= deadline:
            break
        time.sleep(30)
    assert found.status == 200, found.text()
    page.goto("/addresses")
    if not pools:
        # 基盤のうち、ネットワークがまだない（デプロイや削除の途中）。
        expect(page.get_by_text("アドレスのプールが、まだありません")).to_be_visible()
        return

    # プールの範囲は、設定から決まる。数字は IPAM が返す。
    for region, resources in shared.items():
        wanted = resources["ipam_pools"]["landingzones"]
        pool = pools[wanted["id"].rsplit("/", 1)[1]]
        assert pool["prefixes"] == [wanted["address_prefix"]]
        assert pool["total"] == ipaddress.ip_network(wanted["address_prefix"]).num_addresses
        assert 0 < pool["allocated"] + pool["available"] <= pool["total"]
        assert view["regions"][region]["available"] == pool["available"]
    assert built

    room = page.get_by_role("list", name="リージョンごとの空き").get_by_role("listitem")
    expect(room).to_have_count(len(shared))
    vnets = page.get_by_role("table", name="割り当て済みの VNet")
    expect(vnets.get_by_role("row").filter(has_text="-hub-")).to_have_count(len(shared))


@pytest.mark.req("FR-PRT-10")
def test_documents_come_with_the_release(page: Page) -> None:
    page.goto("/docs")

    page.get_by_role("region", name="利用者ガイド").get_by_role(
        "link", name=re.compile("ポータルの使い方")
    ).click()
    expect(page.get_by_role("article")).to_contain_text("GUIDE-001")
    page.goto("/docs/DES-007")
    # 図を描く部品も、配布物から読める（ポータルのセキュリティの設定に反しない）。
    expect(page.locator(".diagram svg").first).to_be_visible()


@pytest.mark.req("NFR-SEC-01", "FR-PRT-26")
def test_portal_reaches_the_key_vault_with_its_own_identity(page: Page) -> None:
    """初期設定がどこまで済んでいるかを、キーコンテナーと GitHub から読める。

    読めないときは `unknown` になる。ポータルの ID へのロールが効くまで、数分かかることがある。
    ポータルは、状態を 1 分覚えているので、間を空けて確かめ直す。
    """
    deadline = time.monotonic() + 600
    while True:
        state = page.request.get("/api/session").json()["platform"]["github_app"]
        if state != "unknown" or time.monotonic() >= deadline:
            break
        time.sleep(30)

    assert state in ("none", "created", "installed", "lost")


@pytest.mark.req("FR-PRT-26")
def test_identity_that_is_not_an_administrator_cannot_set_up(page: Page) -> None:
    page.goto("/admin")

    expect(page.get_by_text("基盤管理者だけが使えます")).to_be_visible()
    assert page.request.get("/api/setup").status == 403
    assert page.request.post("/api/setup/github-app", headers=REQUEST_MARK).status == 403


@pytest.mark.req("FR-PRT-12")
def test_identity_that_is_not_an_administrator_cannot_deploy_or_destroy(page: Page) -> None:
    root_id = config.load(REPO / "config").root_id

    assert page.request.get("/api/platform/pipeline").status == 403
    assert page.request.post("/api/platform/deploy", data={}, headers=REQUEST_MARK).status == 403
    destroy = page.request.post(
        "/api/platform/destroy", data={"confirm": root_id}, headers=REQUEST_MARK
    )
    assert destroy.status == 403
    # 基盤の状態の中の「動いているもの」は、だれにでも返す（GitHub に聞けなければ、ない扱い）。
    assert "operation" in page.request.get("/api/session").json()["platform"]


@pytest.mark.req("FR-PRT-17")
def test_notices_are_read_from_the_records_and_run_only_by_administrators(page: Page) -> None:
    """お知らせは、ポータルの記録から読める。定期通知の設定と実行は、基盤管理者だけ。"""
    found = page.request.get("/api/notices")
    assert found.ok, found.text()
    assert set(found.json()) == {"checked_at", "notices"}
    assert page.request.get("/api/platform/notifications").status == 403
    run = page.request.post("/api/platform/notifications/run", data={}, headers=REQUEST_MARK)
    assert run.status == 403
    mail = page.request.post(
        "/api/platform/notifications/test-mail",
        data={"to": "ops@example.com"},
        headers=REQUEST_MARK,
    )
    assert mail.status == 403


@pytest.mark.req("FR-PRT-29", "FR-IAM-07")
def test_teams_are_read_from_entra_and_outsiders_change_nothing(page: Page) -> None:
    """チームは、ポータルの ID が Graph で読む。チームの外の ID には見えず、変えられない。"""
    found = page.request.get("/api/teams")
    # Graph を読めなければ 502 になる。CI 用の ID は、どのチームの管理者でもメンバーでもない。
    assert found.ok, found.text()
    assert found.json() == []
    for name in config.read_teams(REPO / "config"):
        assert page.request.get(f"/api/teams/{name}").status == 404
        add = page.request.post(
            f"/api/teams/{name}/members",
            data={"id": "00000000-0000-0000-0000-000000000000"},
            headers=REQUEST_MARK,
        )
        assert add.status == 404


def test_requests_without_a_token_are_sent_to_sign_in(page: Page, base_url: str) -> None:
    anonymous = page.context.browser.new_context()
    try:
        response = anonymous.request.get(f"{base_url}/api/session", max_redirects=0)
    finally:
        anonymous.close()

    assert response.status in (302, 401)


@pytest.mark.req("FR-PRT-36", "FR-PRT-01")
def test_nothing_opens_without_signing_in(base_url: str) -> None:
    """画面も、画面のファイルも、学習資料も、API も、サインインが要る。"""
    with httpx.Client(base_url=base_url, follow_redirects=False, timeout=60) as anonymous:
        for path in ("/", "/learn/", "/media/consult.gif", "/favicon.svg", "/api/session"):
            assert anonymous.get(path).status_code in (302, 401), path
