"""パイプラインが使う道具（uv run alzkit ci …）。"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys

from alzkit import annotations, ci, config
from alzkit.config import Platform
from alzkit.paths import RepoPaths


def annotate_terraform(paths: RepoPaths, args: argparse.Namespace) -> int:
    """検査が落ちた理由を、ジョブの結果に書く（ポータルが、申請の画面に出す）。"""
    text = args.file.read_text(encoding="utf-8", errors="replace")
    if refused := ci.refused_subscription(text):
        print(annotations.error(refused, title=args.title))
    for line in annotations.lines(annotations.terraform_errors(text), args.title):
        print(line)
    return 0


def reapply(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import reapply

    return reapply.run(args.run, again=shlex.split(args.again), always=args.always)


def backend(paths: RepoPaths, args: argparse.Namespace) -> int:
    platform = config.load(paths.config)
    print(ci.backend_config(platform, args.stack, args.instance or None), end="")
    return 0


def env(paths: RepoPaths, args: argparse.Namespace) -> int:
    platform = config.load(paths.config)
    if args.client_id == "":
        print(
            "apply に使う CI 用の ID が、まだない。bootstrap スタックを先に適用する",
            file=sys.stderr,
        )
        return 1
    try:
        client_id = args.client_id or ci.plan_client_id(paths.config)
    except ci.SeedMissing as error:
        print(error, file=sys.stderr)
        return 1
    for key, value in ci.environment(platform, client_id).items():
        print(f"{key}={value}")
    return 0


def ready(paths: RepoPaths, args: argparse.Namespace) -> int:
    platform = config.load(paths.config)
    done = ci.ready(platform, paths.config, os.environ.get("GITHUB_REPOSITORY_ID", ""))
    if not done and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        # 人が始めた実行では、何も起きない理由を伝える。
        print("::error::初期設定がまだです（README の「はじめかた」）", file=sys.stderr)
        return 1
    return _answer("ready", done)


def landing_zone_mode(paths: RepoPaths, args: argparse.Namespace) -> int:
    platform = config.load(paths.config)
    try:
        mode = ci.landing_zone_mode(
            platform,
            event=args.event,
            ref=args.ref,
            action=args.action,
            confirm=args.confirm,
            deployed=lambda: _platform_deployed(paths, platform),
        )
    except ci.Refused as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(f"mode={mode}")
    control = ci.control_plane_mode(event=args.event, ref=args.ref, mode=mode)
    print(f"control_plane_mode={control}")
    return 0


def vending_mode(paths: RepoPaths, args: argparse.Namespace) -> int:
    platform = config.load(paths.config)
    mode = ci.vending_mode(
        event=args.event, ref=args.ref, deployed=lambda: _platform_deployed(paths, platform)
    )
    print(f"mode={mode}")
    return 0


def portal_url(paths: RepoPaths, args: argparse.Namespace) -> int:
    hostname = config.load_seed(paths.config).get("portal_hostname")
    if hostname is None:
        print(ci.SeedMissing(), file=sys.stderr)
        return 1
    print(f"https://{hostname}")
    return 0


def new_subscription(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit.arm import ArmClient
    from alzkit.credential import default_credential

    platform = config.load(paths.config)

    def connect() -> ArmClient:
        # 呼ぶたびに、サインインし直す（作った直後の権限は、新しいトークンで確かめる）。
        return ArmClient(default_credential(platform.tenant_id))

    if not args.wait:
        definitions = config.read_landing_zones(paths.config)
        with connect() as arm:
            print(ci.new_subscription_step(platform, definitions, arm, args.instance))
        return 0
    try:
        ci.wait_for_new_subscription(platform, connect, args.instance, settle=args.settle)
    except ci.SubscriptionNotReady as error:
        print(f"::error title={args.instance} のサブスクリプション::{error}", file=sys.stderr)
        return 1
    return 0


def state_exists(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    credential = default_credential(platform.tenant_id)
    return _answer("", ci.state_exists(platform, credential, args.stack, args.instance or None))


def platform_deployed(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _answer("", _platform_deployed(paths, config.load(paths.config)))


def release_build(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import release

    try:
        release.build(paths, args.file)
    except release.ScreensMissing as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def release_upload(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import release
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    with release.Releases(platform, default_credential(platform.tenant_id)) as releases:
        releases.upload(args.name, args.file)
        for name in releases.prune():
            print(f"古い配布物を消した: {name}")
    return 0


def release_evaluation(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import release
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    with release.Releases(platform, default_credential(platform.tenant_id)) as releases:
        releases.upload_evaluation(args.file)
    return 0


def agents_changed(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _answer("", ci.agents_changed(paths.root, args.changed_from))


def landing_zones(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    defined = config.read_landing_zones(paths.config)
    names = ci.landing_zones(platform, default_credential(platform.tenant_id), defined)
    teams = True
    if args.changed_from:
        changed = ci.changed_landing_zones(paths.root, args.changed_from)
        names = ci.select_landing_zones(names, changed)
        teams = ci.runs_teams(changed, ci.changed_teams(paths.root, args.changed_from))
    print(f"landing_zones={json.dumps(names)}")
    print(f"purchases={json.dumps(ci.with_purchases(defined, names))}")
    return _answer("teams", teams)


def client_id(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit.arm import ArmClient
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    with ArmClient(default_credential(platform.tenant_id)) as arm:
        print(ci.lookup_client_id(platform, arm, args.identity))
    return 0


def _platform_deployed(paths: RepoPaths, platform: Platform) -> bool:
    """基盤がデプロイ済みか。基盤のパイプラインも、払い出しのパイプラインも、同じスタックで見る。"""
    from alzkit.credential import default_credential

    credential = default_credential(platform.tenant_id)
    return ci.platform_deployed(platform, credential, config.load_stacks(paths.config))


def _answer(name: str, value: bool) -> int:
    """true か false を出す。`name` があれば、`名前=値` の形にする。"""
    answer = "true" if value else "false"
    print(f"{name}={answer}" if name else answer)
    return 0
