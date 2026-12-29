"""コマンドと引数の定義。足したら、`alzkit/__main__.py` の先頭の一覧にも足す（テストが見る）。"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alzkit.cli import checks, ci, operations
from alzkit.paths import RepoPaths

type Commands = argparse._SubParsersAction[argparse.ArgumentParser]
type Handler = Callable[[RepoPaths, argparse.Namespace], int]


def parser(description: str) -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="alzkit", description=description)
    root.add_argument("--root", type=Path, help="リポジトリのルート（既定は自動検出）")
    commands = root.add_subparsers(required=True)
    _checks(commands)
    _seed(commands)
    _policy(commands)
    _pipeline_steps(commands)
    _databricks(commands)
    _ci(_group(commands, "ci", "パイプラインが使う道具"))
    return root


def _group(commands: Commands, name: str, text: str) -> Commands:
    return commands.add_parser(name, help=text).add_subparsers(required=True)


def _command(commands: Commands, name: str, handler: Handler, text: str) -> argparse.ArgumentParser:
    command = commands.add_parser(name, help=text)
    command.set_defaults(handler=handler)
    return command


def _flag(command: argparse.ArgumentParser, name: str, text: str) -> None:
    command.add_argument(name, action="store_true", help=text)


def _option(command: argparse.ArgumentParser, name: str, text: str, **more: Any) -> None:
    command.add_argument(name, help=text, **more)


def _checks(commands: Commands) -> None:
    validate = _command(commands, "validate", checks.validate, "設定を検証する")
    _flag(validate, "--strict", "仮の値が残っていたら失敗にする（デプロイ前に使う）")

    docs = _group(commands, "docs", "文書を検証・更新する")
    _command(docs, "check", checks.docs_check, "文書を検証する")
    _command(docs, "generate", checks.docs_generate, "自動生成ブロックを更新する")
    _command(
        docs,
        "translations",
        checks.docs_translations,
        "英語版がない文書と、訳が古い文書を出す。あれば 1 を返す",
    )
    translated = _command(
        docs,
        "translated",
        checks.docs_translated,
        "訳を直した英語版に、いまの日本語の本文のハッシュを書く",
    )
    _option(translated, "files", "英語版の文書（*.en.md）", nargs="+", type=Path)

    terraform = _group(commands, "terraform", "Terraform を検査する")
    _command(terraform, "check", checks.terraform_check, "書式、構文、tflint を実行する")

    lib = _group(commands, "lib", "lib/（ALZ プロバイダー用のライブラリ）")
    _command(lib, "generate", checks.lib_generate, "アーキテクチャ定義を、設定から作り直す")

    versions = _group(commands, "versions", "固定しているバージョン")
    _command(
        versions, "check", checks.versions_check, "最新版との差を表示する。差があれば 1 を返す"
    )
    _command(versions, "update", checks.versions_update, "最新版に書き換える")

    models = _group(commands, "models", "エージェントのモデル")
    _command(
        models,
        "check",
        checks.models_check,
        "新しい版、後継、廃止の予定、単価の違いを表示する。あれば 1 を返す",
    )


def _seed(commands: Commands) -> None:
    seed = _group(commands, "seed", "パイプラインの土台を人の権限で作る")
    plan = _command(seed, "plan", operations.seed_plan, "何が変わるかを表示する（読み取りだけ）")
    apply = _command(seed, "apply", operations.seed_apply, "実行する")
    for command in (plan, apply):
        _option(
            command,
            "--billing-scope",
            "払い出しで新しく作るサブスクリプションの請求先（請求セクションか登録アカウントの "
            "ID）。Azure に控えるので、変えるときだけ付ける",
            metavar="ID",
        )
    remove = _command(
        seed,
        "remove",
        operations.seed_remove,
        "種まきとポータルを、全部消す。基盤を「残すものも消す」で削除した後に使う",
    )
    _option(
        remove,
        "--confirm",
        "本当に消すときだけ付ける。最上位の管理グループの ID（root_id）。"
        "付けないと、消すものを表示するだけ",
        metavar="ID",
    )
    _flag(remove, "--leave", "基盤のもの（消せないログの保管など）が残っていても、残したまま進む")


def _policy(commands: Commands) -> None:
    policy = _group(commands, "policy", "ポリシーの運用")
    remediate = _command(
        policy,
        "remediate",
        operations.policy_remediate,
        "自動修復型のポリシーに非準拠のリソースを、修復タスクで直す",
    )
    _flag(remediate, "--skip-evaluation", "ポリシーの評価をやり直さずに、いまの結果を使う")
    _command(
        policy,
        "exemptions",
        checks.policy_exemptions,
        "期限が近いか、過ぎた適用除外を表示する。あれば 1 を返す",
    )

    amba = _command(
        _group(commands, "amba", "AMBA（Azure Monitor Baseline Alerts）"),
        "cleanup",
        operations.amba_cleanup,
        "AMBA のポリシーが作ったアラートのルールを消す（無効にしたときと、基盤の削除のとき）",
    )
    _flag(amba, "--destroy", "基盤の削除。amba が有効でも、すべて消す")
    _flag(amba, "--dry-run", "消すものを表示するだけ")
    _flag(amba, "--github-output", "消すものがあるかを、GitHub Actions の出力（needed）に書く")

    monitoring = _command(
        _group(commands, "vm-monitoring", "仮想マシンの監視（VM Insights、変更履歴）"),
        "cleanup",
        operations.vm_monitoring_cleanup,
        "無効にした機能の、仮想マシンとデータ収集ルールの関連付けを消す（基盤の削除では、すべて）",
    )
    _flag(monitoring, "--destroy", "基盤の削除。有効な機能のものも、すべて消す")
    _flag(monitoring, "--dry-run", "消すものを表示するだけ")
    _flag(
        monitoring, "--github-output", "消すものがあるかを、GitHub Actions の出力（needed）に書く"
    )


def _pipeline_steps(commands: Commands) -> None:
    capacity = _group(
        commands, "capacity", "データの一式（Microsoft Fabric）の容量を、適用のあいだだけ動かす"
    )
    wake = _command(
        capacity, "wake", operations.capacity_wake, "適用に要るなら、止まっている容量を動かす"
    )
    _option(wake, "instance", "払い出しの名前")
    _option(wake, "--plan-json", "適用する plan", type=Path, required=True)
    _flag(
        wake,
        "--github-output",
        "適用の後に止める容量の ID を、GitHub Actions の出力（woken）に書く",
    )
    sleep = _command(
        capacity, "sleep", operations.capacity_sleep, "適用のために動かした容量を止める"
    )
    _option(sleep, "capacity", "容量のリソース ID")

    leftovers = _command(
        commands,
        "leftovers",
        operations.leftovers,
        "基盤の削除と、払い出しの取り消しで、Terraform では消えないものを消す",
    )
    _option(
        leftovers,
        "when",
        "before: スタックを消す前（ログの書き出し先の保持の設定）。"
        "after: 消した後（Defender が残すものと、払い出しのタグ）",
        choices=("before", "after"),
    )
    _option(leftovers, "stack", "スタックの名前")
    _option(leftovers, "--instance", "払い出しの名前", default="")
    _flag(
        leftovers,
        "--destroy",
        "after: 基盤の削除。付けないと、取り消した払い出しのものだけを消す",
    )
    _flag(leftovers, "--dry-run", "消すものを表示するだけ")
    _flag(
        leftovers,
        "--github-output",
        "消すものの有無（needed）と、ロックの有無（locked）を、GitHub Actions の出力に書く",
    )

    detach = _command(
        commands,
        "detach",
        operations.detach,
        "費用のかかる部品を外す前に、使っている側から手放す（ADR-0047）",
    )
    _option(
        detach,
        "target",
        "手放す側（policy は governance、landing-zones は vending、connectivity は同名の ID）",
        choices=("policy", "landing-zones", "connectivity"),
    )
    _flag(detach, "--destroy", "基盤ごと消すとき（connectivity だけ）")
    _flag(detach, "--dry-run", "手放すものを表示するだけ（読み取りの ID で）")
    _flag(detach, "--github-output", "手放すものがあるかを、GitHub Actions の出力 needed に書く")


def _databricks(commands: Commands) -> None:
    databricks = _group(
        commands,
        "databricks",
        "Databricks の一式を作る適用で、会社のアカウントを使えるまで待つ。"
        "標準入力から、払い出しの state（terraform state pull）を読む（remove-gone-groups のほか）",
    )
    for name, handler, text in (
        ("step", operations.databricks_step, "適用の前にすること"),
        ("account", operations.databricks_account, "会社のアカウントの ID"),
        (
            "wait-account",
            operations.databricks_wait_account,
            "パイプラインの ID が、アカウントの管理者になるまで待つ",
        ),
        (
            "wait-workspace",
            operations.databricks_wait_workspace,
            "通信の決まりが、ワークスペースに行き渡るまで待つ",
        ),
        (
            "tainted",
            operations.databricks_tainted,
            "作りかけの印が付いたもの（作った直後の読み取りを断られたもの）のアドレス",
        ),
    ):
        _option(_command(databricks, name, handler, text), "instance", "払い出しの名前")
    for name, handler, text in (
        (
            "remove-gone-groups",
            operations.databricks_remove_gone_groups,
            "使うチームのグループのうち、もう Entra ID にないものを、"
            "会社のアカウントから外す（同じ名前で作り直したチームのため）",
        ),
        (
            "remove-policies",
            operations.databricks_remove_policies,
            "一式を消した後に、残った通信の決まりを消す",
        ),
    ):
        command = _command(databricks, name, handler, text)
        _option(command, "instance", "払い出しの名前")
        _option(command, "--account", "会社のアカウントの ID", default="")


def _ci(commands: Commands) -> None:
    _command(commands, "ready", ci.ready, "初期設定が済んでいれば ready=true、まだなら ready=false")
    env = _command(commands, "env", ci.env, "サインインに使う環境変数を KEY=VALUE で出す")
    _option(env, "--client-id", "使う ID のクライアント ID（既定は plan 用の ID）")
    client_id = _command(commands, "client-id", ci.client_id, "CI 用の ID のクライアント ID を読む")
    _option(client_id, "identity", "ID の名前（GitHub の環境名と同じ）")
    backend = _command(commands, "backend", ci.backend, "state の置き場所を出す")
    state_exists = _command(
        commands, "state-exists", ci.state_exists, "state があれば true、なければ false"
    )
    for command in (backend, state_exists):
        _option(command, "stack", "スタックの名前")
        _option(command, "--instance", "払い出しの名前（払い出しのスタックだけ）")

    landing_zone_mode = _command(
        commands,
        "landing-zone-mode",
        ci.landing_zone_mode,
        "基盤のパイプラインが今回の実行で何をするかを決める",
    )
    vending_mode = _command(
        commands,
        "vending-mode",
        ci.vending_mode,
        "払い出しのパイプラインが今回の実行で何をするかを決める",
    )
    for command in (landing_zone_mode, vending_mode):
        _option(command, "--event", "起動のきっかけ（github.event_name）", required=True)
        _option(command, "--ref", "ブランチ（github.ref）", required=True)
    _option(landing_zone_mode, "--action", "手動で選んだ操作（plan、deploy、destroy）", default="")
    _option(landing_zone_mode, "--confirm", "削除の確認の入力", default="")
    _command(
        commands,
        "platform-deployed",
        ci.platform_deployed,
        "基盤（払い出しの直前のスタックまで）がデプロイ済みなら true",
    )
    landing_zones = _command(
        commands,
        "landing-zones",
        ci.landing_zones,
        "パイプラインが扱う払い出しの名前を JSON で出す",
    )
    _option(
        landing_zones,
        "--changed-from",
        "このコミットから後に定義が変わった払い出しだけにする（払い出しのパイプライン用）",
    )
    new_subscription = _command(
        commands,
        "new-subscription",
        ci.new_subscription,
        "払い出しの適用の前にすることを出す: none、create（先に作る）、created（作ってある）",
    )
    _option(new_subscription, "instance", "払い出しの名前")
    _flag(new_subscription, "--wait", "作ったサブスクリプションで、権限が効くまで待つ")
    _flag(new_subscription, "--settle", "この実行で作った。確かめる前に、少し置く")

    annotate = _command(
        commands,
        "annotate-terraform",
        ci.annotate_terraform,
        "Terraform の出力のエラーを、GitHub Actions の注釈（::error::）で出す",
    )
    _option(annotate, "file", "Terraform の標準エラーを書いたファイル", type=Path)
    _option(annotate, "--title", "注釈の見出し", required=True)
    reapply = _command(
        commands,
        "reapply",
        ci.reapply,
        "Terraform のコマンドを動かし、待てば通る失敗（反映待ち）のときは、やり直す",
    )
    _flag(reapply, "--always", "ほかの失敗でも、2 回までやり直す")
    _option(reapply, "--again", "やり直しで、代わりに動かすコマンド", default="")
    _option(reapply, "run", "動かすコマンド（-- の後に書く）", nargs="+")

    _command(commands, "portal-url", ci.portal_url, "ポータルの URL を出す")
    agents_changed = _command(
        commands,
        "agents-changed",
        ci.agents_changed,
        "エージェントの振る舞いを変えうるものが変わったかを、true か false で出す",
    )
    _option(agents_changed, "--changed-from", "比べるコミット", required=True)
    release = _group(commands, "release", "ポータルの配布物")
    build = _command(release, "build", ci.release_build, "配布物を作る")
    _option(build, "file", "作るファイル（.tar.gz）", type=Path)
    upload = _command(
        release, "upload", ci.release_upload, "配布物をストレージに置き、古いものを消す"
    )
    _option(upload, "name", "配布物の名前（コミット ID）")
    _option(upload, "file", "置くファイル", type=Path)
    evaluation = _command(
        release,
        "evaluation",
        ci.release_evaluation,
        "エージェントの評価の結果を置く（ポータルの管理の画面が読む）",
    )
    _option(evaluation, "file", "結果のファイル（JSON）", type=Path)
