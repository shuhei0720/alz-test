"""チームの申請。チームの作成、チームの変更、アプリの登録。"""

from __future__ import annotations

import time
from typing import Any

import pytest

from alzkit import config
from alzportal.demo_github import PACE, DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.demo_teams import TEAMS, DemoGraph
from alzportal.forms import Invalid
from alzportal.request_states import APPLYING, DONE, Refused
from alzportal.requests import Requests
from alzportal.vault import jwk

SATO = BY_KEY["sato"].principal
TANAKA = BY_KEY["tanaka"].principal
YAMADA = BY_KEY["yamada"].principal

REASON = "広報サイトを作るので、広報のチームを用意したい。"
PRESS = {
    "name": "press",
    "display_name": "広報チーム",
    "description": "広報サイトを作り、運用する。",
    "admins": ["yamada@example.com"],
}
SALES_TEAM = "config/teams/sales-portal.yaml"
SALES = {key: TEAMS["sales-portal"][key] for key in ("display_name", "description", "admins")}
"""チームの変更の申請で、書ける項目。"""
API = {
    "name": "api",
    "display_name": "営業ポータルの API",
    "federated_credentials": [
        {"name": "web-app", "managed_identity": "12345678-1234-4123-8123-123456789abc"}
    ],
}

pytestmark = pytest.mark.req("FR-IAM-10")


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


@pytest.fixture
def later(hub: DemoGitHub) -> Any:
    """見本の GitHub の時計を、検査 1 つ分ずつ進める。"""
    now = [time.time()]
    hub.clock = lambda: now[0]

    def advance(steps: float) -> None:
        now[0] += steps * PACE

    return advance


def test_new_team_starts_with_the_requester_as_its_admin(requests: Requests) -> None:
    form = requests.form("team", "", YAMADA)

    assert form["value"] == {"admins": ["yamada@example.com"]}
    assert list(form["schema"]["properties"]) == [
        "name",
        "display_name",
        "description",
        "admins",
        "applications",
    ]
    assert form["schema"]["properties"]["name"]["pattern"] == config.TEAM_NAME
    # チームの変更は、いまの定義から始める。アプリの登録は、変更の申請では出さない。
    change = requests.form("team_change", "sales-portal")
    assert change["value"] == SALES
    assert requests.form("application", "sales-portal")["value"] == {
        "applications": TEAMS["sales-portal"]["applications"]
    }
    with pytest.raises(Refused, match="このチームの定義が、見つかりません"):
        requests.form("team_change", "no-such-team")


def test_new_team_is_a_new_file_applied_by_the_entra_stack(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    applied: list[str] = []
    hub.on_applied = lambda path, definition: applied.append(path)

    found = requests.submit(YAMADA, "team", "", PRESS, REASON)

    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == ["config/teams/press.yaml"]
    text = pull["changed"]["config/teams/press.yaml"]
    assert text.startswith("# チームの定義。ポータルの申請で書いた。")
    assert config.parse_yaml(text) == {key: item for key, item in PRESS.items() if key != "name"}
    assert pull["title"] == f"申請 {found.id}: チームの作成（press）"
    assert (found.team, found.landing_zone, found.display_name) == ("press", "", "広報チーム")
    assert [change.label for change in found.changes] == [
        "表示名",
        "説明",
        "チームの管理者",
    ]

    later(5)
    assert requests.approve(TANAKA, found.id).state == APPLYING
    assert "press" in hub.teams()
    later(5)
    done = requests.get(YAMADA, found.id)
    assert done is not None
    assert done.state == DONE
    assert applied == ["config/teams/press.yaml"]


def test_personal_account_starts_as_admin_by_its_name_in_the_tenant(
    requests: Requests, graph: DemoGraph, hub: DemoGitHub
) -> None:
    """個人の Microsoft アカウントは、サインインのアドレスが、テナントでの名前（UPN）と違う。

    アドレスのままでは「テナントにいません」で断られるので、はじめの値を、UPN にする。
    """
    name = "yamada_outlook.example#EXT#@contoso.onmicrosoft.com"
    person = next(item for item in graph.people if item["id"] == YAMADA.object_id)
    person["userPrincipalName"] = name

    form = requests.form("team", "", YAMADA)
    assert form["value"] == {"admins": [name]}

    requests.submit(YAMADA, "team", "", {**PRESS, **form["value"]}, REASON)
    (pull,) = hub.pulls.values()
    assert config.parse_yaml(pull["changed"]["config/teams/press.yaml"])["admins"] == [name]


def test_team_name_is_not_taken_twice(requests: Requests) -> None:
    with pytest.raises(Invalid) as taken:
        requests.submit(YAMADA, "team", "", {**PRESS, "name": "recruit"}, REASON)
    assert taken.value.problems == [
        {"location": "/name", "message": "同じ名前のチームが、すでにあります"}
    ]

    requests.submit(YAMADA, "team", "", PRESS, REASON)
    with pytest.raises(Refused, match="このチームには、進行中の申請があります"):
        requests.submit(SATO, "team", "", {**PRESS, "admins": ["sato@example.com"]}, REASON)


def test_team_admins_must_be_people_in_the_tenant(requests: Requests) -> None:
    admins = ["sato@example.com", "nobody@example.com"]

    with pytest.raises(Invalid) as unknown:
        requests.submit(SATO, "team_change", "sales-portal", {**SALES, "admins": admins}, REASON)

    assert unknown.value.problems == [
        {"location": "/admins/1", "message": "このサインインの名前の人は、テナントにいません"}
    ]


def test_application_is_added_but_not_removed(requests: Requests, hub: DemoGitHub) -> None:
    web = TEAMS["sales-portal"]["applications"][0]

    with pytest.raises(Invalid) as removed:
        requests.submit(SATO, "application", "sales-portal", {"applications": [API]}, REASON)
    assert removed.value.problems == [
        {
            "location": "/applications",
            "message": "アプリの登録（web）は、申請では消せません（名前も変えられません）。"
            "消すと、アプリケーション ID が戻らないので、基盤管理者に問い合わせてください",
        }
    ]

    found = requests.submit(
        SATO, "application", "sales-portal", {"applications": [web, API]}, REASON
    )

    (pull,) = hub.pulls.values()
    written = config.parse_yaml(pull["changed"][SALES_TEAM])
    # 変えるのは、アプリの登録だけ。表示名やチームの管理者は、そのまま。
    assert written == {**TEAMS["sales-portal"], "applications": [web, API]}
    assert found.team == "sales-portal"


def test_credential_names_one_way_to_sign_in(requests: Requests) -> None:
    both = {
        **API,
        "federated_credentials": [
            {
                "name": "web-app",
                "managed_identity": "12345678-1234-4123-8123-123456789abc",
                "github": {"repository": "contoso/api", "environment": "production"},
            }
        ],
    }
    web = TEAMS["sales-portal"]["applications"][0]

    with pytest.raises(Invalid) as invalid:
        requests.submit(SATO, "application", "sales-portal", {"applications": [web, both]}, REASON)

    assert invalid.value.problems == [
        {
            "location": "/applications/1/federated_credentials/0",
            "message": "「GitHub Actions」か、「マネージド ID」の、どちらか一方を書いてください",
        }
    ]


def test_team_and_landing_zone_of_the_same_name_do_not_wait_for_each_other(
    requests: Requests,
) -> None:
    requests.submit(
        SATO,
        "team_change",
        "sales-portal",
        {**SALES, "description": "営業ポータルを作る。"},
        REASON,
    )

    # 払い出しの営業ポータルは、別の対象。
    requests.submit(SATO, "budget", "sales-portal", {"budget": 50000}, REASON)
    with pytest.raises(Refused, match="このチームには、進行中の申請があります"):
        requests.submit(
            SATO,
            "application",
            "sales-portal",
            {"applications": [*TEAMS["sales-portal"]["applications"], API]},
            REASON,
        )
