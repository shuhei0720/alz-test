"""基盤が作るサービス（AI、データ、Databricks の一式）の検査。払い出しの仕様から使う。

中のデータ（会話、ファイル、レポートなど）は読まない。閉じ方と、定義のとおりのものがあるかを、
Azure のリソースの設定だけで確かめる。Fabric と Databricks の中は、検査の ID では読めないので、
見ない。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from alzkit.arm import ArmClient

FOUNDRY_API = "2026-11-01"
COST_LIMIT_API = "2026-11-15-preview"
ENDPOINT_API = "2026-03-01"
FABRIC_API = "2023-11-01"
DATABRICKS_API = "2026-01-01"
LOGIC_API = "2019-05-01"

# 種類、API、閉じた入口、止めた鍵（リソースの properties にある項目と、あるべき値）。
_FILES: tuple[tuple[str, str, Mapping[str, Any]], ...] = (
    (
        "Microsoft.Storage/storageAccounts",
        "2026-09-01",
        {"publicNetworkAccess": "Disabled", "allowSharedKeyAccess": False},
    ),
    ("Microsoft.KeyVault/vaults", "2026-02-01", {"publicNetworkAccess": "Disabled"}),
)
_CLOSED: tuple[tuple[str, str, Mapping[str, Any]], ...] = (
    (
        "Microsoft.CognitiveServices/accounts",
        FOUNDRY_API,
        {
            "publicNetworkAccess": "Disabled",
            "disableLocalAuth": True,
            "restrictOutboundNetworkAccess": True,
        },
    ),
    (
        "Microsoft.DocumentDB/databaseAccounts",
        "2026-07-15",
        {"publicNetworkAccess": "Disabled", "disableLocalAuth": True},
    ),
    (
        "Microsoft.Search/searchServices",
        "2026-09-01-Preview",
        {"publicNetworkAccess": "Disabled", "disableLocalAuth": True},
    ),
    *_FILES,
)
_REGISTRY = (
    "Microsoft.ContainerRegistry/registries",
    "2025-11-01",
    {"publicNetworkAccess": "Disabled", "adminUserEnabled": False},
)
_GATEWAY = (
    "Microsoft.ApiManagement/service",
    "2024-05-01",
    {"publicNetworkAccess": "Disabled"},
)


def _of_type(arm: ArmClient, group_id: str, kind: str, api: str) -> list[dict[str, Any]]:
    return list(arm.list(f"{group_id}/providers/{kind}", api))


def _same(found: Any, wanted: Any) -> bool:
    """サービスによって、大文字の付け方が違う（disabled と Disabled）。"""
    if isinstance(wanted, str):
        return str(found).lower() == wanted.lower()
    return bool(found == wanted)


def _settings_problems(
    arm: ArmClient, group_id: str, wanted: Iterable[tuple[str, str, Mapping[str, Any]]]
) -> list[str]:
    """それぞれの種類が 1 つずつあり、設定があるべき値か。"""
    problems = []
    for kind, api, settings in wanted:
        found = _of_type(arm, group_id, kind, api)
        if len(found) != 1:
            problems.append(f"{kind} が {len(found)} 個ある（1 個のはず）")
            continue
        properties = found[0]["properties"]
        problems += [
            f"{kind} の {name} が {properties.get(name)}（{value} のはず）"
            for name, value in settings.items()
            if not _same(properties.get(name), value)
        ]
    return problems


def closed_problems(arm: ArmClient, group_id: str, ai: Mapping[str, Any]) -> list[str]:
    """部品がそろっていて、どれも閉域で、鍵やパスワードでつなげないか。"""
    wanted = [*_CLOSED]
    if ai.get("registry", True):
        wanted.append(_REGISTRY)
    if ai.get("gateway", True):
        wanted.append(_GATEWAY)
    problems = _settings_problems(arm, group_id, wanted)
    for endpoint in _of_type(arm, group_id, "Microsoft.Network/privateEndpoints", ENDPOINT_API):
        for link in endpoint["properties"].get("privateLinkServiceConnections", []):
            state = link["properties"]["privateLinkServiceConnectionState"]["status"]
            if state != "Approved":
                problems.append(f"{endpoint['name']} のつながりが {state}")
    return problems


def ai_problems(
    arm: ArmClient, group_id: str, ai: Mapping[str, Any], limits: Mapping[str, int]
) -> list[str]:
    """モデルと、使うチームの場所と、費用の上限が、定義のとおりか。

    `limits` は、チームごとの上限。
    """
    accounts = _of_type(arm, group_id, "Microsoft.CognitiveServices/accounts", FOUNDRY_API)
    if len(accounts) != 1:
        return []  # closed_problems が知らせる。
    foundry = accounts[0]
    problems = []

    models = {item["name"] for item in arm.list(f"{foundry['id']}/deployments", FOUNDRY_API)}
    if missing := {model["name"] for model in ai["models"]} - models:
        problems.append(f"置いていないモデルがある: {', '.join(sorted(missing))}")

    # チームは、自分でプロジェクトを足せない。定義にないものは、使うのをやめたチームのもの。
    projects = {
        item["name"].rsplit("/", 1)[-1]: item["id"]
        for item in arm.list(f"{foundry['id']}/projects", FOUNDRY_API)
    }
    if set(projects) != set(limits):
        problems.append(f"場所のあるチームが {sorted(projects)}（{sorted(limits)} のはず）")

    found = {
        item["name"].rsplit("/", 1)[-1]: item["properties"].get("amount")
        for item in arm.list(f"{foundry['id']}/costControls", COST_LIMIT_API)
    }
    for team, limit in limits.items():
        if found.get(f"monthly-{team}") != limit:
            problems.append(
                f"{team} の費用の上限が {found.get(f'monthly-{team}')}（{limit} のはず）"
            )
        if team not in projects:
            continue
        # これができていないと、エージェントも、ファイルの追加も断られる。
        store = arm.get_or_none(f"{projects[team]}/capabilityHosts/agents", FOUNDRY_API) or {}
        state = store.get("properties", {}).get("provisioningState")
        if state != "Succeeded":
            problems.append(f"{team} のエージェントの置き場所が {state}")
    return problems


def data_problems(arm: ArmClient, group_id: str, data: Mapping[str, Any]) -> list[str]:
    """容量の大きさと、動かす時間の仕組みが、定義のとおりか。"""
    problems = []
    capacities = _of_type(arm, group_id, "Microsoft.Fabric/capacities", FABRIC_API)
    sizes: Collection[str] = [item["sku"]["name"] for item in capacities]
    if sizes != [data["capacity"]]:
        problems.append(f"容量が {sizes}（{data['capacity']} が 1 つのはず）")

    schedules = {
        item["name"].rsplit("-", 1)[-1]: item["properties"]
        for item in _of_type(arm, group_id, "Microsoft.Logic/workflows", LOGIC_API)
    }
    hours = data.get("hours")
    wanted = {"resume": hours["start"], "suspend": hours["stop"]} if hours else {}
    if set(schedules) != set(wanted):
        problems.append(f"動かす・止める仕組みが {sorted(schedules)}（{sorted(wanted)} のはず）")
        return problems
    for action, hour in wanted.items():
        schedule = schedules[action]
        recurrence = schedule["definition"]["triggers"]["schedule"]["recurrence"]
        if schedule["state"] != "Enabled" or recurrence["schedule"]["hours"] != [hour]:
            problems.append(f"{action} の仕組みが、{hour} 時に動く設定になっていない")
    return problems


def databricks_problems(arm: ArmClient, group_id: str, containers: Collection[str]) -> list[str]:
    """ワークスペースがサーバーレスで、データの置き場所が閉じていて、チームごとに分かれているか。

    `containers` は、チームごとのコンテナーの名前。
    """
    problems = _settings_problems(
        arm,
        group_id,
        [
            ("Microsoft.Databricks/workspaces", DATABRICKS_API, {"computeMode": "Serverless"}),
            *_FILES,
        ],
    )
    for storage in _of_type(arm, group_id, *_FILES[0][:2]):
        made = arm.list(f"{storage['id']}/blobServices/default/containers", _FILES[0][1])
        # 使うのをやめたチームの場所は、データを消さないために残す。
        if missing := set(containers) - {item["name"] for item in made}:
            problems.append(f"場所のないチームがある: {', '.join(sorted(missing))}")
    return problems
