"""entra スタックの仕様。チームのグループとアプリの登録が定義どおりで、
ID の Graph の権限が設計どおりであること。

    uv run pytest tests/spec/test_entra.py --live

plan 用の ID で読む（グループ、ユーザー、アプリの登録を読める。書けない）。
グループのメンバーは確かめない（チームの管理者が、ポータルで足し引きする）。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from alzkit import config, naming, seed
from alzkit.arm import ArmClient
from alzkit.config import Platform, Stack
from alzkit.graph import GraphClient, GraphError
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])
IDENTITY_API = "2024-11-30"
TEAMS = config.read_teams(PATHS.config)
APPLICATIONS = [
    (team, application)
    for team, definition in TEAMS.items()
    for application in definition.get("applications", [])
]


def _principal_id(arm: ArmClient, identity_id: str) -> str:
    return arm.get(identity_id, IDENTITY_API)["properties"]["principalId"]


def _owned(graph: GraphClient, principal_id: str) -> set[str]:
    """サービスプリンシパルが所有者のオブジェクト。"""
    return {item["id"] for item in graph.list(f"/servicePrincipals/{principal_id}/ownedObjects")}


def _settled(eventually: Callable[..., Any], check: Callable[[], None]) -> None:
    """作った直後のものが、Graph の読み取りにそろうまで待つ。

    Graph は、書いた直後の読み取りに、古い答えを返すことがある（「ない」や、足りない一覧）。
    検査は適用のすぐ後に、別の ID で読むので、そろうまで繰り返す。
    """

    def attempt() -> None:
        try:
            check()
        except GraphError as error:
            if error.status_code != 404:
                raise
            raise AssertionError(str(error)) from error

    eventually(attempt)


@pytest.mark.req("FR-IAM-07")
@pytest.mark.parametrize("team", sorted(TEAMS))
def test_team_group_matches_the_definition(
    graph: GraphClient, platform: Platform, eventually: Callable[..., Any], team: str
) -> None:
    name = naming.team_group_name(platform, team)
    expected = {
        "displayName": name,
        "description": TEAMS[team]["display_name"],
        "mailNickname": name,
        # Azure のロールを割り当てるためのセキュリティグループ。メールは使わない。
        "securityEnabled": True,
        "mailEnabled": False,
    }

    def check() -> None:
        group = graph.get(
            f"/groups(uniqueName='{name}')",
            **{"$select": "displayName,description,mailNickname,securityEnabled,mailEnabled"},
        )
        assert {key: group.get(key) for key in expected} == expected

    _settled(eventually, check)


@pytest.mark.req("FR-IAM-07")
def test_only_defined_teams_have_groups(
    graph: GraphClient, platform: Platform, eventually: Callable[..., Any]
) -> None:
    """消したチームのグループは、残っていないこと。"""
    prefix = naming.team_group_name(platform, "")

    def check() -> None:
        found = graph.list(
            "/groups",
            **{"$filter": f"startswith(displayName,'{prefix}')", "$select": "displayName"},
        )
        names = sorted(group["displayName"].removeprefix(prefix) for group in found)
        assert names == sorted(TEAMS)

    _settled(eventually, check)


@pytest.mark.req("FR-IAM-07", "FR-IAM-09")
def test_team_groups_are_owned_by_the_platform_and_the_portal(
    arm: ArmClient,
    graph: GraphClient,
    platform: Platform,
    team_group_id: Callable[[str], str],
    eventually: Callable[..., Any],
) -> None:
    """ポータルは、チームのグループの所有者なので、そのメンバーだけを変えられる。ほかのものは所有しない。"""
    directory = _principal_id(arm, naming.cicd_identity_id(platform, "directory"))
    portal = _principal_id(arm, naming.portal(platform).identity_id)

    def check() -> None:
        groups = {team_group_id(team) for team in TEAMS}
        assert groups <= _owned(graph, directory)
        assert _owned(graph, portal) == groups

    _settled(eventually, check)


@pytest.mark.req("FR-IAM-08")
@pytest.mark.parametrize(
    ("team", "application"),
    APPLICATIONS,
    ids=[f"{team}/{application['name']}" for team, application in APPLICATIONS],
)
def test_application_matches_the_definition_and_has_no_secret(
    arm: ArmClient,
    graph: GraphClient,
    platform: Platform,
    eventually: Callable[..., Any],
    team: str,
    application: dict[str, Any],
) -> None:
    unique_name = naming.application_unique_name(platform, team, application["name"])
    path = f"/applications(uniqueName='{unique_name}')"
    directory = _principal_id(arm, naming.cicd_identity_id(platform, "directory"))

    def check() -> None:
        found = graph.get(path)

        assert found["displayName"] == application["display_name"]
        assert found["signInAudience"] == "AzureADMyOrg"
        assert found["web"]["redirectUris"] == application.get("web_redirect_uris", [])
        assert found["spa"]["redirectUris"] == application.get("spa_redirect_uris", [])
        assert found["web"]["implicitGrantSettings"] == {
            "enableIdTokenIssuance": False,
            "enableAccessTokenIssuance": False,
        }
        # シークレットも証明書もない。フェデレーション資格情報だけで、アプリとして動く。
        assert found["passwordCredentials"] == []
        assert found["keyCredentials"] == []
        credentials = {
            item["name"]: (item["issuer"], item["subject"], item["audiences"])
            for item in graph.list(f"{path}/federatedIdentityCredentials")
        }
        assert credentials == {
            credential["name"]: (
                *naming.application_credential(platform, credential).values(),
                [naming.ENTRA_TOKEN_EXCHANGE_AUDIENCE],
            )
            for credential in application.get("federated_credentials", [])
        }
        # 所有者は基盤（directory）だけ。チームの人は、シークレットを足せない。
        assert [owner["id"] for owner in graph.list(f"{path}/owners")] == [directory]
        # サインインに使う、テナントの中での実体がある。
        assert graph.get_or_none(f"/servicePrincipals(appId='{found['appId']}')") is not None

    _settled(eventually, check)


@pytest.mark.req("FR-IAM-09", "NFR-SEC-01")
def test_identities_hold_exactly_the_designed_graph_permissions(
    arm: ArmClient, graph: GraphClient, platform: Platform, stacks: list[Stack]
) -> None:
    """Graph の権限は、種まきが与えたものだけ。ほかの CI 用の ID は、Graph の権限を持たない。"""
    microsoft_graph = graph.get(
        f"/servicePrincipals(appId='{seed.MICROSOFT_GRAPH_APP_ID}')", **{"$select": "id,appRoles"}
    )
    names = {role["id"]: role["value"] for role in microsoft_graph["appRoles"]}
    expected = {
        naming.cicd_identity_id(platform, name): set(permissions)
        for name, permissions in seed.GRAPH_PERMISSIONS.items()
    }
    expected[naming.portal(platform).identity_id] = set(seed.PORTAL_GRAPH_PERMISSIONS)
    for identity in {stack.identity for stack in stacks} | {"plan"}:
        expected.setdefault(naming.cicd_identity_id(platform, identity), set())

    for identity_id, permissions in expected.items():
        principal_id = _principal_id(arm, identity_id)
        held = {
            names[item["appRoleId"]]
            for item in graph.list(f"/servicePrincipals/{principal_id}/appRoleAssignments")
            if item["resourceId"] == microsoft_graph["id"]
        }
        assert held == permissions, identity_id
