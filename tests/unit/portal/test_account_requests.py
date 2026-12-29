"""アカウントの作成の申請。PR にせず、承認のあと、申請した人が受け取るときに、ポータルが作る。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

import httpx
import pytest

from alzkit.config import Platform
from alzkit.graph import GraphClient, GraphError
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.accounts import Accounts, new_password, refusal
from alzportal.demo_azure import DemoCredential
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.demo_teams import TEAMS, DemoGraph, object_id
from alzportal.forms import Forms, Invalid
from alzportal.github import GitHubApp
from alzportal.records import REQUEST, Records
from alzportal.request_states import (
    APPLY_FAILED,
    DONE,
    READY,
    REJECTED,
    WAITING,
    WITHDRAWN,
    Refused,
)
from alzportal.requests import Requests
from alzportal.teams import Teams
from alzportal.vault import jwk

SATO = BY_KEY["sato"].principal
"""営業ポータルのチームの管理者。"""
TANAKA = BY_KEY["tanaka"].principal
"""基盤管理者。"""

REASON = "営業ポータルの開発に、新しく入る人のアカウントが要る。"
KIMURA = {"display_name": "木村 拓也", "name": "kimura"}

pytestmark = pytest.mark.req("FR-IAM-11")


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _changes(found: Any) -> list[tuple[str, str, str]]:
    return [(change.label, change.before, change.after) for change in found.changes]


def test_forms_ask_for_the_person_and_show_the_domain(requests: Requests) -> None:
    account = requests.form("account", "sales-portal")
    assert account["value"] == {}
    assert list(account["schema"]["properties"]) == ["display_name", "name"]
    assert "<これ>@example.com" in account["schema"]["properties"]["name"]["description"]
    with pytest.raises(Refused, match="このチームの定義が、見つかりません"):
        requests.form("account", "no-such-team")


def test_account_request_stays_in_the_records_and_never_reaches_github(
    requests: Requests, hub: DemoGitHub
) -> None:
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)

    assert (found.state, found.team, found.landing_zone) == (WAITING, "sales-portal", "")
    assert found.display_name == "木村 拓也"
    assert _changes(found) == [
        ("表示名", "", "木村 拓也"),
        ("サインインの名前", "", "kimura@example.com"),
    ]
    # 名前を、公開しているリポジトリに出さない。
    assert hub.pulls == {}
    assert hub.branches == {}
    rejected = requests.reject(TANAKA, found.id, "まだ要りません。")
    assert rejected.state == REJECTED
    again = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    assert requests.withdraw(SATO, again.id).state == WITHDRAWN
    assert hub.pulls == {}


@pytest.mark.req("FR-IAM-07")
def test_requester_receives_the_account_and_its_password_once(
    requests: Requests, records: Records, graph: DemoGraph, teams: Teams
) -> None:
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    assert requests.approve(TANAKA, found.id).state == READY
    # 受け取れるのは、申請した人だけ（基盤管理者も、パスワードを見られない）。
    with pytest.raises(Refused, match="申請した人だけ"):
        requests.receive(TANAKA, found.id)

    done, upn, password = requests.receive(SATO, found.id)

    assert upn == "kimura@example.com"
    assert (done.state, done.joined) == (DONE, True)
    assert re.fullmatch(r"[A-Za-z0-9]{4}(-[A-Za-z0-9]{4}){3}", password)
    person = object_id("user", "kimura@example.com")
    assert person in graph.team_members("sales-portal")
    # パスワードは、どこにも残さない。2 回は受け取れない。
    assert password not in json.dumps(records.rows(REQUEST), ensure_ascii=False)
    with pytest.raises(Refused, match="パスワードは、もう出せません"):
        requests.receive(SATO, found.id)
    # だれが足したかは、チームの履歴に残る。
    latest = teams.get(SATO, "sales-portal").history[0]
    assert (latest.who, latest.action) == ("佐藤 花子", "added")
    assert latest.person.startswith("木村 拓也")


def test_name_must_be_new_and_the_same_person_is_asked_for_once(requests: Requests) -> None:
    with pytest.raises(Invalid) as taken:
        requests.submit(SATO, "account", "sales-portal", {**KIMURA, "name": "sato"}, REASON)
    assert taken.value.problems == [
        {"location": "/name", "message": "このサインインの名前は、もう使われています"}
    ]
    with pytest.raises(Invalid) as wrong:
        requests.submit(SATO, "account", "sales-portal", {**KIMURA, "name": "Kimura"}, REASON)
    assert [problem["location"] for problem in wrong.value.problems] == ["/name"]

    requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    with pytest.raises(Refused, match="同じ人の申請が、進んでいます"):
        requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    # チームの定義の申請とは、重ならない。
    change = {key: TEAMS["sales-portal"][key] for key in ("display_name", "admins")}
    requests.submit(SATO, "team_change", "sales-portal", {**change, "description": "変更"}, REASON)


def test_someone_took_the_name_before_it_was_received(requests: Requests, graph: DemoGraph) -> None:
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    requests.approve(TANAKA, found.id)
    graph.people.append(
        {"id": "x", "displayName": "別の人", "userPrincipalName": "kimura@example.com", "mail": ""}
    )

    with pytest.raises(Refused, match="このサインインの名前のアカウントが、もうあります"):
        requests.receive(SATO, found.id)
    assert requests.get(SATO, found.id).state == APPLY_FAILED


def test_the_password_is_handed_over_even_when_what_follows_fails(
    requests: Requests, graph: DemoGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """パスワードは、作ったときにしか分からない。チームに入れるのと、記録に失敗しても、渡す。"""
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    requests.approve(TANAKA, found.id)

    def broken(*args: object) -> bool:
        raise RuntimeError("down")

    monkeypatch.setattr(requests, "_enroll", broken)
    merge = requests._records.merge
    monkeypatch.setattr(
        requests._records,
        "merge",
        lambda table, key, fields: broken() if "PersonId" in fields else merge(table, key, fields),
    )

    done, upn, password = requests.receive(SATO, found.id)

    assert (upn, bool(password)) == ("kimura@example.com", True)
    assert (done.state, done.joined) == (DONE, False)
    assert any(person["userPrincipalName"] == "kimura@example.com" for person in graph.people)


def test_new_person_joins_the_team_once_entra_finds_them(
    requests: Requests, graph: DemoGraph
) -> None:
    """作った直後の人は、10 秒ほど、グループに足せない（400）。待って繰り返す。"""
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    requests.approve(TANAKA, found.id)
    graph.lag = 2

    done, _, _ = requests.receive(SATO, found.id)

    assert done.joined is True
    assert object_id("user", "kimura@example.com") in graph.team_members("sales-portal")


def test_without_a_domain_accounts_are_not_created(
    repo: RepoPaths,
    platform: Platform,
    hub: DemoGitHub,
    github: GitHubApp,
    records: Records,
    graph: DemoGraph,
) -> None:
    accounts = Accounts(GraphClient(DemoCredential(), transport=graph.transport()))
    forms = Forms(repo, replace(platform, user_domain=None), teams=hub.teams)
    no_domain = Requests(github, records, forms, "", accounts=accounts)

    with pytest.raises(Refused, match="アカウントのドメインが決まっていない"):
        no_domain.form("account", "sales-portal")


def test_new_account_must_change_its_password_at_first_sign_in() -> None:
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(201, json={"id": "new"})

    graph = GraphClient(DemoCredential(), transport=httpx.MockTransport(answer))
    person, password = Accounts(graph).create("木村 拓也", "k@x.jp")

    assert person.id == "new"
    assert sent[0]["passwordProfile"] == {
        "password": password,
        "forceChangePasswordNextSignIn": True,
    }
    assert sent[0]["mailNickname"] == "k"
    assert len({new_password() for _ in range(20)}) == 20


def test_account_that_was_taken_is_explained_in_the_language_of_the_screen(
    requests: Requests, graph: DemoGraph
) -> None:
    found = requests.submit(SATO, "account", "sales-portal", KIMURA, REASON)
    requests.approve(TANAKA, found.id)
    graph.people.append(
        {"id": "x", "displayName": "別の人", "userPrincipalName": "kimura@example.com", "mail": ""}
    )

    with i18n.using("en"), pytest.raises(Refused, match="already exists"):
        requests.receive(SATO, found.id)

    # 記録には、日本語で書いてある。見る人の言語で見せる。
    assert requests.get(SATO, found.id).note.startswith("このサインインの名前のアカウントが")
    with i18n.using("en"):
        assert requests.get(SATO, found.id).note.startswith("An account with this sign-in name")


def test_refusal_from_entra_is_told_in_the_language_of_the_screen() -> None:
    def answer(status: int, message: str) -> GraphError:
        request = httpx.Request("POST", "https://graph.microsoft.com/v1.0/users")
        body = {"error": {"code": "Denied", "message": message}}
        return GraphError(httpx.Response(status, json=body, request=request))

    forbidden = answer(403, "Insufficient privileges")
    failed = answer(500, "Service unavailable")

    with i18n.using("en"):
        assert refusal(forbidden, "create the account") == (
            "Entra ID did not let the portal create the account (Insufficient privileges). "
            "Tell a platform administrator."
        )
        assert refusal(failed, "create the account").startswith("Could not create the account")
    assert refusal(forbidden, "アカウントを作成").startswith(
        "Entra ID が、ポータルにアカウントを作成させませんでした"
    )
