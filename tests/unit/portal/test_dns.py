"""Private DNS ゾーンの台帳（FR-PRT-31）と、カスタムのゾーンの申請（FR-NET-17）。"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzkit import config
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.forms import Invalid
from alzportal.requests import Requests
from alzportal.vault import jwk

from .conftest import sign_in

SATO = BY_KEY["sato"].principal
SUZUKI = BY_KEY["suzuki"].principal

LEDGER = "/api/ledger/dns"
REASON = "注文の API を、社内の名前で呼べるようにしたい。"
SALES_FILE = "config/landing-zones/sales-portal.yaml"
SALES_ZONE = "sales-portal.internal"
POSTGRES = "lab-db.private.postgres.database.azure.com"
AKS = "3f9a1c2e.privatelink.japaneast.azmk8s.io"


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _zones(client: TestClient, persona: str) -> dict[str, dict[str, Any]]:
    found = sign_in(client, persona).get(LEDGER).json()
    return {zone["name"]: zone for zone in found["zones"]}


def _put(hub: DemoGitHub, name: str, definition: dict[str, Any]) -> None:
    hub.files[f"config/landing-zones/{name}.yaml"] = json.dumps(definition)


# --- 台帳 ---------------------------------------------------------------


@pytest.mark.req("FR-PRT-31")
def test_admin_sees_every_zone_by_its_category(client: TestClient, repo: Any) -> None:
    found = sign_in(client, "tanaka").get(LEDGER).json()
    zones = {zone["name"]: zone for zone in found["zones"]}

    assert found["suffixes"] == ["internal"]
    assert found["regions"] == ["japaneast", "japanwest"]
    # 申請で作ったもの、サービスが作ったもの、基盤の共有の順。
    assert [zone["category"] for zone in found["zones"][:3]] == ["custom", "service", "service"]
    shared = [zone for zone in found["zones"] if zone["category"] == "shared"]
    assert len(shared) == len(config.read_yaml(repo.config / "private-dns-zones.yaml")["zones"])
    custom = zones[SALES_ZONE]
    assert (custom["landing_zone"], custom["display_name"], custom["status"]) == (
        "sales-portal",
        "営業ポータル",
        "active",
    )
    # レコードの数は、SOA を数えない。ハブとこの払い出しの VNet にリンクしている。
    assert custom["records"] == 4
    assert [(link["network"], link["hub"]) for link in custom["links"]] == [
        ("vnet-alz-hub-jpe", "japaneast"),
        ("vnet-alz-hub-jpw", "japanwest"),
        ("vnet-sales-portal-jpe", ""),
    ]
    assert custom["missing_hubs"] == []
    # サービスが作ったものは、持ち主の払い出しが、サブスクリプションから決まる。
    assert zones[POSTGRES]["landing_zone"] == "data-lab"
    # ハブへのリンクを、ポリシーがまだ作っていないリージョン。
    assert zones[AKS]["missing_hubs"] == ["japanwest"]
    # 共有のゾーンは、ハブへのリンクを確かめない（スポークにリンクする）。
    blob = zones["privatelink.blob.core.windows.net"]
    assert (blob["records"], blob["missing_hubs"]) == (2, [])
    assert {link["network"] for link in blob["links"]} == {
        "vnet-sales-portal-jpe",
        "vnet-data-lab-jpw",
    }


@pytest.mark.req("FR-PRT-31")
def test_people_see_the_shared_zones_and_those_of_their_landing_zones(
    client: TestClient,
) -> None:
    sato = _zones(client, "sato")
    # 営業ポータルの所有者で、データ分析基盤の閲覧者。採用サイトのゾーンは見えない。
    assert {SALES_ZONE, POSTGRES} <= set(sato)
    assert AKS not in sato
    assert sato[SALES_ZONE]["can_request"] is True
    assert sato[POSTGRES]["can_request"] is False

    suzuki = _zones(client, "suzuki")
    assert AKS in suzuki
    assert SALES_ZONE not in suzuki
    # ほかの払い出しの VNet の名前は、数だけにする。
    blob = suzuki["privatelink.blob.core.windows.net"]
    assert (blob["links"], blob["other_links"]) == ([], 2)

    # サブスクリプションを持たない人も、共有のゾーンは見える。
    yamada = _zones(client, "yamada")
    assert {zone["category"] for zone in yamada.values()} == {"shared"}


@pytest.mark.req("FR-PRT-31")
def test_zones_waiting_and_going_away_are_marked(client: TestClient, hub: DemoGitHub) -> None:
    # 定義にゾーンを足した（まだ作っていない）、定義から外した（まだ消していない）。
    sales = {**LANDING_ZONES["sales-portal"], "private_dns_zones": ["orders.internal"]}
    _put(hub, "sales-portal", sales)

    zones = _zones(client, "sato")

    waiting = zones["orders.internal"]
    assert (waiting["status"], waiting["id"], waiting["records"]) == ("pending", "", None)
    assert waiting["missing_hubs"] == ["japaneast", "japanwest"]
    assert zones[SALES_ZONE]["status"] == "removing"


@pytest.mark.req("FR-PRT-31")
def test_dns_ledger_works_before_the_platform_exists(client: TestClient, azure: DemoAzure) -> None:
    azure.state = "absent"

    found = sign_in(client, "tanaka").get(LEDGER).json()

    # Azure にはまだ何もない。定義にあるゾーンは、作成待ち。
    assert [(zone["name"], zone["status"]) for zone in found["zones"]] == [(SALES_ZONE, "pending")]


@pytest.mark.req("FR-PRT-30")
def test_subscription_ledger_lists_the_custom_zones(client: TestClient) -> None:
    rows = sign_in(client, "sato").get("/api/ledger/subscriptions").json()
    sales = next(row for row in rows if row["landing_zone"] == "sales-portal")

    assert sales["private_dns_zones"] == [SALES_ZONE]


# --- 申請 ---------------------------------------------------------------


@pytest.mark.req("FR-NET-17", "FR-PRT-02")
def test_dns_form_adds_and_shows_the_zones_there_are(requests: Requests) -> None:
    form = requests.form("dns", "sales-portal")

    # いまあるゾーンは、フォームに入れず、見せるだけ（申請では消せない）。
    assert form["value"] == {}
    assert form["existing"] == {"private_dns_zones": [SALES_ZONE]}
    zones = form["schema"]["properties"]["private_dns_zones"]
    assert zones["title"] == "作るゾーン"
    assert "internal のどれかの下" in zones["description"]


@pytest.mark.req("FR-NET-17", "FR-PRT-02")
def test_dns_zone_is_added_after_the_zones_there_are(requests: Requests, hub: DemoGitHub) -> None:
    found = requests.submit(
        SATO, "dns", "sales-portal", {"private_dns_zones": ["orders.internal"]}, REASON
    )

    (pull,) = hub.pulls.values()
    after = config.parse_yaml(pull["changed"][SALES_FILE])
    assert after["private_dns_zones"] == [SALES_ZONE, "orders.internal"]
    assert pull["title"] == f"申請 {found.id}: Private DNS ゾーンの作成（sales-portal）"


@pytest.mark.req("FR-NET-17")
@pytest.mark.parametrize(
    ("who", "landing_zone", "zone", "message"),
    [
        (SATO, "sales-portal", "orders.example.com", "次のどれかの下"),
        (SATO, "sales-portal", "privatelink.orders.internal", "privatelink"),
        # 同じ払い出しのゾーンの下。
        (SATO, "sales-portal", f"api.{SALES_ZONE}", f"ゾーン {SALES_ZONE} と重なります"),
        # ほかの払い出しのゾーンと、同じ名前。
        (SUZUKI, "recruit-site", SALES_ZONE, "sales-portal に同じ名前のゾーンがあります"),
    ],
)
def test_dns_zone_names_follow_the_rules(
    requests: Requests, who: Any, landing_zone: str, zone: str, message: str
) -> None:
    with pytest.raises(Invalid) as raised:
        requests.submit(who, "dns", landing_zone, {"private_dns_zones": [zone]}, REASON)

    # 重なる相手（いまあるゾーン、ほかの払い出しの定義）の側にも、問題が出る。
    found = [item["message"] for item in raised.value.problems if item["location"].endswith("/0")]
    assert any(message in text for text in found), raised.value.problems


@pytest.mark.req("FR-NET-17")
def test_dns_zone_cannot_take_a_name_another_request_asks_for(requests: Requests) -> None:
    requests.submit(SATO, "dns", "sales-portal", {"private_dns_zones": ["orders.internal"]}, REASON)

    with pytest.raises(Invalid) as raised:
        requests.submit(
            SUZUKI, "dns", "recruit-site", {"private_dns_zones": ["api.orders.internal"]}, REASON
        )

    assert raised.value.problems == [
        {
            "location": "/private_dns_zones/0",
            "message": "sales-portal の進行中の申請のゾーン orders.internal と重なります",
        }
    ]
