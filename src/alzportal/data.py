"""チームが使えるデータの一式（Microsoft Fabric）と、その場所（docs/adr/ADR-0054）。

使うチームは、チームの定義（共有のもの）か、払い出しの定義（専用のもの）にある。ポータルの ID は、
Fabric の中を読めない（読めると、チームのデータまで読めるため）。容量が動いているかだけを、
Azure から読む。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import naming, services

# 先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
CAPACITIES_QUERY = """// alzportal:data-capacities
resources
| where tolower(resourceGroup) in ({groups})
| where type =~ 'microsoft.fabric/capacities'
| project name, state = tostring(properties.state), resource_group = tolower(resourceGroup)"""

# サービス プリンシパル（基盤の払い出しの ID）が、ワークスペースを作れるようにする。
# テナントで 1 回だけ。Fabric の管理者の権限が要るので、基盤の ID にはさせず、人が実行する。
ALLOW_WORKSPACES = (
    "az rest --method post --resource https://api.fabric.microsoft.com"
    " --url https://api.fabric.microsoft.com/v1/admin/tenantsettings"
    "/ServicePrincipalAccessGlobalAPIs/update --body '{\"enabled\": true}'"
)


@dataclass(frozen=True)
class Place:
    landing_zone: str
    display_name: str
    shared: bool
    """会社で共有するものか。違えば、この払い出しに専用のもの。"""
    capacity: str
    """容量の大きさ（F2 など）。"""
    hours: tuple[int, int] | None
    """平日に動かす時間（日本時間）。いつも動かすなら None。"""
    workspace: str
    """チームのワークスペースの名前。"""
    state: str
    """active（動いている）、paused（止まっている）、waiting（まだ作られていない）、
    changing（変わる途中）。"""


def places(
    team: str,
    teams: Mapping[str, Mapping[str, Any]],
    landing_zones: Mapping[str, Mapping[str, Any]],
    graph: Callable[[str], list[dict[str, Any]]],
) -> list[Place]:
    """このチームが使うデータの一式。定義に書いてあるもの（まだ作られていないものも）。"""
    used = {
        name: definition
        for name, definition in sorted(landing_zones.items())
        if not definition.get("removed", False)
        if team in services.team_users("data", definition, teams)
    }
    if not used:
        return []
    groups = {name: naming.data_resource_group(name).lower() for name in used}
    listed = ", ".join(f"'{group}'" for group in groups.values())
    states = {
        str(row["resource_group"]): str(row["state"])
        for row in graph(CAPACITIES_QUERY.replace("{groups}", listed))
    }
    known = {"": "waiting", "Active": "active", "Paused": "paused"}
    found = []
    for name, definition in used.items():
        data = definition["services"]["data"]
        hours = data.get("hours")
        found.append(
            Place(
                landing_zone=name,
                display_name=str(definition.get("display_name", name)),
                shared=bool(data.get("shared", False)),
                capacity=str(data["capacity"]),
                hours=(hours["start"], hours["stop"]) if hours else None,
                workspace=naming.data_workspace(name, str(teams[team].get("display_name", team))),
                state=known.get(states.get(groups[name], ""), "changing"),
            )
        )
    return found
