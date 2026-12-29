# 貢献のしかた

[English](CONTRIBUTING.md)

このリポジトリは、Azure のランディングゾーンを Terraform で作り、その上でセルフサービスポータルを動かす。
Issue と PR を歓迎する。

参加する人は、[行動規範](CODE_OF_CONDUCT.md)に従う。セキュリティの問題は、[SECURITY.ja.md](SECURITY.ja.md) の
とおり、非公開で報告する。

## 始める前に

- 不具合は、Issue の「Bug report」のフォームで報告する。大きな変更は、先に「Feature request」を出し、
  コードを書く前に設計をすり合わせる。
- [docs/](docs/README.md) の設計書を読む。設計判断とその理由は、[docs/adr/](docs/adr/) に ADR として残っている。
  ADR に反する変更には、新しい ADR が要る。
- 文書、コードのコメント、コミットメッセージの正本は日本語。英語で書いてもよい（メンテナーが訳す）。
  文書の英語版は、日本語版に合わせて保つ（[文書](#文書)）。

## 準備

| ツール | 版 | 使い道 |
|:--|:--|:--|
| [uv](https://docs.astral.sh/uv/) | 最新 | Python 3.13 と、Python のツールすべて（`uv sync`） |
| [Terraform](https://developer.hashicorp.com/terraform/install) | 1.17 | `stacks/` のスタック |
| [TFLint](https://github.com/terraform-linters/tflint) | 最新 | Terraform の検査（`uv run alzkit terraform check`） |
| [Node.js](https://nodejs.org/) | 26（`portal/.node-version`） | `portal/` のポータルの画面 |

```bash
uv sync
```

```bash
cd portal && npm ci
```

ほとんどの変更は、Azure のサブスクリプションなしで進められる。ポータルは、Azure にも GitHub にもつながずに、
見本のデータで動かせる。画面を一度ビルドして起動し、<http://127.0.0.1:8000> を開く。

```bash
(cd portal && npm run build)
```

```bash
uv run alzportal --demo
```

画面の上の帯で、見る人（利用者、基盤管理者など）と、基盤の状態を切り替えられる。

## 検査

CI（`.github/workflows/ci.yaml` と `portal.yaml`）と同じ検査。PR を出す前に、変更に合うものを実行する。

```bash
uv run ruff format --check . && uv run ruff check .
```

```bash
uv run alzkit validate --strict
```

```bash
uv run alzkit docs generate && uv run alzkit docs check
```

```bash
uv run pytest tests/unit
```

```bash
uv run alzkit terraform check
```

スタック、モジュール、スキーマ、設定を読むコードを変えたら、基盤の設定で選べる組み合わせを、全部 plan する
（Azure には接続しない。数分かかる。1 つだけなら `-k` で選ぶ）。

```bash
uv run pytest tests/combinations
```

```bash
cd portal && npm run check && npm run build
```

```bash
uv run --group e2e playwright install chromium
```

```bash
uv run --group e2e pytest tests/e2e
```

`tests/plan`（Terraform の plan の検査）と `tests/spec`（Azure の実環境テスト）は、Azure へのアクセスが要るので、
パイプラインで動く。[ADR-0007](docs/adr/ADR-0007-testing.md) を参照。

## PR

- 1 つの PR に 1 つの話題。文書とテストの更新も、同じ PR に入れる。
- `main` は保護されている。PR と、「Static checks」のジョブの合格が要る。
- フォークからの PR には、Azure の資格情報を渡さない。plan と実環境テストは、メンテナーが変更をこの
  リポジトリのブランチに取り込んでから動く。
- コミットメッセージは、[Conventional Commits](https://www.conventionalcommits.org/ja/) の接頭辞
  （`feat:`、`fix:`、`docs:`、`chore:`、`test:`、`refactor:`）に、日本語か英語の要約を続ける。
- GitHub Actions は、コミットの SHA で固定し、版をコメントに書く（`uses: owner/action@<sha> # vX.Y.Z`）。
- シークレット、個人の情報、実際の請求の ID をコミットしない。見本のデータは、`contoso.example`、
  `example.com`、文書用の IP アドレスの範囲を使う。

## 文書

- 文書は `docs/` に置き、先頭に見出し情報（`id`、`title`、`status`、`updated`）を書く。ファイル名は ID で始める
  （`ADR-0042-...md`）。
- `<!-- generated:... -->` の印がある表は、生成したもの。元（設定、スキーマ、見出し情報）を直して、
  `uv run alzkit docs generate` を実行する。
- 正本は日本語のファイル。英語版はその隣に置き（`X.md` → `X.en.md`）、どの版の日本語を訳したかを
  `source_hash` に記録する（[ADR-0048](docs/adr/ADR-0048-bilingual-documents-and-portal.md)）。
  英語版がない文書は `uv run alzkit docs check` が失敗にし、訳が古くなったものは注意として知らせる。
- 日本語の文書を変えたら、英語版も直して `uv run alzkit docs translated docs/<場所>/X.en.md` を実行するか、
  メンテナーに任せる（週 1 回の更新の確認が、古くなった訳を `translations` の Issue にまとめる。
  `uv run alzkit docs translations` で同じ一覧が出る）。
- 用語は、文書でもポータルでも、ADR-0048 の用語の訳に合わせる。
- コードを抜き出して載せるときは、コードブロックの直後に `（[名前](パス) の 3〜11 行目）` と書く。
  `uv run alzkit docs check` が、そのファイルのその行と同じかを確かめ、ずれたらいまの行番号を教える
  （英語版は、元と行番号だけを日本語版と比べる）。
  申請で書き換わるファイル（`config/settings.yaml`、`config/landing-zones/`、`config/teams/`）は、行番号を付けずに
  `（[名前](パス) から）` と書く。申請の PR では、文書を一緒に直せないため。

## 最新に保つ

依存、Azure の API の版、Azure Landing Zones のライブラリ、モデルの確かめ方と更新のしかたは、
[MAINTAINING.ja.md](MAINTAINING.ja.md) にある。

## ライセンス

貢献したものは、[MIT ライセンス](LICENSE)で提供することに同意したものとする。
