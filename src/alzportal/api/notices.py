"""お知らせと、定期通知。"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException

from alzportal.api.common import Admin, Served, Signed, need_platform
from alzportal.i18n import t
from alzportal.mail import MailError
from alzportal.notices import StillRunning

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

router = APIRouter()


@router.get("/api/notices")
def notices(services: Served, principal: Signed) -> dict[str, Any]:
    """お知らせ（FR-PRT-17）。見られるサブスクリプションの、リスクの高い項目。"""
    if not services.directory.deployed():
        return {"checked_at": None, "notices": []}
    return services.notices.for_principal(principal)


@router.get("/api/platform/notifications")
def notification_runs(services: Served, principal: Admin) -> dict[str, Any]:
    """定期通知の設定と、実行の記録。"""
    return {**services.notices.settings(), "runs": services.notices.runs()}


@router.post("/api/platform/notifications/run")
def run_notifications(services: Served, principal: Admin) -> dict[str, str]:
    """定期通知を、いますぐ 1 回実行する。"""
    need_platform(services)
    try:
        services.notices.start(principal)
    except StillRunning as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "started"}


@router.post("/api/platform/notifications/test-mail")
def test_mail(services: Served, principal: Admin, body: dict[str, str]) -> dict[str, str]:
    """試しのメールを 1 通送る。メールの設定を確かめるため。"""
    to = (body.get("to") or "").strip()
    if not EMAIL.fullmatch(to):
        detail = t(
            "宛先のメールアドレスを確かめてください", "Check the email address of the recipient"
        )
        raise HTTPException(status_code=422, detail=detail)
    try:
        return {"id": services.notices.test_mail(principal, to)}
    except MailError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
