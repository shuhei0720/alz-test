"""GitHub との連携。ポータルは、GitHub App として GitHub を操作する。

App の秘密鍵は、キーコンテナーにある（vault.py）。ポータルは、鍵を持たず、署名だけを依頼する。
App は、基盤管理者が、ポータルの「初期設定」から 1 回だけ作る（GitHub のマニフェスト方式）。

1. ポータルが、App の設定（マニフェスト）を付けて、基盤管理者を GitHub へ送る
2. 基盤管理者が、GitHub の画面で作成を確かめる
3. GitHub が、1 回だけ使える符号を付けて、基盤管理者をポータルへ戻す
4. ポータルが、符号を App の ID と秘密鍵に引き換え、鍵をキーコンテナーに取り込む
5. 基盤管理者が、App をこのリポジトリにインストールする

App がどこまで進んでいるかは、ポータルに保存しない。キーコンテナーの鍵と、GitHub の答えから決める。
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from azure.core.exceptions import AzureError

from alzkit.config import GitHubRepository
from alzportal.cache import TtlCache
from alzportal.i18n import t
from alzportal.vault import Key, Signer, VaultError

log = logging.getLogger("alzportal")

API_URL = "https://api.github.com"
WEB_URL = "https://github.com"
API_VERSION = "2022-11-28"


def permissions() -> dict[str, tuple[str, str]]:
    """App に与える権限と、その使い道（いまの言語）。

    ワークフローのファイルを変える権限（workflows）は与えない。
    GitHub は、この権限のない App からの .github/workflows/ の変更を拒否する。
    """
    return {
        "actions": (
            "write",
            t(
                "基盤のデプロイと削除のワークフローを起動する。実行状況を読む",
                "Start the workflow that deploys and destroys the platform. Read its runs",
            ),
        ),
        "checks": (
            "read",
            t("申請の PR の、検査の結果を読む", "Read the check results of request pull requests"),
        ),
        "contents": (
            "write",
            t(
                "申請を、ブランチとコミットにする。承認された PR をマージする",
                "Turn requests into branches and commits. Merge approved pull requests",
            ),
        ),
        "metadata": ("read", t("どの App にも付く", "Given to every app")),
        "pull_requests": ("write", t("申請を PR にする", "Turn requests into pull requests")),
    }


REQUIRED_CHECK = "Static checks"
"""`main` に入れる前に、合格が要る検査（.github/workflows/ci.yaml のジョブの名前）。"""

NONE = "none"
"""App がまだない。"""
CREATED = "created"
"""App はあるが、このリポジトリにインストールしていない。"""
INSTALLED = "installed"
"""使える。"""
LOST = "lost"
"""鍵はあるが、GitHub に App がない（GitHub の側で消した）。作り直す。"""
UNKNOWN = "unknown"
"""いまは確かめられない（キーコンテナーか GitHub に、つながらない）。"""

_CODE = re.compile(r"[A-Za-z0-9_-]{1,200}")


class GitHubError(Exception):
    """GitHub を操作できない。`status` は、GitHub の答え（つながらないときは 0）。"""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{detail} -> {status}")
        self.status = status


@dataclass(frozen=True)
class Reason:
    """検査やジョブが落ちた理由。パイプラインが、ジョブの結果に書いた注釈（alzkit.annotations）。"""

    title: str
    message: str


_JOB_PAGES = 10
"""実行のジョブを読むページ数の上限（1 ページ 100 件）。"""


def run_jobs(github: GitHubApp, run_id: int) -> list[dict[str, Any]]:
    """実行のジョブ（やり直したものは、最後の回）。

    1 回に読めるのは 100 件まで。払い出しが多いと、基盤のパイプラインのジョブは 100 件を超えるので、
    続きも読む。
    """
    jobs: list[dict[str, Any]] = []
    for page in range(1, _JOB_PAGES + 1):
        params = {"per_page": "100", "filter": "latest", "page": str(page)}
        found = github.request("GET", f"/actions/runs/{run_id}/jobs", params=params)["jobs"]
        jobs += found
        if len(found) < 100:
            break
    return jobs


_EXIT_CODE = re.compile(r"Process completed with exit code \d+\.?")
"""GitHub が、失敗したステップに必ず付ける注釈。理由ではないので、出さない。"""
MAX_REASONS = 10


def failure_reasons(github: GitHubApp, check_run_id: int) -> list[Reason]:
    """失敗した検査（ジョブ）に、パイプラインが `::error::` で書いた理由。

    Actions のジョブの ID は、検査（チェックラン）の ID と同じ。
    """
    found = github.request(
        "GET", f"/check-runs/{check_run_id}/annotations", params={"per_page": "50"}
    )
    return [
        Reason(item.get("title") or "", item.get("message") or "")
        for item in found
        if item.get("annotation_level") == "failure"
        and item.get("message")
        and not _EXIT_CODE.fullmatch(item["message"].strip())
    ][:MAX_REASONS]


def client(
    api_url: str = API_URL, transport: httpx.BaseTransport | None = None, timeout: float = 10
) -> httpx.Client:
    """GitHub の API を呼ぶもの。認証は、呼ぶ側が付ける。"""
    return httpx.Client(
        base_url=api_url,
        transport=transport,
        timeout=timeout,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "alzportal",
        },
    )


def manifest(name: str, *, home: str, callback: str, installed: str) -> dict[str, Any]:
    """App を作るために GitHub へ送る設定（マニフェスト）。

    `home` は App の紹介に出る URL、`callback` は作った後に戻す URL、`installed` は
    インストールした後に戻す URL。
    """
    return {
        # GitHub 全体で一意の名前が要る（34 文字まで）。GitHub の画面で変えられる。
        "name": name[:34],
        "url": home,
        "description": "セルフサービスポータルが、申請を PR にするのに使う。",
        "redirect_url": callback,
        "setup_url": installed,
        # GitHub からの通知は受けない（docs/design/DES-007-portal.md の 7 章）。
        "hook_attributes": {"url": f"{home.rstrip('/')}/unused", "active": False},
        "public": False,
        "default_permissions": {name: access for name, (access, _) in permissions().items()},
        "default_events": [],
    }


def convert(http: httpx.Client, code: str) -> dict[str, Any]:
    """GitHub から戻ってきた符号を、App の ID と秘密鍵（`pem`）に引き換える。"""
    if not _CODE.fullmatch(code):
        raise SetupError("code")
    try:
        response = http.post(f"/app-manifests/{code}/conversions")
    except httpx.HTTPError as error:
        raise SetupError("github") from error
    if response.is_error:
        raise SetupError("code")
    try:
        app = response.json()
        # 使うものがそろっているか。中身には鍵があるので、記録に書かない。
        app["owner"]["id"], app["pem"], app["id"], app["slug"]
    except (ValueError, KeyError, TypeError):
        raise SetupError("github") from None
    return dict(app)


def app_token(key: Key, sign: Callable[[Key, bytes], bytes], now: float) -> str:
    """App としての、10 分だけ使えるトークン。署名は `sign` に依頼する。"""
    # 時計のずれに備えて、発行の時刻を 1 分前にする（GitHub の勧め）。
    claims = {"iat": int(now) - 60, "exp": int(now) + 540, "iss": key.tags["app_id"]}
    signing_input = f"{_encode({'alg': 'RS256', 'typ': 'JWT'})}.{_encode(claims)}"
    signature = base64.urlsafe_b64encode(sign(key, signing_input.encode())).rstrip(b"=")
    return f"{signing_input}.{signature.decode()}"


class SetupError(Exception):
    """初期設定を進められない。`reason` は、画面に出す文言を選ぶための短い名前。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class AppStatus:
    state: str
    slug: str = ""
    """App の名前（URL に使う形）。"""
    app_url: str = ""
    """GitHub での、App のページ。"""
    install_url: str = ""
    """App をリポジトリにインストールする、GitHub のページ。"""
    protected: bool | None = None
    """`main` が、PR と検査の合格を必須にしているか。確かめられないときは None。"""
    rules_url: str = ""
    """GitHub での、リポジトリのルールのページ。"""


class GitHubApp:
    def __init__(
        self,
        repository: GitHubRepository,
        key: Signer,
        *,
        root_id: str,
        portal_url: str,
        api_url: str = API_URL,
        web_url: str = WEB_URL,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._root_id = root_id
        self._key = key
        self._portal_url = portal_url.rstrip("/")
        self._web_url = web_url.rstrip("/")
        self._clock = clock
        self._http = client(api_url, transport)
        self._remembered = TtlCache(60)
        self._token: tuple[float, str] | None = None
        """インストールとしてのトークンと、使うのをやめる時刻。"""

    # --- 初期設定 -----------------------------------------------------------

    def status(self, *, fresh: bool = False) -> AppStatus:
        """App がどこまで進んでいるか。1 分は覚えておく。`fresh` なら、確かめ直す。"""
        if fresh:
            self._remembered.clear()
        return self._remembered.get("status", self._status)

    def forget(self) -> None:
        """覚えている状態を捨てる。"""
        self._remembered.clear()
        self._token = None

    def registration(self, state: str) -> dict[str, Any]:
        """App を作るために、基盤管理者のブラウザーが GitHub へ送るもの。

        `action` へ、`manifest`（JSON の文字列）を入れたフォームを POST する。`state` は、戻ってきた
        リクエストが、この画面から始めたものであることを確かめるための、当てられない文字列。
        """
        owner = self._repository.owner
        # 個人のリポジトリなら、その人の App。組織のリポジトリなら、組織の App。
        settings = (
            f"organizations/{owner}/settings"
            if self._repository.owner_type == "Organization"
            else "settings"
        )
        return {
            "action": f"{self._web_url}/{settings}/apps/new?state={state}",
            "manifest": manifest(
                f"{self._root_id}-portal-{owner}",
                home=self._portal_url,
                callback=f"{self._portal_url}/setup/github/callback",
                installed=f"{self._portal_url}/admin",
            ),
        }

    def complete(self, code: str) -> None:
        """GitHub から戻ってきた符号を、App の ID と秘密鍵に引き換え、鍵を取り込む。"""
        app = convert(self._http, code)
        # 個人の画面で作った App は、その人のもの。リポジトリの所有者と違うと、使えない。
        if app["owner"]["id"] != self._repository.owner_id:
            raise SetupError("owner")
        try:
            self._key.import_pem(app["pem"], {"app_id": str(app["id"]), "slug": app["slug"]})
        except (httpx.HTTPError, VaultError, AzureError) as error:
            # 鍵を含むリクエストが、例外の連鎖に残らないようにする。
            log.error("GitHub App の鍵を取り込めない: %s", type(error).__name__)
            raise SetupError("vault") from None
        self._remembered.clear()
        # 前の App のトークンは、もう使えない。
        self._token = None

    # --- リポジトリの操作 ---------------------------------------------------

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """このリポジトリの API を、App として呼ぶ。`path` は、リポジトリからの続き。"""
        repository = f"/repos/{self._repository.owner}/{self._repository.repository}"
        for fresh in (False, True):
            try:
                response = self._http.request(
                    method,
                    repository + path,
                    headers={"Authorization": f"Bearer {self._installation_token()}"},
                    **kwargs,
                )
            except (httpx.HTTPError, VaultError, AzureError, KeyError) as error:
                log.warning("GitHub を操作できない: %s %s: %r", method, path, error)
                raise GitHubError(0, f"{method} {path}") from None
            if response.status_code != 401 or fresh:
                break
            # App を作り直したか、インストールし直した（ほかのレプリカがしたことは、ここでは
            # 分からない）。覚えているトークンを捨てて、1 回だけやり直す。
            self._token = None
        if response.is_error:
            log.warning("GitHub を操作できない: %s %s -> %s", method, path, response.status_code)
            raise GitHubError(response.status_code, f"{method} {path}")
        return response.json() if response.content else None

    def download(self, path: str) -> bytes:
        """ファイルを受け取る。`path` は、リポジトリからの続き（`/tarball/main` など）。"""
        repository = f"/repos/{self._repository.owner}/{self._repository.repository}"
        try:
            response = self._http.get(
                repository + path,
                headers={"Authorization": f"Bearer {self._installation_token()}"},
                # GitHub は、ファイルの置き場所（codeload.github.com）へ案内する。
                follow_redirects=True,
                timeout=120,
            )
        except (httpx.HTTPError, VaultError, AzureError, KeyError) as error:
            raise GitHubError(0, f"GET {path}") from error
        if response.is_error:
            raise GitHubError(response.status_code, f"GET {path}")
        return response.content

    def _installation_token(self) -> str:
        """このリポジトリだけを操作できる、1 時間だけ使えるトークン。期限の 5 分前に取り直す。"""
        if self._token and self._token[0] > self._clock():
            return self._token[1]
        key = self._key.read()
        if key is None:
            raise KeyError("GitHub App がない")
        app = {"Authorization": f"Bearer {self._jwt(key)}"}
        repository = f"/repos/{self._repository.owner}/{self._repository.repository}"
        installation = self._http.get(f"{repository}/installation", headers=app)
        installation.raise_for_status()
        issued = self._http.post(
            f"/app/installations/{installation.json()['id']}/access_tokens",
            headers=app,
            # App をほかのリポジトリにもインストールしていても、このリポジトリだけに絞る。
            json={"repositories": [self._repository.repository]},
        )
        issued.raise_for_status()
        token = issued.json()["token"]
        self._token = (self._clock() + 55 * 60, token)
        return str(token)

    def _status(self) -> AppStatus:
        try:
            key = self._key.read()
            if key is None:
                return AppStatus(NONE)
            slug = key.tags["slug"]
            response = self._http.get(
                f"/repos/{self._repository.owner}/{self._repository.repository}/installation",
                headers={"Authorization": f"Bearer {self._jwt(key)}"},
            )
        except (httpx.HTTPError, VaultError, AzureError, KeyError) as error:
            # つながらない、権限がまだ効いていない、このポータルが取り込んだのではない鍵がある。
            # 例外には、鍵の中身もトークンも入らない（vault.py）。
            log.warning("GitHub App の状態を確かめられない: %r", error)
            return AppStatus(UNKNOWN)
        urls = {
            "app_url": f"{self._web_url}/apps/{slug}",
            "install_url": f"{self._web_url}/apps/{slug}/installations/new",
        }
        if response.status_code == 200:
            rules = f"{self._web_url}/{self._repository.owner}/{self._repository.repository}"
            return AppStatus(
                INSTALLED,
                slug,
                **urls,
                protected=self._protected(),
                rules_url=f"{rules}/settings/rules",
            )
        if response.status_code == 404:
            return AppStatus(CREATED, slug, **urls)
        if response.status_code == 401:
            # 署名は正しいのに、GitHub が App を知らない。GitHub の側で消されている。
            return AppStatus(LOST, slug)
        log.warning("GitHub App の状態を確かめられない: GitHub の答えが %s", response.status_code)
        return AppStatus(UNKNOWN)

    def _protected(self) -> bool | None:
        """`main` に入れるのに、PR と、検査（`REQUIRED_CHECK`）の合格が要るか。

        ポータルが関わった変更を、払い出しの定義だけに限る検査は、これがあって、はじめて効く。
        設定は、リポジトリの管理者が行う。ポータルには、変える権限がない。
        """
        try:
            rules = self.request("GET", "/rules/branches/main", params={"per_page": "100"})
        except GitHubError:
            return None
        checks = {
            check["context"]
            for rule in rules
            if rule["type"] == "required_status_checks"
            for check in rule["parameters"]["required_status_checks"]
        }
        return REQUIRED_CHECK in checks and any(rule["type"] == "pull_request" for rule in rules)

    # --- 認証 ---------------------------------------------------------------

    def _jwt(self, key: Key) -> str:
        return app_token(key, self._key.sign, self._clock())


def _encode(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
