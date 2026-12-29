"""ファイアウォールのルールの台帳（FR-PRT-34）と、穴あけの申請（FR-NET-18）。"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzkit import config
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES, PROFILE
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.forms import Invalid
from alzportal.requests import Requests
from alzportal.vault import jwk

from .conftest import sign_in

SATO = BY_KEY["sato"].principal
SUZUKI = BY_KEY["suzuki"].principal
TANAKA = BY_KEY["tanaka"].principal

LEDGER = "/api/ledger/firewall"
REASON = "注文のデータを、取引先へ送れるようにしたい。"
SALES_FILE = "config/landing-zones/sales-portal.yaml"
COMMON = {"azure-monitor", "windows-update", "windows-activation", "time"}
SALES = {"payment-api", "partner-sftp"}


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _ledger(client: TestClient, persona: str) -> dict[str, Any]:
    found: dict[str, Any] = sign_in(client, persona).get(LEDGER).json()
    return found


def _rules(found: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(rule["landing_zone"], rule["name"]): rule for rule in found["rules"]}


def _put(hub: DemoGitHub, name: str, definition: dict[str, Any]) -> None:
    hub.files[f"config/landing-zones/{name}.yaml"] = json.dumps(definition)


# --- free（ファイアウォールがない） --------------------------------------


@pytest.mark.req("FR-PRT-34")
def test_admin_sees_the_common_rules_and_every_landing_zone_rule(client: TestClient) -> None:
    found = _ledger(client, "tanaka")

    assert found["firewall"] is False
    rules = _rules(found)
    assert {name for owner, name in rules if owner == ""} == COMMON
    assert {name for owner, name in rules if owner == "sales-portal"} == SALES
    # 共通ルールが先。どれも、ファイアウォールがないので効いていない。
    assert [rule["scope"] for rule in found["rules"]][: len(COMMON)] == ["common"] * len(COMMON)
    assert {rule["status"] for rule in found["rules"]} == {"inactive"}
    # 共通ルールを変えられるのは、基盤管理者だけ。
    assert all(rule["can_request"] for rule in found["rules"])
    # ルールのまとまりの数は、基盤管理者にだけ見せる。
    assert found["used"] == {"japaneast": 1, "japanwest": 0}
    assert found["limit"] == 89


@pytest.mark.req("FR-PRT-34")
def test_rules_carry_what_they_let_through(client: TestClient) -> None:
    rules = _rules(_ledger(client, "sato"))

    sftp = rules[("sales-portal", "partner-sftp")]
    assert (sftp["type"], sftp["direction"], sftp["display_name"]) == (
        "network",
        "outbound",
        "営業ポータル",
    )
    assert (sftp["addresses"], sftp["protocols"], sftp["ports"]) == (
        ["203.0.113.10"],
        ["TCP"],
        ["22"],
    )
    # 送信元は、その払い出しの VNet（IPAM が割り当てた範囲）。
    assert sftp["sources"] == [] and len(sftp["networks"]) == 1
    assert sftp["regions"] == ["japaneast"]
    # 共通ルールの送信元は、すべてのスポーク（払い出し用のプール）。
    monitor = rules[("", "azure-monitor")]
    assert monitor["regions"] == ["japaneast", "japanwest"]
    assert len(monitor["networks"]) == 2


@pytest.mark.req("FR-PRT-34")
def test_people_see_the_common_rules_and_those_of_their_landing_zones(
    client: TestClient,
) -> None:
    sato = _ledger(client, "sato")

    assert {owner for owner, _ in _rules(sato)} == {"", "sales-portal"}
    # 共通ルールは、見られるが、変えられない。自分の払い出しのルールは、変える申請ができる。
    assert not any(rule["can_request"] for rule in sato["rules"] if rule["scope"] == "common")
    assert all(rule["can_request"] for rule in sato["rules"] if rule["scope"] != "common")
    # 申請への入口は、corp で VNet のある払い出し。data-lab は読み取りだけなので、申請できない。
    assert {(item["landing_zone"], item["can_request"]) for item in sato["landing_zones"]} == {
        ("sales-portal", True),
        ("data-lab", False),
    }
    assert sato["used"] == {}
    # online の払い出し（採用サイト）には、ルールを書けない。共通ルールだけが見える。
    suzuki = _ledger(client, "suzuki")
    assert {owner for owner, _ in _rules(suzuki)} == {""}
    assert suzuki["landing_zones"] == []
    assert {owner for owner, _ in _rules(_ledger(client, "yamada"))} == {""}


@pytest.mark.req("FR-PRT-30")
def test_subscription_ledger_lists_the_firewall_rules(client: TestClient) -> None:
    rows = sign_in(client, "sato").get("/api/ledger/subscriptions").json()
    sales = next(row for row in rows if row["landing_zone"] == "sales-portal")

    assert sales["firewall_rules"] == ["payment-api", "partner-sftp"]


# --- production（ファイアウォールがある） ---------------------------------


class TestProduction:
    """Azure Firewall のある構成。"""

    @pytest.fixture
    def platform(self, repo: RepoPaths) -> Platform:
        """Azure Firewall のある構成。"""
        found = config.load(repo.config, profile=PROFILE)
        return replace(found, toggles={**found.toggles, "firewall": True})

    @pytest.mark.req("FR-PRT-34")
    def test_rules_in_the_firewall_policy_are_in_effect(
        self, client: TestClient, hub: DemoGitHub
    ) -> None:
        # データ分析基盤に、まだ払い出しのパイプラインが動いていないルールを足した。
        lab = {
            **LANDING_ZONES["data-lab"],
            "firewall_rules": [
                {
                    "name": "pypi",
                    "description": "Python のパッケージを取る",
                    "type": "application",
                    "fqdns": ["pypi.org", "files.pythonhosted.org"],
                }
            ],
        }
        _put(hub, "data-lab", lab)

        found = _ledger(client, "tanaka")

        assert found["firewall"] is True
        status = {key: rule["status"] for key, rule in _rules(found).items()}
        assert {status[("", name)] for name in COMMON} == {"active"}
        assert {status[("sales-portal", name)] for name in SALES} == {"active"}
        assert status[("data-lab", "pypi")] == "pending"
        assert found["used"] == {"japaneast": 1, "japanwest": 1}

    @pytest.mark.req("FR-PRT-34", "FR-VND-06")
    def test_ai_networks_carry_the_rules_the_platform_adds(
        self, client: TestClient, hub: DemoGitHub
    ) -> None:
        lab = {
            **LANDING_ZONES["data-lab"],
            "networks": {"japanwest": {"size": 21, "ai": True}},
        }
        _put(hub, "data-lab", lab)

        found = _ledger(client, "tanaka")

        rules = _rules(found)
        identity = rules[("data-lab", "ai-identity")]
        assert "japanwest.login.microsoft.com" in identity["fqdns"]
        assert identity["regions"] == ["japanwest"]
        # 基盤が足すルールは、申請では変えられない。
        assert not identity["can_request"]
        assert not rules[("data-lab", "ai-entra-id")]["can_request"]
        # データ分析基盤は、ルールを書いていないが、基盤のルールでまとまりを 1 つ使う。
        assert found["used"] == {"japaneast": 1, "japanwest": 1}

    @pytest.mark.req("FR-PRT-34")
    def test_rules_wait_while_the_hub_is_not_there(
        self, client: TestClient, azure: DemoAzure
    ) -> None:
        azure.state = "absent"

        found = _ledger(client, "tanaka")

        assert {rule["status"] for rule in found["rules"]} == {"pending"}

    @pytest.mark.req("FR-PRT-34")
    def test_rules_of_a_cancelled_landing_zone_go_away(
        self, client: TestClient, hub: DemoGitHub
    ) -> None:
        _put(hub, "sales-portal", {**LANDING_ZONES["sales-portal"], "removed": True})

        rules = _rules(_ledger(client, "tanaka"))

        assert {rules[("sales-portal", name)]["status"] for name in SALES} == {"removing"}
        assert not rules[("sales-portal", "payment-api")]["can_request"]


# --- 申請 ---------------------------------------------------------------


@pytest.mark.req("FR-NET-18", "FR-PRT-02")
def test_firewall_form_has_the_rules_there_are(requests: Requests) -> None:
    form = requests.form("firewall", "sales-portal")

    # いまあるルールは、フォームに入っていて、変えることも消すこともできる。
    assert [rule["name"] for rule in form["value"]["firewall_rules"]] == [
        "payment-api",
        "partner-sftp",
    ]
    rules = form["schema"]["properties"]["firewall_rules"]
    assert rules["title"] == "ファイアウォールのルール（穴あけ）"
    assert rules["items"]["properties"]["type"]["enum"] == ["application", "network"]


@pytest.mark.req("FR-NET-18", "FR-PRT-02")
def test_firewall_rule_is_requested_for_the_landing_zone(
    requests: Requests, hub: DemoGitHub
) -> None:
    rules = [
        *LANDING_ZONES["sales-portal"]["firewall_rules"],
        {
            "name": "partner-api",
            "description": "取引先の在庫の API を呼ぶ",
            "type": "application",
            "fqdns": ["*.partner.example.com"],
        },
    ]
    found = requests.submit(SATO, "firewall", "sales-portal", {"firewall_rules": rules}, REASON)

    (pull,) = hub.pulls.values()
    after = config.parse_yaml(pull["changed"][SALES_FILE])
    assert [rule["name"] for rule in after["firewall_rules"]] == [
        "payment-api",
        "partner-sftp",
        "partner-api",
    ]
    assert pull["title"] == (f"申請 {found.id}: ファイアウォールの穴あけ（sales-portal）")


@pytest.mark.req("FR-NET-18")
@pytest.mark.parametrize(
    ("who", "landing_zone", "rule", "message"),
    [
        # online の払い出しは、ハブを通らない。
        (
            SUZUKI,
            "recruit-site",
            {
                "name": "x-api",
                "description": "外の API",
                "type": "application",
                "fqdns": ["a.example.com"],
            },
            "corp",
        ),
        # network のルールには、ポートが要る。
        (
            SATO,
            "sales-portal",
            {
                "name": "x-db",
                "description": "外の DB",
                "type": "network",
                "protocols": ["TCP"],
                "addresses": ["198.51.100.7"],
            },
            "ports",
        ),
    ],
)
def test_firewall_rules_follow_the_rules(
    requests: Requests, who: Any, landing_zone: str, rule: dict[str, Any], message: str
) -> None:
    with pytest.raises(Invalid) as raised:
        requests.submit(who, "firewall", landing_zone, {"firewall_rules": [rule]}, REASON)

    assert any(
        message in item["message"] or message in item["location"] for item in raised.value.problems
    ), raised.value.problems


@pytest.mark.req("FR-NET-18")
def test_common_rules_are_changed_only_by_admins(
    client: TestClient, requests: Requests, hub: DemoGitHub
) -> None:
    form = requests.form("firewall_common")
    rules = form["value"]["firewall_rules"]
    assert {rule["name"] for rule in rules} == COMMON
    body = {"kind": "firewall_common", "value": {"firewall_rules": rules[:1]}, "reason": REASON}

    refused = sign_in(client, "sato").post("/api/requests", json=body)
    assert refused.status_code == 403
    assert "firewall_common" not in {
        kind["key"] for kind in client.get("/api/requests/kinds").json()
    }

    assert sign_in(client, "tanaka").post("/api/requests", json=body).status_code == 200
    (pull,) = hub.pulls.values()
    after = config.parse_yaml(pull["changed"]["config/settings.yaml"])
    assert [rule["name"] for rule in after["firewall_rules"]] == [rules[0]["name"]]
