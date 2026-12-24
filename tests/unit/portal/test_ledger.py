"""サブスクリプションの台帳（FR-PRT-30）。"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzportal import demo

from .conftest import sign_in

pytestmark = pytest.mark.req("FR-PRT-30")

LEDGER = "/api/ledger/subscriptions"
REASON = "月末のバッチ処理が増えるので、予算を上げたい。"


def _rows(client: TestClient, persona: str) -> dict[str, dict[str, Any]]:
    rows = sign_in(client, persona).get(LEDGER).json()
    return {row["landing_zone"] or row["display_name"]: row for row in rows}


def _put(hub: demo.DemoGitHub, name: str, definition: dict[str, Any]) -> None:
    hub.files[f"config/landing-zones/{name}.yaml"] = json.dumps(definition)


def _later(hub: demo.DemoGitHub) -> None:
    """見本の GitHub の時計を進めて、検査や適用を終わらせる。"""
    passed = hub.clock() + 5 * demo.PACE
    hub.clock = lambda: passed


def test_admin_sees_every_subscription_with_its_definition(client: TestClient) -> None:
    rows = _rows(client, "tanaka")

    # 基盤用と、払い出したもの。
    assert {
        "管理用",
        "接続用",
        "セキュリティ用",
        "sales-portal",
        "data-lab",
        "recruit-site",
    } <= set(rows)
    assert rows["管理用"]["kind"] == "platform"
    assert rows["管理用"]["owner"] == ""
    sales = rows["sales-portal"]
    assert (sales["display_name"], sales["placement"], sales["status"]) == (
        "営業ポータル",
        "corp",
        "active",
    )
    assert (sales["owner"], sales["budget"], sales["misplaced"]) == (
        "sato@example.com",
        30000,
        False,
    )
    assert {"team": "sales-portal", "role": "contributor"} in sales["access"]
    assert {"application": "sales-portal/web", "role": "contributor"} in sales["access"]
    assert sales["networks"] == [{"region": "japaneast", "size": 24, "subnets": 2}]
    # VNet のアドレスは、IPAM が割り当てた範囲。
    assert [vnet["name"] for vnet in sales["vnets"]] == ["vnet-sales-portal-jpe"]
    assert len(sales["vnets"][0]["prefixes"]) == 1
    assert [item["name"] for item in sales["exemptions"]] == [
        "disks-without-customer-key",
        "gateway-subnet-without-nsg",
        "custom-roles",
    ]
    assert sales["exemptions"][1]["expires"] == ""
    assert sales["purchases"][0]["sku"] == "Standard_D2s_v5"
    # 理由の文は、台帳に出さない。
    assert "reason" not in json.dumps(sales)


def test_people_see_only_subscriptions_they_have_a_role_on(client: TestClient) -> None:
    assert set(_rows(client, "sato")) == {"sales-portal", "data-lab"}
    assert set(_rows(client, "suzuki")) == {"recruit-site"}
    assert _rows(client, "yamada") == {}


def test_definition_waiting_for_its_subscription_is_shown_only_to_admins(
    client: TestClient, hub: demo.DemoGitHub
) -> None:
    definition = {
        "display_name": "経費精算",
        "owner": "sato@example.com",
        "management_group": "online",
        "budget": 10000,
        "access": [{"team": "sales-portal", "role": "owner"}],
    }
    _put(hub, "expenses", definition)

    waiting = _rows(client, "tanaka")["expenses"]

    assert (waiting["status"], waiting["id"], waiting["placement"]) == ("pending", "", "online")
    assert waiting["can_request"] is False
    assert "expenses" not in _rows(client, "sato")


def test_decommissioned_removed_and_misplaced_are_marked(
    client: TestClient, hub: demo.DemoGitHub
) -> None:
    definitions = hub.definitions()
    _put(hub, "data-lab", {**definitions["data-lab"], "decommissioned": True})
    # 定義は社内向けだが、Azure では、まだインターネット向けに置かれている。
    moved = {**definitions["recruit-site"], "management_group": "corp", "removed": True}
    _put(hub, "recruit-site", moved)

    rows = _rows(client, "tanaka")

    # 廃止にしたが、まだ廃止用の管理グループに移っていない。
    assert (rows["data-lab"]["status"], rows["data-lab"]["misplaced"]) == ("decommissioned", True)
    assert (rows["recruit-site"]["status"], rows["recruit-site"]["misplaced"]) == (
        "removing",
        True,
    )
    assert rows["sales-portal"]["misplaced"] is False


def test_approved_requests_are_the_history(client: TestClient, hub: demo.DemoGitHub) -> None:
    sign_in(client, "sato")
    value = {"budget": 50000}
    body = {"kind": "budget", "landing_zone": "sales-portal", "value": value, "reason": REASON}
    number = client.post("/api/requests", json=body).json()["id"]
    # 承認されるまでは、履歴にない。
    assert _rows(client, "tanaka")["sales-portal"]["requests"] == []
    _later(hub)
    assert sign_in(client, "tanaka").post(f"/api/requests/{number}/approve").status_code == 200

    (item,) = _rows(client, "tanaka")["sales-portal"]["requests"]

    assert (item["id"], item["title"], item["mine"]) == (number, "予算の変更", True)
    assert item["at"]
    # 出した人は、自分の申請を開ける。同じサブスクリプションの、ほかの人の申請は開けない。
    assert _rows(client, "sato")["sales-portal"]["requests"][0]["mine"] is True
    assert "reason" not in json.dumps(_rows(client, "sato")["sales-portal"]["requests"])


def test_ledger_works_before_the_network_exists(client: TestClient) -> None:
    assert (
        sign_in(client, "tanaka").post("/api/demo/state", json={"state": "none"}).status_code == 200
    )

    rows = _rows(client, "tanaka")

    assert rows["sales-portal"]["vnets"] == []
    # 基盤がない間は、どれも最上位の管理グループの直下にある。置き場所の違いとは言わない。
    assert not any(row["misplaced"] for row in rows.values())
