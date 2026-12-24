"""Azure の側の準備。強い権限を一時的に持つことと、画面で選ぶものの一覧。"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from alzkit import config
from alzkit.arm import ArmClient, ArmError, ArmWriter
from alzkit.graph import GraphClient
from alzkit.seed import BILLING_API

AUTHORIZATION_API = "2022-04-01"
ELEVATE = "/providers/Microsoft.Authorization/elevateAccess"
ELEVATE_API = "2016-07-01"
MANAGEMENT_GROUP_API = "2023-04-01"
SUBSCRIPTION_API = "2022-12-01"
OWNER = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
USER_ACCESS_ADMINISTRATOR = "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9"
ROOT_ASSIGNMENTS = "/providers/Microsoft.Authorization/roleAssignments"
# 自分で付けた割り当ての名前を決める、名前空間。
NAMESPACE = uuid.UUID("5f0a5a0e-7a3e-4c0e-9d3b-0f6a2c1f7b11")
# 自分で付けた所有者の割り当ての説明。後ろは、ユーザー アクセス管理者も付けたとき。
MARK = "Azure Landing Zones setup: only for the duration of the work"
ELEVATED = "(elevated)"
WAIT_TRIES = 30
WAIT_SECONDS = 10


class NotAllowed(Exception):
    """サインインした人のロールが足りない。"""


class RootAccess:
    """最上位の範囲（`/`）の所有者。持っていなければ、作業の間だけ持つ。

    種まきは、テナントの最上位の管理グループと、管理グループの外（Entra ID の診断設定）にも書く。
    グローバル管理者は、自分をユーザー アクセス管理者にできる（elevateAccess）。

    自分で付けた所有者の割り当ては、名前と説明で見分ける。実行が途中で切れても、次の実行が、
    前から持っていたものと取り違えずに、外せる。
    """

    def __init__(
        self,
        connect: Callable[[], ArmWriter],
        person_id: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """`connect` は、新しいトークンで Azure につなぐ（権限を変えた後は、取り直す）。"""
        self._connect = connect
        self._person_id = person_id
        self._sleep = sleep
        self._path = f"{ROOT_ASSIGNMENTS}/{uuid.uuid5(NAMESPACE, f'{person_id}/owner')}"
        self._owner = False
        """所有者を、自分で付けた。"""
        self._elevated = False
        """ユーザー アクセス管理者を、自分で付けた。"""

    @property
    def held(self) -> bool:
        """自分で付けた権限が、まだ残っているか。"""
        return self._owner or self._elevated

    def ensure(self) -> None:
        held = self._roles(self._connect())
        if found := held.get(OWNER):
            if _last(found["id"]) == _last(self._path):
                self._owner = True
                self._elevated |= ELEVATED in found["properties"].get("description", "")
            return
        if USER_ACCESS_ADMINISTRATOR not in held:
            try:
                self._connect().begin(ELEVATE, ELEVATE_API)
            except ArmError as error:
                if error.status_code in (401, 403):
                    raise NotAllowed from error
                raise
            self._elevated = True
            self._wait_for(USER_ACCESS_ADMINISTRATOR)
        body = {
            "properties": {
                "roleDefinitionId": f"/providers/Microsoft.Authorization/roleDefinitions/{OWNER}",
                "principalId": self._person_id,
                "principalType": "User",
                "description": f"{MARK} {ELEVATED}" if self._elevated else MARK,
            }
        }
        self._owner = True
        when_allowed(
            lambda: self._connect().put(self._path, AUTHORIZATION_API, body), sleep=self._sleep
        )
        self._wait_for(OWNER)

    def restore(self) -> None:
        """自分で付けた割り当てを外す。所有者は、ユーザー アクセス管理者の権限で、先に外せる。"""
        arm = self._connect()
        if self._owner:
            arm.delete(self._path, AUTHORIZATION_API, missing_ok=True)
            self._owner = False
        if self._elevated and (found := self._roles(arm).get(USER_ACCESS_ADMINISTRATOR)):
            arm.delete(found["id"], AUTHORIZATION_API, missing_ok=True)
            self._elevated = False

    def _roles(self, arm: ArmClient) -> dict[str, dict[str, Any]]:
        """最上位の範囲に、直接持っているロールの割り当て。読む権限がなければ、空。"""
        try:
            return {
                _last(item["properties"]["roleDefinitionId"]): item
                for item in arm.list(
                    ROOT_ASSIGNMENTS,
                    AUTHORIZATION_API,
                    **{"$filter": f"principalId eq '{self._person_id}'"},
                )
                if item["properties"]["scope"] == "/"
                and item["properties"]["principalId"] == self._person_id
            }
        except ArmError as error:
            if error.status_code in (401, 403):
                return {}
            raise

    def _wait_for(self, role: str) -> None:
        """ロールが効くまで待つ。"""
        for _ in range(WAIT_TRIES):
            if role in self._roles(self._connect()):
                return
            self._sleep(WAIT_SECONDS)
        raise NotAllowed


def _last(path: str) -> str:
    return path.rsplit("/", 1)[-1].lower()


def when_allowed[T](
    call: Callable[[], T], *, sleep: Callable[[float], None] = time.sleep, tries: int = WAIT_TRIES
) -> T:
    """付けたばかりの権限が効くまで、断られる間は、待ってやり直す。"""
    for _ in range(tries - 1):
        try:
            return call()
        except ArmError as error:
            if error.status_code not in (401, 403):
                raise
        sleep(WAIT_SECONDS)
    return call()


def prepare_management_groups(
    arm: ArmWriter, tenant_id: str, *, sleep: Callable[[float], None] = time.sleep
) -> None:
    """管理グループを使ったことのないテナントで、使い始める。最上位のグループができるまで待つ。"""
    root = f"/providers/Microsoft.Management/managementGroups/{tenant_id}"
    for attempt in range(WAIT_TRIES):
        try:
            if arm.get_or_none(root, MANAGEMENT_GROUP_API) is not None:
                return
        except ArmError as error:
            # 使い始める前と、権限が効くまでの間は、403 になる。
            if error.status_code != 403:
                raise
        if attempt == 0:
            arm.begin("/providers/Microsoft.Management/startTenantBackfill", MANAGEMENT_GROUP_API)
        sleep(WAIT_SECONDS)
    arm.get(root, MANAGEMENT_GROUP_API)


def subscriptions(arm: ArmClient) -> list[dict[str, str]]:
    """使えるサブスクリプション。"""
    return sorted(
        (
            {"id": item["subscriptionId"], "name": item["displayName"]}
            for item in arm.list("/subscriptions", SUBSCRIPTION_API)
            if item["state"] == "Enabled"
        ),
        key=lambda item: item["name"],
    )


def regions(arm: ArmClient, subscription_id: str, known: set[str]) -> list[dict[str, Any]]:
    """選べるリージョンと、2 つ目にできるリージョン（`paired`）。`known` は、短縮名のあるもの。

    選べるのは、デプロイと削除を、実物で確かめた組だけ（config.VERIFIED_REGIONS）。
    `primary` は、主リージョンにできるもの。常設部分のストレージ（GZRS）が、可用性ゾーンと、
    組になるリージョンの両方に写しを置くので、このサブスクリプションで、どちらも使えるものに限る。
    """
    verified = config.VERIFIED_REGIONS
    found = {
        item["name"]: item
        for item in arm.list(f"/subscriptions/{subscription_id}/locations", SUBSCRIPTION_API)
        if item["name"] in known
        and item["name"] in {*verified, *verified.values()}
        and item.get("metadata", {}).get("regionType") == "Physical"
    }
    result = []
    for name, item in found.items():
        pairs = [pair["name"] for pair in item["metadata"].get("pairedRegion", [])]
        paired = verified.get(name, "")
        result.append(
            {
                "name": name,
                "display_name": item["displayName"],
                "paired": paired if paired in found else "",
                "primary": name in verified
                and bool(pairs and item.get("availabilityZoneMappings")),
            }
        )
    return sorted(result, key=lambda item: item["display_name"])


def billing_scopes(arm: ArmClient) -> list[dict[str, str]]:
    """サインインした人が、サブスクリプションを作れる請求先。

    Microsoft Customer Agreement では請求書セクション、Enterprise Agreement では登録アカウント。
    従量課金（Microsoft Online Subscription Program）では、API でサブスクリプションを作れない。
    """
    found: list[dict[str, str]] = []
    try:
        accounts = list(arm.list("/providers/Microsoft.Billing/billingAccounts", BILLING_API))
    except ArmError as error:
        if error.status_code in (401, 403, 404):
            return []
        raise
    for account in accounts:
        kind = account["properties"].get("agreementType", "")
        name = account["properties"].get("displayName", "")
        try:
            if kind == "MicrosoftCustomerAgreement":
                found += [
                    {
                        "id": section["invoiceSectionId"],
                        "name": " / ".join(
                            part
                            for part in (
                                name,
                                section.get("billingProfileDisplayName", ""),
                                section.get("invoiceSectionDisplayName", ""),
                            )
                            if part
                        ),
                    }
                    for section in arm.query(
                        f"{account['id']}/listInvoiceSectionsWithCreateSubscriptionPermission",
                        BILLING_API,
                    )
                ]
            elif kind == "EnterpriseAgreement":
                found += [
                    {
                        "id": item["id"],
                        "name": f"{name} / {item['properties'].get('displayName', '')}",
                    }
                    for item in arm.list(f"{account['id']}/enrollmentAccounts", BILLING_API)
                ]
        except ArmError as error:
            # この請求のアカウントでは、何もできない人。
            if error.status_code not in (401, 403, 404):
                raise
    return found


def domains(graph: GraphClient) -> list[str]:
    """テナントの、確認済みのドメイン。既定のものを先頭にする。"""
    organization = graph.list("/organization", **{"$select": "verifiedDomains"})
    verified = organization[0]["verifiedDomains"] if organization else []
    return [
        item["name"]
        for item in sorted(verified, key=lambda item: not item.get("isDefault", False))
        if "Email" in item.get("capabilities", "Email")
    ]
