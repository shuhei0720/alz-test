"""チームが使える AI の一式と、その接続先（docs/adr/ADR-0053）。

使うチームは、チームの定義（共有のもの）か、払い出しの定義（専用のもの）にある。接続先の名前は、
作るときに決まるので（消した後に作り直すと変わる）、Azure にあるものを読む。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import naming, services

# AI の一式のリソースグループにある、つなぐ先。先頭の注釈は、見本のデータでの起動が、
# どの問い合わせかを見分けるのに使う。
RESOURCES_QUERY = """// alzportal:ai-resources
resources
| where tolower(resourceGroup) in ({groups})
| where type in~ ('microsoft.cognitiveservices/accounts', 'microsoft.apimanagement/service',
                  'microsoft.containerregistry/registries')
| project name, type = tolower(type), resource_group = tolower(resourceGroup)"""


@dataclass(frozen=True)
class Place:
    landing_zone: str
    display_name: str
    shared: bool
    """会社で共有するものか。違えば、この払い出しに専用のもの。"""
    monthly_limit_usd: int
    models: list[str]
    project: str
    """Foundry のプロジェクトの接続先。まだ作られていなければ空。"""
    gateway: str | None
    """アプリがモデルを呼ぶ接続先（OpenAI の API の形）。まだ作られていなければ空。
    AI の入口のない一式では None。"""
    registry: str | None
    """コンテナーの置き場。まだ作られていなければ空。ない一式では None。"""


def places(
    team: str,
    teams: Mapping[str, Mapping[str, Any]],
    landing_zones: Mapping[str, Mapping[str, Any]],
    graph: Callable[[str], list[dict[str, Any]]],
) -> list[Place]:
    """このチームが使う AI の一式。定義に書いてあるもの（まだ作られていないものも）。"""
    used = {
        name: (definition, use)
        for name, definition in sorted(landing_zones.items())
        if not definition.get("removed", False)
        if (use := services.ai_users(definition, teams).get(team))
    }
    if not used:
        return []
    groups = {name: naming.ai_resource_group(name).lower() for name in used}
    listed = ", ".join(f"'{group}'" for group in groups.values())
    found = {
        (str(row["resource_group"]), str(row["type"])): str(row["name"])
        for row in graph(RESOURCES_QUERY.replace("{groups}", listed))
    }

    def url(name: str, kind: str, form: str) -> str:
        resource = found.get((groups[name], kind))
        return form.format(resource) if resource else ""

    return [
        Place(
            landing_zone=name,
            display_name=str(definition.get("display_name", name)),
            shared=bool(definition["services"]["ai"].get("shared", False)),
            monthly_limit_usd=int(use["monthly_limit_usd"]),
            models=[model["name"] for model in definition["services"]["ai"]["models"]],
            project=url(
                name,
                "microsoft.cognitiveservices/accounts",
                f"https://{{}}.services.ai.azure.com/api/projects/{team}",
            ),
            gateway=url(
                name,
                "microsoft.apimanagement/service",
                "https://{}.azure-api.net/openai/v1",
            )
            if definition["services"]["ai"].get("gateway", True)
            else None,
            registry=url(name, "microsoft.containerregistry/registries", "{}.azurecr.io")
            if definition["services"]["ai"].get("registry", True)
            else None,
        )
        for name, (definition, use) in used.items()
    ]
