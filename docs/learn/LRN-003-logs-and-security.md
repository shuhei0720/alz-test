---
id: LRN-003
title: ログとセキュリティ
status: approved
updated: 2026-12-22
summary: ログの集め方、サブスクリプションごとの設定、Defender、Sentinel、AMBA、不変の書き出し、予算と通知
minutes: 35
---

# ログとセキュリティ

この章は、基盤がどのログを、どの仕組みで、どこに集めるかと、その上に重なるセキュリティの仕組みを扱います。
障害や不審な操作を調べるとき、まず要るのは「そのログがどこにあるか」と「なぜそこにあるか」です。
費用を抑えるための選択が多いので、何を集めて何を集めないかの理由も、合わせて押さえます。

## この章で分かること

- 運用ログのワークスペースに、何が、どの仕組みで届くかを説明できる
- サブスクリプションごとの設定（アクティビティログ、サービス正常性、Defender for Cloud）を、ポリシーではなく Terraform が置く理由を説明できる
- Defender for Cloud、Sentinel、AMBA、不変ストレージへの書き出しの、コードの場所と切り替え項目が分かる
- 予算、費用の配賦、ダッシュボード、定期通知が、どこで計算され、だれに届くかを説明できる
- `free` と `production` で、ログとセキュリティの何が違うかを説明できる

前提: LRN-001（全体像と思想）、[LRN-002（管理グループとポリシー）](LRN-002-management-groups-and-policy.md)

## 1. 全体の地図

ログの行き先は、大きく 3 つです。運用ログのワークスペース（Log Analytics ワークスペース。ログを貯めて検索する Azure のサービス）、
Sentinel のワークスペース、ストレージです。

```mermaid
flowchart LR
  SUB[サブスクリプション<br>アクティビティログ] --> LAW[(運用ログの<br>ワークスペース)]
  MG[管理グループ<br>操作の記録] --> LAW
  RES[リソース<br>診断ログ] --> LAW
  VM[仮想マシン<br>性能と変更] --> LAW
  ENTRA[Entra ID<br>監査とサインイン] --> LAW
  LAW -->|production| ARC[不変ストレージ<br>書き出し先]
  SUB -->|production| SEN[(Sentinel の<br>ワークスペース)]
  MG -->|production| SEN
  ENTRA -->|production| SEN
  VNET[VNet<br>フローログ] --> ST[フローログの<br>ストレージ]
  ST -->|production| TA[Traffic Analytics]
  TA --> LAW
```

それぞれを作る場所は、次のとおりです。

| 作るところ | 作るもの |
|:--|:--|
| `log-archive` スタック | 不変の書き出し先のストレージ（基盤を削除しても残す） |
| `management` スタック | 運用ログのワークスペース、データ収集ルール、監視エージェント用の ID、管理グループと Entra ID の診断設定、書き出しのルール、Sentinel、フローログのストレージ、基盤用サブスクリプションの予算、管理用とセキュリティ用サブスクリプションの共通の設定 |
| `connectivity` スタック | ハブのフローログ、接続用サブスクリプションの共通の設定 |
| `landing-zones` スタック | スポークのフローログ、払い出したサブスクリプションの共通の設定と予算 |
| `policy` スタック | リソースの診断ログ、仮想マシンへのデータ収集ルールの関連付け、AMBA のアラート（どれもポリシーの割り当て） |
| ポータル | ダッシュボード、定期通知、費用の配賦 |

## 2. 運用ログのワークスペース

### 2.1 設定と、その理由

ワークスペースは、管理用サブスクリプションの `rg-<root_id>-logs-<短縮名>` に、`law-<root_id>-<短縮名>` という名前で 1 つだけ置きます。
作るのは [stacks/management/main.tf](../../stacks/management/main.tf) です。

```hcl
        sku = { name = "PerGB2018" }
        # 分析用の保持。これを過ぎた分は消える。長期保管するテーブルは下で個別に延ばす。
        retentionInDays = local.logging.retention_days
        # 1 日あたりの取り込み上限は設けない（-1）。上限に達すると、その日の残りのログが失われ、
        # 監査と調査に要るログも欠ける。費用の歯止めは、管理用サブスクリプションの予算の通知。
        workspaceCapping = { dailyQuotaGb = -1 }
        features = {
          # キーでの取り込みと検索を止め、Entra ID の認証だけを通す。
          disableLocalAuth = true
          # 利用者は、自分が読めるリソースのログだけを検索できる（ワークスペース全体の権限は要らない）。
          enableLogAccessUsingOnlyResourcePermissions = true
        }
```

（[stacks/management/main.tf](../../stacks/management/main.tf) の 72〜83 行目）

| 設定 | 値 | 理由 |
|:--|:--|:--|
| 料金プラン | 従量課金（`PerGB2018`） | 使わない分を払わない。コミットメントは、使わなくても費用がかかる |
| 分析用の保持 | 30 日（`config/logging.yaml` の `retention_days`） | 取り込み料金に含まれる範囲 |
| 1 日の取り込み上限 | なし（`-1`） | 上限に達すると、その日の残りのログが失われる。費用の増加には予算の通知で気づく |
| キーでの認証 | 無効 | Entra ID の認証だけを通す |
| 読める範囲 | リソースの権限に従う | 利用者は、自分が読めるリソースのログだけを検索できる |
| 公開の接続口 | 取り込み、検索とも有効 | 閉じるには Private Link が要り、固定費がかかる。守りは Entra ID の認証と権限 |
| 副リージョンへの複製 | 切り替え項目 `log_replication`（どちらのプロファイルでも無効） | 取り込み量に応じた費用がかかる。`production` でも、VM Insights や Container Insights と併用できないので無効にしている |

この選び方は、[ADR-0018](../adr/ADR-0018-cost-efficiency.md) で決めました。同じ要件を満たすなら安い方式を選び、使わない間は課金が止まる方式を優先します。
ログの費用は、取り込んだ量と保持した期間で決まるので、この 2 つを設定で抑えます。

### 2.2 長期保管

監査で後から確かめるテーブルだけ、合計の保持期間を 365 日に延ばします。分析用の保持を過ぎた分は、単価の安い長期保管に移ります。

```yaml
long_term_retention:
  # サブスクリプションと管理グループの操作の記録
  AzureActivity: 365
  # Entra ID の監査ログ
  AuditLogs: 365
  # Entra ID のサインインログ（上の 4 種類）
  SigninLogs: 365
  AADNonInteractiveUserSignInLogs: 365
  AADServicePrincipalSignInLogs: 365
  AADManagedIdentitySignInLogs: 365
```

（[config/logging.yaml](../../config/logging.yaml) の 26〜35 行目）

テーブルは Azure が用意しているので、Terraform は設定だけを変えます（`main.tf` の `azapi_update_resource.long_term_table`）。
長期保管のデータは、検索ジョブか復元で読みます。

### 2.3 変え方

保持の日数とテーブルは、[config/logging.yaml](../../config/logging.yaml) を変えます。項目の意味は [schemas/logging.schema.json](../../schemas/logging.schema.json) にあります。
ワークスペースそのものの設定を変えるときは、`stacks/management/main.tf` を変え、PR の plan で差分を見ます。
実環境テスト（[tests/spec/test_management.py](../../tests/spec/test_management.py)）が、従量課金であること、Entra ID の認証だけを受けること、長期保管のテーブルを確かめます。

## 3. 何が、どの仕組みで届くか

| ログ | 送る仕組み | コード | `free` での費用 |
|:--|:--|:--|:--|
| サブスクリプションのアクティビティログ（そのサブスクリプションでの操作と、Azure からの知らせ） | サブスクリプションごとの診断設定 | `modules/subscription-settings/activity-log.tf`（4 章） | 取り込みは無料 |
| 管理グループでの操作の記録 | 管理グループごとの診断設定（`Administrative` と `Policy`） | [stacks/management/diagnostics.tf](../../stacks/management/diagnostics.tf) | 取り込みは無料 |
| リソースの診断ログ | ポリシー。`resource_logs_all` が無効なら監査の種類だけ（`Deploy-Diag-LogsAudit`）、有効ならすべて（`Deploy-Diag-LogsCat`） | `config/policy.yaml` の `gated_assignments` | 取り込んだ量に応じる |
| 仮想マシンの性能と構成 | ポリシーが、データ収集ルールを仮想マシンに関連付ける | `stacks/management/main.tf` の `data_collection_rules` | `free` では関連付けない |
| Entra ID の監査ログとサインインログ | テナント全体の診断設定 | [stacks/management/entra-logs.tf](../../stacks/management/entra-logs.tf) | 量に応じる（検証用テナントで 1 日 6 MB ほど） |

管理グループの記録は、サブスクリプションのアクティビティログには出ません。ポリシーでは設定できないので、`management` スタックが置きます。
なお [stacks/management/diagnostics.tf](../../stacks/management/diagnostics.tf) の先頭のコメントは「サブスクリプションのアクティビティログと、リソースの診断ログは、ポリシーが送る」と書いていますが、
アクティビティログは、いまは Terraform（4 章）が送ります。

データ収集ルール（仮想マシンから何を集めるかを決める Azure Monitor の設定）は、置くだけでは何も集まりません。

| ルール | 置く条件 | 集めるもの |
|:--|:--|:--|
| `vminsights` | いつも | 性能と、プロセス・通信の依存関係（VM Insights） |
| `changetracking` | 切り替え項目 `change_tracking` が有効なとき | ファイル、ソフトウェア、サービスの変更とインベントリ |

仮想マシンへの関連付けと、監視エージェント用の ID（`id-<root_id>-ama-<短縮名>`）の割り当ては、切り替え項目 `vm_insights` と `change_tracking` で出し分けるポリシーが行います。
ポリシーの修復用の ID が、この ID とルールを使えるように、`policy` スタックがロールを与えます（[modules/policy/main.tf](../../modules/policy/main.tf) の `vm_agent_role_assignments`）。

### Entra ID のログ

Entra ID のログを送る設定は、テナント全体の設定で、どのサブスクリプションにも、管理グループにも入りません。
`management` スタックが置きます（[stacks/management/entra-logs.tf](../../stacks/management/entra-logs.tf)）。CI 用の ID `management` には、
この設定だけがある範囲（`/providers/Microsoft.aadiam`）の権限を、種まきが与えています。ユーザーやグループを変える権限ではありません。
送る種類は [config/logging.yaml](../../config/logging.yaml) の `entra_id_logs` に書いた 5 つで、Entra ID のライセンスがないテナントでも送れることを確かめています。

送り先のワークスペースがないと、Azure は診断設定を作らせません。同じスタックにワークスペースと一緒に置くので、順番は Terraform が守り、
削除でも一緒に消えます。`sentinel` が有効なら、Sentinel のワークスペースへも同じものを送ります。
届いているかは、ポータルの「管理」の「Entra ID のログ」で見られます（[src/alzportal/entra_logs.py](../../src/alzportal/entra_logs.py) が、届いた量と最後の時刻を読みます）。

## 4. サブスクリプションごとの設定

### 4.1 Terraform が置く

サブスクリプションそのものに置く設定は、ポリシーの修復ではなく Terraform が置きます。[ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md) で決めました。
中身は [modules/subscription-settings](../../modules/subscription-settings/main.tf) にあり、サブスクリプション 1 つにつき 1 回呼びます。

| 設定 | ファイル | 呼ぶスタック |
|:--|:--|:--|
| アクティビティログを運用ログのワークスペースへ送る | `activity-log.tf` | 管理用とセキュリティ用は `management`、接続用は `connectivity`、払い出したものは `landing-zones` |
| サービス正常性の通知 | `service-health.tf` | 同上 |
| Defender for Cloud のプランと通知先 | `defender.tf` | 同上 |
| AMBA の置き場所と通知（`amba` が有効なとき） | `amba.tf` | 同上 |
| アクティビティログを Sentinel へも送る（`sentinel` が有効なとき） | `sentinel.tf` | 同上 |

理由は 4 つです。

- 何を置くかが plan に出ます。修復が作るものは state に入らず、plan に出ません。
- 基盤を削除したとき、手で消すものが残りません。修復が作ったものは、削除しても残ります。
- 払い出したその実行で置かれます。修復を待ちません。
- 通知先を、サブスクリプションごとに決められます（基盤用は基盤の担当、払い出したものはその責任者）。

同じことをする ALZ の割り当て（`Deploy-AzActivity-Log`、`Deploy-SvcHealth-BuiltIn`、`Deploy-AMBA-Res-SvcHlth`）は、
`config/policy.yaml` の `removed_assignments` で割り当てません（LRN-002 の 3.3）。

### 4.2 アクティビティログは「上書き」で置く

アクティビティログを送る設定は、ふつうのリソースとしては書きません。上書き（PUT）と、削除のときの DELETE だけを送ります。

```hcl
resource "azapi_resource_action" "activity_log" {
  for_each = toset([local.placement])

  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.activity_log_setting_id
  method      = "PUT"

  body = {
    properties = {
      workspaceId = local.workspace
      logs = [
        for category in local.activity_log_categories : { category = category, enabled = true }
      ]
    }
  }
```

（[modules/subscription-settings/activity-log.tf](../../modules/subscription-settings/activity-log.tf) の 30〜44 行目）

実環境で測ると、サブスクリプションの診断設定は、置いても消しても、Azure の窓口によって古い内容が返りました。食い違いが解けるまで、30 分ほどかかりました。
ふつうのリソース（`azapi_resource`）は、作る前と後に今の状態を読むので、削除のすぐ後に作り直すと「すでにある」と誤って失敗します。
基盤を削除してすぐにデプロイし直す使い方で、これに当たります。上書きなら読まないので、失敗しません。

代わりに、外から消されたり変えられたりしても、plan の差分には出ません。見つけるのは、毎日の実環境テストです。
置き直すときは、`for_each` のキーになっている番号を上げます。

```hcl
  # 置き直しの番号。Defender for Cloud のプランと通知先、アクティビティログを送る設定は、上書きで置く。
  # 外から消されたり変えられたりしても、plan の差分には出ない（見つけるのは、毎日の実環境テスト）。
  # 置き直すときは、この番号を 1 つ上げる。どのサブスクリプションでも、次の実行で置き直す
  # （docs/operations/OPS-003-operations.md）。
  placement = "1"
```

（[modules/subscription-settings/main.tf](../../modules/subscription-settings/main.tf) の 21〜25 行目）

### 4.3 サービス正常性の通知

Azure 側の障害、計画メンテナンス、勧告、サービスの終了予告を、メールで知らせます（[modules/subscription-settings/service-health.tf](../../modules/subscription-settings/service-health.tf)）。
アラートのルールは見張るサブスクリプションの中に置く決まりなので、サブスクリプションごとにリソースグループ、アクショングループ、アラートのルールを 1 組ずつ作ります。
知らせの種類では絞りません。新しい種類が増えても届きます。

宛先は、基盤用サブスクリプションなら `config/settings.yaml` の `contacts.platform_alerts`、払い出したサブスクリプションならその責任者（定義の `owner`）です。
基盤の担当に払い出しの分まで届けると、同じ知らせが払い出しの数だけ届くからです。

## 5. Defender for Cloud

Defender for Cloud は、Azure のリソースの安全性を評価し（推奨事項とセキュアスコア）、有料のプランで脅威を検知するサービスです。
[ADR-0016](../adr/ADR-0016-defender-for-cloud.md) で、次のように分けました。

| 部分 | 仕組み | コード |
|:--|:--|:--|
| 無料の評価（推奨事項、セキュアスコア） | MCSB の割り当て（ALZ ライブラリ）。重なりと基盤の判断の除外は LRN-002 の 8 章 | `modules/policy/benchmark.tf` |
| 有料のプラン | Terraform が置く。ポリシーには有効にさせない | [modules/subscription-settings/defender.tf](../../modules/subscription-settings/defender.tf) |
| 通知先 | Terraform が置く | 同上 |

### 5.1 プラン

既定で有効にするプランは、切り替え項目 `defender_plans` に並べます。

| プロファイル | 既定で有効にするプラン |
|:--|:--|
| `free` | `resource_manager`、`key_vault` |
| `production` | 上の 2 つに加え、`servers_p2`、`storage`、`app_service`、`sql`、`sql_on_vm`、`open_source_databases`、`cosmos_db`、`containers`、`cspm`、`ai` |

- 払い出しごとに変えるときは、払い出しの定義の `defender_plans` に書きます。申請、PR、承認、apply の経路を通ります。
- プランは、書いた内容をそのまま PUT で置きます。今の値を読んで混ぜると、Azure が無効の機能に付けて返す設定まで送り返し、断られたためです。
- 削除のとき（設定からプランを外したときも）は、無料の段階（`Free`）に戻します（`plan_off`）。
- 設定に書いていないプランには触りません。

Defender for Cloud を自動で有効にする ALZ の割り当て（`Deploy-MDFC-Config-H224` など）は、割り当てません。
どのサブスクリプションで何を有効にするかを設定で決め、plan に出すためです。

### 5.2 通知先

重大度が「高」の警告と、リスクが「重大」の攻撃経路を、メールで知らせます。
宛先は `config/settings.yaml` の `contacts.security` と、払い出したサブスクリプションではその責任者、さらにサブスクリプションの所有者のロールを持つ人です。
アクティビティログと同じく上書きで置き、置き直すときは `placement` を上げます。

### 5.3 推奨事項を見る

推奨事項とスコアは、ポータルが Azure Resource Graph から読みます。
利用者は自分のサブスクリプションの「セキュリティ」で、基盤管理者は「管理」の「推奨事項を見る」で、すべてのサブスクリプションの分をまとめて見ます。
受け入れるものは、適用除外として申請します（LRN-002 の 7 章と 8 章）。ポータルの画面は LRN-009（ポータルの操作）で詳しく扱います。

![サブスクリプションの費用、セキュリティ、準拠を見る](../../portal/public/media/dashboard.gif)

## 6. Microsoft Sentinel

Microsoft Sentinel は、ログからセキュリティの脅威を見つける SIEM（ログを集めて分析し、攻撃を検出する仕組み）です。
切り替え項目 `sentinel` が有効なとき（`production`）だけ置きます。[ADR-0040](../adr/ADR-0040-sentinel.md) で決めました。

- セキュリティ用サブスクリプションの専用のワークスペース `law-<root_id>-sentinel-<短縮名>`（`rg-<root_id>-security-<短縮名>`）で有効にします。作るのは [stacks/management/sentinel.tf](../../stacks/management/sentinel.tf) です。
- 運用ログのワークスペースとは分けます。Sentinel の料金は、有効にしたワークスペースに取り込んだ量のすべてに掛かるからです。仮想マシンの性能などを一緒に入れると、その分も Sentinel の料金になります。
- 分析用の保持は 90 日です。Sentinel を有効にしたワークスペースでは、90 日まで保持の費用が掛かりません。長期保管は運用ログのワークスペース（365 日）が受け持ちます。

| 入れるログ | 送る仕組み | Sentinel の取り込みの費用 |
|:--|:--|:--|
| アクティビティログ（すべてのサブスクリプション） | `modules/subscription-settings/sentinel.tf` | なし |
| 管理グループでの操作の記録 | `stacks/management/sentinel.tf` | なし |
| Entra ID の監査ログとサインインログ | `stacks/management/entra-logs.tf` | あり |
| Defender for Cloud のアラート | Defender ポータルの統合（ワークスペースには入れない） | なし |

`sentinel` を有効にした後は、Defender ポータルでワークスペースを接続します（[OPS-001](../operations/OPS-001-initial-setup.md)）。
分析ルールは、有効にしたときに Azure が置くもの（Fusion）から始め、ほかはセキュリティの担当が Defender ポータルで選びます。Terraform では持ちません。

## 7. AMBA（Azure Monitor Baseline Alerts）

AMBA は、Microsoft が推奨するアラートのルールを、ポリシーで自動で作るライブラリです。[ADR-0044](../adr/ADR-0044-amba.md) で、次のように分担しました。

| 部分 | 持つところ |
|:--|:--|
| 定義とイニシアティブ | ライブラリ（版を固定）。プロファイルによらず置く（費用はかからない） |
| アラートを作る割り当て（13 個） | `config/policy.yaml` の `gated_assignments`。切り替え項目 `amba` が有効なときだけ（82〜97 行目） |
| サブスクリプション全体のルールの置き場所 `rg-<root_id>-amba-<短縮名>` と、通知のアラート処理ルール `apr-<root_id>-amba` | `modules/subscription-settings/amba.tf` |
| ログ検索のアラートが使う ID `id-<root_id>-amba-<短縮名>` | [stacks/management/amba.tf](../../stacks/management/amba.tf) |
| その ID への、最上位の管理グループでの監視閲覧者 | [modules/policy/amba.tf](../../modules/policy/amba.tf) |
| 無効にしたときの片付け | `uv run alzkit amba cleanup`（`management` の apply のジョブ） |

通知は、AMBA のルールが出したアラートにだけ、サービス正常性の通知と同じアクショングループを付けます。
AMBA のルールは、アラートの説明に含まれる文字列で見分けます（`modules/config` の `amba_alert_descriptions`）。利用者が自分で作ったアラートには付けません。
ライブラリの通知の割り当て（`Deploy-AMBA-Notification`）は、宛先が基盤全体で 1 つになるので割り当てません。

### 片付けを毎回探す理由

リソースごとのメトリックのルールは、対象のリソースのリソースグループに置かれ、割り当てを外しても消えずに費用がかかり続けます。
そこで、`amba` が無効なとき、`management` の apply のジョブが、タグ `_deployed_by_amba` の付いたルールを Resource Graph で探して消します（[src/alzkit/amba.py](../../src/alzkit/amba.py)）。
消すものは、plan のジョブが `--dry-run` で表示します。基盤の削除では、`management` スタックを消す前に `--destroy` で、すべて消します。

Terraform の state で 1 件ずつ持たないのは、割り当てが消えるまでの間に、ポリシーが同じ名前でルールを作り直すからです。
state で持つと、消した後に作り直されたものを、消し済みと見なして残してしまいます。毎回探せば、作り直されたものも次の実行で消えます。
`amba` を無効にするときは、さらに、`management` スタックの前に AMBA の割り当てを強制しないようにします（切り離し。LRN-004 の 8 章）。

## 8. 不変ストレージへの書き出し

規制が求める形で監査のログを残すため、長期保管するテーブルを、だれにも消せないストレージ（不変ストレージ）へも書き出します。
[ADR-0042](../adr/ADR-0042-log-archive.md) で決めました。

| もの | 名前 | 作るところ | 条件 |
|:--|:--|:--|:--|
| リソースグループ | `rg-<root_id>-archive-<短縮名>` | `log-archive` スタック | いつも |
| ストレージ（GRS） | `st<root_id>la<短縮名><6 文字>` | 同上 | いつも（空なら費用はかからない） |
| テーブルごとのコンテナー | `am-<テーブル名を小文字にしたもの>` | 同上 | いつも |
| 保持の設定（365 日、書き足しは許す） | コンテナーごと | 同上 | いつも |
| 保持の設定のロック | コンテナーごと | 同上 | `log_immutable_export` が有効で、`immutable_export.locked` が `true` のとき |
| 書き出しのルール `to-log-archive` | ワークスペース | `management` スタック（[log-export.tf](../../stacks/management/log-export.tf)） | `log_immutable_export` が有効なとき |

```hcl
resource "azapi_update_resource" "archive_retention" {
  for_each = azapi_resource.archive_container

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2026-09-01"
  parent_id = each.value.id
  name      = "default"

  body = {
    properties = {
      immutabilityPeriodSinceCreationInDays = local.archive.retention_days
      allowProtectedAppendWrites            = true
    }
  }
```

（[stacks/log-archive/main.tf](../../stacks/log-archive/main.tf) の 165〜177 行目）

- `log-archive` スタックは、基盤を削除しても、ふだんは削除しません（[config/stacks.yaml](../../config/stacks.yaml) の `destroy: on_request`）。作り直した基盤も、同じ書き出し先を使い続けます。
  「ふだんは残すものも消す」を選んだときだけ、保持の設定を外してから消します。ロックしてあると、期間が過ぎるまでだれにも消せないので、残したまま進みます。
- 置く順は、`management-groups` の後、`management` の前です。書き出しのルールは、書き出し先がないと作れません。
- ロックは取り消せません。書き出しを無効にしても外れず、期間は延ばせても縮められません。書き出しを試すときは、`locked` を `false` にしてから有効にし、確かめてから `true` にします。
- 期間は Terraform が最初に設定した後は変えません（`ignore_changes`）。延ばすのは人の作業です（[OPS-003](../operations/OPS-003-operations.md)）。実環境テストが、設定ファイルと実際の期間が同じことを確かめます。
- ストレージは公開アクセスを無効にし、共有キーを禁止します。書き出しには「信頼済みの Azure サービス」の例外が要ります。この例外を拒否するガードレールのポリシー（`Deny-Storage-NetworkAclsBypass`）1 本だけを、`policy` スタックが書き出し先のリソースグループで適用除外にします（LRN-002 の 7.2）。

## 9. フローログと Traffic Analytics

VNet フローログは、VNet を流れた通信の記録です。すべての VNet（ハブと、払い出したスポーク）で、プロファイルによらず取ります。
[ADR-0041](../adr/ADR-0041-flow-logs.md) で決めました。無料の枠に収まる量なら、`free` でも費用はストレージの保管料だけです。

| もの | 作るところ |
|:--|:--|
| 書き込み先のストレージ `st<root_id>fl<短縮名><6 文字>`（リージョンごと、運用ログのリソースグループ） | [stacks/management/flow-logs.tf](../../stacks/management/flow-logs.tf) |
| ハブのフローログ | [stacks/connectivity/flow-logs.tf](../../stacks/connectivity/flow-logs.tf) |
| スポークのフローログ | [stacks/landing-zones/flow-logs.tf](../../stacks/landing-zones/flow-logs.tf) |

- 記録は 90 日で消します。ストレージのライフサイクル管理のルール 1 本で消し、フローログごとの保持の設定は使いません。フローログごとにルールが増え、上限にぶつかるからです。
- Network Watcher は、「信頼済みの Azure サービス」の例外のないストレージを書き込み先にさせません。そこで書き出し先と同じく、`Deny-Storage-NetworkAclsBypass` 1 本だけの適用除外を、運用ログのリソースグループに置きます。
- Traffic Analytics（フローログを分析して、通信の相手や量を見やすくする機能）は、切り替え項目 `traffic_analytics` です。`production` で有効になり、運用ログのワークスペースへ 60 分ごとに送ります（10 分ごとは 1.5 倍の料金）。
- 運用ログのワークスペースを Network Security Perimeter で囲まないのは、Traffic Analytics や Entra ID のログと両立しないからです（[ADR-0043](../adr/ADR-0043-no-network-security-perimeter.md)。LRN-004 の 9 章）。

## 10. 予算と費用の配賦

### 10.1 予算

予算は、費用が増えたことに気づくための通知です。課金は止めません。

| 対象 | 金額を書く場所 | 作るところ | 通知先 |
|:--|:--|:--|:--|
| 基盤用サブスクリプション | `config/settings.yaml` の `budgets`（`management`、`connectivity`、`security`） | [stacks/management/budgets.tf](../../stacks/management/budgets.tf) | `contacts.platform_alerts` |
| 常設部分のサブスクリプション | `config/settings.yaml` の `budgets.control_plane` | `bootstrap` スタック（基盤を削除しても残す） | 同上 |
| 払い出したサブスクリプション | 払い出しの定義の `budget` | [stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) | 定義の `owner` |

通知の段階は、どれも同じ 3 つです（基盤用と常設部分は [modules/config/outputs.tf](../../modules/config/outputs.tf) の `budget_notifications`、払い出したものは `stacks/landing-zones/main.tf` の同じ名前の値）。月末の見込みが 100% を超えそうなとき（`forecast-100`）、実際の費用が 80% と 100% を超えたとき（`actual-80`、`actual-100`）です。
ワークスペースに取り込み上限を置かないので（2.1）、費用の歯止めは、この予算の通知です。

### 10.2 費用の配賦

基盤の費用を、払い出したサブスクリプションの費用に比例して割り振ります。[ADR-0015](../adr/ADR-0015-platform-cost-allocation.md) で決めました。

```text
サブスクリプション i の配賦額 = P × (i の費用) ÷ (払い出した全サブスクリプションの費用の合計)
```

- P は、基盤用サブスクリプションと常設部分のサブスクリプションの実費の合計です。利用者のサブスクリプションから集めたログの取り込みの費用も、P に入ります。
- 多く使う利用者ほど基盤も多く使う、という前提に立つと、費用に比例させるのがいちばん説明しやすいからです。
- Cost Management の配賦ルールは使いません。割合が作成時に固定され、作り直すには請求アカウントの管理者権限が要るためです。
- 計算はポータルが行い、結果は保存しません（[src/alzportal/costs.py](../../src/alzportal/costs.py) の `allocate`）。丸めた後の合計が P に一致するよう、端数の大きい順に 1 単位ずつ足します。

ログを多く出す利用者の取り込みの費用も、全員に配賦されます。そこで、中央に集めるログを監査とセキュリティに要る種類に限り、
アプリケーションの詳細なログは、利用者が自分のワークスペースに持つ決まりにしています（ADR-0015 の「受け入れること」）。

## 11. ダッシュボードと定期通知

費用、推奨事項、準拠は、ポータルが Azure から読んで見せます。[ADR-0017](../adr/ADR-0017-dashboards-and-notifications.md) で決めました。
専用の分析基盤や、常時動く部品を足さずに済むからです。

| 仕組み | 内容 |
|:--|:--|
| 読むもの | Azure Resource Graph（推奨事項、スコア、ポリシーの状態、Advisor）と Cost Management（費用） |
| 権限 | ポータルのマネージド ID が、最上位の管理グループの閲覧者。常設部分のサブスクリプションには Cost Management 閲覧者だけ |
| 見せる範囲 | その人がロールを持つサブスクリプションの分だけ |
| 覚える時間 | 費用は 6 時間、推奨事項と非準拠は 10 分 |

定期通知は、ポータルと同じ環境の定期ジョブ（`python -m alzportal notify`）が、設定の頻度（週 1 回か毎日。既定は週 1 回）で動かします（[src/alzportal/notices.py](../../src/alzportal/notices.py)）。

- 項目は 3 種類です。Defender for Cloud の重大度「高」の推奨事項、設定で「重要」と定めたポリシーの非準拠、期限まで 30 日以内か過ぎた適用除外（払い出したサブスクリプションだけ）。
- サブスクリプションごとに、最新の 1 回分をお知らせに置き、前回から増えた項目に印を付けます。実行のたびにセキュアスコアを残します（Azure は過去のスコアを返さないため）。
- 設定でオンにすると、同じ内容をメールでも送ります（Azure Communication Services）。宛先は、払い出したサブスクリプションでは定義の `owner`、ほかは `contacts.security` です。
- お知らせが正で、メールは添え物です。メールが届かなくても、ポータルを開けば分かります。

重大度の高いアラートをすぐに知らせるのは、定期通知ではなく、Defender for Cloud のメール通知（5.2）です。

![定期通知の実行の記録と、Entra ID のログが届いているかを見る](../../portal/public/media/notices.gif)

## 12. production だけの切り替え項目

ログとセキュリティの切り替え項目は、次のとおりです。値は [config/profiles/free.yaml](../../config/profiles/free.yaml) と [config/profiles/production.yaml](../../config/profiles/production.yaml) にあります。

| 切り替え項目 | `free` | `production` | 変わるもの | コード |
|:--|:--|:--|:--|:--|
| `sentinel` | 無効 | 有効 | Sentinel のワークスペースと、そこへ送る設定 | `stacks/management/sentinel.tf`、`modules/subscription-settings/sentinel.tf`、種まき |
| `amba` | 無効 | 有効 | AMBA の割り当て、置き場所と通知、ID | `config/policy.yaml`、`modules/subscription-settings/amba.tf`、`stacks/management/amba.tf` |
| `log_immutable_export` | 無効 | 有効 | 書き出しのルールと、保持の設定のロック | `stacks/management/log-export.tf`、`stacks/log-archive/main.tf` |
| `resource_logs_all` | 無効 | 有効 | 診断ログを、監査の種類だけからすべてに | `config/policy.yaml` |
| `vm_insights` | 無効 | 有効 | VM Insights の割り当て | `config/policy.yaml` |
| `change_tracking` | 無効 | 有効 | 変更履歴の割り当てとデータ収集ルール | `config/policy.yaml`、`stacks/management/main.tf` |
| `traffic_analytics` | 無効 | 有効 | Traffic Analytics | `stacks/connectivity/flow-logs.tf`、`stacks/landing-zones/flow-logs.tf` |
| `defender_plans` | 2 つ | 12 個 | 有料のプラン | `modules/subscription-settings/defender.tf` |
| `log_replication` | 無効 | 無効 | 副リージョンへの複製 | `stacks/management/main.tf` |

どちらのプロファイルでも置くものは、運用ログのワークスペース、長期保管、アクティビティログとサービス正常性の通知、無料の評価、フローログ、予算、空の書き出し先です。
`free` と `production` の差を費用のかかる項目だけにする、という決まりは LRN-001（全体像と思想）で扱います。

プロファイルを選んだうえで、項目ごとに値を変えられます。変えた項目だけを `config/settings.yaml` の `toggles` に書きます（[ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.md) で決めました）。
ポータルでは「管理」の「基盤の構成を変える」から、申請として変えます。費用のかかる項目には、何に費用がかかるかが出ます。
`log_replication` と `vm_insights` を両方有効にすると、`uv run alzkit validate` が失敗します（[src/alzkit/validate.py](../../src/alzkit/validate.py)）。
有効だった部品を無効にするときは、使っている側を先に手放す手順（切り離し）が、パイプラインの中で動きます（[ADR-0047](../adr/ADR-0047-detach-before-removal.md)。LRN-004 の 8 章）。

![基盤の構成を、プロファイルと部品で選んで申請する](../../portal/public/media/settings.gif)

## 確かめよう

```quiz
? 運用ログのワークスペースに、1 日あたりの取り込み上限を置かないのは、なぜですか。
- 上限を置くと、ワークスペースの料金プランが変わるから
+ 上限に達すると、その日の残りのログが失われ、監査と調査に要るログが欠けるから。費用の増加には予算の通知で気づく
- Azure が上限の設定を許さないから
> ADR-0018 と stacks/management/main.tf のコメントのとおりです。取り込みを止めると、まさに調べたいときのログがなくなります。
> 費用の歯止めは、管理用サブスクリプションの予算の通知が受け持ちます。
```

```quiz
? だれかが、あるサブスクリプションのアクティビティログを送る設定を、Azure ポータルで消しました。どうなりますか。
- 次の plan に差分が出て、apply で戻る
+ plan には差分が出ない。毎日の実環境テストが見つけ、modules/subscription-settings/main.tf の placement を上げると、次の実行で置き直される
- ポリシーの修復が、翌日に作り直す
> この設定は上書き（PUT）で置き、今の状態を読みません。Azure が古い内容を返すことがあり、読むと削除の直後に作り直せないからです（ADR-0029）。
> 同じことをするポリシーの割り当ては、removed_assignments で外しています。
```

```quiz
? Entra ID のログを送る設定（テナント全体の設定）を、management スタックが置けるのは、なぜですか。
- CI 用の ID に、グローバル管理者のロールを与えているから
- Entra ID のログは、だれでも送れるから
+ この設定だけがある範囲の権限を、種まきが、management の ID に与えているから
> 範囲は /providers/Microsoft.aadiam です。ユーザーやグループは、この権限では変えられません。
> 送り先のワークスペースと同じスタックにあるので、順番は Terraform が守り、削除でも一緒に消えます。
> 届いているかは、ポータルの「管理」の「Entra ID のログ」で確かめます。
```

```quiz
? Sentinel を、運用ログのワークスペースではなく、専用のワークスペースで有効にするのは、なぜですか。
+ Sentinel の料金は、有効にしたワークスペースに取り込んだ量のすべてに掛かるので、セキュリティの監視に使うログだけを入れるため
- Sentinel は、管理用サブスクリプションでは有効にできないから
- 運用ログのワークスペースは、30 日しか保持しないから
> ADR-0040 のとおりです。仮想マシンの性能なども入る運用ログのワークスペースで有効にすると、その量にも Sentinel の料金が掛かります。
> アクティビティログは、Sentinel でも取り込みの費用が掛かりません。
```

```quiz
? log_immutable_export を有効にし、immutable_export.locked を true にして apply しました。後からできないことは、どれですか。
- 書き出しを無効にすること
- 保持の期間を延ばすこと
+ 保持の期間を縮めることと、期間が過ぎる前に書き出したログやストレージを消すこと
> ロックした保持の設定は取り消せず、延ばすことしかできません。書き出しを無効にしてもロックは残ります。
> そのため、書き出し先は基盤を削除しても残す log-archive スタックに置いています（ADR-0042）。
```

## まとめ

- ログの中心は、管理用サブスクリプションの運用ログのワークスペース 1 つです。従量課金、30 日の保持、上限なし、Entra ID の認証だけ。監査のテーブルは 365 日残します。
- アクティビティログ、サービス正常性、Defender for Cloud は、`modules/subscription-settings` が、そのサブスクリプションを受け持つスタックから置きます。ポリシーの修復には任せません。
- 管理グループの記録と Entra ID のログは `management` スタック、リソースの診断ログと仮想マシンの監視はポリシーが送ります。
- Sentinel、AMBA、不変ストレージへの書き出し、Traffic Analytics、全種類の診断ログ、有料のプランの大半は、`production` だけの切り替え項目です。
- 予算は通知だけで、課金は止めません。費用の配賦、ダッシュボード、定期通知は、ポータルが Azure から読んで計算します。

次は [LRN-004（ネットワーク）](LRN-004-network.md) で、ハブとスポーク、DNS、`production` の部品と、部品を外すときの切り離しを見ます。

## もっと詳しく

- [DES-004 詳細設計書（ログ基盤、通知、予算）](../design/DES-004-management.md): ワークスペース、ログを送る仕組み、費用、通知先、予算の設計の全体
- [ADR-0018](../adr/ADR-0018-cost-efficiency.md): 同じ要件なら安い方式を選ぶ、ログの集め方と保持の決め方
- [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md): サブスクリプションごとの設定を Terraform が置く理由と、Azure が古い内容を返す問題
- [ADR-0016](../adr/ADR-0016-defender-for-cloud.md): Defender for Cloud のプラン、通知先、推奨事項の扱い
- [ADR-0040](../adr/ADR-0040-sentinel.md): Sentinel を専用のワークスペースで有効にし、入れるログを絞る判断
- [ADR-0044](../adr/ADR-0044-amba.md): AMBA のアラートと、通知の宛先、片付けの分担
- [ADR-0042](../adr/ADR-0042-log-archive.md): 不変の書き出し先と、ロックの条件
- [ADR-0041](../adr/ADR-0041-flow-logs.md): VNet フローログと Traffic Analytics
- [ADR-0015](../adr/ADR-0015-platform-cost-allocation.md): 基盤の費用の配賦の式
- [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.md): ダッシュボードと定期通知を、ポータルが Azure から読んで作る判断
- [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.md): 切り替え項目を、ポータルで項目ごとに変えられるようにした判断
- [OPS-002](../operations/OPS-002-landing-zone-lifecycle.md): 基盤のデプロイと削除と、Entra ID のログの確かめ方
- [OPS-003](../operations/OPS-003-operations.md): 置き直しの番号、保持の期間を延ばす手順など、ふだんの運用
