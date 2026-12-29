---
id: DES-003
title: 詳細設計書（管理グループとポリシー）
status: approved
updated: 2026-12-29
---

# 詳細設計書（管理グループとポリシー）

管理グループの階層、基盤用サブスクリプションの配置、ポリシーの設計。全体の方式は
[DES-001](DES-001-architecture.md)、ID と権限は [DES-002](DES-002-control-plane.md) にある。

## 1. 構成

```mermaid
flowchart TB
  ROOT[テナントルート]
  ROOT --> ALZ[alz<br>Azure Landing Zones]
  ROOT --> CAN[alz-canary<br>検証用。同じ構成、サブスクリプションなし]
  ROOT -.階層の外.-> CP[常設部分のサブスクリプション]
  ALZ --> PLAT[alz-platform]
  ALZ --> LZ[alz-landingzones]
  ALZ --> SB[alz-sandbox]
  ALZ --> DEC[alz-decommissioned]
  PLAT --> MGMT[alz-management]
  PLAT --> CONN[alz-connectivity]
  PLAT --> IDEN[alz-identity]
  PLAT --> SEC[alz-security]
  LZ --> CORP[alz-corp]
  LZ --> ONL[alz-online]
  MGMT --- S1[(management)]
  CONN --- S2[(connectivity)]
  IDEN --- S3[(identity)]
  SEC --- S4[(security)]
```

| スタック | 内容 | apply 用の ID |
|:--|:--|:--|
| `management-groups-canary` | 検証用の階層（最上位より下の管理グループ） | bootstrap |
| `policy-canary` | 検証用の階層へのポリシーの適用 | governance |
| `management-groups` | 本番の階層（最上位より下の管理グループ）と、基盤用サブスクリプションの配置 | bootstrap |
| `policy` | 本番の階層へのポリシーの適用。修復用の ID への、基盤のリソースを対象にしたロール割り当て | governance |

検証用の 2 つを先にデプロイし、実環境テストに合格してから、本番のスタックへ進む（4 章）。
本番のポリシーのスタックは、ポリシーが参照する基盤のリソースを作るスタック（`management` など）の後にデプロイし、
先に削除する（[ADR-0024](../adr/ADR-0024-policy-after-platform-resources.md)）。

最上位の 2 つ（`alz`、`alz-canary`）は種まきが作り、基盤を削除しても残す。その下が基盤になる。
階層を bootstrap の ID で作る理由は [ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md) にある。

## 2. 管理グループ

階層は `config/management-groups.yaml` に 1 回だけ書く。本番と検証用は、同じ定義から作る。

| 決まり | 内容 |
|:--|:--|
| ID | `<最上位の ID>-<名前>`。例: `alz-corp`、`alz-canary-corp` |
| 表示名 | 検証用の階層は、末尾に ` (canary)` を付ける |
| 深さ | 最上位の下に 2 段まで。Terraform は、深さごとにリソースを分けて順に作る |
| 親 | 親を先に書く。`uv run alzkit validate` が確かめる |
| ポリシーのまとまり | `archetypes` に書く。ALZ ライブラリのものと、`lib/archetype_definitions/` のもの |
| サブスクリプション | `subscriptions` に、そこへ置く基盤用サブスクリプションを書く。どれも、ちょうど 1 か所に置く |

- ALZ の現行アーキテクチャのうち、`local`（主権クラウド向けの拡張）は作らない。
- AI ワークロード専用の管理グループは作らない（[ADR-0012](../adr/ADR-0012-ai-workloads.md)）。
- 検証用の階層には、サブスクリプションを置かない。階層の変更と、ポリシーの定義・割り当てが Azure に
  受け付けられることを、本番より先に確かめるために使う。
- 階層の中身は `modules/management-groups` にあり、`management-groups-canary` と `management-groups` は、
  対象の階層を渡すだけの薄いスタック。

### サブスクリプションの配置

| 時点 | 基盤用サブスクリプションの場所 |
|:--|:--|
| 種まきの後、基盤をデプロイする前 | `alz` の直下 |
| 基盤のデプロイ後 | `config/management-groups.yaml` に書いた管理グループ |
| 基盤の削除後 | `alz` の直下（配置を外すと、既定の配置先に戻る） |

どの時点でも、階層の外（テナントルートの直下）には出ない。常設部分のサブスクリプションは、
逆に、どの時点でも階層の外に置く。基盤のポリシーと、基盤を作る ID の権限が、常設部分に及ばないようにするため。

### 一時的な失敗への対処

管理グループは、作った直後や消した直後に、ほかの操作から見えないことがある。次の失敗は再試行する。

| 失敗 | 起きる場面 |
|:--|:--|
| 親の管理グループが見つからない | 親を作った直後に子を作る |
| 子が残っている | 子を消した直後に親を消す |
| 権限がない | 作った直後の管理グループに、権限がまだ伝わっていない |
| 所有者の割り当てに失敗 | 消した直後に、同じ名前で作り直す |

## 3. ポリシー

### 3.1 何をどこに割り当てるか

```mermaid
flowchart LR
  Y[config/management-groups.yaml] -->|alzkit lib generate| A[lib/architecture_definitions/]
  L[ALZ ライブラリ<br>版を固定] --> P[alz プロバイダーの<br>データソース]
  A --> P
  C[lib/ の独自の定義] --> P
  S[config/platform.yaml<br>config/settings.yaml<br>config/policy.yaml] --> M[modules/policy]
  P --> M
  M -->|azapi| AZ[定義、イニシアティブ、<br>割り当て、ロール割り当て]
```

- ALZ ライブラリと AMBA（Azure Monitor Baseline Alerts）のライブラリは、`lib/alz_library_metadata.json` で版を固定して参照する。
  AMBA のアーキタイプ（`amba_*`）は、ALZ のものと同じ管理グループに付ける（[ADR-0044](../adr/ADR-0044-amba.md)）。
- どの管理グループにどのまとまり（アーキタイプ）を適用するかは、`lib/architecture_definitions/` に置く。
  `config/management-groups.yaml` から生成するので、手で編集しない。古くなっていれば検証が失敗する。
- `alz` プロバイダーは、ライブラリを読んで計算するためだけに使う（データソース）。
  Azure への適用は `azapi` で行う（[ADR-0002](../adr/ADR-0002-azapi-only.md)）。
- 中身は `modules/policy` にあり、`policy-canary` と `policy` は、対象の階層を渡すだけの薄いスタック。
  同じものが、先に検証用の階層へ適用される。

### 3.2 この基盤だけの割り当て

| アーキタイプ | 管理グループ | 割り当て | 目的 |
|:--|:--|:--|:--|
| `platform_custom` | `platform` | `Audit-Tag-DeployedBy`、`Audit-Tag-DeployedBy-Rg` | 基盤のサブスクリプションで、共通タグ `deployed_by` のないリソースとリソースグループを検出する。Terraform で管理していないものを見つける。リソースの検出は独自の定義で、作り手の分かるタグ（AMBA のアラートのルールに付く `_deployed_by_amba`）があるものを除く（[ADR-0044](../adr/ADR-0044-amba.md)） |
| `root_custom` | 最上位 | `Deploy-Diag-LogsAudit` | リソースの診断ログのうち、監査の種類だけをログの保存先へ送る（3.4） |
| `landing_zones_custom` | `landingzones` | `Deny-VNet-Without-Ipam` | 利用者の VNet に、基盤の IPAM プール以外からアドレスを取らせない（[DES-005](DES-005-network.md) 2 章） |
| `landing_zones_custom` | `landingzones` | `Deny-AI-Unapproved-Model` | 利用者のサブスクリプションの Foundry に、基盤の設定（`ai_models`）で認めた発行元とモデルだけを置かせる（3.10） |
| `landing_zones_custom` | `landingzones` | `Deny-Spoke-Dns-Zones` | 利用者のサブスクリプションに、サービスが作るもの以外の Private DNS ゾーンを置かせない（[DES-005](DES-005-network.md) 6.1） |
| （ライブラリの外） | `landingzones` | `Deploy-Hub-Dns-Link-<短縮名>` | 利用者のサブスクリプションの Private DNS ゾーンを、そのリージョンのハブの VNet にリンクする。ハブごとに 1 つ（[DES-005](DES-005-network.md) 6.1） |

- リソースグループの検出の定義は、ALZ ライブラリのもの（`Audit-Tags-Mandatory-Rg`）を使う。リソースの検出の定義
  （`Audit-Tag-DeployedBy`）は、ALZ の `Audit-Tags-Mandatory` に、作り手の分かるタグの除外を足したもの。
  利用者のサブスクリプションには割り当てない（利用者のリソースは、この基盤の Terraform の管理の外にある）。
- `Audit-Tag-DeployedBy`、`Deny-VNet-Without-Ipam`、`Deny-Spoke-Private-DNS-Zones`、`Deploy-Private-DNS-Zone-Hub-Link` の定義は、この基盤だけのもの
  （`lib/policy_definitions/`）。ALZ ライブラリの定義と同じく、最上位の管理グループに置く（`root_custom`）。
- `Deploy-Hub-Dns-Link-<短縮名>` は、ハブの数（リージョンの設定）で増えるので、ライブラリの割り当てにせず、
  `modules/policy/hub-links.tf` が作る。修復用の ID には、Private DNS ゾーンの共同作成者（`landingzones`）と、
  ネットワークの共同作成者（ハブの VNet。リンク先にするため）を与える。後者は、検証用の階層では与えない（修復が動かない）。
- VNet を DDoS 保護プランに関連付ける割り当て（`Enable-DDoS-VNET` と、`Enforce-GR-Network0` の中の Modify）は、
  プランがあるとき（`ddos_protection: network`）だけ有効にする。修復用の ID は、VNet に書くロール（ライブラリが出す）のほかに、
  プランに参加する権限（`Microsoft.Network/ddosProtectionPlans/join/action`）が要る。ライブラリはプランへのロールを出さないので、
  `modules/policy` が、ネットワークの共同作成者を、プランだけを範囲にして与える。検証用の階層では与えない。
  与える前は、払い出した VNet の修復が、参加の権限がないと断られた（`production`、2026-12-20）。
  VNet の本体は IPAM のプールを指しているので、修復で書き戻す（PUT）には、プールへの関連付けの権限も要る
  （与えた後も、関連付けの権限がないと断られた。同じ日）。IPAM Pool User を、ネットワークの管理（AVNM）を範囲にして与える
  （`config/policy-roles.yaml` に足した）。
  VNet を作る ID（払い出し）も、プランへの参加の権限が要る（[DES-006](DES-006-vending.md) の 10 章）。
- 仮想マシンの監視と変更履歴を配る割り当て（`vm_insights` と `change_tracking`）の修復用の ID は、基盤の監視エージェントの ID を
  仮想マシンに付ける権限（`Microsoft.ManagedIdentity/userAssignedIdentities/assign/action`）と、仮想マシンを変更履歴の
  データ収集ルールに関連付ける権限が要る。ライブラリは VM Insights のルールへのロールしか出さないので、`modules/policy` が、
  マネージド ID オペレーターを監視エージェントの ID だけに、監視の共同作成者を変更履歴のルールだけに与える。
  検証用の階層では与えない。与える前は、払い出しの仮想マシンの修復が、権限がないと断られた（`production`、2026-12-20）。
- プライベートエンドポイントの名前を登録する割り当て（`Deploy-Private-DNS-Zones`）の修復用の ID は、登録先のゾーンに参加する権限
  （`Microsoft.Network/privateDnsZones/join/action`）が要る。ライブラリは、70 個のゾーンのうち 38 個の分しかロールを出さないので、
  `modules/policy` が、Private DNS ゾーンの共同作成者を、ゾーンの置き場所（リソースグループ）を範囲にして与える。検証用の階層では与えない。
  与える前は、Cosmos DB と AI Search の登録が、権限がないと断られた（`production`、2026-12-27）。
- 修復用の ID が、割り当ての値で指す基盤のリソースの、どれにもロールを持つことは、plan の検査が確かめる。
  ライブラリの更新で、ロールの足りない割り当てが増えても、修復が動く前に分かる。
- 独自の定義のルールは、Azure に置くまで、書き方の誤りが分からない。検証用の階層へ先に置くことで、
  本番に進む前に見つける。よくある誤り（`count` の中で、別の配列を数える）は、単体テストでも見つける。

`Deny-VNet-Without-Ipam` が拒否するものと、確かめ方。

| VNet のアドレス空間の書き方 | 結果 | 毎回のパイプライン（読み取りの権限） | `--preflight`（デプロイできる権限） |
|:--|:--|:--|:--|
| 基盤のプールから取る | 作れる | 確かめる | 確かめる |
| プールから取った VNet を、読んだ内容のまま更新する | 作れる | 確かめる | 確かめる |
| プールから取ったアドレスに、手で書いたアドレスを足す | 拒否 | 確かめる | 確かめる |
| 手で書いたアドレスだけ | 拒否 | 確かめられない | 確かめる |
| 基盤のものではないプールから取る | 拒否 | 確かめられない | 確かめる |
| 作るときに、プールと、手で書いたアドレスの両方を書く | 拒否 | 確かめられない | 確かめる |

- 毎回のパイプラインは、Azure への問い合わせ（checkPolicyRestrictions）で確かめる。この問い合わせは、渡した内容だけで
  拒否が決まる場合しか答えない。書いていない項目が決め手になる場合は、答えない。
- すべての書き方は、デプロイの事前検証（validate）で確かめる。実際のデプロイと同じ判定を受け、何も作らない。
  デプロイできる権限が要るので、パイプライン（読み取りだけの ID）では実行しない。ルールを変えたときに、
  基盤管理者が実行する。

  ```bash
  uv run pytest tests/spec/test_landing_zones.py --live --preflight -k denied_at_deployment
  ```
診断ログの定義は、Azure の組み込みのイニシアティブ（監査の種類だけを送るもの）を使う。

### 3.3 基盤の値の渡し方

ALZ の割り当ては、ログの保存先などを仮の値で持っている。`modules/policy/settings.tf` で、この基盤の値を渡す。
参照先のリソースの ID は命名規則から組み立てる。ほかのスタックの state は読まない。

| 値 | 渡す内容 |
|:--|:--|
| ログの保存先 | `law-<root_id>-<リージョン>`（`management` スタックが作る） |
| 監視エージェントの ID、データ収集ルール | `id-<root_id>-ama-<リージョン>`、`dcr-<root_id>-<用途>-<リージョン>` |
| Private DNS ゾーンの置き場所 | 接続用サブスクリプションの `rg-<root_id>-dns-<リージョン>`。ゾーンごとの ID は渡さない（ポリシーが置き場所から組み立てる） |
| DDoS 保護プラン | プランがあるとき（`ddos_protection: network`）だけ渡す。ないときは、VNet を関連付けるポリシーを無効にする |

仮の値が残っていないことは、plan の検査と実環境テストの両方で確かめる。

### 3.4 費用のかかる割り当ての出し分け

対象のリソースに対して費用のかかる機能を自動で有効にする割り当ては、切り替え項目が有効なときだけ割り当てる。
対応は `config/policy.yaml` の `gated_assignments` に書く。

| 切り替え項目 | 割り当て | `free` | `production` |
|:--|:--|:--|:--|
| `ddos_protection`（`network` のとき） | `Enable-DDoS-VNET` | 割り当てない | 割り当てる |
| `vm_insights` | `Deploy-VM-Monitoring`、`Deploy-VMSS-Monitoring`、`Deploy-vmHybr-Monitoring` | 割り当てない | 割り当てる |
| `change_tracking` | `Deploy-VM-ChangeTrack`、`Deploy-VMSS-ChangeTrack`、`Deploy-vmArc-ChangeTrack` | 割り当てない | 割り当てる |
| `vm_backup`（いまは有効にできない） | `Deploy-VM-Backup` | 割り当てない | 割り当てない |
| `amba` | AMBA のアラートを作る割り当て（`Deploy-AMBA-*` のうち、通知とサービス正常性を除く 13 個） | 割り当てない | 割り当てる |
| `resource_logs_all` | `Deploy-Diag-LogsCat`（すべての種類の診断ログを送る） | 割り当てない | 割り当てる |
| `resource_logs_all`（無効のとき） | `Deploy-Diag-LogsAudit`（監査の種類だけを送る） | 割り当てる | 割り当てない |

診断ログは取り込んだ量に応じて費用がかかる。`free` は監査の種類だけを集める。

`vm_backup` は、いまは有効にできない。設定の検証が断り、ポータルでは選べない（`schemas/toggles.schema.json` の `x-unavailable`）。
`Deploy-VM-Backup` が作る保管庫（Recovery Services コンテナー）は、公開ネットワークからのアクセスを許し、カスタマー マネージド キーを
使わないので、`Deny-Public-Endpoints`（`AsrVaultDenyPublicIP`）と `Enforce-Encrypt-CMK0`（`Deny-Backup-Cmk`）が断る。
修復は毎回失敗する（`production`、2026-12-20）。ポリシーのパラメーターでは、作る保管庫の設定を変えられない。
バックアップが要る仮想マシンには、利用者が、ガードレールに合う保管庫を作って設定する。

切り替え項目を無効にすると割り当ては外れるが、ポリシーがすでに作ったものは残る。残るものの扱いは次のとおり。

| 切り替え項目 | 無効にしたとき |
|:--|:--|
| `vm_insights`、`change_tracking` | ポリシーが仮想マシンに作った、基盤のデータ収集ルールへの関連付けを、`management` スタックの apply のジョブが毎回探して消す（`uv run alzkit vm-monitoring cleanup`。消すものは plan のジョブが表示し、あれば差分がなくても apply のジョブが動く）。関連付けがある間は、ログが集まり続ける。ポリシーが入れた拡張機能（Azure Monitor エージェントなど）は残す。関連付けがなければ何も集めず、利用者が自分のデータ収集ルールで使っていることがある |
| `vm_backup` | ポリシーが作った Recovery Services コンテナー（`RSVault-<リージョン>-<GUID>`）とバックアップは消さない。消すとバックアップのデータが戻らない。残っている間は、ポータルのお知らせ（そのサブスクリプションの責任者に届き、基盤管理者はすべてを見る）に出す。要らなければ、Azure ポータルで、バックアップを止めてから消す |
| `amba` | AMBA のルールを、`management` スタックの apply のジョブが探して消す（[ADR-0044](../adr/ADR-0044-amba.md)） |

ALZ のライブラリにあるが、この基盤では割り当てないものは、`config/policy.yaml` の `removed_assignments` に書く。
プロファイルに関係なく、割り当てない。

| 割り当て | 割り当てない理由 |
|:--|:--|
| `Deploy-MDFC-Config-H224` | Defender for Cloud のプラン、通知先、ログの保存先への書き出しを、サブスクリプションに自動で設定する |
| `Deploy-MDEndpoints`、`Deploy-MDEndpointsAMA`、`Deploy-MDFC-DefSQL-AMA`、`Deploy-MDFC-OssDb`、`Deploy-MDFC-SqlAtp`、`Deploy-SQL-Threat` | Defender for Cloud の保護やエージェントを、リソースに自動で設定する。プランを有効にしていないサブスクリプションにも掛かる |
| `Deploy-AzActivity-Log`、`Deploy-SvcHealth-BuiltIn` | アクティビティログの送信と、サービス正常性の通知を、サブスクリプションに自動で設定する。どちらも Terraform が置く（[ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md)） |
| `Deploy-AMBA-Notification` | AMBA のアラートの通知先を、基盤全体で 1 つの宛先で作る。通知先は Terraform が、サブスクリプションごとに置く（[DES-004](DES-004-management.md) の 6 章） |
| `Deploy-AMBA-Res-SvcHlth` | サービス正常性のアラートを作る。Terraform が置くサービス正常性の通知と重なる |

Defender for Cloud のプランと通知先は、Terraform が設定する。どのサブスクリプションで何を有効にするかは、
設定（プロファイルの `defender_plans` と、払い出しの定義）で決め、plan に出す
（[ADR-0016](../adr/ADR-0016-defender-for-cloud.md)）。
無料の基本機能（セキュアスコア、推奨事項）は、ポリシーの割り当て（`Deploy-MCSB2-Monitoring`）で評価する。
ALZ の割り当てと重なるものと、この基盤では意味のないものは、基盤全体で適用除外にする（3.9 節）。

### 3.5 修復用の ID とロール

修復（DeployIfNotExists、Modify）をするポリシーの割り当ては、マネージド ID を持つ。
ポリシーが「修復に要る」と宣言しているロールを、その ID に割り当てる。

| ロールの対象 | 割り当てるスタック | 条件 |
|:--|:--|:--|
| 管理グループ | `policy-canary`、`policy` | |
| 特定のリソース（ログの保存先） | `policy` | 対象を作るスタックが、ポリシーより上にある |
| 特定のリソース（Private DNS ゾーン） | `policy` | 同上 |

- 対象が特定のリソースのロールは、本番の階層でだけ割り当てる。検証用の階層にはサブスクリプションがなく、
  修復が動かない。検証用の階層の ID に、本番のリソースへの権限を持たせない。
- どのリソースグループが「先にできている」かは、`modules/policy/settings.tf` の `resource_groups_ready` に書く。

- 割り当てられるロールは `config/policy-roles.yaml` にあるものだけ。governance の ID は、それ以外を割り当てられない。
  ライブラリの更新で新しいロールが要るようになったら、plan の検査が失敗する。必要性を確かめて一覧に足す。
- 割り当て先の種類（`principalType`）を必ず書く。書かないと Azure が拒否する（governance の条件のため）。
- ALZ の独自のロール定義（Application Owners、Network Management など）は作らない。払い出しを使う人には、
  組み込みの所有者、共同作成者、閲覧者を付け（[DES-006](DES-006-vending.md) の 5 章）、払い出しのネットワークの
  操作には、bootstrap が作る専用のロールを使う（同じく 10 章）。governance はロール定義を作れない。

### 3.6 ガードレールの強制

ALZ のライブラリの割り当て 80 個のうち、28 個は、違反を拒否せずに記録だけする設定（DoNotEnforce）になっている。
サービス別のガードレール（`Enforce-GR-*` の 26 個、`Enforce-Encrypt-CMK0`、`Enforce-Subnet-Private`）で、
`platform` と `landingzones` に割り当てる。中身は、拒否が約 140 本、自動修復が約 60 本。
残りの 52 個は、ライブラリの既定で効いている。

この 28 個も、どちらのプロファイルでも強制する（[ADR-0030](../adr/ADR-0030-service-guardrails.md)）。
ポリシーそのものには費用がかからないので、`free` と `production` で同じにする（NFR-CST-07）。

| | `free` | `production` |
|:--|:--|:--|
| サービス別のガードレール（28 個） | 拒否する。通したいものは、適用除外を申請する | 同じ |
| 基本の拒否（管理ポートの公開、NSG のないサブネット、IP 転送、暗号化なしの通信、クラシック リソース、Key Vault の基本など） | 拒否する | 同じ |

- 切り替え項目 `guardrails_enforced` を `false` にすると、ライブラリの既定（記録だけ）のままになる。
  すでにリソースのある環境に入れるときに、記録だけから始めるための項目で、`free` と `production` はどちらも `true`。
- 強制すると、利用者は、ストレージや仮想マシンのディスクに顧客管理の鍵、PaaS にプライベート エンドポイント、
  App Service に上位の SKU を使うことになる。費用が増えるのは利用者のリソースの側で、基盤の費用は変わらない。
- 違反したときに利用者が読むメッセージは、ライブラリの文を使う。ライブラリの文は、言い回しを入れる場所に
  印（`{enforcementMode}`）を持っているので、割り当てるときに、強制するものは `must`、記録だけのものは `should` に置き換える。
  印が残っていないことは、plan の検査と、実環境テストで確かめる。
- ネットワークのガードレールのうち、基盤の部品がないと満たせないものは、部品があるときだけ有効にする。
  「VNet を DDoS 保護プランに関連付ける」は、プランがあるとき。
  「サブネットに経路表を付ける」は、いつも拒否にする。払い出しは、ファイアウォールがなくても経路表を作って
  サブネットに付けるので、`free` でも満たせる。利用者が自分でサブネットを足すときも、`free` と `production` で同じ手順になる。
- ストレージのガードレールにある、クラシックの Defender for Storage をストレージごとに有効にするポリシー
  （`Dine-Storage-Threat-Protection`。Azure では非推奨）は、止める。Defender for Cloud のプランは、
  基盤が Terraform でサブスクリプションごとに決める（[ADR-0041](../adr/ADR-0041-flow-logs.md)）。
- 基盤が作るリソースと、払い出しで作る VNet、サブネット、NSG は、28 個のどれにも違反していない。
  実環境テストが、毎回確かめる（違反していると、次に更新するときに拒否される）。
- ファイアウォールと DDoS 保護プランがある構成での強制も、2026-12-20 に実環境で確かめた。払い出しのサブネットは、
  はじめから基盤の経路表に付くので、経路表を求める拒否に掛からない。ハブのサブネットは、適用除外で外す
  （`modules/policy/hub-exemptions.tf`）。サンプルアプリ（仮想マシン、ストレージとプライベート エンドポイント）も、
  強制のまま利用者の権限で作れた（[OPS-005](../operations/OPS-005-end-to-end-check.md)）。

### 3.7 修復

自動修復型のポリシー（DeployIfNotExists、Modify）が自分で直すのは、割り当てた後に作られたか、変更されたリソースだけ。
割り当てより前からあるもの（サブスクリプションそのものを含む）は、修復タスクを作って直す。

`policy` スタックの apply の直後に、同じジョブで `alzkit policy remediate` を実行する。
毎日の定期実行でも、差分がなくても実行する（[OPS-003](../operations/OPS-003-operations.md)）。
払い出したサブスクリプションも本番の階層（`corp`、`online`）の下にあるので、毎日の修復の対象になる。
払い出しの直後には実行しない。払い出しのスタックが作るリソースは、割り当ての後に作られるので、作ったときに
自動修復が効く。管理グループの割り当てが新しいサブスクリプションに届く前（移してから最大 30 分ほど）に
作られたものは、次の日の修復で直る。

1. 本番の階層の下にあるサブスクリプションで、ポリシーの評価をやり直す
2. 自動修復型のポリシーに非準拠のリソースを、サブスクリプションと割り当てごとに数える。
   数えるのは、1 の評価が書いた記録だけ
3. その組ごとに修復タスクを作り、終わるまで待つ。同じサブスクリプションで同じ定義を直す組は、同時に動かさず、
   順に直す（VNet を DDoS 保護プランに関連付ける定義を、2 つの割り当てが使っている。同じ VNet を 2 本のタスクが
   同時に書くと、後から届いた方が断られる）。直せなかったリソースがあるタスクは、ほかがすべて終わってから、
   1 本ずつ、もう一度だけ直す（修復タスクは、一部のリソースで失敗しても「成功」で終わるので、状態だけでなく、
   直せなかった数も見る）。それでも直らなければ、基盤用サブスクリプションのものはジョブを失敗にし、払い出したものは
   警告にして先へ進む。ほかのポリシーが断る、ロックがあるなど、利用者のリソースの作り方が理由で直せないことがあり、それで
   会社全体の基盤の実行を止めないため。非準拠のままのものは、ポータルのポリシーの画面に出る。
   ただし AMBA の割り当ては、AMBA の置き場所（`rg-<root_id>-amba-<リージョン>`）がまだないサブスクリプションでは、
   修復せずに次の実行に回す（[ADR-0044](../adr/ADR-0044-amba.md)）

2 で古い記録を数えないのは、割り当てを外したり、効果を無効に変えたりしても、前の「非準拠」の記録が
1 日ほど残るため。その記録に修復タスクを作ると、失敗する。評価をやり直すと、いまも評価されている
ものの記録は、すべて新しい時刻で書き直される（実環境で確認した）。

- 評価と修復に要るリソースプロバイダー（`Microsoft.PolicyInsights`）は、`policy` スタックが
  基盤用サブスクリプションのすべてに登録する（[ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.md)）。
- 手元からも同じコマンドで実行できる（`uv run alzkit policy remediate`）。
- 修復が作るものは、Terraform の state に入らない。基盤を削除しても残る。
  そこで、サブスクリプションそのものに置く設定（アクティビティログの送信、サービス正常性の通知、
  Defender for Cloud）は、修復に任せず、Terraform が置く
  （[ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md)）。
  修復が作るのは、利用者のリソースに付く設定（診断設定、Private DNS ゾーンへの登録など）だけになる。

### 3.8 適用除外

強制しているポリシーを、払い出したサブスクリプションの一部で外す手段。払い出しの定義（`exemptions`）に書き、
払い出しのスタックが作る。書き方は [DES-006](DES-006-vending.md) の 2 章、利用者向けの説明は
[GUIDE-002](../guide/GUIDE-002-guardrails.md)。プロファイルによる違いはない。

| 項目 | 内容 |
|:--|:--|
| 申請 | 定義を変える PR。基盤管理者が承認してマージすると、払い出しのパイプラインが、その 1 件だけ適用する |
| 期限 | 任意。書くと、期限の日の終わり（協定世界時）まで効く。書かなければ、定義から外すまで効く |
| 期限が近づいたとき | 期限を書いたものは、30 日前から、毎日の実行が Issue（ラベル `exemptions`）で知らせる。払い出しの責任者（`owner`）には、ポータルの定期通知（お知らせと、設定でオンならメール）でも知らせる（[DES-007](DES-007-portal.md) の 9.4） |
| 期限を過ぎたとき | 効かなくなり、次の実行で、適用除外そのものも消える。定義の項目は、延ばすか消すまで Issue に出続ける |
| 範囲 | サブスクリプションの全体、リソースグループ、リソース 1 つ |
| 対象 | 割り当ての全体か、その中の一部のポリシー（参照 ID で指定する）。割り当てにない参照 ID を書くと、plan が失敗する |
| 区分 | `waiver`（承知のうえで受け入れる）、`mitigated`（別の方法で満たしている） |
| 対象にできる割り当て | 払い出し先の管理グループと、その上の管理グループのもの。ない割り当てを書くと、plan が失敗する |

- 作れるのは、払い出し用の ID（vending）だけ。管理グループの割り当てを適用除外の対象に指定するには、
  その割り当てに対する権限（`Microsoft.Authorization/policyAssignments/exempt/action`）が要る。
  vending には、この操作と、割り当てとイニシアティブの読み取りだけを持つロール（`alz-policy-exemption`）を、最上位の管理グループで与える。
  割り当てや定義そのものは変えられない。適用除外を置けるのは、vending が所有者である、払い出したサブスクリプションの中だけ。
- 利用者（サブスクリプションの所有者）は、基盤のポリシーの適用除外を、自分では作れない
  （[ADR-0033](../adr/ADR-0033-users-own-their-subscription.md)）。実環境テストは、払い出しごとに、
  使う人が、管理グループに閲覧者のほかのロールを持たないことを確かめる。
- 定義を通さずに作った適用除外があると、実環境テストが失敗する
  （基盤のポリシーの適用除外が、定義にあって効いているもの〔期限内か、期限なし〕と、AI の入口を作るときに基盤が足す
  `ai-gateway-standard-v2` に、過不足なく一致すること）。
  利用者が、自分のサブスクリプションに置いた割り当てに作る適用除外は、利用者のもので、数えない。
- 廃止した払い出し（`decommissioned`）には作らない。廃止用の管理グループには、元の割り当てが掛からない。
- 基盤用のサブスクリプションには、払い出しの定義のような適用除外の仕組みを用意していない。基盤が作るリソースは、
  強制しているポリシーに違反していない（実環境テストが毎回確かめる）。理由のある例外だけを、`policy` スタックが
  リソースグループの範囲で持つ。ハブのサブネットの経路表だけは、接続用サブスクリプション全体に置く（下の表）。

| 適用除外 | 範囲 | 外すポリシー | 理由 |
|:--|:--|:--|:--|
| `hub-subnets-without-route-table` | 接続用サブスクリプション全体 | `Enforce-GR-Network0` の `Deny-Subnet-Without-Udr` | ハブのサブネットは Azure のサービスのためのもので、経路はサービスと基盤が決める（[DES-005](DES-005-network.md)）。リージョンを足すと、`connectivity` スタックが、`policy` スタックより先にハブのサブネットを作る。リソースグループの範囲では、その時点で適用除外がまだなく、拒否される。このサブスクリプションにサブネットを作れるのは、`connectivity` スタックと基盤管理者だけ |
| `log-storage-trusted-services` | 運用ログのリソースグループ | `Enforce-GR-Storage0` の `Deny-Storage-NetworkAclsBypass` | VNet フローログは、信頼済みの Azure サービスの例外がないと書き込めない。公開アクセスは無効、共有キーは禁止のまま（[ADR-0041](../adr/ADR-0041-flow-logs.md)） |
| `log-archive-trusted-services` | ログの書き出し先のリソースグループ | `Enforce-GR-Storage0` の `Deny-Storage-NetworkAclsBypass` | ワークスペースの書き出しは、信頼済みの Azure サービスの例外がないと書き込めない（[ADR-0042](../adr/ADR-0042-log-archive.md)） |

実環境で確かめたこと（2026-12-18）。

| 確かめたこと | 結果 |
|:--|:--|
| サブスクリプションの所有者だけを持つ ID が、管理グループの割り当ての適用除外を作る | 断られる（`LinkedAuthorizationFailed`） |
| 顧客管理の鍵のないディスクの作成（デプロイの事前検証）。適用除外の前、作った直後、消した直後 | 拒否、通過、拒否。すぐに効き、すぐに戻る |
| ない割り当て、ない参照 ID、このサブスクリプションに掛からない割り当てを対象にする | Azure が断る（作られない） |
| ない割り当て、割り当てにない参照 ID を定義に書いて、plan する | plan が失敗する。参照 ID のときは、書ける名前の一覧が出る。マージの前に分かる |
| 作ったあとに、もう一度 plan する | 差分がない |

### 3.9 ベンチマークの適用除外

Microsoft Cloud Security Benchmark の v1（`Deploy-ASC-Monitoring`）と v2（`Deploy-MCSB2-Monitoring`）は、
最上位の管理グループに割り当て、Defender for Cloud の推奨事項になる。そのままでは、ALZ の割り当てと同じ違反が、
推奨事項と非準拠の 2 か所に出る。この基盤では直しようのない推奨事項も、出続ける。
そこで、次の 3 種類を、基盤全体で適用除外にする。policy スタックが作る（`modules/policy/benchmark.tf`）。

| 種類 | 適用除外の名前 | 除くポリシー | 置く場所 | 手入れ |
|:--|:--|:--|:--|:--|
| ALZ と重なるもの | `alz-overlap-v1`、`alz-overlap-v2` | ALZ の割り当てと同じポリシー定義。ALZ の割り当てで効果を `Disabled` にしているものは除かない | その割り当てのある管理グループ | いらない。ライブラリやベンチマークが変わると、plan のときに計算し直す |
| 基盤の判断で除くもの | 定義の名前に `-v1`、`-v2` を付けたもの | `config/policy.yaml` の `benchmark_exemptions` に、理由と一緒に書く | 書いた管理グループ。書かなければ、最上位 | 定義を変える PR |
| 基盤管理者が足すもの | 同上 | `config/settings.yaml` の `benchmark_exemptions`。ポータルの「基盤全体の適用除外」の申請で足す | 同上 | 申請、承認、apply |

- 割り当ての全体ではなく、ポリシーを参照 ID で指定する。全体を除くと、推奨事項がすべて消えるので、plan の検査で止める。
- v1 と v2 の両方にあるポリシーは、両方で除く。片方にしかないものは、ある方だけで除く。
  新しい版（v2）にないポリシーを書くと、plan が失敗する。
- ALZ と重なるものの区分は `mitigated`。違反は、ALZ の割り当ての非準拠として、ポータルの準拠の画面に出る。
- 切り替え項目を書いたものは、その値のときだけ置く。切り替え項目を書けるのは、基盤の判断で除くものだけ。
- 基盤の判断で除くものと、基盤管理者が足すものは、名前もポリシーも重ねない。検証（`alzkit validate`）が止める。
- 基盤管理者は、ポータルの「推奨事項（基盤全体）」の画面で、すべてのサブスクリプションの推奨事項をまとめて見て、
  そこから基盤全体の適用除外を申請する。同じ画面に、置いてある 3 種類の適用除外を、v1 と v2 をまとめて出す
  （[DES-007](DES-007-portal.md) 9.2）。払い出しごとに除外するときは、払い出しの定義の適用除外（3.8 節）を使う。

基盤の判断で除くもの。

| 名前 | 区分 | 置く場所 | 理由 |
|:--|:--|:--|:--|
| `defender-plans` | `waiver` | 最上位 | Defender for Cloud のプランは、基盤が Terraform で決める（3.4 節）。有効にしていないプランを、推奨事項に出さない |
| `service-health-alert` | `mitigated` | 最上位 | サービス正常性のアラートは、基盤が Terraform で、サブスクリプションごとに作る |
| `activity-log-profile` | `mitigated` | 最上位 | ログ プロファイルは、廃止された仕組み。アクティビティログは、基盤が診断設定で送る |
| `custom-roles` | `waiver` | 最上位 | 基盤は、権限を最小にするため、自前のカスタムロール（`alz-*`）を使う |
| `legacy-solution` | `mitigated` | 最上位 | Security and Audit は、古い Log Analytics のソリューション。同じ働きは Defender for Cloud が持つ |
| `nsg-flow-logs` | `waiver` | 最上位 | NSG フロー ログは、新しく作れない。代わりは VNet フロー ログ |
| `retired-databases` | `waiver` | 最上位 | MySQL 単一サーバーと MariaDB は、廃止されたサービス |
| `specified-gateway` | `waiver` | 最上位 | 使うゲートウェイを指定しないと、すべての VNet が非準拠になる。経路は AVNM が決める |
| `classic-resources` | `mitigated` | 最上位 | ALZ のポリシー（`Deny-Classic-Resources`）が、クラシックのリソースを作らせない |
| `ddos-plan` | `waiver` | 最上位 | `ddos_protection` が `none` のときだけ。DDoS ネットワーク保護プランは、費用が大きいので使わない |
| `service-endpoints` | `mitigated` | `platform`、`landingzones` | ガードレール（`Enforce-GR-Network0`）が、サービス エンドポイントを禁止する |
| `vm-nsg` | `mitigated` | `identity`、`landingzones` | ALZ のポリシー（`Deny-Subnet-Without-Nsg`）が、NSG のないサブネットを作らせない |
| `management-ports` | `mitigated` | `identity`、`landingzones` | ALZ のポリシー（`Deny-MgmtPorts-Internet`）が、インターネットからの管理ポートを開けさせない |
| `redis-tls` | `mitigated` | `landingzones` | ALZ のポリシー（`Enforce-TLS-SSL-Q225`）が、Redis の暗号化しない接続を閉じる |

直すべきことが残っているものは、除かずに見せる。たとえば、ゲストのアカウントの削除、所有者を 2 人以上にすること、
特定の操作のアクティビティログのアラート（AMBA が作るのは、一部の削除の操作だけ）、VNet フロー ログ、すべての種類の診断ログ（`free`）、
Log Analytics のパブリック アクセス。ゲストのアカウントの推奨事項は、`free` では評価が出ないが、
評価が出る環境では本当の指摘なので、除かない。

払い出したサブスクリプションの中だけで除くものは、利用者の申請で、払い出しの定義に書く（3.8 節）。
ベンチマークのポリシーは、割り当ての名前ではなく、ポリシーの ID を書く（`mcsb`）。v1 と v2 の両方に、まとめて作る。

### 3.10 AI のモデル

利用者のサブスクリプションの Foundry（Azure AI Services）に置いてよいモデルを、基盤の設定（`config/settings.yaml` の
`ai_models`）で決める（FR-GOV-08、[ADR-0012](../adr/ADR-0012-ai-workloads.md)）。変えるのは基盤管理者で、ポータルの「基盤の設定」から申請する。

```yaml
ai_models:
  publishers: [OpenAI, Microsoft]   # この発行元のモデルは、すべて置ける
  assets:                           # 発行元とは別に、1 つずつ認めるモデル（前方一致）
    - azureml://registries/azure-openai/models/gpt-5/   # 例。発行元に OpenAI があれば要らない
```

| 項目 | 決まり |
|:--|:--|
| ポリシー | 組み込みの「Foundry model deployments should only use approved models」（`aafe3651-…`、モードは `Microsoft.CognitiveServices.Data`）。割り当ては `Deny-AI-Unapproved-Model`（`landingzones`） |
| 効果 | 発行元か、モデルの ID のどちらかに当たらないモデルの配置を拒否する。両方とも空なら、割り当ては置いたまま、効果を `Disabled` にする（何でも拒否する状態を作らない） |
| モデルの ID | 前方一致で比べる。末尾を `/` で終えると、そのモデルの全部の版。版まで書くと（`.../versions/<版>`）、その版だけ。末尾の `/` がないと、名前が同じ文字で始まるほかのモデルにも当たるので、スキーマで書かせない |
| 既定 | `OpenAI` と `Microsoft`。ほかの発行元（Anthropic、Meta、Mistral AI など）は、使う理由を確かめてから足す |
| 掛けないところ | 基盤（`platform`）と、ポータルのモデル（常設部分。管理グループの階層の外）。ポータルのモデルは、版を固定して評価してから替える（[DES-007](DES-007-portal.md) の 9.5） |
| 場所 | AI のリソースの場所は制限しない。モデルによっては、日本のリージョンにない。データを処理する場所は、リソースの場所ではなく、デプロイの種類（Global、DataZone、Standard）で決まる。処理を日本の中に限りたい払い出しは、Standard（リージョン）のデプロイを使う |

## 4. デプロイと削除

`landing-zone.yaml` が、スタックを `config/stacks.yaml` の順に扱う。きっかけごとの動作は
[DES-001](DES-001-architecture.md) の 11 章、手順は [OPS-002](../operations/OPS-002-landing-zone-lifecycle.md) にある。

```mermaid
flowchart LR
  B[bootstrap<br>常設部分] --> C1
  subgraph 検証用の階層
    C1[management-groups-canary] --> C2[policy-canary]
  end
  subgraph 本番
    P1[management-groups] --> P2[log-archive] --> P3[management] --> P4[connectivity] --> P5[policy] --> P6[entra] --> P7[landing-zones<br>すべての払い出し] --> P8[purchases]
  end
  C2 -->|実環境テストに合格| P1
```

- スタックごとに、plan、plan の検査、apply、実環境テストを実行する。どれかが失敗すると、後ろのスタックは動かない。
  検証用の階層で失敗した変更は、本番に届かない（[ADR-0027](../adr/ADR-0027-canary-first.md)）。
- 検証用の階層で先に確かめるのは、管理グループを対象にするもの（階層、ポリシー）。サブスクリプションの中に
  作るもの（ログ基盤、ネットワーク、払い出し）は、検証用の写しを持たない。plan の検査と、スタックごとの
  実環境テストで守る。
- 削除は逆順。本番を消してから、検証用の階層を消す。常設部分と `purchases` は残す。`log-archive` と `entra` も、ふだんは残し、
  「ふだんは残すものも消す」を選んだときだけ消す。
- 利用者の申請（払い出しの定義の変更）は、このパイプラインを起動しない。払い出しのパイプラインが、その 1 件だけ適用する
  （[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md)）。

- デプロイと削除は `main` からだけ実行できる。
- 削除は、確認の入力（最上位の管理グループ ID）が合っているときだけ動く。
- 通常の変更（PR とマージ）で、基盤が新しく作られたり、消えたりすることはない。
- ポータルの管理者用の画面は、このワークフローを起動する。

## 5. テスト

実環境テストは `tests/spec/test_management_groups_canary.py`、`test_policy_canary.py`、
`test_management_groups.py`、`test_policy.py`、
削除後の確認は `test_destroyed.py`。確かめることと、要件との対応は、
[要件定義書の 9 章](../requirements/REQ-001-requirements.md)（自動生成）にある。

## 6. これから決めること

| 項目 | 時期 |
|:--|:--|
| 適用除外の API（2026-01-01-preview）には、管理の方式（`exemptionManagementMode`。`Admin` と `UserSelfServe`）の項目がある。何も指定しないと `Admin` になる（実環境で確かめた）。`UserSelfServe` は、公式の説明がまだ見つからないので使わない。説明が出たら、利用者が自分で作れる範囲を見直す | 説明が出たとき |
