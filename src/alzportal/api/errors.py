"""例外から、画面に返す応答への対応。詳しい理由は記録に書き、画面には、次にすることを返す。"""

from __future__ import annotations

import logging

import httpx
from azure.core.exceptions import AzureError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from alzkit.arm import ArmError
from alzkit.graph import GraphError
from alzportal import request_states, teams
from alzportal.agents import conversations
from alzportal.agents.foundry import Crowded, FoundryError, NoProject
from alzportal.api.common import Services
from alzportal.forms import Invalid
from alzportal.github import CREATED, LOST, NONE, GitHubError
from alzportal.i18n import t
from alzportal.records import RecordsError

log = logging.getLogger("alzportal")


async def azure_failed(request: Request, error: ArmError) -> JSONResponse:
    # 詳細は利用者に返さない。リソース ID などが入っているため。
    log.error("Azure の読み取りに失敗: %s", error)
    return JSONResponse(
        {
            "detail": t(
                "Azure から読み取れませんでした。少し待って、もう一度試してください。",
                "Could not read from Azure. Wait a moment and try again.",
            )
        },
        status_code=502,
    )


async def unreachable(request: Request, error: Exception) -> JSONResponse:
    # 相手（Azure、Entra ID、記録のテーブル）につながらない、時間切れ、サインインできない。
    # 応答が返らないので、上の ArmError などにはならない。受けないと、素の 500 になる。
    log.error("相手につなげませんでした: %s %r", request.url.path, error)
    return JSONResponse(
        {
            "detail": t(
                "Azure につなげませんでした。少し待って、もう一度試してください。",
                "Could not reach Azure. Wait a moment and try again.",
            )
        },
        status_code=502,
    )


async def graph_failed(request: Request, error: GraphError) -> JSONResponse:
    # 詳細は利用者に返さない。オブジェクト ID などが入っているため。
    log.error("Entra ID の操作に失敗: %s", error)
    return JSONResponse(
        {
            "detail": t(
                "Entra ID を操作できませんでした。少し待って、もう一度試してください。",
                "Could not work with Entra ID. Wait a moment and try again.",
            )
        },
        status_code=502,
    )


async def no_team(request: Request, error: teams.NotFound) -> JSONResponse:
    detail = t("チームか人が見つかりません", "The team or the person was not found")
    return JSONResponse({"detail": detail}, status_code=404)


async def not_allowed(request: Request, error: teams.NotAllowed) -> JSONResponse:
    detail = t(
        "メンバーを変えられるのは、チームの管理者と基盤管理者だけです",
        "Only team administrators and platform administrators can change members",
    )
    return JSONResponse({"detail": detail}, status_code=403)


async def not_ready(request: Request, error: teams.NotReady) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=409)


def github_failed(request: Request, error: GitHubError) -> JSONResponse:
    # 何が起きたかは、github.py が記録に書いている。待っても直らないものは、そう知らせる。
    services: Services = request.app.state.services
    if services.github.status(fresh=True).state in (NONE, CREATED, LOST):
        detail = t(
            "ポータルの GitHub App が、リポジトリにインストールされていません（外されたか、"
            "消されました）。基盤管理者が、「管理」の画面で、初期設定をやり直してください。",
            "The portal's GitHub App is not installed on the repository (it was removed or "
            "deleted). A platform administrator should redo the setup on the Admin page.",
        )
    elif error.status in (401, 403):
        detail = t(
            f"GitHub が、ポータルからの操作を断りました（{error.status}）。"
            "ポータルの GitHub App の権限が、変わったのかもしれません。"
            "基盤管理者が、GitHub で、App の権限を確かめてください。",
            f"GitHub refused the portal's request ({error.status}). "
            "The permissions of the portal's GitHub App may have changed. "
            "A platform administrator should check the App's permissions on GitHub.",
        )
    else:
        detail = t(
            "GitHub を操作できませんでした。少し待って、もう一度試してください。続くときは、"
            "GitHub の状態のページ（githubstatus.com）を確かめてください。",
            "Could not work with GitHub. Wait a moment and try again. If it lasts, check the "
            "GitHub status page (githubstatus.com).",
        )
    return JSONResponse({"detail": detail}, status_code=502)


async def records_failed(request: Request, error: RecordsError) -> JSONResponse:
    log.error("記録の読み書きに失敗: %s", error)
    detail = t(
        "操作の記録を残せなかったので、何もしていません。少し待って、試してください。",
        "Nothing was done because the operation could not be recorded. Wait a moment and "
        "try again.",
    )
    return JSONResponse({"detail": detail}, status_code=502)


async def invalid(request: Request, error: Invalid) -> JSONResponse:
    detail = t("直すところがあります。", "Some items need to be fixed.")
    return JSONResponse({"detail": detail, "problems": error.problems}, status_code=422)


async def refused(request: Request, error: request_states.Refused) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=409)


async def not_found(request: Request, error: conversations.NotFound) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=404)


async def forbidden(request: Request, error: conversations.Forbidden) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=403)


async def limited(request: Request, error: conversations.Limited) -> JSONResponse:
    resets = error.window.resets
    body = {"detail": str(error), "resets": resets.isoformat() if resets else None}
    return JSONResponse(body, status_code=429)


async def foundry_failed(request: Request, error: FoundryError) -> JSONResponse:
    # 何が起きたかは、foundry.py が記録に書いている。
    if isinstance(error, Crowded):
        detail = t(
            "いま混み合っています。1 分ほど待って、もう一度聞いてください。",
            "The agent is busy. Wait about a minute and ask again.",
        )
        status = 503
    elif isinstance(error, NoProject):
        detail = t(
            "このサブスクリプションのエージェントの置き場所が、まだできていません。"
            "払い出しのパイプラインが作ります。サブスクリプションを選ばずに聞くこともできます。",
            "The place for agents in this subscription is not ready yet. The vending "
            "pipeline creates it. You can also ask without choosing a subscription.",
        )
        status = 409
    else:
        detail = t(
            "エージェントから答えをもらえませんでした。少し待って、もう一度聞いてください。",
            "No answer came from the agent. Wait a moment and ask again.",
        )
        status = 502
    return JSONResponse({"detail": detail}, status_code=status)


def install(app: FastAPI) -> None:
    for kind, handler in {
        ArmError: azure_failed,
        httpx.HTTPError: unreachable,
        AzureError: unreachable,
        GraphError: graph_failed,
        teams.NotFound: no_team,
        teams.NotAllowed: not_allowed,
        teams.NotReady: not_ready,
        GitHubError: github_failed,
        RecordsError: records_failed,
        Invalid: invalid,
        request_states.Refused: refused,
        conversations.NotFound: not_found,
        conversations.Forbidden: forbidden,
        conversations.Limited: limited,
        FoundryError: foundry_failed,
    }.items():
        app.add_exception_handler(kind, handler)
