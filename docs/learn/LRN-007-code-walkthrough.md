---
id: LRN-007
title: コードの歩き方
status: approved
updated: 2026-12-29
summary: リポジトリの地図、設定からデプロイまでのつながり、テストの層、変更の例
minutes: 40
---

# コードの歩き方

この章では、リポジトリのどこに何があり、それらがどうつながっているかを説明します。
そのうえで、よくある 3 つの変更（切り替え項目を足す、ポリシーを足す、ポータルに画面を足す）を、触るファイルの順に歩きます。
基盤管理者は、自分で直し、自分で最新に保ちます。どこを触れば何が変わるかを知っていれば、変更を小さく、安全にできます。

## この章で分かること

- リポジトリの各ディレクトリの役割と、設定から Azure までのつながりを説明できる
- `alzkit` のコマンドと、テストの層（単体、plan、実環境、画面、エージェント）の場所が分かる
- 切り替え項目、ポリシーの割り当てと適用除外、ポータルの画面と API を足すときに、触るファイルが分かる
- 文書（日本語の正本と英語版）を保つ決まりと、そのコマンドを説明できる

前提: [LRN-001 全体像と思想](LRN-001-overview.md)、[LRN-006 パイプラインと ID](LRN-006-pipelines-and-identities.md)

## 1. リポジトリの地図

| 場所 | 中身 | 言語 |
|:--|:--|:--|
| [config/](../../config/) | 入力のすべて。`platform.yaml`、`settings.yaml`、`profiles/`、スタックの一覧、管理グループの階層、ポリシーの設定、払い出しとチームの定義 | YAML |
| [schemas/](../../schemas/) | 入力と、文書の見出し情報の JSON Schema。ポータルのフォームも、ここから作る | JSON Schema |
| [stacks/](../../stacks/) | Terraform のスタック。1 つのディレクトリが 1 つの state | Terraform |
| [modules/](../../modules/) | スタックが使うモジュール。`config`（設定と命名規則）、`policy`、`management-groups`、`firewall-rules`、`subscription-settings` と、払い出しの中に作る一式の `ai-service`、`data-service`、`databricks-service`、その部品の `encrypted-storage`、`private-endpoint` | Terraform |
| [lib/](../../lib/) | `alz` プロバイダーが読むライブラリ。ALZ と AMBA の版の指定、階層の定義（設定から生成）、この基盤だけのポリシー | JSON |
| [src/alzkit/](../../src/alzkit/) | 道具。設定と文書の検証、種まき、plan の検査、パイプラインの補助、Azure のクライアント | Python |
| [src/alzportal/](../../src/alzportal/) | ポータルの API。`alzkit` を使う | Python（FastAPI） |
| [src/alzsetup/](../../src/alzsetup/) | 紹介ページから始める初期設定の、GitHub Actions の側。`alzkit` の種まきを動かす | Python |
| [portal/](../../portal/) | ポータルの画面。`portal/site/` は、GitHub Pages に置く紹介ページと、初期設定、`main` の保護、ひな形の取り込みの画面 | TypeScript（React） |
| [tests/](../../tests/) | `unit`、`plan`、`combinations`、`spec`、`e2e`、`agents` の 6 つの層 | Python（pytest） |
| [docs/](../README.md) | 文書。要件、設計、ADR、運用手順、利用者ガイド、この学習資料 | Markdown |
| [.github/](../../.github/) | ワークフロー、共通の手順（`actions/`）、`main` のルール、Dependabot | YAML |
| [samples/](../../samples/) | 通しの確認に使うサンプルアプリ。基盤の一部ではない | Bicep など |

Python の道具は、[pyproject.toml](../../pyproject.toml) で `alzkit` と `alzportal` の 2 つのコマンドになります（`alzsetup` は、ワークフローが `python -m alzsetup` で動かします）。
道具の準備は `uv sync` です（[CONTRIBUTING.ja.md](../../CONTRIBUTING.ja.md) の「準備」）。

## 2. 部品のつながり

```mermaid
flowchart LR
  cfg["config/ の YAML"] --> sch["schemas/ で検証"]
  sch --> kit["alzkit<br>検証、テスト、ポータル"]
  cfg --> mod["modules/config<br>設定と命名規則"]
  mod --> stk["stacks/"]
  lib["lib/ と ALZ ライブラリ"] --> stk
  stk -- "パイプライン" --> az["Azure"]
  kit -- "plan の検査、実環境テスト" --> az
  ptl["ポータル"] -- "申請を PR に" --> cfg
  ptl -. "読むだけ" .-> az
```

### 設定を読む、2 つの実装

Terraform は、設定を YAML のまま読みます。変数ファイル（`.tfvars`）はありません。
読むのは [modules/config/main.tf](../../modules/config/main.tf) で、すべてのスタックがこのモジュールを通します。

```hcl
  platform = merge(
    yamldecode(file("${var.config_dir}/platform.yaml")),
    yamldecode(file("${var.config_dir}/settings.yaml")),
  )

  # 切り替え項目の値は、プロファイルで決まる。settings.yaml の toggles に書いた項目だけは、
  # プロファイルの値に替わる（ADR-0035）。
  toggles = merge(
    yamldecode(file("${var.config_dir}/profiles/${local.platform.profile}.yaml")).toggles,
    try(local.platform.toggles, {}),
  )
```

（[modules/config/main.tf](../../modules/config/main.tf) の 7〜17 行目）

Python の [src/alzkit/config.py](../../src/alzkit/config.py) も、同じ規則で同じ値を返します（`effective_toggles` など）。
命名規則も、Terraform（`modules/config`）と Python（[src/alzkit/naming.py](../../src/alzkit/naming.py)）の両方にあります。
同じことを 2 か所に書かない決まりの、ただ 1 つの例外です。Terraform はデプロイに、Python は検証、テスト、ポータルに要るからです。
一致は [tests/unit/test_terraform_parity.py](../../tests/unit/test_terraform_parity.py) が確かめます。

### スタックの形

どのスタックも、最初に `module "config"` を呼び、要る値を `locals` に取り出します。

```hcl
module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}
```

（[stacks/connectivity/main.tf](../../stacks/connectivity/main.tf) の 15〜18 行目）

あとは、`local.toggles.firewall` のような切り替え項目で、部品を置くかを決めます。
リソースは `azapi_resource` で、Azure Resource Manager の型と API の版をそのまま書きます（[ADR-0002](../adr/ADR-0002-azapi-only.md)）。

- **ほかのスタックの state は読みません。** 要る ID は、命名規則から組み立てます（`module.config.platform_resources` など）。
  ファイアウォールのプライベート IP のように実行時に決まる値は、実環境から読みます。
- **`for_each` のキーは、plan の時点で決まる値にします。** 作ってみるまで分からない ID をキーにすると、plan が作れません。
  命名規則から組み立てた名前は、リソースがまだなくても決まります。
- **一時的な失敗は、`azapi` の再試行で吸収します。** たとえば接続のスタックの `retry_not_ready` は、作ったばかりのリソースグループが見えないエラーを、待ってやり直します。待つのは、書き込みのときだけです。読み取りでも待つと、手で消されたものを、plan が待ち続けて失敗し、作り直せません。
  通信の切断（接続のリセットなど）は、`retry` を書いたリソースでは、`azapi` が自分ではやり直しません。どの `retry` にも、通信のエラーのパターン（`module.config.retry.transport`）を入れます。
  1 回の apply で完了させるためです。

スタックと、扱ってよいリソースの種類は、[config/stacks.yaml](../../config/stacks.yaml) に書きます。新しい種類のリソースを足すときは、ここにも足します。
足さないと、plan の検査（[tests/plan/test_resource_types.py](../../tests/plan/test_resource_types.py)）が失敗します。

### ポータルから設定へ

ポータルは設定ファイルを直接書きません。申請のフォーム（[src/alzportal/request_kinds.py](../../src/alzportal/request_kinds.py) の `KINDS`）が、
変えてよいファイル（払い出しとチームの定義、`config/settings.yaml`）と項目を決めています。
申請は [src/alzportal/requests.py](../../src/alzportal/requests.py) が PR にします（[LRN-006](LRN-006-pipelines-and-identities.md) の 7 章）。
フォームの入力欄は、`schemas/` のスキーマから、画面の [portal/src/components/SchemaForm.tsx](../../portal/src/components/SchemaForm.tsx) が作ります。

## 3. alzkit のコマンド

コマンドの一覧は [src/alzkit/__main__.py](../../src/alzkit/__main__.py) の先頭に、中身は `src/alzkit/cli/` にあります。`uv run alzkit <コマンド>` で動かします。

### 手元で使うもの

| コマンド | すること | つなぐ先 |
|:--|:--|:--|
| `validate [--strict]` | 設定を、スキーマと、スキーマで書けない規則で検証する。`--strict` は仮の値を失敗にする | 不要 |
| `docs check` | 文書の見出し情報、ID とファイル名、リンク、確かめの問題の書式、コードの抜き出し、訳、自動生成ブロックを検証する | 不要 |
| `docs generate` | 自動生成ブロック（文書一覧、切り替え項目の表、要件とテストの対応）を書き直す | 不要 |
| `docs translations` | 英語版がない文書と、訳が古い文書を出す | 不要 |
| `docs translated <ファイル>` | 訳を直した英語版に、いまの日本語の本文のハッシュを書く | 不要 |
| `terraform check` | `terraform fmt -check`、スタックごとの `init -backend=false` と `validate`、`tflint` | 不要 |
| `lib generate` | `config/management-groups.yaml` から、`lib/architecture_definitions/` を作り直す | 不要 |
| `versions check` / `versions update` | 固定しているバージョン（Azure の API の版、ALZ と AMBA のライブラリ、Terraform など）と最新版の差を出す / 最新版に書き換える | GitHub のタグ（Azure の資格情報は使わない） |
| `models check` | エージェントのモデルの新しい版、後継、廃止の予定、単価の違いを出す | Azure（読み取り） |
| `seed plan` / `seed apply` / `seed remove` | 種まき（[LRN-006](LRN-006-pipelines-and-identities.md) の 5 章）と、基盤を削除した後に、常設部分とポータルを全部消すこと | Azure と Entra ID（人の権限） |

### パイプラインが使うもの

| コマンド | すること |
|:--|:--|
| `ci ready`、`ci env`、`ci client-id`、`ci backend`、`ci state-exists`、`ci platform-deployed` | 初期設定が済んでいるか、サインインの設定、ID のクライアント ID、state の置き場所、基盤がデプロイ済みか |
| `ci landing-zone-mode`、`ci vending-mode` | 今回の実行で何をするか |
| `ci landing-zones [--changed-from]` | 扱う払い出しの名前 |
| `ci new-subscription <払い出し> [--wait]` | 新しく作るサブスクリプションを、先に作るか。作った後に、使えるようになるまで待つ |
| `ci annotate-terraform` | Terraform の出力のエラーを、GitHub Actions の注釈にする |
| `ci reapply [--always]` | 失敗した Terraform を、続きからやり直す。待てば通るもの（作った直後の読み取り、作ったばかりの Databricks）は 1 時間まで。`--always` を付けると、ほかの失敗も 2 回まで |
| `ci release build` / `upload` / `evaluation`、`ci portal-url`、`ci agents-changed` | ポータルの配布物、URL、エージェントの評価 |
| `policy remediate`、`policy exemptions` | ポリシーの修復、期限が近いか過ぎた適用除外 |
| `amba cleanup`、`vm-monitoring cleanup`、`detach <側>` | 部品を外すときの後片付けと、手放す手順（[ADR-0047](../adr/ADR-0047-detach-before-removal.md)） |
| `leftovers before` / `after`、`capacity wake` / `sleep`、`databricks …` | 削除で Terraform では消えないものの片付け、止まっているデータの容量を適用の間だけ動かすこと、Databricks の適用の前後にすること |

`src/alzkit/` のファイルは、1 つが 1 つの話題です。たとえば `plan.py` は plan の検査の中身、`seed.py` は種まき（作るものは `seed_resources.py`）、
`docs.py` は文書の検証、`arm.py` と `graph.py` は Azure と Microsoft Graph のクライアントです。

## 4. テストの層

[ADR-0007](../adr/ADR-0007-testing.md) で、テストを pytest で書き、実環境テストを先に書くと決めました（理由は [LRN-001](LRN-001-overview.md) の 5 章）。

| 層 | 場所 | 確かめること | Azure | どこで動くか |
|:--|:--|:--|:--|:--|
| 単体テスト | [tests/unit](../../tests/unit/)（ポータルの API は `tests/unit/portal`） | 設定の検証、ツール、ワークフローの決まり、ポータルの API | 不要 | CI（`uv run pytest`） |
| plan の検査 | [tests/plan](../../tests/plan/) | plan に、止めるべき変更がないこと | plan を作るのに要る | `terraform.yaml` の plan と apply |
| 組み合わせの plan | [tests/combinations](../../tests/combinations/) | 基盤の設定で選べる、どの組み合わせでも、すべてのスタックを plan できること | 不要 | CI（Terraform か設定を変えたとき） |
| 実環境テスト | [tests/spec](../../tests/spec/) | デプロイ後の Azure が仕様を満たすこと | 読み取り | apply の後、毎日、削除の後 |
| 画面のテスト | [tests/e2e](../../tests/e2e/) | 見本のデータで起動したポータルを、ブラウザーで操作して確かめる | 不要（`test_deployed.py` はデプロイしたポータル） | `portal.yaml` |
| エージェントの評価 | [tests/agents](../../tests/agents/) | 決まった質問を本物のモデルに聞き、答えを確かめる | 要る | `agents.yaml` |

- 単体テストは、`pyproject.toml` の `testpaths` で、`uv run pytest` の既定になっています。
- CI は、`tests/plan` と `tests/spec` を読み込めるかだけを確かめます（plan も資格情報もないので、すべてスキップになります）。
- 実環境テストは、スタックごとに `tests/spec/test_<スタック>.py` があります。Terraform の state を使わず、Azure Resource Manager を直接読みます。
  `--live` を付けたときだけ動きます。削除の後の確認は `--after-destroy`、デプロイの事前検証で拒否を確かめるものは `--preflight` です。
- テストには、対応する要件の ID を `@pytest.mark.req("...")` で付けます。`alzkit docs check` が、要件定義書にある ID かを確かめ、
  `docs generate` が、[要件定義書](../requirements/REQ-001-requirements.md) の要件とテストの対応表を作ります。

Terraform の静的な検査は `uv run alzkit terraform check` です。tflint がない手元では、tflint を飛ばします（CI では必須です）。

> **やってみよう**
>
> Azure にも GitHub にもつながずに、ポータルを見本のデータで動かします。
>
> ```bash
> (cd portal && npm ci && npm run build)
> ```
>
> ```bash
> uv run alzportal --demo
> ```
>
> <http://127.0.0.1:8000> を開きます。画面の上の帯で、見る人（利用者、基盤管理者など）と、基盤の状態を切り替えられます。

## 5. 変更の例

ここからの 3 つの例は、触るファイルの一覧です。どれも、PR を出すと CI と plan が動き、マージでパイプラインが反映します。

### 例 1: 切り替え項目を足す

費用のかかる新しい部品を、項目で置けるようにする場合です。

| 順 | ファイル | すること |
|:--|:--|:--|
| 1 | [schemas/toggles.schema.json](../../schemas/toggles.schema.json) | 項目を足す。`title`、`description`、型（`type` か `enum`）。費用がかかるなら `x-cost` |
| 2 | [config/profiles/free.yaml](../../config/profiles/free.yaml)、[production.yaml](../../config/profiles/production.yaml) | 両方に値を書く。プロファイルは、すべての項目に値が要る。`x-cost` がない項目は、同じ値にする |
| 3 | `stacks/<スタック>/*.tf` | `local.toggles.<項目>` で、`for_each` や値を切り替える |
| 4 | [config/stacks.yaml](../../config/stacks.yaml) | 新しいリソースの種類や、リソースプロバイダーの登録があれば足す |
| 5 | [config/policy.yaml](../../config/policy.yaml) | 費用のかかる機能を有効にするポリシーがあれば、`gated_assignments` で項目に結び付ける |
| 6 | [src/alzkit/plan.py](../../src/alzkit/plan.py) | 削除から守る種類（`PROTECTED_TYPES`）のリソースなら、その Terraform のアドレスと項目を `TOGGLED_RESOURCES` に足す。項目を無効にしたときの削除を、検査が止めないようにする |
| 7 | [src/alzkit/detach.py](../../src/alzkit/detach.py) | 部品を外す前に、使っている側が手放す必要があれば（[ADR-0047](../adr/ADR-0047-detach-before-removal.md)） |
| 8 | `tests/spec/test_<スタック>.py` | 有効なときにあり、無効なときにないこと（たとえば [tests/spec/test_connectivity.py](../../tests/spec/test_connectivity.py) の `COSTLY_TYPES`） |
| 9 | 文書 | `uv run alzkit docs generate` で、[基本設計書](../design/DES-001-architecture.md) の切り替え項目の表を作り直す。判断は ADR に残す |

Terraform の `modules/config` と Python の `alzkit.config` は、項目を名前で決め打ちしていないので、変えなくて済みます。
ポータルの「基盤の構成」の画面も、スキーマから入力欄と「費用がかかる」の説明を作るので、変えなくて済みます。

確かめ方は次のとおりです。

- `uv run alzkit validate`: プロファイルに値がない項目を、問題として出します。
- `uv run pytest`: `test_free_differs_from_production_only_where_it_costs_money` が、`x-cost` のない項目の差を止めます。
- PR の plan: どのスタックで何が増えるかが出ます。いまのプロファイルで無効なら、何も増えません。

### 例 2: ポリシーの割り当てを足す、適用除外を足す

#### 割り当てを足す

どの管理グループに何を割り当てるかは、ALZ のライブラリと、`lib/` のアーキタイプで決まります。
**アーキタイプ**とは、管理グループに付けるポリシーのまとまりです。この基盤だけの割り当ては、`*_custom` のアーキタイプに書きます。

```json
{
  "$schema": "https://raw.githubusercontent.com/Azure/Azure-Landing-Zones-Library/main/schemas/archetype_definition.json",
  "name": "landing_zones_custom",
  "policy_assignments": [
    "Deny-AI-Unapproved-Model",
    "Deny-Spoke-Dns-Zones",
    "Deny-VNet-Without-Ipam"
  ],
  "policy_definitions": [],
  "policy_set_definitions": [],
  "role_definitions": []
}
```

（[lib/archetype_definitions/landing_zones_custom.alz_archetype_definition.json](../../lib/archetype_definitions/landing_zones_custom.alz_archetype_definition.json)）

| 順 | ファイル | すること |
|:--|:--|:--|
| 1 | `lib/policy_definitions/<名前>.alz_policy_definition.json` | 組み込みや ALZ にない定義なら、足す。定義は `root_custom` のアーキタイプの `policy_definitions` にも書く |
| 2 | `lib/policy_assignments/<名前>.alz_policy_assignment.json` | 割り当てを足す。いまある割り当て（たとえば `Deny-VNet-Without-Ipam`）の形に合わせる |
| 3 | `lib/archetype_definitions/<アーキタイプ>_custom.alz_archetype_definition.json` | `policy_assignments` に名前を足す |
| 4 | [modules/policy/settings.tf](../../modules/policy/settings.tf) | 基盤の値（ログの保存先の ID など）を渡す。命名規則から組み立て、ほかのスタックの state は読まない |
| 5 | [config/policy-roles.yaml](../../config/policy-roles.yaml) | 修復用の ID に、一覧にないロールが要るなら足す |
| 6 | [config/policy.yaml](../../config/policy.yaml) | 費用のかかる機能を有効にするなら `gated_assignments`。ALZ の割り当てを使わないなら `removed_assignments` |
| 7 | `tests/spec/test_policy.py`、`tests/spec/policy_checks.py` など | 拒否するポリシーは、違反する内容が実際に拒否されることを確かめる（[ADR-0007](../adr/ADR-0007-testing.md)、[DES-003](../design/DES-003-governance.md) の 3.2） |

割り当ての名前を `config/policy.yaml` に書き誤ると、[modules/policy/main.tf](../../modules/policy/main.tf) の `postcondition` が plan を止めます。
管理グループの構成を変えたときは、[config/management-groups.yaml](../../config/management-groups.yaml) を直して `uv run alzkit lib generate` を実行します。
マージすると、`policy-canary` で検証用の階層に入り、実環境テストを通ってから、`policy` で本番に入ります。

#### 払い出しの適用除外を足す

払い出しごとの適用除外は、その払い出しの定義の `exemptions` に書きます。ふつうは、利用者がポータルの「ポリシーの適用除外」で申請します。

```yaml
exemptions:
- name: disks-without-customer-key
  assignment: landingzones/Enforce-Encrypt-CMK0
  policies:
  - Deny-OsAndDataDisk-Cmk
  category: waiver
  reason: 模擬の営業ポータルは検証用で、守るべきデータを置かない。ディスクは、Azure が管理する鍵で暗号化する。
  expires: '2027-06-30'
```

（`config/landing-zones/sales-portal.yaml` から。申請で書き換わるファイルなので、リンクにも、行番号にもしません）

- 項目の意味は [schemas/landing-zone.schema.json](../../schemas/landing-zone.schema.json) の `exemption` にあります。`expires` は任意です。
- `uv run alzkit validate` が、その払い出しに掛からない管理グループを書いたものを止めます。
  ない割り当てや、割り当てにないポリシーを書くと、plan が失敗します。
- 作るのは [stacks/landing-zones/exemptions.tf](../../stacks/landing-zones/exemptions.tf) です。期限を過ぎたものは、次の実行で消えます。
  期限まで 30 日以内のものは、毎日の `exemptions` の Issue に出ます。

基盤のすべてのサブスクリプションで、Defender for Cloud の推奨事項を除外するときは、`config/settings.yaml` の `benchmark_exemptions` に書きます
（ポータルの「基盤全体の適用除外」。作るのは [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf)）。
基盤が自分で作るリソースのための除外は、`modules/policy/hub-exemptions.tf` などにあります。

### 例 3: ポータルに画面と API を足す

台帳の「Private DNS ゾーン」を例に、API から画面までをたどります。

| 順 | ファイル | 例で見るところ |
|:--|:--|:--|
| 1 | `src/alzportal/<話題>.py` | 中身。[src/alzportal/ledger.py](../../src/alzportal/ledger.py) の `dns` |
| 2 | `src/alzportal/api/<話題>.py` | 経路。[src/alzportal/api/ledger.py](../../src/alzportal/api/ledger.py) の `@router.get("/api/ledger/dns")`。新しいファイルは、[src/alzportal/app.py](../../src/alzportal/app.py) に足す。サインインした人なら `Signed`、基盤管理者だけなら `Admin` を引数の型にする |
| 3 | `src/alzportal/demo*.py` | 見本のデータ。`uv run alzportal --demo` と画面のテストは、Azure と GitHub の代わりに、これを読む |
| 4 | `tests/unit/portal/test_<話題>.py` | API の単体テスト |
| 5 | [portal/src/api.ts](../../portal/src/api.ts) | 型と、読み込みのフック。`useDnsLedger` |
| 6 | `portal/src/pages/<画面>.tsx` | 画面。[portal/src/pages/DnsLedger.tsx](../../portal/src/pages/DnsLedger.tsx)。台帳の一覧（絞り込み、CSV、開く行）は、共通の `portal/src/components/LedgerList.tsx` |
| 7 | [portal/src/app.tsx](../../portal/src/app.tsx) と [portal/src/components/Shell.tsx](../../portal/src/components/Shell.tsx) | 画面の経路（`/ledger/dns`）と、メニュー（`ITEMS`） |
| 8 | [tests/e2e/test_ledgers.py](../../tests/e2e/test_ledgers.py) | 見本のデータで、画面を通して確かめる |
| 9 | 文書 | [DES-007](../design/DES-007-portal.md)、利用者の画面なら [GUIDE-001](../guide/GUIDE-001-portal.md)、要件の ID |

```python
@router.get("/api/ledger/dns")
def dns_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """Private DNS ゾーンの台帳（FR-PRT-31）。共有のゾーンと、見られる払い出しのゾーン。"""
    return services.ledger.dns(principal)
```

（[src/alzportal/api/ledger.py](../../src/alzportal/api/ledger.py) の 32〜35 行目）

![台帳（サブスクリプション、権限、DNS、ファイアウォール、適用除外）](../../portal/public/media/ledger.gif)

ポータルが、基盤や払い出しの Azure を変える API を足してはいけません。ポータルの ID は、そこを読むだけです（[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.md)）。
Azure を変えたいときは、申請の種類（`request_kinds.py` の `KINDS`）を足し、設定ファイルの変更として PR にします。

確かめ方は次のとおりです。

```bash
cd portal && npm run check && npm run build
```

```bash
uv run pytest tests/unit/portal
```

```bash
uv run --group e2e pytest tests/e2e
```

`npm run check` は、Biome と TypeScript の型の検査です。画面のテストは、はじめに `uv run --group e2e playwright install chromium` でブラウザーを入れます。
マージすると、`portal.yaml` が、配布物を作ってデプロイし、デプロイしたポータルを画面のテストで確かめます。

## 6. 文書を保つ

### 文書の決まり

[ADR-0013](../adr/ADR-0013-documentation.md) で、文書をこのリポジトリの `docs/` に Markdown で置き、コードと同じ PR で変えると決めました。
文書の正本が 1 つになり、レビューと履歴が、コードと同じ仕組みで残るからです。ポータルは、配布物に入った文書を出します。

| 決まり | 中身 |
|:--|:--|
| 見出し情報 | 先頭の YAML に `id`、`title`、`status`、`updated`。学習資料は `summary` と `minutes` も。形は [schemas/doc-frontmatter.schema.json](../../schemas/doc-frontmatter.schema.json) |
| ファイル名 | `<ID>-<名前>.md`。ID の接頭辞で置き場所が決まる（`LRN` は `docs/learn/`） |
| 自動生成ブロック | `<!-- generated:名前:start -->` と `end` で囲んだ部分。手で直さず、`uv run alzkit docs generate` |
| 設計判断 | ADR に残す。変えるときは、新しい ADR を書き、古いほうを廃止にする |
| 確かめの問題 | 学習資料の ```` ```quiz ```` のブロック。`? 問い`、`- 選択肢`、`+ 正しい選択肢`（1 つ）、`> 説明` の行 |
| コードの抜き出し | コードブロックの直後に `（[名前](パス) の 3〜11 行目）` と書くと、検証で、そのファイルのその行と同じかを確かめる。コードを変えて行がずれたら、いまの行番号を教えてくれる。英語版は、コメントを訳してよいので、元と行番号だけを日本語版と比べる |

### 日本語の正本と、英語版

[ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.md) で、正本を日本語にし、英語版を `<名前>.en.md` で隣に置くと決めました。

- 英語版の見出し情報には、訳したときの日本語の本文のハッシュ（`source_hash`）を書きます。
  ハッシュは、見出し情報と自動生成ブロックの中身を除いた本文から作るので、日付や生成した表が変わっただけでは、訳は古くなりません。
- 英語版がない文書は、`docs check` が失敗にします。訳が古い文書は、失敗にせず、注意として出します。
- 英語版から文書へのリンクは、英語版のある文書なら、英語版を指します。
- リポジトリの直下の文書（README、CONTRIBUTING、SECURITY、MAINTAINING）は、英語が `<名前>.md`、日本語が `<名前>.ja.md` です。
- 用語は、ADR-0048 の「用語の訳」の表に合わせます。

日本語の文書を変えたら、英語版を直して、ハッシュを書き直します。

```bash
uv run alzkit docs translated docs/learn/LRN-007-code-walkthrough.en.md
```

直しきれなかった訳は、週 1 回の `updates.yaml` が `translations` の Issue にまとめます。`uv run alzkit docs translations` で、同じ一覧が出ます。

![ポータルの文書の画面で、文書とこの学習資料を読み、言語を切り替える](../../portal/public/media/docs.gif)

## 7. 最新に保つ

外の変化への追い方は [MAINTAINING.ja.md](../../MAINTAINING.ja.md) にまとまっています。

| 知らせ | すること |
|:--|:--|
| Dependabot の PR（GitHub Actions、Python と npm のパッケージ、Terraform のプロバイダー） | 検査が通っていればマージする |
| `updates` の Issue（Azure の API の版、ALZ と AMBA のライブラリ、Terraform、uv、TFLint） | `uv run alzkit versions update` を実行して PR を出す |
| `agent-models` の Issue | `config/agents.yaml` を直す。ポータルのパイプラインが、配る前に評価する |
| `translations` の Issue | `.en.md` を直して `uv run alzkit docs translated <ファイル>` |

ALZ と AMBA のライブラリを上げたときは、`policy` と `policy-canary` の plan に出る、増える・消える定義と割り当てを読みます。
`config/policy.yaml` で使う割り当ての名前がライブラリにないと、plan が失敗します。名前が変わったものは、`lib/` の上書きを直します。

GitHub Actions は、コミットの SHA で固定し、版をコメントに書きます（`uses: owner/action@<sha> # vX.Y.Z`）。
リリースは `main` のタグ（`vYYYY.MM.DD`）で、[CHANGELOG.md](../../CHANGELOG.md) の **Unreleased** をその版の下に移します。
タグは人のための目印で、デプロイされるのは `main` です。

## 確かめよう

```quiz
? 新しい切り替え項目を schemas/toggles.schema.json に足しましたが、config/profiles/free.yaml に値を書き忘れました。どこで分かりますか。
+ uv run alzkit validate が、値のない項目として問題を出す
- terraform apply の途中で、初めて分かる
- 分からない。値のない項目は false として扱われる
> プロファイルは、すべての項目に値を書く決まりで、alzkit validate（_check_profile）が確かめます。
> CI の静的検査でも validate --strict が動くので、PR の段階で止まります。
```

```quiz
? スタック A が、スタック B の作ったリソースの ID を使いたいとき、どうしますか。
- terraform_remote_state で、B の state を読む
+ modules/config の命名規則から、ID を組み立てる
- B の出力を、手で config/ に書き写す
> スタックは、ほかのスタックの state を読みません（ADR-0003）。読む側に、相手の state 全体の読み取り権限が要るからです。
> 名前と ID は命名規則から組み立て、実行時に決まる値だけを実環境から読みます。
```

```quiz
? ポータルに、利用者が VNet のサブネットをその場で作れるボタンを足したくなりました。どう作りますか。
- ポータルの API から、ポータルのマネージド ID で Azure に PUT する
+ 申請の種類（request_kinds.py の KINDS）として作り、払い出しの定義を変える PR にする
- 利用者に、Azure ポータルで作ってもらう
> ポータルの ID は、基盤と払い出しを読むだけで、変える権限を持ちません（ADR-0009）。
> 変更はすべて、設定ファイルの PR として、検査、承認、パイプラインを通します。サブネットは、いまも「VNet の払い出しと拡張」の申請で足せます。
```

```quiz
? 日本語の文書を直したのに、英語版を直さずにマージしました。どうなりますか。
- CI の docs check が失敗し、マージできない
+ docs check は注意を出すだけで、週 1 回の translations の Issue に、古い訳として出る
- 英語版が、自動で訳し直される
> 英語版がない文書は失敗にしますが、訳が古いだけなら注意にとどめます（ADR-0048）。
> 古い訳は source_hash で見分け、translations の Issue で知らせます。直したら alzkit docs translated でハッシュを書き直します。
```

```quiz
? 新しいポリシーの割り当てを lib/ に足し、main にマージしました。最初にどこへ適用されますか。
+ policy-canary のスタックで、検証用の階層に
- policy のスタックで、本番の階層に
- すべての払い出しに、直接
> 管理グループを対象にする変更は、検証用の階層に先に入れ、実環境テストに合格してから本番に進みます（ADR-0027）。
> policy-canary と policy は、同じ modules/policy を、対象の階層だけ変えて使います。
```

## まとめ

- 入力は `config/` の YAML で、`schemas/` で検証します。Terraform は `modules/config` で、Python は `alzkit.config` で、同じ値を読みます。
- スタックは `module "config"` から値を取り、ほかのスタックの state を読まず、命名規則で ID を組み立てます。
- `alzkit` は、手元の検証と、パイプラインの補助の両方を持ちます。テストは、単体、plan、組み合わせの plan、実環境、画面、エージェントの 6 層です。
- 変更は、YAML とスキーマで済まないかをまず考えます。切り替え項目、ポリシー、ポータルの画面には、それぞれ決まった触り方があります。
- 文書は日本語が正本で、英語版は `source_hash` で追います。自動生成ブロックは `docs generate` で作り直します。

## もっと詳しく

- [基本設計書](../design/DES-001-architecture.md): リポジトリの構成（2 章）、設定とプロファイル（3 章）、CI/CD とテスト（11 章）
- [ADR-0007](../adr/ADR-0007-testing.md): テストの種類と、実環境テストを先に書くこと
- [ADR-0008](../adr/ADR-0008-python.md): 道具とポータルを Python で書く
- [ADR-0013](../adr/ADR-0013-documentation.md): 文書をリポジトリに置き、検証する
- [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.md): 日本語の正本と英語版、用語の訳
- [DES-003](../design/DES-003-governance.md): ポリシーの組み立て、基盤の値の渡し方、適用除外
- [DES-007](../design/DES-007-portal.md): ポータルの API と画面の設計
- [CONTRIBUTING.ja.md](../../CONTRIBUTING.ja.md): 準備、検査のコマンド、PR と文書の決まり
- [MAINTAINING.ja.md](../../MAINTAINING.ja.md): 最新に保つ方法と、ライブラリの上げ方
- [docs/README.md](../README.md): 文書の一覧と、管理の決まり
