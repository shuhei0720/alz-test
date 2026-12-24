from __future__ import annotations

import dataclasses
import json
import re

import httpx
import pytest

from alzkit import amba, config
from alzkit.arm import ArmClient, ArmWriter
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

RULE = "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg-app/providers"


class FakeAzure:
    """Resource Graph と、ルールの削除だけを持つ、メモリ上の Azure。"""

    def __init__(self, rows: list[dict[str, str]], gone: tuple[str, ...] = ()) -> None:
        self.rows = rows
        # Resource Graph にはまだ残っているが、リソースグループごと消えているもの。
        self.gone = gone
        self.queries: list[dict] = []
        self.deleted: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/providers/Microsoft.ResourceGraph/resources":
            body = json.loads(request.content)
            self.queries.append(body)
            # 2 ページに分けて返す。
            if "$skipToken" in body["options"]:
                return httpx.Response(200, json={"data": self.rows[1:]})
            return httpx.Response(200, json={"data": self.rows[:1], "$skipToken": "next"})
        if request.method == "DELETE":
            if request.url.path in self.gone:
                return httpx.Response(
                    404, json={"error": {"code": "ResourceGroupNotFound", "message": "-"}}
                )
            self.deleted.append((request.url.path, request.url.params["api-version"]))
            return httpx.Response(204)
        return httpx.Response(405)


@pytest.mark.req("FR-MGT-03")
def test_cleanup_deletes_every_amba_rule_under_the_top_group(repo: RepoPaths) -> None:
    """amba が無効なとき、最上位の管理グループの下の AMBA のルールを、すべて消すこと。

    state に頼らず、毎回探す。割り当てが消えるまでの間に、同じ名前で作り直されたものも消える。
    """
    platform = _with_amba(config.load(repo.config), enabled=False)
    rows = [
        {
            "id": f"{RULE}/Microsoft.Insights/metricAlerts/vm-cpu",
            "type": "microsoft.insights/metricalerts",
        },
        {
            "id": f"{RULE}/Microsoft.Insights/scheduledQueryRules/vm-heartbeat",
            "type": "microsoft.insights/scheduledqueryrules",
        },
    ]
    fake = FakeAzure(rows)

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        found = amba.leftovers(arm, platform)
        amba.delete(arm, found)

    assert [rule_id for rule_id, _ in found] == [row["id"] for row in rows]
    assert fake.deleted == [
        (rows[0]["id"], "2026-01-01"),
        (rows[1]["id"], "2026-03-01"),
    ]
    assert fake.queries[0]["managementGroups"] == [platform.root_id]
    assert f"isnotempty(tags['{amba.TAG}'])" in fake.queries[0]["query"]


@pytest.mark.req("FR-MGT-03")
def test_cleanup_goes_on_when_a_rule_is_already_gone(repo: RepoPaths) -> None:
    """消そうとしたルールが、もうない（リソースグループごと消えている）ときも、残りを消し切ること。

    基盤の削除では、接続のスタックと払い出しのスタックが、先にリソースグループごと消している。
    そのルールが Resource Graph にまだ残っていても、片付けは止まらない。
    """
    platform = _with_amba(config.load(repo.config), enabled=True)
    rows = [
        {
            "id": f"{RULE}/Microsoft.Insights/metricAlerts/firewall-health",
            "type": "microsoft.insights/metricalerts",
        },
        {
            "id": f"{RULE}/Microsoft.Insights/metricAlerts/vm-cpu",
            "type": "microsoft.insights/metricalerts",
        },
    ]
    fake = FakeAzure(rows, gone=(rows[0]["id"],))

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        amba.delete(arm, amba.leftovers(arm, platform, destroy=True))

    assert fake.deleted == [(rows[1]["id"], "2026-01-01")]


def _with_amba(platform: config.Platform, *, enabled: bool) -> config.Platform:
    return dataclasses.replace(platform, toggles={**platform.toggles, "amba": enabled})


@pytest.mark.req("FR-MGT-03")
def test_cleanup_keeps_the_rules_while_amba_is_enabled(repo: RepoPaths) -> None:
    """amba が有効な間は、何も消さない。基盤の削除のときだけは、すべて消す。"""
    platform = _with_amba(config.load(repo.config), enabled=True)
    rule = {
        "id": f"{RULE}/Microsoft.Insights/metricAlerts/vm-cpu",
        "type": "microsoft.insights/metricalerts",
    }
    fake = FakeAzure([rule])

    with ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        assert amba.leftovers(arm, platform) == []
        assert fake.queries == []
        assert amba.leftovers(arm, platform, destroy=True) == [(rule["id"], rule["type"])]


def test_cleanup_reads_only_in_a_dry_run(repo: RepoPaths) -> None:
    """dry-run（plan のジョブ）では、読むだけ。消せる書き手でなければ、消すことを断る。"""
    platform = _with_amba(config.load(repo.config), enabled=False)
    rule = {
        "id": f"{RULE}/Microsoft.Insights/metricAlerts/vm-cpu",
        "type": "microsoft.insights/metricalerts",
    }
    fake = FakeAzure([rule])

    with ArmClient(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        found = amba.leftovers(arm, platform)
        assert found == [(rule["id"], rule["type"])]
        with pytest.raises(TypeError):
            amba.delete(arm, found)
    assert fake.deleted == []


def test_rules_made_by_amba_are_told_by_the_creator_tag(repo: RepoPaths) -> None:
    """AMBA が作ったものは、作り手のタグで見分ける。監査（Audit-Tag-DeployedBy）と同じタグ。"""
    audit = json.loads(
        (
            repo.lib / "policy_assignments" / "Audit-Tag-DeployedBy.alz_policy_assignment.json"
        ).read_text(encoding="utf-8")
    )
    assert audit["properties"]["parameters"]["creatorTags"]["value"] == [amba.TAG]
    assert amba.made_by_amba({"tags": {amba.TAG: "true"}})
    assert not amba.made_by_amba({"tags": {"deployed_by": "terraform"}})
    assert not amba.made_by_amba({"tags": None})
    assert not amba.made_by_amba({})


def test_activity_log_alerts_are_deleted_with_the_version_terraform_uses(repo: RepoPaths) -> None:
    """アクティビティログのアラートは、サービス正常性のアラートと同じ版で消す（版の更新が追う）。"""
    text = (repo.root / "modules" / "subscription-settings" / "service-health.tf").read_text(
        encoding="utf-8"
    )
    found = re.search(r'"Microsoft\.Insights/activityLogAlerts@([\d-]+)"', text)
    assert found is not None
    assert amba.RULE_APIS["microsoft.insights/activitylogalerts"] == found[1]
