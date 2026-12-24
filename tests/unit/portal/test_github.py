from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from alzkit import naming
from alzkit.config import Platform
from alzportal import demo, github
from alzportal.github import GitHubApp, SetupError
from alzportal.vault import SigningKey

from .conftest import PORTAL_URL


@pytest.mark.req("FR-PRT-26")
def test_app_is_asked_for_only_what_the_portal_does(github: GitHubApp, platform: Platform) -> None:
    registration = github.registration("abc")
    manifest = registration["manifest"]

    # 個人のリポジトリなら、その人の App として作る。
    assert registration["action"] == f"{demo.GITHUB_WEB}/settings/apps/new?state=abc"
    assert manifest["redirect_url"] == f"{PORTAL_URL}/setup/github/callback"
    assert manifest["setup_url"] == f"{PORTAL_URL}/admin"
    assert manifest["public"] is False
    # GitHub からの通知は受けない。
    assert manifest["hook_attributes"]["active"] is False
    assert manifest["default_events"] == []
    # ワークフローのファイルを変える権限と、管理の権限は求めない。
    assert manifest["default_permissions"] == {
        "actions": "write",
        "checks": "read",
        "contents": "write",
        "metadata": "read",
        "pull_requests": "write",
    }
    assert len(manifest["name"]) <= 34
    assert platform.root_id in manifest["name"]


@pytest.mark.req("FR-PRT-26")
def test_app_of_an_organization_is_created_in_the_organization(
    platform: Platform, signing_key: SigningKey
) -> None:
    organization = replace(platform, github=replace(platform.github, owner_type="Organization"))
    app = GitHubApp(
        organization.github, signing_key, root_id=organization.root_id, portal_url=PORTAL_URL
    )

    assert app.registration("abc")["action"] == (
        f"https://github.com/organizations/{platform.github.owner}/settings/apps/new?state=abc"
    )


@pytest.mark.req("FR-PRT-26", "NFR-SEC-01")
def test_setup_goes_from_nothing_to_installed(
    github: GitHubApp, hub: demo.DemoGitHub, vault: demo.DemoVault
) -> None:
    assert github.status().state == "none"

    github.complete(demo.DemoGitHub.CODE)
    created = github.status()
    assert (created.state, created.slug) == ("created", demo.DemoGitHub.SLUG)
    assert created.install_url == f"{demo.GITHUB_WEB}/apps/{demo.DemoGitHub.SLUG}/installations/new"
    # 鍵は、署名にだけ使える形で、キーコンテナーに入る。App の ID と名前は、鍵の札に書く。
    assert vault.key is not None
    assert vault.key["key"]["key_ops"] == ["sign"]
    assert vault.key["tags"] == {
        "app_id": str(demo.DemoGitHub.APP_ID),
        "slug": demo.DemoGitHub.SLUG,
    }

    hub.installed = True
    # 1 分は、前の答えを覚えている。確かめ直すと、変わる。
    assert github.status().state == "created"
    # GitHub の代わりは、App としてのトークンの署名と期限を確かめてから答える。
    assert github.status(fresh=True).state == "installed"


@pytest.mark.req("FR-PRT-26")
def test_token_of_an_app_that_was_made_again_is_not_used(
    github: GitHubApp, hub: demo.DemoGitHub
) -> None:
    """App を作り直すと、覚えているトークンは使えない（401）。取り直して、やり直す。"""
    github.complete(demo.DemoGitHub.CODE)
    hub.installed = True
    github.request("GET", "/git/ref/heads/main")
    assert github._token is not None

    # ほかのレプリカが App を作り直した。このレプリカは、古いトークンを覚えたまま。
    github._token = (github._token[0], "old")
    assert github.request("GET", "/git/ref/heads/main") == {"object": {"sha": "main"}}

    # この場で作り直したら、すぐに捨てる。
    github._token = (github._token[0], "old")
    github.complete(demo.DemoGitHub.CODE)
    assert github._token is None


@pytest.mark.req("FR-PRT-26")
def test_setup_with_an_answer_of_another_shape_is_refused(
    github: GitHubApp, hub: demo.DemoGitHub
) -> None:
    """GitHub の答えに、要る項目がない。素の 500 にしないで、やり直してもらう。"""
    inner = github._http._transport

    def odd(request: httpx.Request) -> httpx.Response:
        if "/app-manifests/" in request.url.path:
            return httpx.Response(201, json={"id": 1})
        return inner.handle_request(request)

    github._http._transport = httpx.MockTransport(odd)

    with pytest.raises(SetupError) as refused:
        github.complete(demo.DemoGitHub.CODE)
    assert str(refused.value) == "github"


@pytest.mark.req("FR-PRT-26", "NFR-SEC-05")
def test_status_tells_whether_main_is_protected(
    github: GitHubApp, hub: demo.DemoGitHub, platform: Platform
) -> None:
    """main に、PR と検査の合格を必須にするルールがあるかを、GitHub に聞いて知らせること。"""
    github.complete(demo.DemoGitHub.CODE)
    # インストールの前は、聞けない。
    assert github.status(fresh=True).protected is None
    hub.installed = True

    unprotected = github.status(fresh=True)
    assert unprotected.protected is False
    repository = f"{platform.github.owner}/{platform.github.repository}"
    assert unprotected.rules_url == f"{demo.GITHUB_WEB}/{repository}/settings/rules"

    hub.protected = True
    assert github.status(fresh=True).protected is True


@pytest.mark.req("NFR-SEC-05")
@pytest.mark.parametrize(
    "rules",
    [
        # PR だけ。検査なしで、マージできる。
        [{"type": "pull_request", "parameters": {}}],
        # 検査だけ。PR なしで、push できる。
        [{"type": "required_status_checks", "parameters": {"required_status_checks": []}}],
        # ほかの検査だけ。
        [
            {"type": "pull_request", "parameters": {}},
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": "Screens"}]},
            },
        ],
    ],
)
def test_half_a_protection_does_not_count(
    github: GitHubApp, hub: demo.DemoGitHub, monkeypatch: pytest.MonkeyPatch, rules: list
) -> None:
    github.complete(demo.DemoGitHub.CODE)
    hub.installed = True
    monkeypatch.setattr(github, "request", lambda method, path, **kwargs: rules)

    assert github.status(fresh=True).protected is False


@pytest.mark.req("FR-PRT-26", "NFR-SEC-01")
def test_app_deleted_on_github_is_noticed_and_can_be_created_again(
    github: GitHubApp, hub: demo.DemoGitHub, vault: demo.DemoVault
) -> None:
    github.complete(demo.DemoGitHub.CODE)
    first = vault.version
    hub.exists = False

    assert github.status(fresh=True).state == "lost"

    # 作り直すと、鍵は新しい版になる。署名は、いつも、いまの版に依頼する。
    github.complete(demo.DemoGitHub.CODE)
    assert vault.version == first + 1
    assert github.status().state == "created"


@pytest.mark.req("FR-PRT-26")
def test_app_created_by_someone_else_is_refused(
    platform: Platform, signing_key: SigningKey, vault: demo.DemoVault
) -> None:
    """個人の画面で作った App は、その人のもの。リポジトリの所有者のものでなければ、使えない。"""

    def conversions(request: httpx.Request) -> httpx.Response:
        owner = {"login": "someone-else", "id": platform.github.owner_id + 1}
        return httpx.Response(201, json={"id": 1, "slug": "x", "owner": owner, "pem": "unused"})

    app = GitHubApp(
        platform.github,
        signing_key,
        root_id=platform.root_id,
        portal_url=PORTAL_URL,
        transport=httpx.MockTransport(conversions),
    )

    with pytest.raises(SetupError) as error:
        app.complete("code")
    assert error.value.reason == "owner"
    assert vault.key is None


@pytest.mark.req("FR-PRT-26")
@pytest.mark.parametrize("code", ["", "../user", "a b", "x" * 201])
def test_only_a_plain_code_is_sent_to_github(github: GitHubApp, code: str) -> None:
    with pytest.raises(SetupError) as error:
        github.complete(code)
    assert error.value.reason == "code"


@pytest.mark.req("FR-PRT-26")
def test_status_is_unknown_while_the_vault_cannot_be_reached(platform: Platform) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": "Forbidden"}})

    uri = naming.portal(platform).vault_uri
    key = SigningKey(uri, demo.DemoCredential(), transport=httpx.MockTransport(refuse))

    assert (
        GitHubApp(platform.github, key, root_id=platform.root_id, portal_url=PORTAL_URL)
        .status()
        .state
        == github.UNKNOWN
    )


@pytest.mark.req("NFR-SEC-01")
def test_the_key_never_appears_in_an_error(
    platform: Platform, hub: demo.DemoGitHub, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        # キーコンテナーが、送られた内容をそのまま返したとしても。
        return httpx.Response(403, content=request.content)

    uri = naming.portal(platform).vault_uri
    key = SigningKey(uri, demo.DemoCredential(), transport=httpx.MockTransport(refuse))
    app = GitHubApp(
        platform.github,
        key,
        root_id=platform.root_id,
        portal_url=PORTAL_URL,
        transport=hub.transport(),
    )

    with pytest.raises(SetupError) as error:
        app.complete(demo.DemoGitHub.CODE)

    assert error.value.reason == "vault"
    assert error.value.__cause__ is None
    secret = json.dumps(hub.key.private_numbers().d)
    assert secret not in caplog.text
    assert "PRIVATE KEY" not in caplog.text


def test_jobs_of_a_run_are_read_past_the_first_hundred() -> None:
    """払い出しが多いと、基盤のパイプラインのジョブは 100 件を超える。続きも読む。"""
    asked: list[str] = []

    class Paged:
        def request(self, method: str, path: str, *, params: dict[str, str]) -> dict[str, Any]:
            asked.append(params["page"])
            first = (int(params["page"]) - 1) * 100
            return {"jobs": [{"id": number} for number in range(first, min(first + 100, 230))]}

    paged: Any = Paged()

    jobs = github.run_jobs(paged, 7)

    assert [job["id"] for job in jobs] == list(range(230))
    assert asked == ["1", "2", "3"]
