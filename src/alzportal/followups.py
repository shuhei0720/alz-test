"""部品を切り替えたあとに、パイプラインでは片付かないものを、お知らせの項目にする（FR-PRT-17）。

VM の自動バックアップ（切り替え項目 vm_backup）を無効にしても、ポリシーが作った Recovery Services
コンテナーと、その中のバックアップは残る。消すとバックアップのデータは戻らないので、基盤は消さない。
残っている間、そのサブスクリプションのお知らせに出す（宛先は、払い出しの所有者。基盤管理者は、
ポータルで全部を見る）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal import i18n
from alzportal.i18n import t

# 組み込みのポリシー「タグのない仮想マシンに、新しい Recovery Services コンテナーで
# バックアップを設定する」（98d0b9f8-fd90-49c9-88e2-d3baf3b0dd86。ALZ の Deploy-VM-Backup）が
# 作るコンテナーは、名前が RSVault-<リージョン>-<リソースグループの GUID> になる（ポリシーの
# テンプレートの変数 vaultName）。
POLICY_VAULT_PREFIX = "RSVault-"

BACKUP_QUERY = f"""// alzportal:backup-vaults
resources
| where type =~ 'microsoft.recoveryservices/vaults' and name startswith '{POLICY_VAULT_PREFIX}'
| summarize total = count() by subscriptionId"""

BACKUP_KEY = "followup:backup-vaults"


class Followups:
    def __init__(self, platform: Platform, arm: ArmClient) -> None:
        self._platform = platform
        self._arm = arm
        self._root = naming.management_group_ids(platform)["root"]

    def found(self) -> dict[str, list[dict[str, Any]]]:
        """サブスクリプションごとの項目。`kind` は followup、`total` は残っているものの数。"""
        if self._platform.toggles.get("vm_backup"):
            return {}
        rows = self._arm.graph(BACKUP_QUERY, management_groups=[self._root])
        titles = _titles(
            lambda: t(
                "VM の自動バックアップを止めたあとも、ポリシーが作ったバックアップが残っています",
                "Backups made by the policy remain after automatic VM backup was turned off",
            )
        )
        return {
            row["subscriptionId"]: [_item(BACKUP_KEY, titles, int(row["total"]))]
            for row in rows
            if row["total"]
        }


def _titles(text: Callable[[], str]) -> dict[str, str]:
    """言語ごとの名前。お知らせの画面は、`titles` から読む人の言語で出す。"""
    found = {}
    for language in i18n.LANGUAGES:
        with i18n.using(language):
            found[language] = text()
    return found


def _item(key: str, titles: dict[str, str], total: int) -> dict[str, Any]:
    # 定期通知とメールは、基盤の言語（日本語）で動く。
    title = titles[i18n.DEFAULT]
    return {"kind": "followup", "key": key, "title": title, "titles": titles, "total": total}
