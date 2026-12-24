"""ログを書き込むストレージ（フローログの書き込み先、ログの書き出し先）に共通の検査。"""

from __future__ import annotations

from typing import Any

# Defender for Cloud の「機密データの検出」が、ネットワークを閉じたストレージを調べるために、
# 自分で足す例外の相手（サブスクリプションごとに 1 つあるスキャナー）。ADR-0016。
SCANNER = "/providers/Microsoft.Security/datascanners/storageDataScanner"


def assert_closed(storage: dict[str, Any], tenant_id: str) -> None:
    """公開アクセスなし、共有キーなし。穴は、信頼済みの Azure サービスと、スキャナーの例外だけ。

    スキャナーの例外は、Defender for Cloud が足す（足す時期は決まっていない）。あってもなくても
    よいが、相手は、同じテナントの、同じサブスクリプションのスキャナーに限る。
    ADR-0016、ADR-0041、ADR-0042。
    """
    properties = storage["properties"]
    assert properties["publicNetworkAccess"] == "Disabled"
    assert properties["allowSharedKeyAccess"] is False
    assert properties["allowBlobPublicAccess"] is False
    assert properties["minimumTlsVersion"] == "TLS1_2"
    assert properties["encryption"]["requireInfrastructureEncryption"] is True
    acls = properties["networkAcls"]
    assert (acls["defaultAction"], acls["bypass"]) == ("Deny", "AzureServices")
    assert acls.get("ipRules", []) == [] and acls.get("virtualNetworkRules", []) == []
    subscription = "/".join(storage["id"].split("/")[:3])
    scanner = (tenant_id.lower(), f"{subscription}{SCANNER}".lower())
    for rule in acls.get("resourceAccessRules", []):
        assert (rule["tenantId"].lower(), rule["resourceId"].lower()) == scanner
