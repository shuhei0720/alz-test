# alz-platform

[![CI](https://github.com/shuhei0720/alz-platform/actions/workflows/ci.yaml/badge.svg)](https://github.com/shuhei0720/alz-platform/actions/workflows/ci.yaml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[English](README.md) | 日本語

Azure の基盤（管理グループ、ポリシー、共有ネットワーク、ログ基盤）を Terraform で構築・運用し、
社内の利用者がセルフサービスで Azure を使い始められるようにするためのリポジトリ。

セルフサービスポータルと、パイプラインの土台（state、CI 用の ID）は常設部分として基盤の外に置き、
基盤のデプロイ、変更、削除は、ポータルの管理者用の画面から行う。

ポータルでできることは、[紹介ページ](https://shuhei0720.github.io/alz-platform/)に、実際の画面の動きでまとめてある。
画面は、見本のデータ（架空の人と会社）でポータルを動かして撮ったもの。

<p>
  <img src="portal/public/media/consult.gif" width="49%" alt="構成の相談: 作りたいものを伝えると、エージェントが推奨の構成と月額の目安を出す">
  <img src="portal/public/media/request.gif" width="49%" alt="申請と承認: 利用者が申請し、基盤管理者が承認すると、パイプラインが Azure に反映する">
</p>

## 始め方

自分のテナントに、ポータルを作る。手元の道具は要らない。

**[紹介ページ](https://shuhei0720.github.io/alz-platform/)を開き、「はじめる」を押す。** スマートフォンでもできる。

1. 自分のリポジトリを作り、GitHub とつなぐ。
2. 画面に出たコードを Microsoft の画面に入れて、Azure にサインインする。
3. 設定を決めて「実行する」を押す（ここまでの操作は 10 分ほど、その後の自動の作業は 1 時間ほど）。
4. ポータルができる。基盤の構成（`free` か `production`）を選び、「基盤をデプロイする」を押す。
   これ以降の操作は、全部ポータルで行う。

![初期設定の画面: GitHub とつなぎ、サインインし、設定を選んで実行すると、ポータルができる](portal/public/media/setup.gif)

要るもの: グローバル管理者のアカウント、サブスクリプション 4 つ、GitHub のアカウント。
ポータルまでの費用は、月に数ドル（基盤をデプロイした後の費用は「[設定](#設定)」にある）。
使うのをやめるときは、ポータルで基盤を削除してから、GitHub Actions の「Setup」で残りを全部消す。
手順の詳しい説明は[初期設定の手順](docs/operations/OPS-001-initial-setup.md)にある。

## 特長

- **Terraform と、公式のプロバイダーだけ**: Microsoft の `azapi`、`alz`、`msgraph`、`fabric` と、Databricks の `databricks`。外部のモジュールは使わない。
- **2 つのプロファイル**: `free` は、費用のかかる部品を外す。費用のかからない設定（ポリシーの強制を含む）は、
  `production` と同じ。部品は、1 つずつ切り替えることもできる。
- **検証用の階層を先に通す**: 管理グループの階層とポリシーの変更は、検証用の階層に適用し、
  その実環境テストを通ってから、本番に届く。
- **シークレットを使わない**: Azure には、マネージド ID と GitHub の OIDC でつなぐ。
  Azure を変更できる ID は、`main` の内容で動くジョブだけを信頼する。
- **セルフサービスポータル**: 申請は PR になり、承認でマージされ、パイプラインが適用する。
  台帳、費用・セキュリティ・準拠のダッシュボード、IP アドレスの管理、通知、3 つのエージェント
  （構成の相談、問い合わせ、管理者の調査）がある。
- **AI・データ・Databricks も申請で**: Microsoft Foundry、Microsoft Fabric、Databricks を、閉域で、すぐ使える形で作る。
  会社で 1 つを共有することも、サブスクリプション専用にすることもできる。
- **失敗しても、続きから**: デプロイ、削除、申請の適用が途中で失敗すると、パイプラインが、待ってから続きをやり直す。
  それでも通らなければ、理由と次にすることを、ポータルに出す。
- **どの層にもテスト**: 単体テスト、Terraform の plan の検査、Azure を直接読む実環境テスト、
  ポータルの画面のテスト、エージェントの評価。

## いまの状態

文書に書いたものは、すべて作り終え、2026 年 12 月に実環境で動かして確かめた。

| 内容 | 実環境で確かめたこと |
|:--|:--|
| 紹介ページからポータルまでの初期設定 | `free` と `production` の両方を、手で操作して |
| 基盤を、何もない状態からデプロイする | `free` と `production` |
| 構成の切り替え | `free` → `production` → `free`（[ADR-0047](docs/adr/ADR-0047-detach-before-removal.md)）と、ファイアウォールの SKU |
| ポータルでの申請 | 既存と、新しく作るサブスクリプションの払い出し、変更、取り消し、廃止、チーム、AI・データ・Databricks |
| 基盤の削除と、常設部分の片付け | `free` と `production` で、残りがなくなるまで |

まだ確かめていないことと、いまの扱いは、[要件定義書の 8 章](docs/requirements/REQ-001-requirements.md)にある。

## 文書

要件、設計、設計判断の理由は [docs/](docs/README.md) にある。文書は日本語で書き、同じ場所に英語版（`*.en.md`）を置く。
日本語版より古くなった英語版は、ポータルに印が出て、毎週の確認で知らされる（[CONTRIBUTING.md](CONTRIBUTING.md#documents)）。
最初に読むなら次の 5 つ。

- [要件定義書](docs/requirements/REQ-001-requirements.md)
- [基本設計書](docs/design/DES-001-architecture.md)
- [初期設定の手順](docs/operations/OPS-001-initial-setup.md)
- [基盤のデプロイと削除の手順](docs/operations/OPS-002-landing-zone-lifecycle.md)
- [運用設計（自動で動くものと、人に残る作業）](docs/operations/OPS-003-operations.md)

## 構成

ディレクトリごとの内容は、[基本設計書の 2 章](docs/design/DES-001-architecture.md)にある。

| ディレクトリ | 内容 |
|:--|:--|
| `stacks/` | Terraform のルートモジュール。信頼の境界（state と ID）ごとに 1 つ |
| `modules/` | 共通の Terraform モジュール |
| `lib/` | Azure Landing Zones のライブラリへの上書きと、カスタムのポリシー |
| `config/` | 基盤全体への入力と、払い出し・チームごとの定義 |
| `schemas/` | 設定の JSON スキーマ |
| `src/alzkit/` | Python の道具（種まき、検証、パイプラインの補助、文書の管理） |
| `src/alzportal/`、`portal/` | セルフサービスポータル。API（FastAPI）と画面（React）。紹介ページと初期設定の画面（`portal/site/`） |
| `src/alzsetup/` | 初期設定の作業。利用者のリポジトリの GitHub Actions で動く |
| `tests/` | 単体テスト、plan の検査、実環境テスト、画面のテスト、エージェントの評価 |
| `docs/` | 要件、設計、ADR、運用、利用者ガイド |

## 設定

基盤全体の入力は、2 つのファイルに書く。リポジトリを公開しているので、ここに書いた ID とメールアドレスは誰でも読める。

| ファイル | 書くこと | 変え方 |
|:--|:--|:--|
| `config/platform.yaml` | テナント、基盤用と常設部分用のサブスクリプション、リポジトリ、サブスクリプションを新しく作れるか | 初期設定の画面。後からは PR と、種まきのやり直し |
| `config/settings.yaml` | リージョンとアドレス空間、アドレスの予約、予算、通知先、定期通知、共通タグ、ファイアウォールの共通ルール、エージェントの上限、基盤の構成（プロファイルと切り替え項目）など | ポータルの申請（PR でも変えられる） |

プロファイルは 2 つある。違うのは、費用のかかる部品だけ。ポリシーの強制など、費用のかからない設定は同じにしている。
どちらかを選んだうえで、部品の有無や SKU を、項目ごとに変えられる（ポータルの「管理」→「基盤の構成を変える」）。
部品ごとの違いは[基本設計書の 3 章](docs/design/DES-001-architecture.md)にある。

| プロファイル | 内容 | 月額の目安（2026 年 12 月の定価） |
|:--|:--|:--|
| `free` | 費用のかかる部品（Azure Firewall、ゲートウェイ、Bastion など）を置かない | 約 65〜75 ドルと、払い出し 1 件あたり約 5 ドル（VNet つきなら約 20 ドル） |
| `production` | すべての部品を置く | 約 8,200 ドル（リージョン 2 つ）と、ログの従量分 |

## 検査とテスト

必要なもの: [uv](https://docs.astral.sh/uv/)、Terraform 1.17 以上、[TFLint](https://github.com/terraform-linters/tflint)（なくても動くが、その検査は飛ばす）。

```bash
uv sync
```

```bash
uv run ruff format --check . && uv run ruff check .
```

```bash
uv run alzkit validate --strict
```

```bash
uv run alzkit docs check
```

```bash
uv run pytest
```

```bash
uv run alzkit terraform check
```

```bash
uv run pytest tests/combinations
```

最後のコマンドは、基盤の設定で選べる組み合わせを、全部 plan する（Azure には接続しない。数分かかる）。

CI（`.github/workflows/ci.yaml`）は、同じコマンドに加えてワークフロー自体の検査（actionlint、zizmor）を実行する。

固定しているバージョン（Azure の API、ALZ ライブラリ、Terraform、uv、TFLint）を最新版と比べる。差があれば、書き換える。

```bash
uv run alzkit versions check
```

```bash
uv run alzkit versions update
```

Azure に接続するもの:

```bash
uv run alzkit seed plan
```

```bash
uv run pytest tests/plan --plan-json tfplan.json --stack bootstrap
```

```bash
uv run pytest tests/spec --live
```

- `validate --strict` は、仮の値（`00000000-...` の ID、`example.invalid` のアドレス）が残っていると失敗する。
- `seed plan` は、初期構築（種まき）で作成・変更するものを、読み取りだけで表示する。
- `tests/plan` は、`terraform show -json` の出力を検査する。パイプラインが plan のたびに実行する。
- `tests/spec --live` は、設定したテナントに読み取りで接続する。`--live` を付けなければ接続しない。
  基盤を削除した後の検査（`test_destroyed.py`）は、`--after-destroy` を付けたときだけ実行する。

## ポータル

セルフサービスポータルは、API（`src/alzportal/`、Python）と画面（`portal/`、React）でできている。
設計は[詳細設計書（ポータル）](docs/design/DES-007-portal.md)にある。

手元では、見本のデータで動かせる。Azure にも GitHub にもつながない。必要なもの: Node.js 26。

```bash
(cd portal && npm ci && npm run build)
```

```bash
uv run alzportal --demo
```

<http://127.0.0.1:8000> を開く。画面の上の帯で、見る人（利用者、基盤管理者など）と、基盤の状態を切り替えられる。

画面を直すときは、API を上のコマンドで動かしたまま、画面だけを開発用に起動する（<http://127.0.0.1:5173>）。

```bash
(cd portal && npm run dev)
```

検査と、画面を通したテスト（ブラウザーの自動操作）:

```bash
(cd portal && npm run check)
```

```bash
uv run --group e2e playwright install chromium
```

```bash
uv run --group e2e pytest tests/e2e
```

API の単体テスト（`tests/unit/portal/`）は、`uv run pytest` に含まれる。
パイプライン（`.github/workflows/portal.yaml`）は、PR ごとに同じコマンドを実行する。`main` へのマージで、
確かめた画面を入れた配布物を作り、Azure（Container Apps）にデプロイして、デプロイしたポータルを同じように確かめる。
コンテナーイメージは作らない（[ADR-0032](docs/adr/ADR-0032-portal-release-without-registry.md)）。

## コントリビュート

Issue と PR を歓迎する。[CONTRIBUTING.md](CONTRIBUTING.md) と[行動規範](CODE_OF_CONDUCT.md)を見てほしい。
リポジトリを最新に保つ方法は [MAINTAINING.md](MAINTAINING.md) にある。
セキュリティの問題は、[SECURITY.md](SECURITY.md) の方法で、公開せずに知らせてほしい。

## ライセンス

[MIT](LICENSE)
