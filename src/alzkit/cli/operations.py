"""Azure と Entra ID を、読んだり変えたりする運用の操作。種まき、修復、片付け、適用の前後の準備。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alzkit import config, seed, seed_resources
from alzkit.cli.checks import report
from alzkit.paths import RepoPaths
from alzkit.problems import has_errors
from alzkit.validate import validate_config

if TYPE_CHECKING:
    from alzkit.databricks import Databricks


def seed_plan(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _seed(paths, args.billing_scope, apply=False)


def seed_apply(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _seed(paths, args.billing_scope, apply=True)


def _seed(paths: RepoPaths, billing_scope: str | None, *, apply: bool) -> int:
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential
    from alzkit.graph import GraphClient

    problems = validate_config(paths, strict=True)
    if has_errors(problems):
        return report(problems, "")
    platform = config.load(paths.config)
    if billing_scope is not None and not seed_resources.BILLING_SCOPE.fullmatch(billing_scope):
        print("--billing-scope は、請求セクションか登録アカウントの ID です", file=sys.stderr)
        return 1
    credential = default_credential(platform.tenant_id)
    with ArmWriter(credential) as arm, GraphClient(credential) as graph:
        if platform.new_subscriptions and not (
            billing_scope or seed.billing_scope_of(platform, arm)
        ):
            print("サブスクリプションの請求先が要ります: --billing-scope <ID>", file=sys.stderr)
            return 1
        try:
            result = seed.run(platform, arm, graph, apply=apply, billing_scope=billing_scope)
        except seed.BillingRoleRefused as error:
            print(
                f"請求先のロールを割り当てられません（所有者が要ります）: {error}", file=sys.stderr
            )
            return 1
        except seed.TopGroupInUse as error:
            print(error.ja, file=sys.stderr)
            return 1
    for change in result.changes:
        print(change)
    if not apply:
        print(
            f"\n変更が必要なもの: {len(result.pending)} 件（読み取りだけで、何も変更していません）"
        )
    else:
        if seed.write_seed_file(paths.config, platform, result):
            print(f"\n更新: config/{config.SEED_FILE}（コミットしてください）")
        print(f"\n種まきが終わりました。変更したもの: {len(result.pending)} 件")
    return 0


def seed_remove(paths: RepoPaths, args: argparse.Namespace) -> int:
    confirm: str | None = args.confirm
    from alzkit import unseed
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential
    from alzkit.graph import GraphClient

    platform = config.load(paths.config)
    if confirm is not None and confirm != platform.root_id:
        print(f"--confirm は、消すものの ID です: {platform.root_id}", file=sys.stderr)
        return 1
    credential = default_credential(platform.tenant_id)
    with ArmWriter(credential) as arm, GraphClient(credential) as graph:
        left = unseed.remaining(arm, platform)
        if left.groups:
            print(
                f"基盤のリソースグループが残っています: {', '.join(left.groups)}\n"
                "チームのグループと、アプリの登録も、残っているはずです。後からは、パイプラインで消せません。\n"
                "先に、ポータルで「ふだんは残すものも消す」を選んで、基盤を削除してください。\n",
                file=sys.stderr,
            )
            if confirm is not None and not args.leave:
                print("残したまま進むときは、--leave も付けます。", file=sys.stderr)
                return 1
        try:
            result = unseed.run(platform, arm, graph, apply=confirm is not None, report=print)
        except unseed.StillDeployed:
            print(
                "基盤が残っています。先に、ポータルで「ふだんは残すものも消す」を選んで、"
                "基盤を削除してください。",
                file=sys.stderr,
            )
            return 1
    if confirm is None:
        print(f"\n消すもの: {len(result.pending)} 件（読み取りだけで、何も変更していません）")
        return 0
    print(f"\n片付けが終わりました: {len(result.pending)} 件")
    if left.locked:
        print(unseed.kept(left.locked, platform.root_id))
    print(f"config/{config.SEED_FILE} を消してコミットすると、パイプラインも止まります。")
    return 0


def policy_remediate(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import remediate
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    amba = [
        name
        for gate in config.load_policy_gates(paths.config)
        if gate.toggle == "amba"
        for name in gate.assignments
    ]
    with ArmWriter(default_credential(platform.tenant_id)) as arm:
        outcome = remediate.run(
            arm, platform, amba_assignments=amba, skip_evaluation=args.skip_evaluation
        )
    results = outcome.results
    for result in results:
        count = f"{result.target.resources} 件"
        if result.failed:
            count += f"、うち {result.failed} 件は直せなかった"
        print(f"{result.state:<10} {result.target.label}（{count}）")
    for target in outcome.held_back:
        print(f"{'後回し':<10} {target.label}（{target.resources} 件。AMBA の置き場所がまだない）")
    ours, others = outcome.failures(platform)
    for result in others:
        print(
            "::warning title=払い出したサブスクリプションの修復::"
            f"ポリシーの修復で直せないものがありました: {result.target.label}。"
            "基盤の実行は、このまま進めます。"
            "理由は、Azure portal の「ポリシー」→「修復」で読めます。"
            "利用者のリソースの作り方が理由なら、ポータルのポリシーの画面を見て、利用者が直します。"
        )
    failed, later = len(ours) + len(others), len(outcome.held_back)
    print(f"\n修復タスク: {len(results)} 件（失敗 {failed} 件、次の実行に回す {later} 件）")
    return 1 if ours else 0


def capacity_wake(paths: RepoPaths, args: argparse.Namespace) -> int:
    """適用に要るなら、止まっているデータの容量を動かす。"""
    from alzkit import capacity, plan
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    definition = config.read_landing_zones(paths.config).get(args.instance, {})
    with ArmWriter(default_credential(platform.tenant_id)) as arm:
        woken = capacity.wake(arm, plan.load_changes(args.plan_json), definition)
    if woken is None:
        print("適用の後に止める容量は、ありません")
        return 0
    print("適用のために、容量を動かしました")
    _github_output(args, woken=woken)
    return 0


def capacity_sleep(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import capacity
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    with ArmWriter(default_credential(platform.tenant_id)) as arm:
        capacity.sleep(arm, args.capacity)
    print("容量を止めました")
    return 0


def databricks_step(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import databricks

    definition = config.read_landing_zones(paths.config).get(args.instance, {})
    print(databricks.step(definition, _state()))
    return 0


def databricks_tainted(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import databricks

    for address in databricks.tainted(_state()):
        print(address)
    return 0


def databricks_account(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _databricks(paths, args.instance, lambda client: client.account_id())


def databricks_wait_account(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _databricks(paths, args.instance, lambda client: client.wait_for_account())


def databricks_wait_workspace(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _databricks(paths, args.instance, lambda client: client.wait_for_workspace())


def databricks_remove_gone_groups(paths: RepoPaths, args: argparse.Namespace) -> int:
    """払い出しの Databricks を使うチームの、消したグループを、アカウントから外す。"""
    from alzkit import databricks, naming, services
    from alzkit.credential import default_credential
    from alzkit.graph import GraphClient

    platform = config.load(paths.config)
    definition = config.read_landing_zones(paths.config).get(args.instance, {})
    teams = services.team_users("databricks", definition, config.read_teams(paths.config))
    credential = default_credential(platform.tenant_id)
    with GraphClient(credential) as graph:
        select = {"$select": "id"}
        for name in databricks.remove_gone_groups(
            credential,
            args.account,
            [naming.team_group_name(platform, team) for team in teams],
            lambda object_id: graph.get_or_none(f"groups/{object_id}", **select) is not None,
        ):
            print(f"前に消したチームのグループを、会社の Databricks のアカウントから外した: {name}")
    return 0


def databricks_remove_policies(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import databricks
    from alzkit.credential import default_credential

    if databricks.workspace(_state()) is not None:
        return 0  # 一式は、まだある。
    platform = config.load(paths.config)
    credential = default_credential(platform.tenant_id)
    if left := databricks.remove_policies(credential, args.account, args.instance):
        print(
            "::warning::Databricks のアカウントに、使われていない通信の決まりが残りました"
            f"（{', '.join(left)}）。残っても、何にも効きません。"
        )
    return 0


def _state() -> dict[str, Any]:
    """標準入力から読む、払い出しの state（terraform state pull）。まだ適用していなければ、空。"""
    return json.loads(sys.stdin.read() or "{}")


def _databricks(paths: RepoPaths, instance: str, ask: Callable[[Databricks], str | None]) -> int:
    """Databricks に聞くか、待つ。会社のアカウントの ID が分かったら、Terraform に渡す形で出す。"""
    from alzkit import databricks
    from alzkit.credential import default_credential

    found = databricks.workspace(_state())
    if found is None:
        return 0  # 一式がない払い出しか、まだ何も作っていない。
    platform = config.load(paths.config)
    # 標準出力には、GITHUB_ENV に足す 1 行だけを書く。
    client = databricks.Databricks(
        found,
        default_credential(platform.tenant_id),
        report=lambda message: print(message, file=sys.stderr, flush=True),
    )
    try:
        account = ask(client)
    except databricks.DatabricksNotReady as error:
        print(f"::error title={instance} の Databricks::{error}", file=sys.stderr)
        return 1
    if account is not None:
        print(f"TF_VAR_databricks_account_id={account}")
    return 0


def amba_cleanup(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import amba

    return _cleanup(paths, args, amba, "ルール")


def vm_monitoring_cleanup(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import vm_monitoring

    return _cleanup(paths, args, vm_monitoring, "関連付け")


def _cleanup(paths: RepoPaths, args: argparse.Namespace, module: Any, noun: str) -> int:
    """ポリシーが作ったもののうち、Terraform が持っていないものを消す。

    `module` は、amba か vm_monitoring。dry-run（plan のジョブ）では、消すものを探して表示するだけ。
    """
    from alzkit.arm import ArmClient, ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    client = ArmClient if args.dry_run else ArmWriter
    with client(default_credential(platform.tenant_id)) as arm:
        found = module.leftovers(arm, platform, destroy=args.destroy)
        for item in found:
            # AMBA のルールは、ID と種類の組。関連付けは、ID だけ。
            print(f"- {item if isinstance(item, str) else item[0]}")
        if not args.dry_run:
            module.delete(arm, found)
    verb = f"消す{noun}" if args.dry_run else f"消した{noun}"
    print(f"{verb}: {len(found)} 件" if found else f"消す{noun}は、ありません")
    _github_output(args, needed=bool(found))
    return 0


def _github_output(args: argparse.Namespace, **values: bool | str) -> None:
    """--github-output のとき、後のステップやジョブが使う値（needed など）を書く。"""
    if args.github_output:
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            for name, value in values.items():
                text = str(value).lower() if isinstance(value, bool) else value
                output.write(f"{name}={text}\n")


def leftovers(paths: RepoPaths, args: argparse.Namespace) -> int:
    """削除と、払い出しの取り消しで、Terraform では消えないものを消す（スタックを消す前か、後）。"""
    from alzkit import leftovers
    from alzkit.arm import ArmClient, ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    client = ArmClient if args.dry_run else ArmWriter
    locked = False
    with client(default_credential(platform.tenant_id)) as arm:
        if args.when == "before":
            steps, locked = leftovers.before(arm, platform, args.stack)
        else:
            definitions = config.read_landing_zone_files(paths.config)
            steps = (
                leftovers.after(arm, platform, args.stack, args.instance, definitions)
                if args.destroy or leftovers.withdrawn(args.stack, args.instance, definitions)
                else []
            )
        for step in steps:
            print(f"- {step.description}")
            if not args.dry_run:
                step.run()
    if locked:
        print(
            "::warning::ログの書き出し先は、保持の設定をロックしてあるので、残しました。"
            "保持の期間が過ぎるまで、だれにも消せません。"
        )
    verb = "残っているもの" if args.dry_run else "消したもの"
    print(f"{verb}: {len(steps)} 件" if steps else "消すものは、ありません")
    _github_output(args, needed=bool(steps), locked=locked)
    return 0


def detach(paths: RepoPaths, args: argparse.Namespace) -> int:
    from alzkit import detach
    from alzkit.arm import ArmClient, ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    client = ArmClient if args.dry_run else ArmWriter
    others: list[str] = []
    with client(default_credential(platform.tenant_id)) as arm:
        if args.target == "policy":
            closed = config.closed_policy_assignments(platform, paths.config)
            steps = detach.policy_steps(arm, platform, closed)
        elif args.target == "landing-zones":
            steps = detach.landing_zone_steps(arm, platform)
        else:
            steps, others = detach.connectivity_steps(arm, platform, destroy=args.destroy)
        for step in steps:
            print(f"- {step.description}")
            if not args.dry_run:
                step.run()
    for network_id in others:
        print(f"::warning::DDoS 保護プランに、まだ関連付いている VNet があります: {network_id}")
    verb = "手放すもの" if args.dry_run else "手放したもの"
    print(f"{verb}: {len(steps)} 件" if steps else "手放すものは、ありません")
    _github_output(args, needed=bool(steps))
    return 0
