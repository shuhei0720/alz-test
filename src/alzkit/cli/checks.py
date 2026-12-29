"""設定、文書、Terraform、固定したバージョンの検査。"""

from __future__ import annotations

import argparse
import sys

from alzkit import annotations, config, docs, exemptions, library, terraform, versions
from alzkit.paths import RepoPaths
from alzkit.problems import Problem, has_errors
from alzkit.validate import validate_config


def validate(paths: RepoPaths, args: argparse.Namespace) -> int:
    return report(validate_config(paths, strict=args.strict), "設定に問題はありません")


def terraform_check(paths: RepoPaths, args: argparse.Namespace) -> int:
    return terraform.check(paths)


def lib_generate(paths: RepoPaths, args: argparse.Namespace) -> int:
    changed = library.generate(paths)
    for path in changed:
        print(f"更新: {paths.relative(path)}")
    print(f"{len(changed)} 件を更新しました" if changed else "lib/ のアーキテクチャ定義は最新です")
    return 0


def docs_check(paths: RepoPaths, args: argparse.Namespace) -> int:
    return report(docs.check_documents(paths), "文書に問題はありません")


def docs_generate(paths: RepoPaths, args: argparse.Namespace) -> int:
    changed, problems = docs.write_generated(paths)
    for path in changed:
        print(f"更新: {paths.relative(path)}")
    done = "自動生成ブロックを更新しました" if changed else "自動生成ブロックは最新です"
    return report(problems, done)


def docs_translated(paths: RepoPaths, args: argparse.Namespace) -> int:
    problems = [
        problem for path in args.files for problem in docs.mark_translated(paths, path.resolve())
    ]
    return report(problems, f"{len(args.files)} 件の英語版のハッシュを書き直しました")


def docs_translations(paths: RepoPaths, args: argparse.Namespace) -> int:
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


def policy_exemptions(paths: RepoPaths, args: argparse.Namespace) -> int:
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


def versions_check(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _versions(paths, update=False)


def versions_update(paths: RepoPaths, args: argparse.Namespace) -> int:
    return _versions(paths, update=True)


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


def models_check(paths: RepoPaths, args: argparse.Namespace) -> int:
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


def report(problems: list[Problem], ok_message: str) -> int:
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
