"""API と、ビルド済みの画面のファイルを返すアプリ。API の中身は `alzportal/api/` にある。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from alzportal import i18n
from alzportal.api import (
    agents,
    demo,
    documents,
    errors,
    insights,
    ledger,
    notices,
    platform,
    requests,
    session,
    teams,
)
from alzportal.api.common import Services
from alzportal.demo_github import GITHUB_WEB
from alzportal.i18n import t

# 状態を変えるリクエストに必須のヘッダー。ブラウザーは、別のサイトからこのヘッダーを付けて送れない。
REQUEST_MARK = "x-alzportal-request"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

SECURITY_HEADERS = {
    # 画面のファイルは自分のものだけを読む。図（Mermaid）と React が、要素に直接スタイルを書く。
    # フォームの送り先は、自分と GitHub だけ（初期設定で、GitHub App の設定を GitHub へ送る）。
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://github.com"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def create_app(services: Services) -> FastAPI:
    app = FastAPI(title="alzportal", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # 返す文言は、画面の送った言語にする（ADR-0048）。
        with i18n.using(i18n.parse(request.headers.get("accept-language"))):
            # 見本の GitHub の画面へのフォームの送信は、本物と同じく、ヘッダーなしで届く。
            from_form = services.demo is not None and request.url.path.startswith(GITHUB_WEB)
            if (
                request.method not in SAFE_METHODS
                and REQUEST_MARK not in request.headers
                and not from_form
            ):
                return JSONResponse(
                    {
                        "detail": t(
                            "このリクエストは受け付けられません", "This request is not accepted"
                        )
                    },
                    status_code=403,
                )
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("Vary", "Accept-Language")
        return response

    errors.install(app)
    parts = [session, insights, notices, ledger, teams, documents, agents, requests, platform]
    for part in [*parts, *([demo] if services.demo is not None else [])]:
        app.include_router(part.router)

    @app.get("/api/{rest:path}", include_in_schema=False)
    def unknown_api(rest: str) -> None:
        raise HTTPException(status_code=404, detail=t("見つかりません", "Not found"))

    if services.static_dir is not None:
        _serve_screens(app, services.static_dir)
    return app


def _serve_screens(app: FastAPI, static_dir: Path) -> None:
    """ビルド済みの画面を返す。画面の中の URL（/docs/… など）は、すべて同じ index.html を返す。

    ファイルがあれば、そのファイルを返す（録画の /media/… など）。
    """
    index = static_dir / "index.html"
    app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def screen(path: str) -> FileResponse:
        candidate = (static_dir / path).resolve()
        if path and candidate.is_relative_to(static_dir.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        # 画面の本体は、覚えさせない。新しい版を配ったら、次の表示から新しいファイルを読ませる。
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
