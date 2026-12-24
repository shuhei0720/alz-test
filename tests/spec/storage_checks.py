"""ログを書き込むストレージ（フローログの書き込み先、ログの書き出し先）に共通の検査。"""

from __future__ import annotations

from typing import Any


def assert_closed(storage: dict[str, Any]) -> None:
    """公開アクセスなし、共有キーなし。穴は「信頼済みの Azure サービス」の例外だけ。

    ADR-0041、ADR-0042。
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
    assert acls.get("resourceAccessRules", []) == []
