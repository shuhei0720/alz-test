"""ワークフロー「Setup」（.github/workflows/setup.yaml）から動かす。

    python -m alzsetup page                 紹介ページの画面と一緒に、初期設定を進める
    python -m alzsetup remove --confirm ID  常設部分とポータルを、全部消す

ID は、最上位の管理グループ。取り違えないように、書いてもらう。

`page` は、画面の公開鍵を環境変数 PAGE_KEY で、GitHub のトークンを GITHUB_TOKEN で受け取る。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import NoReturn

from alzkit import config, unseed
from alzkit.arm import ArmWriter
from alzkit.config import GitHubRepository
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths, find_repo_root
from alzportal import github
from alzsetup import run, settings
from alzsetup.azure import RootAccess
from alzsetup.channel import Channel
from alzsetup.repository import Hub
from alzsetup.run import Removal
from alzsetup.session import Services, Session, serve
from alzsetup.signin import ANY_TENANT, SignIn

STOPPING = (signal.SIGINT, signal.SIGTERM)


def _repository() -> GitHubRepository:
    """このワークフローが動いているリポジトリ。"""
    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    owner, name = env["GITHUB_REPOSITORY"].split("/")
    return GitHubRepository(
        owner=owner,
        owner_id=int(env["GITHUB_REPOSITORY_OWNER_ID"]),
        repository=name,
        repository_id=int(env["GITHUB_REPOSITORY_ID"]),
        owner_type=event["repository"]["owner"]["type"],
    )


def page(paths: RepoPaths) -> int:
    env, repository = os.environ, _repository()
    own = settings.is_own(paths, repository)
    http = github.client(f"{github.API_URL}/repos/{repository.owner}/{repository.repository}")
    http.headers["Authorization"] = f"Bearer {env['GITHUB_TOKEN']}"
    session = Session(
        Services(
            paths=paths,
            hub=Hub(repository),
            # やり直しなら、前と同じテナントに入る。
            sign_in=SignIn(config.load(paths.config).tenant_id if own else ANY_TENANT),
            run_url=(
                f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}"
                f"/actions/runs/{env['GITHUB_RUN_ID']}"
            ),
        )
    )
    done = serve(Channel(http, env["PAGE_KEY"]), session)
    if done and session.runner:
        print(f"ポータルができました: {session.runner.progress.portal_url}")
    return 0 if done else 1


def remove(paths: RepoPaths, confirm: str) -> int:
    platform = config.load(paths.config)
    if not settings.is_own(paths, _repository()):
        return _refuse("このリポジトリは、まだ初期設定をしていません。")
    if confirm != platform.root_id:
        return _refuse(
            f"確かめの文字が違います。最上位の管理グループの ID（{platform.root_id}）を書く"
        )
    sign_in = SignIn(platform.tenant_id)
    sign_in.start()
    shown = None
    while sign_in.person is None:
        if sign_in.problem:
            return _refuse(
                "サインインできませんでした。「Setup」を、同じ入力で、もう一度実行してください。"
            )
        if sign_in.prompt and sign_in.prompt != shown:
            shown = sign_in.prompt
            print(f"\n{shown.url} を開き、このコードを入れてください: {shown.code}\n", flush=True)
        time.sleep(1)
    print("サインインできました。", flush=True)

    def connect() -> ArmWriter:
        return ArmWriter(sign_in)

    removal = Removal(
        platform,
        access=RootAccess(connect, sign_in.person.object_id),
        connect=connect,
        graph=GraphClient(sign_in),
    )
    removal.work()
    if removal.progress.state != run.DONE:
        reasons = [step.error[0] for step in removal.progress.steps if step.error]
        return _refuse("\n".join([*reasons, *_next(platform.root_id, removal.progress.held)]))
    if removal.locked:
        kept = unseed.kept(removal.locked, platform.root_id)
        print(f"\n{kept}")
        _notice("warning", kept)
    print(
        "\n片付けが終わりました。GitHub には、リポジトリと GitHub App が残っています。"
        "使わないなら、GitHub の画面で消してください。"
        "リポジトリを残すときは、Actions を止めてください（毎日の実行が、失敗し続けます）。"
    )
    return 0


def _next(root_id: str, held: bool) -> list[str]:
    """片付けが止まったときに、次にすること。"""
    lines = [
        f"理由を直したら、「Setup」を、同じ入力（remove に {root_id}）で、もう一度"
        "実行してください。消し終わったものは飛ばして、続きから進みます。"
    ]
    if held:
        lines.append(
            "作業の間だけ付けた、テナントの最上位の権限を、まだ外せていません。"
            "もう一度実行すると、最後に外します。"
        )
    return lines


def _refuse(reason: str) -> int:
    print(reason, file=sys.stderr)
    _notice("error", reason)
    return 1


def _notice(level: str, text: str) -> None:
    """実行の画面の先頭にも出す（記録を開かなくても、理由と、次にすることが分かる）。"""
    if os.environ.get("GITHUB_ACTIONS"):
        escaped = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level}::{escaped}", flush=True)


def _cancelled(*_: object) -> NoReturn:
    """GitHub は、取り消しの合図を、数秒おきに 2 回送る。2 回目で、後始末を途切れさせない。"""
    for name in STOPPING:
        signal.signal(name, signal.SIG_IGN)
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(prog="alzsetup", description="初期設定と、全部の片付け")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("page", help="紹介ページの画面と一緒に、初期設定を進める")
    removing = commands.add_parser("remove", help="常設部分とポータルを、全部消す")
    removing.add_argument("--confirm", required=True, help="最上位の管理グループの ID")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    # 通信の記録には、サブスクリプションの ID などが入る。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("azure").setLevel(logging.ERROR)
    # 実行を取り消されても、後始末をしてから終わる。
    for name in STOPPING:
        signal.signal(name, _cancelled)
    paths = RepoPaths(find_repo_root())
    try:
        return page(paths) if args.command == "page" else remove(paths, args.confirm)
    except KeyboardInterrupt:
        return _refuse("取り消されました。")


if __name__ == "__main__":
    raise SystemExit(main())
