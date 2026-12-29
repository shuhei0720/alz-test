"""権限の台帳（FR-PRT-33）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit import naming
from alzkit.arm import ArmError
from alzkit.config import Platform
from alzkit.graph import GraphClient
from alzportal import demo_access
from alzportal.access import Access, Principals
from alzportal.demo_azure import DemoCredential
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.demo_teams import DemoGraph
from alzportal.directory import Directory
from alzportal.vault import jwk

from .conftest import sign_in

LEDGER = "/api/ledger/access"
TEAM = "alz-team-sales-portal"


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _rows(client: TestClient, persona: str) -> list[dict[str, Any]]:
    found = sign_in(client, persona).get(LEDGER).json()
    assert found["available"] and found["named"]
    return found["assignments"]


def _summary(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    who = row["principal"].get("display_name") or row["principal"]["id"]
    return (row["landing_zone"], row["scope_name"], row["role"], who, row["origin"])


@pytest.mark.req("FR-PRT-33")
def test_admin_sees_who_holds_which_role_and_who_granted_it(client: TestClient) -> None:
    rows = _rows(client, "tanaka")

    mine = {_summary(row): row for row in rows if row["kind"] == "landing_zone"}
    # 払い出しの定義の使う人。チームのグループには、チームの名前を添える。
    team = mine[
        ("sales-portal", demo_access.SALES, "Contributor", "alz-team-sales-portal", "definition")
    ]
    assert team["principal"]["team"] == "sales-portal"
    assert team["entry"]["role"] == "contributor"
    # カスタムの Private DNS ゾーンのレコードの権限も、使う人から作る。
    zone = mine[
        (
            "sales-portal",
            "sales-portal.internal",
            "alz-dns-records",
            "alz-team-sales-portal",
            "definition",
        )
    ]
    assert (zone["resource_type"], zone["entry"]["zone"], zone["custom_role"]) == (
        "microsoft.network/privatednszones",
        "sales-portal.internal",
        True,
    )
    # 基盤の ID（サブスクリプションを作った ID）と、Azure のサービス
    # （ポリシー、Defender for Cloud）。
    assert ("sales-portal", demo_access.SALES, "Owner", "id-alz-cicd-vending", "platform") in mine
    assert (
        "sales-portal",
        demo_access.SALES,
        "Defender Agentless VM Scan",
        "Microsoft Defender for Cloud Servers Scanner Resource Provider",
        "azure",
    ) in mine
    # IaC の外で、手で付けたもの。リソースグループだけへの割り当ても出す。
    shared = mine[("sales-portal", "rg-shared", "Contributor", "鈴木 一郎", "manual")]
    assert (shared["scope_kind"], shared["principal"]["detail"]) == (
        "resource_group",
        "suzuki@example.com",
    )
    assert ("data-lab", demo_access.DATA_LAB, "Owner", "高橋 健", "manual") in mine
    # 相手が Entra ID から消えた。
    gone = next(row for row in rows if row["principal"]["id"] == demo_access.GONE)
    assert (gone["status"], gone["origin"]) == ("orphaned", "manual")
    assert {row["status"] for row in rows if row is not gone} == {"active"}

    # 基盤のもの。検証用の階層は出さない。
    platform = {_summary(row) for row in rows if row["kind"] == "platform"}
    assert platform == {
        ("", "alz", "Reader", "id-alz-portal", "platform"),
        ("", "alz", "User Access Administrator", "田中 恵", "manual"),
        ("", "alz-landingzones", "Contributor", "Deploy-MDFC-Config-H224", "platform"),
    }
    # 払い出しのものが先、払い出しの中では、サブスクリプション、リソースグループ、リソースの順。
    kinds = [row["kind"] for row in rows]
    assert kinds == sorted(kinds, key=lambda kind: kind != "landing_zone")


@pytest.mark.req("FR-PRT-33", "FR-PRT-04")
@pytest.mark.parametrize(
    ("persona", "landing_zones"),
    [
        ("sato", {"sales-portal", "data-lab"}),
        # リソースグループだけへの割り当ては、サブスクリプションを見る根拠にならない
        # （ホームと同じ）。
        ("suzuki", {"recruit-site"}),
        ("yamada", set()),
    ],
)
def test_people_see_only_their_subscriptions(
    client: TestClient, persona: str, landing_zones: set[str]
) -> None:
    rows = _rows(client, persona)

    assert {row["landing_zone"] for row in rows} == landing_zones
    assert all(row["kind"] == "landing_zone" for row in rows)


@pytest.mark.req("FR-PRT-33")
def test_access_not_yet_made_is_pending(client: TestClient, graph: DemoGraph) -> None:
    # チームのグループがまだない。払い出しのパイプラインは、その使う人を飛ばす。
    graph.not_created.add("sales-portal")

    rows = _rows(client, "tanaka")

    waiting = [row for row in rows if row["status"] == "pending"]
    assert [
        (row["landing_zone"], row["principal"].get("team"), row["role"]) for row in waiting
    ] == [("sales-portal", "sales-portal", "Contributor")]
    assert waiting[0]["origin"] == "definition"
    # ゾーンのレコードの権限は、作成待ちにしない（ゾーンの台帳で見る）。
    assert not [
        row for row in rows if row["entry"] and row["entry"]["zone"] and row["status"] == "pending"
    ]


@pytest.mark.req("FR-PRT-33", "FR-IAM-08")
def test_team_application_in_the_definition_is_named_after_the_definition(
    client: TestClient,
) -> None:
    """定義の使う人のアプリ（<チーム>/<アプリ>）は、そのサービスプリンシパルへの割り当てになる。

    サービスプリンシパルには一意な名前がないので、定義から作ったものに、定義の書き方を添える。
    """
    rows = _rows(client, "tanaka")

    found = [row for row in rows if row["principal"].get("application") == "sales-portal/web"]
    assert {_summary(row) for row in found} == {
        ("sales-portal", demo_access.SALES, "Contributor", "営業ポータル", "definition"),
        ("sales-portal", "sales-portal.internal", "alz-dns-records", "営業ポータル", "definition"),
    }
    assert {row["status"] for row in found} == {"active"}
    (subscription,) = [row for row in found if row["scope_kind"] == "subscription"]
    assert subscription["principal"]["type"] == "ServicePrincipal"
    assert "team" not in subscription["principal"]
    assert (subscription["entry"]["application"], subscription["entry"]["role"]) == (
        "sales-portal/web",
        "contributor",
    )


@pytest.mark.req("FR-PRT-33", "FR-IAM-08")
def test_application_not_yet_registered_is_pending(
    client: TestClient, graph: DemoGraph, platform: Platform
) -> None:
    # アプリの登録がまだない。払い出しのパイプラインは、その使う人を飛ばす。
    graph.registered.discard(naming.application_unique_name(platform, "sales-portal", "web"))

    waiting = [row for row in _rows(client, "tanaka") if row["status"] == "pending"]

    assert [
        (row["principal"].get("application"), row["principal"]["type"], row["role"], row["origin"])
        for row in waiting
    ] == [("sales-portal/web", "ServicePrincipal", "Contributor", "definition")]


@pytest.mark.req("FR-PRT-33")
def test_without_names_rows_keep_their_ids(
    client: TestClient, platform: Platform, directory: Directory
) -> None:
    # Microsoft Graph が読めない。相手は ID で出し、消えたとは言わない。
    # （client を作ると、見本の Azure と Graph がつながり、チームのグループが見える）
    access = Access(platform, directory, directory.graph, lambda wanted: None)

    found = access.ledger(BY_KEY["tanaka"].principal)

    assert (found["available"], found["named"]) == (True, False)
    assert {row["status"] for row in found["assignments"]} == {"active", "orphaned"}
    gone = [row for row in found["assignments"] if row["status"] == "orphaned"]
    assert [row["principal"]["type"] for row in gone] == ["Unknown"]
    # 名前がなくても、割り当ての名前（uuidv5）から、基盤と定義のものは見分けられる。
    origins = {row["origin"] for row in found["assignments"]}
    assert {"definition", "platform", "manual"} <= origins


@pytest.mark.req("FR-PRT-33")
def test_without_resource_graph_nothing_is_pending(
    client: TestClient, platform: Platform, directory: Directory
) -> None:
    def failing(query: str) -> list[dict[str, Any]]:
        asked = httpx.Request("POST", "https://management.azure.com/")
        raise ArmError(httpx.Response(403, json={"error": {"code": "Denied"}}, request=asked))

    access = Access(platform, directory, failing, lambda wanted: {})

    assert access.ledger(BY_KEY["tanaka"].principal) == {
        "assignments": [],
        "available": False,
        "named": True,
    }


def test_principals_are_looked_up_in_chunks(graph: DemoGraph) -> None:
    asked: list[str] = []
    transport = graph.transport()

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return transport.handle_request(request)

    people = Principals(GraphClient(DemoCredential(), transport=httpx.MockTransport(handle)))
    wanted = {f"00000000-0000-4000-8000-{index:012d}": "User" for index in range(20)}
    wanted[demo_access.TAKAHASHI] = "User"
    wanted[demo_access.VENDING] = "ServicePrincipal"

    found = people.describe(wanted)

    assert found is not None
    assert found[demo_access.TAKAHASHI]["display_name"] == "高橋 健"
    assert found[demo_access.VENDING]["resource"].endswith("/id-alz-cicd-vending")
    # 15 ずつ（Graph の `in` の上限）。2 回目は、覚えているものを使う。
    assert asked == ["/v1.0/users", "/v1.0/users", "/v1.0/servicePrincipals"]
    people.describe(wanted)
    assert len(asked) == 3
