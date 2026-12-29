from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit import config, naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.api.common import Services
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.entra_logs import EntraLogs, titles

from .conftest import sign_in


@pytest.mark.req("FR-MGT-04")
def test_administrators_see_how_each_entra_id_log_arrives(
    client: TestClient, repo: RepoPaths
) -> None:
    found = sign_in(client, "tanaka").get("/api/platform/entra-logs")

    assert found.status_code == 200
    body = found.json()
    assert body["days"] == 7
    logs = {item["category"]: item for item in body["logs"]}
    # config/logging.yaml で送ることにした種類が、その順に並ぶ。
    assert list(logs) == config.load_logging(repo.config).entra_id_logs
    assert logs["SignInLogs"]["table"] == "SigninLogs"
    assert logs["AuditLogs"]["rows"] == 412
    assert logs["AuditLogs"]["last"].endswith("Z")
    # 届いていない種類は、0 件で、時刻がない。
    assert logs["ServicePrincipalSignInLogs"] | {"title": ""} == {
        "category": "ServicePrincipalSignInLogs",
        "table": "AADServicePrincipalSignInLogs",
        "title": "",
        "rows": 0,
        "last": None,
    }


@pytest.mark.req("FR-MGT-04")
def test_entra_id_logs_are_for_administrators_after_the_deployment(client: TestClient) -> None:
    assert sign_in(client, "sato").get("/api/platform/entra-logs").status_code == 403
    sign_in(client, "tanaka")

    client.post("/api/demo/state", json={"state": "none"})
    assert client.get("/api/platform/entra-logs").status_code == 409


@pytest.mark.req("FR-MGT-04")
def test_missing_workspace_is_told_as_not_there_yet(
    client: TestClient, azure: DemoAzure, services: Services
) -> None:
    """最初のデプロイや削除の途中。階層はあるが、ワークスペースがない。読み取りの失敗にしない。"""
    sign_in(client, "tanaka")
    azure._has = lambda stack: stack != "management"  # type: ignore[method-assign]
    services.entra_logs.forget()

    told = client.get("/api/platform/entra-logs")

    assert told.status_code == 409
    assert "運用ログのワークスペースが、まだありません" in told.json()["detail"]


@pytest.mark.req("FR-MGT-04")
def test_nothing_arrived_when_the_setting_is_missing(client: TestClient, azure: DemoAzure) -> None:
    azure.entra_logs = {}

    logs = sign_in(client, "tanaka").get("/api/platform/entra-logs").json()["logs"]

    assert {(item["rows"], item["last"]) for item in logs} == {(0, None)}


@pytest.mark.req("FR-MGT-04")
def test_only_the_configured_tables_are_searched_for_a_week(
    repo: RepoPaths, platform: Platform
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"tables": []})

    with ArmClient(DemoCredential(), transport=httpx.MockTransport(handler)) as arm:
        logs = EntraLogs(platform, arm, ["AuditLogs", "ManagedIdentitySignInLogs"])
        assert [(item.table, item.rows) for item in logs.arrivals()] == [
            ("AuditLogs", 0),
            ("AADManagedIdentitySignInLogs", 0),
        ]
        # 覚えている間は、聞き直さない。
        logs.arrivals()

    assert len(seen) == 1
    workspace = naming.platform_resources(platform)["log_analytics_workspace_id"]
    assert seen[0].url.path == f"{workspace}/query"
    body = json.loads(seen[0].content)
    assert body["timespan"] == "P7D"
    # ない表があっても、失敗しない（isfuzzy）。
    assert "isfuzzy=true AuditLogs, AADManagedIdentitySignInLogs\n" in body["query"]


# --- 英語（ADR-0048） ---------------------------------------------------------


@pytest.mark.req("FR-MGT-04")
def test_names_of_the_logs_follow_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "tanaka")
    english = client.get("/api/platform/entra-logs", headers={"Accept-Language": "en"}).json()
    japanese = client.get("/api/platform/entra-logs").json()

    titles = {item["category"]: item["title"] for item in english["logs"]}
    assert titles["AuditLogs"] == "Audit logs (changes to users, groups, apps and roles)"
    assert titles["SignInLogs"] == "User sign-ins"
    assert {item["category"]: item["title"] for item in japanese["logs"]}["SignInLogs"] == (
        "人のサインイン"
    )
    # 数は、言語によらない（同じ読み取りを覚えている）。
    assert [item["rows"] for item in english["logs"]] == [item["rows"] for item in japanese["logs"]]


def test_every_kind_of_log_has_a_name_in_both_languages() -> None:
    for language in i18n.LANGUAGES:
        with i18n.using(language):
            assert set(titles()) == set(config.ENTRA_ID_LOG_TABLES), language
