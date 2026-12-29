---
id: LRN-006
title: パイプラインと ID
status: approved
updated: 2026-12-29
summary: 変更が Azure に届くまで。ワークフロー、plan と apply、CI 用の ID、種まき
minutes: 40
---

# パイプラインと ID

この基盤では、人もポータルも Azure を直接変えません。変更はすべて、GitHub Actions のパイプラインが、CI 用の ID で適用します。
この章では、どのワークフローが何を動かし、どの ID がどこまで変えられ、その ID がなぜ `main` からしか使えないのかを説明します。
失敗した実行を読み解くときも、新しいスタックを足すときも、ここが土台になります。

## この章で分かること

- ワークフローの分け方（だれの変更か）と、それぞれのきっかけを説明できる
- 1 つのスタックの plan、apply、実環境テストの流れと、デプロイと削除の順番を説明できる
- CI 用の ID と、`main` の apply のジョブだけを信頼する OIDC の条件を説明できる
- 種まきと GitHub App が何を作り、なぜ人が行うのかを説明できる
- ポータルの申請が PR になり、apply されるまでのコードの場所が分かる

前提: [LRN-001 全体像と思想](LRN-001-overview.md)

## 1. ワークフローの一覧

ワークフローは `.github/workflows/` にあります。

| ワークフロー | 名前 | きっかけ | すること |
|:--|:--|:--|:--|
| [ci.yaml](../../.github/workflows/ci.yaml) | CI | すべての PR、`main` への push、手動 | 静的検査と単体テスト（ジョブ名 `Static checks`） |
| [landing-zone.yaml](../../.github/workflows/landing-zone.yaml) | Landing zone | 基盤のファイルの PR と push、毎日、手動（plan、deploy、destroy） | 常設部分、検証用の階層、本番の基盤、すべての払い出しを順に扱う |
| [vending.yaml](../../.github/workflows/vending.yaml) | Vending | `config/landing-zones/` と `config/teams/` の PR と push | 定義が変わった払い出しとチームだけを扱う |
| [portal.yaml](../../.github/workflows/portal.yaml) | Portal | ポータルのファイルの PR と push、手動 | 画面の検査とビルド、ポータルのデプロイと確認 |
| [terraform.yaml](../../.github/workflows/terraform.yaml) | Terraform | ほかのワークフローから呼ばれる | 1 つのスタックの plan、apply、実環境テスト |
| [updates.yaml](../../.github/workflows/updates.yaml) | Updates | 月曜 09:17（日本時間）、手動 | バージョン、モデル、訳の古さを確かめ、Issue で知らせる |
| [agents.yaml](../../.github/workflows/agents.yaml) | Agents | ポータルのパイプラインから、月曜 10:41（日本時間）、手動 | エージェントを本物のモデルで評価する |
| [retry.yaml](../../.github/workflows/retry.yaml) | Retry | 基盤、払い出し、ポータルのパイプラインが `main` で失敗したとき | 失敗したジョブだけを、2 回まで動かし直す（Terraform の適用の失敗は、適用のジョブの中でやり直すので、ここでは動かし直さない） |
| [setup.yaml](../../.github/workflows/setup.yaml) | Setup | 紹介ページの初期設定の画面、手動 | 種まきとポータルのデプロイ（初期設定）。最上位の管理グループの ID を書いて動かすと、ポータルと常設部分を全部消す |
| [samples.yaml](../../.github/workflows/samples.yaml) | Samples | 手動 | サンプルアプリを、チームのアプリの権限でデプロイ、確認、削除する（基盤のパイプラインではない） |

### だれの変更かで分ける

基盤のパイプライン（`landing-zone.yaml`）と、払い出しのパイプライン（`vending.yaml`）は、別のワークフローです。
[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md) で、だれの変更かで 2 本に分けると決めました。

| | 基盤のパイプライン | 払い出しのパイプライン |
|:--|:--|:--|
| だれの変更か | 基盤管理者 | 利用者の申請 |
| 頻度 | 少ない | 多い |
| 実行するもの | 常設部分 → 検証用の階層 → 本番の基盤 → すべての払い出し → 予約の購入 | 定義が変わった払い出しだけ（チームが変わればチームのスタックも、購入があれば購入も） |
| apply 用の ID | スタックごとの ID | vending、directory、purchasing |

以前は、払い出しのジョブを、基盤のワークフローの最後につないでいました。申請 1 件で基盤のすべてのスタックの plan と実環境テストが動き、
基盤のテストが失敗すると、関係のない申請も止まりました。分けた理由は次のとおりです。

- 分ける境界が、state と ID の境界と同じになります。申請の実行が読み書きするのは、その払い出しの state だけです。
  使う ID も払い出しの ID なので、申請がほかのスタックを変える経路がありません。
- 申請にかかる時間が、基盤のスタックの数にも、ほかの払い出しの数にも左右されません。
- 基盤の変更は、常設部分を先頭に、検証用の階層を通る 1 本の並びになります。足した ID や権限を、同じ実行の後ろのスタックが使えます。

どちらが動くかは、変わったファイルで決まります。`landing-zone.yaml` の `paths` は、払い出しとチームの定義と、ポータルのファイルを除いています。

```yaml
      - config/**
      - "!config/landing-zones/**" # 利用者の申請は vending.yaml が扱う
      - "!config/teams/**" # チームの申請も vending.yaml が扱う
```

（[.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml) の 43〜45 行目）

`config/settings.yaml` の変更（ポータルの「基盤の設定」や「基盤の構成」の申請）は、基盤のパイプラインが扱います。
基盤の全体に効く設定だからです。

## 2. 基盤のパイプライン

### 今回、何をするか

最初のジョブ `Settings` が、今回の実行で何をするか（plan、apply、destroy）を決めます。
決めるのは [src/alzkit/ci.py](../../src/alzkit/ci.py) の `landing_zone_mode` です。

```python
    if event in ("push", "schedule"):
        mode = "apply" if deployed() else "plan"
    elif event == "workflow_dispatch" and action == "deploy":
        mode = "apply"
    elif event == "workflow_dispatch" and action == "destroy":
        mode = "destroy"
    else:
        mode = "plan"

    if mode != "plan" and ref != MAIN_REF:
        raise Refused(f"デプロイと削除は main からだけ実行できます（今のブランチ: {ref}）")
```

（[src/alzkit/ci.py](../../src/alzkit/ci.py) の 324〜334 行目）

| きっかけ | 基盤のスタック | 常設部分（`bootstrap`） |
|:--|:--|:--|
| PR | plan | plan |
| `main` への push、毎日 | 基盤がデプロイ済みなら apply、なければ plan | apply |
| 手動 deploy | apply | apply |
| 手動 destroy | destroy | 動かない |
| 手動 plan | plan | plan |

- 「デプロイ済み」とは、払い出しの直前にデプロイするスタック（`policy`）の state に、リソースがあることです。
  デプロイや削除が途中で止まった基盤は、デプロイ済みと見ません。削除の後は、空の state が残ります。
- apply と destroy は、`main` からだけ実行できます。destroy は、`confirm` に最上位の管理グループ ID（`config/platform.yaml` の `root_id`）を入れたときだけ動きます。
- 常設部分は、基盤をデプロイしていなくても、マージと毎日の実行で apply します（`control_plane_mode`）。
  後ろのスタックが使う ID と state の置き場所を、先に用意するためです。削除はしません。

この仕組みで、ふだんの変更（PR とマージ）で基盤が新しく作られたり、消えたりすることはありません。
作るのも消すのも、手動の deploy と destroy だけです。デプロイ済みの基盤に新しいスタックを足したときは、マージで、そのスタックもデプロイされます。

### デプロイの順番

ジョブの並びは [config/stacks.yaml](../../config/stacks.yaml) と同じです。この一致は、単体テスト
`test_landing_zone_workflow_follows_the_stack_list`（[tests/unit/test_ci.py](../../tests/unit/test_ci.py)）が確かめます。

```mermaid
flowchart LR
  s["Settings<br>何をするかを決める"] --> b["bootstrap<br>常設部分"]
  b --> c["検証用の階層<br>管理グループ → ポリシー"]
  c --> p["本番<br>管理グループ → ログの書き出し先 → 管理 → 接続 → ポリシー"]
  p --> e["entra<br>チーム"]
  e --> l["landing-zones<br>払い出しごとに並行"]
  l --> u["purchases<br>購入のある払い出しごと"]
  u --> r["Report<br>失敗と差分を Issue に"]
```

- 前のスタックが失敗すると、後ろのスタックは動きません。検証用の階層で失敗した変更は、本番に届きません
  （[ADR-0027](../adr/ADR-0027-canary-first.md)）。
- `landing-zones` と `purchases` は、払い出しごとに 1 回ずつ実行します（`matrix`、`fail-fast: false`）。
  1 件の失敗で、ほかの払い出しは止まりません。state も払い出しごとです（[ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.md)）。
- 扱う払い出しは、`alzkit ci landing-zones` が出します。定義があるものに、定義は消えたが state が残っているものを足します。
  後者は、apply で、作ったものを消します。
- `policy` のスタックは `remediate: true` で呼びます。apply の後に、自動修復型のポリシーの非準拠を修復タスクで直します。

### 削除の順番

手動の destroy は、デプロイの逆順に、基盤のスタックだけを削除します。

```mermaid
flowchart LR
  a["すべての払い出し"] --> b["policy<br>ポリシー"] --> c["connectivity<br>接続"] --> d["management<br>管理"]
  d --> e["management-groups<br>階層"] --> f["policy-canary<br>検証用のポリシー"] --> g["management-groups-canary<br>検証用の階層"]
  g --> h["何も残っていないことを確かめる"]
```

- 削除しないのは、`bootstrap`、`portal`（常設部分）と、`purchases`（`destroy: never`）です。`entra` と `log-archive`（`destroy: on_request`）は、
  「ふだんは残すものも消す」を選んだときだけ、`landing-zones` の後と `management` の後で消します。
- Terraform が作っていないのに Azure に残るもの（Defender for Cloud が自分で置いた設定など）は、それぞれの apply のジョブが、
  スタックを消した後に探して消します（`alzkit leftovers`）。払い出しを 1 つだけ取り消したときも、同じように消します。
  削除のジョブの並びが、削除するスタックの逆順であることも、`test_landing_zone_workflow_follows_the_stack_list` が確かめます。
- ポリシーを先に消すのは、ポリシーが基盤のリソースを削除から守っているからです（[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md)）。
- 払い出しがなければ、最初のジョブは飛ばされます。後ろのジョブは `!cancelled() && !failure()` を条件にして、
  前が飛ばされても動くようにしています（何も書かないと、前が飛ばされたジョブは飛ばされます）。
- 最後のジョブ `Verify nothing is left` が、[tests/spec/test_destroyed.py](../../tests/spec/test_destroyed.py) などで、
  基盤のものが残っていないことと、常設部分が無事なことを確かめます。

### 毎日の実行

毎日 03:37（日本時間）に、`main` へのマージと同じことをします。

- 手で変えられたものを、設定どおりに戻します（**差分検知**）。差分があったスタックは、`landing-zone-drift` の Issue で知らせます。
- ポリシーの修復と、実環境テストを実行します。失敗は `landing-zone-failure` の Issue で知らせます。
- ポリシーの適用除外の期限を確かめます（`alzkit policy exemptions`）。期限まで 30 日以内のものと、過ぎたものを、`exemptions` の Issue で知らせます。

Issue の開閉は、[.github/actions/report](../../.github/actions/report/action.yaml) と [.github/actions/issue](../../.github/actions/issue/action.yaml) が行います。
正常に戻れば、開いている Issue を閉じます。

## 3. 1 つのスタックの扱い

どのパイプラインも、スタック 1 つの処理は [terraform.yaml](../../.github/workflows/terraform.yaml) に任せます。
入力は、スタックの名前（`stack`）、払い出しの名前（`instance`）、apply に使う ID（`identity`）、`mode` などです。

```mermaid
flowchart LR
  plan["Plan<br>読み取りの ID"] --> detach["Detach<br>管理と接続のスタックだけ"]
  plan --> apply["Apply<br>スタックの ID"]
  detach --> apply
  apply --> spec["Live spec<br>読み取りの ID"]
```

### Plan

読み取りだけの ID（`plan`、GitHub の環境も `plan`）で動きます。

1. `alzkit ci state-exists` で state があるかを確かめます。なければ、手元の空の state から plan を作ります。
   この ID は state を書けないので、`terraform init` に空の state を書かせないためです。
2. `terraform plan -lock=false -detailed-exitcode` で差分を作ります。この ID はロックを取れないので、取りません。
3. 差分があり、スタックがデプロイ済みなら、ステップ `Differences found` が動きます。
   ポータルの構成図は、このステップが動いたかを読んで「差分あり」を出します。名前を変えてはいけません。
4. `uv run pytest tests/plan` で、plan を検査します（**plan の検査**）。宣言した種類のほかのリソース、保護対象の削除や作り直し、
   許されていないロールの割り当てなどを止めます。

### Apply

`mode` が plan でなく、差分があるときに動きます（差分がなくても、毎日の実行で修復が要るとき、AMBA や VM の監視の後片付けが要るとき、削除の残りがあるとき、
データか Databricks の一式のある払い出しのように、plan では実環境との違いを読めないときは動きます）。
GitHub の環境は `identity` の名前（たとえば `governance`）です。

1. スタック用の ID で、plan を作り直します（`-lock-timeout=30m`）。
2. 同じ plan の検査を、もう一度通します。
3. その plan を `terraform apply` します。
4. 失敗したら、1 から 3 を自動でやり直します（[reapply.py](../../src/alzkit/reapply.py)）。待てば通ると分かっている失敗
   （作ったばかりのものを、Azure がまだ「ない」と答える、など）は、1 分おきに 1 時間まで。ほかの失敗は、2 分後と 5 分後の 2 回までです。
   できていたものは、先に state に入れます。そうしないと、次の適用が「もうある」と断られます。
   予約の購入（`purchases`）だけは、二重に買わないように、自動ではやり直しません。

plan のファイルは、成果物として保存しません。公開リポジトリでは、成果物はだれでも取得できるからです。
そこで、apply のジョブがその場で plan を作り、同じ検査を通してから適用します。
検査を通っていない plan は、適用されません（[基本設計書](../design/DES-001-architecture.md) の 11 章）。

### Live spec

`mode` が apply の実行で、apply が成功したとき、または差分がなく apply を飛ばしたときに、読み取りの ID で実環境テストを実行します。
`tests/spec/test_tenant.py` と、スタックに対応する `tests/spec/test_<スタック>.py` です。
払い出しのスタックでは、`--instance` で、その払い出しだけを確かめます。

### Detach

管理と接続のスタックだけにある手順です。費用のかかる部品（たとえば Azure Firewall）を切り替え項目で外すとき、
apply の前に、それを使っている側（ポリシーと払い出し）が先に手放します。
[ADR-0047](../adr/ADR-0047-detach-before-removal.md) で決めました。使っている側が先に手放さないと、Azure が削除を断るからです。
接続のスタックの ID には、ポリシーの割り当てや、払い出したサブスクリプションの中を変える権限がありません。
そこで、それぞれを作った ID で手放します。ジョブは、ポリシーの ID（`detach-policy`）と、払い出しの ID（`detach-landing-zones`）で動きます。
手放すものがなければ、どちらのジョブも動きません。

### 申請で変わるスタックだけ、ブランチの最新の内容で動く

`terraform.yaml` は、ふつう、ワークフローを起動したコミットを取り出します。申請で定義が変わるスタック（チーム、払い出し、予約の購入）だけは、PR のほかでは、ブランチの最新の内容を取り出します（`CHECKOUT_REF`）。
実行が始まった後にマージされた申請を、起動したときの古い定義で巻き戻さないためです。

## 4. CI 用の ID

### ID の一覧

CI 用の ID は、ユーザー割り当てマネージド ID です。名前は `id-<root_id>-cicd-<名前>` で、GitHub の環境の名前と同じです。
[ADR-0003](../adr/ADR-0003-stacks-and-identities.md) で、plan 用（読み取り）と apply 用を分け、apply 用をスタックの境界ごとに分けると決めました。
1 つの ID が乗っ取られても、その境界の外には手が届かないようにするためです。

| ID | 使う場面 | 作るもの | 権限の概要 |
|:--|:--|:--|:--|
| `plan` | すべての plan、実環境テスト | 種まき | 最上位の管理グループの閲覧者と、state の読み取り |
| `bootstrap` | `bootstrap`、`management-groups-canary`、`management-groups` | 種まき | ID と state の置き場所の作成、ロール割り当て、階層の作成とサブスクリプションの配置 |
| `directory` | `entra` | 種まき | チームのグループとアプリの登録（Microsoft Graph）。変えられるのは自分が作ったものだけ |
| `governance` | `policy-canary`、`policy` | `bootstrap` スタック | ポリシーの定義と割り当て、決まったロールだけの割り当て |
| `management` | `log-archive`、`management` | 種まき | 管理用とセキュリティ用のサブスクリプションの所有者 |
| `connectivity` | `connectivity` | `bootstrap` スタック | 接続用のサブスクリプションの所有者 |
| `vending` | `landing-zones` | 種まき | サブスクリプションの作成と配置、払い出したサブスクリプションの初期構成 |
| `purchasing` | `purchases` | `bootstrap` スタック | 予約の購入者。購入のある払い出しのサブスクリプションだけ |
| `portal` | `portal` | `bootstrap` スタック | ポータル用リソースグループでの Container Apps の管理と、配布物の書き込み |

どのスタックがどの ID を使うかは、[config/stacks.yaml](../../config/stacks.yaml) の `identity` に書きます。
[stacks/bootstrap/main.tf](../../stacks/bootstrap/main.tf) は、この一覧から、種まきが作る 5 つ（`plan`、`bootstrap`、`directory`、`management`、`vending`）を除いた ID を作ります。

governance の ID がロールを割り当てられるのは、[config/policy-roles.yaml](../../config/policy-roles.yaml) にあるロールだけ、相手はサービスプリンシパルだけです。
ロール割り当てを作れる ID は、権限を広げる経路になるので、条件で絞っています。

management と connectivity は、受け持つ基盤用サブスクリプションに限って、条件のない所有者です。
Defender for Cloud の「機密データの検出」は、有効にした ID の権限でスキャン用の ID にロールを割り当てるので、
共同作成者では、エラーなしで無効のまま残るからです（[ADR-0016](../adr/ADR-0016-defender-for-cloud.md)）。

動いているポータルが Azure を読むのに使う ID（`id-<root_id>-portal`）は、CI 用の ID とは別のものです。
GitHub Actions からは使えません。最上位の管理グループの閲覧者で、基盤と払い出しは、何も変更できません。

### 信頼の条件（OIDC）

CI 用の ID には、パスワードもシークレットもありません。GitHub Actions は、実行ごとに GitHub が発行する OIDC トークンを Entra ID に渡し、
ID のトークンと引き換えます。ID の側の**フェデレーション資格情報**が、どのトークンを受け付けるかを決めます。

変更用の ID（`plan` のほかのすべて）は、次の条件にすべて一致するトークンだけを受け付けます。

```hcl
      claimsMatchingExpression = {
        languageVersion = 1
        value = join(" and ", [
          "claims['sub'] eq '${module.config.oidc_subject_prefix}${each.key}'",
          module.config.oidc_main_only,
        ])
      }
```

（[stacks/bootstrap/main.tf](../../stacks/bootstrap/main.tf) の 81〜87 行目）

```hcl
output "oidc_main_only" {
  description = "変更用の ID が受け付ける OIDC トークンの条件のうち、subject のほか。main の内容で動く apply のジョブだけに絞る。"
  value = join(" and ", [
    "claims['repository_id'] eq '${local.github.repository_id}'",
    "claims['job_workflow_ref'] eq '${local.github.owner}/${local.github.repository}/.github/workflows/terraform.yaml@refs/heads/main'",
  ])
}
```

（[modules/config/outputs.tf](../../modules/config/outputs.tf) の 131〜137 行目）

| トークンの項目 | 何を絞るか |
|:--|:--|
| `sub` | リポジトリ（所有者とリポジトリの ID を含む）と、GitHub の環境の名前 |
| `repository_id` | 名前を取り直した、別のリポジトリ |
| `job_workflow_ref` | ジョブが、`main` にある `terraform.yaml` のものであること |

[ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.md) で決めました。判定するのは Entra ID なので、GitHub の設定にも、ワークフローの書き方にも頼りません。
ブランチでワークフローを書き換えても、条件に合うトークンは手に入りません。理由は 2 つです。

- 守りが、最初の 1 回から、コードで入ります。GitHub の環境に「使えるブランチ」を設定する方法では、環境ごとに人が設定し、
  設定し忘れる余地があります。環境は、最初の実行で保護なしに作られます。
- 実環境で確かめられます。`main` だけを信頼する ID への、ブランチからの交換は `AADSTS7002131` で断られることを確かめてあります。

式には `*` などの任意の文字を使いません。`*` を使うと、`x@refs/heads/main` のような名前のブランチで、条件をすり抜けられるからです。

読み取りだけの `plan` は、環境 `plan` の `sub` だけを信頼します。PR の plan で使うためです。
ポータルの ID だけは、2 つ目の資格情報（`github-agents`）で、`main` の `agents.yaml` も信頼します。配る前と週 1 回、エージェントを評価するためです。

単体テスト `test_identities_that_change_azure_are_used_only_by_the_apply_job`（[tests/unit/test_ci.py](../../tests/unit/test_ci.py)）が、
変更用の ID を使うジョブを確かめます。許されているのは、`terraform.yaml` の `apply` と、2 つの手放すジョブ、
`agents.yaml` の `evaluate`、そしてチームのアプリで動く `samples.yaml` だけです。
実環境テスト（[tests/spec/test_bootstrap.py](../../tests/spec/test_bootstrap.py)）は、すべての ID の信頼を毎日確かめます。

### サインインの設定

ワークフローの `Sign-in settings` の手順は、`uv run alzkit ci env` の出力を環境変数にします。
出すのは、テナント ID、常設部分用のサブスクリプション、クライアント ID と、OIDC を使う印（`ARM_USE_OIDC=true` など）だけです。シークレットはありません。

- `plan` の ID のクライアント ID は、種まきが書く `config/seed.yaml` にあります。
- ほかの ID のクライアント ID は、`alzkit ci client-id <ID の名前>` が、命名規則から Azure に問い合わせて読みます。設定ファイルには書きません。

## 5. 種まきと GitHub App

### 種まき

**種まき**は、パイプラインが自分で動けるようになるまでの最小限を、人の権限で 1 回作る作業です。
権限を与える側の権限が先に要るので、パイプラインには行えません。公開の紹介ページから始める、初期設定の画面で進めます。
作業は、自分のリポジトリのワークフロー「Setup」が、サインインした人の権限でします（[ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.md)）。同じことを、コマンドでもできます。手順は [OPS-001](../operations/OPS-001-initial-setup.md) にあります。

実行する人には、Entra ID のグローバル管理者と、テナントのいちばん上の範囲の所有者が要ります。
画面で進めると、所有者は、作業の間だけ「Setup」が付けて、終わったら外します。

```bash
uv run alzkit seed plan
```

```bash
uv run alzkit seed apply
```

`seed plan` は読み取りだけで、何が変わるかを出します。`seed apply` が作るものは、[src/alzkit/seed.py](../../src/alzkit/seed.py) の先頭にまとまっています。

- state 用のストレージと、`bootstrap` スタックの state のコンテナー。削除させないポリシー（[ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.md)）
- CI 用の ID `plan`、`bootstrap`、`directory`、`management`、`vending` と、その信頼。ポータルの ID。テナントの管理者にしか与えられない権限
  （Microsoft Graph、Entra ID の診断設定、請求のロール）が要るものです
- 最上位の管理グループ（`<root_id>`、`<root_id>-canary`）と、テナント全体の管理グループの設定
- ポータルの置き場所（リソースグループ、ストレージ、Container Apps の環境）、サインイン用のアプリ登録、記録のテーブル、
  GitHub App の鍵を置くキーコンテナーと、署名だけができるロール
- エージェントの置き場所（Foundry）

結果は `config/seed.yaml` に書かれます。plan 用の ID のクライアント ID や、ポータルのホスト名などで、秘密ではありません。PR でコミットします。
マージすると、`bootstrap` スタックが残りの ID と state の置き場所を作り、ポータルのパイプラインがポータルをデプロイします。

種まきは、何度実行しても同じ結果になります。`config/platform.yaml` を変えたときと、種まきのコード（`src/alzkit/seed.py` と `src/alzkit/seed_resources.py`）を変えたときに、もう一度実行します。
逆の操作（常設部分を全部消す）は `uv run alzkit seed remove` で、ワークフロー「Setup」を手で始めてもできます。

### GitHub App

ポータルは、GitHub App として、申請を PR にし、基盤のデプロイと削除を起動します。
App は、初期設定の画面で 1 回作り、自分のリポジトリだけに入れます（コマンドで種まきをしたときは、ポータルの「管理」から作ります）。

App の権限は [src/alzportal/github.py](../../src/alzportal/github.py) の `permissions` で決まっています。

| 権限 | 使い道 |
|:--|:--|
| `actions: write` | 基盤のデプロイと削除のワークフローを起動する。実行状況を読む |
| `checks: read` | 申請の PR の、検査の結果を読む |
| `contents: write` | 申請を、ブランチとコミットにする。承認された PR をマージする |
| `metadata: read` | どの App にも付く |
| `pull_requests: write` | 申請を PR にする |

ワークフローのファイルを変える権限（`workflows`）は与えません。App の秘密鍵は、ポータルがキーコンテナーに取り込みます。
取り出せない形で置き、ポータルはマネージド ID で署名だけを頼みます（[ADR-0010](../adr/ADR-0010-no-secrets.md)）。

最後に、`main` を保護します。初期設定の最後の画面か、ポータルの「管理」の「main を保護する」から、[.github/rulesets/main.json](../../.github/rulesets/main.json) のルールを設定します。
この権限はポータルの App には与えず、使い捨ての App を使います（[ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.md)）。
`main` に入れるには、PR と、検査 `Static checks` の合格が要るようになります。

GitHub の環境（`plan` のほか）に承認者（Required reviewers）を設定すると、apply の前に GitHub での承認が要るようになります。
任意です。設定しなくても、ID の側で `main` の apply のジョブだけを信頼しているので、ブランチからは変更できません。

## 6. 同時に動かさない

同じ state を、同時に 2 つの apply が変えないようにします。GitHub Actions の `concurrency` で、同時に動くものを絞ります。

| どこ | グループ | 途中で止めるか |
|:--|:--|:--|
| `landing-zone.yaml` | `landing-zone-<PR の番号かブランチ>` | 止めない。`main` のマージ、毎日、デプロイ、削除は順番に動く |
| `vending.yaml` | `vending-<PR の番号かコミット>` | 止めない。申請どうしは待たない |
| `terraform.yaml` の apply | `state-<スタック>[-<払い出し>]` | 止めない。同じ state の apply は 1 つずつ。待っているものも取り消さない（`queue: max`） |
| `portal.yaml` | `portal-<PR の番号かブランチ>` | PR だけ止める |
| `ci.yaml` | `ci-<PR の番号かブランチ>` | 止める（state に触れない） |
| `updates.yaml` | `updates` | 止める（読むだけ） |
| `retry.yaml` | `retry-<失敗した実行>` | 止めない |
| `agents.yaml` | `agent-evaluation` | 止めない |
| `setup.yaml` | `setup` | 止めない |
| `samples.yaml` | `samples-sales-portal` | 止めない |

apply の途中で止めると、state が中途半端になります。だから、Azure を変えるものは `cancel-in-progress: false` です。
さらに、apply は `-lock-timeout=30m` で、state のロックが空くのを待ちます。

基盤のパイプラインと払い出しのパイプラインは、同時に動くことがあります。払い出しの state は払い出しごとなので、apply のグループ `state-landing-zones-<名前>` で順番になります。
ポータルは、払い出しの適用が動いている間は、基盤の削除を始めません。消したものが作り直されて残るのを防ぐためです。

## 7. 申請が PR になり、apply されるまで

[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md) で、申請は設定ファイルの変更として PR になると決めました（理由は [LRN-001](LRN-001-overview.md) の 5 章）。
コードは、申請を PR にするまでが [requests.py](../../src/alzportal/requests.py)、出す前の確かめが [request_checks.py](../../src/alzportal/request_checks.py)、
進み具合が [request_progress.py](../../src/alzportal/request_progress.py) にあります（どれも `src/alzportal/`）。

```mermaid
sequenceDiagram
  participant 利用者
  participant ポータル
  participant GitHub
  participant パイプライン
  利用者->>ポータル: 申請を出す
  ポータル->>ポータル: 検証して、記録する
  ポータル->>GitHub: ブランチ、コミット、PR を作る
  GitHub->>パイプライン: PR の検査と plan
  ポータル->>GitHub: 承認で、PR をマージする
  GitHub->>パイプライン: main への push で apply
  パイプライン-->>ポータル: 実行の結果を、ポータルが読む
```

1. **出す**（`submit`）: ポータルは、フォームを定義のスキーマで確かめ、理由（10〜2000 文字）を確かめます。
   同じ対象に進行中の申請があれば断ります。定義に重ねたうえで、CI と同じ検証、IP アドレスの空き、予約の見積もりなどを確かめ、記録のテーブルに書きます。
2. **PR にする**（`_send`）: `main` から `request/<申請番号>` のブランチを作り、定義のファイルを書き、`申請 <番号>: <種類>` の題で PR を作ります。
   PR の本文には、申請番号、種類、変えるファイル（予約の購入では見積もりも）と、ポータルの申請の画面へのリンクだけを書きます。
   申請者の名前と理由は、リポジトリに出しません。
3. **検査を待つ**: PR の検査（`Static checks` と、plan）の結果を、ポータルが GitHub から読みます。
   画面の状態は「検査中」「検査で失敗」「承認待ち」と進みます。
4. **承認する**（`approve`）: 承認待ちのものだけを承認できます。ポータルは、先にだれが承認したかを記録し、
   それから、PR の先頭のコミットを指定して、squash でマージします。記録を残せなければ、マージしません。
   差し戻しと取り下げでは、PR を閉じます。
5. **適用を見届ける**: マージのコミットで動いた実行を読みます。払い出しとチームの申請は `vending.yaml`、
   基盤の設定（`config/settings.yaml`）を変える申請は `landing-zone.yaml` です。画面の状態は「適用中」「適用で失敗」「完了」と進みます。

例外が 1 つあります。チームの人のアカウントの作成は PR になりません。承認の後、申請した人が受け取るときに、ポータルが作ります。

![基盤管理者が申請の内容と検査の結果を確かめ、承認する](../../portal/public/media/approve.gif)

基盤の設定と構成も、同じ流れです。「管理」→「基盤の構成を変える」で切り替え項目を選ぶと、`config/settings.yaml` を変える PR になります。

![ポータルで切り替え項目を変えると、PR になる](../../portal/public/media/settings.gif)

### ポータルの PR が変えてよいファイル

ポータルが乗っ取られたときに備えて、CI は、App が関わった PR が変えたファイルを確かめます。

```bash
          if [ "${#apps[@]}" -eq 0 ]; then exit 0; fi
          changed="$(git diff --name-only --no-renames origin/main...HEAD)"
          outside="$(grep -v -e '^config/landing-zones/' -e '^config/teams/' -e '^config/settings\.yaml$' <<< "$changed" || true)"
          if [ -n "$outside" ]; then
            echo "::error::${apps[0]} が、払い出しとチームの定義（config/landing-zones/、config/teams/）と config/settings.yaml のほかを変えています。"
            echo "$outside"
            exit 1
```

（[.github/workflows/ci.yaml](../../.github/workflows/ci.yaml) の 54〜60 行目）

この検査は、リポジトリのコードを動かす前の、最初の手順に直接書いてあります。PR の作者、実行した人（`actor`）、起動し直した人（`triggering_actor`）の
どれかが `[bot]` なら（Dependabot は除く）効きます。
`main` の保護で `Static checks` の合格を必須にしているので、この検査を通らない変更は `main` に入りません。

### ポータルから基盤をデプロイ、削除する

「管理」の「基盤をデプロイする」と「基盤を削除する」は、[src/alzportal/pipeline.py](../../src/alzportal/pipeline.py) の `start` を呼びます。

- 基盤のデプロイか削除が動いていれば、断ります。削除は、払い出しの適用が動いている間も断ります。
- 先に、だれが起動したかを記録します。記録を残せないなら、起動しません。
- `landing-zone.yaml` を、`main` に対して、`action`、`confirm`、`request`（記録と結び付ける番号）、削除で「ふだんは残すものも消す」を選んだときは `everything` も入れて起動します。
  実行の題（`run-name`）に `action` と番号が出るので、ポータルは、どの実行がだれの操作かを見分けられます。
- 削除の確認の入力は、API でも、ワークフローでも確かめます。

![管理の画面から、基盤全体をデプロイし、削除する](../../portal/public/media/deploy.gif)

> **やってみよう**
>
> Azure に接続せずに、パイプラインの決まりを確かめるテストを動かします。
>
> ```bash
> uv run pytest tests/unit/test_ci.py
> ```
>
> 次に、[.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml) の `connectivity` のジョブの `identity: connectivity` を、
> 手元で `identity: management` に書き換えてから、もう一度実行します。
> `config/stacks.yaml` と ID が合わないので、`test_landing_zone_workflow_follows_the_stack_list` が失敗します。確かめたら、元に戻します。

## 8. 週ごとの確かめ

| 何を | どこで | 知らせ方 |
|:--|:--|:--|
| GitHub Actions、Python と npm のパッケージ、Terraform のプロバイダー | Dependabot（[.github/dependabot.yml](../../.github/dependabot.yml)、月曜 09:00） | PR |
| `.tf` の Azure の API の版、ALZ と AMBA のライブラリ、Terraform、uv、TFLint | `updates.yaml` の `alzkit versions check` | `updates` の Issue |
| エージェントのモデル（新しい版、後継、廃止、単価） | `updates.yaml` の `alzkit models check` | `agent-models` の Issue |
| 英語版がない文書と、古い訳 | `updates.yaml` の `alzkit docs translations` | `translations` の Issue |
| エージェントの振る舞い | `agents.yaml` | `agent-evaluation` の Issue |

それぞれの Issue への対応は [MAINTAINING.ja.md](../../MAINTAINING.ja.md) と [OPS-003](../operations/OPS-003-operations.md) にあります。

## 確かめよう

```quiz
? 利用者の申請で config/landing-zones/shop.yaml が変わり、main にマージされました。動くのはどれですか。
- landing-zone.yaml が、すべてのスタックを順に apply する
+ vending.yaml が、その払い出しだけを plan し、基盤がデプロイ済みなら apply する
- ポータルが、マネージド ID で直接 Azure に作る
> 基盤と払い出しのパイプラインのうち、払い出しの定義の変更で動くのは vending.yaml だけです（ADR-0028）。landing-zone.yaml の paths は config/landing-zones/ を除いています。
> ポータルは、払い出しを作る権限を持ちません。
```

```quiz
? だれかが、ブランチで terraform.yaml を書き換え、apply のジョブで governance の ID を使おうとしました。どうなりますか。
- 環境 governance に承認者がいなければ、apply できる
- PR の plan と同じく、読み取りだけはできる
+ Entra ID がトークンの交換を断り、サインインできない
> 変更用の ID は、job_workflow_ref が main の terraform.yaml であるトークンだけを受け付けます（ADR-0034）。
> 判定するのは Entra ID なので、ワークフローの書き換えや環境の設定では回避できません。読み取りの権限も渡りません。
```

```quiz
? apply のジョブが、PR で作った plan のファイルを使わずに、plan を作り直すのはなぜですか。
- 作り直したほうが速いから
+ plan のファイルを成果物として保存しない（公開リポジトリではだれでも取得できる）ので、作り直して同じ検査を通すから
- PR の plan には、検査がないから
> plan のファイルには設定の値が入り、公開リポジトリの成果物はだれでも取得できます。
> そこで apply のジョブがスタックの ID で作り直し、tests/plan の検査をもう一度通してから適用します。
```

```quiz
? 基盤全体を削除するとき、払い出し（landing-zones）が 1 つもありませんでした。後ろの削除のジョブが動くのはなぜですか。
- 削除のジョブには needs がないから
+ 後ろのジョブが !cancelled() && !failure() を条件にしていて、前が飛ばされても動くから
- 払い出しがないと、削除は動かない
> GitHub Actions では、条件を書かないと、needs の相手が飛ばされたジョブも飛ばされます。
> 削除のジョブは「失敗も中止もしていない」ことを条件にして、払い出しがないときも順に進みます。
```

```quiz
? 新しく足した ID の信頼を、種まきではなく bootstrap スタックが作るのはなぜですか。
- 種まきは、ID を作れないから
+ 人が行うのは、パイプラインが動くまでの最小限だけにし、残りはパイプラインが記録を残して適用するから
- bootstrap スタックは、PR からでも apply できるから
> 種まきが作るのは、権限を与える側の権限が先に要るもの（plan、bootstrap、directory、management、vending の ID、state の置き場所など）だけです（ADR-0010）。
> それより後は、bootstrap スタックが main からの apply で作ります。PR では plan だけです。
```

## まとめ

- ワークフローは、だれの変更かで分かれます。基盤管理者の変更は `landing-zone.yaml`、利用者の申請は `vending.yaml`、ポータルは `portal.yaml` です。
- 1 つのスタックは、`terraform.yaml` で、plan と検査、（手放す手順）、作り直した plan の apply、実環境テストの順に扱います。
- 基盤のスタックは `config/stacks.yaml` の順にデプロイし、逆順で削除します。常設部分と、残すと決めたスタック（`destroy`）は、ふだんは削除しません。
- 変更用の ID は、`main` の `terraform.yaml` のジョブだけを、Entra ID の条件で信頼します。シークレットはありません。
- 種まきは人が 1 回行い、残りはパイプラインが作ります。ポータルは GitHub App として、申請を PR にし、承認でマージします。

## もっと詳しく

- [ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md): パイプラインを、だれの変更かで分ける
- [ADR-0003](../adr/ADR-0003-stacks-and-identities.md): state と ID をスタックごとに分ける
- [ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.md): 変更用の ID は `main` の apply だけを信頼する
- [ADR-0027](../adr/ADR-0027-canary-first.md): 検証用の階層を先に通す
- [ADR-0047](../adr/ADR-0047-detach-before-removal.md): 部品を外す前に、使っている側が手放す
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md): 申請は PR になる
- [ADR-0010](../adr/ADR-0010-no-secrets.md): シークレットを持たない
- [DES-002](../design/DES-002-control-plane.md): 常設部分、ID と権限、plan の検査の詳細
- [基本設計書](../design/DES-001-architecture.md) の 5 章と 11 章: ID と権限、CI/CD とテスト
- [OPS-001](../operations/OPS-001-initial-setup.md): 種まきと GitHub App の手順
- [OPS-002](../operations/OPS-002-landing-zone-lifecycle.md): 基盤のデプロイと削除の手順
- [OPS-003](../operations/OPS-003-operations.md): 自動で動くものと、知らせへの対応
