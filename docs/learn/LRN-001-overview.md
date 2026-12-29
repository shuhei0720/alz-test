---
id: LRN-001
title: 全体像と思想
status: approved
updated: 2026-12-29
summary: この基盤が何で、なぜこの形なのか。常設部分、スタック、プロファイル、原則
minutes: 30
---

# 全体像と思想

この章では、基盤の全体の形と、その形を決めた考え方を説明します。
基盤管理者は、設定を変えたり、新しい部品を足したりするたびに、「この変更は決まりに合っているか」を自分で判断します。
そのための地図と物差しを、最初に手に入れます。

## この章で分かること

- この基盤が何をして、何をしないかを説明できる
- 基盤を削除しても残るものと、その理由を説明できる
- スタックの並びと、`free` と `production` のプロファイルの違いを説明できる
- 原則（azapi だけ、申請は PR、検証用の階層が先、シークレットを持たない、など）と、それを決めた ADR の場所が分かる
- どの話題をどの章で深く学ぶかが分かる

前提: なし

## 1. この基盤は何か

このリポジトリは、Azure の**基盤**を Terraform で作り、運用するためのものです。
基盤とは、すべてのワークロードが共有する部分のことです。管理グループ、ポリシー、ハブのネットワーク、ログ基盤がこれに当たります。
Microsoft の用語では「プラットフォームランディングゾーン」と呼びます。

基盤の上で、社内の**利用者**（ワークロードを動かすチーム）は、セルフサービスで Azure を使い始めます。
利用者はポータルで申請し、**払い出し**を受けます。払い出しとは、申請に応じてサブスクリプションと、その一式
（管理グループへの配置、権限、予算、VNet など）を用意することです。

対象は Azure テナント 1 つです。学習と検証に使う環境なので、基盤は何度も作っては消します。
ただし、設計と運用は本番と同じ水準にします（[要件定義書](../requirements/REQ-001-requirements.md) の 2 章）。

| この基盤がすること | この基盤がしないこと |
|:--|:--|
| 管理グループの階層を作り、ALZ のポリシーを版を固定して掛ける | 利用者のワークロードを作る、動かす、消す（申請で作る AI・データ・Databricks の一式を除く） |
| ハブのネットワーク、Private DNS、ログ基盤を置き、Defender for Cloud を設定する | 外部のモジュール（AVM など）を使う |
| 申請に応じて、サブスクリプションを払い出す | ポータルから Azure を直接変える |
| 基盤全体を、ポータルの管理者用の画面から作り、消す | シークレットや証明書を保管する |
| 費用、セキュリティ、準拠を、ポータルで見せる | 1 つのリポジトリで、複数のテナントを扱う |

基盤を削除しても、払い出したサブスクリプションそのものは消しません。基盤が作ったもの（接続、ロール、予算など）だけを外します
（[ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.md)）。
サブスクリプションは、最上位の管理グループの直下に戻ります（[stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) の `placement`）。
利用者がほかのリソースグループに作ったワークロードには触れません。払い出しのネットワークのリソースグループと、
申請で作った AI・データ・Databricks の一式は、中に利用者が置いたものやデータごと消えます。

`samples/` にあるサンプルアプリは、通しの確認に使うものです。基盤の一部ではありません。

## 2. 常設部分と、作って消せる基盤

全体を 2 つに分けます。**常設部分**と、**基盤**です。
[ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.md) で決めました。

- **常設部分**は、基盤を削除しても残す部分です。state 用のストレージ、CI 用の ID、セルフサービスポータルが入ります。
- **基盤**は、まとめて作り、まとめて消せる部分です。

常設部分は、`config/platform.yaml` の `control_plane.subscription_id` で指す、**常設部分用のサブスクリプション**に置きます。
このサブスクリプションは、基盤の管理グループ階層に入れません。

```mermaid
flowchart LR
  subgraph always["常設部分（基盤を削除しても残る）"]
    state["state と CI 用の ID"]
    portal["ポータル"]
    top["最上位の管理グループ"]
  end
  subgraph platform["基盤（まとめて作り、まとめて消せる）"]
    hier["階層とポリシー"]
    mgmt["ログとセキュリティ"]
    net["ハブのネットワーク"]
    kept["ふだんは残すスタック<br>ログの書き出し先、チーム、予約の購入"]
  end
  lz["払い出したサブスクリプション"]
  repo["リポジトリ"]
  portal -- "申請を PR にする" --> repo
  repo -- "パイプライン（OIDC）" --> platform
  repo -- "パイプライン（OIDC）" --> lz
  portal -. "読むだけ" .-> platform
  hier -- "ポリシー" --> lz
```

### なぜ分けるのか

理由は 3 つあります。

1. 基盤を消しても、ポータル、申請の記録、文書、基盤を作り直す手段が残ります。
2. ポータルが基盤に依存しないので、基盤がない状態から、ポータルの操作で作り始められます。
3. 削除を、ふだんの変更の経路から切り離せます。設定の誤りで、全体が消えることがありません。

その代わり、常設部分用のサブスクリプションには、基盤のポリシーが効きません。
タグやリージョンなどの決まりは、常設部分のスタック自身で守り、実環境テストで確かめます。

### 基盤を削除しても残るもの

残るものは、常設部分だけではありません。基盤の中にも、ふだんの削除では残すスタックと、いつも残すスタックがあります。
[config/stacks.yaml](../../config/stacks.yaml) の `layer` と `destroy` が、この区別を表します。

```yaml
# identity:       apply に使う CI 用の ID の名前。GitHub の環境の名前と同じ
# layer:          control-plane = 常設部分（基盤を削除しても残す）
#                 landing-zone  = 基盤（まとめてデプロイ・削除する）
#                 portal        = ポータル（常設部分に置く。ポータルのパイプラインがデプロイする）
# resource_types: このスタックが作成・変更・削除してよいリソースの種類。
#                 plan にこれ以外の種類があれば、plan の検査が失敗する
# resource_providers: このスタックが、デプロイ先のサブスクリプションに登録するリソースプロバイダー。
#                 plan にこれ以外の登録があれば、plan の検査が失敗する
# destroy:        基盤を削除するときの扱い。書かなければ、削除する。
#                 on_request = ふだんは残し、「残すものも消す」を選んだときだけ削除する
#                 never      = 削除しない（取り消せないものを持つスタック）
```

（[config/stacks.yaml](../../config/stacks.yaml) の 3〜13 行目）

| 残るもの | だれが作るか | 区分 | 残す理由 |
|:--|:--|:--|:--|
| state 用のストレージ、最初の ID（plan、bootstrap、directory、management、vending、ポータル） | 種まき | 常設部分 | パイプラインの土台。消すと、何も動かせない |
| 最上位の管理グループ `<root_id>` と `<root_id>-canary` | 種まき | 常設部分 | 基盤の置き場所。パイプラインの権限を、この 2 つに絞る |
| 残りの CI 用の ID、スタックごとの state の置き場所、ロール割り当て | `bootstrap` スタック | 常設部分（`control-plane`） | 後ろのスタックが使う |
| ポータル | 種まき（置き場所）と `portal` スタック | 常設部分（`portal`） | 基盤がなくても動き、基盤のデプロイを起動する入口になる |
| ログの不変の書き出し先 | `log-archive` スタック | 基盤（`destroy: on_request`） | 監査のログ。基盤を作り直しても、同じ書き出し先を使い続ける |
| チームとアプリの登録（Entra ID） | `entra` スタック | 基盤（`destroy: on_request`） | グループを消すと、メンバーとロールの割り当てが失われる |
| 予約の購入 | `purchases` スタック | 基盤（`destroy: never`） | 予約は取り消せない取引。作り直した基盤で、買ってある予約を新しい購入として扱わないため |

**種まき**は、人の権限で 1 回だけ行う初期構築です。公開の紹介ページから始める、初期設定の画面で進めます
（コマンドなら `uv run alzkit seed apply`）。パイプラインが動くための土台を作ります。詳しくは [LRN-006](LRN-006-pipelines-and-identities.md) で扱います。

ポータルの「構成図」は、管理グループ、サブスクリプション、ネットワーク、主なリソースを実環境から読んで描きます。
要素ごとに、正常、差分あり、未デプロイなどの状態を出すので、基盤がいまどこまであるかが分かります。

![構成図で、管理グループ、サブスクリプション、ネットワークの状態を見る](../../portal/public/media/diagram.gif)

## 3. スタックと、その順番

**スタック**とは、state を分けた Terraform の単位です。`stacks/` の下に、スタックごとのディレクトリがあります。
state をスタックごとに分けるのは、あるスタックの失敗や誤操作が、ほかのスタックに及ばないようにするためです
（[ADR-0003](../adr/ADR-0003-stacks-and-identities.md) で決めました）。

スタックの一覧は [config/stacks.yaml](../../config/stacks.yaml) です。パイプラインは、上から順にデプロイし、下から順に削除します。

```mermaid
flowchart LR
  b["bootstrap<br>常設部分"] --> c1["management-groups-canary<br>階層"]
  subgraph canary["検証用の階層"]
    c1 --> c2["policy-canary<br>ポリシー"]
  end
  c2 --> p1["management-groups<br>階層"]
  subgraph prod["本番"]
    p1 --> p2["log-archive<br>ログの書き出し先"] --> p3["management<br>管理"] --> p4["connectivity<br>接続"] --> p5["policy<br>ポリシー"]
    p5 --> p6["entra<br>チーム"] --> p7["landing-zones<br>払い出しごと"] --> p8["purchases<br>予約の購入"]
  end
```

| スタック | 持つもの | apply に使う ID | 基盤の削除で |
|:--|:--|:--|:--|
| `bootstrap` | スタックごとの state の置き場所、CI 用の ID と信頼、ロール割り当て | bootstrap | 残す（常設部分） |
| `management-groups-canary` | 検証用の階層。本番と同じ構成で、サブスクリプションは置かない | bootstrap | 消す |
| `policy-canary` | ALZ のポリシーを、検証用の階層に掛ける | governance | 消す |
| `management-groups` | 本番の階層と、基盤用サブスクリプションの配置 | bootstrap | 消す |
| `log-archive` | ログの不変の書き出し先 | management | 残す |
| `management` | ログ用のワークスペース、データ収集ルール、通知、予算、Defender for Cloud の設定、Sentinel | management | 消す |
| `connectivity` | AVNM、IPAM のプール、ハブ VNet、Private DNS ゾーン。`production` では Firewall なども | connectivity | 消す |
| `policy` | 検証用で確かめたポリシーを、本番の階層に掛ける | governance | 消す |
| `entra` | チームのグループと、アプリの登録 | directory | 残す |
| `landing-zones` | 払い出し。1 件につき state が 1 つ | vending | 消す |
| `purchases` | 予約の購入。購入のある払い出し 1 件につき state が 1 つ | purchasing | 残す |
| `portal` | ポータルのアプリ、サインインの設定、定期通知のジョブなど | portal | 残す（常設部分） |

並びには、それぞれ理由があります。

- **検証用の階層が先**です。管理グループを対象にする変更（階層、ポリシー）は、本番と同じ構成の検証用の階層に先に入れます。
  実環境テストに合格してから、本番へ進みます（[ADR-0027](../adr/ADR-0027-canary-first.md)）。
- **ポリシーは、基盤のリソースの後**です。ポリシーは、ログの保存先や Private DNS ゾーンを参照し、削除から守ります。
  リソースが先にでき、ポリシーが先に消える順にします（[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md)）。
- **払い出しは、ポリシーの後**です。払い出したサブスクリプションには、作った時点からポリシーが掛かります。

スタックどうしは、ほかのスタックの state を読みません。値は、命名規則から組み立てたリソース ID か、実環境から読みます。
state には機密になりうる値が入るので、読む側に、相手の state 全体の読み取り権限を持たせないためです。

スタックごとに、扱ってよいリソースの種類（`resource_types`）と、登録するリソースプロバイダー（`resource_providers`）を書きます。
plan にそれ以外があれば、plan の検査が失敗します（[ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.md)、
[DES-002](../design/DES-002-control-plane.md)）。スタックが何を扱い、何を登録するかを、レビューと検査の対象にするためです。
登録すると、そのサブスクリプションでそのサービスを使えるようになります。黙って増えてよいものではありません。

## 4. 設定、プロファイル、切り替え項目

### 入力は 2 つのファイル

基盤全体の入力は、2 つのファイルに書きます。

| ファイル | 書くこと | 変え方 |
|:--|:--|:--|
| [config/platform.yaml](../../config/platform.yaml) | テナント、基盤用と常設部分用のサブスクリプション、リポジトリ、サブスクリプションを新しく作れるか | PR と、種まきのやり直し |
| [config/settings.yaml](../../config/settings.yaml) | リージョンとアドレス空間、予算、通知先、共通タグ、基盤の構成（プロファイルと切り替え項目）など | ポータルの申請（PR でも変えられる） |

種まきで決めるものと、運用で変えるものを分けています。ポータルの申請で変えられるのは、後のほうだけです。
リポジトリは公開しているので、ここに書いた値はだれでも読めます。シークレットは書きません。

このほか、払い出しの定義（`config/landing-zones/<名前>.yaml`）とチームの定義（`config/teams/<名前>.yaml`）があります。
どのファイルも、`schemas/` の JSON Schema で検証します。

### プロファイルと切り替え項目

高額な部品と任意の機能は、**切り替え項目**にしています。部品を置くか、どの SKU にするか、どの機能を使うかを決める設定です。
いまは 19 個あり、定義は [schemas/toggles.schema.json](../../schemas/toggles.schema.json) だけに置きます。

```json
    "firewall": {
      "title": "Azure Firewall",
      "description": "ハブに Azure Firewall を置く。無効のときは、corp のスポークはインターネットへの出口を持たない。",
      "x-cost": "Azure Firewall の時間料金と、通したデータの量",
      "x-en": {
        "description": "Places Azure Firewall in the hub. When disabled, corp spokes have no outbound path to the internet.",
        "x-cost": "Hourly charge of Azure Firewall and the amount of data processed"
      },
      "type": "boolean"
    },
```

（[schemas/toggles.schema.json](../../schemas/toggles.schema.json) の 13〜22 行目）

`x-cost` は、その項目で何に費用がかかるかを書く欄です。ポータルの「基盤の構成」の画面にも出ます。`x-en` は、英語の画面に出す文です（[ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.md)）。

切り替え項目の値の組を、**プロファイル**と呼びます。`config/profiles/` に 2 つあります。

| プロファイル | 内容 | 月額の目安（2026 年 12 月の定価） |
|:--|:--|:--|
| `free` | 費用のかかる部品（Azure Firewall、ゲートウェイ、Bastion など）を置かない | 約 65〜75 ドルと、払い出し 1 件あたり約 5 ドル（VNet つきなら約 20 ドル） |
| `production` | すべての部品を、上位の SKU で置く | 約 8,200 ドル（リージョン 2 つ）と、ログの従量分 |

金額は [要件定義書](../requirements/REQ-001-requirements.md) の NFR-CST-01 と NFR-CST-02 の目安です。

`free` と `production` で値が違ってよいのは、費用のかかる項目（`x-cost` のある項目）だけです。
ポリシーの強制など、費用のかからない設定は同じにします。`free` は、`production` と同じ決まりを、費用のかかる部品なしで試すための構成だからです。
この決まりは、単体テスト `test_free_differs_from_production_only_where_it_costs_money`
（[tests/unit/test_config.py](../../tests/unit/test_config.py)）が確かめます。

使うプロファイルは、`config/settings.yaml` の `profile` で選びます。
プロファイルから変えたい項目だけを、同じファイルの `toggles` に書きます。
入力を YAML にし、高額な部品をプロファイルで切り替えることは [ADR-0004](../adr/ADR-0004-yaml-and-profiles.md) で、
項目ごとに変えられるようにすることは [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.md) で決めました。
プロファイルだけでは、「Defender のプランだけ減らす」「VM の監視だけ止める」ができず、
プロファイルのファイルを足すしかなかったからです。上書きを 1 か所（`toggles`）に限るので、いまの値は 2 つのファイルを読めば分かります。

設定を読む処理は、Terraform（[modules/config](../../modules/config/main.tf)）と Python（[src/alzkit/config.py](../../src/alzkit/config.py)）の両方にあります。
Terraform はデプロイに、Python は検証、テスト、ポータルに使います。
両方の結果が一致することを、[tests/unit/test_terraform_parity.py](../../tests/unit/test_terraform_parity.py) が確かめます。

> **やってみよう**
>
> 設定を検証します。Azure への接続は要りません。
>
> ```bash
> uv run alzkit validate
> ```
>
> `config/settings.yaml` の `toggles` に `log_replication: true` と `vm_insights: true` を両方書いてから、もう一度実行します。
> 「併用できません」という問題が出ます。確かめたら、元に戻します。

## 5. 原則

ここからは、基盤のあちこちに効いている原則を見ます。新しいものを足すときは、ここに合っているかを確かめます。

### azapi だけを使う

Terraform のプロバイダーは、リソースの作成と読み取りに `azapi` だけを使います。
例外は 4 つです。`alz` プロバイダーは、ALZ のポリシーライブラリを読むデータソースとしてだけ使います。
`msgraph` プロバイダーは、Entra ID のオブジェクト（チームのグループ、アプリの登録）にだけ使います。
`fabric` プロバイダーは、Microsoft Fabric のワークスペースと、その権限にだけ使います。
`databricks` プロバイダーは、Databricks の中の設定にだけ使います。
AVM などの外部モジュールは使いません。

[ADR-0002](../adr/ADR-0002-azapi-only.md) で決めました。理由は 3 つです。
`azapi` は Azure Resource Manager の API をそのまま書くので、新しい機能（AVNM の IPAM など）を、プロバイダーの対応を待たずに使えます。
再試行の条件をリソースごとに書けるので、1 回の apply で完了させやすくなります。
ALZ のライブラリは、定義の継承と上書きの解決が要るので、自作せずに `alz` に任せます。

### 設定で動かす

環境に固有の値は、`config/` だけに置きます。コード、ワークフロー、文書には書きません
（[ADR-0025](../adr/ADR-0025-one-repository-per-platform.md)）。
コードは命名規則で名前と ID を組み立てます。スタックの Terraform の変数は、払い出しの名前（`name`）、ポータルの配布物の名前（`release`）と、
パイプラインが実行のたびに読んで払い出しのスタックに渡すもの（基盤がデプロイ済みか、Fabric と Databricks の中を読めるか、Databricks のアカウントの ID）だけです。

### 申請は PR になる

ポータルは、基盤や払い出しを変える権限を持ちません。Azure で持つのは、読む権限と、申請の記録、定期通知、エージェントを動かす権限だけです。
Entra ID では、チームのメンバーの足し引きと、承認されたアカウントの作成だけをします。
申請は、設定ファイルの変更として PR になります。検査、承認、apply は、手で作った PR と同じ経路を通ります。

[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md) で決めました。変更の経路が 1 つなら、
すべての変更に、同じ検査、plan、承認、実環境テストがかかるからです。
ポータルが乗っ取られても、PR の経路で変えられるのは、払い出しとチームの定義、基盤の設定（`config/settings.yaml`）だけです。
CI が、それ以外のファイルを変えた App の PR を失敗にします。

![利用者が申請を出し、その進み具合を追う](../../portal/public/media/request.gif)

### 検証用の階層が先

管理グループに対する変更は、本番と同じ構成の検証用の階層（`<root_id>-canary` の下）に先に入れます。
実環境テストに合格してから、本番へ進みます。検証用で失敗した変更は、本番に届きません。

[ADR-0027](../adr/ADR-0027-canary-first.md) で決めました。管理グループを対象にする変更は、影響がいちばん広いからです。
ポリシーの割り当て 1 つで、すべての利用者のデプロイが止まることがあります。
しかも、管理グループとポリシーには費用がかからないので、検証用の階層は費用をかけずに持てます。
ログ基盤、ネットワーク、払い出しのように、サブスクリプションの中に作るものは、検証用の写しを持ちません。
写しには、基盤用と同じ数のサブスクリプションが要り、`production` では Firewall やゲートウェイの費用が 2 倍になるためです。
これらは、plan の検査とスタックごとの実環境テストで守ります。

### シークレットを持たない

認証は、マネージド ID と OIDC で行います。GitHub Actions から Azure へは、ユーザー割り当てマネージド ID と、
GitHub の OIDC のフェデレーションでサインインします。保管するシークレットがありません。

[ADR-0010](../adr/ADR-0010-no-secrets.md) で決めました。保管するものがなければ、漏れることも、期限が切れることもないからです。
例外は、ポータルが GitHub に PR を作るための GitHub App の鍵です。これも Key Vault に、取り出せない形で置き、
ポータルは署名だけを頼みます。

### 同じ要件なら、安いほうを選ぶ

同じ要件を満たす方式が複数あるときは、安いほうを選びます。使わない間は課金が止まる方式を優先します。
固定費のかかる部品は切り替え項目にし、`free` では無効にします。

[ADR-0018](../adr/ADR-0018-cost-efficiency.md) で決めました。学習と検証の環境で、使っていない時間の費用を払い続けないためです。
費用の大半は、常時動く部品と、量に比例するログから生まれるので、この 2 つを先に抑えます。
たとえば、ポータルは Azure Container Apps の従量課金で動かし、アクセスがなければ 0 まで縮小します。

### 1 つのリポジトリが、1 つの基盤

1 つのリポジトリが、1 つのテナントの基盤 1 つと、ポータル 1 つに対応します。
ほかの人が使うときは、紹介ページの初期設定の画面から、ひな形の写しを自分のリポジトリとして作り、自分のテナントで種まきを 1 回行います。

[ADR-0025](../adr/ADR-0025-one-repository-per-platform.md) で決めました。
デプロイ用の ID が信頼するのは、リポジトリ 1 つの GitHub Actions だけです。その権限は、自分で管理しているリポジトリにだけ渡すのが安全です。
1 つのポータルで多くのテナントを扱うと、持ち主が全員のテナントを変えられることになり、
設定、state、ID、ワークフロー、テストのすべてに「どのプロジェクトか」の区別が増えます。

### 実環境テストを先に書く

テストは pytest で書きます。各フェーズでは、デプロイ後の Azure が仕様を満たすかを確かめる**実環境テスト**（`tests/spec`）を先に書きます。
実環境テストは、Terraform の state や出力を使わず、Azure Resource Manager を直接読みます。

[ADR-0007](../adr/ADR-0007-testing.md) で決めました。Terraform を通さずに読めば、Terraform の誤りと、
Terraform の外で起きた変更の両方を見つけられるからです。テストの層は [LRN-007](LRN-007-code-walkthrough.md) で詳しく見ます。

### 単純に保つ

リポジトリとコードは、できる限り単純に保ちます（要件 NFR-MNT-04、[基本設計書](../design/DES-001-architecture.md) の 2 章）。

- 足す前に、いまあるもので足りないかを確かめる
- 使う場面がまだない仕組みは作らない
- 同じことを 2 か所に書かない（例外は命名規則。Terraform と Python の両方にあり、一致をテストで確かめる）
- 使わなくなったものは、その変更の中で消す

## 6. この先の読み方

この章で見た地図の、それぞれの区画を、次の章で深く学びます。

| 章 | 主な話題 | いま深く読むなら |
|:--|:--|:--|
| [LRN-002 管理グループとポリシー](LRN-002-management-groups-and-policy.md) | 階層、ALZ のライブラリ、ガードレール、適用除外 | [DES-003](../design/DES-003-governance.md) |
| [LRN-003 ログとセキュリティ](LRN-003-logs-and-security.md) | ログ基盤、Defender for Cloud、Sentinel、ログの書き出し | [DES-004](../design/DES-004-management.md) |
| [LRN-004 ネットワーク](LRN-004-network.md) | AVNM、ハブ、Private DNS、ファイアウォール | [DES-005](../design/DES-005-network.md) |
| [LRN-005 払い出しとチーム](LRN-005-vending-and-teams.md) | 払い出しの定義、チーム、予約の購入 | [DES-006](../design/DES-006-vending.md)、[DES-008](../design/DES-008-teams.md) |
| [LRN-006 パイプラインと ID](LRN-006-pipelines-and-identities.md) | ワークフロー、plan と apply、CI 用の ID、種まき | [DES-002](../design/DES-002-control-plane.md) |
| [LRN-007 コードの歩き方](LRN-007-code-walkthrough.md) | リポジトリの構成、alzkit、テスト、変更の例、文書 | [基本設計書](../design/DES-001-architecture.md) の 2 章 |
| [LRN-008 運用](LRN-008-operations.md) | 自動で動くもの、人に残る作業、知らせへの対応 | [OPS-003](../operations/OPS-003-operations.md) |
| [LRN-009 ポータルの操作](LRN-009-portal-operations.md) | 申請、承認、管理者用の画面 | [DES-007](../design/DES-007-portal.md)、[GUIDE-001](../guide/GUIDE-001-portal.md) |

## 確かめよう

```quiz
? 基盤全体を削除しました。削除されるものはどれですか。
- state 用のストレージ
- ポータル
+ ハブ VNet
- 買ってある予約（purchases スタック）
> ハブ VNet は connectivity スタックのもので、基盤と一緒に消えます。
> state 用のストレージとポータルは常設部分です。予約は取り消せない取引なので、purchases スタックは destroy: never で、削除しません。
```

```quiz
? free と production のプロファイルで、値が違ってよいのはどの項目ですか。
- ガードレールの強制（guardrails_enforced）など、ポリシーの項目
+ x-cost のある、費用のかかる項目だけ
- すべての項目
> free は、production と同じ決まりを、費用のかかる部品なしで試すための構成です。
> 費用のかからない設定（ポリシーの強制など）は同じにします。tests/unit/test_config.py が確かめます。
```

```quiz
? 利用者がポータルで払い出しを申請し、基盤管理者が承認しました。Azure にリソースを作るのはだれですか。
- ポータルのマネージド ID
- 申請した利用者
+ main にマージされた後に動くパイプラインの、CI 用の ID
- GitHub App
> ポータルは、基盤と払い出しを変える権限を持ちません（ADR-0009）。承認でポータルが PR をマージし、
> パイプラインが CI 用の ID（OIDC）で apply します。GitHub App ができるのは、ブランチとコミット、PR、マージ、ワークフローの起動などで、Azure には触れません。
```

```quiz
? ポリシーの変更が、policy-canary の実環境テストで失敗しました。どうなりますか。
- 本番の policy スタックだけが適用される
+ 後ろのスタック（本番）は動かず、本番は変わらない
- 検証用の階層が自動で元に戻る
> 検証用の階層が先で、前のスタックが失敗すると後ろのスタックは動きません（ADR-0027）。
> 検証用で失敗した変更は、本番に届きません。自動で元に戻す仕組みはなく、直す PR を出します。
```

```quiz
? 別のテナントに、同じ基盤を作りたいと考えました。どうしますか。
- このリポジトリの config/ に、2 つ目のテナントの設定を足す
+ ひな形から新しいリポジトリを作り、そのテナントで種まきを行う
- terraform.tfvars を環境ごとに分ける
> 1 つのリポジトリが、1 つのテナントの基盤 1 つに対応します（ADR-0025）。
> 環境ごとの分岐をコードに持たないためです。Terraform の変数で環境を切り替える仕組みもありません。
```

## まとめ

- 全体は、常設部分（state、CI 用の ID、ポータル、最上位の管理グループ）と、作って消せる基盤に分かれます。
  基盤の中でも、`log-archive` と `entra` は、ふだんは残し、「ふだんは残すものも消す」を選んだときだけ削除します。`purchases` は削除しません。
- スタックは `config/stacks.yaml` の順に、検証用の階層、本番の順でデプロイし、逆順で削除します。
- 部品の有無と SKU は切り替え項目で選びます。`free` と `production` は、費用のかかる項目だけが違います。
- 原則は、azapi だけ、設定で動かす、申請は PR、検証用の階層が先、シークレットを持たない、安いほうを選ぶ、
  1 リポジトリに 1 基盤、実環境テストを先に書く、単純に保つ、です。

## もっと詳しく

- [要件定義書](../requirements/REQ-001-requirements.md): 目的、範囲、用語、すべての要件
- [基本設計書](../design/DES-001-architecture.md): 全体の方式、スタックと ID の一覧、切り替え項目の表
- [ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.md): 常設部分を基盤の外に置く
- [ADR-0003](../adr/ADR-0003-stacks-and-identities.md): state と ID をスタックごとに分ける
- [ADR-0027](../adr/ADR-0027-canary-first.md): 検証用の階層を先に通す
- [ADR-0004](../adr/ADR-0004-yaml-and-profiles.md) と [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.md): YAML、プロファイル、項目ごとの切り替え
- [ADR-0002](../adr/ADR-0002-azapi-only.md): azapi だけを使う
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md): 申請は PR になる
- [ADR-0010](../adr/ADR-0010-no-secrets.md): シークレットを持たない
- [ADR-0018](../adr/ADR-0018-cost-efficiency.md): 安いほうを選ぶ
- [ADR-0025](../adr/ADR-0025-one-repository-per-platform.md): 1 つのリポジトリが 1 つの基盤
- [ADR-0007](../adr/ADR-0007-testing.md): テストの種類と、実環境テストを先に書くこと
