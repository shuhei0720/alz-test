from __future__ import annotations

import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from alzkit import amba, config, naming
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal.api.common import Services
from alzportal.app import create_app
from alzportal.auth import PRINCIPAL_HEADER, encode_principal
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import PACE, DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.directory import Directory
from alzportal.github import GitHubError

from .conftest import sign_in

SALES = "aaaaaaaa-0000-4000-8000-000000000001"


@pytest.mark.req("FR-PRT-01")
def test_session_describes_the_person_and_the_platform(
    client: TestClient, platform: Platform
) -> None:
    session = sign_in(client, "tanaka").get("/api/session").json()

    assert session["user"] == {"name": "田中 恵", "email": "tanaka@example.com", "admin": True}
    assert session["platform"]["deployed"] is True
    assert session["platform"]["root_id"] == platform.root_id
    assert session["demo"]["persona"] == "tanaka"


@pytest.mark.req("FR-PRT-11")
def test_portal_opens_while_azure_cannot_be_read(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Azure が読めなくても、枠は開く。基盤があるかは、最後に読めたときのまま。"""
    sign_in(client, "tanaka")
    assert client.get("/api/session").json()["platform"]["azure_readable"] is True

    def unreadable() -> list[Any]:
        asked = httpx.Request("POST", "https://management.azure.com/x/resources")
        raise ArmError(httpx.Response(503, json={"error": {"code": "Unavailable"}}, request=asked))

    monkeypatch.setattr(services.directory, "groups", unreadable)

    found = client.get("/api/session")

    assert found.status_code == 200
    assert found.json()["platform"]["azure_readable"] is False
    assert found.json()["platform"]["deployed"] is True

    # つながらないとき（応答がない）も、同じ。
    def unreachable() -> list[Any]:
        raise httpx.ConnectError("x")

    monkeypatch.setattr(services.directory, "groups", unreachable)
    assert client.get("/api/session").json()["platform"]["azure_readable"] is False


@pytest.mark.req("FR-PRT-18")
def test_subscriptions_follow_the_person(client: TestClient) -> None:
    sato = sign_in(client, "sato").get("/api/subscriptions").json()
    yamada = sign_in(client, "yamada").get("/api/subscriptions").json()

    assert {item["display_name"]: item["level"] for item in sato} == {
        "営業ポータル": "owner",
        "データ分析基盤": "reader",
    }
    assert [item["can_request"] for item in sato if item["id"] == SALES] == [True]
    assert yamada == []


def _deployed(services: Services, *, through_sign_in: bool) -> TestClient:
    """デプロイ先と同じ組み立て。サインインした人の情報を、組み込み認証のヘッダーから読む。

    組み込み認証（同じレプリカの中のサイドカー）からの接続は、相手のアドレスが、自分のアドレスと同じ。
    """
    app = create_app(replace(services, principal_header=Services.principal_header))
    return TestClient(app, client=("testserver" if through_sign_in else "203.0.113.7", 50000))


@pytest.mark.req("FR-PRT-01")
def test_without_sign_in_nothing_is_answered(services: Services) -> None:
    client = _deployed(services, through_sign_in=True)

    for path in ("/api/session", "/api/subscriptions", "/api/docs", "/api/docs/DES-007"):
        assert client.get(path).status_code == 401

    header = encode_principal(BY_KEY["sato"].principal)
    assert client.get("/api/session", headers={PRINCIPAL_HEADER: header}).status_code == 200


@pytest.mark.req("FR-PRT-01", "NFR-SEC-01")
def test_identity_header_is_ignored_unless_it_came_through_sign_in(services: Services) -> None:
    """組み込み認証を通らずに届いたリクエストは、ヘッダーを付けていても、だれでもない。

    組み込み認証がまだない・外されたときや、同じ環境のほかのアプリから直接届いたときに、
    ヘッダーを偽って別の人（基盤管理者を含む）になりすませないこと。
    """
    client = _deployed(services, through_sign_in=False)
    header = encode_principal(BY_KEY["tanaka"].principal)

    for path in ("/api/session", "/api/subscriptions", "/api/docs"):
        assert client.get(path, headers={PRINCIPAL_HEADER: header}).status_code == 401


def test_health_needs_no_sign_in(services: Services) -> None:
    client = _deployed(services, through_sign_in=False)

    assert client.get("/healthz").json() == {"status": "ok"}


def test_requests_that_change_state_need_the_mark(services: Services) -> None:
    """ほかのサイトから送らせたリクエストを通さない。"""
    client = TestClient(create_app(services))

    response = client.post("/api/demo/state", json={"state": "none"})

    assert response.status_code == 403
    assert client.get("/api/session").json()["platform"]["deployed"] is True


@pytest.mark.req("FR-PRT-11")
def test_demo_state_switches_the_platform(client: TestClient) -> None:
    assert client.post("/api/demo/state", json={"state": "none"}).status_code == 200
    assert client.get("/api/session").json()["platform"]["deployed"] is False
    # 基盤がなくても、文書は見られる。
    assert client.get("/api/docs/DES-007").status_code == 200

    assert client.post("/api/demo/state", json={"state": "うそ"}).status_code == 400


def test_demo_controls_exist_only_in_demo(services: Services) -> None:
    client = TestClient(
        create_app(replace(services, demo=None)), headers={"x-alzportal-request": "1"}
    )

    assert client.post("/api/demo/state", json={"state": "none"}).status_code in {404, 405}
    assert client.get("/api/session").json()["demo"] is None


@pytest.mark.req("FR-PRT-10")
def test_documents_are_listed_read_and_searched(client: TestClient) -> None:
    index = client.get("/api/docs").json()
    document = client.get("/api/docs/DES-007").json()
    found = client.get("/api/docs/search", params={"q": "Key Vault"}).json()

    assert any(entry["id"] == "DES-007" for entry in index)
    assert document["markdown"].lstrip().startswith("# ")
    assert found and "snippet" in found[0]
    assert client.get("/api/docs/DES-999").status_code == 404


def test_unknown_api_path_is_not_a_screen(client: TestClient) -> None:
    response = client.get("/api/nowhere")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_answers_carry_security_headers(client: TestClient) -> None:
    api = client.get("/api/session")
    screen = client.get("/")

    for response in (api, screen):
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
    assert api.headers["cache-control"] == "no-store"


def test_screens_fall_back_to_the_same_page(client: TestClient) -> None:
    """画面の中の URL は、どれも同じ index.html を返す。画面の側が行き先を決める。"""
    for path in ("/", "/docs", "/docs/DES-007", "/nowhere"):
        response = client.get(path)
        assert response.status_code == 200
        assert "画面" in response.text
        assert response.headers["cache-control"] == "no-cache"

    assert "console.log" in client.get("/assets/app.js").text
    assert client.get("/favicon.svg").text == "<svg/>"


def test_recordings_are_served_as_files(client: TestClient, screens: Path) -> None:
    (screens / "media").mkdir()
    (screens / "media" / "consult.gif").write_bytes(b"GIF89a")

    assert client.get("/media/consult.gif").content == b"GIF89a"
    # ほかのディレクトリは、画面に戻す。
    assert "<title>画面</title>" in client.get("/media").text


@pytest.mark.req("FR-PRT-36")
def test_course_is_one_of_the_screens(client: TestClient) -> None:
    """学習資料は、画面（React）の 1 つ。サインインは、組み込み認証が求める（stacks/portal）。"""
    for path in ("/learn", "/learn/", "/learn/LRN-001"):
        response = client.get(path)
        assert "<title>画面</title>" in response.text
        assert response.headers["cache-control"] == "no-cache"


def test_files_outside_the_screens_are_not_served(client: TestClient, screens: Path) -> None:
    (screens.parent / "secret.txt").write_text("見せないもの", encoding="utf-8")

    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
        assert "見せないもの" not in client.get(path).text


def test_api_only_when_there_are_no_screens(services: Services) -> None:
    client = TestClient(create_app(replace(services, static_dir=None)))

    assert client.get("/api/session").status_code == 200
    assert client.get("/").status_code == 404


def test_azure_that_cannot_be_reached_is_reported_as_such(
    services: Services, platform: Platform
) -> None:
    """つながらないときは、応答がない。素の 500 にしない。"""

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("内部のホスト名", request=request)

    arm = ArmClient(
        DemoCredential(),
        transport=httpx.MockTransport(unreachable),
        sleep=lambda seconds: None,
    )
    broken = replace(services, directory=Directory(platform, arm, dict))
    client = TestClient(create_app(broken), raise_server_exceptions=False)

    response = client.get("/api/subscriptions")

    assert response.status_code == 502
    assert "内部のホスト名" not in response.text
    assert "Azure につなげませんでした" in response.json()["detail"]


def test_azure_failure_does_not_leak_details(services: Services, platform: Platform) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403, json={"error": {"code": "AuthorizationFailed", "message": "内部の ID を含む文"}}
        )

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(refuse))
    broken = replace(services, directory=Directory(platform, arm, dict))
    client = TestClient(create_app(broken), raise_server_exceptions=False)

    response = client.get("/api/subscriptions")

    assert response.status_code == 502
    assert "内部の ID" not in response.text
    assert "Azure から読み取れませんでした" in response.json()["detail"]


@pytest.mark.req("FR-PRT-26")
def test_only_administrators_reach_the_setup(client: TestClient) -> None:
    sign_in(client, "sato")

    assert client.get("/api/setup").status_code == 403
    assert client.post("/api/setup/github-app", json={}).status_code == 403
    callback = client.get("/setup/github/callback?code=demo-code&state=x", follow_redirects=False)
    assert callback.status_code == 403


@pytest.mark.req("FR-PRT-26")
def test_administrator_creates_and_installs_the_github_app(
    client: TestClient, services: Services, hub: DemoGitHub
) -> None:
    services.demo.set_state("setup")
    sign_in(client, "tanaka")
    assert client.get("/api/session").json()["platform"]["github_app"] == "none"
    assert client.get("/api/setup").json()["state"] == "none"

    registration = client.post("/api/setup/github-app", json={}).json()
    # 画面は、この宛先へ、App の設定を入れたフォームを送る。GitHub の代わりが、符号を付けて戻す。
    back = client.post(
        registration["action"],
        data={"manifest": "{}"},
        headers={"x-alzportal-request": ""},
        follow_redirects=False,
    )
    assert back.status_code == 303
    done = client.get(back.headers["location"], follow_redirects=False)

    assert done.headers["location"] == "/admin?setup=created"
    created = client.get("/api/setup").json()
    assert created["state"] == "created"
    # インストールは、GitHub の画面で行う。
    installed = client.get(created["install_url"], follow_redirects=False)
    assert installed.headers["location"].startswith("/admin")
    assert client.get("/api/setup").json()["state"] == "installed"
    assert client.get("/api/session").json()["platform"]["github_app"] == "installed"
    # 3 つ目の手順。main の保護は、GitHub の画面で、リポジトリの管理者が行う。
    assert client.get("/api/session").json()["platform"]["main_protected"] is False
    setup = client.get("/api/setup").json()
    assert setup["protected"] is False
    client.get(setup["rules_url"], follow_redirects=False)
    assert client.get("/api/setup").json()["protected"] is True
    assert client.get("/api/session").json()["platform"]["main_protected"] is True
    # 利用者には、知らせない。
    sign_in(client, "sato")
    assert client.get("/api/session").json()["platform"]["main_protected"] is None


@pytest.mark.req("FR-PRT-26")
def test_callback_that_did_not_start_here_changes_nothing(
    client: TestClient, services: Services, vault: DemoVault
) -> None:
    """GitHub から戻ってきたリクエストは、この人がこの画面から始めたものだけを受け付ける。"""
    services.demo.set_state("setup")
    sign_in(client, "tanaka")
    url = "/setup/github/callback?code=demo-code&state="

    # 始めていない。
    nothing = client.get(url + "guess", follow_redirects=False)
    assert nothing.headers["location"] == "/admin?setup=state"
    # 始めたが、戻ってきた文字列が違う。
    client.post("/api/setup/github-app", json={})
    wrong = client.get(url + "guess", follow_redirects=False)
    assert wrong.headers["location"] == "/admin?setup=state"

    # ASCII でない文字列でも、落ちない。
    odd = client.get(url + "当てずっぽう", follow_redirects=False)
    assert odd.headers["location"] == "/admin?setup=state"

    assert vault.key is None
    assert client.get("/api/setup").json()["state"] == "none"


@pytest.mark.req("FR-PRT-26")
def test_second_app_is_not_created_while_one_is_alive(
    client: TestClient, services: Services, hub: DemoGitHub
) -> None:
    sign_in(client, "tanaka")

    # 見本のはじめの状態は、インストールまで済んでいる。
    assert client.post("/api/setup/github-app", json={}).status_code == 409
    # GitHub の側で App が消されたら、作り直せる。
    hub.exists = hub.installed = False
    assert client.get("/api/setup").json()["state"] == "lost"
    assert client.post("/api/setup/github-app", json={}).status_code == 200


@pytest.mark.req("FR-PRT-26")
def test_forms_can_only_be_sent_to_the_portal_and_github(client: TestClient) -> None:
    policy = sign_in(client, "sato").get("/api/session").headers["content-security-policy"]

    assert "form-action 'self' https://github.com" in policy


# --- 基盤のデプロイと削除 ---------------------------------------------------


def _finish(hub: DemoGitHub) -> None:
    """見本のパイプラインの時計を、動いている実行が終わるところまで進める。"""
    hub.clock = lambda: time.time() + 3600


@pytest.mark.req("FR-PRT-12")
def test_only_administrators_start_and_watch_the_pipeline(client: TestClient) -> None:
    sign_in(client, "sato")

    assert client.get("/api/platform/pipeline").status_code == 403
    assert client.post("/api/platform/deploy", json={}).status_code == 403
    assert client.post("/api/platform/destroy", json={"confirm": "alz"}).status_code == 403


@pytest.mark.req("FR-PRT-11", "FR-PRT-12", "FR-PRT-13")
def test_administrator_deploys_and_follows_the_progress(
    client: TestClient, hub: DemoGitHub
) -> None:
    sign_in(client, "tanaka")
    client.post("/api/demo/state", json={"state": "none"})
    assert client.get("/api/session").json()["platform"]["operation"] is None

    started = client.post("/api/platform/deploy", json={})

    assert started.status_code == 200
    assert (started.json()["action"], started.json()["by"]) == ("deploy", "田中 恵")
    # 動いている間は、だれの画面にも、それが出る。
    sign_in(client, "sato")
    assert client.get("/api/session").json()["platform"]["operation"]["action"] == "deploy"
    sign_in(client, "tanaka")
    watching = client.get("/api/platform/pipeline").json()
    assert watching["shown"]["id"] == started.json()["id"]
    assert watching["shown"]["by"] == "田中 恵"
    assert watching["shown"]["steps"][0]["name"] == "bootstrap"
    assert watching["runs"][0]["id"] == started.json()["id"]

    _finish(hub)

    finished = client.get("/api/platform/pipeline").json()["shown"]
    assert finished["state"] == "succeeded"
    assert {step["state"] for step in finished["steps"]} == {"succeeded"}
    platform = client.get("/api/session").json()["platform"]
    assert (platform["deployed"], platform["operation"]) == (True, None)


@pytest.mark.req("FR-PRT-12")
def test_destroy_needs_the_root_id_typed(
    client: TestClient, hub: DemoGitHub, platform: Platform
) -> None:
    sign_in(client, "tanaka")
    before = len(hub.runs)

    for wrong in ({}, {"confirm": ""}, {"confirm": platform.root_id.upper()}):
        refused = client.post("/api/platform/destroy", json=wrong)
        assert refused.status_code == 400
        assert "合っていません" in refused.json()["detail"]
    assert len(hub.runs) == before

    started = client.post("/api/platform/destroy", json={"confirm": platform.root_id})

    assert started.status_code == 200
    assert client.get("/api/session").json()["platform"]["operation"]["action"] == "destroy"
    _finish(hub)
    client.get("/api/platform/pipeline")
    assert client.get("/api/session").json()["platform"]["deployed"] is False


@pytest.mark.req("FR-PRT-12", "FR-MGT-02")
@pytest.mark.parametrize(
    ("changes", "locked", "told"),
    [
        ({"profile": "free"}, True, False),
        ({"profile": "production"}, True, True),
        ({"profile": "production"}, False, False),
        ({"profile": "production", "toggles": {"log_immutable_export": False}}, True, False),
        ({"profile": "free", "toggles": {"log_immutable_export": True}}, True, True),
    ],
)
def test_deploy_tells_that_the_log_archive_will_be_locked(
    client: TestClient,
    hub: DemoGitHub,
    repo: RepoPaths,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
    locked: bool,
    told: bool,
) -> None:
    """ロックは取り消せない。デプロイで動く `main` の設定で決まるので、`main` を読んで知らせる。"""
    logging = config.load_logging(repo.config)
    export = config.ImmutableExport(retention_days=400, locked=locked)
    monkeypatch.setattr(config, "load_logging", lambda _: replace(logging, immutable_export=export))
    settings = yaml.safe_load(hub.files["config/settings.yaml"])
    hub.files["config/settings.yaml"] = yaml.safe_dump({**settings, **changes})
    sign_in(client, "tanaka")

    found = client.get("/api/platform/deploy/check").json()

    assert found == {"readable": True, "lock_days": 400 if told else None}


@pytest.mark.req("FR-PRT-12")
def test_deploy_check_says_when_the_settings_cannot_be_read(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> int | None:
        raise GitHubError(502, "/contents/config/settings.yaml")

    monkeypatch.setattr(services.requests, "lock_days", broken)

    assert sign_in(client, "sato").get("/api/platform/deploy/check").status_code == 403
    sign_in(client, "tanaka")
    assert client.get("/api/platform/deploy/check").json() == {"readable": False, "lock_days": None}


@pytest.mark.req("FR-PRT-12", "FR-CICD-09")
def test_destroy_lists_what_users_placed_in_the_network_groups(
    client: TestClient, azure: DemoAzure, platform: Platform
) -> None:
    """基盤を消すと、払い出しのネットワークのリソースグループは、中のものごと消える。

    削除の確認の画面に、払い出しのスタックが作ったもの（VNet、NSG、経路表）と、AMBA のポリシーが
    作ったアラートのルールのほかを出す。
    """
    definition = LANDING_ZONES["sales-portal"]
    found = naming.landing_zone(platform, "sales-portal", definition, definition["subscription_id"])
    group = next(iter(found["networks"].values()))["resource_group_id"]
    rule = f"{group}/providers/Microsoft.Insights/metricAlerts/vnet-ddos-attack"
    azure.in_networks.append(
        {
            "id": rule,
            "name": "vnet-ddos-attack",
            "type": "microsoft.insights/metricalerts",
            "group_id": group.lower(),
            "tags": {amba.TAG: "True"},
        }
    )
    sign_in(client, "tanaka")

    checked = client.get("/api/platform/destroy/check").json()

    assert checked["readable"] is True
    assert [(item["landing_zone"], item["name"], item["type"]) for item in checked["placed"]] == [
        ("sales-portal", "pip-sales-portal-ops", "microsoft.network/publicipaddresses"),
        ("sales-portal", "stsalesportalexport", "microsoft.storage/storageaccounts"),
    ]
    assert {item["resource_group"] for item in checked["placed"]} == {group.rsplit("/", 1)[-1]}
    # 基盤管理者だけが見られる。
    assert sign_in(client, "sato").get("/api/platform/destroy/check").status_code == 403
    # 払い出しのスタックが作るものが、まだないなら、何もない。
    sign_in(client, "tanaka").post("/api/demo/state", json={"state": "none"})
    assert client.get("/api/platform/destroy/check").json() == {"readable": True, "placed": []}


@pytest.mark.req("FR-PRT-12")
def test_destroy_check_says_when_azure_cannot_be_read(
    client: TestClient, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> list[Any]:
        asked = httpx.Request("POST", "https://management.azure.com/x/resources")
        raise ArmError(httpx.Response(403, json={"error": {"code": "Denied"}}, request=asked))

    monkeypatch.setattr(services.spokes, "placed", broken)
    sign_in(client, "tanaka")

    assert client.get("/api/platform/destroy/check").json() == {"readable": False, "placed": []}


@pytest.mark.req("FR-PRT-12")
def test_second_start_is_refused_while_one_is_running(client: TestClient) -> None:
    sign_in(client, "tanaka")
    assert client.post("/api/platform/deploy", json={}).status_code == 200

    again = client.post("/api/platform/destroy", json={"confirm": "alz"})

    assert again.status_code == 409
    assert "いま動いています" in again.json()["detail"]


@pytest.mark.req("FR-PRT-12", "FR-PRT-26")
def test_pipeline_waits_for_the_setup(client: TestClient, hub: DemoGitHub) -> None:
    sign_in(client, "tanaka")
    client.post("/api/demo/state", json={"state": "setup"})

    waiting = {"runs": [], "shown": None, "broken": None}
    assert client.get("/api/platform/pipeline").json() == waiting
    refused = client.post("/api/platform/deploy", json={})
    assert refused.status_code == 409
    assert "初期設定" in refused.json()["detail"]
    assert client.get("/api/session").json()["platform"]["operation"] is None


@pytest.mark.req("FR-PRT-11")
def test_github_failure_leaves_the_rest_of_the_portal_working(
    client: TestClient, services: Services
) -> None:
    sign_in(client, "tanaka")
    assert client.get("/api/session").json()["platform"]["github_app"] == "installed"

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "内部のこと"})

    services.github._http._transport = httpx.MockTransport(refuse)
    services.github._token = None

    # GitHub に聞けなくても、ホームは出る。動いているものは「ない」として扱う。
    assert client.get("/api/session").json()["platform"]["operation"] is None
    failed = TestClient(client.app, raise_server_exceptions=False, cookies=client.cookies).get(
        "/api/platform/pipeline"
    )
    assert failed.status_code == 502
    assert "内部のこと" not in failed.text
    assert "GitHub を操作できませんでした" in failed.json()["detail"]


@pytest.mark.req("FR-PRT-11")
def test_github_failure_that_waiting_does_not_fix_says_so(
    client: TestClient, services: Services, hub: DemoGitHub
) -> None:
    """App の権限が変わった、App が外された。待っても直らないので、「少し待って」とは言わない。"""
    sign_in(client, "tanaka")
    quiet = TestClient(client.app, raise_server_exceptions=False, cookies=client.cookies)
    inner = hub._actions

    def denied(request: httpx.Request, path: str) -> httpx.Response:
        return httpx.Response(403, json={"message": "Resource not accessible by integration"})

    hub._actions = denied  # type: ignore[method-assign]
    refused = quiet.get("/api/platform/pipeline")
    assert refused.status_code == 502
    assert "ポータルからの操作を断りました（403）" in refused.json()["detail"]
    assert "少し待って" not in refused.json()["detail"]

    # App が、リポジトリから外された（ポータルは、まだ気づいていない）。
    hub._actions = inner  # type: ignore[method-assign]
    hub.installed = False
    services.github._token = None
    services.pipeline.forget()
    removed = quiet.get("/api/platform/pipeline")
    assert removed.status_code == 502
    assert "リポジトリにインストールされていません" in removed.json()["detail"]
    assert "初期設定をやり直してください" in removed.json()["detail"]
    # 次からは、初期設定が済んでいない状態として扱う。
    assert quiet.get("/api/session").json()["platform"]["github_app"] == "created"


# --- 申請 -------------------------------------------------------------------

REASON = "月末のバッチ処理のために、サブネットを 1 つ足したい。"
BUDGET = {"kind": "budget", "landing_zone": "sales-portal", "value": {"budget": 50000}}


def _checked(hub: DemoGitHub) -> None:
    """見本の GitHub の時計を進めて、検査や適用を終わらせる。"""
    passed = hub.clock() + 5 * PACE
    hub.clock = lambda: passed


@pytest.mark.req("FR-PRT-02", "FR-PRT-03")
def test_request_kinds_and_forms_are_offered(client: TestClient) -> None:
    sign_in(client, "sato")

    kinds = client.get("/api/requests/kinds").json()
    form = client.get("/api/requests/form?kind=budget&landing_zone=sales-portal").json()

    assert [kind["key"] for kind in kinds][:2] == ["subscription", "network"]
    assert kinds[0]["new"] is True
    assert all(kind["title"] and kind["summary"] for kind in kinds)
    assert form["value"] == {"budget": 30000}
    assert form["schema"]["properties"]["budget"]["title"] == "月の予算"


@pytest.mark.req("FR-PRT-07")
def test_requests_need_a_role_on_the_subscription(client: TestClient) -> None:
    # 佐藤は、営業ポータルの所有者。データ分析基盤は、読めるだけ。採用サイトには、権限がない。
    sign_in(client, "sato")
    for name, expected in (("sales-portal", 200), ("data-lab", 403), ("recruit-site", 403)):
        form = client.get(f"/api/requests/form?kind=budget&landing_zone={name}")
        assert form.status_code == expected, name
        sent = client.post("/api/requests", json={**BUDGET, "landing_zone": name, "reason": REASON})
        assert sent.status_code == expected, name
    # サブスクリプションを持たない人も、新しい払い出しは申請できる。
    sign_in(client, "yamada")
    assert client.get("/api/requests/form?kind=subscription").status_code == 200
    assert client.get("/api/requests/form?kind=budget&landing_zone=sales-portal").status_code == 403
    # 基盤管理者は、どの払い出しについても、申請できる。
    sign_in(client, "tanaka")
    assert client.get("/api/requests/form?kind=budget&landing_zone=recruit-site").status_code == 200


@pytest.mark.req("FR-IAM-10")
def test_team_requests_are_for_the_admins_of_the_team(client: TestClient) -> None:
    # 佐藤は、営業ポータルのチームの管理者。採用サイトのチームは、鈴木が管理する。
    sign_in(client, "sato")
    for name, expected in (("sales-portal", 200), ("recruit", 403), ("no-such-team", 403)):
        for kind in ("team_change", "application"):
            form = client.get(f"/api/requests/form?kind={kind}&team={name}")
            assert form.status_code == expected, (kind, name)
    # 払い出しの名前を渡しても、チームの申請の対象にはならない。
    assert (
        client.get("/api/requests/form?kind=application&landing_zone=sales-portal").status_code
        == 403
    )
    # チームの作成は、だれでも。はじめの管理者は、申請する人。
    sign_in(client, "yamada")
    form = client.get("/api/requests/form?kind=team")
    assert form.json()["value"] == {"admins": ["yamada@example.com"]}
    assert client.get("/api/requests/form?kind=team_change&team=sales-portal").status_code == 403
    # 基盤管理者は、どのチームについても。
    sign_in(client, "tanaka")
    assert client.get("/api/requests/form?kind=team_change&team=recruit").status_code == 200


@pytest.mark.req("FR-IAM-10", "FR-PRT-29")
def test_new_team_gets_its_group_when_the_request_is_applied(
    client: TestClient, hub: DemoGitHub
) -> None:
    sign_in(client, "yamada")
    value = {"name": "press", "display_name": "広報チーム", "admins": ["yamada@example.com"]}
    sent = client.post("/api/requests", json={"kind": "team", "value": value, "reason": REASON})
    assert sent.status_code == 200
    assert (sent.json()["team"], sent.json()["landing_zone"]) == ("press", "")
    number = sent.json()["id"]

    _checked(hub)
    sign_in(client, "tanaka")
    assert client.post(f"/api/requests/{number}/approve").status_code == 200
    # マージされたので、チームはある。グループは、適用が終わるまで、まだない。
    sign_in(client, "yamada")
    team = client.get("/api/teams/press").json()
    assert (team["you"], team["group_id"]) == ("team-admin", "")

    _checked(hub)
    assert client.get(f"/api/requests/{number}").json()["state"] == "done"
    assert client.get("/api/teams/press").json()["group_id"] != ""


@pytest.mark.req("FR-PRT-04", "FR-PRT-05", "FR-PRT-06")
def test_request_is_approved_by_an_administrator_and_applied(
    client: TestClient, hub: DemoGitHub
) -> None:
    # 佐藤が、山田を、営業ポータルの閲覧者に足す。
    yamada = BY_KEY["yamada"].principal.object_id
    sign_in(client, "sato")
    access = client.get("/api/requests/form?kind=access&landing_zone=sales-portal").json()["value"]
    access["access"].append({"principal_id": yamada, "principal_type": "User", "role": "reader"})
    body = {"kind": "access", "landing_zone": "sales-portal", "value": access, "reason": REASON}

    sent = client.post("/api/requests", json=body)

    assert sent.status_code == 200
    number = sent.json()["id"]
    assert sent.json()["state"] == "checking"
    assert [item["id"] for item in client.get("/api/requests").json()] == [number]
    # 利用者は、承認できない。自分の申請でも。
    assert client.post(f"/api/requests/{number}/approve").status_code == 403
    assert (
        client.post(f"/api/requests/{number}/reject", json={"note": "やめます"}).status_code == 403
    )

    _checked(hub)
    sign_in(client, "tanaka")
    assert client.get(f"/api/requests/{number}").json()["state"] == "waiting"
    approved = client.post(f"/api/requests/{number}/approve")
    assert approved.status_code == 200
    assert (approved.json()["state"], approved.json()["decided_by"]) == ("applying", "田中 恵")
    # 適用が終わるまで、山田には、まだ見えない。
    sign_in(client, "yamada")
    assert client.get("/api/subscriptions").json() == []

    _checked(hub)
    sign_in(client, "sato")
    assert client.get(f"/api/requests/{number}").json()["state"] == "done"
    sign_in(client, "yamada")
    assert [item["display_name"] for item in client.get("/api/subscriptions").json()] == [
        "営業ポータル"
    ]
    # ほかの人の申請は、ないのと同じ。
    assert client.get(f"/api/requests/{number}").status_code == 404
    assert client.post(f"/api/requests/{number}/withdraw").status_code == 404
    assert client.get("/api/requests").json() == []


@pytest.mark.req("FR-PRT-06")
def test_failed_apply_is_retried_by_an_administrator(client: TestClient, hub: DemoGitHub) -> None:
    hub.apply_fails = True
    sign_in(client, "sato")
    sent = client.post("/api/requests", json={**BUDGET, "reason": REASON})
    assert sent.status_code == 200
    number = sent.json()["id"]
    _checked(hub)
    sign_in(client, "tanaka")
    assert client.post(f"/api/requests/{number}/approve").status_code == 200
    _checked(hub)

    failed = client.get(f"/api/requests/{number}").json()

    # 失敗したジョブと、パイプラインが書いた理由が、申請に付く。
    assert failed["state"] == "apply_failed"
    [job] = failed["checks"]
    assert (job["name"], job["state"]) == ("sales-portal / Apply", "failed")
    assert job["reasons"][0]["title"].startswith("landing-zones sales-portal の適用")
    # やり直せるのは、基盤管理者だけ。申請した人には、理由だけが見える。
    sign_in(client, "sato")
    assert client.get(f"/api/requests/{number}").json()["checks"] == failed["checks"]
    assert client.post(f"/api/requests/{number}/retry").status_code == 403
    sign_in(client, "tanaka")
    assert client.post("/api/requests/no-such-request/retry").status_code == 404
    retried = client.post(f"/api/requests/{number}/retry")
    assert retried.status_code == 200
    assert (retried.json()["state"], retried.json()["checks"]) == ("applying", [])
    # 動いている間は、もう頼めない。
    assert client.post(f"/api/requests/{number}/retry").status_code == 409

    _checked(hub)
    assert client.get(f"/api/requests/{number}").json()["state"] == "done"


@pytest.mark.req("FR-PRT-03")
def test_problems_in_a_request_come_back_with_their_place(client: TestClient) -> None:
    sign_in(client, "sato")

    refused = client.post(
        "/api/requests", json={**BUDGET, "value": {"budget": 0}, "reason": REASON}
    )
    short = client.post("/api/requests", json={**BUDGET, "reason": "短い"})

    assert refused.status_code == 422
    assert refused.json() == {
        "detail": "直すところがあります。",
        "problems": [{"location": "/budget", "message": "小さすぎます"}],
    }
    assert short.json()["problems"][0]["location"] == "/reason"
    assert client.get("/api/requests").json() == []


def test_second_request_and_late_decisions_are_refused_with_the_reason(
    client: TestClient, hub: DemoGitHub
) -> None:
    sign_in(client, "sato")
    number = client.post("/api/requests", json={**BUDGET, "reason": REASON}).json()["id"]

    again = client.post("/api/requests", json={**BUDGET, "reason": REASON})
    assert again.status_code == 409
    assert "進行中の申請" in again.json()["detail"]

    assert client.post(f"/api/requests/{number}/withdraw").json()["state"] == "withdrawn"
    sign_in(client, "tanaka")
    late = client.post(f"/api/requests/{number}/approve")
    assert late.status_code == 409
    assert "すでに決まっています" in late.json()["detail"]


@pytest.mark.req("FR-PRT-11")
def test_requests_close_while_there_is_no_platform(client: TestClient, hub: DemoGitHub) -> None:
    sign_in(client, "sato")
    number = client.post("/api/requests", json={**BUDGET, "reason": REASON}).json()["id"]
    _checked(hub)
    sign_in(client, "tanaka")
    assert client.post("/api/platform/destroy", json={"confirm": "alz"}).status_code == 200

    # 削除が動いている間。
    sign_in(client, "sato")
    busy = client.get("/api/requests/form?kind=budget&landing_zone=sales-portal")
    assert busy.status_code == 409
    assert "デプロイか削除が動いている間" in busy.json()["detail"]
    sign_in(client, "tanaka")
    assert client.post(f"/api/requests/{number}/approve").status_code == 409

    # 基盤がない間。過去の申請は読める。問い合わせは出せる。
    _finish(hub)
    client.get("/api/platform/pipeline")
    sign_in(client, "sato")
    closed = client.post("/api/requests", json={**BUDGET, "reason": REASON})
    assert closed.status_code == 409
    assert "基盤がデプロイされていない間" in closed.json()["detail"]
    assert client.get("/api/requests/form?kind=subscription").status_code == 409
    assert [item["id"] for item in client.get("/api/requests").json()] == [number]
    asked = client.post(
        "/api/requests",
        json={
            "kind": "inquiry",
            "subject": "基盤はいつ戻りますか",
            "reason": "作業の予定を教えてください。",
        },
    )
    assert asked.status_code == 200
    assert asked.json()["state"] == "open"
    # 差し戻しは、基盤がなくてもできる。
    sign_in(client, "tanaka")
    rejected = client.post(f"/api/requests/{number}/reject", json={"note": "基盤を作り直します。"})
    assert rejected.json()["state"] == "rejected"


@pytest.mark.req("FR-PRT-07", "FR-PRT-27", "FR-PRT-28")
def test_platform_settings_are_requested_by_administrators_and_reservations_by_anyone(
    client: TestClient,
) -> None:
    # 山田さんは、サブスクリプションを持っていない。アドレスの予約は、申請できる。
    sign_in(client, "yamada")
    kinds = {kind["key"]: kind for kind in client.get("/api/requests/kinds").json()}
    assert "settings" not in kinds
    assert (kinds["reservation"]["platform"], kinds["network"]["platform"]) == (True, False)
    form = client.get("/api/requests/form?kind=reservation").json()
    assert [item["name"] for item in form["value"]["reservations"]] == ["onprem-osaka"]
    # 基盤の設定は、見ることも、出すこともできない。
    assert client.get("/api/requests/form?kind=settings").status_code == 403
    refused = client.post("/api/requests", json={"kind": "settings", "value": {}, "reason": REASON})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "基盤管理者だけが、出せる申請です。"

    sign_in(client, "tanaka")
    kinds = {kind["key"]: kind for kind in client.get("/api/requests/kinds").json()}
    assert kinds["settings"]["platform"] is True
    settings = client.get("/api/requests/form?kind=settings").json()
    assert settings["value"]["tags"] == {"deployed_by": "terraform"}
    assert settings["schema"]["properties"]["tags"]["properties"]["deployed_by"] == {
        "const": "terraform"
    }


@pytest.mark.req("FR-PRT-11", "FR-PRT-27")
def test_platform_settings_are_changed_before_the_platform_is_deployed(
    client: TestClient, hub: DemoGitHub
) -> None:
    sign_in(client, "tanaka")
    client.post("/api/demo/state", json={"state": "none"})
    form = client.get("/api/requests/form?kind=settings")
    assert form.status_code == 200
    value = form.json()["value"]
    # 基盤がない間は、いまあるリージョンのアドレス空間も、決め直せる。
    value["regions"]["japanwest"]["address_space"] = "10.30.0.0/16"

    sent = client.post(
        "/api/requests",
        json={"kind": "settings", "value": value, "reason": "デプロイの前に、決め直す。"},
    )

    assert sent.status_code == 200
    number = sent.json()["id"]
    _checked(hub)
    approved = client.post(f"/api/requests/{number}/approve")
    assert approved.status_code == 200
    assert approved.json()["state"] == "applying"
    # 払い出しの定義を変える申請は、基盤がない間は、受け付けない。
    assert client.get("/api/requests/form?kind=subscription").status_code == 409


@pytest.mark.req("FR-PRT-11", "FR-PRT-26")
def test_requests_wait_for_the_setup(client: TestClient) -> None:
    sign_in(client, "tanaka")
    client.post("/api/demo/state", json={"state": "setup"})

    refused = client.post("/api/requests", json={**BUDGET, "reason": REASON})

    assert refused.status_code == 409
    assert "初期設定" in refused.json()["detail"]
    assert client.get("/api/requests").json() == []


@pytest.mark.req("FR-PRT-02")
def test_inquiry_is_answered_by_an_administrator(client: TestClient) -> None:
    sign_in(client, "yamada")
    asked = client.post(
        "/api/requests",
        json={
            "kind": "inquiry",
            "subject": "使い始めるには",
            "reason": "最初に何を申請すればよいですか。",
        },
    ).json()

    assert (
        client.post(f"/api/requests/{asked['id']}/answer", json={"note": "自分で"}).status_code
        == 403
    )
    sign_in(client, "tanaka")
    answer = {"note": "サブスクリプションの払い出しを、申請してください。"}
    answered = client.post(f"/api/requests/{asked['id']}/answer", json=answer)

    assert (answered.json()["state"], answered.json()["note"]) == ("answered", answer["note"])
    sign_in(client, "yamada")
    assert client.get(f"/api/requests/{asked['id']}").json()["note"] == answer["note"]


def test_requests_tell_whose_they_are_without_the_identifier(client: TestClient) -> None:
    sign_in(client, "sato")
    sent = client.post("/api/requests", json={**BUDGET, "reason": REASON}).json()

    assert sent["mine"] is True
    assert "who_id" not in sent
    sign_in(client, "tanaka")
    (listed,) = client.get("/api/requests").json()
    assert (listed["mine"], listed["who"]) == (False, "佐藤 花子")
    assert "who_id" not in listed


@pytest.mark.req("FR-IAM-11")
def test_password_is_answered_once_and_never_stored_by_the_browser(client: TestClient) -> None:
    sign_in(client, "sato")
    kinds = {item["key"]: item for item in client.get("/api/requests/kinds").json()}
    assert (kinds["account"]["account"], kinds["account"]["team"]) == (True, True)
    value = {"display_name": "木村 拓也", "name": "kimura"}
    body = {"kind": "account", "team": "sales-portal", "value": value, "reason": REASON}
    number = client.post("/api/requests", json=body).json()["id"]
    sign_in(client, "tanaka")
    assert client.post(f"/api/requests/{number}/approve").json()["state"] == "ready"
    # 承認した人にも、パスワードは出さない。
    assert client.post(f"/api/requests/{number}/account").status_code == 409

    sign_in(client, "sato")
    received = client.post(f"/api/requests/{number}/account")

    assert received.headers["cache-control"] == "no-store"
    assert (received.json()["state"], received.json()["joined"]) == ("done", True)
    assert received.json()["password"]
    assert received.json()["upn"] == "kimura@example.com"
    assert "password" not in client.get(f"/api/requests/{number}").json()
    assert client.post(f"/api/requests/{number}/account").status_code == 409


# --- 言語（ADR-0048） ----------------------------------------------------------

EN = {"Accept-Language": "en"}
ASCII = re.compile(r"^[\x00-\x7f]*$")


def test_requests_answer_in_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "sato")

    kinds = client.get("/api/requests/kinds", headers=EN).json()
    form = client.get("/api/requests/form?kind=subscription", headers=EN).json()
    refused = client.post(
        "/api/requests", headers=EN, json={**BUDGET, "value": {"budget": 0}, "reason": REASON}
    )
    first = client.post("/api/requests", headers=EN, json={**BUDGET, "reason": REASON})
    again = client.post("/api/requests", headers=EN, json={**BUDGET, "reason": REASON})
    denied = client.get("/api/requests/form?kind=budget&landing_zone=data-lab", headers=EN)

    assert kinds[0]["title"] == "Subscription vending"
    assert all(ASCII.match(kind["title"] + kind["summary"]) for kind in kinds)
    assert form["schema"]["properties"]["name"]["title"] == "Name"
    assert refused.json() == {
        "detail": "Some items need to be fixed.",
        "problems": [{"location": "/budget", "message": "Too small"}],
    }
    assert first.json()["title"] == "Budget change"
    assert again.status_code == 409
    assert again.json()["detail"].startswith("There is already a request in progress for this")
    assert denied.status_code == 403
    assert ASCII.match(denied.json()["detail"])
    # 同じものを、日本語の画面には日本語で返す。
    shown = client.get(f"/api/requests/{first.json()['id']}").json()
    assert shown["title"] == "予算の変更"
    assert client.get("/api/nowhere", headers=EN).json()["detail"] == "Not found"


def test_sign_in_and_administrator_errors_are_in_the_language_of_the_screen(
    services: Services, client: TestClient
) -> None:
    deployed = _deployed(services, through_sign_in=True)
    signed_out = deployed.get("/api/session", headers=EN)
    sign_in(client, "sato")
    not_admin = client.get("/api/setup", headers=EN)

    assert signed_out.status_code == 401
    assert signed_out.json()["detail"] == "No sign-in information"
    assert not_admin.status_code == 403
    assert not_admin.json()["detail"] == "Only platform administrators can use this"


def test_setup_and_pipeline_are_explained_in_the_language_of_the_screen(
    client: TestClient, platform: Platform
) -> None:
    sign_in(client, "tanaka")

    permissions = client.get("/api/setup", headers=EN).json()["permissions"]
    wrong = client.post("/api/platform/destroy", headers=EN, json={"confirm": ""})
    assert client.post("/api/platform/deploy", json={}).status_code == 200
    busy = client.post("/api/platform/destroy", headers=EN, json={"confirm": platform.root_id})

    purposes = {item["name"]: item["purpose"] for item in permissions}
    assert purposes["pull_requests"] == "Turn requests into pull requests"
    assert all(ASCII.match(purpose) for purpose in purposes.values())
    assert wrong.json()["detail"].startswith("The confirmation does not match")
    assert busy.status_code == 409
    assert busy.json()["detail"].startswith("A deploy or destroy of the platform is running")


def test_platform_subscriptions_are_named_in_the_language_of_the_screen(
    client: TestClient, platform: Platform
) -> None:
    sign_in(client, "tanaka")
    management = platform.subscriptions["management"]

    def name(headers: dict[str, str]) -> str:
        found = client.get("/api/subscriptions", headers=headers).json()
        return next(item["display_name"] for item in found if item["id"] == management)

    assert name(EN) == "Management"
    assert name({}) == "管理用"
