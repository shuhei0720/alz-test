"""AMBA（Azure Monitor Baseline Alerts）のポリシーが作ったアラートのルールの片付け。ADR-0044。

AMBA のルールのうち、リソースごとのメトリックのルールなどは、対象のリソースのリソースグループに
置かれる。割り当てを外しても、スタックを消しても残り、費用がかかり続ける。

どちらも、パイプラインが、management スタックの apply のジョブで消す（uv run alzkit amba cleanup。
management スタックの ID で実行する）。

- 切り替え項目 amba を無効にしたとき: 残っているものを、毎回探して消す。plan のジョブが見つけたら、
  差分がなくても apply のジョブを動かす。割り当てが消えるまでの間に作り直されたものも、
  次の実行で消える（Terraform の state で 1 件ずつ持つと、消した後、次の plan より前に
  同じ名前で作り直されたものを、消し済みと見なしてしまう）
- 基盤を削除するとき: management スタックを消す前に、すべて消す
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from alzkit.arm import ArmClient
from alzkit.arm import writer as arm_writer
from alzkit.config import Platform

# AMBA のポリシーが、作るルールに付けるタグ。
TAG = "_deployed_by_amba"
# ルールの種類（小文字）と、消すときの API バージョン。消すだけなので、古くなっても使える。
# アクティビティログのアラートは、サービス正常性のアラート（modules/subscription-settings）と同じ版
# （テストが確かめる。そちらは alzkit versions が追う）。
RULE_APIS = {
    "microsoft.insights/metricalerts": "2026-01-01",
    "microsoft.insights/scheduledqueryrules": "2026-03-01",
    "microsoft.insights/activitylogalerts": "2026-01-01",
}
QUERY = " ".join(
    [
        "resources",
        f"| where type in~ ({', '.join(repr(name) for name in RULE_APIS)})",
        f"| where isnotempty(tags['{TAG}'])",
        "| project id, type = tolower(type)",
        "| order by id asc",
    ]
)


def made_by_amba(resource: Mapping[str, Any]) -> bool:
    """AMBA のポリシーが作ったもの（作り手のタグがある）か。

    リソースごとのルールは、対象のリソースのリソースグループに置かれる。Terraform の管理外のものを
    見つける監査（Audit-Tag-DeployedBy）と、実環境テストは、これを除いて数える。
    """
    return TAG in (resource.get("tags") or {})


def rules(arm: ArmClient, platform: Platform) -> list[tuple[str, str]]:
    """最上位の管理グループの下にある、AMBA のルールの ID と種類。"""
    rows = arm.graph(QUERY, management_groups=[platform.root_id])
    return [(row["id"], row["type"]) for row in rows]


def leftovers(
    arm: ArmClient, platform: Platform, *, destroy: bool = False
) -> list[tuple[str, str]]:
    """消すルール。amba が有効なら（基盤の削除を除いて）、何も消さない。"""
    if platform.toggles["amba"] and not destroy:
        return []
    return rules(arm, platform)


def delete(arm: ArmClient, found: list[tuple[str, str]]) -> None:
    """ルールを消す。もうないものは、消えたものとして進む。

    基盤の削除では、接続のスタックと払い出しのスタックが、先にリソースグループごと消している。
    そのルールが Resource Graph にまだ残っていると、消そうとしたときには、もうない。
    """
    writer = arm_writer(arm)
    for rule_id, rule_type in found:
        writer.delete(rule_id, RULE_APIS[rule_type], missing_ok=True)
