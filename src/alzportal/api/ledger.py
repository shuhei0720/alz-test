"""台帳と、アドレスのプール、構成図。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from alzportal.api.common import Served, Signed, need_platform

router = APIRouter()


@router.get("/api/ledger/subscriptions")
def subscription_ledger(services: Served, principal: Signed) -> list[dict[str, Any]]:
    """サブスクリプションの台帳（FR-PRT-30）。見られるものだけ。基盤管理者には、作成待ちも。"""
    return services.ledger.subscriptions(principal)


@router.get("/api/ledger/exemptions")
def exemption_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """適用除外の台帳。見られる払い出しのものと、基盤全体のもの（FR-PRT-32）。"""
    return services.ledger.exemptions(principal)


@router.get("/api/ledger/access")
def access_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """権限の台帳（FR-PRT-33）。見られるサブスクリプションの、ロールの割り当て。"""
    return services.ledger.access(principal)


@router.get("/api/ledger/dns")
def dns_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """Private DNS ゾーンの台帳（FR-PRT-31）。共有のゾーンと、見られる払い出しのゾーン。"""
    return services.ledger.dns(principal)


@router.get("/api/ledger/firewall")
def firewall_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """ファイアウォールのルールの台帳（FR-PRT-34）。共通ルールと、見られる払い出しのルール。"""
    return services.ledger.firewall(principal)


@router.get("/api/addresses")
def addresses(services: Served, principal: Signed) -> dict[str, Any]:
    """アドレスのプールの使用量と空き、割り当て（FR-PRT-28）。"""
    need_platform(services)
    return services.addresses.view(principal)


@router.get("/api/diagram")
def diagram(services: Served, principal: Signed) -> dict[str, Any]:
    """構成図。要素と、その状態と、切り口ごとの並べ方。"""
    return services.diagram.view(principal)
