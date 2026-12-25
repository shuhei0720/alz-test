"""初期設定のテストで使う、偽の世界（Azure、Entra ID、GitHub）。

作業（alzsetup.session）は本物を動かし、つなぐ先だけを差し替える。GitHub には、紹介ページの画面と
作業の両方がつながる。画面のテスト（tests/e2e/test_setup.py）と、録画（tests/e2e/record.py）では、
ブラウザーの通信も、ここが答える（`browser`）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

import httpx
from azure.core.credentials import AccessToken
from azure.identity import AuthenticationRequiredError
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from alzkit.arm import ArmWriter
from alzkit.config import GitHubRepository, Platform
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzkit.seed import CREATE, BillingRoleRefused, Change, Result
from alzportal import github
from alzsetup.channel import FILE, Channel
from alzsetup.repository import Hub
from alzsetup.session import Services, Session, serve
from alzsetup.signin import ANY_TENANT, SignIn

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

    from tests.git_world import Git

SITE = Path(__file__).resolve().parents[1] / "portal" / "dist"
"""ビルドした紹介ページと、初期設定の画面。"""
TENANT = "11111111-2222-4333-8444-555555555555"
OTHER_TENANT = "66666666-7777-4888-8999-000000000000"
PERSON = {
    "id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
    "displayName": "見本 管理者",
    "userPrincipalName": "admin@contoso.onmicrosoft.com",
}
PERSONAL = {
    "id": PERSON["id"],
    "displayName": "見本 個人",
    "userPrincipalName": "someone_outlook.example#EXT#@contoso.onmicrosoft.com",
    "mail": None,
    "otherMails": ["someone@outlook.example"],
}
"""個人の Microsoft アカウントで作ったテナントの、最初の人。"""
PERSONAL_TENANT = "99999999-8888-4777-8666-555555555555"
"""個人の Microsoft アカウントが、テナントを決めずにサインインしたときに入る所。"""
PERSONAL_CASES = ("personal", "lost")
REPOSITORY = GitHubRepository(
    owner="contoso-sample", owner_id=4242, repository="alz-platform", repository_id=987654
)
"""ひな形から作った、新しいリポジトリ。"""
SUBSCRIPTIONS = {
    f"{digit * 8}-0000-4000-8000-000000000000": name
    for digit, name in (
        ("1", "contoso-management"),
        ("2", "contoso-connectivity"),
        ("3", "contoso-security"),
        ("4", "contoso-portal"),
        ("5", "contoso-sales"),
    )
}
REGIONS = (
    ("japaneast", "Japan East", "japanwest"),
    ("japanwest", "Japan West", "japaneast"),
    ("southeastasia", "Southeast Asia", "eastasia"),
    ("eastasia", "East Asia", "southeastasia"),
)
BILLING = "/providers/Microsoft.Billing/billingAccounts/sample"
SECTION = f"{BILLING}/billingProfiles/sample/invoiceSections/sample"
OWNER_ROLE = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
SEEDED = (
    "リソースグループ rg-alz-control-jpe",
    "state 用のストレージアカウント",
    "CI 用の ID id-alz-cicd-plan",
    "CI 用の ID id-alz-cicd-bootstrap",
    "最上位の管理グループ alz",
    "ポータル用のストレージアカウント",
    "キーコンテナー",
    "Container Apps の環境",
    "ポータルのサインイン用のアプリ登録",
    "エージェントの置き場所",
)
DEVICE_URL = "https://login.microsoft.com/device"


def pem() -> str:
    """GitHub が渡すのと同じ形（PKCS#1）の、RSA の秘密鍵。"""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        Encoding.PEM, PrivateFormat.TraditionalOpenSSL, NoEncryption()
    ).decode()


class World:
    def __init__(self, repo: RepoPaths, *, pace: float = 0, case: str = "") -> None:
        """`pace` は進む速さ（1 なら、全部で 30 秒ほど）。`case` は、特別な場面。

        - installed: テナントに、もう基盤がある
        - in_use: 最上位の管理グループにする ID（alz）の管理グループが、もうあって、中身がある
        - protected: リポジトリの `main` が、保護されている
        - refused: 選んだ請求先で、ロールを割り当てられない
        - tenants: アカウントで、2 つのテナントに入れる
        - personal: 個人の Microsoft アカウント。テナントに向けて、もう一度サインインが要る
        - lost: 個人の Microsoft アカウントで、入れるテナントの一覧も読めない
        """
        self.repo, self.pace, self.case = repo, pace, case
        self.signed_in = threading.Event()
        """本人が、Microsoft の画面にコードを入れた。"""
        self.signed_in_again = threading.Event()
        """本人が、テナントに向けた 2 回目のコードを入れた。"""
        self.installed = self.merged = False
        self.app = ""
        """ブラウザーで最後に作った GitHub App の名前。"""
        self.rulesets: list[dict[str, Any]] = []
        """リポジトリのルール。使い捨ての App（alz-protect-…）だけが、変えられる。"""
        self.git: Git | None = None
        """リポジトリの中身。使い捨ての App（alz-update-…）だけが、書ける。ひな形の直しを
        取り込む画面のテストが入れる。"""
        self.committed: dict[str, Any] | None = None
        self.files: dict[str, bytes] = {}
        """ブランチごとの、やり取りのファイル。ブランチがあれば、鍵がある。"""
        self.runs: list[dict[str, Any]] = []
        """ワークフロー「Setup」の実行。新しい順。"""
        self.pem = pem()
        self.site = self.back = ""
        """紹介ページの URL（画面のテストが入れる）と、App を入れた後に戻る画面。"""
        self._pipelines = 0.0

    # --- 作業 ---------------------------------------------------------------

    def services(self) -> Services:
        ok = httpx.MockTransport(lambda _: httpx.Response(200, json={}))
        return Services(
            paths=self.repo,
            hub=Hub(REPOSITORY, transport=httpx.MockTransport(self.github), sleep=self.wait),
            sign_in=SignIn(
                credential=lambda **options: FakeCredential(self, **options),
                transport=httpx.MockTransport(self.azure),
            ),
            run_url=f"https://github.com/{REPOSITORY.owner}/{REPOSITORY.repository}/actions/runs/1",
            azure=httpx.MockTransport(self.azure),
            vault=ok,
            portal=ok,
            seeding=self.seeding,
            sleep=self.wait,
        )

    def channel(self, page_key: str) -> Channel:
        url = f"{github.API_URL}/repos/{REPOSITORY.owner}/{REPOSITORY.repository}"
        return Channel(github.client(url, httpx.MockTransport(self.github)), page_key)

    def work(self, page_key: str) -> None:
        """ワークフロー「Setup」を、裏で動かす。"""
        run: dict[str, Any] = {
            "id": len(self.runs) + 1,
            "status": "in_progress",
            "conclusion": None,
            "html_url": self.services().run_url,
        }
        self.runs.insert(0, run)
        if self.case == "queued":
            # GitHub Actions が混んでいて、実行が始まらない。
            run["status"] = "queued"
            return

        def sleep(seconds: float) -> None:
            if run["status"] == "stopping":
                raise KeyboardInterrupt
            self.wait(seconds)

        def body() -> None:
            conclusion = "failure"
            try:
                if serve(self.channel(page_key), Session(self.services()), sleep=sleep):
                    conclusion = "success"
            except KeyboardInterrupt:
                conclusion = "cancelled"
            run.update(status="completed", conclusion=conclusion)

        threading.Thread(target=body, daemon=True).start()

    def stop(self) -> None:
        """いちばん新しい実行を取り消す。実行は、後始末をしてから終わる。"""
        self.runs[0]["status"] = "stopping"

    def wait(self, seconds: float) -> None:
        """待つ時間を縮める。"""
        time.sleep(min(seconds, 1.0) * self.pace or 0.01)

    def seeding(
        self,
        platform: Platform,
        _: ArmWriter,
        __: GraphClient,
        *,
        report: Callable[[Change], None],
        billing_scope: str | None = None,
        **___: Any,
    ) -> Result:
        """種まき。何も作らずに、作ったことにする。"""
        if billing_scope and self.case == "refused":
            raise BillingRoleRefused("403")
        for title in SEEDED:
            report(Change(CREATE, title, ""))
            self.wait(0.5)
        return Result(
            client_ids={"plan": "99999999-0000-4000-8000-000000000001"},
            portal_client_id="99999999-0000-4000-8000-000000000002",
            portal_hostname=f"ca-{platform.root_id}-portal.sample.example.com",
        )

    # --- Azure と Entra ID --------------------------------------------------

    def azure(self, request: httpx.Request) -> httpx.Response:
        """読むものだけを持つ。書き込みは、受け取るだけ。"""
        path = request.url.path
        if request.url.host == "graph.microsoft.com":
            if path.endswith("/me"):
                return httpx.Response(200, json=PERSONAL if self.case in PERSONAL_CASES else PERSON)
            domain = {"name": "contoso.onmicrosoft.com", "isDefault": True, "capabilities": "Email"}
            return _list([{"verifiedDomains": [domain]}])
        if request.method in ("PUT", "DELETE"):
            return httpx.Response(200, json={})
        if path == "/tenants":
            found = {TENANT: "Contoso", OTHER_TENANT: "Fabrikam"}
            count = {"tenants": 2, "lost": 0}.get(self.case, 1)
            return _list(
                [
                    {"tenantId": key, "displayName": name}
                    for key, name in list(found.items())[:count]
                ]
            )
        if path.endswith("/managementGroups/alz/descendants") and self.case == "in_use":
            kind, properties = (
                "Microsoft.Management/managementGroups",
                {"displayName": "Production"},
            )
            return _list([{"name": "Producrion", "type": kind, "properties": properties}])
        if path.endswith("/Microsoft.ResourceGraph/resources"):
            return httpx.Response(200, json={"data": self._groups()})
        if path == "/subscriptions":
            return _list(
                [
                    {"subscriptionId": key, "displayName": name, "state": "Enabled"}
                    for key, name in SUBSCRIPTIONS.items()
                ]
            )
        if path.endswith("/locations"):
            return _list(
                [
                    {
                        "name": name,
                        "displayName": title,
                        "metadata": {"regionType": "Physical", "pairedRegion": [{"name": paired}]},
                        "availabilityZoneMappings": [{"logicalZone": "1"}],
                    }
                    for name, title, paired in REGIONS
                ]
            )
        if path.endswith("/billingAccounts"):
            properties = {"agreementType": "MicrosoftCustomerAgreement", "displayName": "Contoso"}
            return _list([{"id": BILLING, "properties": properties}])
        if path.endswith("/listInvoiceSectionsWithCreateSubscriptionPermission"):
            return _list(
                [
                    {
                        "invoiceSectionId": SECTION,
                        "billingProfileDisplayName": "Contoso",
                        "invoiceSectionDisplayName": "IT",
                    }
                ]
            )
        if path.endswith("/roleAssignments"):
            role = f"/providers/Microsoft.Authorization/roleDefinitions/{OWNER_ROLE}"
            properties = {"roleDefinitionId": role, "principalId": PERSON["id"], "scope": "/"}
            return _list([{"id": f"{path}/sample", "properties": properties}])
        return httpx.Response(200, json={})

    def _groups(self) -> list[dict[str, Any]]:
        """常設部分のリソースグループの検索の答え。"""
        return [{"name": "rg-alz-control-jpe"}] if self.case == "installed" else []

    # --- GitHub の API ------------------------------------------------------

    def github(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/app-manifests/"):
            app = {"id": 1, "slug": self.app or "alz-portal-sample", "pem": self.pem}
            return httpx.Response(201, json=app)
        if path == "/app/installations":
            return httpx.Response(200, json=[{"id": 1}] if self.installed else [])
        if path == "/app/installations/1" and request.method == "DELETE":
            self.installed = False
            return httpx.Response(204)
        if path == f"/users/{REPOSITORY.owner}":
            return httpx.Response(200, json={"type": "Organization"})
        if path.endswith("/access_tokens"):
            expires = datetime.now(UTC) + timedelta(hours=1)
            return httpx.Response(201, json={"token": "sample", "expires_at": expires.isoformat()})
        if path == "/installation/repositories":
            name = f"{REPOSITORY.owner}/{REPOSITORY.repository}"
            item = {"id": REPOSITORY.repository_id, "full_name": name}
            return httpx.Response(200, json={"repositories": [item]})
        if self.git:
            writable = self.installed and self.app.startswith("alz-update-")
            if (answer := self.git.answer(request, writable=writable)) is not None:
                return answer
        rest = path.removeprefix(f"/repos/{REPOSITORY.owner}/{REPOSITORY.repository}")
        body = json.loads(request.content) if request.content else {}
        if rest == f"/contents/{FILE}":
            return self._file(request, body)
        if rest == "/contents/.github/rulesets/main.json":
            return httpx.Response(
                200, content=(self.repo.root / ".github/rulesets/main.json").read_bytes()
            )
        if rest.startswith("/rulesets"):
            return self._rules(request.method, rest, body)
        if rest == "/contents/config/seed.yaml" and self.committed:
            written = {item["path"]: item.get("content") for item in self.committed["tree"]}
            return httpx.Response(200, text=str(written["config/seed.yaml"]))
        if rest.startswith("/actions/workflows/setup.yaml/"):
            if request.method == "GET":
                return httpx.Response(200, json={"workflow_runs": self.runs})
            self.work(body["inputs"]["key"])
            return httpx.Response(204)
        if rest.startswith("/actions/runs/") and rest.endswith("/cancel"):
            self.stop()
            return httpx.Response(202, json={})
        return self._git(request.method, rest, body)

    def _rules(self, method: str, rest: str, body: dict[str, Any]) -> httpx.Response:
        """リポジトリのルール。GitHub と同じく、同じ名前では 2 つ作れない。"""
        if not self.installed or not self.app.startswith("alz-protect-"):
            message = "Resource not accessible by integration"
            return httpx.Response(403, json={"message": message})
        if method == "GET":
            return httpx.Response(200, json=self.rulesets)
        if method == "PUT":
            self.rulesets = [
                {**body, "id": item["id"]} if rest == f"/rulesets/{item['id']}" else item
                for item in self.rulesets
            ]
            return httpx.Response(200, json=body)
        if any(item["name"] == body["name"] for item in self.rulesets):
            return httpx.Response(422, json={"message": "Name must be unique"})
        self.rulesets.append({**body, "id": len(self.rulesets) + 1})
        return httpx.Response(201, json=body)

    def _file(self, request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        """やり取りのファイル。GitHub と同じく、ブランチがなければ 404、番号が違えば 409。"""
        branch = body.get("branch") or request.url.params["ref"]
        if branch not in self.files:
            return httpx.Response(404, json={"message": "Not Found"})
        now = self.files[branch]
        sha = hashlib.sha256(now).hexdigest() if now else ""
        if request.method == "PUT":
            if body.get("sha", "") != sha:
                return httpx.Response(409, json={"message": "sha does not match"})
            self.files[branch] = made = base64.b64decode(body["content"])
            return httpx.Response(200, json={"content": {"sha": hashlib.sha256(made).hexdigest()}})
        if not now:
            return httpx.Response(404, json={"message": "Not Found"})
        etag = f'"{sha}"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"etag": etag})
        if "raw" in request.headers["accept"]:
            return httpx.Response(200, content=now, headers={"etag": etag})
        return httpx.Response(200, json={"sha": sha})

    def _git(self, method: str, rest: str, body: dict[str, Any]) -> httpx.Response:
        if rest == "/installation":
            return httpx.Response(200, json={"id": 1})
        if rest == "/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "a" * 40}})
        if rest.startswith("/git/commits/"):
            return httpx.Response(200, json={"tree": {"sha": "b" * 40}})
        if rest == "/git/trees":
            self.committed = body
            return httpx.Response(201, json={"sha": "c" * 40})
        if rest == "/git/commits":
            return httpx.Response(201, json={"sha": "d" * 40})
        if rest == "/git/refs":
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in self.files:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.files[branch] = b""
            return httpx.Response(201, json={})
        if rest == "/git/refs/heads/main":
            if self.case == "protected":
                return httpx.Response(409, json={"message": "Repository rule violations found"})
            self._pipelines = time.monotonic()
            return httpx.Response(200, json={})
        if rest.startswith("/git/refs/heads/"):
            branch = rest.removeprefix("/git/refs/heads/")
            if method == "DELETE":
                self.files.pop(branch, None)
                return httpx.Response(204)
            self.files[branch] = b""
            return httpx.Response(200, json={})
        if rest == "/pulls":
            pull = {"merged_at": "2026-12-24T00:00:00Z", "merge_commit_sha": "d" * 40}
            return httpx.Response(200, json=[pull] if self.merged else [])
        if rest == "/actions/runs":
            return httpx.Response(200, json={"workflow_runs": self._pipeline_runs()})
        return httpx.Response(404, json={"message": "Not Found"})

    def _pipeline_runs(self) -> list[dict[str, Any]]:
        """設定のコミットで動く 2 本のパイプライン。時間をずらして終わる。"""
        passed = time.monotonic() - self._pipelines
        return [
            {
                "id": number,
                "name": name,
                "event": "push",
                "html_url": f"https://github.com/{REPOSITORY.owner}/{REPOSITORY.repository}/actions",
                "status": "completed" if passed > seconds * self.pace else "in_progress",
                "conclusion": "success" if passed > seconds * self.pace else None,
            }
            for number, (name, seconds) in enumerate((("Landing zone", 6), ("Portal", 12)), 1)
        ]

    # --- ブラウザー ---------------------------------------------------------

    def browser(self, page: Page) -> None:
        """このページ（と、開いた別のタブ）の、GitHub と Microsoft への通信に答える。"""
        context = page.context
        context.route("https://api.github.com/**", self._api)
        context.route("https://github.com/**", self._screens)
        context.route(f"{DEVICE_URL}**", self._device)

    def _api(self, route: Route) -> None:
        sent = route.request
        answer = self.github(
            httpx.Request(
                sent.method, sent.url, headers=sent.headers, content=sent.post_data_buffer
            )
        )
        route.fulfill(
            status=answer.status_code,
            headers={
                **answer.headers,
                "access-control-allow-origin": "*",
                "access-control-expose-headers": "ETag, Link",
            },
            body=answer.content,
        )

    def _screens(self, route: Route) -> None:
        """GitHub の画面の代わり。押すボタンだけがある。"""
        url = httpx.URL(route.request.url)
        if url.path.endswith("/settings/apps/new"):
            form = parse_qs(route.request.post_data or "")
            manifest = json.loads(form["manifest"][0])
            self.app, self.installed = manifest["name"], False
            self.back = manifest["setup_url"]
            back = f"{manifest['redirect_url']}?code=sample&state={url.params['state']}"
            title = f"Create GitHub App: {re.sub(r'[^\w-]', '', manifest['name'])}"
            _screen(route, title, "Create GitHub App", back)
        elif url.path.endswith("/installations/new"):
            self.installed = True
            back = f"{self.back}?installation_id=1&setup_action=install"
            _screen(route, "Install the app", "Install", back)
        elif "/compare/" in url.path:
            _screen(route, "Open a pull request", "Merge pull request", "https://github.com/merged")
        elif url.path == "/merged":
            self.merged = True
            self._pipelines = time.monotonic()
            _screen(route, "Merged", "Close", "#")
        else:
            _screen(route, "GitHub", "GitHub", "#")

    def _device(self, route: Route) -> None:
        """Microsoft の、コードを入れる画面の代わり。開いたら、サインインしたことにする。"""
        (self.signed_in_again if self.signed_in.is_set() else self.signed_in).set()
        _screen(route, "Microsoft Azure CLI", "Signed in", "#")


class FakeCredential:
    """デバイス コード フローの代わり。`World.signed_in` になるまで待つ。

    個人の Microsoft アカウント（`PERSONAL_CASES`）は、テナントを決めずにサインインすると、
    別のテナントに入り、使うテナントのトークンを取れない。テナントに向けたサインインなら、取れる。
    """

    def __init__(
        self, world: World, *, tenant_id: str, prompt_callback: Callable[..., None], **_: Any
    ) -> None:
        self._world, self._show = world, prompt_callback
        self._personal = world.case in PERSONAL_CASES
        self._open = tenant_id == ANY_TENANT
        """テナントを決めずにした、サインイン。"""

    def authenticate(self, **_: Any) -> SimpleNamespace:
        again = self._personal and not self._open
        code = "SAMPLE456" if again else "SAMPLE123"
        self._show(DEVICE_URL, code, datetime.now(UTC) + timedelta(minutes=15))
        (self._world.signed_in_again if again else self._world.signed_in).wait()
        entered = PERSONAL_TENANT if self._personal and self._open else TENANT
        return SimpleNamespace(tenant_id=entered)

    def get_token(self, *scopes: str, tenant_id: str = "", **_: Any) -> AccessToken:
        if self._personal and self._open and tenant_id:
            raise AuthenticationRequiredError(scopes)
        return AccessToken("sample", 2**62)


def _list(items: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(200, json={"value": items})


def _screen(route: Route, title: str, button: str, target: str) -> None:
    route.fulfill(
        content_type="text/html; charset=utf-8",
        body=f"<!doctype html><link rel='icon' href='data:,'><title>{title}</title>"
        "<style>body { font: 1.1rem sans-serif; margin: 3rem }</style>"
        f"<h1>{title}</h1><p>（見本）</p><p><a href='{target}'>{button}</a></p>",
    )


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass


@contextmanager
def published() -> Iterator[str]:
    """紹介ページを、GitHub Pages と同じく静的なファイルとして配り、その URL を渡す。"""
    if not (SITE / "setup.html").is_file():
        raise FileNotFoundError(
            "画面がビルドされていません。portal/ で npm ci と npm run build を実行する"
        )
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(SITE))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
