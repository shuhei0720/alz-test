---
id: LRN-005
title: 払い出しとチーム
status: approved
updated: 2026-12-29
summary: 払い出しの定義とチームの定義から、サブスクリプション、VNet、権限ができるまで
minutes: 40
---

# 払い出しとチーム

払い出し（vending）は、利用者に、サブスクリプションと、その初期構成をまとめて渡すことです。
この章では、払い出しの定義のファイルから Azure にものができるまでの流れと、チームとアプリの登録、申請が PR になるしくみを、
コードとともにたどります。払い出しは、基盤の中でいちばん頻繁に動く部分です。申請を承認するたびに、裏で何が起きるかを説明できるようにします。

## この章で分かること

- 払い出しの定義（`config/landing-zones/<名前>.yaml`）の項目と、それぞれが Azure の何になるかを説明できる
- 払い出しを 1 件ずつ、別々の state で実行する理由と、そのコードの場所が分かる
- 利用者にサブスクリプションの所有者を渡しても、基盤の決まりが守られる理由を説明できる
- チームとアプリの登録が、払い出しの権限とどう結び付くかが分かる
- ポータルの申請が PR になり、承認で適用されるまでの道筋をたどれる

前提: LRN-001（全体像と思想）、LRN-002（管理グループとポリシー）、LRN-004（ネットワーク）。パイプラインと ID の
細かいしくみは LRN-006（パイプラインと ID）で扱うので、この章の後に読んでもかまいません。

## 1. 払い出しとは

この基盤では、利用者が使う単位をサブスクリプションにしています。サブスクリプションの中のことは利用者が決め、
越えてはいけない枠は、管理グループに割り当てたポリシーが守ります。払い出しは、その「枠の中に置いたサブスクリプション」を、
すぐに使える状態で渡す操作です。

払い出し 1 件で作るものは、次のとおりです（[stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) の冒頭のコメントと、
同じディレクトリの `.tf` のファイル）。

```mermaid
flowchart LR
  D["払い出しの定義<br/>config/landing-zones/名前.yaml"] --> S["払い出しのスタック<br/>stacks/landing-zones"]
  S --> A["サブスクリプション<br/>（新しく作るか、既存）"]
  S --> P["管理グループへの配置"]
  S --> R["使う人へのロール割り当て"]
  S --> B["予算"]
  S --> C["共通の設定<br/>Defender、ログ、正常性の通知"]
  S --> N["VNet とサブネット"]
  S --> E["ポリシーの適用除外"]
  S --> G["エージェントのプロジェクト"]
  S --> K["申請したときだけ<br/>AI、データ、Databricks の一式"]
```

| ファイル | 作るもの |
|:--|:--|
| [main.tf](../../stacks/landing-zones/main.tf) | サブスクリプション、管理グループへの配置、リソースプロバイダーの登録、ロール割り当て、予算、共通の設定 |
| [network.tf](../../stacks/landing-zones/network.tf) | VNet、サブネット、NSG、経路表、ネットワークグループへの所属、Private DNS ゾーンへのリンク |
| [firewall.tf](../../stacks/landing-zones/firewall.tf) | ファイアウォールのある構成での経路、IP グループ、払い出しごとのルール |
| [exemptions.tf](../../stacks/landing-zones/exemptions.tf) | ポリシーの適用除外 |
| [dns.tf](../../stacks/landing-zones/dns.tf) | カスタムの Private DNS ゾーン |
| [flow-logs.tf](../../stacks/landing-zones/flow-logs.tf) | VNet フローログ |
| [agents.tf](../../stacks/landing-zones/agents.tf) | エージェントのプロジェクト |
| [services.tf](../../stacks/landing-zones/services.tf)、[data-service.tf](../../stacks/landing-zones/data-service.tf)、[databricks.tf](../../stacks/landing-zones/databricks.tf) | AI、データ、Databricks の一式（4.8） |
| [purchases.tf](../../stacks/landing-zones/purchases.tf) | 予約を買う ID へのロール |

## 2. 払い出しの定義

### 2.1 1 ファイルが 1 件

払い出しの定義は、`config/landing-zones/` の下の YAML のファイルです。1 ファイルが 1 件で、ファイル名（拡張子を除く）が
払い出しの名前になります。名前は、Azure のサブスクリプションの名前、予算の名前、state のファイル名などに入ります。
名前の決まりは、スタックの変数の検証にあります。

```hcl
variable "name" {
  description = "払い出しの名前。config/landing-zones/<名前>.yaml を読む。state は、払い出しごとに分ける。"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,28}[a-z0-9]$", var.name))
    error_message = "払い出しの名前は、英小文字で始まる 3〜30 文字（英小文字、数字、ハイフン）にしてください。"
  }
}
```

（[stacks/landing-zones/variables.tf](../../stacks/landing-zones/variables.tf) の 1〜9 行目）

### 2.2 項目

書ける項目は、スキーマ [schemas/landing-zone.schema.json](../../schemas/landing-zone.schema.json) が決めます。
スキーマ（JSON Schema）は、ファイルの形と値の範囲を機械で確かめるための定義です。同じスキーマを、CI の検証、ポータルの申請のフォーム、
説明の文が使います。

| 項目 | 必須 | 意味 | Azure では |
|:--|:--|:--|:--|
| `display_name` | 必須 | 何のためのサブスクリプションか | ポータルと通知に出る名前 |
| `owner` | 必須 | 責任者のメールアドレス | 予算と基盤のお知らせの宛先 |
| `management_group` | 必須 | `corp`（社内向け）、`online`（インターネット向け）、`sandbox`（試す場所） | サブスクリプションを置く管理グループ |
| `budget` | 必須 | 1 か月の予算 | 予算（課金は止めない） |
| `access` | 必須 | 使う人とロール | ロールの割り当て |
| `subscription_id` | 任意 | 既存のサブスクリプションを使うとき | 書かなければ、新しく作る |
| `workload` | 任意 | 新しく作るときの種類（DevTest など） | サブスクリプションの種類 |
| `defender_plans` | 任意 | Defender for Cloud の有料プラン | 書くと、全体の既定の代わりになる |
| `networks` | 任意 | リージョンごとの VNet の大きさとサブネット | IPAM から割り当てた VNet |
| `private_dns_zones` | 任意 | カスタムの Private DNS ゾーン | 接続用サブスクリプションのゾーン |
| `firewall_rules` | 任意 | Azure Firewall で通す通信 | 払い出しごとのルール（`production` の corp で効く） |
| `exemptions` | 任意 | 掛けないポリシー | ポリシーの適用除外 |
| `services` | 任意 | 基盤が中に作る一式（`ai`、`data`、`databricks`） | AI、データ、Databricks の一式（4.8） |
| `purchases` | 任意 | 予約の購入 | 予約（8 章） |
| `decommissioned` | 任意 | 使い終えた | 廃止用の管理グループへ移す（9 章） |
| `removed` | 任意 | 取り消す | 作ったものを消す（9 章） |

VNet の書き方は、模擬の払い出しの定義が見本になります。

`config/landing-zones/sales-portal.yaml` から（申請で書き換わるファイルなので、リンクにはしません）。

```yaml
networks:
  japaneast:
    size: 22
    subnets:
    - name: snet-app
      size: 26
    - name: snet-data
      size: 27
    - name: snet-batch
      size: 24
    - name: snet-test
      size: 24
```

`subnets` は、基盤が作るサブネットです（省略できます）。範囲は、Azure が VNet の中の空きから選びます。追加や変更は、利用者が自分で行えます。
`size` は、アドレスの範囲の大きさ（プレフィックス長）です。アドレスそのものは書きません。基盤が、IPAM（IP アドレス管理）の
プールから、空いている範囲を割り当てます。範囲を人が選ばないので、払い出しどうしでアドレスが重なりません。

> **やってみよう**: 手元でリポジトリを開き、`config/landing-zones/sales-portal.yaml` の `budget` の行を一時的に消して、
> `uv run alzkit validate --strict` を実行します。必須の項目が足りないと出ることを確かめたら、ファイルを元に戻します。
> 同じ検証が、CI（`.github/workflows/ci.yaml` の「Validate config」）と、ポータルの申請の提出のときにも動きます。

## 3. 1 件ずつの実行と state

### 3.1 スタックは 1 つ、実行は払い出しの数だけ

払い出しのスタックは `stacks/landing-zones` の 1 つだけです。変数 `name` で、どの払い出しかを渡します。
state（Terraform が、作ったものを覚えておくファイル）は、コンテナー `tfstate-landing-zones` の `<名前>.tfstate` に、
払い出しごとに分けて置きます。

[ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.md) で決めました。理由は 3 つあります。
1 つ目は、払い出しを足すのに要るものが定義のファイル 1 つになり、申請の PR も、レビューする人が見るものも、そのファイルだけになること。
2 つ目は、壊れ方が小さいこと。ある払い出しの VNet の削除が失敗しても、ほかの払い出しの変更は通ります。
3 つ目は、取り消しを、定義に 1 行書くだけの変更にできることです。

### 3.2 どの払い出しを扱うか

パイプラインが扱う払い出しの一覧は、`uv run alzkit ci landing-zones` が作ります
（[src/alzkit/ci.py](../../src/alzkit/ci.py) の `landing_zones`）。一覧に入るのは、次の 2 つです。

- 定義のファイルがあるもの
- 定義のファイルは消えたが、state にまだリソースが残っているもの（apply すると、残ったものを消す）

払い出しのパイプライン（[.github/workflows/vending.yaml](../../.github/workflows/vending.yaml)）は、さらに、定義が変わった払い出しだけに絞ります
（`--changed-from`）。変わったかどうかは `git diff --name-only --no-renames` で決めます。名前を変えた定義は、
消した定義と足した定義の両方に数えます。ワークフローのファイルだけを変えたときのように、どの定義も変わっていない実行は、すべてを扱います
（`select_landing_zones`）。

```mermaid
flowchart TD
  M["申請の PR がマージされる"] --> SET["Settings<br/>plan か apply か、変わった払い出し"]
  SET -->|チームの定義が変わった| EN["entra<br/>チームとアプリの登録"]
  SET --> LZ["払い出しごとのジョブ<br/>（並行。1 件の失敗で、ほかを止めない）"]
  EN --> LZ
  LZ --> PU["purchases<br/>購入のある払い出しだけ"]
  PU --> RP["Report<br/>失敗なら Issue"]
```

払い出しのパイプラインは、基盤のパイプライン（`landing-zone.yaml`）を起動しません。ほかの払い出しにも触れません。
どちらのパイプラインが動くかを、変えたファイルで分けることは、[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md) で決めました。
利用者の申請は回数が多いので、申請のたびに基盤全体を適用すると、待ち時間も、壊れたときの影響も大きくなるためです。
基盤のパイプラインは、毎日 03:37（日本時間）の定期実行で、基盤がデプロイ済みなら、すべての払い出しを適用し、手で変えられたものを定義どおりに戻します。

### 3.3 いつも、ブランチの最新の内容で動かす

申請で定義が変わるスタック（チーム、払い出し、予約の購入）だけは、ワークフローを起動したコミットではなく、ブランチの最新の内容で動かします。

```yaml
  # 申請で変わるスタック（基盤と払い出しの両方のパイプラインが適用するもの）は、
  # いつもブランチの最新の内容で扱う（PR では、PR の内容）。
  # 実行が始まったあとにマージされた申請を、起動したときの古い定義で巻き戻さないため。
  # ほかのスタックは、ワークフローを起動したコミット（空にすると、そうなる）。
  CHECKOUT_REF: >-
    ${{ contains(fromJSON('["entra", "landing-zones", "purchases"]'), inputs.stack)
    && github.event_name != 'pull_request' && github.ref || '' }}
```

（[.github/workflows/terraform.yaml](../../.github/workflows/terraform.yaml) の 56〜62 行目）

たとえば、毎日の実行が始まった後に、ある払い出しの申請がマージされたとします。毎日の実行が、起動したときのコミットの定義で
その払い出しを適用すると、マージしたばかりの変更を元に戻してしまいます。最新の内容で動かせば、それが起きません。
チームの定義（登録したばかりのアプリ）と、予約の購入の定義でも、同じことが起きるので、同じ扱いにしています。

### 3.4 plan と apply

`uv run alzkit ci vending-mode` が、plan と apply のどちらを行うかを決めます（[src/alzkit/ci.py](../../src/alzkit/ci.py) の `vending_mode`）。
`main` へのマージで、しかも基盤がデプロイ済みのときだけ apply です。基盤をデプロイしていない間にマージされた申請は、
次に基盤をデプロイしたときに、基盤のパイプラインがまとめて適用します。

### 3.5 リソースプロバイダーの登録

リソースプロバイダーは、サブスクリプションで Azure のサービスを使えるようにする登録です。払い出しのスタックは、
[config/stacks.yaml](../../config/stacks.yaml) の `landing-zones` の `resource_providers` にあるものを、払い出したサブスクリプションに登録します
（`main.tf` の `azapi_resource_action.provider`）。どのスタックが何を登録するかを設定に書き、plan の検査が、一覧にない登録を断ります。
[ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.md) で決めました。登録すると、そのサブスクリプションでそのサービスが使えるようになるので、
黙って増えてよいものではない、という考えです。登録は取り消しません。

もう 1 つ、ホストでの暗号化の機能（`EncryptionAtHost`）も登録します。基盤のガードレールが、仮想マシンにホストでの暗号化を求めるので、
これがないと、払い出したサブスクリプションに仮想マシンを 1 台も作れません。

## 4. 払い出しが作るもの

### 4.1 サブスクリプション

定義に `subscription_id` がなければ、サブスクリプションの別名（alias）を作って、新しいサブスクリプションを作ります。

```hcl
resource "azapi_resource_action" "subscription" {
  count = local.create ? 1 : 0

  type        = "Microsoft.Subscription/aliases@2021-10-01"
  resource_id = "/providers/Microsoft.Subscription/aliases/${local.root_id}-${var.name}"
  method      = "PUT"

  body = {
    properties = {
      displayName = "${local.root_id}-${var.name}"
      workload    = try(local.definition.workload, "Production")
    }
  }
  # 実行の記録は公開されるので、請求先は出さない。
  sensitive_body = {
    properties = { billingScope = sensitive(data.azapi_resource.billing[0].output.scope) }
  }
```

（[stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) の 147〜163 行目）

- 作る操作だけを行い、削除はしません。基盤を作り直しても、同じ名前で、同じサブスクリプションを使い続けます。
- 請求先（`billingScope`）の ID は公開しないので、設定のファイルにはありません。初期設定で選んだものを、種まきが
  state のリソースグループのタグに控え、スタックがそこから読みます。払い出し用の ID に、請求先でサブスクリプションを作れるロールを
  付けるのも、種まきです（[OPS-004](../operations/OPS-004-vending.md)）。
- 新しく作る流れは、実環境（Microsoft Customer Agreement）で、マージから実環境の検査まで、1 回で通ることを確かめてあります
  （2026-12-26）。適用は 2 段です。先にサブスクリプションだけを作り、払い出し用の ID の権限が効くのを待ってから、残りを作ります
  （[DES-006](../design/DES-006-vending.md)）。
- 既存のサブスクリプションを使うときは、払い出し用の ID（`vending`）に、そのサブスクリプションの所有者を、人が 1 回だけ割り当てます。

### 4.2 置き場所

サブスクリプションを、定義の `management_group` の管理グループに置きます（`azapi_resource.placement`）。
`decommissioned: true` なら、廃止用の管理グループに置きます。置き場所を変えると、いったん最上位の管理グループへ戻してから、
新しい管理グループに置きます。先に新しいほうへ置くと、元の配置の削除が失敗することが、実環境で分かったためです（`main.tf` のコメント）。

### 4.3 使う人

`access` の 1 項目は、相手とロールの組です。相手は次の 3 つのどれかで書きます。

| 書き方 | ロールが付く相手 |
|:--|:--|
| `team: <チーム>` | チームのセキュリティグループ（6 章） |
| `application: <チーム>/<アプリ>` | チームのアプリの登録のサービスプリンシパル |
| `principal_id: <オブジェクト ID>` | Entra ID のグループ、ユーザー、サービスプリンシパル |

ロールは `owner`（所有者）、`contributor`（共同作成者）、`reader`（閲覧者）の 3 つだけです。割り当ての名前は、
払い出しの名前と、相手とロールから `uuidv5` で決めます。plan のときに名前が決まるので、何度実行しても同じ割り当てになります。
同じ申請で足したチームやアプリは、PR の plan の時点では Entra ID にまだないので、その割り当ては plan に出ません。
マージの後は、チームのスタックが先に動くので、割り当てられます。

### 4.4 予算と共通の設定

予算 `budget-<名前>` を作ります。月末の見込みが 100% を超えたとき、実際の費用が 80% と 100% を超えたときに、責任者（`owner`）に
メールで知らせます。課金は止めません。新しく作ったサブスクリプションには、Azure が 48 時間は予算を作れないので、
48 時間たった後の最初の適用（毎日の定期実行など）で付きます。

どのサブスクリプションにも置く共通の設定（Defender for Cloud のプランと通知先、アクティビティログの送信、サービス正常性の通知）は、
モジュール [modules/subscription-settings](../../modules/subscription-settings/main.tf) が置きます。基盤用のサブスクリプションと同じ部品です
（[ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md)）。

### 4.5 ネットワーク

`networks` を書くと、リージョンごとに VNet を 1 つ作ります。ネットワークの全体の設計は LRN-004（ネットワーク）で扱うので、
ここでは払い出しに関わることだけを挙げます。

- アドレスは IPAM のプールから割り当てます。サブネットも、大きさだけを指定し、範囲は Azure が VNet の中の空きから選びます。
- 大きさは、申請で広げられますが、狭められません（[ADR-0046](../adr/ADR-0046-vnet-growth.md)）。
- `corp` の VNet は、AVNM（Azure Virtual Network Manager）のネットワークグループに入り、ハブにつながります。
  つながるのは、apply の 1〜2 分後です。
- `ai: true` の VNet（/21 以上の corp だけ）には、エージェント用（`snet-agents`、/24）、MCP サーバー用（`snet-mcp`、/26）、
  プライベートエンドポイント用（`snet-pe`、/26）、AI の入口用（`snet-gateway`、/27）のサブネットを、基盤が作ります
  （[ADR-0012](../adr/ADR-0012-ai-workloads.md)、[ADR-0045](../adr/ADR-0045-ai-workload-network.md)）。
- VNet の中（サブネットや NSG のルールの追加）は、利用者が変えてよい部分です。作った後の VNet 本体は差分の対象にしません。
  大きさ、DNS サーバー、基盤のサブネットに付ける経路表、タグだけは、基盤が持ち続けます（network.tf の `azapi_update_resource`）。

### 4.6 ポリシーの適用除外

`exemptions` の 1 項目が、ポリシーの適用除外 1 つになります（[exemptions.tf](../../stacks/landing-zones/exemptions.tf)）。

- 対象は `assignment: <管理グループ>/<割り当ての名前>` で書きます。ない割り当てや、割り当てにないポリシーの参照 ID を書くと、plan が失敗します。
  マージの前に分かります。
- 割り当ての代わりに `mcsb`（Defender for Cloud の推奨事項のもとになるポリシー）を書くと、MCSB の割り当てにまとめて掛けます。
- 範囲は、`resource_group` と `resource` で狭められます。狭いほうがよい、というのが基盤の方針です。
- `expires` を書くと、その日の終わり（協定世界時）まで効き、過ぎると次の実行で消えます。期限の 30 日前から、
  毎日の実行が Issue（ラベル `exemptions`）で知らせます。
- 作れるのは払い出し用の ID だけです。サブスクリプションの所有者（利用者）は、管理グループの割り当てを適用除外の対象にできないので、
  自分では作れません。

### 4.7 Private DNS ゾーンとファイアウォールのルール

`private_dns_zones` のゾーンは、利用者のサブスクリプションではなく、接続用サブスクリプションに作り、すべてのハブと、
この払い出しの VNet にリンクします（[ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.md)）。所有者と共同作成者には、
レコードを登録できるロールを、ゾーンごとに付けます。

`firewall_rules` は、ファイアウォールのポリシーの中に、払い出しごとのルールのまとまり `rcg-lz-<名前>`（優先度 20000）として入ります。
ファイアウォールがあるのは `production` の構成だけなので、`free` では書いても効きません。

### 4.8 基盤が中に作るサービス（AI、データ、Databricks の一式）

ふだん、サブスクリプションの中身は利用者が作ります。`services` に書いたものだけは、基盤が作り、作った後も設定を保ちます
（[services.tf](../../stacks/landing-zones/services.tf)、[data-service.tf](../../stacks/landing-zones/data-service.tf)、
[databricks.tf](../../stacks/landing-zones/databricks.tf)）。いまあるのは `ai`、`data`、`databricks` です。

AI の一式（`ai`。[ADR-0053](../adr/ADR-0053-ai-service.md)）:

- `rg-<名前>-ai` に、Microsoft Foundry と、その裏側（データの置き場所、鍵、監視）、AI の入口（API Management）、コンテナーの置き場を
  作ります。中身は [modules/ai-service](../../modules/ai-service/main.tf) です。
- `shared: true` は、会社で 1 つだけの、共有の一式です。使うチームは、チームの定義の `ai` に書きます。ほかの払い出しからは、
  ファイアウォールを通って届くので、ファイアウォールのある構成でだけ置けます。
- `shared` を付けないと、その払い出しに専用の一式です。使うチームは、`services.ai.users` に書きます。
- チームごとに、Foundry のプロジェクトが 1 つできます。メンバーの権限、使えるアプリ、月の費用の上限は、プロジェクトに付きます。
- 名前は、作るときに決まります（消した後に作り直すと変わる）。ポータルのチームの画面が、いまの接続先を Azure から読んで出します。

データの一式（`data`。[ADR-0054](../adr/ADR-0054-data-service.md)）:

- `rg-<名前>-data` に、Microsoft Fabric の容量（計算の大きさ）を作り、チームごとにワークスペースを 1 つ作ります。中身は
  [modules/data-service](../../modules/data-service/main.tf) です。共有と専用の分け方は、AI の一式と同じです。
- Fabric は、Microsoft が運用する SaaS です。VNet の中には入らず、だれが使えるかは、Entra ID のサインインと権限で決まります。
- 平日の決めた時間だけ動かすと、止めている間の料金がかかりません。止まっているときに申請が承認されると、パイプラインが、
  要るときだけ動かして、作って、元に戻します（[capacity.py](../../src/alzkit/capacity.py)）。

Databricks の一式（`databricks`。[ADR-0055](../adr/ADR-0055-databricks-service.md)）:

- `rg-<名前>-databricks` に、サーバーレスのワークスペースと、データを置く閉じたストレージを作り、チームごとに、カタログ（データの場所）と
  SQL の計算を 1 つずつ作ります。中身は [modules/databricks-service](../../modules/databricks-service/main.tf) です。
- ストレージは、AI の一式と同じ部品（[modules/encrypted-storage](../../modules/encrypted-storage/storage.tf)）で作ります。鍵での接続を止め、
  自社の鍵で暗号化し、ネットワークセキュリティ境界で閉じます。
- 中の設定は、払い出し用の ID が、Databricks のアカウントの管理者として作ります。会社で初めて使うときだけ、その管理者にする作業を、人が行います。
  パイプラインは、ワークスペースを先に作り、その作業が終わるのを待ってから、続きを作ります（[databricks.py](../../src/alzkit/databricks.py)）。

### 4.9 エージェントのプロジェクト

構成の相談と問い合わせのエージェントが、このサブスクリプションを読むために、Foundry の中にプロジェクト `lz-<名前>` を作ります
（[agents.tf](../../stacks/landing-zones/agents.tf)）。プロジェクトのマネージド ID には、このサブスクリプションの閲覧者だけを付けます。
エージェントが Azure を読むのはこの ID なので、利用者のエージェントが読めるのは、自分のサブスクリプションの中だけになります。
[ADR-0011](../adr/ADR-0011-agent-read-scope.md) で読む範囲を、[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md) でプロジェクトの分け方を決めました。
読む範囲を、指示文ではなく ID のロールで決めておけば、エージェントがどう答えても、権限の外は読めません。
廃止した払い出しでは、プロジェクトを消します。

## 5. 利用者がサブスクリプションの所有者になる

払い出しでは、利用者（責任者のチーム）にサブスクリプションの所有者を渡すのがふつうです。
[ADR-0033](../adr/ADR-0033-users-own-their-subscription.md) で決めました。権限を配るたびに申請が要ると、利用者は待たされ、
基盤管理者の承認も増えます。サブスクリプションを任せる単位にし、決まりはポリシーで守らせるほうが、どちらも楽になります。

所有者でも越えられないものがあるので、渡せます。

- ポリシーは管理グループに割り当ててあり、サブスクリプションの所有者は変えられません。
- 適用除外を作るには、割り当てそのものへの権限が要り、所有者は持っていません。適用除外は、定義に書いて申請します。

state に入れるものも、3 つに分けています。

| 区分 | 対象 | 利用者が変えたとき |
|:--|:--|:--|
| 基盤が管理し続ける | 配置、定義に書いたロールの割り当て、予算、Defender for Cloud、アクティビティログ、サービス正常性の通知、ネットワークグループへの所属、Private DNS ゾーンのリンク | 毎日の実行で、定義どおりに戻す |
| 最初だけ作って渡す | VNet、サブネット、NSG | 戻さない（VNet の大きさと DNS サーバー、付ける経路表、タグは戻す） |
| 利用者のもの | 利用者が作るリソースと、足したロールの割り当て | 触らない。state に入れない |

利用者のリソースを state に入れると、利用者が変えるたびに、基盤との差分になります。基盤は、自分が作ったものだけを見ます。

## 6. チームとアプリの登録

### 6.1 チームの定義

チームは、Entra ID のセキュリティグループです。払い出しの権限をチームに付けておくと、メンバー全員に効きます。
定義は `config/teams/<名前>.yaml`、スキーマは [schemas/team.schema.json](../../schemas/team.schema.json)、設計は
[DES-008](../design/DES-008-teams.md) です。

| 項目 | 意味 |
|:--|:--|
| `display_name`、`description` | 表示名と説明 |
| `admins` | チームの管理者（テナントにいる人の UPN か、オブジェクト ID）。ポータルで、メンバーを申請なしで足し引きできる |
| `applications` | アプリの登録。`web_redirect_uris` などの戻り先と、`federated_credentials`（GitHub Actions の環境か、マネージド ID） |
| `ai`、`data`、`databricks` | 会社で共有する一式を、このチームで使う（4.8）。`ai` には、月の費用の上限と、使うアプリも書ける |

### 6.2 entra スタックが作るもの

[stacks/entra/main.tf](../../stacks/entra/main.tf) が、Microsoft の `msgraph` プロバイダーで作ります。

- チームごとに、セキュリティグループ `<root_id>-team-<名前>`
- アプリごとに、アプリの登録（一意な名前 `<root_id>-app-<チーム>-<アプリ>`）、サービスプリンシパル、フェデレーション資格情報。
  シークレットと証明書は作りません
- グループの所有者は、このスタックの ID（`directory`）と、ポータルの ID。ポータルの ID は、チームのグループのメンバーだけを変えられます
- グループのメンバーは、Terraform では扱いません。チームの管理者が、ポータルの「チーム」で変えます

[ADR-0038](../adr/ADR-0038-teams-in-entra.md) で決めました。メンバーの出入りは頻繁なので、そのたびに PR と承認を通すと、利用者が待たされます。
チームの形（だれが管理者か、どのアプリがあるか）だけを定義と承認で決め、メンバーはチームの管理者に任せています。

`directory` の ID に与える Microsoft Graph の権限は、種まきが決めます（[src/alzkit/seed.py](../../src/alzkit/seed.py) の `GRAPH_PERMISSIONS`）。
`Application.ReadWrite.OwnedBy` と `Group.Create` のように、自分が所有者になったものだけを変えられる権限にしてあります。

### 6.3 払い出しとの結び付き

払い出しのスタックは、entra の state を読みません。チームのグループとアプリを、命名規則で決まる一意な名前（`uniqueName`）で
Microsoft Graph から探します（`main.tf` の `data "msgraph_resource" "team"` と `"application"`）。スタックどうしを
state でつながないので、片方を作り直しても、もう片方が壊れません。

チームの定義が変わった実行では、払い出しのパイプラインが、払い出しのスタックの前に entra スタックを動かします
（`src/alzkit/ci.py` の `runs_teams`）。同じ申請でチームと払い出しの権限を足しても、マージの後には、グループがある状態で割り当てられます。

![チームの画面で、メンバーを足し、使えるサブスクリプションを確かめる](../../portal/public/media/teams.gif)

### 6.4 消すときの注意

- グループを消すと、メンバーとロールの割り当ては戻りません。チームやアプリをやめる変更は、plan の検査
  （[tests/plan/test_destroy_guard.py](../../tests/plan/test_destroy_guard.py)）が止めます。同じ PR で
  [config/destroy-allowlist.yaml](../../config/destroy-allowlist.yaml) に、期限つきで許可を書きます。
- 消したアプリは、30 日間「削除済みの項目」に残り、その間は同じ一意な名前で作れません。定義に戻すと、entra スタックが、残っているものを
  完全に消してから作ります。アプリケーション ID は新しくなります。
- entra スタックは、基盤を削除しても、ふだんは削除しません（`config/stacks.yaml` の `destroy: on_request`）。

### 6.5 アカウントの作成

チームに入る人に、テナントのアカウントがないときは、チームの管理者が「アカウントの作成」を申請します。これは PR になりません。
承認の後、申請した人が受け取るときに、ポータルが Entra ID にアカウントを作り、はじめのパスワードを、申請した人にだけ 1 回見せます。
基盤管理者には、パスワードは出ません（[DES-008](../design/DES-008-teams.md) の 10.6）。

## 7. 申請が PR になる

### 7.1 道筋

ポータルは、基盤や払い出しを変える権限を持ちません。申請は、設定ファイルの変更として PR になり、手で作った PR と同じ検査、plan、承認、
apply を通ります。[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md) で決めました。変更の道筋を 1 本にすると、
どの変更にも同じ検査と記録が掛かり、ポータルが乗っ取られたときに PR で変えられる範囲も、設定ファイルの範囲に限られます。
PR のほかにできるのは、チームのメンバーの足し引き、アカウントの作成と、`main` の内容でのデプロイ、削除、やり直しの起動です。

```mermaid
sequenceDiagram
  actor U as 利用者
  participant P as ポータル
  participant G as GitHub
  actor A as 基盤管理者
  U->>P: 申請（フォームはスキーマから作る）
  P->>P: CI と同じ検証
  P->>G: ブランチ、コミット、PR
  G->>G: 検査と plan
  A->>P: 承認
  P->>G: PR をマージ
  G->>G: 払い出しのパイプラインが適用
  P-->>U: 進み具合
```

- PR の題は「申請 <番号>: <種類>（<対象の名前>）」です。本文には、番号、種類、対象のファイル、（予約の購入なら）概算と、ポータルの申請の画面へのリンクだけを書きます。申請者の名前と理由は、
  ポータルの記録にだけ置き、リポジトリには出しません（`src/alzportal/requests.py` の `_send`）。
- 承認できるのは「承認待ち」（検査がすべて通ったもの）だけです。ポータルは、承認の時点の PR の先頭のコミットを指定して、
  squash でマージします。だれが承認したかは、マージの前にポータルの記録に書きます。
- 1 つの払い出し（チーム）に、進行中の申請は 1 つだけです。重なると、後からマージするほうが止まります。
- 申請の PR を、GitHub で直接マージしたり閉じたりしません。だれが承認したかが、ポータルの記録に残らなくなります（[OPS-004](../operations/OPS-004-vending.md)）。

![利用者が払い出しを申請し、進み具合を見る](../../portal/public/media/request.gif)

### 7.2 申請の種類

申請の種類は [src/alzportal/request_kinds.py](../../src/alzportal/request_kinds.py) の `KINDS` にあります。種類は、どのファイルのどの項目を変えるかで決まります。
問い合わせだけは `KINDS` になく、`src/alzportal/requests.py` の `ask` が扱います。

| 変えるファイル | 種類 |
|:--|:--|
| 払い出しの定義 | サブスクリプションの払い出し、VNet の払い出しと拡張、権限の付与、予算の変更、表示名と責任者の変更、ポリシーの適用除外、Defender for Cloud のプランの変更、予約の購入、Private DNS ゾーンの作成、ファイアウォールの穴あけ、AI の一式、データの一式、Databricks の一式、サブスクリプションの廃止 |
| チームの定義 | チームの作成、チームの変更、アプリの登録、AI を使う、データを使う、Databricks を使う |
| （PR にしない） | アカウントの作成、問い合わせ |
| 基盤の設定（`config/settings.yaml`） | アドレスの予約と解放、基盤の設定、基盤全体の適用除外、ファイアウォールの共通ルール、基盤の構成 |

基盤の設定の種類は、LRN-009（ポータルの操作）で扱います。払い出しの取り消し（`removed`）は、申請の種類にありません。
VNet などを消すので、基盤管理者が PR で行います。

### 7.3 ポータルが変えられる範囲の守り

ポータルの GitHub App が関わった PR は、`config/landing-zones/`、`config/teams/`、`config/settings.yaml` のほかを変えていると、
CI の最初の手順で失敗します。この検査はワークフローのファイルに直接書いてあり、App にはワークフローのファイルを変える権限がありません。

```bash
          changed="$(git diff --name-only --no-renames origin/main...HEAD)"
          outside="$(grep -v -e '^config/landing-zones/' -e '^config/teams/' -e '^config/settings\.yaml$' <<< "$changed" || true)"
          if [ -n "$outside" ]; then
```

（[.github/workflows/ci.yaml](../../.github/workflows/ci.yaml) の 55〜57 行目）

この検査が効くのは、`main` を保護して、PR と検査 `Static checks` の合格を必須にしてあるときです。保護の設定は、初期設定の手順に入っています
（LRN-008（運用））。

## 8. 予約の購入

予約は、一定の期間の分を前もって買い、従量課金より安くするしくみです。払い出しの定義の `purchases` に書き、ほかの変更と同じく申請と承認で通します。
[ADR-0037](../adr/ADR-0037-reservation-purchases.md) で決めました。

- 買うのは `purchases` スタック（[stacks/purchases/main.tf](../../stacks/purchases/main.tf)）です。払い出しのスタックの後に、購入のある払い出しだけを、
  払い出しごとに 1 回ずつ実行します。
- 買う ID は、専用の `purchasing` です。払い出しのスタックが、購入のあるサブスクリプションにだけ、予約の購入者のロールを直接付けます
  （[purchases.tf](../../stacks/landing-zones/purchases.tf)）。上の階層から受け継いだロールでは、Azure が買わせないことが、実環境で分かっています。
- 予約は取り消せない取引です。書いた項目は、変えることも消すこともできません。plan の検査（[tests/plan/test_purchases.py](../../tests/plan/test_purchases.py)）が断ります。
  買い足すときは、新しい項目を足します。
- 1 回の申請で新しく買う分の合計には、上限があります（`config/settings.yaml` の `purchases`。いまは 300,000 円）。PR の plan では小売価格からの概算で、
  apply の直前の plan では Azure の見積もりで比べます。
- `purchases` スタックは、基盤を削除しても削除しません（`destroy: never`）。作り直した基盤で、買ってある予約を新しい購入と数えないためです。

## 9. 廃止と取り消し

| | 廃止（`decommissioned: true`） | 取り消し（`removed: true`） |
|:--|:--|:--|
| 申請 | 「サブスクリプションの廃止」 | なし（基盤管理者が PR を出す） |
| サブスクリプション | 廃止用の管理グループへ移る | 最上位の管理グループの直下へ戻る |
| 利用者のリソース | 消えない。新しいリソースは作れなくなる | ほかのリソースグループのものは消さない。ネットワークのリソースグループに置いたものは、一緒に消える。VNet を使っているものが残っていると、VNet の削除が失敗する |
| 基盤が作ったもの | 残る（エージェントのプロジェクトと適用除外は消える） | ロール割り当て、予算、VNet、AI・データ・Databricks の一式（中のデータも）などを消す |

廃止を戻すときは、`decommissioned: true` の行を消します。

取り消すときは、`removed: true` を書いた定義をマージし、消し終えてからファイルを消します。`modules/config` は、`removed: true` の定義を
「定義がないもの」として扱うので、スタックは作ったものを消します。

`removed: true` を書かずに定義のファイルを消すと、VNet のある払い出しでは、plan の検査が「許可のない削除」で失敗します。
誤ってファイルを消したときに、VNet を消さないための守りです。

## 10. 模擬利用者とサンプルアプリ

利用者の権限で操作して、初めて分かる問題があります。人のアカウントは多要素認証のために自動化できないので、
模擬の利用者をチームのアプリにしました（[ADR-0019](../adr/ADR-0019-mock-users-and-sample-apps.md)）。

- 模擬の払い出し `sales-portal` と、そのチーム `sales-portal` のアプリ `web` があります。アプリには、このリポジトリの GitHub Actions の環境
  `sample-sales-portal` を信頼するフェデレーション資格情報が付いています。払い出しの定義の `access` で、このアプリに所有者を付けています。
- サンプルアプリは [samples/](../../samples/README.md) にあり、Bicep と Azure CLI で書いてあります。利用者が自分で持つコードにあたります。
- ワークフロー [samples.yaml](../../.github/workflows/samples.yaml) を手で起動し、`deploy`、`check`、`destroy` を選びます。
  仮想マシンが動いている間は、1 時間に 13 円ほどかかるので、確かめたら `destroy` で消します。
- 確認の筋書きと結果は [OPS-005](../operations/OPS-005-end-to-end-check.md) に残します。

## 11. うまくいかないとき

[OPS-004](../operations/OPS-004-vending.md) の表から、よく出るものを挙げます。

| 起きること | 原因と対処 |
|:--|:--|
| 配置（`placement`）が `AuthorizationFailed` で失敗し続ける | 払い出し用の ID が、既存のサブスクリプションの所有者でない。所有者を割り当てて、ジョブをやり直す |
| サブスクリプションの作成が `SubscriptionCountReachedLimit` で失敗する | 課金アカウントのサブスクリプション数の上限。既存のものを使うか、Azure のサポートに引き上げを頼む |
| plan が `data.azapi_resource.exempted_assignment` の `Resource not found` で失敗する | 適用除外の `assignment` に、ない割り当てを書いている |
| plan の検査が「許可のない削除」で失敗する | 取り消しに `removed: true` を書いていない |
| 承認で「PR をマージできませんでした」と出る | 申請の後に、同じファイルが別の PR で変わった。差し戻して、出し直してもらう |
| ポータルで、チームのメンバーを変えられない（403） | ポータルの ID が、そのグループの所有者でない。Entra 管理センターで、所有者にポータルの ID を足す |

## 確かめよう

```quiz
? 払い出しの state を、払い出しごとに分けている主な理由はどれですか。
- Terraform は、1 つの state に 100 個を超えるリソースを置けないから
+ ある払い出しの失敗が、ほかの払い出しの変更を止めないようにし、足すのも取り消すのも定義のファイルの変更だけで済ませるため
- 払い出しごとに、別の Azure のテナントを使うから
> ADR-0026 で決めました。state が 1 つだと、1 件の VNet の削除の失敗で、すべての払い出しの apply が止まります。分けると、申請の PR は定義のファイル 1 つになり、取り消しも removed: true の 1 行で済みます。Terraform の上限やテナントの違いは関係ありません。
```

```quiz
? 毎日の実行が動いている途中で、ある払い出しの申請がマージされました。申請で定義が変わるスタックが、ブランチの最新の内容で動くのはなぜですか。
- 最新の内容のほうが、plan が速いから
- ほかのスタックと同じ動きにそろえるため
+ 起動したときの古い定義で適用すると、マージされたばかりの申請を元に戻してしまうから
> terraform.yaml の CHECKOUT_REF のコメントにあるとおりです。申請で定義が変わるスタック（チーム、払い出し、予約の購入）だけを、ブランチの最新の内容で動かします。ほかのスタックは、起動したコミットで動くので、そろえたわけではありません。
```

```quiz
? 利用者がサブスクリプションの所有者でも、基盤のガードレールを外せないのはなぜですか。
- 所有者のロールから、ポリシーの操作を外したカスタムロールを渡しているから
+ ポリシーは管理グループに割り当ててあり、適用除外を作るにも割り当てへの権限が要るが、サブスクリプションの所有者はそれを持たないから
- ポータルが、利用者の Azure の操作をすべて止めているから
> ADR-0033 のとおり、渡すのは組み込みの所有者です。枠は、管理グループのポリシーで決めます。適用除外は、払い出しの定義に書いて申請し、払い出し用の ID が作ります。ポータルは利用者の Azure の操作に関わりません。
```

```quiz
? 同じ申請で、新しいチームと、そのチームへの払い出しの権限を足しました。PR の plan に、そのチームへのロールの割り当てが出ないのはなぜですか。
+ チームのグループが Entra ID にまだないので、払い出しのスタックは、見つからないチームの割り当てを PR の plan では飛ばすから
- 払い出しのスタックが、entra の state を読めないから
- チームへの権限は、マージの後に人が手で付けるものだから
> 払い出しのスタックは、グループを一意な名前で Microsoft Graph から探します。PR の時点ではまだないので、割り当てを飛ばします。マージの後は、払い出しのパイプラインが entra スタックを先に動かすので、グループがある状態で割り当てられます。entra の state は、もともと読まない設計です。
```

```quiz
? 使い終えた払い出しの定義のファイルを、removed: true を書かずに消して PR を出しました。VNet のある払い出しでは、何が起きますか。
- ファイルがないので、パイプラインはその払い出しを扱わず、何も起きない
- サブスクリプションごと削除される
+ plan の検査が「許可のない削除」で失敗し、VNet は消えない
> 定義が消えても、state にリソースが残っている払い出しは一覧に入り、apply で消そうとします。誤って消すのを防ぐため、tests/plan/test_destroy_guard.py が、removed: true のない削除を止めます。サブスクリプションそのものは、どの場合も消しません。
```

## まとめ

- 払い出しは、定義のファイル 1 つから始まります。項目と値の範囲はスキーマが決め、CI とポータルが同じ検証を掛けます。
- スタックは 1 つで、払い出しごとに別の state で、並行して実行します。申請では、変わった払い出しだけを扱います。
- 利用者には所有者を渡し、枠は管理グループのポリシーで守ります。state には、基盤が作ったものだけを入れます。
- チームはセキュリティグループで、メンバーはチームの管理者が変えます。払い出しは、チームとアプリを一意な名前で探して、ロールを付けます。
- 申請は PR になり、検査、承認（マージ）、パイプラインの適用を通ります。ポータルが変えられるのは、決まった設定ファイルだけです。

## もっと詳しく

- [DES-006 詳細設計書（払い出し）](../design/DES-006-vending.md): 定義の項目、実行と state、ネットワーク、取り消し、予約の購入の設計
- [DES-008 詳細設計書（チームとアプリの登録）](../design/DES-008-teams.md): チームの定義、作るもの、権限、ポータルのチームの画面
- [OPS-004 払い出しの手順](../operations/OPS-004-vending.md): 承認、払い出す、変える、廃止、取り消し、うまくいかないとき
- [OPS-005 通しの確認](../operations/OPS-005-end-to-end-check.md): 模擬利用者とサンプルアプリで確かめた筋書きと結果
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md): ポータルの申請を PR にする
- [ADR-0012](../adr/ADR-0012-ai-workloads.md): AI ワークロードの置き場所と、AI 用の VNet
- [ADR-0019](../adr/ADR-0019-mock-users-and-sample-apps.md): 模擬利用者とサンプルアプリ
- [ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.md): リソースプロバイダーをスタックごとに宣言する
- [ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.md): 払い出しごとに 1 回ずつ実行する
- [ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md): だれの変更かで、パイプラインを分ける
- [ADR-0033](../adr/ADR-0033-users-own-their-subscription.md): 利用者がサブスクリプションの所有者になる
- [ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md): エージェントを Foundry のプロジェクトで分ける
- [ADR-0037](../adr/ADR-0037-reservation-purchases.md): 予約の購入
- [ADR-0038](../adr/ADR-0038-teams-in-entra.md): チームを Entra ID のグループにする
- [GUIDE-001 ポータルの使い方](../guide/GUIDE-001-portal.md): 利用者から見た申請とチームの画面
