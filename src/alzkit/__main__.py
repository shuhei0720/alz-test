"""コマンドライン。

uv run alzkit validate [--strict]   設定を検証する
uv run alzkit docs check            文書を検証する
uv run alzkit docs generate         文書の自動生成ブロックを更新する
uv run alzkit docs translations     英語版がない文書と、訳が古い文書を表示する
uv run alzkit docs translated <ファイル>  訳を直した英語版に、いまの日本語の本文のハッシュを書く
uv run alzkit terraform check       Terraform の静的検査（書式、構文、tflint）
uv run alzkit lib generate          lib/ のアーキテクチャ定義を、設定から作り直す
uv run alzkit versions check        固定しているバージョンと、最新版の差を表示する
uv run alzkit versions update       固定しているバージョンを、最新版に書き換える
uv run alzkit models check          エージェントのモデルの新しい版、廃止の予定、単価の違いを表示する
uv run alzkit policy remediate      自動修復型のポリシーに非準拠のリソースを、修復タスクで直す
uv run alzkit policy exemptions     期限が近いか、過ぎた適用除外を表示する
uv run alzkit amba cleanup          AMBA のポリシーが作ったアラートを消す（無効のときと削除のとき）
uv run alzkit vm-monitoring cleanup VM Insights と変更履歴の関連付けを消す（無効のときと削除のとき）
uv run alzkit leftovers before|after <スタック>  削除と取り消しで、Terraform では消えないものを消す
uv run alzkit capacity wake <払い出し>  適用に要るなら、止まっているデータの容量を動かす
uv run alzkit capacity sleep <容量>  適用のために動かしたデータの容量を止める
uv run alzkit databricks step|account <払い出し>  Databricks の、設定の段階と、会社のアカウント
uv run alzkit databricks wait-account|wait-workspace <払い出し>  Databricks を使えるまで待つ
uv run alzkit databricks remove-gone-groups <払い出し>  作り直したチームの、前のグループを外す
uv run alzkit databricks tainted <払い出し>  作った直後の読み取りだけを断られたもの
uv run alzkit databricks remove-policies <払い出し>  消した一式の、通信の決まりを消す
uv run alzkit detach <対象>         費用のかかる部品を外す前に、使っている側から手放す
uv run alzkit seed plan             種まきで何が変わるかを表示する（読み取りだけ）
uv run alzkit seed apply            種まきを実行する
uv run alzkit seed remove           種まきとポータルを全部消す（基盤を削除した後。--confirm で実行）

パイプライン用（uv run alzkit ci ...）:

ci ready                            このリポジトリで、初期設定が済んでいるか
ci env                              Azure へのサインインに使う環境変数
ci client-id <ID 名>                CI 用の ID のクライアント ID を Azure から読む
ci backend <スタック>               state の置き場所（terraform init に渡す）
ci state-exists <スタック>          state がもう置かれているか
ci platform-deployed                基盤（払い出しの直前のスタックまで）がデプロイ済みか
ci landing-zone-mode                基盤のパイプラインが、今回の実行で何をするか
ci vending-mode                     払い出しのパイプラインが、今回の実行で何をするか
ci landing-zones                    扱う払い出しの名前
ci new-subscription <払い出し>      新しいサブスクリプションを先に作るか。作った後、使えるまで待つ
ci annotate-terraform               Terraform の出力のエラーを、GitHub Actions の注釈にする
ci reapply -- <コマンド>            失敗した Terraform を、続きからやり直す
ci portal-url                       ポータルの URL
ci agents-changed --changed-from <コミット>  エージェントを評価するか
ci release build <ファイル>         ポータルの配布物を作る
ci release upload <ファイル>        ポータルの配布物をストレージに置く
ci release evaluation <ファイル>    エージェントの評価の結果を置く
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

from alzkit import annotations, ci, config, docs, exemptions, library, seed, terraform, versions
from alzkit.paths import RepoPaths, find_repo_root
from alzkit.problems import Problem, has_errors
from alzkit.validate import validate_config


def _ci(paths: RepoPaths, args: argparse.Namespace) -> int:
    if args.ci_command == "annotate-terraform":
        # 検査が落ちた理由を、ジョブの結果に書く（ポータルが、申請の画面に出す）。
        text = args.file.read_text(encoding="utf-8", errors="replace")
        for line in annotations.lines(annotations.terraform_errors(text), args.title):
            print(line)
        return 0
    if args.ci_command == "reapply":
        from alzkit import reapply

        return reapply.run(args.run, again=shlex.split(args.again), always=args.always)

    platform = config.load(paths.config)

    if args.ci_command == "backend":
        print(ci.backend_config(platform, args.stack, args.instance or None), end="")
        return 0

    if args.ci_command == "env":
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

    if args.ci_command == "ready":
        ready = ci.ready(platform, paths.config, os.environ.get("GITHUB_REPOSITORY_ID", ""))
        if not ready and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            # 人が始めた実行では、何も起きない理由を伝える。
            print("::error::初期設定がまだです（README の「はじめかた」）", file=sys.stderr)
            return 1
        print(f"ready={'true' if ready else 'false'}")
        return 0

    def platform_deployed() -> bool:
        """基盤がデプロイ済みか。基盤のパイプラインも、払い出しのパイプラインも、同じスタックで見る。"""
        from alzkit.credential import default_credential

        credential = default_credential(platform.tenant_id)
        return ci.platform_deployed(platform, credential, config.load_stacks(paths.config))

    if args.ci_command == "landing-zone-mode":
        try:
            mode = ci.landing_zone_mode(
                platform,
                event=args.event,
                ref=args.ref,
                action=args.action,
                confirm=args.confirm,
                deployed=platform_deployed,
            )
        except ci.Refused as error:
            print(f"::error::{error}", file=sys.stderr)
            return 1
        print(f"mode={mode}")
        control = ci.control_plane_mode(event=args.event, ref=args.ref, mode=mode)
        print(f"control_plane_mode={control}")
        return 0

    if args.ci_command == "vending-mode":
        mode = ci.vending_mode(event=args.event, ref=args.ref, deployed=platform_deployed)
        print(f"mode={mode}")
        return 0

    if args.ci_command == "portal-url":
        hostname = config.load_seed(paths.config).get("portal_hostname")
        if hostname is None:
            print(ci.SeedMissing(), file=sys.stderr)
            return 1
        print(f"https://{hostname}")
        return 0

    from alzkit.arm import ArmClient
    from alzkit.credential import default_credential

    if args.ci_command == "new-subscription":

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

    credential = default_credential(platform.tenant_id)
    if args.ci_command == "state-exists":
        exists = ci.state_exists(platform, credential, args.stack, args.instance or None)
        print("true" if exists else "false")
        return 0
    if args.ci_command == "platform-deployed":
        deployed = ci.platform_deployed(platform, credential, config.load_stacks(paths.config))
        print("true" if deployed else "false")
        return 0
    if args.ci_command == "release":
        from alzkit import release

        if args.release_command == "build":
            try:
                release.build(paths, args.file)
            except release.ScreensMissing as error:
                print(error, file=sys.stderr)
                return 1
            return 0
        with release.Releases(platform, credential) as releases:
            if args.release_command == "evaluation":
                releases.upload_evaluation(args.file)
                return 0
            releases.upload(args.name, args.file)
            for name in releases.prune():
                print(f"古い配布物を消した: {name}")
        return 0
    if args.ci_command == "agents-changed":
        print("true" if ci.agents_changed(paths.root, args.changed_from) else "false")
        return 0
    if args.ci_command == "landing-zones":
        defined = config.read_landing_zones(paths.config)
        names = ci.landing_zones(platform, credential, defined)
        teams = True
        if args.changed_from:
            changed = ci.changed_landing_zones(paths.root, args.changed_from)
            names = ci.select_landing_zones(names, changed)
            teams = ci.runs_teams(changed, ci.changed_teams(paths.root, args.changed_from))
        print(f"landing_zones={json.dumps(names)}")
        print(f"purchases={json.dumps(ci.with_purchases(defined, names))}")
        print(f"teams={'true' if teams else 'false'}")
        return 0

    with ArmClient(credential) as arm:
        print(ci.lookup_client_id(platform, arm, args.identity))
    return 0


def _seed(paths: RepoPaths, *, apply: bool, billing_scope: str | None) -> int:
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential
    from alzkit.graph import GraphClient

    problems = validate_config(paths, strict=True)
    if has_errors(problems):
        return _report(problems, "")
    platform = config.load(paths.config)
    if billing_scope is not None and not seed.BILLING_SCOPE.fullmatch(billing_scope):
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


def _unseed(paths: RepoPaths, *, confirm: str | None, leave: bool) -> int:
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
            if confirm is not None and not leave:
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


def _remediate(paths: RepoPaths, *, skip_evaluation: bool) -> int:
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
            arm, platform, amba_assignments=amba, skip_evaluation=skip_evaluation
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


def _capacity(paths: RepoPaths, args: argparse.Namespace) -> int:
    """データの容量を、適用の前に動かし、後で止める。"""
    from alzkit import capacity, plan
    from alzkit.arm import ArmWriter
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    with ArmWriter(default_credential(platform.tenant_id)) as arm:
        if args.capacity_command == "sleep":
            capacity.sleep(arm, args.capacity)
            print("容量を止めました")
            return 0
        definition = config.read_landing_zones(paths.config).get(args.instance, {})
        woken = capacity.wake(arm, plan.load_changes(args.plan_json), definition)
    if woken is None:
        print("適用の後に止める容量は、ありません")
        return 0
    print("適用のために、容量を動かしました")
    if args.github_output:
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write(f"woken={woken}\n")
    return 0


def _remove_gone_groups(paths: RepoPaths, instance: str, account: str) -> int:
    """払い出し `instance` の Databricks を使うチームの、消したグループを、アカウントから外す。"""
    from alzkit import databricks, naming, services
    from alzkit.credential import default_credential
    from alzkit.graph import GraphClient

    platform = config.load(paths.config)
    definition = config.read_landing_zones(paths.config).get(instance, {})
    teams = services.team_users("databricks", definition, config.read_teams(paths.config))
    credential = default_credential(platform.tenant_id)
    with GraphClient(credential) as graph:
        select = {"$select": "id"}
        for name in databricks.remove_gone_groups(
            credential,
            account,
            [naming.team_group_name(platform, team) for team in teams],
            lambda object_id: graph.get_or_none(f"groups/{object_id}", **select) is not None,
        ):
            print(f"前に消したチームのグループを、会社の Databricks のアカウントから外した: {name}")
    return 0


def _databricks(paths: RepoPaths, args: argparse.Namespace) -> int:
    """Databricks の一式を作る適用で、会社のアカウントを使えるようになるのを待つ。"""
    from alzkit import databricks
    from alzkit.credential import default_credential

    if args.databricks_command == "remove-gone-groups":
        return _remove_gone_groups(paths, args.instance, args.account)
    # まだ何も適用していない払い出しの state は、空。
    state = json.loads(sys.stdin.read() or "{}")
    if args.databricks_command == "remove-policies":
        if databricks.workspace(state) is not None:
            return 0  # 一式は、まだある。
        platform = config.load(paths.config)
        credential = default_credential(platform.tenant_id)
        if left := databricks.remove_policies(credential, args.account, args.instance):
            print(
                "::warning::Databricks のアカウントに、使われていない通信の決まりが残りました"
                f"（{', '.join(left)}）。残っても、何にも効きません。"
            )
        return 0
    if args.databricks_command == "step":
        definition = config.read_landing_zones(paths.config).get(args.instance, {})
        print(databricks.step(definition, state))
        return 0
    if args.databricks_command == "tainted":
        for address in databricks.tainted(state):
            print(address)
        return 0
    found = databricks.workspace(state)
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
        if args.databricks_command == "wait-account":
            account = client.wait_for_account()
        elif args.databricks_command == "wait-workspace":
            client.wait_for_workspace()
            return 0
        else:
            account = client.account_id()
    except databricks.DatabricksNotReady as error:
        print(f"::error title={args.instance} の Databricks::{error}", file=sys.stderr)
        return 1
    if account is not None:
        print(f"TF_VAR_databricks_account_id={account}")
    return 0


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


def _github_output(args: argparse.Namespace, **values: bool) -> None:
    """--github-output のとき、後のステップやジョブが使う値（needed など）を書く。"""
    if args.github_output:
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            for name, value in values.items():
                output.write(f"{name}={'true' if value else 'false'}\n")


def _leftovers(paths: RepoPaths, args: argparse.Namespace) -> int:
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


def _detach(paths: RepoPaths, args: argparse.Namespace) -> int:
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


def _exemptions(paths: RepoPaths) -> int:
    found = exemptions.due(config.read_landing_zones(paths.config), exemptions.today())
    for item in found:
        print(f"- {item}")
    if not found:
        print(f"期限まで {exemptions.WARN_DAYS} 日以内か、期限を過ぎた適用除外は、ありません")
        return 0
    print(
        "\n続けるなら、定義（config/landing-zones/<払い出し>.yaml）の expires を書き換える申請を、"
        "やめるなら、その項目を消す申請を出してください。"
    )
    return 1


def _versions(paths: RepoPaths, *, update: bool) -> int:
    found = versions.find(paths, versions.AzapiSchema(paths), versions.github_tags)
    for item in found:
        print(f"- {item.name}: `{item.old}` → `{item.new}`（{paths.relative(item.path)}）")
    if not found:
        print("固定しているバージョンは、すべて最新です")
        return 0
    if update:
        versions.update(found, versions.tflint_checksum)
        print(f"\n{len(found)} か所を書き換えました")
        return 0
    print(f"\n最新ではないもの: {len(found)} か所（`uv run alzkit versions update` で書き換える）")
    return 1


def _models(paths: RepoPaths) -> int:
    from alzkit import models, naming
    from alzkit.arm import ArmClient
    from alzkit.credential import default_credential

    platform = config.load(paths.config)
    location = naming.control_plane(platform).location
    with ArmClient(default_credential(platform.tenant_id)) as arm:
        catalog = models.offered(arm, platform.control_plane_subscription_id, location)
    found = models.check(
        config.load_agents(paths.config).models,
        catalog,
        models.retail_prices(location),
        exemptions.today(),
    )
    for item in found:
        print(f"- {item.model}: {item.text}")
    if not found:
        print("エージェントのモデルの版と単価は、いまのままでよいです")
        return 0
    print(
        f"\n知らせること: {len(found)} 件（替えるときは config/agents.yaml を書き換える。"
        "ポータルのパイプラインが、配る前に評価する）"
    )
    return 1


def _translations(paths: RepoPaths) -> int:
    """英語版の状態を Markdown で出す（週 1 回の確認が Issue にする）。"""
    missing, stale = docs.stale_translations(paths)
    if not missing and not stale:
        print("英語版の文書は、すべて日本語版に追いついています")
        return 0
    if missing:
        print(f"## 英語版がない文書（{len(missing)} 件）\n")
        print("\n".join(f"- `{paths.relative(path)}`" for path in missing) + "\n")
    if stale:
        print(f"## 訳したあとに日本語版が変わった文書（{len(stale)} 件）\n")
        for path in stale:
            original = paths.relative(docs.source_path(path))
            print(f"- `{paths.relative(path)}`（日本語版: `{original}`）")
        print()
    print(
        "訳を直したら `uv run alzkit docs translated <英語版のファイル>` でハッシュを書き直す"
        "（ADR-0048）。"
    )
    return 1


def _report(problems: list[Problem], ok_message: str) -> int:
    for problem in problems:
        print(problem, file=sys.stderr)
        if annotations.enabled():
            # GitHub Actions では、ジョブの結果にも書く。ポータルが、申請の画面に、落ちた理由として
            # 出す。
            write = annotations.error if problem.level == "error" else annotations.warning
            print(write(problem.message, title=problem.location, file=problem.source))
    if has_errors(problems):
        return 1
    print(ok_message)
    return 0


def _parser() -> argparse.ArgumentParser:
    """コマンドと引数の定義。足したら、このファイルの先頭の一覧にも足す（テストが確かめる）。"""
    parser = argparse.ArgumentParser(prog="alzkit", description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, help="リポジトリのルート（既定は自動検出）")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="設定を検証する")
    validate.add_argument(
        "--strict", action="store_true", help="仮の値が残っていたら失敗にする（デプロイ前に使う）"
    )

    docs_parser = commands.add_parser("docs", help="文書を検証・更新する")
    docs_commands = docs_parser.add_subparsers(dest="docs_command", required=True)
    docs_commands.add_parser("check", help="文書を検証する")
    docs_commands.add_parser("generate", help="自動生成ブロックを更新する")
    docs_commands.add_parser(
        "translations", help="英語版がない文書と、訳が古い文書を出す。あれば 1 を返す"
    )
    docs_translated = docs_commands.add_parser(
        "translated", help="訳を直した英語版に、いまの日本語の本文のハッシュを書く"
    )
    docs_translated.add_argument("files", nargs="+", type=Path, help="英語版の文書（*.en.md）")

    terraform_parser = commands.add_parser("terraform", help="Terraform を検査する")
    terraform_commands = terraform_parser.add_subparsers(dest="terraform_command", required=True)
    terraform_commands.add_parser("check", help="書式、構文、tflint を実行する")

    lib_parser = commands.add_parser("lib", help="lib/（ALZ プロバイダー用のライブラリ）")
    lib_commands = lib_parser.add_subparsers(dest="lib_command", required=True)
    lib_commands.add_parser("generate", help="アーキテクチャ定義を、設定から作り直す")

    versions_parser = commands.add_parser("versions", help="固定しているバージョン")
    versions_commands = versions_parser.add_subparsers(dest="versions_command", required=True)
    versions_commands.add_parser("check", help="最新版との差を表示する。差があれば 1 を返す")
    versions_commands.add_parser("update", help="最新版に書き換える")

    models_parser = commands.add_parser("models", help="エージェントのモデル")
    models_commands = models_parser.add_subparsers(dest="models_command", required=True)
    models_commands.add_parser(
        "check", help="新しい版、後継、廃止の予定、単価の違いを表示する。あれば 1 を返す"
    )

    seed_parser = commands.add_parser("seed", help="パイプラインの土台を人の権限で作る")
    seed_commands = seed_parser.add_subparsers(dest="seed_command", required=True)
    for name, explained in (
        ("plan", "何が変わるかを表示する（読み取りだけ）"),
        ("apply", "実行する"),
    ):
        command = seed_commands.add_parser(name, help=explained)
        command.add_argument(
            "--billing-scope",
            metavar="ID",
            help="払い出しで新しく作るサブスクリプションの請求先（請求セクションか登録アカウントの "
            "ID）。Azure に控えるので、変えるときだけ付ける",
        )

    remove = seed_commands.add_parser(
        "remove", help="種まきとポータルを、全部消す。基盤を「残すものも消す」で削除した後に使う"
    )
    remove.add_argument(
        "--confirm",
        metavar="ID",
        help="本当に消すときだけ付ける。最上位の管理グループの ID（root_id）。"
        "付けないと、消すものを表示するだけ",
    )

    remove.add_argument(
        "--leave",
        action="store_true",
        help="基盤のもの（消せないログの保管など）が残っていても、残したまま進む",
    )

    policy_parser = commands.add_parser("policy", help="ポリシーの運用")
    policy_commands = policy_parser.add_subparsers(dest="policy_command", required=True)
    policy_remediate = policy_commands.add_parser(
        "remediate", help="自動修復型のポリシーに非準拠のリソースを、修復タスクで直す"
    )
    policy_remediate.add_argument(
        "--skip-evaluation",
        action="store_true",
        help="ポリシーの評価をやり直さずに、いまの結果を使う",
    )
    policy_commands.add_parser(
        "exemptions", help="期限が近いか、過ぎた適用除外を表示する。あれば 1 を返す"
    )

    amba_parser = commands.add_parser("amba", help="AMBA（Azure Monitor Baseline Alerts）")
    amba_commands = amba_parser.add_subparsers(dest="amba_command", required=True)
    amba_cleanup = amba_commands.add_parser(
        "cleanup",
        help="AMBA のポリシーが作ったアラートのルールを消す（無効にしたときと、基盤の削除のとき）",
    )
    amba_cleanup.add_argument(
        "--destroy", action="store_true", help="基盤の削除。amba が有効でも、すべて消す"
    )
    amba_cleanup.add_argument("--dry-run", action="store_true", help="消すものを表示するだけ")
    amba_cleanup.add_argument(
        "--github-output",
        action="store_true",
        help="消すものがあるかを、GitHub Actions の出力（needed）に書く",
    )

    capacity_parser = commands.add_parser(
        "capacity", help="データの一式（Microsoft Fabric）の容量を、適用のあいだだけ動かす"
    )
    capacity_commands = capacity_parser.add_subparsers(dest="capacity_command", required=True)
    capacity_wake = capacity_commands.add_parser(
        "wake", help="適用に要るなら、止まっている容量を動かす"
    )
    capacity_wake.add_argument("instance", help="払い出しの名前")
    capacity_wake.add_argument("--plan-json", type=Path, required=True, help="適用する plan")
    capacity_wake.add_argument(
        "--github-output",
        action="store_true",
        help="適用の後に止める容量の ID を、GitHub Actions の出力（woken）に書く",
    )
    capacity_sleep = capacity_commands.add_parser("sleep", help="適用のために動かした容量を止める")
    capacity_sleep.add_argument("capacity", help="容量のリソース ID")

    databricks_parser = commands.add_parser(
        "databricks",
        help="Databricks の一式を作る適用で、会社のアカウントを使えるまで待つ。"
        "標準入力から、払い出しの state（terraform state pull）を読む（remove-gone-groups のほか）",
    )
    databricks_parser.add_argument(
        "databricks_command",
        choices=(
            "step",
            "account",
            "wait-account",
            "wait-workspace",
            "remove-gone-groups",
            "tainted",
            "remove-policies",
        ),
        help="step: 適用の前にすること。account: 会社のアカウントの ID。"
        "wait-account: パイプラインの ID が、アカウントの管理者になるまで待つ。"
        "wait-workspace: 通信の決まりが、ワークスペースに行き渡るまで待つ。"
        "tainted: 作りかけの印が付いたもの（作った直後の読み取りを断られたもの）のアドレス。"
        "remove-gone-groups: 使うチームのグループのうち、もう Entra ID にないものを、"
        "会社のアカウントから外す（同じ名前で作り直したチームのため）。"
        "remove-policies: 一式を消した後に、残った通信の決まりを消す",
    )
    databricks_parser.add_argument("instance", help="払い出しの名前")
    databricks_parser.add_argument(
        "--account",
        default="",
        help="会社のアカウントの ID（remove-gone-groups と remove-policies だけ）",
    )

    leftovers_parser = commands.add_parser(
        "leftovers", help="基盤の削除と、払い出しの取り消しで、Terraform では消えないものを消す"
    )
    leftovers_parser.add_argument(
        "when",
        choices=("before", "after"),
        help="before: スタックを消す前（ログの書き出し先の保持の設定）。"
        "after: 消した後（Defender が残すものと、払い出しのタグ）",
    )
    leftovers_parser.add_argument("stack", help="スタックの名前")
    leftovers_parser.add_argument("--instance", default="", help="払い出しの名前")
    leftovers_parser.add_argument(
        "--destroy",
        action="store_true",
        help="after: 基盤の削除。付けないと、取り消した払い出しのものだけを消す",
    )
    leftovers_parser.add_argument("--dry-run", action="store_true", help="消すものを表示するだけ")
    leftovers_parser.add_argument(
        "--github-output",
        action="store_true",
        help="消すものの有無（needed）と、ロックの有無（locked）を、GitHub Actions の出力に書く",
    )

    monitoring_parser = commands.add_parser(
        "vm-monitoring", help="仮想マシンの監視（VM Insights、変更履歴）"
    )
    monitoring_commands = monitoring_parser.add_subparsers(
        dest="vm_monitoring_command", required=True
    )
    monitoring_cleanup = monitoring_commands.add_parser(
        "cleanup",
        help="無効にした機能の、仮想マシンとデータ収集ルールの関連付けを消す（基盤の削除では、すべて）",
    )
    monitoring_cleanup.add_argument(
        "--destroy", action="store_true", help="基盤の削除。有効な機能のものも、すべて消す"
    )
    monitoring_cleanup.add_argument("--dry-run", action="store_true", help="消すものを表示するだけ")
    monitoring_cleanup.add_argument(
        "--github-output",
        action="store_true",
        help="消すものがあるかを、GitHub Actions の出力（needed）に書く",
    )

    detach_parser = commands.add_parser(
        "detach", help="費用のかかる部品を外す前に、使っている側から手放す（ADR-0047）"
    )
    detach_parser.add_argument(
        "target",
        choices=["policy", "landing-zones", "connectivity"],
        help="手放す側（policy は governance、landing-zones は vending、connectivity は同名の ID）",
    )
    detach_parser.add_argument(
        "--destroy", action="store_true", help="基盤ごと消すとき（connectivity だけ）"
    )
    detach_parser.add_argument(
        "--dry-run", action="store_true", help="手放すものを表示するだけ（読み取りの ID で）"
    )
    detach_parser.add_argument(
        "--github-output",
        action="store_true",
        help="手放すものがあるかを、GitHub Actions の出力 needed に書く",
    )

    ci_parser = commands.add_parser("ci", help="パイプラインが使う道具")
    ci_commands = ci_parser.add_subparsers(dest="ci_command", required=True)
    ci_commands.add_parser("ready", help="初期設定が済んでいれば ready=true、まだなら ready=false")
    ci_env = ci_commands.add_parser("env", help="サインインに使う環境変数を KEY=VALUE で出す")
    ci_env.add_argument("--client-id", help="使う ID のクライアント ID（既定は plan 用の ID）")
    ci_client = ci_commands.add_parser("client-id", help="CI 用の ID のクライアント ID を読む")
    ci_client.add_argument("identity", help="ID の名前（GitHub の環境名と同じ）")
    ci_backend = ci_commands.add_parser("backend", help="state の置き場所を出す")
    ci_backend.add_argument("stack", help="スタックの名前")
    ci_backend.add_argument("--instance", help="払い出しの名前（払い出しのスタックだけ）")
    ci_mode = ci_commands.add_parser(
        "landing-zone-mode", help="基盤のパイプラインが今回の実行で何をするかを決める"
    )
    ci_mode.add_argument("--event", required=True, help="起動のきっかけ（github.event_name）")
    ci_mode.add_argument("--ref", required=True, help="ブランチ（github.ref）")
    ci_mode.add_argument("--action", default="", help="手動で選んだ操作（plan、deploy、destroy）")
    ci_mode.add_argument("--confirm", default="", help="削除の確認の入力")
    ci_vending = ci_commands.add_parser(
        "vending-mode", help="払い出しのパイプラインが今回の実行で何をするかを決める"
    )
    ci_vending.add_argument("--event", required=True, help="起動のきっかけ（github.event_name）")
    ci_vending.add_argument("--ref", required=True, help="ブランチ（github.ref）")
    ci_state = ci_commands.add_parser("state-exists", help="state があれば true、なければ false")
    ci_state.add_argument("stack", help="スタックの名前")
    ci_state.add_argument("--instance", help="払い出しの名前（払い出しのスタックだけ）")
    ci_commands.add_parser(
        "platform-deployed", help="基盤（払い出しの直前のスタックまで）がデプロイ済みなら true"
    )
    ci_new = ci_commands.add_parser(
        "new-subscription",
        help="払い出しの適用の前にすることを出す: none、create（先に作る）、created（作ってある）",
    )
    ci_new.add_argument("instance", help="払い出しの名前")
    ci_new.add_argument(
        "--wait", action="store_true", help="作ったサブスクリプションで、権限が効くまで待つ"
    )
    ci_new.add_argument(
        "--settle", action="store_true", help="この実行で作った。確かめる前に、少し置く"
    )
    ci_release = ci_commands.add_parser("release", help="ポータルの配布物")
    release_commands = ci_release.add_subparsers(dest="release_command", required=True)
    release_build = release_commands.add_parser("build", help="配布物を作る")
    release_build.add_argument("file", type=Path, help="作るファイル（.tar.gz）")
    release_upload = release_commands.add_parser(
        "upload", help="配布物をストレージに置き、古いものを消す"
    )
    release_upload.add_argument("name", help="配布物の名前（コミット ID）")
    release_upload.add_argument("file", type=Path, help="置くファイル")
    release_evaluation = release_commands.add_parser(
        "evaluation", help="エージェントの評価の結果を置く（ポータルの管理の画面が読む）"
    )
    release_evaluation.add_argument("file", type=Path, help="結果のファイル（JSON）")
    ci_agents = ci_commands.add_parser(
        "agents-changed",
        help="エージェントの振る舞いを変えうるものが変わったかを、true か false で出す",
    )
    ci_agents.add_argument("--changed-from", required=True, help="比べるコミット")
    ci_commands.add_parser("portal-url", help="ポータルの URL を出す")
    ci_annotate = ci_commands.add_parser(
        "annotate-terraform",
        help="Terraform の出力のエラーを、GitHub Actions の注釈（::error::）で出す",
    )
    ci_annotate.add_argument("file", type=Path, help="Terraform の標準エラーを書いたファイル")
    ci_annotate.add_argument("--title", required=True, help="注釈の見出し")
    ci_reapply = ci_commands.add_parser(
        "reapply",
        help="Terraform のコマンドを動かし、待てば通る失敗（反映待ち）のときは、やり直す",
    )
    ci_reapply.add_argument(
        "--always", action="store_true", help="ほかの失敗でも、2 回までやり直す"
    )
    ci_reapply.add_argument("--again", default="", help="やり直しで、代わりに動かすコマンド")
    ci_reapply.add_argument("run", nargs="+", help="動かすコマンド（-- の後に書く）")
    ci_zones = ci_commands.add_parser(
        "landing-zones", help="パイプラインが扱う払い出しの名前を JSON で出す"
    )
    ci_zones.add_argument(
        "--changed-from",
        help="このコミットから後に定義が変わった払い出しだけにする（払い出しのパイプライン用）",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except Exception as error:
        if annotations.enabled():
            # 思いがけない失敗（Azure や GitHub が答えない、権限がない）。ログの末尾の Traceback
            # だけでは、実行の画面にも、ポータルにも、理由が出ない。
            words = (sys.argv[1:] if argv is None else argv)[:2]
            title = f"alzkit {' '.join(words)} が、途中で失敗しました"
            print(annotations.error(f"{type(error).__name__}: {error}", title=title), flush=True)
        raise


def _main(argv: list[str] | None) -> int:
    args = _parser().parse_args(argv)
    paths = RepoPaths(args.root.resolve() if args.root else find_repo_root())

    if args.command == "validate":
        return _report(validate_config(paths, strict=args.strict), "設定に問題はありません")

    if args.command == "terraform":
        return terraform.check(paths)

    if args.command == "lib":
        changed = library.generate(paths)
        for path in changed:
            print(f"更新: {paths.relative(path)}")
        print(
            "lib/ のアーキテクチャ定義は最新です"
            if not changed
            else f"{len(changed)} 件を更新しました"
        )
        return 0

    if args.command == "versions":
        return _versions(paths, update=args.versions_command == "update")

    if args.command == "models":
        return _models(paths)

    if args.command == "seed" and args.seed_command == "remove":
        return _unseed(paths, confirm=args.confirm, leave=args.leave)
    if args.command == "seed":
        return _seed(paths, apply=args.seed_command == "apply", billing_scope=args.billing_scope)

    if args.command == "policy":
        if args.policy_command == "exemptions":
            return _exemptions(paths)
        return _remediate(paths, skip_evaluation=args.skip_evaluation)

    if args.command == "amba":
        from alzkit import amba

        return _cleanup(paths, args, amba, "ルール")
    if args.command == "leftovers":
        return _leftovers(paths, args)
    if args.command == "vm-monitoring":
        from alzkit import vm_monitoring

        return _cleanup(paths, args, vm_monitoring, "関連付け")

    if args.command == "detach":
        return _detach(paths, args)

    if args.command == "databricks":
        return _databricks(paths, args)
    if args.command == "capacity":
        return _capacity(paths, args)

    if args.command == "ci":
        return _ci(paths, args)

    if args.docs_command == "generate":
        changed, problems = docs.write_generated(paths)
        for path in changed:
            print(f"更新: {paths.relative(path)}")
        done = "自動生成ブロックを更新しました" if changed else "自動生成ブロックは最新です"
        return _report(problems, done)

    if args.docs_command == "translations":
        return _translations(paths)

    if args.docs_command == "translated":
        problems = [
            problem
            for path in args.files
            for problem in docs.mark_translated(paths, path.resolve())
        ]
        return _report(problems, f"{len(args.files)} 件の英語版のハッシュを書き直しました")

    return _report(docs.check_documents(paths), "文書に問題はありません")


if __name__ == "__main__":
    sys.exit(main())
