"""基盤管理者の操作。GitHub App の初期設定と、基盤のデプロイ、削除。"""

from __future__ import annotations

import logging
import secrets
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from alzkit.arm import ArmError
from alzportal.api.common import Admin, Served, Services
from alzportal.auth import Principal
from alzportal.github import INSTALLED, LOST, NONE, GitHubError, SetupError, permissions
from alzportal.i18n import t
from alzportal.pipeline import DEPLOY, DESTROY, Busy, Run

log = logging.getLogger("alzportal")
# GitHub App を作り始めてから、GitHub から戻ってくるまでの間だけ持たせる、当てられない文字列。
# 戻ってきたリクエストが、この人がこの画面から始めたものであることを確かめる。
SETUP_COOKIE = "alzportal_setup"
SETUP_PATH = "/setup/github"

router = APIRouter()


@router.get("/api/setup")
def setup(services: Served, principal: Admin) -> dict[str, Any]:
    granted = [
        {"name": name, "access": access, "purpose": purpose}
        for name, (access, purpose) in permissions().items()
    ]
    return {**asdict(services.github.status(fresh=True)), "permissions": granted}


@router.post("/api/setup/github-app")
def start_github_app(services: Served, principal: Admin, response: Response) -> dict[str, Any]:
    # 使える App があるのに作ると、鍵が新しい App のものに置き換わり、前の App が宙に浮く。
    if services.github.status(fresh=True).state not in (NONE, LOST):
        detail = t(
            "GitHub App は、すでにあるか、いまは確かめられません。読み込み直してください。",
            "The GitHub App already exists, or cannot be checked now. Reload the page.",
        )
        raise HTTPException(status_code=409, detail=detail)
    state = secrets.token_urlsafe(32)
    response.set_cookie(
        SETUP_COOKIE,
        state,
        # GitHub が決めている、作成を終えるまでの制限時間（1 時間）と同じ。
        max_age=3600,
        path=SETUP_PATH,
        httponly=True,
        # GitHub から戻ってくるとき（別のサイトからの画面の移動）にも、送られる。
        samesite="lax",
        secure=services.demo is None,
    )
    return services.github.registration(state)


@router.get(f"{SETUP_PATH}/callback", include_in_schema=False)
def finish_github_app(
    services: Served, principal: Admin, request: Request, code: str = "", state: str = ""
) -> RedirectResponse:
    """GitHub が、App を作った基盤管理者を戻してくる場所。結果は、管理の画面に出す。"""
    expected = request.cookies.get(SETUP_COOKIE, "")
    failed = ""
    if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
        failed = "state"
    else:
        try:
            services.github.complete(code)
        except SetupError as error:
            failed = error.reason
    response = RedirectResponse(f"/admin?setup={failed or 'created'}", status_code=303)
    response.delete_cookie(SETUP_COOKIE, path=SETUP_PATH)
    return response


def start(
    services: Services,
    principal: Principal,
    action: str,
    confirm: str = "",
    *,
    everything: bool = False,
) -> dict[str, Any]:
    if services.github.status().state != INSTALLED:
        detail = t("先に、初期設定を済ませてください。", "Finish the initial setup first.")
        raise HTTPException(status_code=409, detail=detail)
    try:
        run = services.pipeline.start(principal, action, confirm, everything=everything)
        return asdict(run)
    except Busy as busy:
        raise HTTPException(status_code=409, detail=str(busy)) from None


@router.get("/api/platform/pipeline")
def pipeline(services: Served, principal: Admin) -> dict[str, Any]:
    """基盤のパイプラインの履歴と、いまの（なければ最後の）デプロイか削除の進み具合。"""
    if services.github.status().state != INSTALLED:
        return {"runs": [], "shown": None, "broken": None}

    def detailed(run: Run) -> dict[str, Any]:
        return {
            **asdict(run),
            "steps": [asdict(step) for step in services.pipeline.steps(run)],
            "failures": [asdict(failure) for failure in services.pipeline.failures(run)],
        }

    shown = services.pipeline.shown()
    ahead = services.pipeline.ahead(shown) if shown else None
    recovered = services.pipeline.recovered(shown) if shown else None
    broken = services.pipeline.broken()
    return {
        "runs": [asdict(run) for run in services.pipeline.runs()],
        "shown": {
            **detailed(shown),
            # 順番を待っているときは、先に動いている実行と、その進み具合。
            "ahead": {
                **asdict(ahead),
                "steps": [asdict(step) for step in services.pipeline.steps(ahead)],
            }
            if ahead
            else None,
            # 失敗したデプロイの後で、残りを適用して成功した「変更の反映」か「毎日の実行」。
            "recovered": asdict(recovered) if recovered else None,
        }
        if shown
        else None,
        # いちばん新しい「変更の反映」か「毎日の実行」が失敗していれば、どこで、なぜか。
        "broken": detailed(broken) if broken else None,
    }


@router.get("/api/platform/deploy/check")
def deploy_check(services: Served, principal: Admin) -> dict[str, Any]:
    """デプロイの確認の画面に出す、取り消せないこと。ログの書き出し先のロック（ADR-0042）。"""
    try:
        return {"readable": True, "lock_days": services.requests.lock_days()}
    except GitHubError as error:
        log.warning("基盤の設定を読めませんでした: %s", error)
        return {"readable": False, "lock_days": None}


@router.post("/api/platform/deploy")
def deploy(services: Served, principal: Admin) -> dict[str, Any]:
    return start(services, principal, DEPLOY)


@router.get("/api/platform/destroy/check")
def destroy_check(services: Served, principal: Admin) -> dict[str, Any]:
    """基盤を消すと一緒に消える、利用者のリソース（払い出しのネットワークのリソースグループに
    置かれたもの）。削除の確認の画面に出す。"""
    try:
        placed = services.spokes.placed()
    except (ArmError, GitHubError) as error:
        # 払い出しの定義は GitHub の main から、リソースは Azure から読む。
        log.warning("払い出しのネットワークのリソースグループを読めませんでした: %s", error)
        return {"readable": False, "placed": []}
    return {"readable": True, "placed": [asdict(item) for item in placed]}


@router.post("/api/platform/destroy")
def destroy(services: Served, principal: Admin, body: dict[str, str | bool]) -> dict[str, Any]:
    # ワークフローも同じ確認をする。ここでは、打ち間違いを、起動する前に返す。
    root_id = services.platform.root_id
    if body.get("confirm") != root_id:
        detail = t(
            "確認の入力が、最上位の管理グループ ID と合っていません。",
            "The confirmation does not match the ID of the top-level management group.",
        )
        raise HTTPException(status_code=400, detail=detail)
    # everything は、ふだんは残すもの（ログの書き出し先、チーム）も消すとき。
    return start(services, principal, DESTROY, root_id, everything=body.get("everything") is True)
