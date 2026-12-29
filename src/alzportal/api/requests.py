"""申請と、承認、予約の購入の概算。"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Response

from alzportal.api.common import Admin, Served, Services, Signed, operation
from alzportal.auth import Principal
from alzportal.github import INSTALLED
from alzportal.i18n import t
from alzportal.prices import Unsupported
from alzportal.request_kinds import ACCOUNT, KINDS
from alzportal.request_states import INQUIRY, PURCHASE, Refused
from alzportal.requests import Request

log = logging.getLogger("alzportal")
router = APIRouter()
PLATFORM_KINDS = {kind.key for kind in KINDS if kind.platform}


def open_for_requests(services: Services, kind: str) -> None:
    """申請を受け付けられる状態か。受け付けられなければ、理由を付けて断る（FR-PRT-11）。

    基盤の設定は、基盤をデプロイする前にも変えられる（決めてから、デプロイする）。
    """
    if services.github.status().state != INSTALLED:
        raise Refused(
            t(
                "初期設定が済むまで、申請は受け付けられません。",
                "Requests are not accepted until the initial setup is finished.",
            )
        )
    if not (kind in PLATFORM_KINDS or services.directory.deployed()):
        raise Refused(
            t(
                "基盤がデプロイされていない間は、申請を受け付けられません。",
                "Requests are not accepted while the platform is not deployed.",
            )
        )
    if operation(services):
        raise Refused(
            t(
                "基盤のデプロイか削除が動いている間は、申請を受け付けられません。",
                "Requests are not accepted while a deploy or destroy of the platform is running.",
            )
        )


def may_request(services: Services, principal: Principal, kind: str, target: str) -> None:
    """この人が、この申請を出せるか（FR-PRT-07）。`target` は、対象の払い出しかチームの名前。

    新しい払い出し、新しいチーム、アドレスの予約は、だれでも。基盤の設定は、基盤管理者だけ。
    チームの変更、アプリの登録、アカウントの作成は、そのチームの管理者と
    基盤管理者。ほかは、その払い出しの所有者か共同作成者。
    """
    found = next((item for item in KINDS if item.key == kind), None)
    if found and found.admin and not principal.admin:
        detail = t(
            "基盤管理者だけが、出せる申請です。",
            "Only platform administrators can submit this request.",
        )
        raise HTTPException(status_code=403, detail=detail)
    if found and (found.new or found.platform):
        return
    if found and found.team:
        if services.teams.may_change(principal, target):
            return
        detail = t(
            "このチームについて申請できるのは、チームの管理者と基盤管理者だけです。",
            "Only team administrators and platform administrators can submit requests for "
            "this team.",
        )
        raise HTTPException(status_code=403, detail=detail)
    landing_zone = target
    for subscription in services.directory.visible_to(principal):
        if subscription.landing_zone == landing_zone and subscription.can_request:
            return
    detail = t(
        "この払い出しについて、申請できる権限がありません。",
        "You do not have access to submit requests for this landing zone.",
    )
    raise HTTPException(status_code=403, detail=detail)


def existing(services: Services, principal: Principal, number: str) -> Request:
    """この人が見られる申請。なければ、404。"""
    found = services.requests.get(principal, number)
    if found is None:
        detail = t("申請が見つかりません", "The request was not found")
        raise HTTPException(status_code=404, detail=detail)
    return found


def described(principal: Principal, found: Request) -> dict[str, Any]:
    """申請を、画面に返す形にする。申請した人の ID は返さず、見ている人のものかどうかを返す。"""
    item = asdict(found)
    mine = item.pop("who_id") == principal.object_id
    return {**item, "mine": mine}


def target_of(kind: str, landing_zone: str, team: str) -> str:
    """申請の対象の名前。チームの申請はチーム、ほかは払い出し。"""
    found = next((item for item in KINDS if item.key == kind), None)
    return team if found and found.team else landing_zone


@router.get("/api/requests/kinds")
def request_kinds(services: Served, principal: Signed) -> list[dict[str, Any]]:
    """この人が出せる申請の種類。基盤管理者だけのものは、ほかの人には出さない。

    アカウントのドメインが決まっていない基盤では、アカウントの作成を出さない。
    """
    return [
        {
            "key": kind.key,
            "title": kind.title,
            "summary": kind.summary,
            "new": kind.new,
            "platform": kind.platform,
            "team": kind.team,
            "account": kind.account,
        }
        for kind in KINDS
        if (principal.admin or not kind.admin)
        and (kind.key != ACCOUNT or services.platform.user_domain)
    ]


@router.get("/api/requests/form")
def request_form(
    services: Served, principal: Signed, kind: str, landing_zone: str = "", team: str = ""
) -> dict[str, Any]:
    """申請のフォーム（スキーマ）と、いまの値。"""
    target = target_of(kind, landing_zone, team)
    open_for_requests(services, kind)
    may_request(services, principal, kind, target)
    return services.requests.form(kind, target, principal)


@router.get("/api/requests")
def list_requests(services: Served, principal: Signed) -> list[dict[str, Any]]:
    return [described(principal, item) for item in services.requests.all(principal)]


@router.post("/api/requests")
def submit_request(services: Served, principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
    kind, reason = str(body.get("kind", "")), str(body.get("reason", ""))
    if kind == INQUIRY:
        # 問い合わせは、基盤がなくても受け付ける。
        subject = str(body.get("subject", ""))
        return described(principal, services.requests.ask(principal, subject, reason))
    target = target_of(kind, str(body.get("landing_zone", "")), str(body.get("team", "")))
    open_for_requests(services, kind)
    may_request(services, principal, kind, target)
    found = services.requests.submit(principal, kind, target, body.get("value"), reason)
    return described(principal, found)


@router.get("/api/purchases/skus")
def purchase_skus(
    services: Served, principal: Signed, landing_zone: str, resource_type: str, location: str = ""
) -> list[str]:
    """この種類（とリージョン）で買える、予約の SKU（予約のカタログから）。"""
    open_for_requests(services, PURCHASE)
    may_request(services, principal, PURCHASE, landing_zone)
    try:
        return services.prices.skus(landing_zone, resource_type, location or None)
    except Unsupported as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/api/purchases/estimate")
def purchase_estimate(services: Served, principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
    """出す前の、予約の購入の概算（小売価格から）。"""
    landing_zone = str(body.get("landing_zone", ""))
    open_for_requests(services, PURCHASE)
    may_request(services, principal, PURCHASE, landing_zone)
    try:
        found = services.requests.estimate(landing_zone, body.get("value"))
    except httpx.HTTPError as error:
        log.warning("小売価格を読めませんでした: %s", error)
        detail = t(
            "小売価格を読めませんでした。少し待って、もう一度試してください。",
            "Could not read the retail prices. Wait a moment and try again.",
        )
        raise HTTPException(status_code=502, detail=detail) from None
    return asdict(found)


@router.get("/api/requests/{number}")
def get_request(services: Served, principal: Signed, number: str) -> dict[str, Any]:
    found = existing(services, principal, number)
    return described(principal, found)


@router.post("/api/requests/{number}/approve")
def approve_request(services: Served, principal: Admin, number: str) -> dict[str, Any]:
    # 承認すると、パイプラインが適用する。払い出しの定義は、基盤がない間は、適用できない。
    found = existing(services, principal, number)
    open_for_requests(services, found.kind)
    return described(principal, services.requests.approve(principal, number))


@router.post("/api/requests/{number}/retry")
def retry_request(services: Served, principal: Admin, number: str) -> dict[str, Any]:
    """失敗した適用を、やり直す（払い出しのパイプラインの、失敗したジョブ）。"""
    found = existing(services, principal, number)
    open_for_requests(services, found.kind)
    return described(principal, services.requests.retry(principal, number))


@router.post("/api/requests/{number}/account")
def receive_account(
    services: Served, principal: Signed, number: str, response: Response
) -> dict[str, Any]:
    """承認されたアカウントを作り、はじめのパスワードを返す。この応答だけに載る。"""
    found, upn, password = services.requests.receive(principal, number)
    response.headers["Cache-Control"] = "no-store"
    return {**described(principal, found), "upn": upn, "password": password}


@router.post("/api/requests/{number}/reject")
def reject_request(
    services: Served, principal: Admin, number: str, body: dict[str, str]
) -> dict[str, Any]:
    found = services.requests.reject(principal, number, body.get("note", ""))
    return described(principal, found)


@router.post("/api/requests/{number}/answer")
def answer_request(
    services: Served, principal: Admin, number: str, body: dict[str, str]
) -> dict[str, Any]:
    found = services.requests.answer(principal, number, body.get("note", ""))
    return described(principal, found)


@router.post("/api/requests/{number}/withdraw")
def withdraw_request(services: Served, principal: Signed, number: str) -> dict[str, Any]:
    existing(services, principal, number)
    return described(principal, services.requests.withdraw(principal, number))
