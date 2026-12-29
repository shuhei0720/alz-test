"""見本のデータで動いているときだけの操作。場面の切り替えと、GitHub の画面の代わり。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from alzportal.api.common import Served
from alzportal.api.platform import SETUP_PATH
from alzportal.demo import Demo
from alzportal.demo_github import GITHUB_WEB, DemoGitHub

router = APIRouter()


def current_demo(services: Served) -> Demo:
    # この操作は、見本のデータで動いているときだけ、アプリに足す（app.py）。
    assert services.demo is not None
    return services.demo


Shown = Annotated[Demo, Depends(current_demo)]


@router.post("/api/demo/state")
def set_demo_state(demo: Shown, body: dict[str, str]) -> dict[str, str]:
    try:
        demo.set_state(body.get("state", ""))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"state": body["state"]}


@router.post("/api/demo/checks")
def set_demo_checks(demo: Shown, body: dict[str, bool]) -> dict[str, bool]:
    """これから作る申請の PR の検査を、落とすか（落ちた理由の見本）。

    状態を切り替えると戻る。
    """
    demo.github.checks_fail = bool(body.get("fail"))
    return {"fail": demo.github.checks_fail}


@router.post("/api/demo/apply")
def set_demo_apply(demo: Shown, body: dict[str, bool]) -> dict[str, bool]:
    """これから承認する申請の適用を、失敗させるか（失敗したときの案内の見本）。

    やり直すと、成功する。状態を切り替えると戻る。
    """
    demo.github.apply_fails = bool(body.get("fail"))
    return {"fail": demo.github.apply_fails}


@router.post("/api/demo/pipeline")
def set_demo_pipeline(services: Served, demo: Shown, body: dict[str, bool]) -> dict[str, bool]:
    """基盤のパイプラインが止まる場面の見本。状態を切り替えると戻る。

    `fail` は、これから起動するデプロイを、途中で失敗させる。`busy` は、main へのマージで
    始まった実行が、いま動いていることにする（次のデプロイは、順番を待つ）。`broken` は、
    main へのマージで始まった実行が、途中で失敗して終わっていることにする。
    """
    demo.github.deploy_fails = bool(body.get("fail"))
    if body.get("busy"):
        demo.github.busy()
        services.pipeline.forget()
    if body.get("broken"):
        demo.github.busy(failed=True)
        services.pipeline.forget()
    return {"fail": demo.github.deploy_fails}


# GitHub の画面の代わり。本物では、基盤管理者が GitHub の画面で確かめてから、戻ってくる。
@router.post(f"{GITHUB_WEB}/settings/apps/new", include_in_schema=False)
def demo_create_app(state: str = "") -> RedirectResponse:
    code = DemoGitHub.CODE
    return RedirectResponse(f"{SETUP_PATH}/callback?code={code}&state={state}", 303)


@router.get(f"{GITHUB_WEB}/apps/{{slug}}/installations/new", include_in_schema=False)
def demo_install_app(demo: Shown, slug: str) -> RedirectResponse:
    demo.github.installed = True
    return RedirectResponse("/admin?setup_action=install", 303)


@router.get(
    f"{GITHUB_WEB}/{{owner}}/{{repository}}/settings/rules",
    include_in_schema=False,
)
def demo_protect_main(demo: Shown, owner: str, repository: str) -> RedirectResponse:
    demo.github.protected = True
    return RedirectResponse("/admin", 303)
