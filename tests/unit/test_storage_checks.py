"""ログ用のストレージの検査（tests/spec/storage_checks.py）が、認める例外を取り違えないこと。"""

from __future__ import annotations

from typing import Any

import pytest
import storage_checks

TENANT = "11111111-1111-1111-1111-111111111111"
SUBSCRIPTION = "/subscriptions/22222222-2222-2222-2222-222222222222"
SCANNER = f"{SUBSCRIPTION}/providers/Microsoft.Security/datascanners/storageDataScanner"


def storage(*rules: dict[str, str], **acls: Any) -> dict[str, Any]:
    return {
        "id": f"{SUBSCRIPTION}/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/st",
        "properties": {
            "publicNetworkAccess": "Disabled",
            "allowSharedKeyAccess": False,
            "allowBlobPublicAccess": False,
            "minimumTlsVersion": "TLS1_2",
            "encryption": {"requireInfrastructureEncryption": True},
            "networkAcls": {
                "defaultAction": "Deny",
                "bypass": "AzureServices",
                "ipRules": [],
                "virtualNetworkRules": [],
                "resourceAccessRules": list(rules),
                **acls,
            },
        },
    }


@pytest.mark.req("FR-MGT-02", "FR-NET-13")
def test_storage_without_exceptions_is_closed() -> None:
    storage_checks.assert_closed(storage(), TENANT)


@pytest.mark.req("FR-MGT-02", "FR-NET-13")
def test_scanner_of_the_same_subscription_is_allowed() -> None:
    """Defender for Cloud が足す例外。Azure が返す大文字と小文字の違いは、問わない。"""
    storage_checks.assert_closed(storage({"tenantId": TENANT, "resourceId": SCANNER}), TENANT)
    storage_checks.assert_closed(
        storage(
            {
                "tenantId": TENANT.upper(),
                "resourceId": SCANNER.replace("datascanners", "dataScanners"),
            }
        ),
        TENANT,
    )


@pytest.mark.req("FR-MGT-02", "FR-NET-13")
@pytest.mark.parametrize(
    "rule",
    [
        # ほかのテナント
        {"tenantId": "33333333-3333-3333-3333-333333333333", "resourceId": SCANNER},
        # ほかのサブスクリプションのスキャナー
        {
            "tenantId": TENANT,
            "resourceId": SCANNER.replace("2222", "4444"),
        },
        # すべてのサブスクリプション
        {
            "tenantId": TENANT,
            "resourceId": f"/subscriptions/*{storage_checks.SCANNER}",
        },
        # スキャナーでないリソース
        {
            "tenantId": TENANT,
            "resourceId": f"{SUBSCRIPTION}/resourceGroups/rg/providers/Microsoft.Logic/workflows/a",
        },
        # スキャナーの名前で始まる、別のリソース
        {"tenantId": TENANT, "resourceId": f"{SCANNER}/extra"},
    ],
)
def test_any_other_exception_is_refused(rule: dict[str, str]) -> None:
    with pytest.raises(AssertionError):
        storage_checks.assert_closed(storage(rule), TENANT)
    with pytest.raises(AssertionError):
        storage_checks.assert_closed(
            storage({"tenantId": TENANT, "resourceId": SCANNER}, rule), TENANT
        )


@pytest.mark.req("FR-MGT-02", "FR-NET-13")
@pytest.mark.parametrize(
    "acls",
    [
        {"defaultAction": "Allow"},
        {"bypass": "None"},
        {"ipRules": [{"value": "203.0.113.10"}]},
        {"virtualNetworkRules": [{"id": f"{SUBSCRIPTION}/x"}]},
    ],
)
def test_other_openings_are_refused(acls: dict[str, Any]) -> None:
    with pytest.raises(AssertionError):
        storage_checks.assert_closed(storage(**acls), TENANT)
