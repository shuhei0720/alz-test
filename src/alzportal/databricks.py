"""チームが使える Databricks の一式と、会社で初めて使うときの設定（docs/adr/ADR-0055）。

使うチームは、チームの定義（共有のもの）か、払い出しの定義（専用のもの）にある。ポータルの ID は、
Databricks の中を読めない（読めると、チームのデータまで読めるため）。ワークスペースの入口だけを、
Azure から読む。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import naming, services

# 先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
WORKSPACES_QUERY = """// alzportal:databricks-workspaces
resources
| where tolower(resourceGroup) in ({groups})
| where type =~ 'microsoft.databricks/workspaces'
| project url = tostring(properties.workspaceUrl), resource_group = tolower(resourceGroup)"""

type Graph = Callable[[str], list[dict[str, Any]]]


@dataclass(frozen=True)
class Place:
    landing_zone: str
    display_name: str
    shared: bool
    """会社で共有するものか。違えば、この払い出しに専用のもの。"""
    sql_size: str
    """SQL の計算の大きさ（2X-Small など）。"""
    warehouse: str
    """チームの SQL の計算の名前。"""
    catalog: str
    """チームのデータの場所（カタログ）の名前。"""
    url: str
    """ワークスペースの入口。まだ作られていなければ、空。"""


@dataclass(frozen=True)
class Setup:
    """会社で初めて使うときの設定（1 回だけ、人が Databricks の画面でする）に要るもの。"""

    url: str
    """できたワークスペースの入口。"""
    name: str
    """管理者にする相手（パイプラインの払い出しの ID）の名前。"""
    application_id: str


def places(
    team: str,
    teams: Mapping[str, Mapping[str, Any]],
    landing_zones: Mapping[str, Mapping[str, Any]],
    graph: Graph,
) -> list[Place]:
    """このチームが使う Databricks。定義に書いてあるもの（まだ作られていないものも）。"""
    used = {
        name: definition
        for name, definition in sorted(landing_zones.items())
        if not definition.get("removed", False)
        if team in services.team_users("databricks", definition, teams)
    }
    urls = workspaces(list(used), graph)
    return [
        Place(
            landing_zone=name,
            display_name=str(definition.get("display_name", name)),
            shared=(shared := bool(definition["services"]["databricks"].get("shared", False))),
            sql_size=str(definition["services"]["databricks"]["sql_size"]),
            warehouse=team,
            catalog=naming.databricks_catalog(name, team, shared=shared),
            url=urls.get(name, ""),
        )
        for name, definition in used.items()
    ]


def workspaces(names: list[str], graph: Graph) -> dict[str, str]:
    """払い出しの名前から、ワークスペースの入口。まだないものは、入れない。"""
    if not names:
        return {}
    groups = {naming.databricks_resource_group(name).lower(): name for name in names}
    listed = ", ".join(f"'{group}'" for group in groups)
    return {
        groups[str(row["resource_group"])]: f"https://{row['url']}"
        for row in graph(WORKSPACES_QUERY.replace("{groups}", listed))
        if row["url"]
    }
