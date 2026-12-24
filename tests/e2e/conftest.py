"""画面を通したテスト。ブラウザーを自動で操作して、利用者と同じようにポータルを使う。

    (cd portal && npm ci && npm run build)                 画面をビルドする
    uv run --group e2e playwright install chromium         初回だけ。ブラウザーを入れる
    uv run --group e2e pytest tests/e2e                    見本のデータで起動して確かめる
    uv run --group e2e pytest tests/e2e --base-url URL     デプロイしたポータルを確かめる

- `--base-url` を付けないと、見本のデータでポータルを起動する。Azure にも GitHub にもつながない。
- `--base-url` を付けると、`@pytest.mark.deployed` を付けたテストだけを実行する。
  サインインは、読み取り専用の CI 用の ID（`plan`）のトークンで行う。パイプラインの中でだけ動く
  （人のサインインでは、ポータルあてのトークンを取れない）。
- ブラウザーのコンソールにエラーが出たら、そのテストは失敗にする。
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from playwright.sync_api import BrowserContext, Page, expect

from tests.setup_world import published

REPO = Path(__file__).resolve().parents[2]
SCREENS = REPO / "src" / "alzportal" / "static" / "index.html"
REQUEST_MARK = {"x-alzportal-request": "1"}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    deployed = bool(config.getoption("base_url"))
    reason = (
        "見本のデータを使うテストは、--base-url を付けないときだけ実行する"
        if deployed
        else "デプロイしたポータルのテストは、--base-url を付けたときだけ実行する"
    )
    for item in items:
        if bool(item.get_closest_marker("deployed")) != deployed:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def base_url(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Any:
    """確かめるポータルの URL。指定がなければ、見本のデータで起動する。"""
    given = request.config.getoption("base_url")
    if given:
        _wait_until_awake(given.rstrip("/"))
        # 起動した直後は、最初の Azure の読み取りに時間がかかる。画面が出そろうのを、長めに待つ。
        expect.set_options(timeout=30_000)
        yield given.rstrip("/")
        return
    if not SCREENS.is_file():
        pytest.fail("画面がビルドされていません。portal/ で npm ci と npm run build を実行する")

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    log = tmp_path_factory.mktemp("portal") / "server.log"
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "alzportal", "--demo"],
            cwd=REPO,
            # 見本のパイプラインは、ジョブ 1 つを 0.2 秒で進める（基盤のデプロイが 5 秒で終わる）。
            env={**os.environ, "PORT": str(port), "ALZPORTAL_DEMO_PACE": "0.2"},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            _wait_until_up(url, process, log)
            yield url
        finally:
            process.terminate()
            process.wait(timeout=10)


def _wait_until_awake(url: str) -> None:
    """デプロイしたポータルが応えるまで待つ。

    アクセスがない間は 0 まで縮小しているので、最初の応答には、起動の時間がかかる。
    サインイン画面への案内でも、応えていれば起きている。
    """
    deadline = time.monotonic() + 300
    while True:
        try:
            httpx.get(url, timeout=60)
            return
        except httpx.TransportError as error:
            if time.monotonic() >= deadline:
                pytest.fail(f"ポータルが応えませんでした: {error!r}")
            time.sleep(5)


def _wait_until_up(url: str, process: subprocess.Popen[bytes], log: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            if httpx.get(f"{url}/healthz", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.2)
    pytest.fail(f"ポータルが起動しませんでした:\n{log.read_text(encoding='utf-8')}")


@pytest.fixture(scope="session")
def site() -> Iterator[str]:
    """紹介ページと、初期設定の画面の URL。"""
    with published() as url:
        yield url


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict[str, Any]) -> dict[str, Any]:
    """手元に、Playwright の版に合うブラウザーがないときは、実行ファイルの場所を環境変数で渡す。"""
    path = os.environ.get("ALZPORTAL_BROWSER")
    return {**browser_type_launch_args, **({"executable_path": path} if path else {})}


@pytest.fixture(scope="session")
def sign_in_token(request: pytest.FixtureRequest) -> str:
    """デプロイしたポータルにサインインするためのトークン。見本のデータでは、空文字。

    ポータルのサインイン用のアプリ登録あてのトークンを、いまの資格情報（パイプラインでは
    読み取り専用の CI 用の ID）で取る。ポータルの組み込み認証が、これを受け付ける。
    """
    if not request.config.getoption("base_url"):
        return ""
    from alzkit import config
    from alzkit.credential import default_credential

    platform = config.load(REPO / "config")
    client_id = config.load_seed(REPO / "config")["portal_client_id"]
    return default_credential(platform.tenant_id).get_token(f"{client_id}/.default").token


@pytest.fixture(scope="session")
def browser_context_args(
    browser_context_args: dict[str, Any], sign_in_token: str
) -> dict[str, Any]:
    signed_in = (
        {"extra_http_headers": {"Authorization": f"Bearer {sign_in_token}"}}
        if sign_in_token
        else {}
    )
    return {
        **browser_context_args,
        **signed_in,
        "locale": "ja-JP",
        "viewport": {"width": 1280, "height": 900},
    }


@pytest.fixture(autouse=True)
def browser_errors(page: Page) -> Iterator[list[str]]:
    """ブラウザーのコンソールに出たエラー。テストの終わりに、残っていたら失敗にする。

    エラーが出るのが正しいテストは、確かめた後に `browser_errors.clear()` で消す。
    """
    errors: list[str] = []
    page.on(
        "console",
        lambda message: errors.append(message.text) if message.type == "error" else None,
    )
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield errors
    assert not errors, "ブラウザーのコンソールにエラーが出た:\n" + "\n".join(errors)


@pytest.fixture
def sign_in(context: BrowserContext, base_url: str) -> Any:
    """見本の人としてサインインした状態にする。"""

    def choose(persona: str) -> None:
        context.add_cookies([{"name": "demo_user", "value": persona, "url": base_url}])

    return choose


@pytest.fixture
def platform_state(page: Page) -> Iterator[Any]:
    """見本の基盤の状態を切り替える。テストの終わりに「基盤がある」に戻す。"""

    def switch(state: str) -> None:
        response = page.request.post("/api/demo/state", data={"state": state}, headers=REQUEST_MARK)
        assert response.ok, response.text()

    yield switch
    switch("deployed")
