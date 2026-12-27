---
id: LRN-002
title: 管理グループとポリシー
status: approved
updated: 2026-12-22
summary: 管理グループの階層、ALZ ライブラリ、ガードレール、修復、適用除外、MCSB の扱い
minutes: 35
---

# 管理グループとポリシー

この章は、Azure の上で「決まり」を受け持つ 2 つの層、管理グループの階層とポリシーを扱います。
利用者のデプロイが拒否されたときの相談、適用除外の承認、ALZ ライブラリの更新は、どれも基盤管理者の仕事です。
どの決まりが、どのファイルから、どの順で Azure に届くかを知っていれば、どれも安全に行えます。

## この章で分かること

- 管理グループの階層を、だれが、どのスタックで作るかを説明できる
- ALZ ライブラリと `lib/` から、管理グループごとの割り当てが決まるまでの流れと、そのコードの場所が分かる
- サービス別のガードレールを `free` でも強制する理由と、修復の仕組みを説明できる
- 適用除外の 3 つの入口（払い出しの定義、ポリシーのスタック、MCSB の基盤全体の除外）を区別できる
- 検証用の階層と、state のストレージを守るポリシーが、なぜその形なのかを説明できる

前提: LRN-001（全体像と思想）

## 1. 全体の流れ

はじめに、言葉をそろえます。

| 言葉 | 意味 |
|:--|:--|
| 管理グループ | サブスクリプションを入れる箱。箱は入れ子にでき、上の箱に掛けた決まりは、下の箱とその中のサブスクリプションにも効きます |
| ポリシーの定義 | 「こういうリソースは拒否する」「こういう設定を足す」という 1 つの決まり |
| イニシアティブ | 定義をまとめたもの（ポリシーセットとも呼びます） |
| 割り当て | 定義かイニシアティブを、管理グループなどの範囲に掛けること。パラメーターと、強制するかどうか（`enforcementMode`）を持ちます |
| アーキタイプ | 「この管理グループには、この割り当てを置く」というまとまり。ALZ ライブラリの用語です |
| ALZ ライブラリ | Microsoft が公開している Azure Landing Zones の定義、イニシアティブ、割り当て、アーキタイプの集まり |

この基盤では、決まりは次の順に Azure へ届きます。

```mermaid
flowchart LR
  MG[管理グループの階層<br>config/management-groups.yaml] -->|alzkit lib generate| ARCH[アーキテクチャ定義<br>lib/architecture_definitions/]
  LIB[ALZ と AMBA のライブラリ<br>版を固定] --> DS[alz プロバイダーの<br>データソース]
  CUSTOM[この基盤だけの定義<br>lib/] --> DS
  ARCH --> DS
  CFG[ポリシーの設定<br>config/policy.yaml] --> MOD[modules/policy]
  DS --> MOD
  MOD -->|azapi| AZ[Azure の定義、割り当て、<br>ロール割り当て、適用除外]
```

関わるスタックは 4 つです。スタックは、state を 1 つ持つ Terraform の単位です。

| スタック | 対象 | apply する ID | 中身 |
|:--|:--|:--|:--|
| `management-groups-canary` | 検証用の階層 | bootstrap | `modules/management-groups` |
| `policy-canary` | 検証用の階層 | governance | `modules/policy` |
| `management-groups` | 本番の階層 | bootstrap | `modules/management-groups` |
| `policy` | 本番の階層 | governance | `modules/policy` |

どのスタックも、中身はモジュールにあり、スタックは対象の階層（`root` か `canary`）を渡すだけです。
たとえば [stacks/policy-canary/main.tf](../../stacks/policy-canary/main.tf) は、`modules/policy` を `hierarchy = "canary"` で呼ぶだけの数行です。
パイプラインと ID の全体は LRN-006（パイプラインと ID）で扱います。

## 2. 管理グループの階層

### 2.1 形

階層は [config/management-groups.yaml](../../config/management-groups.yaml) に 1 回だけ書きます。
ID は `<root_id>-<name>`（例: `alz-corp`）です。

```mermaid
flowchart TB
  ROOT[最上位 alz] --> PF[platform]
  ROOT --> LZ[landingzones]
  ROOT --> SB[sandbox]
  ROOT --> DC[decommissioned]
  PF --> MGT[management]
  PF --> CON[connectivity]
  PF --> IDN[identity]
  PF --> SEC[security]
  LZ --> CORP[corp]
  LZ --> ONL[online]
```

| 管理グループ | 置くもの |
|:--|:--|
| `management` | 管理用サブスクリプション（ログの保存先など） |
| `connectivity` | 接続用サブスクリプション（ハブ、AVNM、DNS） |
| `security` | セキュリティ用サブスクリプション（Sentinel） |
| `identity` | いまは空。ID 用サブスクリプションを使うときに足します |
| `corp`、`online` | 払い出したサブスクリプション。社内向けは `corp`、インターネット向けは `online` |
| `sandbox`、`decommissioned` | 検証用と、廃止した払い出し |

定義の一部です。`archetypes` が、その管理グループに置くアーキタイプです。

```yaml
management_groups:
  - name: platform
    display_name: Platform
    # platform_custom は、この基盤だけの割り当て（lib/archetype_definitions/）
    archetypes: [platform, platform_custom, amba_platform]
  - name: management
    display_name: Management
    parent: platform
    archetypes: [management, amba_management]
    subscriptions: [management]
  - name: connectivity
    display_name: Connectivity
    parent: platform
    archetypes: [connectivity, amba_connectivity]
    subscriptions: [connectivity]
```

（[config/management-groups.yaml](../../config/management-groups.yaml) の 16〜30 行目）

常設部分のサブスクリプション（state の置き場所や CI 用の ID がある、パイプラインの土台）は、この階層の外に置きます。
基盤のポリシーと、基盤を作る ID の権限が、常設部分に及ばないようにするためです。

### 2.2 だれが作るか

階層は 2 つの手で作ります。

| 部分 | 作るもの | コード |
|:--|:--|:--|
| 最上位の管理グループ `alz` と `alz-canary` | 種まき（人の権限で 1 回実行する `uv run alzkit seed apply`） | [src/alzkit/seed.py](../../src/alzkit/seed.py) の `management_groups` |
| その下の管理グループと、基盤用サブスクリプションの配置 | `management-groups` と `management-groups-canary` のスタック（bootstrap の ID） | [modules/management-groups/main.tf](../../modules/management-groups/main.tf) |

種まきは、テナント全体の管理グループの設定も置きます（同じファイルの `hierarchy_settings`）。
管理グループを指定せずに作ったサブスクリプションは `alz` に入り、管理グループの作成には権限が要るようになります。
階層の外に、ポリシーの効かないサブスクリプションができないようにするためです。

下の階層を governance ではなく bootstrap の ID で作ることは、[ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md) で決めました。
実環境で確かめると、管理グループを作った ID は、その管理グループの所有者になりました。
また、サブスクリプションを管理グループの間で動かすには、条件のないユーザー アクセス管理者が要りました。
governance に作らせると、ロールを割り当てる権限に付けた条件が、意味を持たなくなります。
そこで、もともと最も慎重に扱っている bootstrap に任せ、ポリシーを頻繁に変える governance の権限は狭いままにしました。
bootstrap のスタックに関係のないリソースが紛れ込まないよう、[config/stacks.yaml](../../config/stacks.yaml) の `resource_types` に、扱ってよい種類を書いています。
plan にそれ以外があれば、plan の検査が失敗します。

### 2.3 コードの読み方

[modules/management-groups/main.tf](../../modules/management-groups/main.tf) は短いファイルです。

- `level_1` と `level_2` のリソースに分けて、浅いほうから作ります。親が先にないと、子を作れないためです。
  深さは、最上位の下に 2 段までです（[modules/config/main.tf](../../modules/config/main.tf) の `hierarchies` が `level` を 1 か 2 にします）。
- `placement` が、基盤用サブスクリプションを決まった管理グループに置きます。置くのは本番の階層だけです。
  スタックを消すと、サブスクリプションは既定の配置先（`alz`）に戻ります。
- 作った直後や消した直後の一時的な失敗（親が見えない、子が残って見える、権限がまだ届かない）は、`retry` の
  `error_message_regex` で待ってやり直します。1 回の apply で最後まで通すためです。

### 2.4 変え方

1. [config/management-groups.yaml](../../config/management-groups.yaml) を変えます。項目の意味は [schemas/management-groups.schema.json](../../schemas/management-groups.schema.json) にあります。
2. `uv run alzkit lib generate` で `lib/architecture_definitions/` を作り直します。手で編集しません。
3. `uv run alzkit validate` で確かめます。生成し直していなければ、ここで失敗します。
4. PR を出します。マージすると、検証用の階層に先に入り、合格してから本番に入ります（6 章）。

> **やってみよう**: `config/management-groups.yaml` の `display_name` を 1 つ変えて、`uv run alzkit validate` を実行してください。
> 次に `uv run alzkit lib generate` を実行し、`lib/architecture_definitions/` のどこが変わるかを `git diff` で見てください。
> 確かめたら、`git checkout -- config lib` で元に戻します。

## 3. ALZ ライブラリと lib/

### 3.1 ライブラリの固定

ALZ ライブラリと AMBA（Azure Monitor Baseline Alerts）のライブラリは、[lib/alz_library_metadata.json](../../lib/alz_library_metadata.json) の `dependencies` で版を固定しています。
いまは `platform/alz` が `2026.12.1`、`platform/amba` が `2026.10.0` です。
新しい版は、週 1 回の [.github/workflows/updates.yaml](../../.github/workflows/updates.yaml)（`uv run alzkit versions check`）が見つけて、Issue で知らせます。

ライブラリは、`alz` プロバイダーのデータソース（`data "alz_architecture"`）で読みます。
`alz` プロバイダーは計算だけに使い、Azure への適用は `azapi` で行います。
プロバイダーの設定は [stacks/policy/terraform.tf](../../stacks/policy/terraform.tf) にあり、`library_references` が `lib/` を指します。
`lib/` のメタデータが、さらに ALZ と AMBA のライブラリを依存として引き込みます。

### 3.2 この基盤だけのアーキタイプ

ライブラリのアーキタイプ（`root`、`platform`、`landing_zones`、`corp` など）に、この基盤だけのものを重ねます。
置き場所は [lib/archetype_definitions/](../../lib/archetype_definitions/) です。

| アーキタイプ | 管理グループ | 割り当て | 目的 |
|:--|:--|:--|:--|
| `root_custom` | 最上位 | `Deploy-Diag-LogsAudit` | リソースの診断ログのうち、監査の種類だけを送る |
| `platform_custom` | `platform` | `Audit-Tag-DeployedBy`、`Audit-Tag-DeployedBy-Rg` | Terraform の管理の外にあるリソースを見つける |
| `landing_zones_custom` | `landingzones` | `Deny-VNet-Without-Ipam`、`Deny-Spoke-Dns-Zones`、`Deny-AI-Unapproved-Model` | IPAM 以外のアドレス、勝手な Private DNS ゾーン、認めていない AI のモデルを拒否する |

独自の定義は [lib/policy_definitions/](../../lib/policy_definitions/)、割り当ては [lib/policy_assignments/](../../lib/policy_assignments/) にあります。
定義は、ALZ ライブラリと同じく最上位の管理グループに置きます（`root_custom`）。

### 3.3 割り当てを外す、出し分ける

ライブラリの割り当てを外すのに、アーキタイプを上書きするファイルは使いません。
[config/policy.yaml](../../config/policy.yaml) に、割り当ての名前で書きます。

| 項目 | 意味 | いまの中身 |
|:--|:--|:--|
| `removed_assignments` | プロファイルによらず割り当てない | Defender for Cloud を自動で設定するもの、アクティビティログとサービス正常性を自動で設定するもの、AMBA の通知先（計 11 個） |
| `gated_assignments` | 切り替え項目が有効なときだけ割り当てる | DDoS の関連付け、診断ログ（全種類か監査だけか）、VM Insights、変更履歴、VM のバックアップ、AMBA のアラート |

外したものの多くは、同じことを Terraform がサブスクリプションごとに置くからです（LRN-003 の 4 章と 5 章）。
`modules/config` がこの 2 つをまとめて `excluded_policy_assignments` にし、`modules/policy` がライブラリの割り当てから除きます。

名前を書き誤ると、費用のかかる割り当てが、切り替え項目が無効でも入ってしまいます。
そこで、データソースの事後条件で止めます。

```hcl
  # 割り当てないもの（config/policy.yaml）の名前の書き誤りや、ライブラリの更新での改名を見逃すと、
  # 費用のかかる割り当てが、切り替え項目が無効でも入ってしまう。
  lifecycle {
    postcondition {
      condition = length(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))) == 0
      error_message = "config/policy.yaml の割り当てのうち、ライブラリにないもの: ${join("、", sort(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))))}"
    }
  }
```

（[modules/policy/main.tf](../../modules/policy/main.tf) の 28〜39 行目）

なお、同じファイルの先頭のコメントは「ポリシーの増減は、lib/archetype_definitions/ の上書き」と書いていますが、
いまの仕組みでは、外すのは `config/policy.yaml`、足すのは `lib/` の独自のアーキタイプです。

### 3.4 基盤の値を渡す

ライブラリの割り当ては、ログの保存先などを仮の値で持っています。
[modules/policy/settings.tf](../../modules/policy/settings.tf) が、この基盤の値に置き換えます。

- `policy_default_values`: ワークスペース、監視エージェントの ID、データ収集ルール、DNS ゾーンの置き場所、DDoS 保護プラン、AMBA の値など。
- `policy_assignments_to_modify`: 既定値では渡せない、割り当てごとのパラメーター（`Deny-VNet-Without-Ipam` の AVNM の ID など）。

参照先の ID は、ほかのスタックの state を読まず、命名規則から組み立てます。
仮の値が残っていないことは、plan の検査（[tests/plan/test_policy.py](../../tests/plan/test_policy.py)）と実環境テストの両方で確かめます。

### 3.5 ライブラリを上げるとき

1. Issue を見て、`uv run alzkit versions update` で版を書き換えます。
2. PR の plan で、増えた割り当て、消えた割り当て、強制が変わるものを見ます。ライブラリが新しく DoNotEnforce で配るものは、4 章のとおり強制になります。
3. `config/policy.yaml` の名前がライブラリから消えていれば、上の事後条件で plan が失敗します。
4. 修復用の ID に新しいロールが要るようになれば、plan の検査が失敗します。必要性を確かめて [config/policy-roles.yaml](../../config/policy-roles.yaml) に足します。
5. DNS のポリシーが登録先にするゾーンが変われば、実環境テストが失敗します。[config/private-dns-zones.yaml](../../config/private-dns-zones.yaml) を合わせます（LRN-004）。

## 4. ガードレール

### 4.1 サービス別のガードレールを強制する

ガードレールは、利用者のサブスクリプションに掛ける、外せない決まりのことです。
ALZ ライブラリは、サービス別のガードレール（`Enforce-GR-*`、`Enforce-Encrypt-CMK0`、`Enforce-Subnet-Private`）を、
違反を拒否せずに記録だけする設定（`DoNotEnforce`）で配ります。
[ADR-0030](../adr/ADR-0030-service-guardrails.md) によれば、割り当て 80 個のうち 28 個がこれで、`platform` と `landingzones` に割り当たります。

この 28 個も、`free` と `production` の両方で強制することを、[ADR-0030](../adr/ADR-0030-service-guardrails.md) で決めました。
ポリシーそのものには費用がかからないので、`free` だけ緩める理由がありません。
決まりが違うと、`free` で動いたものが `production` で拒否され、`free` で確かめる意味が薄れます。
記録だけのガードレールは守られず、違反が増えてから直すことになります。
通したいものには、適用除外（7 章）という出口があります。

コードは、切り替え項目 `guardrails_enforced` を見て、`DoNotEnforce` の割り当てを、名前の一覧を持たずにすべて強制にします。

```hcl
        {
          # ライブラリが「強制しない」（違反を記録するだけ）で割り当てるガードレールを、強制にする
          # （切り替え項目 guardrails_enforced）。
          for property in ["enforcementMode"] : property => "Default"
          if local.toggles.guardrails_enforced && try(item.content.properties.enforcementMode, "") == "DoNotEnforce"
        },
```

（[modules/policy/main.tf](../../modules/policy/main.tf) の 86〜91 行目）

違反したときのメッセージは、ライブラリの文にある印 `{enforcementMode}` を、強制するものは `must`、記録だけのものは `should` に置き換えます（同じファイルの 92〜104 行目）。
`guardrails_enforced` は、どちらのプロファイルでも `true` です。すでにリソースのある環境に入れるときに、記録だけから始めるためだけに残しています。

### 4.2 部品があるときだけの 1 本

ネットワークのガードレール（`Enforce-GR-Network0`）には、基盤の部品がないと満たせないものがあります。

```hcl
  network_guardrail = {
    policy_assignments = {
      "Enforce-GR-Network0" = {
        parameters = {
          ddosPlanResourceId = jsonencode({ value = local.ddos_plan_exists ? local.resources.ddos_protection_plan_id : "" })
          vnetModifyDdos     = jsonencode({ value = local.ddos_plan_exists ? "Modify" : "Disabled" })
          subnetUdr          = jsonencode({ value = "Deny" })
        }
      }
    }
  }
```

（[modules/policy/settings.tf](../../modules/policy/settings.tf) の 67〜77 行目）

- 「VNet を DDoS 保護プランに関連付ける」は、プランがあるとき（`ddos_protection` が `network`）だけ `Modify` にします。
- 「サブネットに経路表を付ける」（`subnetUdr`）は、いつも `Deny` です。払い出しは、ファイアウォールがなくても経路表を作ってサブネットに付けるので、`free` でも満たせます。
  ハブのサブネットだけは、適用除外で外します（7.2）。

[ADR-0030](../adr/ADR-0030-service-guardrails.md) の決定には「経路表の 1 本は、ファイアウォールがあるときだけ有効にする」とありますが、いまのコードと [DES-003](../design/DES-003-governance.md) の 3.6 は「いつも拒否」です。コードが正しい動きです。

ストレージのガードレール（`Enforce-GR-Storage0`）にある、クラシックの Defender for Storage をストレージごとに有効にするポリシーは、`storageThreatProtection` を `Disabled` にして止めています。
Defender for Cloud のプランは、Terraform がサブスクリプションごとに決めるからです（LRN-003）。

### 4.3 ポリシーは基盤のリソースの後

本番のスタックの順は、管理グループ → 基盤のリソース（`log-archive`、`management`、`connectivity`）→ `policy` → 払い出し、です。
ポリシーを基盤のリソースより後に置くことは、[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md) で決めました。

理由は、削除の順にあります。削除はデプロイの逆順です。
ALZ は、監視エージェント用の ID の削除を拒否するポリシー（`DenyAction-DeleteUAMIAMA`）を `platform` に割り当てます。
ポリシーが先にデプロイされていると、削除では `management` が先になり、まだ効いているポリシーが ID の削除を止めます。
ポリシーを後に置けば、削除のときは先に消えます。

この順のおかげで、修復用の ID に、特定のリソース（ログの保存先、Private DNS ゾーン）を対象にしたロールを、`policy` スタックが割り当てられます。
対象のリソースは、もうできているからです。どのリソースグループが「先にできているか」は、`settings.tf` の `resource_groups_ready` に書きます。

受け入れたこともあります。最初のデプロイでは、基盤のリソースが、ポリシーが効く前に作られます。
そこで、基盤のリソースが強制しているガードレールに違反していないことを、実環境テスト（[tests/spec/test_policy.py](../../tests/spec/test_policy.py) の `test_platform_resources_pass_the_enforced_guardrails`）が毎回確かめます。

## 5. 修復

自動修復型のポリシー（`DeployIfNotExists` と `Modify`）は、割り当てた後に作られたか、変更されたリソースしか直しません。
割り当てより前からあるもの（サブスクリプションそのものを含む）は、修復タスクを作って直します。
これを行うのが `uv run alzkit policy remediate` です（[src/alzkit/remediate.py](../../src/alzkit/remediate.py)）。

1. 基盤の階層の下にあるサブスクリプションで、ポリシーの評価をやり直す
2. 自動修復型のポリシーに非準拠のリソースを、サブスクリプションと割り当てごとに数える
3. その組ごとに修復タスクを作り、終わるまで待つ。同じサブスクリプションで同じ定義を直す組は、順に直す
   （同じリソースを 2 本のタスクが同時に書くと、後から届いた方が断られるため）。直せなかったリソースがあるタスクは、
   もう一度だけ直す。それでも直らなければ、基盤用サブスクリプションのものはジョブを失敗にし、払い出したものは
   警告にして先へ進む（利用者のリソース 1 つで、会社全体の基盤の実行を止めないため）

2 で数えるのは、1 の評価が書いた新しい記録だけです。
割り当てを外したり効果を無効にしたりしても、前の「非準拠」の記録が 1 日ほど残り、それに修復タスクを作ると失敗するためです。

| いつ | どこで |
|:--|:--|
| `policy` スタックの apply の直後 | [.github/workflows/terraform.yaml](../../.github/workflows/terraform.yaml) の `Remediate` の段（`remediate: true` のときだけ。[.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml) が `policy` で渡す） |
| 毎日の定期実行 | 同じ段。定期実行では、差分がなくても apply のジョブを動かす |

評価と修復には `Microsoft.PolicyInsights` が要ります。[stacks/policy/main.tf](../../stacks/policy/main.tf) が、基盤用サブスクリプションのすべてに登録します。

修復が作るものは、Terraform の state に入らず、基盤を削除しても残ります。
そこで、サブスクリプションそのものに置く設定（アクティビティログ、サービス正常性、Defender for Cloud）は、修復に任せず Terraform が置きます。
この判断は [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md) で、LRN-003 で詳しく見ます。

## 6. 検証用の階層（カナリア）

本番と同じ構成の管理グループを `alz-canary` の下に作り、パイプラインはそこを先に通します。
[ADR-0027](../adr/ADR-0027-canary-first.md) で決めました。

```mermaid
flowchart LR
  B[常設部分<br>bootstrap] --> C1[検証用の階層<br>management-groups-canary]
  C1 --> C2[検証用のポリシー<br>policy-canary]
  C2 -->|実環境テストに合格| P1[本番の階層<br>management-groups]
  P1 --> P2[書き出し先<br>log-archive]
  P2 --> P3[運用ログ<br>management]
  P3 --> P4[ネットワーク<br>connectivity]
  P4 --> P5[本番のポリシー<br>policy]
  P5 --> P6[チーム<br>entra]
  P6 --> P7[払い出し<br>landing-zones]
  P7 --> P8[購入<br>purchases]
```

管理グループを対象にする変更は、影響がいちばん広いからです。割り当て 1 つで、すべての利用者のデプロイが止まることがあります。
検証用の階層は、管理グループとポリシーだけなので、費用がかかりません。
スタックごとに plan、plan の検査、apply、実環境テストを行い、どれかが失敗すると後ろのスタックは動きません。

検証用の階層は、本番と次の点が違います。

| 違い | 理由 |
|:--|:--|
| 表示名の末尾に ` (canary)` が付く | 見分けるため |
| サブスクリプションを置かない | 置くと、本番と同じ数のサブスクリプションが要る |
| 特定のリソースを対象にしたロールを割り当てない | サブスクリプションがなく修復が動かない。本番のリソースに依存しないので、本番より前に置ける（[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md)） |
| ハブとログのストレージの適用除外、`SecurityCenterBuiltIn` の削除、AMBA の監視閲覧者を置かない | どれも本番のサブスクリプションかリソースが相手 |

コードでは、`modules/policy` の中の `var.hierarchy == "root"` の条件が、この違いを作っています（`main.tf`、`hub-exemptions.tf`、`log-storage-exemption.tf`、`benchmark.tf`、`amba.tf`）。

受け入れたこともあります。検証用の階層にはリソースがないので、ポリシーが実際のリソースに与える効果（拒否、修復）は確かめられません。
確かめられるのは、定義と割り当てが Azure に受け付けられることと、割り当ての中身が設計どおりであることです。
本番の実環境テストの `test_real_hierarchy_carries_what_was_verified_on_the_canary` は、本番の割り当てが、検証用で確かめたものと同じであることを見ます。

## 7. 適用除外

適用除外は、割り当てを残したまま、特定の範囲だけ決まりを外すものです。この基盤には、入口が 3 つあります。

| 入口 | 書く場所 | 作るスタック（ID） | 範囲 |
|:--|:--|:--|:--|
| 払い出しごと | 払い出しの定義の `exemptions` | `landing-zones`（vending） | 払い出したサブスクリプション、その中のリソースグループかリソース |
| 基盤の例外 | コード（`modules/policy/hub-exemptions.tf`、`log-storage-exemption.tf`） | `policy`（governance） | 基盤のリソースグループ |
| MCSB の基盤全体の除外 | `config/policy.yaml` と `config/settings.yaml` の `benchmark_exemptions` | `policy`（governance） | 管理グループ（8 章） |

### 7.1 払い出しごとの適用除外

利用者が、払い出しの定義を変える申請として出します。基盤管理者が承認してマージすると、払い出しのパイプラインが、その 1 件だけ適用します。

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

作るのは [stacks/landing-zones/exemptions.tf](../../stacks/landing-zones/exemptions.tf) です。

- `assignment` は、対象の割り当て（`<管理グループ>/<割り当ての名前>`）です。`policies` を書くと、割り当ての中の、そのポリシーだけに掛かります（省略すると、割り当ての全体）。
- `category` は、`waiver`（承知のうえで受け入れる）か `mitigated`（別の方法で満たしている）です。
- `assignment` に、ない割り当てや、割り当てにない参照 ID を書くと、plan が失敗し、書ける名前の一覧が出ます。マージの前に分かります。
- `assignment` の代わりに `mcsb` を書くと、MCSB の v1 と v2 の割り当てに、まとめて掛かります。
- `expires`（期限）は任意です。書くと、その日の終わり（協定世界時）まで効き、過ぎると次の実行で消えます。
- 廃止した払い出しには作りません。
- 払い出しの定義は、ポータルの申請が書き直すので、手で書いたコメントは残りません（[DES-007](../design/DES-007-portal.md)）。

利用者は、自分のサブスクリプションの所有者ですが、基盤の割り当ての適用除外は自分では作れません（[ADR-0033](../adr/ADR-0033-users-own-their-subscription.md)）。
管理グループの割り当てを対象にするには、その割り当てへの権限が要り、それを持つのは払い出し用の ID だけだからです。
定義を通さずに作った適用除外があれば、実環境テストが失敗します。

期限の近いものは、2 か所で知らせます。

| 仕組み | 宛先 | コード |
|:--|:--|:--|
| 毎日の定期実行の `Exemptions` ジョブが、30 日以内のものと過ぎたものを Issue（ラベル `exemptions`）にする | 基盤管理者 | `uv run alzkit policy exemptions`（[src/alzkit/exemptions.py](../../src/alzkit/exemptions.py)） |
| ポータルの定期通知のお知らせ（設定でオンならメールも） | 払い出しの責任者 | [src/alzportal/notices.py](../../src/alzportal/notices.py) |

利用者向けの書き方は [GUIDE-002](../guide/GUIDE-002-guardrails.md) にあります。
ただし、GUIDE-002 の「期限が来たら」の節は「責任者へのメールは準備中」と書いていますが、いまのコードでは責任者にもお知らせ（とメール）で届きます。

> **やってみよう**: `uv run alzkit policy exemptions` を実行してください。Azure には接続せず、払い出しの定義だけを読んで、
> 期限まで 30 日以内か過ぎた適用除外を表示します。ポータルでは「台帳」の「適用除外」で、同じものを期限と一緒に見られます。

![台帳で、サブスクリプション、ファイアウォール、適用除外、権限を見る](../../portal/public/media/ledger.gif)

### 7.2 基盤の例外

基盤用のサブスクリプションには、払い出しの定義のような適用除外の仕組みを用意していません。
基盤が作るリソースは、強制しているポリシーに違反しないように作るからです。理由のある例外だけを、`policy` スタックが持ちます。範囲は、ハブのサブネットの経路表だけが接続用サブスクリプション全体で、ほかはリソースグループです。

| 適用除外 | 範囲 | 外すポリシー | 理由 |
|:--|:--|:--|:--|
| `hub-subnets-without-route-table` | 接続用サブスクリプション全体 | `Enforce-GR-Network0` の経路表の 1 本 | ハブのサブネットは Azure のサービスのためのもの。経路はサービスと基盤が決める。リージョンを足すと、ハブのサブネットは `policy` スタックより先にできるので、リソースグループごとではなく、サブスクリプション全体に先に置く |
| `log-storage-trusted-services` | 運用ログのリソースグループ | `Enforce-GR-Storage0` の `Deny-Storage-NetworkAclsBypass` | VNet フローログは「信頼済みの Azure サービス」の例外がないと書き込めない |
| `log-archive-trusted-services` | ログの書き出し先のリソースグループ | 同上 | ワークスペースの書き出しも同じ |

外すのは、その 1 本だけです。公開アクセスの無効化や共有キーの禁止など、ほかのガードレールはそのまま効きます。
`test_platform_subscriptions_carry_only_the_designed_exemptions` が、基盤用サブスクリプションの適用除外が、これと過不足なく一致することを確かめます。

## 8. MCSB の扱い

### 8.1 推奨事項のもと

Microsoft Cloud Security Benchmark（MCSB）は、Defender for Cloud の推奨事項とセキュアスコアのもとになる、Microsoft のイニシアティブです。
ALZ ライブラリが、最上位の管理グループに v1（`Deploy-ASC-Monitoring`）と v2（`Deploy-MCSB2-Monitoring`）を割り当てます。
そのままでは、ALZ の割り当てと同じ違反が、推奨事項と非準拠の 2 か所に出ます。この基盤では直しようのない推奨事項も出続けます。
そこで [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) が、基盤全体の適用除外を 3 種類置きます。

| 種類 | Azure での名前 | 決め方 | 手入れ |
|:--|:--|:--|:--|
| ALZ と重なるもの | `alz-overlap-v1`、`alz-overlap-v2` | 同じ管理グループのほかの割り当てに入っていて、`Disabled` にしていないポリシー。plan のときに計算する | いらない |
| 基盤の判断で除くもの | `<名前>-v1`、`<名前>-v2` | [config/policy.yaml](../../config/policy.yaml) の `benchmark_exemptions`（いま 14 個） | 定義を変える PR |
| 基盤管理者が足すもの | 同上 | [config/settings.yaml](../../config/settings.yaml) の `benchmark_exemptions`（いまは空） | ポータルの「基盤全体の適用除外」の申請 |

- 割り当ての全体ではなく、ポリシーを選んで除きます。全体を除くと推奨事項がすべて消えるので、事前条件で止めます。
- v1 と v2 の両方にあるポリシーは両方で、片方にしかないものはある方だけで除きます。
- 基盤の判断で除くものと、基盤管理者が足すものは、名前もポリシーも重ねられません（`alzkit validate`）。
- 直すべきことが残っているもの（ゲストのアカウント、所有者の数など）は、除かずに見せます。

基盤管理者は、ポータルの「管理」の「推奨事項を見る」で、すべてのサブスクリプションの推奨事項をまとめて見て、そこから「基盤全体で除外する」を申請します。
払い出しごとに外すときは、7.1 の `mcsb` を使います。

![推奨事項（基盤全体）から、基盤全体の適用除外を申請する](../../portal/public/media/recommendations.gif)

### 8.2 SecurityCenterBuiltIn を消す

Defender for Cloud は、上の管理グループに MCSB の割り当てがないサブスクリプションに、自分で MCSB を割り当てます（名前は `SecurityCenterBuiltIn`）。
残ると、同じ推奨事項を二重に評価し、基盤全体の適用除外も効きません。管理グループに割り当てがあれば、作り直されません。
そこで、3 か所で 1 回だけ消します。

| いつ | 対象 | コード | ID |
|:--|:--|:--|:--|
| 最初の種まき | 基盤用サブスクリプション | [src/alzkit/seed.py](../../src/alzkit/seed.py) の `remove_default_benchmark` | 人 |
| 基盤を削除してデプロイし直したとき | 基盤用サブスクリプション | [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) の `platform_default_benchmark_off` | governance |
| 払い出したとき | 払い出したサブスクリプション | [modules/subscription-settings/defender.tf](../../modules/subscription-settings/defender.tf) の `default_benchmark_off` | vending |

2 つ目が要るのは、削除の間は最上位の割り当てがなく、先に動く `management` と `connectivity` が Defender のプランを有効にした時点で、作られることがあるからです。

```hcl
resource "azapi_resource_action" "platform_default_benchmark_off" {
  for_each = var.hierarchy == "root" ? module.config.subscriptions : {}

  type        = "Microsoft.Authorization/policyAssignments@2026-07-01"
  resource_id = "/subscriptions/${each.value}/providers/Microsoft.Authorization/policyAssignments/SecurityCenterBuiltIn"
  method      = "DELETE"

  retry = local.retry

  depends_on = [azapi_resource.assignment]
}
```

（[modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) の 200〜210 行目）

`depends_on` で、最上位に MCSB を割り当てた後に消します。なければ Azure は 204 を返し、何も起きません。
プランを置く CI 用の ID（management、connectivity）には、割り当てを消す権限を与えません。
Defender for Cloud のプランと通知先そのものは、LRN-003 で扱います。

## 9. state のストレージを守るポリシー

Terraform の state を置くストレージアカウントを消すと、基盤を Terraform で管理できなくなります。
これを、削除ロックではなく、DenyAction のポリシーで守ることを [ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.md) で決めました。

削除ロックは、付けたリソースの下にあるものの削除もすべて止めます。
state のストレージの下には、スタックごとのコンテナーと、コンテナーへのロール割り当てがあり、スタックや ID を変えると消す必要があります。
ロックがあると、そのたびに人がロックを外す手順が要りました。ポリシーなら、アカウントそのものの削除だけを止められます。

```python
                "policyRule": {
                    "if": {
                        "allOf": [
                            {"field": "type", "equals": "Microsoft.Storage/storageAccounts"},
                            {"field": "name", "equals": "[parameters('storageAccountName')]"},
                        ]
                    },
                    "then": {
                        "effect": "denyAction",
                        "details": {
                            "actionNames": ["delete"],
                            "cascadeBehaviors": {"resourceGroup": "deny"},
                        },
                    },
                },
```

（[src/alzkit/seed.py](../../src/alzkit/seed.py) の 378〜392 行目）

| もの | 名前 | 置き場所 |
|:--|:--|:--|
| 定義 | `<root_id>-deny-storage-delete`（モードは Indexed） | 常設部分のサブスクリプション |
| 割り当て | `deny-state-storage-delete` | 常設部分のリソースグループ |
| 割り当て | `deny-portal-storage-delete` | ポータルのリソースグループ |

- 作るのは Terraform のスタックではなく、種まきです（名前は [src/alzkit/naming.py](../../src/alzkit/naming.py) の `state_protection_definition_id` など）。
- モードを Indexed にするのは、リソースグループごと消す操作も拒否するためです（`cascadeBehaviors`）。モードが All の定義は、リソースグループの削除を拒否しません。
- 受け入れたこと: サブスクリプションごとの削除は、ポリシーでは止まりません。常設部分をやめるときは、先に割り当てを消します（[OPS-001](../operations/OPS-001-initial-setup.md)）。

## 10. 変えるときの早見表

| やりたいこと | 書く場所 | 確かめ |
|:--|:--|:--|
| 管理グループを足す、動かす | `config/management-groups.yaml` | `uv run alzkit lib generate`、`uv run alzkit validate` |
| ライブラリの割り当てを外す | `config/policy.yaml` の `removed_assignments` | plan（事後条件） |
| 費用のかかる割り当てを切り替え項目に連動させる | `config/policy.yaml` の `gated_assignments` | plan |
| この基盤だけの割り当てを足す | `lib/policy_definitions/`、`lib/policy_assignments/`、`lib/archetype_definitions/*_custom*` | 検証用の階層での apply |
| 割り当てのパラメーターを変える | `modules/policy/settings.tf` | plan、実環境テスト |
| 修復用の ID に新しいロールを許す | `config/policy-roles.yaml` | plan の検査 |
| 払い出しの中だけ決まりを外す | 払い出しの定義の `exemptions`（申請） | plan |
| MCSB の推奨事項を基盤全体で外す | `config/policy.yaml`（設計）か `config/settings.yaml`（申請）の `benchmark_exemptions` | `uv run alzkit validate`、plan |
| ライブラリを上げる | `lib/alz_library_metadata.json`（`uv run alzkit versions update`） | plan、実環境テスト |

## 確かめよう

```quiz
? 管理グループの階層を、governance ではなく bootstrap の ID で作るのは、なぜですか。
- governance は、管理グループを読む権限しか持てないから
+ 管理グループを作った ID はその所有者になり、サブスクリプションを動かすには条件のない権限が要るので、governance の条件が意味を持たなくなるから
- bootstrap しか、検証用の階層を作れないから
> ADR-0021 のとおり、作った ID が所有者になるので、governance に作らせると、ロールの割り当てに付けた条件が効かなくなります。
> もともと最も慎重に扱う bootstrap に任せ、頻繁に動く governance の権限を狭く保ちました。
```

```quiz
? config/policy.yaml の removed_assignments に、ライブラリにない名前を書き誤りました。何が起きますか。
- 誤った名前は無視され、ほかは正しく外れる
- apply のときに Azure が断る
+ policy スタックの plan が、データソースの事後条件で失敗し、ライブラリにない名前が表示される
> modules/policy/main.tf の data "alz_architecture" の postcondition が、外す名前がライブラリにあるかを確かめます。
> 見逃すと、費用のかかる割り当てが切り替え項目と関係なく入るので、plan の時点で止めます。
```

```quiz
? policy スタックを、management と connectivity のスタックより後に置くのは、なぜですか。
- ポリシーの定義は、ログの保存先がないと作れないから
+ 削除は逆順なので、基盤のリソースの削除を拒否するポリシーが先に消え、特定のリソースを対象にしたロールも、対象ができてから割り当てられるから
- 検証用の階層より後に置く必要があるから
> ADR-0024 で決めました。ALZ の DenyAction-DeleteUAMIAMA は、監視エージェント用の ID の削除を拒否します。
> ポリシーが先にあると、削除のときに management の ID を消せません。
```

```quiz
? すべてのサブスクリプションで、ある MCSB の推奨事項を、承知のうえで受け入れることにしました。どう申請しますか。
- 払い出しの定義ごとに exemptions の mcsb を書く
- modules/policy/benchmark.tf に適用除外のリソースを足す
+ ポータルの推奨事項（基盤全体）から「基盤全体で除外する」を申請し、config/settings.yaml の benchmark_exemptions に入れる
> 基盤管理者が足す基盤全体の除外は、config/settings.yaml の benchmark_exemptions です。policy スタックが v1 と v2 にまとめて作ります。
> 払い出しの定義の mcsb は、その払い出しの中だけに効きます。
```

```quiz
? state のストレージを、削除ロックではなく DenyAction のポリシーで守るのは、なぜですか。
+ ロックは下にあるコンテナーやロール割り当ての削除も止め、パイプラインだけで変更を終えられなくなるから
- ポリシーなら、サブスクリプションごとの削除も止められるから
- ロックは Terraform で作れないから
> ADR-0022 のとおり、ロックがあると、スタックや ID を減らす apply が ScopeLocked で失敗しました。
> DenyAction はアカウントの削除だけを止めます。サブスクリプションごとの削除はポリシーでは止まりません（ロックなら止められました）が、取り消せるのは所有者だけで猶予もあるので、受け入れています。
```

## まとめ

- 階層は `config/management-groups.yaml` に書き、最上位は種まき、その下は bootstrap の ID が `modules/management-groups` で作ります。
- ポリシーは、固定した版の ALZ と AMBA のライブラリに `lib/` を重ね、`alz` のデータソースで計算し、`azapi` で置きます。外すのは `config/policy.yaml`、値は `settings.tf` です。
- サービス別のガードレールは、`free` でも強制します。通したいものは適用除外で通します。ポリシーは基盤のリソースの後に置きます。
- 修復は `alzkit policy remediate` が、apply の後と毎日行います。サブスクリプションそのものの設定は、修復ではなく Terraform が置きます。
- 変更は、検証用の階層を通ってから本番に入ります。検証用では、定義と割り当てが受け付けられることだけを確かめます。
- 適用除外の入口は 3 つ。MCSB は重なりを自動で除き、`SecurityCenterBuiltIn` は 3 か所で消します。state のストレージは DenyAction のポリシーで守ります。

次は [LRN-003（ログとセキュリティ）](LRN-003-logs-and-security.md) で、ポリシーに任せずに Terraform が置く設定と、ログの集め方を見ます。

## もっと詳しく

- [DES-003 詳細設計書（ガバナンス）](../design/DES-003-governance.md): 階層、割り当て、修復、適用除外、MCSB の設計の全体
- [ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md): 階層を bootstrap の ID で作る理由と、実環境で確かめた権限
- [ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md): ポリシーを基盤のリソースの後に置く理由
- [ADR-0027](../adr/ADR-0027-canary-first.md): 検証用の階層を先に通すパイプラインの 2 段
- [ADR-0030](../adr/ADR-0030-service-guardrails.md): サービス別のガードレールを `free` でも強制する判断
- [ADR-0016](../adr/ADR-0016-defender-for-cloud.md): MCSB と `SecurityCenterBuiltIn`、推奨事項の適用除外
- [ADR-0033](../adr/ADR-0033-users-own-their-subscription.md): 利用者が所有者でも、基盤の適用除外を作れない理由
- [ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.md): state のストレージを DenyAction で守る判断
- [GUIDE-002](../guide/GUIDE-002-guardrails.md): 利用者向けの、ガードレールと適用除外の申請の説明
- [OPS-003](../operations/OPS-003-operations.md): 修復と毎日の実行を含む、ふだんの運用
