"""API と、ビルド済みの画面のファイルを返すアプリ。"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, Any

import httpx
from azure.core.exceptions import AzureError
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from alzkit.arm import ArmError
from alzkit.config import TEAM_NAME, Platform
from alzkit.graph import GraphError
from alzportal import ai, data, databricks, i18n
from alzportal import demo as demo_data
from alzportal.addresses import Addresses
from alzportal.agents.conversations import Agents, Forbidden, Limited, NotFound
from alzportal.agents.foundry import Crowded, FoundryError, NoProject
from alzportal.auth import OBJECT_ID, NotSignedIn, Principal, from_sign_in, parse_principal
from alzportal.costs import Costs
from alzportal.demo import Demo
from alzportal.diagram import Diagram
from alzportal.directory import Directory, Subscription
from alzportal.documents import Library
from alzportal.entra_logs import DAYS as ENTRA_LOG_DAYS
from alzportal.entra_logs import EntraLogs
from alzportal.forms import ACCOUNT, KINDS, Invalid
from alzportal.github import (
    CREATED,
    INSTALLED,
    LOST,
    NONE,
    GitHubApp,
    GitHubError,
    SetupError,
    permissions,
)
from alzportal.i18n import t
from alzportal.ledger import Ledger
from alzportal.mail import MailError
from alzportal.notices import Notices, StillRunning
from alzportal.pipeline import DEPLOY, DESTROY, Busy, Pipeline, Run
from alzportal.posture import Posture
from alzportal.prices import Prices, Unsupported
from alzportal.records import RecordsError
from alzportal.requests import INQUIRY, PURCHASE, Refused, Requests
from alzportal.spokes import Spokes
from alzportal.teams import NotAllowed, NotReady, Teams
from alzportal.teams import NotFound as NoTeam

log = logging.getLogger("alzportal")

# 状態を変えるリクエストに必須のヘッダー。ブラウザーは、別のサイトからこのヘッダーを付けて送れない。
REQUEST_MARK = "x-alzportal-request"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# GitHub App を作り始めてから、GitHub から戻ってくるまでの間だけ持たせる、当てられない文字列。
# 戻ってきたリクエストが、この人がこの画面から始めたものであることを確かめる。
SETUP_COOKIE = "alzportal_setup"
SETUP_PATH = "/setup/github"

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


def current_principal(request: Request) -> Principal:
    services: Services = request.app.state.services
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


def create_app(services: Services) -> FastAPI:
    app = FastAPI(title="alzportal", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services
    ledger = services.ledger

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # 返す文言は、画面の送った言語にする（ADR-0048）。
        with i18n.using(i18n.parse(request.headers.get("accept-language"))):
            # 見本の GitHub の画面へのフォームの送信は、本物と同じく、ヘッダーなしで届く。
            from_form = services.demo is not None and request.url.path.startswith(
                demo_data.GITHUB_WEB
            )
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

    @app.exception_handler(ArmError)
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

    @app.exception_handler(httpx.HTTPError)
    @app.exception_handler(AzureError)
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

    @app.exception_handler(GraphError)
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

    @app.exception_handler(NoTeam)
    async def no_team(request: Request, error: NoTeam) -> JSONResponse:
        detail = t("チームか人が見つかりません", "The team or the person was not found")
        return JSONResponse({"detail": detail}, status_code=404)

    @app.exception_handler(NotAllowed)
    async def not_allowed(request: Request, error: NotAllowed) -> JSONResponse:
        detail = t(
            "メンバーを変えられるのは、チームの管理者と基盤管理者だけです",
            "Only team administrators and platform administrators can change members",
        )
        return JSONResponse({"detail": detail}, status_code=403)

    @app.exception_handler(NotReady)
    async def not_ready(request: Request, error: NotReady) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(GitHubError)
    def github_failed(request: Request, error: GitHubError) -> JSONResponse:
        # 何が起きたかは、github.py が記録に書いている。待っても直らないものは、そう知らせる。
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

    @app.exception_handler(RecordsError)
    async def records_failed(request: Request, error: RecordsError) -> JSONResponse:
        log.error("記録の読み書きに失敗: %s", error)
        detail = t(
            "操作の記録を残せなかったので、何もしていません。少し待って、試してください。",
            "Nothing was done because the operation could not be recorded. Wait a moment and "
            "try again.",
        )
        return JSONResponse({"detail": detail}, status_code=502)

    @app.exception_handler(Invalid)
    async def invalid(request: Request, error: Invalid) -> JSONResponse:
        detail = t("直すところがあります。", "Some items need to be fixed.")
        return JSONResponse({"detail": detail, "problems": error.problems}, status_code=422)

    @app.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(NotFound)
    async def not_found(request: Request, error: NotFound) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.exception_handler(Forbidden)
    async def forbidden(request: Request, error: Forbidden) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=403)

    @app.exception_handler(Limited)
    async def limited(request: Request, error: Limited) -> JSONResponse:
        resets = error.window.resets
        body = {"detail": str(error), "resets": resets.isoformat() if resets else None}
        return JSONResponse(body, status_code=429)

    @app.exception_handler(FoundryError)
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

    def operation() -> dict[str, str] | None:
        """いま動いている、基盤のデプロイか削除。"""
        if services.github.status().state != INSTALLED:
            return None
        try:
            run = services.pipeline.current()
        except GitHubError:
            # GitHub に聞けない間も、ほかの画面は見せる。
            return None
        return {"action": run.action, "state": run.state} if run else None

    def start(
        principal: Principal, action: str, confirm: str = "", *, everything: bool = False
    ) -> dict[str, Any]:
        if services.github.status().state != INSTALLED:
            detail = t("先に、初期設定を済ませてください。", "Finish the initial setup first.")
            raise HTTPException(status_code=409, detail=detail)
        try:
            run = services.pipeline.start(principal, action, confirm, everything=everything)
            return asdict(run)
        except Busy as busy:
            raise HTTPException(status_code=409, detail=str(busy)) from None

    def open_for_requests(kind: str) -> None:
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
        if not (kind in platform_kinds or services.directory.deployed()):
            raise Refused(
                t(
                    "基盤がデプロイされていない間は、申請を受け付けられません。",
                    "Requests are not accepted while the platform is not deployed.",
                )
            )
        if operation():
            raise Refused(
                t(
                    "基盤のデプロイか削除が動いている間は、申請を受け付けられません。",
                    "Requests are not accepted while a deploy or destroy of the platform is "
                    "running.",
                )
            )

    def may_request(principal: Principal, kind: str, target: str) -> None:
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

    platform_kinds = {kind.key for kind in KINDS if kind.platform}

    def described(principal: Principal, found: Any) -> dict[str, Any]:
        """申請を、画面に返す形にする。申請した人の ID は返さず、見ている人のものかどうかを返す。"""
        item = asdict(found)
        mine = item.pop("who_id") == principal.object_id
        return {**item, "mine": mine}

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/session")
    def session(principal: Signed, request: Request) -> dict[str, Any]:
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
                "operation": operation(),
            },
            "demo": services.demo.describe(request) if services.demo else None,
        }

    @app.get("/api/subscriptions")
    def subscriptions(principal: Signed) -> list[dict[str, Any]]:
        return [_subscription(item) for item in services.directory.visible_to(principal)]

    def insights_of(principal: Principal, subscription_id: str) -> Subscription:
        """費用と準拠を見せるサブスクリプション。この人が見られるものだけ（FR-PRT-18）。"""
        found = services.directory.find(principal, subscription_id)
        if found is None:
            detail = t("サブスクリプションが見つかりません", "The subscription was not found")
            raise HTTPException(status_code=404, detail=detail)
        # 基盤がない間は、費用と準拠を出さない（FR-PRT-11）。
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
        return found

    @app.get("/api/insights")
    def insights(principal: Signed) -> dict[str, Any]:
        """見られるサブスクリプションごとの要約。費用、スコア、非準拠と推奨事項の件数。"""
        if not services.directory.deployed():
            return {}
        posture = services.posture.summary()
        nothing = {"score": None, "high": 0, "noncompliant": 0, "advisor": 0}
        return {
            item.id: {"cost": services.costs.summary(item), **posture.get(item.id, nothing)}
            for item in services.directory.visible_to(principal)
        }

    @app.get("/api/subscriptions/{subscription_id}/costs")
    def subscription_costs(
        principal: Signed, subscription_id: str, month: str = "", tag: str = ""
    ) -> dict[str, Any]:
        return services.costs.view(insights_of(principal, subscription_id), month, tag)

    @app.get("/api/subscriptions/{subscription_id}/security")
    def subscription_security(principal: Signed, subscription_id: str) -> dict[str, Any]:
        found = insights_of(principal, subscription_id).id
        # スコアの推移は、定期通知の実行が残したもの（Azure は、過去のスコアを返さない）。
        return {**services.posture.security(found), "history": services.notices.history(found)}

    @app.get("/api/subscriptions/{subscription_id}/compliance")
    def subscription_compliance(principal: Signed, subscription_id: str) -> dict[str, Any]:
        return services.posture.compliance(insights_of(principal, subscription_id))

    @app.get("/api/subscriptions/{subscription_id}/advisor")
    def subscription_advisor(principal: Signed, subscription_id: str) -> dict[str, Any]:
        return services.posture.advisor(insights_of(principal, subscription_id).id)

    @app.get("/api/platform/security")
    def platform_security(principal: Admin) -> dict[str, Any]:
        """基盤全体の推奨事項と、基盤全体の適用除外（FR-SEC-08）。基盤管理者だけ。"""
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
        return services.posture.platform_security(services.directory.all())

    @app.get("/api/platform/entra-logs")
    def entra_logs(principal: Admin) -> dict[str, Any]:
        """Entra ID のログが、運用ログのワークスペースに届いているか（FR-MGT-04）。管理者だけ。"""
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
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

    @app.get("/api/notices")
    def notices(principal: Signed) -> dict[str, Any]:
        """お知らせ（FR-PRT-17）。見られるサブスクリプションの、リスクの高い項目。"""
        if not services.directory.deployed():
            return {"checked_at": None, "notices": []}
        return services.notices.for_principal(principal)

    @app.get("/api/platform/notifications")
    def notification_runs(principal: Admin) -> dict[str, Any]:
        """定期通知の設定と、実行の記録。"""
        return {**services.notices.settings(), "runs": services.notices.runs()}

    @app.post("/api/platform/notifications/run")
    def run_notifications(principal: Admin) -> dict[str, str]:
        """定期通知を、いますぐ 1 回実行する。"""
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
        try:
            services.notices.start(principal)
        except StillRunning as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {"status": "started"}

    @app.post("/api/platform/notifications/test-mail")
    def test_mail(principal: Admin, body: dict[str, str]) -> dict[str, str]:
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

    @app.get("/api/costs")
    def allocation(principal: Signed, month: str = "") -> dict[str, Any]:
        """基盤の費用と、その配賦。"""
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
        return services.costs.allocation(principal, month)

    @app.get("/api/ledger/subscriptions")
    def subscription_ledger(principal: Signed) -> list[dict[str, Any]]:
        """サブスクリプションの台帳（FR-PRT-30）。見られるものだけ。基盤管理者には、作成待ちも。"""
        return ledger.subscriptions(principal)

    @app.get("/api/ledger/exemptions")
    def exemption_ledger(principal: Signed) -> dict[str, Any]:
        """適用除外の台帳。見られる払い出しのものと、基盤全体のもの（FR-PRT-32）。"""
        return ledger.exemptions(principal)

    @app.get("/api/ledger/access")
    def access_ledger(principal: Signed) -> dict[str, Any]:
        """権限の台帳（FR-PRT-33）。見られるサブスクリプションの、ロールの割り当て。"""
        return ledger.access(principal)

    @app.get("/api/ledger/dns")
    def dns_ledger(principal: Signed) -> dict[str, Any]:
        """Private DNS ゾーンの台帳（FR-PRT-31）。共有のゾーンと、見られる払い出しのゾーン。"""
        return ledger.dns(principal)

    @app.get("/api/ledger/firewall")
    def firewall_ledger(principal: Signed) -> dict[str, Any]:
        """ファイアウォールのルールの台帳（FR-PRT-34）。共通ルールと、見られる払い出しのルール。"""
        return ledger.firewall(principal)

    @app.get("/api/addresses")
    def addresses(principal: Signed) -> dict[str, Any]:
        """アドレスのプールの使用量と空き、割り当て（FR-PRT-28）。"""
        if not services.directory.deployed():
            raise HTTPException(status_code=409, detail=_not_deployed())
        return services.addresses.view(principal)

    def team_name(name: str) -> str:
        if not re.fullmatch(TEAM_NAME, name):
            raise HTTPException(
                status_code=404, detail=t("チームが見つかりません", "The team was not found")
            )
        return name

    def object_id(value: str) -> str:
        if not OBJECT_ID.fullmatch(value):
            raise HTTPException(
                status_code=422, detail=t("人の指定が正しくありません", "The person is not valid")
            )
        return value

    @app.get("/api/teams")
    def list_teams(principal: Signed) -> list[dict[str, Any]]:
        """見えるチーム。基盤管理者はすべて、ほかの人は管理者かメンバーのもの（FR-PRT-29）。"""
        return [asdict(team) for team in services.teams.visible_to(principal)]

    @app.get("/api/teams/{name}")
    def get_team(principal: Signed, name: str) -> dict[str, Any]:
        return asdict(services.teams.get(principal, team_name(name)))

    @app.get("/api/teams/{name}/ai")
    def team_ai(principal: Signed, name: str) -> list[dict[str, Any]]:
        """このチームが使える AI と、その接続先（FR-VND-12）。"""
        services.teams.get(principal, team_name(name))
        found = ai.places(
            name,
            services.teams.definitions(),
            services.directory.definitions(),
            services.directory.graph,
        )
        return [asdict(place) for place in found]

    @app.get("/api/teams/{name}/data")
    def team_data(principal: Signed, name: str) -> list[dict[str, Any]]:
        """このチームが使えるデータの一式と、そのワークスペース（FR-VND-15）。"""
        services.teams.get(principal, team_name(name))
        found = data.places(
            name,
            services.teams.definitions(),
            services.directory.definitions(),
            services.directory.graph,
        )
        return [asdict(place) for place in found]

    @app.get("/api/teams/{name}/databricks")
    def team_databricks(principal: Signed, name: str) -> list[dict[str, Any]]:
        """このチームが使える Databricks と、その入口（FR-VND-16）。"""
        services.teams.get(principal, team_name(name))
        found = databricks.places(
            name,
            services.teams.definitions(),
            services.directory.definitions(),
            services.directory.graph,
        )
        return [asdict(place) for place in found]

    @app.get("/api/teams/{name}/candidates")
    def team_candidates(principal: Signed, name: str, q: str = "") -> list[dict[str, Any]]:
        """メンバーに足せる人を探す。チームの管理者と基盤管理者だけ。"""
        found = services.teams.candidates(principal, team_name(name), q[:64])
        return [asdict(person) for person in found]

    @app.post("/api/teams/{name}/members")
    def add_team_member(principal: Signed, name: str, body: dict[str, Any]) -> dict[str, Any]:
        """メンバーを足す。申請はいらない（FR-IAM-07）。"""
        person = object_id(str(body.get("id", "")))
        return asdict(services.teams.add(principal, team_name(name), person))

    @app.delete("/api/teams/{name}/members/{person}")
    def remove_team_member(principal: Signed, name: str, person: str) -> dict[str, Any]:
        """メンバーを外す。申請はいらない（FR-IAM-07）。"""
        return asdict(services.teams.remove(principal, team_name(name), object_id(person)))

    @app.get("/api/diagram")
    def diagram(principal: Signed) -> dict[str, Any]:
        """構成図。要素と、その状態と、切り口ごとの並べ方。"""
        return services.diagram.view(principal)

    @app.get("/api/docs")
    def documents(principal: Signed) -> list[dict[str, Any]]:
        return services.library.index()

    @app.get("/api/docs/search")
    def search_documents(principal: Signed, q: str = "") -> list[dict[str, Any]]:
        return services.library.search(q)

    @app.get("/api/docs/{document_id}")
    def document(principal: Signed, document_id: str) -> dict[str, Any]:
        entry = services.library.get(document_id)
        if entry is None:
            detail = t("文書が見つかりません", "The document was not found")
            raise HTTPException(status_code=404, detail=detail)
        return {**entry.summary(), "markdown": entry.body}

    @app.get("/api/agents/usage")
    def agent_usage(principal: Signed) -> dict[str, Any]:
        """エージェントを使える量の、2 つの枠（FR-AGT-13）。"""
        return services.agents.usage(principal)

    @app.get("/api/agents/conversations")
    def agent_conversations(principal: Signed, agent: str) -> list[dict[str, Any]]:
        """自分の相談の一覧。"""
        return services.agents.conversations(principal, agent)

    @app.post("/api/agents/conversations")
    def start_conversation(principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
        """新しい相談を始め、最初の質問に答える。答えが出るまで返さない（長いと数分）。"""
        return services.agents.start(
            principal,
            str(body.get("agent", "")),
            str(body.get("subscription_id") or ""),
            str(body.get("question", "")),
        )

    @app.get("/api/agents/conversations/{conversation_id}")
    def agent_conversation(principal: Signed, conversation_id: str) -> dict[str, Any]:
        return services.agents.conversation(principal, conversation_id)

    @app.post("/api/agents/conversations/{conversation_id}/questions")
    def ask_agent(principal: Signed, conversation_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """相談の続きを聞く。"""
        question = str(body.get("question", ""))
        return services.agents.ask(principal, conversation_id, question)

    @app.post("/api/agents/conversations/{conversation_id}/turns/{number}/feedback")
    def rate_answer(
        principal: Signed, conversation_id: str, number: int, body: dict[str, Any]
    ) -> dict[str, Any]:
        rating = str(body.get("rating", ""))
        return services.agents.feedback(principal, conversation_id, number, rating)

    @app.get("/api/agents/proposals/{proposal_id}")
    def agent_proposal(principal: Signed, proposal_id: str) -> dict[str, Any]:
        """推奨の構成と、払い出しの申請の下書き（FR-AGT-09）。"""
        return services.agents.proposal(principal, proposal_id)

    @app.get("/api/agents/stats")
    def agent_stats(principal: Admin) -> dict[str, Any]:
        """エージェントの利用状況と、モデルの版と廃止の予定（FR-AGT-12）。"""
        return services.agents.stats()

    @app.get("/api/requests/kinds")
    def request_kinds(principal: Signed) -> list[dict[str, Any]]:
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

    def target_of(kind: str, landing_zone: str, team: str) -> str:
        """申請の対象の名前。チームの申請はチーム、ほかは払い出し。"""
        found = next((item for item in KINDS if item.key == kind), None)
        return team if found and found.team else landing_zone

    @app.get("/api/requests/form")
    def request_form(
        principal: Signed, kind: str, landing_zone: str = "", team: str = ""
    ) -> dict[str, Any]:
        """申請のフォーム（スキーマ）と、いまの値。"""
        target = target_of(kind, landing_zone, team)
        open_for_requests(kind)
        may_request(principal, kind, target)
        return services.requests.form(kind, target, principal)

    @app.get("/api/requests")
    def list_requests(principal: Signed) -> list[dict[str, Any]]:
        return [described(principal, item) for item in services.requests.all(principal)]

    @app.post("/api/requests")
    def submit_request(principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
        kind, reason = str(body.get("kind", "")), str(body.get("reason", ""))
        if kind == INQUIRY:
            # 問い合わせは、基盤がなくても受け付ける。
            subject = str(body.get("subject", ""))
            return described(principal, services.requests.ask(principal, subject, reason))
        target = target_of(kind, str(body.get("landing_zone", "")), str(body.get("team", "")))
        open_for_requests(kind)
        may_request(principal, kind, target)
        found = services.requests.submit(principal, kind, target, body.get("value"), reason)
        return described(principal, found)

    @app.get("/api/purchases/skus")
    def purchase_skus(
        principal: Signed, landing_zone: str, resource_type: str, location: str = ""
    ) -> list[str]:
        """この種類（とリージョン）で買える、予約の SKU（予約のカタログから）。"""
        open_for_requests(PURCHASE)
        may_request(principal, PURCHASE, landing_zone)
        try:
            return services.prices.skus(landing_zone, resource_type, location or None)
        except Unsupported as error:
            raise HTTPException(status_code=422, detail=str(error)) from None

    @app.post("/api/purchases/estimate")
    def purchase_estimate(principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
        """出す前の、予約の購入の概算（小売価格から）。"""
        landing_zone = str(body.get("landing_zone", ""))
        open_for_requests(PURCHASE)
        may_request(principal, PURCHASE, landing_zone)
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

    @app.get("/api/requests/{number}")
    def get_request(principal: Signed, number: str) -> dict[str, Any]:
        found = services.requests.get(principal, number)
        if found is None:
            raise HTTPException(status_code=404, detail=_no_request())
        return described(principal, found)

    @app.post("/api/requests/{number}/approve")
    def approve_request(principal: Admin, number: str) -> dict[str, Any]:
        # 承認すると、パイプラインが適用する。払い出しの定義は、基盤がない間は、適用できない。
        found = services.requests.get(principal, number)
        if found is None:
            raise HTTPException(status_code=404, detail=_no_request())
        open_for_requests(found.kind)
        return described(principal, services.requests.approve(principal, number))

    @app.post("/api/requests/{number}/retry")
    def retry_request(principal: Admin, number: str) -> dict[str, Any]:
        """失敗した適用を、やり直す（払い出しのパイプラインの、失敗したジョブ）。"""
        found = services.requests.get(principal, number)
        if found is None:
            raise HTTPException(status_code=404, detail=_no_request())
        open_for_requests(found.kind)
        return described(principal, services.requests.retry(principal, number))

    @app.post("/api/requests/{number}/account")
    def receive_account(principal: Signed, number: str, response: Response) -> dict[str, Any]:
        """承認されたアカウントを作り、はじめのパスワードを返す。この応答だけに載る。"""
        found, upn, password = services.requests.receive(principal, number)
        response.headers["Cache-Control"] = "no-store"
        return {**described(principal, found), "upn": upn, "password": password}

    @app.post("/api/requests/{number}/reject")
    def reject_request(principal: Admin, number: str, body: dict[str, str]) -> dict[str, Any]:
        found = services.requests.reject(principal, number, body.get("note", ""))
        return described(principal, found)

    @app.post("/api/requests/{number}/answer")
    def answer_request(principal: Admin, number: str, body: dict[str, str]) -> dict[str, Any]:
        found = services.requests.answer(principal, number, body.get("note", ""))
        return described(principal, found)

    @app.post("/api/requests/{number}/withdraw")
    def withdraw_request(principal: Signed, number: str) -> dict[str, Any]:
        if services.requests.get(principal, number) is None:
            raise HTTPException(status_code=404, detail=_no_request())
        return described(principal, services.requests.withdraw(principal, number))

    @app.get("/api/setup")
    def setup(principal: Admin) -> dict[str, Any]:
        granted = [
            {"name": name, "access": access, "purpose": purpose}
            for name, (access, purpose) in permissions().items()
        ]
        return {**asdict(services.github.status(fresh=True)), "permissions": granted}

    @app.post("/api/setup/github-app")
    def start_github_app(principal: Admin, response: Response) -> dict[str, Any]:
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

    @app.get(f"{SETUP_PATH}/callback", include_in_schema=False)
    def finish_github_app(
        principal: Admin, request: Request, code: str = "", state: str = ""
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

    @app.get("/api/platform/pipeline")
    def pipeline(principal: Admin) -> dict[str, Any]:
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

    @app.get("/api/platform/deploy/check")
    def deploy_check(principal: Admin) -> dict[str, Any]:
        """デプロイの確認の画面に出す、取り消せないこと。ログの書き出し先のロック（ADR-0042）。"""
        try:
            return {"readable": True, "lock_days": services.requests.lock_days()}
        except GitHubError as error:
            log.warning("基盤の設定を読めませんでした: %s", error)
            return {"readable": False, "lock_days": None}

    @app.post("/api/platform/deploy")
    def deploy(principal: Admin) -> dict[str, Any]:
        return start(principal, DEPLOY)

    @app.get("/api/platform/destroy/check")
    def destroy_check(principal: Admin) -> dict[str, Any]:
        """基盤を消すと一緒に消える、利用者のリソース（払い出しのネットワークのリソースグループに
        置かれたもの）。削除の確認の画面に出す。"""
        try:
            placed = services.spokes.placed()
        except (ArmError, GitHubError) as error:
            # 払い出しの定義は GitHub の main から、リソースは Azure から読む。
            log.warning("払い出しのネットワークのリソースグループを読めませんでした: %s", error)
            return {"readable": False, "placed": []}
        return {"readable": True, "placed": [asdict(item) for item in placed]}

    @app.post("/api/platform/destroy")
    def destroy(principal: Admin, body: dict[str, str | bool]) -> dict[str, Any]:
        # ワークフローも同じ確認をする。ここでは、打ち間違いを、起動する前に返す。
        root_id = services.platform.root_id
        if body.get("confirm") != root_id:
            detail = t(
                "確認の入力が、最上位の管理グループ ID と合っていません。",
                "The confirmation does not match the ID of the top-level management group.",
            )
            raise HTTPException(status_code=400, detail=detail)
        # everything は、ふだんは残すもの（ログの書き出し先、チーム）も消すとき。
        return start(principal, DESTROY, root_id, everything=body.get("everything") is True)

    if services.demo is not None:
        demo = services.demo

        @app.post("/api/demo/state")
        def set_demo_state(body: dict[str, str]) -> dict[str, str]:
            try:
                demo.set_state(body.get("state", ""))
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            return {"state": body["state"]}

        @app.post("/api/demo/checks")
        def set_demo_checks(body: dict[str, bool]) -> dict[str, bool]:
            """これから作る申請の PR の検査を、落とすか（落ちた理由の見本）。

            状態を切り替えると戻る。
            """
            demo.github.checks_fail = bool(body.get("fail"))
            return {"fail": demo.github.checks_fail}

        @app.post("/api/demo/apply")
        def set_demo_apply(body: dict[str, bool]) -> dict[str, bool]:
            """これから承認する申請の適用を、失敗させるか（失敗したときの案内の見本）。

            やり直すと、成功する。状態を切り替えると戻る。
            """
            demo.github.apply_fails = bool(body.get("fail"))
            return {"fail": demo.github.apply_fails}

        @app.post("/api/demo/pipeline")
        def set_demo_pipeline(body: dict[str, bool]) -> dict[str, bool]:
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
        @app.post(f"{demo_data.GITHUB_WEB}/settings/apps/new", include_in_schema=False)
        def demo_create_app(state: str = "") -> RedirectResponse:
            code = demo_data.DemoGitHub.CODE
            return RedirectResponse(f"{SETUP_PATH}/callback?code={code}&state={state}", 303)

        @app.get(f"{demo_data.GITHUB_WEB}/apps/{{slug}}/installations/new", include_in_schema=False)
        def demo_install_app(slug: str) -> RedirectResponse:
            demo.github.installed = True
            return RedirectResponse("/admin?setup_action=install", 303)

        @app.get(
            f"{demo_data.GITHUB_WEB}/{{owner}}/{{repository}}/settings/rules",
            include_in_schema=False,
        )
        def demo_protect_main(owner: str, repository: str) -> RedirectResponse:
            demo.github.protected = True
            return RedirectResponse("/admin", 303)

    @app.get("/api/{rest:path}", include_in_schema=False)
    def unknown_api(rest: str) -> None:
        raise HTTPException(status_code=404, detail=t("見つかりません", "Not found"))

    if services.static_dir is not None:
        _serve_screens(app, services.static_dir)
    return app


def _not_deployed() -> str:
    return t("基盤がデプロイされていません", "The platform is not deployed")


def _no_request() -> str:
    return t("申請が見つかりません", "The request was not found")


def _subscription(item: Subscription) -> dict[str, Any]:
    return {**asdict(item), "can_request": item.can_request}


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
