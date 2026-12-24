from __future__ import annotations

import dataclasses
import json

import httpx
import pytest

from alzkit import config, naming, vm_monitoring
from alzkit.arm import ArmClient, ArmWriter
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

VM = (
    "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg-app/providers"
    "/Microsoft.Compute/virtualMachines/vm-app"
)
ASSOCIATION = f"{VM}/providers/Microsoft.Insights/dataCollectionRuleAssociations/dcr-association"


class FakeAzure:
    """Resource Graph と、関連付けの削除だけを持つ、メモリ上の Azure。"""

    def __init__(self, rows: list[dict[str, str]], gone: tuple[str, ...] = ()) -> None:
        self.rows = rows
        # Resource Graph にはまだ残っているが、仮想マシンごと消えているもの。
        self.gone = gone
        self.queries: list[dict] = []
        self.deleted: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/providers/Microsoft.ResourceGraph/resources":
            body = json.loads(request.content)
            self.queries.append(body)
            return httpx.Response(200, json={"data": self.rows})
        if request.method == "DELETE":
            if request.url.path in self.gone:
                return httpx.Response(
                    404, json={"error": {"code": "ResourceNotFound", "message": "-"}}
                )
            self.deleted.append((request.url.path, request.url.params["api-version"]))
            return httpx.Response(204)
        return httpx.Response(405)


def _with(platform: config.Platform, **toggles: bool) -> config.Platform:
    return dataclasses.replace(platform, toggles={**platform.toggles, **toggles})


@pytest.mark.req("FR-MGT-05")
def test_associations_of_switched_off_features_are_deleted(repo: RepoPaths) -> None:
    """無効にした機能の、基盤のデータ収集ルールへの関連付けだけを、最上位の管理グループの下で探して消すこと。

    関連付けが残ると、ログが集まり続け、取り込みの費用がかかる。
    """
    platform = _with(config.load(repo.config), vm_insights=False, change_tracking=True)
    fake = FakeAzure([{"id": ASSOCIATION}])

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        found = vm_monitoring.leftovers(arm, platform)
        vm_monitoring.delete(arm, found)

    rules = naming.platform_resources(platform)["data_collection_rule_ids"]
    query = fake.queries[0]["query"]
    assert fake.queries[0]["managementGroups"] == [platform.root_id]
    assert repr(rules["vminsights"].lower()) in query
    assert rules["changetracking"].lower() not in query
    assert fake.deleted == [(ASSOCIATION, vm_monitoring.ASSOCIATION_API)]


@pytest.mark.req("FR-MGT-05")
def test_cleanup_goes_on_when_an_association_is_already_gone(repo: RepoPaths) -> None:
    """消そうとした関連付けが、もうない（仮想マシンごと消えている）ときも、残りを消し切ること。"""
    platform = _with(config.load(repo.config), vm_insights=True, change_tracking=True)
    other = ASSOCIATION.replace("vm-app", "vm-batch")
    fake = FakeAzure([{"id": ASSOCIATION}, {"id": other}], gone=(ASSOCIATION,))

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        vm_monitoring.delete(arm, vm_monitoring.leftovers(arm, platform, destroy=True))

    assert fake.deleted == [(other, vm_monitoring.ASSOCIATION_API)]


@pytest.mark.req("FR-MGT-05")
def test_nothing_is_looked_for_while_both_features_are_enabled(repo: RepoPaths) -> None:
    """どちらも有効な間は、探さない。基盤の削除のときだけは、両方の関連付けを消す。"""
    platform = _with(config.load(repo.config), vm_insights=True, change_tracking=True)
    fake = FakeAzure([{"id": ASSOCIATION}])

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        assert vm_monitoring.leftovers(arm, platform) == []
        assert fake.queries == []
        assert vm_monitoring.leftovers(arm, platform, destroy=True) == [ASSOCIATION]

    rules = naming.platform_resources(platform)["data_collection_rule_ids"]
    assert all(rule.lower() in fake.queries[0]["query"] for rule in rules.values())


def test_a_dry_run_only_reads(repo: RepoPaths) -> None:
    """dry-run（plan のジョブ）では、読むだけ。消せる書き手でなければ、消すことを断る。"""
    platform = _with(config.load(repo.config), vm_insights=False)
    fake = FakeAzure([{"id": ASSOCIATION}])

    with ArmClient(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        found = vm_monitoring.leftovers(arm, platform)
        with pytest.raises(TypeError):
            vm_monitoring.delete(arm, found)
    assert fake.deleted == []
