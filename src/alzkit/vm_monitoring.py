"""VM Insights と変更履歴（Change Tracking）を無効にしたときの片付け。

どちらも、ポリシー（Deploy-VM-Monitoring、Deploy-VM-ChangeTrack など）が、仮想マシンに、
基盤のデータ収集ルール（management スタックが作る）への関連付けを作る。関連付けがある間は、
ログが集まり続け、取り込みの費用がかかる。切り替え項目を無効にすると割り当ては外れるが、
作られた関連付けは残る。

パイプラインが、management スタックの apply のジョブで消す（uv run alzkit vm-monitoring
cleanup。management スタックの ID で実行する。本番の階層に、監視の設定を扱えるロールがある）。

- 無効にしたとき: 残っている関連付けを、毎回探して消す。割り当てが外れるまでの間に作り直された
  ものも、次の実行で消える（AMBA の片付けと同じ。ADR-0044）
- 基盤を削除するとき: management スタックを消す前に、すべて消す
- 関連付けだけを消す。ポリシーが入れた拡張機能（Azure Monitor エージェントなど）は残す。
  関連付けがなければ何も集めず、費用もかからない。利用者が自分のデータ収集ルールで使っている
  ことがある
"""

from __future__ import annotations

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.arm import writer as arm_writer
from alzkit.config import Platform

# 切り替え項目と、その機能が使う基盤のデータ収集ルール
# （naming の data_collection_rule_ids のキー）。
FEATURES = {
    "vm_insights": "vminsights",
    "change_tracking": "changetracking",
}
ASSOCIATION_API = "2023-03-11"


def _query(rule_ids: list[str]) -> str:
    rules = ", ".join(repr(rule_id.lower()) for rule_id in sorted(rule_ids))
    return " ".join(
        [
            "insightsresources",
            "| where type =~ 'microsoft.insights/datacollectionruleassociations'",
            f"| where tolower(tostring(properties.dataCollectionRuleId)) in ({rules})",
            "| project id",
            "| order by id asc",
        ]
    )


def rule_ids(platform: Platform, *, destroy: bool = False) -> list[str]:
    """関連付けを消す、基盤のデータ収集ルール。無効の機能のもの（基盤の削除では、すべて）。"""
    ids = naming.platform_resources(platform)["data_collection_rule_ids"]
    return sorted(
        ids[rule] for toggle, rule in FEATURES.items() if destroy or not platform.toggles[toggle]
    )


def leftovers(arm: ArmClient, platform: Platform, *, destroy: bool = False) -> list[str]:
    """消す関連付けの ID。"""
    rules = rule_ids(platform, destroy=destroy)
    if not rules:
        return []
    rows = arm.graph(_query(rules), management_groups=[platform.root_id])
    return [row["id"] for row in rows]


def delete(arm: ArmClient, found: list[str]) -> None:
    """関連付けを消す。もうないもの（仮想マシンごと消えたもの）は、消えたものとして進む。"""
    writer = arm_writer(arm)
    for association_id in found:
        writer.delete(association_id, ASSOCIATION_API, missing_ok=True)
