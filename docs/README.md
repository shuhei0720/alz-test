# 文書

基盤の要件・設計・運用手順と、利用者向けのガイドをここで管理する。
同じ内容を、セルフサービスポータルの「文書」と「学習」でも読める。

## 文書一覧

<!-- generated:index:start -->
| ID | 題名 | 状態 | 更新日 |
|:--|:--|:--|:--|
| ADR-0001 | [リポジトリを公開する](adr/ADR-0001-public-repository.md) | 承認済み | 2026-12-17 |
| ADR-0002 | [Terraform のプロバイダーは azapi だけを使う](adr/ADR-0002-azapi-only.md) | 承認済み | 2026-12-19 |
| ADR-0003 | [スタック、state、ID を信頼境界ごとに分ける](adr/ADR-0003-stacks-and-identities.md) | 承認済み | 2026-12-29 |
| ADR-0004 | [入力は YAML にし、高額な部品はプロファイルで切り替える](adr/ADR-0004-yaml-and-profiles.md) | 承認済み | 2026-12-29 |
| ADR-0005 | [ネットワークを Azure Virtual Network Manager で管理する](adr/ADR-0005-network-manager.md) | 承認済み | 2026-12-19 |
| ADR-0006 | [Private DNS のインターネットへのフォールバックを有効にする](adr/ADR-0006-dns-internet-fallback.md) | 承認済み | 2026-12-29 |
| ADR-0007 | [テストは pytest で書き、実環境テストを先に書く](adr/ADR-0007-testing.md) | 承認済み | 2026-12-29 |
| ADR-0008 | [Terraform 以外のコードは Python で書く](adr/ADR-0008-python.md) | 承認済み | 2026-12-29 |
| ADR-0009 | [ポータルは申請を PR にし、Azure を直接変更しない](adr/ADR-0009-portal-requests-become-pull-requests.md) | 承認済み | 2026-12-29 |
| ADR-0010 | [認証はマネージド ID と OIDC で行い、シークレットを持たない](adr/ADR-0010-no-secrets.md) | 承認済み | 2026-12-17 |
| ADR-0011 | [エージェントが読める範囲を、Azure の権限とポータルの絞り込みで強制する](adr/ADR-0011-agent-read-scope.md) | 承認済み | 2026-12-19 |
| ADR-0012 | [AI ワークロードは既存の管理グループ階層に載せる](adr/ADR-0012-ai-workloads.md) | 承認済み | 2026-12-29 |
| ADR-0013 | [文書はリポジトリで管理し、ポータルで見せる](adr/ADR-0013-documentation.md) | 承認済み | 2026-12-29 |
| ADR-0014 | [常設部分を基盤の外に置き、基盤は作って消せるようにする](adr/ADR-0014-control-plane-outside-landing-zone.md) | 承認済み | 2026-12-29 |
| ADR-0015 | [基盤の費用を、利用者の費用に比例して配賦する](adr/ADR-0015-platform-cost-allocation.md) | 承認済み | 2026-12-29 |
| ADR-0016 | [Defender for Cloud のプランと通知先は Terraform が設定し、適用除外は申請と PR で管理する](adr/ADR-0016-defender-for-cloud.md) | 承認済み | 2026-12-29 |
| ADR-0017 | [費用と準拠のダッシュボード、定期通知は、ポータルが Azure から読んで作る](adr/ADR-0017-dashboards-and-notifications.md) | 承認済み | 2026-12-29 |
| ADR-0018 | [同じ要件を満たせるなら安い方式を選ぶ](adr/ADR-0018-cost-efficiency.md) | 承認済み | 2026-12-29 |
| ADR-0019 | [模擬利用者とサンプルアプリで、申請から利用までを通しで確認する](adr/ADR-0019-mock-users-and-sample-apps.md) | 承認済み | 2026-12-29 |
| ADR-0020 | [構成図は、実環境と実行状況から毎回描く](adr/ADR-0020-live-architecture-diagram.md) | 承認済み | 2026-12-18 |
| ADR-0021 | [管理グループの階層は bootstrap の ID で作り、governance はポリシーだけを扱う](adr/ADR-0021-hierarchy-is-built-by-bootstrap.md) | 承認済み | 2026-12-23 |
| ADR-0022 | [state 用ストレージは、削除ロックではなくポリシーで削除から守る](adr/ADR-0022-state-storage-protected-by-policy.md) | 承認済み | 2026-12-18 |
| ADR-0023 | [リソースプロバイダーは、スタックが宣言して登録する](adr/ADR-0023-resource-providers-declared-per-stack.md) | 承認済み | 2026-12-20 |
| ADR-0024 | [ポリシーは、基盤のリソースの後にデプロイし、先に削除する](adr/ADR-0024-policy-after-platform-resources.md) | 承認済み | 2026-12-20 |
| ADR-0025 | [1 つのリポジトリが 1 つの基盤に対応する。ほかの環境へは、ひな形から写してデプロイする](adr/ADR-0025-one-repository-per-platform.md) | 承認済み | 2026-12-29 |
| ADR-0026 | [払い出しは、1 つのスタックを、払い出しごとに 1 回ずつ実行する](adr/ADR-0026-one-run-per-landing-zone.md) | 承認済み | 2026-12-29 |
| ADR-0027 | [基盤の変更は、検証用の階層に通してから本番に進める](adr/ADR-0027-canary-first.md) | 承認済み | 2026-12-29 |
| ADR-0028 | [パイプラインは、だれの変更かで 2 本に分ける](adr/ADR-0028-pipelines-by-who-changes.md) | 承認済み | 2026-12-29 |
| ADR-0029 | [サブスクリプションごとの設定は、ポリシーの修復ではなく Terraform が置く](adr/ADR-0029-subscription-settings-by-terraform.md) | 承認済み | 2026-12-20 |
| ADR-0030 | [サービス別のガードレールは、どちらのプロファイルでも強制する](adr/ADR-0030-service-guardrails.md) | 承認済み | 2026-12-19 |
| ADR-0031 | [ポータルは、Python の API と React の画面を 1 つのコンテナーにして、Container Apps に置く](adr/ADR-0031-portal-on-container-apps.md) | 承認済み | 2026-12-29 |
| ADR-0032 | [ポータルの配布に、コンテナーレジストリを使わない](adr/ADR-0032-portal-release-without-registry.md) | 承認済み | 2026-12-18 |
| ADR-0033 | [利用者にはサブスクリプションの所有者を渡し、利用者が作るものは state に入れない](adr/ADR-0033-users-own-their-subscription.md) | 承認済み | 2026-12-29 |
| ADR-0034 | [変更用の ID は、main の内容で動く apply のジョブだけを信頼する](adr/ADR-0034-apply-identities-trust-only-main.md) | 承認済み | 2026-12-18 |
| ADR-0035 | [切り替え項目は、ポータルで項目ごとに変えられるようにする](adr/ADR-0035-toggles-can-be-changed-one-by-one.md) | 承認済み | 2026-12-29 |
| ADR-0036 | [エージェントは、Foundry のプロジェクトを読む範囲の単位にし、定義とモデルをリポジトリで決める](adr/ADR-0036-agents-on-foundry-projects.md) | 承認済み | 2026-12-29 |
| ADR-0037 | [予約の購入は、払い出しの定義に書き、承認の後に専用のスタックが買う](adr/ADR-0037-reservation-purchases.md) | 承認済み | 2026-12-19 |
| ADR-0038 | [チームとアプリの登録は、定義から msgraph プロバイダーで作り、メンバーはチームの管理者がポータルで変える](adr/ADR-0038-teams-in-entra.md) | 承認済み | 2026-12-22 |
| ADR-0039 | [利用者のサブスクリプションには、サービスが作る Private DNS ゾーンだけを置き、ほかのゾーンは基盤が接続用サブスクリプションに作る](adr/ADR-0039-private-dns-zones-in-landing-zones.md) | 承認済み | 2026-12-29 |
| ADR-0040 | [Microsoft Sentinel は、セキュリティ用サブスクリプションの専用のワークスペースで有効にし、費用の掛からないログと Entra ID のログだけを入れる](adr/ADR-0040-sentinel.md) | 承認済み | 2026-12-21 |
| ADR-0041 | [VNet フローログは、すべての VNet で、プロファイルによらず取る。書き込み先は、運用ログのリソースグループに置く、リージョンごとのストレージ](adr/ADR-0041-flow-logs.md) | 承認済み | 2026-12-24 |
| ADR-0042 | [監査のログの不変の書き出し先は、基盤を削除しても残すスタックが持つ。保持の設定のロックは、書き出しを有効にしたときだけ](adr/ADR-0042-log-archive.md) | 承認済み | 2026-12-24 |
| ADR-0043 | [基盤の PaaS は、Network Security Perimeter で囲まない](adr/ADR-0043-no-network-security-perimeter.md) | 承認済み | 2026-12-29 |
| ADR-0044 | [AMBA のアラートは、ライブラリのポリシーで作り、通知の宛先と片付けは Terraform が持つ](adr/ADR-0044-amba.md) | 承認済み | 2026-12-21 |
| ADR-0045 | [AI ワークロード用の VNet は、DNS を Azure の既定に残し、ゾーンとルールセットに直接リンクする](adr/ADR-0045-ai-workload-network.md) | 承認済み | 2026-12-27 |
| ADR-0046 | [サブネットの範囲を IPAM に選ばせ、払い出した VNet を申請で広げられるようにする](adr/ADR-0046-vnet-growth.md) | 承認済み | 2026-12-21 |
| ADR-0047 | [費用のかかる部品を外す前に、使っている側から手放す](adr/ADR-0047-detach-before-removal.md) | 承認済み | 2026-12-20 |
| ADR-0048 | [文書とポータルを、日本語と英語の 2 つの言語で提供する](adr/ADR-0048-bilingual-documents-and-portal.md) | 承認済み | 2026-12-20 |
| ADR-0049 | [ファイアウォールの SKU は、ポリシーを作り直して変える](adr/ADR-0049-firewall-sku-change.md) | 承認済み | 2026-12-22 |
| ADR-0050 | [初期設定は、README のボタンが置く使い捨てのアプリで行う](adr/ADR-0050-setup-from-a-button.md) | 廃止 | 2026-12-24 |
| ADR-0051 | [初期設定は、公開の紹介ページから始め、利用者のリポジトリの GitHub Actions で行う](adr/ADR-0051-setup-from-the-introduction-page.md) | 承認済み | 2026-12-29 |
| ADR-0052 | [ひな形の直しは、使い捨ての GitHub App でブランチにし、本人がプル リクエストで入れる](adr/ADR-0052-template-updates-with-a-throwaway-app.md) | 承認済み | 2026-12-24 |
| ADR-0053 | [AI の一式を、払い出しの定義から作る。会社で 1 つを共有し、要るところには専用に置く](adr/ADR-0053-ai-service.md) | 承認済み | 2026-12-27 |
| ADR-0054 | [データの一式を、Microsoft Fabric で作る。会社で 1 つの容量を共有し、チームごとに場所を分ける](adr/ADR-0054-data-service.md) | 承認済み | 2026-12-27 |
| ADR-0055 | [Databricks の一式を、サーバーレスのワークスペースで作る。データは、払い出しの中の閉じたストレージに置く](adr/ADR-0055-databricks-service.md) | 承認済み | 2026-12-27 |
| DES-001 | [基本設計書（全体方式）](design/DES-001-architecture.md) | 承認済み | 2026-12-29 |
| DES-002 | [詳細設計書（常設部分の土台）](design/DES-002-control-plane.md) | 承認済み | 2026-12-31 |
| DES-003 | [詳細設計書（管理グループとポリシー）](design/DES-003-governance.md) | 承認済み | 2026-12-29 |
| DES-004 | [詳細設計書（ログ基盤、通知、予算）](design/DES-004-management.md) | 承認済み | 2026-12-29 |
| DES-005 | [詳細設計書（ネットワーク）](design/DES-005-network.md) | 承認済み | 2026-12-29 |
| DES-006 | [詳細設計書（払い出し）](design/DES-006-vending.md) | 承認済み | 2026-12-31 |
| DES-007 | [詳細設計書（ポータル）](design/DES-007-portal.md) | 承認済み | 2026-12-29 |
| DES-008 | [詳細設計書（チームとアプリの登録）](design/DES-008-teams.md) | 承認済み | 2026-12-29 |
| GUIDE-001 | [ポータルの使い方](guide/GUIDE-001-portal.md) | 承認済み | 2026-12-29 |
| GUIDE-002 | [基盤の決まり（ガードレール）と適用除外](guide/GUIDE-002-guardrails.md) | 承認済み | 2026-12-29 |
| LRN-001 | [全体像と思想](learn/LRN-001-overview.md) | 承認済み | 2026-12-29 |
| LRN-002 | [管理グループとポリシー](learn/LRN-002-management-groups-and-policy.md) | 承認済み | 2026-12-29 |
| LRN-003 | [ログとセキュリティ](learn/LRN-003-logs-and-security.md) | 承認済み | 2026-12-29 |
| LRN-004 | [ネットワーク](learn/LRN-004-network.md) | 承認済み | 2026-12-29 |
| LRN-005 | [払い出しとチーム](learn/LRN-005-vending-and-teams.md) | 承認済み | 2026-12-29 |
| LRN-006 | [パイプラインと ID](learn/LRN-006-pipelines-and-identities.md) | 承認済み | 2026-12-29 |
| LRN-007 | [コードの歩き方](learn/LRN-007-code-walkthrough.md) | 承認済み | 2026-12-29 |
| LRN-008 | [運用](learn/LRN-008-operations.md) | 承認済み | 2026-12-29 |
| LRN-009 | [ポータルの操作](learn/LRN-009-portal-operations.md) | 承認済み | 2026-12-29 |
| OPS-001 | [初期設定の手順](operations/OPS-001-initial-setup.md) | 承認済み | 2026-12-29 |
| OPS-002 | [基盤のデプロイと削除の手順](operations/OPS-002-landing-zone-lifecycle.md) | 承認済み | 2026-12-29 |
| OPS-003 | [運用設計](operations/OPS-003-operations.md) | 承認済み | 2026-12-29 |
| OPS-004 | [払い出しの手順](operations/OPS-004-vending.md) | 承認済み | 2026-12-31 |
| OPS-005 | [通しの確認（模擬利用者とサンプルアプリ）](operations/OPS-005-end-to-end-check.md) | 承認済み | 2026-12-29 |
| REQ-001 | [要件定義書](requirements/REQ-001-requirements.md) | 承認済み | 2026-12-29 |
<!-- generated:index:end -->

## 文書の種類と置き場所

| ID の接頭辞 | 種類 | 置き場所 | 読者 |
|:--|:--|:--|:--|
| `REQ` | 要件定義書 | `docs/requirements/` | 基盤管理者 |
| `DES` | 設計書 | `docs/design/` | 基盤管理者 |
| `ADR` | 設計判断の記録 | `docs/adr/` | 基盤管理者 |
| `OPS` | 運用手順書 | `docs/operations/` | 基盤管理者 |
| `GUIDE` | 利用者ガイド | `docs/guide/` | 利用者 |
| `LRN` | 学習資料 | `docs/learn/` | 基盤管理者 |

## 管理の決まり

- **変更は PR で行う。** コードや設定を変える PR に、対応する文書の変更を含める。
- **各文書の先頭に見出し情報を書く。** 項目は `schemas/doc-frontmatter.schema.json` で決めている。

  ```yaml
  ---
  id: DES-001
  title: 基本設計書
  status: draft        # draft: 作成中 / approved: 承認済み / superseded: 廃止
  updated: 2026-12-17
  ---
  ```

- **ファイル名は `<ID>-<名前>.md` にする。** ID は種類ごとの連番で、欠番を再利用しない。
- **廃止した文書は消さない。** `status: superseded` にして `superseded_by` に後継の ID を書く。
- **設計判断は ADR に残す。** 判断そのものを取り替えるときは、新しい ADR を書いて古いほうを廃止にする。
  判断は変えずに、細部を足すときや、確かめた結果を書くときは、同じ ADR に書き足す（更新日を変える）。
- **日本語で書き、英語版を同じ場所に置く。** 英語版は `<名前>.en.md`。日本語版を変えたら、英語版も直して
  `uv run alzkit docs translated <英語版のファイル>` を実行する（訳した時点の日本語の本文のハッシュを書く。
  [ADR-0048](adr/ADR-0048-bilingual-documents-and-portal.md)）。
- **コードの抜き出しには、元を書く。** コードブロックのすぐ後に `（[名前](パス) の 3〜11 行目）` と書くと、
  その行と同じかを検証する。申請で書き換わるファイル（`config/settings.yaml`、払い出しとチームの定義）は、
  行番号を書かずに `（[名前](パス) から）` と書く（申請の PR は、文書を一緒に直せないため）。
- **設定から決まる内容は手で書かない。** 上の文書一覧や、基本設計書の切り替え項目の表は、
  設定とスキーマから生成している。`<!-- generated:... -->` で囲まれた部分は直接編集しない。
- **要件には ID を付ける。** テストは `@pytest.mark.req("...")` で対応する要件 ID を示す。

## 検証と更新

```bash
uv run alzkit docs check
```

```bash
uv run alzkit docs generate
```

```bash
uv run alzkit docs translations
```

`check` は、見出し情報、ID・ファイル名・置き場所の対応、相対リンクの切れ、自動生成部分が最新かどうか、
コードの抜き出しが元と同じかどうか、英語版の見出し情報（ID、状態など）と抜き出しの元が日本語版と同じかどうかを検証する。
CI でも同じ検証を実行する。
`generate` は自動生成部分を書き直す。
`translations` は、英語版がない文書と、訳したあとに日本語版が変わった文書を出す（毎週の確認でも実行する）。
