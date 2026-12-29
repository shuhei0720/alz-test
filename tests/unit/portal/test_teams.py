from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from alzkit.config import Platform
from alzkit.graph import GraphClient
from alzportal import i18n
from alzportal.auth import Principal
from alzportal.demo_azure import DemoCredential
from alzportal.demo_github import DemoGitHub
from alzportal.demo_personas import BY_KEY
from alzportal.demo_teams import DemoGraph, object_id
from alzportal.records import Records
from alzportal.teams import SHOWN_FOR, NotAllowed, NotFound, NotReady, Teams

from .conftest import sign_in

pytestmark = pytest.mark.req("FR-IAM-07", "FR-PRT-29")

SATO = BY_KEY["sato"].principal
SUZUKI = BY_KEY["suzuki"].principal
TANAKA = BY_KEY["tanaka"].principal
YAMADA = BY_KEY["yamada"].principal
# 営業ポータルの開発チームのメンバー。チームの管理者ではない。
TAKAHASHI = Principal(
    "55555555-5555-4555-8555-555555555555", "高橋 健", "takahashi@example.com", False
)
NAKAMURA = "88888888-8888-4888-8888-888888888888"
EXTERNAL = "yamada_outlook.example#EXT#@contoso.onmicrosoft.com"


def _names(teams: Teams, who: Principal) -> list[str]:
    return [team.name for team in teams.visible_to(who)]


def _members(teams: Teams, who: Principal, name: str) -> list[str]:
    return [person.name for person in teams.get(who, name).members]


def test_people_see_the_teams_they_run_or_belong_to(teams: Teams) -> None:
    assert _names(teams, SATO) == ["sales-portal"]
    assert _names(teams, SUZUKI) == ["recruit"]
    assert _names(teams, TAKAHASHI) == ["sales-portal"]
    assert _names(teams, YAMADA) == []
    assert _names(teams, TANAKA) == ["recruit", "sales-portal"]


def test_team_shows_its_people_applications_and_subscriptions(
    teams: Teams, platform: Platform
) -> None:
    team = teams.get(SATO, "sales-portal")

    assert team.group_name == f"{platform.root_id}-team-sales-portal"
    assert [(person.name, person.upn) for person in team.admins] == [
        ("佐藤 花子", "sato@example.com")
    ]
    assert [person.name for person in team.members] == ["伊藤 さくら", "佐藤 花子", "高橋 健"]
    (application,) = team.applications
    assert application.client_id == object_id(
        "application", f"{platform.root_id}-app-sales-portal-web"
    )
    assert application.credentials == ["GitHub Actions: contoso/sales-portal の環境 production"]
    assert [(grant.landing_zone, grant.role) for grant in team.grants] == [
        ("sales-portal", "contributor")
    ]
    assert team.manageable


def test_team_admin_adds_and_removes_members_without_a_request(
    teams: Teams, graph: DemoGraph
) -> None:
    added = teams.add(SATO, "sales-portal", NAKAMURA)

    assert "中村 由美" in [person.name for person in added.members]
    assert NAKAMURA in graph.members["sales-portal"]

    removed = teams.remove(SATO, "sales-portal", NAKAMURA)

    assert "中村 由美" not in [person.name for person in removed.members]
    assert NAKAMURA not in graph.members["sales-portal"]
    # だれが、だれを、どうしたかが、新しい順に残る。
    assert [(change.who, change.action, change.person) for change in removed.history] == [
        ("佐藤 花子", "removed", "中村 由美（nakamura@example.com）"),
        ("佐藤 花子", "added", "中村 由美（nakamura@example.com）"),
    ]


def test_adding_someone_twice_changes_nothing(teams: Teams, graph: DemoGraph) -> None:
    teams.add(SATO, "sales-portal", NAKAMURA)
    teams.add(SATO, "sales-portal", NAKAMURA)

    assert graph.members["sales-portal"].count(NAKAMURA) == 1
    assert len(teams.get(SATO, "sales-portal").history) == 1


def test_only_team_admins_and_platform_admins_change_members(
    teams: Teams, graph: DemoGraph
) -> None:
    with pytest.raises(NotAllowed):
        teams.add(TAKAHASHI, "sales-portal", NAKAMURA)
    # ほかのチームは、見えもしない。
    with pytest.raises(NotFound):
        teams.add(SUZUKI, "sales-portal", NAKAMURA)
    with pytest.raises(NotFound):
        teams.candidates(YAMADA, "recruit", "na")

    teams.add(TANAKA, "recruit", NAKAMURA)

    assert NAKAMURA in graph.members["recruit"]


@pytest.mark.req("FR-IAM-10")
def test_sign_in_name_is_the_one_in_the_tenant(teams: Teams, graph: DemoGraph) -> None:
    """個人の Microsoft アカウントは、サインインのアドレスと、テナントでの名前が違う。"""
    person = next(item for item in graph.people if item["id"] == YAMADA.object_id)
    person["userPrincipalName"] = EXTERNAL

    assert teams.sign_in_name(YAMADA) == EXTERNAL
    # テナントで見つからなければ、サインインに使ったアドレスのまま。
    stranger = replace(YAMADA, object_id="99999999-9999-4999-8999-999999999999")
    assert teams.sign_in_name(stranger) == YAMADA.email


def test_people_are_found_by_the_start_of_their_names(teams: Teams) -> None:
    assert [person.name for person in teams.candidates(SATO, "sales-portal", "naka")] == [
        "中村 由美"
    ]
    assert [person.name for person in teams.candidates(SATO, "sales-portal", "中村")] == [
        "中村 由美"
    ]
    # 1 文字では探さない。引用符は、条件を壊さない。
    assert teams.candidates(SATO, "sales-portal", "n") == []
    assert teams.candidates(SATO, "sales-portal", "n' or 1 eq 1") == []


def test_change_is_shown_until_graph_catches_up(
    platform: Platform, graph: DemoGraph, hub: DemoGitHub, records: Records
) -> None:
    now = [0.0]
    client = GraphClient(DemoCredential(), transport=graph.transport())
    teams = Teams(
        platform, client, hub.teams, hub.definitions, records, remember=0, clock=lambda: now[0]
    )
    teams.add(SATO, "sales-portal", NAKAMURA)
    # Graph の読みが、まだ追いついていない。
    graph.members["sales-portal"].remove(NAKAMURA)

    assert "中村 由美" in _members(teams, SATO, "sales-portal")

    now[0] += SHOWN_FOR + 1

    assert "中村 由美" not in _members(teams, SATO, "sales-portal")


def test_member_just_added_cannot_be_removed_yet(teams: Teams, graph: DemoGraph) -> None:
    teams.add(SATO, "sales-portal", NAKAMURA)
    # Graph は、足したばかりのメンバーを、まだ見つけられない（404）。
    graph.members["sales-portal"].remove(NAKAMURA)

    with pytest.raises(NotReady, match="1 分ほど"):
        teams.remove(SATO, "sales-portal", NAKAMURA)


def test_team_waits_for_its_group(teams: Teams, graph: DemoGraph) -> None:
    graph.not_created.add("recruit")

    team = teams.get(SUZUKI, "recruit")

    assert team.group_id == "" and team.members == []
    with pytest.raises(NotReady, match="まだ Entra ID にありません"):
        teams.add(SUZUKI, "recruit", NAKAMURA)


def test_group_the_portal_does_not_own_is_refused(teams: Teams, graph: DemoGraph) -> None:
    graph.not_owned.add("recruit")

    with pytest.raises(NotReady, match="変えさせません"):
        teams.add(SUZUKI, "recruit", NAKAMURA)
    assert NAKAMURA not in graph.members["recruit"]
    assert teams.get(SUZUKI, "recruit").history == []


def test_teams_are_explained_in_the_language_of_the_screen(
    client: TestClient, teams: Teams, graph: DemoGraph
) -> None:
    sign_in(client, "sato")

    shown = client.get("/api/teams/sales-portal", headers={"Accept-Language": "en"}).json()

    assert shown["applications"][0]["credentials"] == [
        "GitHub Actions: environment production of contoso/sales-portal"
    ]
    graph.not_created.add("recruit")
    with i18n.using("en"), pytest.raises(NotReady, match="not in Entra ID yet"):
        teams.add(SUZUKI, "recruit", NAKAMURA)
