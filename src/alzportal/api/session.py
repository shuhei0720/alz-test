"""サインインした人と、基盤の状態。"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from azure.core.exceptions import AzureError
from fastapi import APIRouter, Request

from alzkit.arm import ArmError
from alzportal.api.common import Served, Signed, operation

log = logging.getLogger("alzportal")
router = APIRouter()


@router.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/session")
def session(services: Served, principal: Signed, request: Request) -> dict[str, Any]:
    platform = services.platform
    try:
        deployed, readable = services.directory.deployed(), True
    except (ArmError, httpx.HTTPError, AzureError) as error:
        # Azure が読めなくても、枠は開く（文書、申請、基盤のパイプラインは、Azure を読まない）。
        log.warning("基盤があるかを、Azure から読めない: %r", error)
        deployed, readable = services.directory.was_deployed, False
    return {
        "user": {"name": principal.name, "email": principal.email, "admin": principal.admin},
        "platform": {
            "name": platform.root_display_name,
            "root_id": platform.root_id,
            "profile": platform.profile,
            "deployed": deployed,
            # Azure から読めたか。読めなかったときの `deployed` は、最後に読めたときのもの。
            "azure_readable": readable,
            "repository": f"{platform.github.owner}/{platform.github.repository}",
            # 初期設定（GitHub App）が済んでいるか。済むまで、申請と基盤のデプロイは使えない。
            "github_app": services.github.status().state,
            # main が保護されているか。基盤管理者にだけ知らせる。
            "main_protected": services.github.status().protected if principal.admin else None,
            # 基盤のデプロイか削除が動いている間は、その種類。申請は止める。
            "operation": operation(services),
        },
        "demo": services.demo.describe(request) if services.demo else None,
    }
