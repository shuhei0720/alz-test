"""log-archive スタックの仕様。不変ストレージへのログの書き出し先（ADR-0042）。

uv run pytest tests/spec/test_log_archive.py --live

書き出し先は、基盤を削除しても、ふだんは残す（config/stacks.yaml の destroy）。削除の後のことは、
test_destroyed.py が確かめる。書き出しのルールは、test_management.py が確かめる。
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import storage_checks

from alzkit import config, naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])

RESOURCE_GROUP_API = "2025-04-01"
STORAGE_API = "2026-09-01"


@pytest.fixture(scope="module")
def resources(platform: Platform) -> dict[str, Any]:
    return naming.platform_resources(platform)


@pytest.fixture(scope="module")
def logging() -> config.Logging:
    return config.load_logging(PATHS.config)


def _containers(logging: config.Logging) -> list[str]:
    """書き出しが書くコンテナー（am- とテーブル名を小文字にしたもの）。"""
    return [f"am-{table.lower()}" for table in logging.long_term_retention]


@pytest.mark.req("FR-MGT-02", "FR-GOV-06")
def test_archive_group_sits_in_the_management_subscription(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    group = arm.get(resources["log_archive_resource_group_id"], RESOURCE_GROUP_API)
    management = f"/subscriptions/{platform.subscriptions['management']}/"

    assert group["id"].lower().startswith(management.lower())
    assert group["location"] == platform.primary_region.name
    assert platform.tags.items() <= group.get("tags", {}).items()


@pytest.mark.req("FR-MGT-02", "NFR-SEC-04")
def test_archive_storage_is_closed_and_copied_to_the_paired_region(
    arm: ArmClient, platform: Platform, resources: dict[str, Any]
) -> None:
    storage_id = resources["log_archive_storage_account_id"]
    storage = arm.get(storage_id, STORAGE_API)

    assert storage["location"] == platform.primary_region.name
    assert storage["sku"]["name"] == "Standard_GRS"
    assert platform.tags.items() <= storage.get("tags", {}).items()
    # ワークスペースの書き出しは、信頼済みの Azure サービスの例外で書く。
    # ほかの穴は、Defender for Cloud のスキャナーだけ。
    storage_checks.assert_closed(storage, platform.tenant_id)

    blob = arm.get(f"{storage_id}/blobServices/default", STORAGE_API)
    assert blob["properties"]["containerDeleteRetentionPolicy"] == {"enabled": True, "days": 7}
    assert blob["properties"]["deleteRetentionPolicy"]["enabled"] is True


@pytest.mark.req("FR-MGT-02")
def test_every_exported_table_has_a_container_that_nobody_can_rewrite(
    arm: ArmClient,
    platform: Platform,
    resources: dict[str, Any],
    logging: config.Logging,
    eventually: Callable[..., Any],
) -> None:
    """テーブルごとのコンテナーに、設定ファイルどおりの保持の設定がある。

    ロックは、書き出しが有効で、設定がロックを求めるときだけ。一度ロックしたものは、
    書き出しを無効にしてもロックのまま（取り消せない）。

    保持の設定は、置いた直後は、読み取りが古い内容（設定なし = 0 日）を返すことがある
    （ゼロからのデプロイで確認。数分後には、設定どおりに読めた）。そのあいだは待つ。
    """
    storage_id = resources["log_archive_storage_account_id"]
    settings = logging.immutable_export

    def check(container: str) -> None:
        policy = arm.get(
            f"{storage_id}/blobServices/default/containers/{container}/immutabilityPolicies/default",
            STORAGE_API,
        )
        properties = policy["properties"]
        assert properties["immutabilityPeriodSinceCreationInDays"] == settings.retention_days, (
            f"{container}: 期間が設定ファイルと違います。延ばす手順は OPS-003 にあります"
        )
        # 書き出しは追加 BLOB に書き足す。
        assert properties["allowProtectedAppendWrites"] is True
        if platform.toggles["log_immutable_export"] and settings.locked:
            assert properties["state"] == "Locked", container

    for container in _containers(logging):
        eventually(functools.partial(check, container))


@pytest.mark.req("FR-MGT-02")
def test_archive_deletes_only_what_the_retention_allows(
    arm: ArmClient, resources: dict[str, Any], logging: config.Logging
) -> None:
    """保持の期間の過ぎた BLOB を消すルールが、1 本だけある。"""
    storage_id = resources["log_archive_storage_account_id"]
    policy = arm.get(f"{storage_id}/managementPolicies/default", STORAGE_API)

    (rule,) = policy["properties"]["policy"]["rules"]
    assert rule["enabled"] is True
    filters = rule["definition"]["filters"]
    assert filters["blobTypes"] == ["appendBlob"]
    assert sorted(filters["prefixMatch"]) == sorted(f"{name}/" for name in _containers(logging))
    delete = rule["definition"]["actions"]["baseBlob"]["delete"]
    assert delete == {"daysAfterModificationGreaterThan": logging.immutable_export.retention_days}
