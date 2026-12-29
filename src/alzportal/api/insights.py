"""サブスクリプションの一覧と、費用、セキュリティ、準拠、推奨事項。"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException

from alzkit.arm import ArmError
from alzportal.api.common import Admin, Served, Services, Signed, need_platform
from alzportal.auth import Principal
from alzportal.directory import Subscription
from alzportal.entra_logs import DAYS as ENTRA_LOG_DAYS
from alzportal.i18n import t

router = APIRouter()


@router.get("/api/subscriptions")
def subscriptions(services: Served, principal: Signed) -> list[dict[str, Any]]:
    return [
        {**asdict(item), "can_request": item.can_request}
        for item in services.directory.visible_to(principal)
    ]


def insights_of(services: Services, principal: Principal, subscription_id: str) -> Subscription:
    """費用と準拠を見せるサブスクリプション。この人が見られるものだけ（FR-PRT-18）。"""
    found = services.directory.find(principal, subscription_id)
    if found is None:
        detail = t("サブスクリプションが見つかりません", "The subscription was not found")
        raise HTTPException(status_code=404, detail=detail)
    # 基盤がない間は、費用と準拠を出さない（FR-PRT-11）。
    need_platform(services)
    return found


@router.get("/api/insights")
def insights(services: Served, principal: Signed) -> dict[str, Any]:
    """見られるサブスクリプションごとの要約。費用、スコア、非準拠と推奨事項の件数。"""
    if not services.directory.deployed():
        return {}
    posture = services.posture.summary()
    nothing = {"score": None, "high": 0, "noncompliant": 0, "advisor": 0}
    return {
        item.id: {"cost": services.costs.summary(item), **posture.get(item.id, nothing)}
        for item in services.directory.visible_to(principal)
    }


@router.get("/api/subscriptions/{subscription_id}/costs")
def subscription_costs(
    services: Served, principal: Signed, subscription_id: str, month: str = "", tag: str = ""
) -> dict[str, Any]:
    return services.costs.view(insights_of(services, principal, subscription_id), month, tag)


@router.get("/api/subscriptions/{subscription_id}/security")
def subscription_security(
    services: Served, principal: Signed, subscription_id: str
) -> dict[str, Any]:
    found = insights_of(services, principal, subscription_id).id
    # スコアの推移は、定期通知の実行が残したもの（Azure は、過去のスコアを返さない）。
    return {**services.posture.security(found), "history": services.notices.history(found)}


@router.get("/api/subscriptions/{subscription_id}/compliance")
def subscription_compliance(
    services: Served, principal: Signed, subscription_id: str
) -> dict[str, Any]:
    return services.posture.compliance(insights_of(services, principal, subscription_id))


@router.get("/api/subscriptions/{subscription_id}/advisor")
def subscription_advisor(
    services: Served, principal: Signed, subscription_id: str
) -> dict[str, Any]:
    return services.posture.advisor(insights_of(services, principal, subscription_id).id)


@router.get("/api/platform/security")
def platform_security(services: Served, principal: Admin) -> dict[str, Any]:
    """基盤全体の推奨事項と、基盤全体の適用除外（FR-SEC-08）。基盤管理者だけ。"""
    need_platform(services)
    return services.posture.platform_security(services.directory.all())


@router.get("/api/platform/entra-logs")
def entra_logs(services: Served, principal: Admin) -> dict[str, Any]:
    """Entra ID のログが、運用ログのワークスペースに届いているか（FR-MGT-04）。管理者だけ。"""
    need_platform(services)
    try:
        arrivals = services.entra_logs.arrivals()
    except ArmError as error:
        if error.status_code != 404:
            raise
        # 階層はあるが、ワークスペースがない。最初のデプロイか、削除の途中。
        detail = t(
            "運用ログのワークスペースが、まだありません。"
            "基盤のデプロイが終わると、ログが届いているかを、ここで確かめられます。",
            "The operations log workspace does not exist yet. "
            "Once the platform is deployed, you can check here whether the logs arrive.",
        )
        raise HTTPException(status_code=409, detail=detail) from None
    return {"days": ENTRA_LOG_DAYS, "logs": [asdict(arrival) for arrival in arrivals]}


@router.get("/api/costs")
def allocation(services: Served, principal: Signed, month: str = "") -> dict[str, Any]:
    """基盤の費用と、その配賦。"""
    need_platform(services)
    return services.costs.allocation(principal, month)
