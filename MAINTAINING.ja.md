# メンテナンスのしかた

[English](MAINTAINING.md)

このリポジトリを最新に保つ方法と、外で何かが変わったときにすること。
運用の設計の全体（自動で動くもの、人に残る作業、通知ごとの対応）は [OPS-003](docs/operations/OPS-003-operations.md) にある。
このページは、メンテナー向けの短い版。

## 古くなったことの知らせ

| 対象 | 知らせ方 | すること |
|:--|:--|:--|
| GitHub Actions、Python と npm のパッケージ、Terraform のプロバイダー | Dependabot の PR（週 1 回） | 検査が通っていればマージする |
| `.tf` の Azure の API の版、ALZ と AMBA のライブラリ、Terraform、uv、TFLint | `updates` の Issue（週 1 回、`alzkit versions check`） | `uv run alzkit versions update` を実行して PR を出す |
| エージェントのモデル（新しい版、後継、廃止、単価） | `agent-models` の Issue（週 1 回、`alzkit models check`） | `config/agents.yaml` を直す。ポータルのパイプラインが、配る前に評価する |
| 英語版がない文書、日本語版に遅れた英語版 | `translations` の Issue（週 1 回、`alzkit docs translations`） | `.en.md` を直して `uv run alzkit docs translated <ファイル>` を実行する（[ADR-0048](docs/adr/ADR-0048-bilingual-documents-and-portal.md)） |
| 設定と Azure の差分 | `landing-zone-drift` の Issue（毎日） | 実行の記録の plan を読む。変更は PR で行うよう伝える |
| apply、修復、実環境テストの失敗（自動のやり直しの後も残ったもの） | `landing-zone-failure` / `vending-failure` / `portal-failure` の Issue | 実行の記録を読む。一時的な失敗ならやり直し、設定の誤りなら PR で直す |

GitHub は、60 日間リポジトリに動きがないと、定期実行を止める。止まったら、Actions の画面で有効に戻す。

## 変更する

1. `main` からブランチを作り、PR を出す。「Static checks」の合格が要る。変更が触れるスタックの plan が、PR で動く。
2. マージする。パイプラインは、検証用の階層に先に適用して、実環境テストを通してから、本番に適用する
   （[ADR-0027](docs/adr/ADR-0027-canary-first.md)）。
3. 設計を変える判断は、`docs/adr/` に新しい ADR として残す（形式は、最新のものを写す）。
4. 利用者か運用者が気づく変更は、[CHANGELOG.md](CHANGELOG.md) の **Unreleased** に 1 行足す。

## 選べるリージョンを足す

初期設定と設定の検証は、`src/alzkit/config.py` の `VERIFIED_REGIONS`（主リージョン → 2 つ目）にある組だけを通す。
Azure が断る理由（提供していないサービス、ゾーンの制限）は、リージョンごとに違い、plan では分からないため。足すときは:

1. その組で、初期設定、基盤のデプロイ（`production` の構成。費用の高いネットワークの部品は、外してよい）、
   基盤の削除、常設部分の削除を、実物で 1 回ずつ通す。
2. 通ったら、`VERIFIED_REGIONS` に 1 行足す。短縮名は、`config/private-dns-zones.yaml` の表から決まる。
   足した組は、組み合わせの plan（`tests/combinations`）が、次の変更から自動で回す。

## Azure Landing Zones のライブラリを上げる

ALZ と AMBA のライブラリの参照は固定している。`alzkit versions update` で上げたら:

- `policy` と `policy-canary` の plan に、増える・消える定義と割り当てが出る
- `config/policy.yaml` で使う割り当ての名前が、ライブラリにあること。なければ plan が失敗する
- ライブラリのリリースノートで、名前が変わった・廃止された割り当てを確かめ、`lib/` の上書きを直す

## リリース

リリース用のブランチはない。リリースは `main` のタグ（`vYYYY.MM.DD`）で、変更履歴の **Unreleased** を
その版の下に移す。タグは人のための目印で、デプロイの手順ではない（デプロイされるのは `main`）。
