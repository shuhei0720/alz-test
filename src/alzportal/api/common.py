"""API の共通の部品。ポータルの部品の束と、サインインした人の判定、基盤の状態の確認。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from alzkit.config import Platform
from alzportal.addresses import Addresses
from alzportal.agents.conversations import Agents
from alzportal.auth import NotSignedIn, Principal, from_sign_in, parse_principal
from alzportal.costs import Costs
from alzportal.demo import Demo
from alzportal.diagram import Diagram
from alzportal.directory import Directory
from alzportal.documents import Library
from alzportal.entra_logs import EntraLogs
from alzportal.github import INSTALLED, GitHubApp, GitHubError
from alzportal.i18n import t
from alzportal.ledger import Ledger
from alzportal.notices import Notices
from alzportal.pipeline import Pipeline
from alzportal.posture import Posture
from alzportal.prices import Prices
from alzportal.requests import Requests
from alzportal.spokes import Spokes
from alzportal.teams import Teams


@dataclass(frozen=True)
class Services:
    platform: Platform
    directory: Directory
    library: Library
    github: GitHubApp
    pipeline: Pipeline
    requests: Requests
    diagram: Diagram
    costs: Costs
    posture: Posture
    addresses: Addresses
    notices: Notices
    agents: Agents
    prices: Prices
    entra_logs: EntraLogs
    teams: Teams
    ledger: Ledger
    spokes: Spokes
    static_dir: Path | None = None
    """ビルド済みの画面のファイル。なければ、API だけを返す。"""
    principal_header: Callable[[Request], str | None] = lambda request: from_sign_in(
        request.scope, request.headers
    )
    """サインインした人の情報の取り出し方。見本のデータでの起動と、手元での起動が差し替える。"""
    demo: Demo | None = None
    """見本のデータで動いているときだけある。役と、基盤の状態を切り替える。"""


def current_services(request: Request) -> Services:
    return request.app.state.services


Served = Annotated[Services, Depends(current_services)]


def current_principal(request: Request, services: Served) -> Principal:
    try:
        return parse_principal(services.principal_header(request))
    except NotSignedIn as error:
        raise HTTPException(status_code=401, detail=str(error)) from error


Signed = Annotated[Principal, Depends(current_principal)]


def current_admin(principal: Signed) -> Principal:
    if not principal.admin:
        detail = t("基盤管理者だけが使えます", "Only platform administrators can use this")
        raise HTTPException(status_code=403, detail=detail)
    return principal


Admin = Annotated[Principal, Depends(current_admin)]


def need_platform(services: Services) -> None:
    """基盤がない間は、断る（FR-PRT-11）。"""
    if not services.directory.deployed():
        detail = t("基盤がデプロイされていません", "The platform is not deployed")
        raise HTTPException(status_code=409, detail=detail)


def operation(services: Services) -> dict[str, str] | None:
    """いま動いている、基盤のデプロイか削除。"""
    if services.github.status().state != INSTALLED:
        return None
    try:
        run = services.pipeline.current()
    except GitHubError:
        # GitHub に聞けない間も、ほかの画面は見せる。
        return None
    return {"action": run.action, "state": run.state} if run else None
