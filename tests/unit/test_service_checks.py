"""基盤が作るサービスの実物の検査（tests/spec/service_checks.py）が、ずれを見つけるか。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import service_checks

GROUP = "/subscriptions/s/resourceGroups/rg-ai"
FOUNDRY = f"{GROUP}/providers/Microsoft.CognitiveServices/accounts"
AI = {"models": [{"name": "gpt-6-luna"}], "gateway": False}
CAPACITIES = f"{GROUP}/providers/Microsoft.Fabric/capacities"
WORKFLOWS = f"{GROUP}/providers/Microsoft.Logic/workflows"


class Arm:
    """リソース ID のパスごとに、決めた答えを返す。"""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers

    def list(self, path: str, api_version: str, **_: str) -> Iterator[dict[str, Any]]:
        yield from self.answers.get(path, [])

    def get_or_none(self, path: str, api_version: str) -> dict[str, Any] | None:
        return self.answers.get(path)


@pytest.fixture
def ai_answers() -> dict[str, Any]:
    answers: dict[str, Any] = {
        f"{GROUP}/providers/{kind}": [{"name": "it", "id": "it", "properties": dict(settings)}]
        for kind, _, settings in (*service_checks._CLOSED, service_checks._REGISTRY)
    }
    answers[FOUNDRY][0]["id"] = "foundry"
    # Cosmos DB と AI Search は、小文字で返すことがある。
    search = answers[f"{GROUP}/providers/Microsoft.Search/searchServices"]
    search[0]["properties"]["publicNetworkAccess"] = "disabled"
    link = {"properties": {"privateLinkServiceConnectionState": {"status": "Approved"}}}
    return {
        **answers,
        f"{GROUP}/providers/Microsoft.Network/privateEndpoints": [
            {"name": "pe", "properties": {"privateLinkServiceConnections": [link]}}
        ],
        "foundry/deployments": [{"name": "gpt-6-luna"}],
        "foundry/projects": [{"name": "aif/sales", "id": "sales"}],
        "foundry/costControls": [{"name": "monthly-sales", "properties": {"amount": 50}}],
        "sales/capabilityHosts/agents": {"properties": {"provisioningState": "Succeeded"}},
    }


def _ai(answers: dict[str, Any]) -> list[str]:
    arm: Any = Arm(answers)
    return [
        *service_checks.closed_problems(arm, GROUP, AI),
        *service_checks.ai_problems(arm, GROUP, AI, {"sales": 50}),
    ]


def test_ai_services_as_defined_have_no_problems(ai_answers: dict[str, Any]) -> None:
    assert _ai(ai_answers) == []


def test_ai_services_that_differ_are_told(ai_answers: dict[str, Any]) -> None:
    ai_answers[FOUNDRY][0]["properties"]["publicNetworkAccess"] = "Enabled"
    del ai_answers[f"{GROUP}/providers/Microsoft.ContainerRegistry/registries"]
    ai_answers["foundry/deployments"] = []
    ai_answers["foundry/projects"].append({"name": "aif/gone", "id": "gone"})
    ai_answers["foundry/costControls"] = []
    del ai_answers["sales/capabilityHosts/agents"]
    assert len(_ai(ai_answers)) == 6


def test_data_services_that_differ_are_told() -> None:
    def schedule(action: str, hour: int, state: str = "Enabled") -> dict[str, Any]:
        recurrence = {"recurrence": {"schedule": {"hours": [hour]}}}
        return {
            "name": f"logic-data-fabric-{action}",
            "properties": {"state": state, "definition": {"triggers": {"schedule": recurrence}}},
        }

    arm: Any = Arm(
        {
            CAPACITIES: [{"name": "fabric", "sku": {"name": "F2"}}],
            WORKFLOWS: [schedule("resume", 9), schedule("suspend", 18)],
        }
    )
    wanted = {"capacity": "F2", "hours": {"start": 9, "stop": 18}}
    assert service_checks.data_problems(arm, GROUP, wanted) == []
    # 大きさ、時間、仕組みの有無のずれ。
    assert len(service_checks.data_problems(arm, GROUP, {**wanted, "capacity": "F4"})) == 1
    assert len(service_checks.data_problems(arm, GROUP, {"capacity": "F2"})) == 1
    arm.answers[WORKFLOWS] = [schedule("resume", 8), schedule("suspend", 18, "Disabled")]
    assert len(service_checks.data_problems(arm, GROUP, wanted)) == 2


def test_databricks_that_differs_is_told() -> None:
    providers = f"{GROUP}/providers"
    storage: dict[str, Any] = {"publicNetworkAccess": "Disabled", "allowSharedKeyAccess": False}
    arm: Any = Arm(
        {
            f"{providers}/Microsoft.Databricks/workspaces": [
                {"name": "dbw", "properties": {"computeMode": "Serverless"}}
            ],
            f"{providers}/Microsoft.Storage/storageAccounts": [
                {"name": "st", "id": "st", "properties": storage}
            ],
            f"{providers}/Microsoft.KeyVault/vaults": [
                {"name": "kv", "properties": {"publicNetworkAccess": "Disabled"}}
            ],
            # 使うのをやめたチームの場所は、残っていてよい。
            "st/blobServices/default/containers": [{"name": "sales"}, {"name": "gone"}],
        }
    )
    assert service_checks.databricks_problems(arm, GROUP, ["sales"]) == []
    storage["allowSharedKeyAccess"] = True
    del arm.answers[f"{providers}/Microsoft.Databricks/workspaces"]
    assert len(service_checks.databricks_problems(arm, GROUP, ["sales", "factory"])) == 3
