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
uv run alzkit databricks step <払い出し>  Databricks の、適用の前にすること
uv run alzkit databricks account <払い出し>  会社の Databricks のアカウントの ID
uv run alzkit databricks wait-account <払い出し>  会社のアカウントを使えるまで待つ
uv run alzkit databricks wait-workspace <払い出し>  ワークスペースを使えるまで待つ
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

import sys

from alzkit import annotations
from alzkit.cli import arguments
from alzkit.paths import RepoPaths, find_repo_root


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
    args = arguments.parser(__doc__.splitlines()[0]).parse_args(argv)
    paths = RepoPaths(args.root.resolve() if args.root else find_repo_root())
    return args.handler(paths, args)


if __name__ == "__main__":
    sys.exit(main())
