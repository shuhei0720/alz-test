"""構成図の、production だけの部品（ハブの部品と DDoS 保護）。"""

from __future__ import annotations

from typing import Any

import pytest

from alzkit import config
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal.api.common import Services
from alzportal.demo_azure import DemoAzure
from alzportal.demo_personas import BY_KEY
from alzportal.diagram import MISSING, OK, Diagram

pytestmark = pytest.mark.req("FR-PRT-20")

ADMIN = BY_KEY["tanaka"].principal

PARTS = ["ファイアウォール", "VPN ゲートウェイ", "ExpressRoute ゲートウェイ", "Bastion"]


@pytest.fixture
def platform(repo: RepoPaths) -> Platform:
    """すべての部品を置く構成（production）。ほかの見本のデータは、free のときと同じ。"""
    return config.load(repo.config, profile="production")


@pytest.fixture(autouse=True)
def ready(services: Services) -> None:
    """見本のデータでの起動と同じに、つないでおく。初期設定は済んでいて、基盤がある。"""


class Shown:
    def __init__(self, found: dict[str, Any]) -> None:
        self.elements = {element["id"]: element for element in found["elements"]}
        self._views = {view["key"]: view["nodes"] for view in found["views"]}

    def names(self, view: str, under: str) -> list[str]:
        """この切り口で、`under`（要素の名前）のすぐ下にある要素の名前。"""
        parent = next(e["id"] for e in self.elements.values() if e["name"] == under)
        nodes = [node for node in self._views[view] if node["parent"] == parent]
        return [self.elements[node["id"]]["name"] for node in nodes]

    def kind(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.elements.values() if e["kind"] == kind]


def see(diagram: Diagram) -> Shown:
    return Shown(diagram.view(ADMIN))


def test_hub_holds_the_parts_that_are_switched_on(diagram: Diagram, platform: Platform) -> None:
    shown = see(diagram)
    east = f"vnet-{platform.root_id}-hub-jpe"

    under_hub = shown.names("network", east)
    # 部品のあとに、つながるスポーク。
    assert under_hub[:5] == [*PARTS, "DNS Private Resolver"]
    assert shown.names("network", "共有") == ["ネットワークの管理", "名前の解決", "DDoS 保護"]
    # 部品は、階層の切り口には出さず（ハブの中にあるので）、スタックの切り口では接続のスタックの下。
    assert "ファイアウォール" not in shown.names("hierarchy", "接続用")
    assert set(PARTS) <= set(shown.names("stacks", "connectivity"))


def test_parts_show_what_azure_has(diagram: Diagram, platform: Platform) -> None:
    shown = see(diagram)
    east = next(e for e in shown.kind("firewall") if e["id"].endswith("-jpe"))
    facts = dict(east["facts"])

    assert east["state"] == OK
    assert east["detail"] == facts["プライベート IP"] == "10.10.0.4"
    assert facts["SKU"] == platform.toggles["firewall_sku"]
    assert facts["Azure での名前"] == f"afw-{platform.root_id}-jpe"
    bastion = next(e for e in shown.kind("bastion") if e["id"].endswith("-jpw"))
    assert dict(bastion["facts"])["SKU"] == platform.toggles["bastion_sku"]


def test_part_that_is_not_in_azure_is_not_deployed(
    diagram: Diagram, azure: DemoAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = azure.network

    def without_bastions() -> list[dict[str, Any]]:
        return [row for row in rows() if "/bastionhosts/" not in row["id"]]

    monkeypatch.setattr(azure, "network", without_bastions)
    shown = see(diagram)

    bastions = shown.kind("bastion")
    assert len(bastions) == 2
    assert {e["state"] for e in bastions} == {MISSING}


def test_free_has_none_of_the_parts(repo: RepoPaths) -> None:
    free = config.load(repo.config, profile="free")
    switches = ("firewall", "vpn_gateway", "expressroute_gateway", "bastion")
    assert not any(free.toggles[name] for name in (*switches, "dns_private_resolver"))
    assert free.toggles["ddos_protection"] != "network"
