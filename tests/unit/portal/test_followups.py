"""部品を切り替えたあとに、パイプラインでは片付かないもの（お知らせの項目）。"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal.demo_azure import DemoCredential
from alzportal.followups import BACKUP_KEY, Followups

pytestmark = pytest.mark.req("FR-PRT-17")

SALES = "aaaaaaaa-0000-4000-8000-000000000001"


def _with(platform: Platform, **toggles: Any) -> Platform:
    return replace(platform, toggles={**platform.toggles, **toggles})


class FakeAzure:
    """Resource Graph の問い合わせに答える。"""

    def __init__(self, *, vaults: int) -> None:
        self.vaults = vaults
        self.seen: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.url.path == "/providers/Microsoft.ResourceGraph/resources"
        data = [{"subscriptionId": SALES, "total": self.vaults}] if self.vaults else []
        return httpx.Response(200, json={"data": data})


def _found(platform: Platform, azure: FakeAzure) -> dict[str, list[dict[str, Any]]]:
    transport = httpx.MockTransport(azure.handle)
    with ArmClient(DemoCredential(), transport=transport) as arm:
        return Followups(platform, arm).found()


def test_backups_made_by_the_policy_are_noticed_after_turning_vm_backup_off(
    platform: Platform,
) -> None:
    off = _with(platform, vm_backup=False)
    azure = FakeAzure(vaults=2)

    found = _found(off, azure)

    assert [(item["kind"], item["key"], item["total"]) for item in found[SALES]] == [
        ("followup", BACKUP_KEY, 2)
    ]
    assert set(found[SALES][0]["titles"]) == {"ja", "en"}
    # 探すのは、ポリシーが作った名前のコンテナーだけ。基盤の階層の下を探す。
    body = json.loads(azure.seen[0].content)
    assert "name startswith 'RSVault-'" in body["query"]
    assert body["managementGroups"] == [naming.management_group_ids(off)["root"]]


def test_backups_are_expected_while_vm_backup_is_on(platform: Platform) -> None:
    on = _with(platform, vm_backup=True)
    azure = FakeAzure(vaults=2)

    assert _found(on, azure) == {}
    assert azure.seen == []
