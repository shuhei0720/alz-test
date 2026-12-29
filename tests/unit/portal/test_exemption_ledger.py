"""適用除外の台帳（FR-PRT-32）。"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzkit import exemptions
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_insights import CUSTOM_RBAC
from alzportal.vault import jwk

from .conftest import sign_in

LEDGER = "/api/ledger/exemptions"


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _rows(client: TestClient, persona: str) -> list[dict[str, Any]]:
    found = sign_in(client, persona).get(LEDGER).json()
    assert found["warn_days"] == exemptions.WARN_DAYS
    return found["exemptions"]


def _put(hub: DemoGitHub, name: str, definition: dict[str, Any]) -> None:
    hub.files[f"config/landing-zones/{name}.yaml"] = json.dumps(definition)


@pytest.mark.req("FR-PRT-32")
def test_admin_sees_landing_zone_and_platform_exemptions(client: TestClient) -> None:
    rows = _rows(client, "tanaka")

    mine = [row for row in rows if row["kind"] == "landing_zone"]
    assert [(row["landing_zone"], row["name"]) for row in mine] == [
        ("sales-portal", "custom-roles"),
        ("sales-portal", "disks-without-customer-key"),
        ("sales-portal", "gateway-subnet-without-nsg"),
        ("recruit-site", "campaign-site-without-cmk"),
    ]
    by_name = {row["name"]: row for row in mine}
    # 割り当ての中の、一部のポリシーだけ。期限は半年先。
    disks = by_name["disks-without-customer-key"]
    assert disks["assignment"] == "landingzones/Enforce-Encrypt-CMK0"
    assert disks["policies"] == [
        {"id": "Deny-OsAndDataDisk-Cmk", "title": "Deny-OsAndDataDisk-Cmk"}
    ]
    assert (disks["status"], disks["days_left"]) == ("active", 180)
    # 範囲をリソースグループに絞ったもの。期限なし。
    gateway = by_name["gateway-subnet-without-nsg"]
    assert (gateway["resource_group"], gateway["expires"], gateway["status"]) == (
        "rg-sales-network",
        "",
        "active",
    )
    # MCSB のポリシーは、表示名で出す。
    roles = by_name["custom-roles"]
    assert roles["mcsb"] is True
    assert roles["policies"][0]["id"] == CUSTOM_RBAC
    assert roles["policies"][0]["title"] != CUSTOM_RBAC

    platform = [row for row in rows if row["kind"] == "platform"]
    assert platform
    assert all(row["status"] == "active" and not row["can_request"] for row in platform)
    assert {row["origin"] for row in platform} <= {"added", "design", "auto"}
    # 検証用の階層のものは、出さない。
    assert not any(row["scope"].startswith("canary") for row in platform)


@pytest.mark.req("FR-PRT-32", "FR-PRT-18")
def test_people_see_their_landing_zones_and_the_platform(client: TestClient) -> None:
    sato = _rows(client, "sato")
    assert {row["landing_zone"] for row in sato if row["kind"] == "landing_zone"} == {
        "sales-portal"
    }
    assert all(row["can_request"] for row in sato if row["kind"] == "landing_zone")

    # 営業ポータルに権限のない人には、営業ポータルの適用除外は出ない。自分の払い出しのものと、
    # 基盤全体のものは出る。
    suzuki = _rows(client, "suzuki")
    assert {row["landing_zone"] for row in suzuki if row["kind"] == "landing_zone"} == {
        "recruit-site"
    }
    assert any(row["kind"] == "platform" for row in suzuki)


@pytest.mark.req("FR-PRT-32")
def test_status_follows_the_expiry_and_azure(client: TestClient, hub: DemoGitHub) -> None:
    today = exemptions.today()
    sales = {
        **LANDING_ZONES["sales-portal"],
        "exemptions": [
            {
                "name": "soon",
                "assignment": "landingzones/Deny-Subnet-Without-Nsg",
                "category": "waiver",
                "reason": "期限の近いものを確かめる。",
                "expires": (today + timedelta(days=10)).isoformat(),
            },
            {
                "name": "gone",
                "assignment": "landingzones/Deny-Subnet-Without-Nsg",
                "category": "waiver",
                "reason": "期限の過ぎたものを確かめる。",
                "expires": (today - timedelta(days=1)).isoformat(),
            },
        ],
    }
    # 定義を変えたが、まだ適用していない（Azure には、前の定義の適用除外がある）。
    _put(hub, "sales-portal", sales)

    rows = {row["name"]: row for row in _rows(client, "sato") if row["kind"] == "landing_zone"}

    assert (rows["gone"]["status"], rows["gone"]["days_left"]) == ("expired", -1)
    # Azure にまだない（期限の近さより、作成待ちを先に知らせる）。
    assert rows["soon"]["status"] == "pending"


@pytest.mark.req("FR-PRT-32")
def test_expiring_and_retired_landing_zones(
    client: TestClient, hub: DemoGitHub, azure: DemoAzure
) -> None:
    today = exemptions.today()
    sales = json.loads(json.dumps(LANDING_ZONES["sales-portal"]))
    sales["exemptions"][0]["expires"] = (today + timedelta(days=exemptions.WARN_DAYS)).isoformat()
    _put(hub, "sales-portal", sales)
    azure.applied["sales-portal"] = sales

    rows = {row["name"]: row for row in _rows(client, "sato") if row["kind"] == "landing_zone"}
    assert rows["disks-without-customer-key"]["status"] == "expiring"

    _put(hub, "sales-portal", {**sales, "decommissioned": True})
    rows = {row["name"]: row for row in _rows(client, "sato") if row["kind"] == "landing_zone"}
    # 廃止した払い出しには、作らない。申請もできない。
    assert {row["status"] for row in rows.values()} == {"stopped"}
    assert not any(row["can_request"] for row in rows.values())


@pytest.mark.req("FR-PRT-32")
def test_exemption_ledger_works_before_the_platform_exists(
    client: TestClient, azure: DemoAzure
) -> None:
    azure.state = "absent"

    rows = _rows(client, "tanaka")

    # 基盤全体のものはまだなく、払い出しのものは、作成待ち。
    assert {row["kind"] for row in rows} == {"landing_zone"}
    assert {row["status"] for row in rows} == {"pending"}
