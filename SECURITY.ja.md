# セキュリティ

[English](SECURITY.md)

## 対象の版

`main` の最新のコミットだけを対象にする。リリース用のブランチはない。修正は `main` に入り、
パイプラインで環境に反映する（[OPS-002](docs/operations/OPS-002-landing-zone-lifecycle.md)）。

## 脆弱性を報告する

セキュリティの問題は、**公開の Issue にしない**。

GitHub の非公開の報告を使う:
[Security → Report a vulnerability](https://github.com/shuhei0720/alz-platform/security/advisories/new)。
影響を受けるもの（ファイル、スタック、ワークフロー、ポータルの画面）、再現の手順、想定される影響を書く。

最初の返事は 7 日以内に出す。問題が確かめられたら、アドバイザリーの非公開のフォークで直し、`main` に
入れてから、アドバイザリーを公開する。報告した人の名前を載せる（望まない場合は載せない）。

## 対象の範囲

対象:

- Terraform のスタックとモジュール（`stacks/`、`modules/`、`lib/`）と、それらが与える ID と権限
- GitHub Actions のワークフロー（`.github/`）。フォークからの PR が触れられる範囲を含む
- セルフサービスポータル（`src/alzportal/`、`portal/`）: サインイン、権限、申請の扱い、エージェント
- `src/alzkit/` のツールと、初期設定（`src/alzsetup/`、`portal/site/`）

対象外:

- Azure のテナントの所有者や、リポジトリの管理者が、すでに乗っ取られていることを前提にするもの
- `config/` の値（テナントとサブスクリプションの ID は、意図して公開している。
  [ADR-0001](docs/adr/ADR-0001-public-repository.md)）
- Azure、GitHub、外部のパッケージそのものの脆弱性。それぞれの提供元に報告する。
  依存の更新は Dependabot が追う

## 被害を小さくする設計

- シークレットを持たない。Azure には、マネージド ID と GitHub の OIDC でサインインする
  （[ADR-0010](docs/adr/ADR-0010-no-secrets.md)）。
- Azure を変更できる ID は、`main` の内容で動くジョブだけを信頼する
  （[ADR-0034](docs/adr/ADR-0034-apply-identities-trust-only-main.md)）。
- ポータルは、基盤や払い出しを直接変更しない。変更はすべて PR になる
  （[ADR-0009](docs/adr/ADR-0009-portal-requests-become-pull-requests.md)）。直接行うのは、Entra ID の
  チームのメンバーの足し引きと、承認されたアカウントの作成だけ。
