---
id: DES-006
title: 詳細設計書（払い出し）
status: approved
updated: 2026-12-31
---

# 詳細設計書（払い出し）

利用者に渡すサブスクリプションと、その初期構成（置き場所、使う人、予算、ネットワーク）の設計。
`landing-zones` スタックが、払い出しごとに 1 回ずつ実行されて作る。全体の方式は [DES-001](DES-001-architecture.md)、
ID と権限は [DES-002](DES-002-control-plane.md)、ネットワークの共有部分は [DES-005](DES-005-network.md) にある。

ファイアウォールがある構成（`production`）で足すものは 7.1、AI ワークロード用の VNet（FR-VND-06）は 7.2 にある。

## 1. 構成

```mermaid
flowchart LR
  FILE[config/landing-zones/<br>sales-portal.yaml] --> RUN[landing-zones スタック<br>払い出しごとに 1 回]
  RUN --> STATE[(state<br>sales-portal.tfstate)]
  RUN --> SUB
  subgraph SUB[払い出したサブスクリプション]
    direction TB
    MG[管理グループへの配置]
    RBAC[使う人へのロール割り当て]
    BUDGET[予算と通知]
    RP[リソースプロバイダーの登録]
    DFC[Defender for Cloud の<br>プランと通知先]
    LOG[アクティビティログの送信、<br>サービス正常性の通知]
    VNET[VNet、サブネット、NSG]
  end
  VNET -. アドレスを割り当てる .-> POOL[払い出し用のプール]
  VNET -. 所属 .-> NG[ネットワークグループ<br>corp / online]
  VNET -. リンク .-> DNS[Private DNS ゾーン]
  subgraph CONN[接続用サブスクリプション]
    POOL
    NG
    DNS
  end
```

| もの | 名前 | 置き場所 |
|:--|:--|:--|
| 定義 | `config/landing-zones/<名前>.yaml` | リポジトリ |
| state | `<名前>.tfstate` | state 用ストレージの `tfstate-landing-zones` |
| サブスクリプション（新しく作るとき） | `<root_id>-<名前>` | 請求先（初期設定で選び、Azure に控えたもの。4 章） |
| 予算 | `budget-<名前>` | 払い出したサブスクリプション |
| リソースグループ（ネットワーク） | `rg-<名前>-network-<リージョンの短縮名>` | 同上 |
| VNet | `vnet-<名前>-<短縮名>` | 上のリソースグループ |
| ネットワークセキュリティグループ | `nsg-<名前>-<短縮名>` | 同上。VNet ごとに 1 つ作る（7 章） |
| 経路表 | `rt-<名前>-<短縮名>` | 同上。プロファイルによらず作る（7 章） |
| ネットワークグループへの所属 | `<名前>-<短縮名>` | `ng-<root_id>-corp-<短縮名>` か `ng-<root_id>-online-<短縮名>` |
| Private DNS ゾーンへのリンク | `<名前>-<短縮名>` | ゾーンごと。`corp` で、ファイアウォールがない構成のときと、AI ワークロード用の VNet |

名前は、払い出しの名前（ファイル名）から決まる。英小文字で始まる 3〜30 文字（英小文字、数字、ハイフン）。

## 2. 定義

1 ファイルが 1 件の払い出し。スキーマは `schemas/landing-zone.schema.json`。

```yaml
display_name: 営業ポータル
owner: owner@example.com # 責任者。予算の通知を受け取る
management_group: corp # corp、online、sandbox
subscription_id: 00000000-0000-0000-0000-000000000000 # 既存のものを使うときだけ。省略すると新しく作る
workload: Production # 新しく作るときだけ。Production か DevTest（開発とテスト用の料金）
budget: 3000 # 1 か月の予算（請求の通貨）
defender_plans: [resource_manager, key_vault, storage] # 省略できる。省略すると、全体の既定と同じ
access:
  - team: sales-portal # チーム（config/teams/）。メンバーは、チームの管理者が変える
    role: owner # owner、contributor、reader
  - application: sales-portal/web # または、チームのアプリ（<チーム>/<アプリ>）。GitHub Actions などからのデプロイに使う
    role: contributor
  - principal_id: 00000000-0000-0000-0000-000000000000 # または、Entra ID のオブジェクト ID
    principal_type: User # Group、User、ServicePrincipal
    role: reader
networks: # 省略できる
  japaneast:
    size: 24 # VNet の大きさ（プレフィックス長）
    subnets: # 省略できる
      - name: snet-app
        size: 26
  japanwest:
    size: 21 # AI ワークロード用は /21 以上
    ai: true # 省略すると false。corp だけ。AI ワークロード用の VNet（7.2）
services: # 省略できる。基盤が作る、AI・データ・Databricks の一式（7.3〜7.5）
  data: # 項目は、それぞれの節とスキーマ
    shared: true # 会社で共有する（会社に 1 つだけ）。省略すると、この払い出しに専用
    capacity: F2 # Fabric の容量の大きさ
private_dns_zones: [sales-portal.internal] # 省略できる。社内だけで使う名前のゾーン（7 章）。sandbox には作れない
firewall_rules: # 省略できる。corp だけ。ファイアウォールの穴あけ（7.1）
  - name: payment-api
    description: 決済の API を呼ぶ
    type: application # application（名前で宛先を書く。HTTP、HTTPS）か network
    fqdns: [api.pay.example.com]
  - name: from-office
    description: 事業所からの HTTPS
    type: network
    direction: inbound # 省略すると outbound
    sources: [192.168.0.0/16]
    protocols: [TCP]
    ports: ["443"]
exemptions: # 省略できる。ポリシーの適用除外
  - name: disks-without-customer-key
    assignment: landingzones/Enforce-Encrypt-CMK0 # <管理グループ>/<割り当ての名前>
    policies: [Deny-OsAndDataDisk-Cmk] # 省略できる。割り当ての中の一部だけにするとき
    resource_group: rg-app # 省略できる。省略すると、サブスクリプションの全体
    category: waiver # waiver、mitigated
    reason: 検証用で、守るべきデータを置かない。
    expires: 2027-06-30 # 省略できる。書くと、この日の終わり（協定世界時）まで効く。省略すると、外すまで効く
  - name: storage-shared-key
    mcsb: [8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54] # assignment の代わり。ベンチマークのポリシーの定義の名前。v1 と v2 の両方に作る
    category: waiver
    reason: 移行前の古いツールが、共有キーで接続する。
purchases: # 省略できる。予約の購入（9 章）
  - name: web-vm
    resource_type: VirtualMachines
    sku: Standard_D2s_v5
    location: japaneast
    quantity: 2
    term: P1Y
    billing: monthly
    reason: Web の VM を 1 年は動かし続けるため。
```

| 項目 | 必須 | 作った後に変えると |
|:--|:--|:--|
| `display_name` | ○ | ポータルの表示に使う。Azure のリソースには影響しない |
| `owner` | ○ | 予算、Defender for Cloud、サービス正常性の通知先が変わる |
| `management_group` | ○ | 管理グループを移し、ネットワークグループの所属と DNS のリンクを付け替える（6 章） |
| `subscription_id` | | 変えない。別のサブスクリプションにするときは、別の払い出しとして作る |
| `workload` | | 新しく作るときだけ使う（`Production` か `DevTest`）。作った後は反映しない |
| `budget` | ○ | 予算の金額が変わる |
| `defender_plans` | | 有効な Defender for Cloud のプランが変わる。外したプランは、無料の段階に戻る（5 章） |
| `access` | ○ | ロール割り当てを足し引きする |
| `networks.<リージョン>.size` | | 広げられる（数を小さくする）。狭めるのは不可（ポータルの申請が止める）。広げ方は 7 章（[ADR-0046](../adr/ADR-0046-vnet-growth.md)） |
| `networks.<リージョン>.ai` | | 変えられない（ポータルの申請が止める）。新しく足すリージョンの VNet なら選べる（7.2） |
| `networks.<リージョン>.subnets` | | 足したものを作る（どこに足してもよい）。大きさを変えても反映しない（作った後の中身は利用者のもの）。消すと、そのサブネットを消す |
| `firewall_rules` | | ファイアウォールのポリシーの、この払い出しのルールのまとまりを書き直す（7.1）。ファイアウォールのない構成では、書いておくだけで効かない |
| `services` | | AI・データ・Databricks の一式を作る、変える（7.3〜7.5）。外すと、中のデータごと消えるので、申請ではできない |
| `private_dns_zones` | | 足したゾーンを、接続用サブスクリプションに作り、リンクと使う人のロールを付ける（7 章）。外すのは基盤管理者だけ（`config/destroy-allowlist.yaml` が要る） |
| `exemptions` | | 適用除外を足し引きする。期限を書いたものは、期限を過ぎると次の実行で消える（[DES-003](DES-003-governance.md) の 3.8） |
| `purchases` | | 足した項目を買う（9 章）。書いた項目は、変えることも消すこともできない（plan の検査が断る） |
| `decommissioned` | | `true` で、廃止用の管理グループへ移す（6 章）。適用除外は消す |
| `removed` | | `true` で、この払い出しのために作ったものを消す（8 章） |

設定の検査（`uv run alzkit validate`）が確かめること。

- ファイル名が、払い出しの名前として使える形であること
- 新しく作る払い出しがあるなら、`config/platform.yaml` で、新しく作れるようにしてあること（`new_subscriptions`）
- 基盤用・常設部分のサブスクリプションや、ほかの払い出しと同じサブスクリプションを指していないこと
- 同じ相手に同じロールを 2 回書いていないこと
- `access` のチーム（`team`）とアプリ（`application`）が、チームの定義（`config/teams/`）にあるものを指すこと
- Defender for Cloud のプランで、同じプランの段階（`servers_p1` と `servers_p2`）を両方書いていないこと
- `sandbox` に VNet がないこと、リージョンが `config/settings.yaml` にあること
- サブネットの名前が重ならず、VNet の大きさに収まること
- AI ワークロード用の VNet が `corp` にだけあり、/21 以上で、基盤が作るサブネットとルールの名前を使っていないこと。
  基盤のサブネットも含めて、VNet に収まること（7.2）
- AI・データ・Databricks の一式で、共有のものが、それぞれ会社に 1 つだけであることと、要るもの（AI ワークロード用の VNet など）が
  そろっていること、使うチームが定義にあること（`src/alzkit/services.py`）
- カスタムの Private DNS ゾーンの名前が、基盤の設定（`custom_dns_suffixes`）の末尾の下にあり、ほかのゾーン
  （基盤の Private Link 用のゾーン、ほかの払い出しのカスタムのゾーン）と重ならないこと。`sandbox` にないこと
- ファイアウォールのルールが、ハブにつながる `corp` の VNet を持つ払い出しにだけあり、種類と項目の組み合わせ、アドレスとポートの書き方が
  正しく、名前が重ならないこと。1 つのリージョンで、ルールを持つ払い出しが 89 件を超えないこと（[DES-005](DES-005-network.md) 8.2）
- 適用除外の名前が重ならないこと（`mcsb` のものは、`-v1`、`-v2` を付けた名前で）、期限を書いたなら、ある日付であること、
  対象の割り当てが、払い出し先の管理グループか、その上の管理グループのものであること、
  `assignment` と `mcsb` の、どちらか一方だけを書いていること

## 3. 払い出しごとの実行と state

スタックは 1 つ（`stacks/landing-zones`）。払い出しごとに、名前を渡して 1 回ずつ実行する
（[ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.md)）。

- state は払い出しごとに分ける。ある払い出しの失敗や誤りが、ほかの払い出しに及ばない（FR-VND-07）。
- 定義で取り消しを指定して apply すると、その払い出しのために作ったものを消す（8 章）。

実行するパイプラインは 2 つある（[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md)）。

| | 払い出しのパイプライン（`vending.yaml`） | 基盤のパイプライン（`landing-zone.yaml`）の最後 |
|:--|:--|:--|
| 起動するもの | 払い出しの定義（`config/landing-zones/`）とチームの定義（`config/teams/`）の変更。利用者の申請は、これ | 基盤管理者の変更、毎日、基盤全体のデプロイ |
| 対象 | 定義が変わった払い出しだけ | すべての払い出し |
| 目的 | 申請を、その 1 件だけ、すぐに適用する | 払い出しの仕組みや共通の設定の変更を全件に反映する。手で変えられたものを戻す |

- 申請では、基盤のパイプラインは起動しない。ほかの払い出しにも触れない。申請どうしは待たずに並行して進み、
  同じ払い出しへの apply だけ、順番に実行する。
- 定義が変わった払い出しは、PR では取り込み先との差分、マージでは前のコミットとの差分で決める
  （`uv run alzkit ci landing-zones --changed-from <コミット>`）。
- 「すべての払い出し」は、「定義があるもの」と「定義は消えたが、作ったものが state に残っているもの」。
  定義のファイルと state の一覧から決める（`uv run alzkit ci landing-zones`）。
- どちらも、払い出しごとのジョブを並行して実行し、1 件の失敗で、ほかを止めない。
- どちらも、ブランチの最新の内容で実行する（PR では、PR の内容）。基盤のパイプラインが動いている間に
  マージされた申請を、最後の「すべての払い出し」が、起動したときの古い定義で巻き戻さない。
  チーム（`entra`）と予約の購入（`purchases`）のスタックも、同じ（[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.md)）。
- 基盤をデプロイしていない間（デプロイの途中と、削除でポリシーを消した後を含む）は、払い出しのパイプラインは plan だけ。
  基盤をデプロイすると、基盤のパイプラインの最後で、まとめて適用される。
- 基盤全体の削除（`destroy`）では、最初に、すべての払い出しを削除する。

## 4. サブスクリプション

| 使い方 | 定義 | 前提 |
|:--|:--|:--|
| 既存のものを使う | `subscription_id` を書く | サブスクリプションが最上位の管理グループ（`alz`）の下にあり、払い出し用の ID（vending）が、その所有者であること |
| 新しく作る | `subscription_id` を書かない | `config/platform.yaml` の `new_subscriptions` が `true` で、初期設定（種まき）で請求先を選んであること |

新しく作るとき。

- サブスクリプションのエイリアス（`Microsoft.Subscription/aliases`）を、名前 `<root_id>-<払い出しの名前>` で作る。
  同じ名前で作り直しても、同じサブスクリプションが返る。
- 作る操作だけを行い、削除はしない。基盤を削除して作り直しても、同じサブスクリプションを使い続ける。
  Azure のサブスクリプションは、取り消しても 90 日は残り、同じものを作り直すこともできないため。
- 請求先は、Microsoft Customer Agreement では請求書セクション、Enterprise Agreement では登録アカウント。
  ID は、公開のリポジトリに書かない。種まきが、state のリソースグループのタグ `billing_scope` に控え、払い出しのスタックが読む。
- vending には、請求先で「サブスクリプションの作成者」のロールが要る。請求のロールは Azure のロールとは別なので、
  種まきが、請求の API で与える（実行する人が、請求先の所有者であること。[OPS-004](../operations/OPS-004-vending.md)）。
- 作った直後のサブスクリプションは、Azure の準備が終わっていない。次の 3 つを待つ。
  - **作成者（vending）の所有者の権限と、管理グループの階層との同期**。作った直後に中に触ると、断られる
    （403 `AuthorizationFailed`。管理グループに置く操作は、409「still being synchronized with Management Groups」）。
    作ったのと同じ Terraform の実行は、30 分やり直しても断られたままで、失敗したジョブをやり直すと、すぐ通った
    （2026-12-25、実環境）。そこで、適用のジョブは、2 段で進む（`.github/workflows/terraform.yaml` の
    「Create the subscription first」と「Wait for the new subscription」）。
    1. 作るところ（エイリアスと、作った時刻の控え）だけを、先に適用する。
    2. 待つ（`uv run alzkit ci new-subscription <名前> --wait --settle`）。最上位の管理グループの直下に出るのを待ち
       （最長 5 分。出なくても進む）、2 分おいてから、作った ID が所有者として通るかを、サインインし直しながら
       確かめる（間隔を広げながら、最長 91 分）。それまで、サブスクリプションの中には触らない。
       効くまでの時間は、回によって違う（2026-12-25 は 35 分以内、2026-12-26 は 3 分以内）。長いほうの倍を超えて待つ。
       確かめるのは 2 つ。権限の一覧に所有者があることと、中を実際に読めること（リソースグループの一覧）。
       権限の一覧だけでは足りない。所有者の割り当ては、作成と同じ秒にできていたのに、中への操作は断られた。
       払い出し用の ID は、管理グループからは、中を読むロールを受け継がないので、読めれば、所有者の割り当てで
       通っている。1 回通っただけでは進まず、サインインし直して、続けて 3 回通るのを待つ。
    3. 残りを plan して、検査して、適用する。ここからの Terraform は、待った後のサインインで動く。

    もう作ってあるとき（やり直し、毎日の定期実行、次の申請）は、1 を飛ばし、2 は待たずに確かめるだけ。
    権限が効かないまま時間が切れると、ジョブは理由を出して止まる。やり直すと、作ったサブスクリプションをそのまま使って、
    続きから進む。スタックの側でも、403 と、管理グループに置く操作の 409 は、待ってやり直す。

    作るのを、Azure が断ることもある。2026-12-31 の実環境では、6 日で 3 つ作った後の 4 つ目を、請求の審査
    （403 `PurchaseNeedsReview`）で断られた。続けて頼むと「頼みすぎ」（429）になり、頼むたびに待たされる時間が延びる。
    そこで、作るのは 5 分であきらめ、自動ではやり直さず（`retry.yaml`）、理由と、先に用意したサブスクリプションに
    切り替える方法を出す（`src/alzkit/ci.py` の `refused_subscription`）。
  - **予算**は、作ってから最大 48 時間、作れない（Cost Management が使えるようになるまで。
    [Microsoft の文書](https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets)）。
    最初の適用では作らず、作った時刻を state に控えて、48 時間たった後の最初の適用（毎日の定期実行か、
    その払い出しの次の申請）で作る。払い出しを取り消して定義し直すか、基盤を作り直すと、そこから数え直す。
  - **費用の集計**にも、1〜2 日は出ない（Cost Management が、404 で断る。断る文は、時間とともに変わる。
    2026-12-25、実環境）。ポータルは、その間、費用を 0 として出し、そのサブスクリプションの費用の画面に、
    まだ出ていないことを書く。権限が効くまでの 30 分ほどは、費用を読むこと自体が断られる。その間も、
    ほかの人の配賦は止めない（`src/alzportal/costs.py`、[DES-007](DES-007-portal.md)）。

既存のものを使うとき。

- 所有者のロールは、人が前もって割り当てる（[OPS-004](../operations/OPS-004-vending.md)）。
  基盤の ID は、階層の外や、まだ払い出していないサブスクリプションには、権限を持たない。

新しく作る流れは、実環境（Microsoft Customer Agreement）で確かめた。2026-12-26 に、マージから実環境の検査まで、
失敗もやり直しもなしに、14 分で通った（サブスクリプションの作成は 19 秒）。前の日（2026-12-25）は 1 段で適用していて、
作った直後の操作が上のとおり断られて失敗した。それで、2 段に分けた。
既存のものを使う流れは、作成から変更、廃止、取り消しまで確かめた。

## 5. 使う人、予算、リソースプロバイダー、サブスクリプションごとの設定

- **使う人**: `access` の相手に、サブスクリプションの範囲でロールを割り当てる。ロールは所有者、共同作成者、閲覧者の 3 つ。
  相手は、チーム（`team`）、チームのアプリ（`application`）、オブジェクト ID と種類（グループ、ユーザー、サービスプリンシパル）の
  どれかで書く。人ではなくチームに割り当てることを勧める。責任者のチームには、所有者を渡す。
  GitHub Actions などのパイプラインが、アプリとして Azure を操作するときは、チームのアプリを `<チーム>/<アプリ>` で書く。
  アプリのサービスプリンシパルに、ロールが付く。チームのグループと、アプリのサービスプリンシパルの ID は、
  命名規則で決まる一意な名前で Microsoft Graph から読む（[DES-008](DES-008-teams.md) の 6 章）。利用者が作るリソースと、利用者が自分で足したロールの割り当ては、
  state に入れず、基盤は触らない。利用者が越えられない枠は、管理グループのポリシーで決める
  （[ADR-0033](../adr/ADR-0033-users-own-their-subscription.md)）。
- **予算**: 月ごとの予算を 1 つ置く。月末の見込みが 100% を超えたとき、実際の費用が 80%、100% を超えたときに、
  責任者（`owner`）へメールで知らせる。課金は止めない。新しく作ったサブスクリプションには、
  作ってから 48 時間たった後に付く（4 章）。
- **リソースプロバイダー**: `config/stacks.yaml` の `landing-zones` の `resource_providers` にあるものを登録する
  （基盤のポリシーと、ここで作るリソースに要るもの）。ほかのリソースプロバイダーは、利用者が自分で登録する
  （所有者と共同作成者は、登録できる）。
- **ホストでの暗号化**: 機能 `Microsoft.Compute/EncryptionAtHost` を登録し、`Microsoft.Compute` を登録し直して
  行き渡らせる。強制しているガードレール（`Enforce-GR-Compute0` の `Deny-VmAndVmss-Encryption-Host`）が、
  仮想マシンにホストでの暗号化を求めるので、ないと仮想マシンを 1 台も作れない（2026-12-20、実環境のサンプルで確認）。
- **エージェントのプロジェクト**: 構成の相談と問い合わせのエージェントが、このサブスクリプションを読むためのプロジェクト
  （`lz-<払い出しの名前>`）を、エージェントの置き場所（種まきが作る Foundry のリソース）に作る。プロジェクトの
  マネージド ID には、このサブスクリプションの閲覧者だけを付ける（[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.md)）。
  廃止すると、プロジェクトを消す（利用者が相談に使わないため）。
- **Defender for Cloud**: 脅威を検知する有料のプランと、通知先を設定する
  （[ADR-0016](../adr/ADR-0016-defender-for-cloud.md)）。
  - 有効にするプランは、定義の `defender_plans`。書かなければ、全体の既定（プロファイルの `defender_plans`。
    `free` は管理操作と Key Vault、`production` はすべて）と同じになる。
    書くと、既定の代わりに、その内容になる（外す、足す、上位の段階にする）。空（`[]`）なら、1 つも有効にしない。
  - 書ける名前と意味は、`schemas/toggles.schema.json` の `defender_plan` にある。
  - 費用は、払い出したサブスクリプションに掛かる。
  - 定義に書いていないプランには、基盤は触らない。利用者が自分で有効にしたプランは、そのまま残る。
  - 通知は、基盤のセキュリティ担当と、責任者（`owner`）に、メールで届く。サブスクリプションの所有者にも届く。
- **アクティビティログの送信**: サブスクリプションでの操作の記録を、運用ログのワークスペースへ送る（費用は掛からない）。
- **サービス正常性の通知**: Azure 側の障害、計画メンテナンス、勧告、終了予告を、責任者（`owner`）にメールで知らせる。
  リソースグループ `rg-<root_id>-service-health-<リージョン>` に、通知先とアラートのルールを置く（費用は掛からない）。

この 3 つ（Defender for Cloud、アクティビティログの送信、サービス正常性の通知）は、基盤用のサブスクリプションにも
同じものを置く（`modules/subscription-settings`、[ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.md)）。
利用者は所有者なので変えられる。サービス正常性の通知を変えたときは、毎日の実行で設定どおりに戻る。ほかの 2 つは、plan に差分が出ず、
毎日の実環境テストが見つけて Issue で知らせる（置き直し方は [OPS-003](../operations/OPS-003-operations.md) の 4 章）。

## 6. 置き場所と廃止

| `management_group` | 置く管理グループ | ネットワーク |
|:--|:--|:--|
| `corp` | `<root_id>-corp` | ハブにつなぐ。インターネットには直接出入りしない |
| `online` | `<root_id>-online` | ハブにつながない |
| `sandbox` | `<root_id>-sandbox` | VNet は払い出さない |

- 置き場所を変えると、いったん最上位の管理グループへ戻してから、新しい管理グループに置く。
  先に新しいほうへ置く方法は使えない（元の配置の削除が「その管理グループの下にない」で失敗する。実環境で確かめた）。
  戻っている数秒の間も、最上位の管理グループのポリシーは効いている。
- `corp` から `online` へ変えると、ネットワークグループの所属を付け替え、DNS のリンクを外す。
  ハブとのピアリングは、AVNM が外す。
- **廃止**は、`decommissioned: true` を書く。廃止用の管理グループへ移すだけで、リソースは消さない（FR-VND-08）。
  エージェントのプロジェクト（5 章）は消す。
  廃止用の管理グループには、リソースの作成を拒否するポリシーが掛かっている（ALZ の標準）。
  ネットワークグループの所属などは、定義どおりに残る。

## 7. ネットワーク

VNet は、リージョンごとに 1 つ。

- アドレスは、そのリージョンの払い出し用のプール（`ipam-<root_id>-<短縮名>-landingzones`）から、大きさだけを指定して割り当てる。
  どのアドレスになるかは IPAM が決める。定義にも state にも、アドレスは書かない。
- `corp` と `online` の VNet は、それぞれのネットワークグループに入れる。入れると、AVNM が 1〜2 分で構成を効かせる
  （`corp` はハブとのピアリング、どちらも組織共通の拒否ルール）。
- ファイアウォールがない構成（`free`）では、`corp` の VNet を、すべての Private DNS ゾーンに直接リンクする。
  ゾーンにない名前は、インターネットの DNS に問い合わせる（`NxDomainRedirect`）。
  ファイアウォールがある構成では、リンクせず、VNet の DNS をファイアウォールに向ける（7.1）。
- `corp` と `online` では、プール以外からアドレスを取った VNet を、ポリシーが拒否する
  （[DES-005](DES-005-network.md) 2 章）。利用者は、VNet を自分では作れない。足すときは、申請する。
  プールを使う権限は、利用者に渡さない。渡すと、ハブとのピアリング、DNS、ファイアウォールの経路とルール、フローログのない VNet を作れてしまう。
- 所属は、VNet の中（サブネット、DNS のリンク）を作り終えてから入れる。サブネットの作成と同時に入れると、
  AVNM が VNet を変更できず、所属が失敗の状態になる（実環境で確かめた）。

サブネットは、基盤が最初に作っておくか、利用者が自分で作るかを選べる（FR-VND-04）。

- `subnets` を書くと、VNet と同じプールの割り当てとして、大きさだけを指定して作る。範囲は、Azure が VNet の中の空きから選ぶ
  （利用者が手で作ったサブネットとも重ならない。実環境で確かめた）。収まるかは、大きさの合計で確かめる。
- 基盤が作るサブネットには、空のネットワークセキュリティグループと、基盤の経路表 `rt-<払い出し>-<短縮名>` を付け、
  既定の送信アクセスを無効にする（ポリシー `Enforce-Subnet-Private` と同じ状態）。
- 経路表は、プロファイルによらず作る（経路表は無料）。ファイアウォールがある構成では、AVNM が既定の経路を書き足す（7.1）。
  `production` だけで作ると、`free` に戻すときに、サブネットが使っている経路表を消せず（`InUseRouteTableCannotBeDeleted`）、
  apply が止まる。`free` で作ったサブネットに経路表がないと、`production` に切り替えたとき、AVNM が自分の経路表を作って付け、
  基盤の経路表が使われない（実環境で確かめた）。
- 基盤のサブネットの経路表は、作った後も基盤が持つ（`azapi_update_resource.subnet_route_table`）。経路表を付ける前に作った
  サブネットにも、これが付ける。
- 範囲を計算していたころ（[ADR-0046](../adr/ADR-0046-vnet-growth.md) の前）に作ったサブネットは、そのまま残る。

VNet は、申請で広げられる（`size` の数を小さくする。[ADR-0046](../adr/ADR-0046-vnet-growth.md)）。

- VNet 本体の更新（`azapi_update_resource.network`）が、IPAM の割り当ての個数を書き換える。Azure は、同じ場所で広げるか、
  離れた範囲を足す（範囲が 2 つ以上になる）。DNS サーバーも、同じ更新が持つ。
- 基盤のサブネットは、VNet を広げた後に作る。広げた分に入るサブネットを先に作ろうとすると、IPAM が空きがないとして拒否する
  （`CannotCompletePrefixAssignmentForSubnet`。実環境で確かめた）。
- 範囲を使うもの（IP グループ、GatewaySubnet の経路）は、同じ apply の中で、広げた後のすべての範囲を使う（7.1）。
- 広げた `corp` の VNet は、広げた後に、ハブ側のピアリングを同期する（`azapi_update_resource.hub_peering_sync`）。
  AVNM はハブ＆スポークのピアリングを同期しないので、同期しないと、ハブから広げた分に届かない（実環境で確かめた）。
  ピアリングがまだないとき（広げた `online` の VNet を `corp` に移した直後など）は、飛ばす。AVNM がこれから作るピアリングは、
  広げた後の範囲で作られる。次の実行で見つかれば、そこで同期する。実機検査が、同期していることを確かめる。
- ポータルの申請は、狭める申請と、空きが足りない申請を、PR の前に止める（足すアドレスの数より空きの合計が少ないか、
  元の大きさの空きが 1 つもないとき）。

カスタムの Private DNS ゾーン（`private_dns_zones`）は、接続用サブスクリプションの
`rg-<root_id>-dns-custom-<短縮名>` に作る（[DES-005](DES-005-network.md) の 6.2）。

- すべてのハブの VNet（リンクの名前は `hub-<短縮名>`）と、この払い出しの VNet（`<払い出し>-<短縮名>`）にリンクする。
- 使う人のうち、所有者と共同作成者に `alz-dns-records`（レコードの登録・変更・削除）を、閲覧者に閲覧者を、ゾーンごとに割り当てる。
- ゾーンには、タグ `landing_zone`（払い出しの名前）を付ける。

VNet ごとに、VNet フローログ（`fl-vnet-<払い出し>-<短縮名>`）を、払い出したサブスクリプションの
`NetworkWatcherRG` の `NetworkWatcher_<リージョン>`（Azure が自動で作る）に作る。書き込み先は、同じリージョンの、
運用ログのリソースグループのストレージ。`production` では、Traffic Analytics でも分析する
（[DES-005](DES-005-network.md) の 7 章、[ADR-0041](../adr/ADR-0041-flow-logs.md)）。

**利用者に任せる範囲。** VNet、サブネット、ネットワークセキュリティグループ、経路表は、作った後は差分の対象にしない
（`ignore_changes`）。利用者は、サブネットの追加、委任、サービスエンドポイント、NSG のルール、経路の追加を、自分で変えてよい。
基盤が管理し続けるのは、ネットワークグループの所属、DNS のリンク、VNet の大きさ、VNet の DNS サーバー、
基盤のサブネットの経路表（付ける経路表。中の経路は利用者が足してよい）、フローログ、VNet と NSG と経路表のタグ。

- NSG（`nsg-<払い出し>-<短縮名>`）は、基盤のサブネットがなくても、VNet ごとに置く（無料）。基盤のサブネットの数で
  置くかを決めると、最後のサブネットを消したときに、利用者が足したルールごと消える。利用者が自分で作るサブネットにも使える。
- DNS サーバーは、どの VNet も基盤が書く。`corp` でファイアウォールがあれば、その DNS プロキシ。ほか（`online`、`sandbox`、
  AI ワークロード用、ファイアウォールのない構成）は空（Azure の既定）。`corp` から `online` に移した VNet が、
  つながらなくなったファイアウォールを向いたまま残らないようにするため。利用者が変えても、次の実行で戻す。
- タグは、本体を書き直さず、タグだけを書く API（`Microsoft.Resources/tags`。`azapi_update_resource.tags`）で、基盤のタグ
  （設定の `tags`）を書き続ける。本体を書き直すと、利用者のサブネットとルール、AVNM が足した経路が消えるため。
  今あるタグに重ねて書くので、利用者が足したタグは残る。設定からタグの名前を消しても、これらのリソースには残る。
- サブスクリプションには、払い出しの名前のタグ `landing_zone` を付ける（今あるタグに重ねて書く）。予約の購入のスタックと
  ポータルは、新しく作ったサブスクリプションを、このタグで見分ける。表示名は、所有者が変えられるので使わない。

### 7.1 ファイアウォールがある構成（`production`）

`stacks/landing-zones/firewall.tf` が作る。ファイアウォールがない構成では、どれも作らない（DNS サーバーだけは、既定に戻す）。
経路表は、プロファイルによらず作る（7 章）。ここでは、ファイアウォールがあるときの中身を書く。

| もの | 対象 | 内容 |
|:--|:--|:--|
| 経路表 `rt-<払い出し>-<短縮名>` の経路 | `corp` の VNet | AVNM のルーティング構成が、既定の経路（`0.0.0.0/0` → ファイアウォール）を書き足す。ガードレールは、経路表のないサブネットの作成を拒否する（[DES-005](DES-005-network.md) 8.1）。BGP の経路は伝えない |
| DNS サーバー | `corp` の VNet | そのリージョンのファイアウォールの DNS プロキシ（プライベート IP。ハブの範囲から出す。[DES-005](DES-005-network.md) 8.2）。ファイアウォールがないときと、`corp` でない VNet は空（Azure の既定）。いつも基盤が書く |
| GatewaySubnet の経路 `<払い出し>-<短縮名>` | `corp` の VNet（ゲートウェイがあるとき） | 接続のスタックの経路表 `rt-<root_id>-gateway-<短縮名>` に、VNet の範囲（IPAM が割り当てた範囲）→ ファイアウォールの経路を足す。オンプレミスからの通信も、ファイアウォールを通す。広げた VNet では、範囲を払い出したときの大きさで区切り、区切りごとに書く（2 つ目からは名前に `-1`、`-2` … を付ける。[ADR-0046](../adr/ADR-0046-vnet-growth.md)） |
| IP グループ `ipg-<払い出し>-<短縮名>` | ルールを書いた `corp` の払い出し | 接続用サブスクリプションの、そのリージョンのネットワークのリソースグループに作る。中身は VNet の範囲（広げて範囲が増えたら、すべて）。タグ `landing_zone` |
| ルールのまとまり `rcg-lz-<払い出し>` | 同上 | そのリージョンのファイアウォールのポリシーに作る（優先度 20000）。outbound のルールの送信元と、inbound のルールの宛先は、IP グループ |

- 利用者が自分で足したサブネットにも、経路表を付ける（付けないと、ガードレールが拒否する）。基盤の経路表 `rt-<払い出し>-<短縮名>` を使える。
- 経路表に、宛先が `0.0.0.0/0` の経路を書かない。書くと、AVNM はその経路表に既定の経路を入れず、ファイアウォールを通らなくなる
  （AVNM の決まり。[ADR-0005](../adr/ADR-0005-network-manager.md)）。利用者のガイドに書き、実環境テストが確かめる。
- 経路表のないサブネットは、`free` でもガードレールが拒否する（[DES-003](DES-003-governance.md) の 3.6）。拒否より前からある、
  経路表のないサブネットには、`production` に切り替えると、AVNM が自分の経路表を作って付ける（`UseExisting` の決まり）ので、
  通信はファイアウォールを通る。基盤のサブネットは、いつも基盤の経路表を使う。
- ルールの形と検査は [DES-005](DES-005-network.md) の 8.2。ルールは、穴あけの申請で足す（[DES-007](DES-007-portal.md) の 10.9）。共通ルールは、基盤管理者が「ファイアウォールの共通ルール」の申請で変える。どちらも、ポータルのファイアウォールのルールの台帳で確かめられる。

### 7.2 AI ワークロード用の VNet（FR-VND-06）

Microsoft Foundry の Agent Service を、利用者の VNet に入れて使うための器（[ADR-0045](../adr/ADR-0045-ai-workload-network.md)）。
`networks.<リージョン>.ai: true` で選ぶ。`corp` にだけ置け、大きさは /21 以上。中に置く Foundry のリソース、AI Search、Cosmos DB、
ストレージ、プライベートエンドポイントは、利用者が作るか、基盤に作らせる（7.3）。

基盤が、利用者のサブネット（`subnets`）に加えて、次のサブネットを作る（`alzkit.naming.AI_NETWORK`。Terraform の
`modules/config` と同じ値で、単体テストが一致を確かめる）。どれにも、ほかのサブネットと同じく NSG と（`production` では）経路表を付ける。

| サブネット | 大きさ | 委任 | 使い道 |
|:--|:--|:--|:--|
| `snet-agents` | /24 | `Microsoft.App/environments` | Agent Service のエージェント。Foundry のリソースごとに専用（Microsoft の決まり） |
| `snet-mcp` | /26 | `Microsoft.App/environments` | MCP サーバーを置く Container Apps の環境（ワークロードプロファイル） |
| `snet-pe` | /26 | なし | Foundry、AI Search、Cosmos DB、ストレージなどのプライベートエンドポイント |
| `snet-gateway` | /27 | `Microsoft.Web/serverFarms` | AI の入口（API Management）から、閉域の Foundry への出口 |

ほかの `corp` の VNet との違い。

| もの | ほかの `corp` | AI ワークロード用 |
|:--|:--|:--|
| DNS サーバー | ファイアウォールがあれば、その DNS プロキシ | いつも Azure の既定（`10.0.0.0/8` の DNS サーバーを、エージェントが引けないことがあるため） |
| Private DNS ゾーンのリンク | ファイアウォールがないときだけ | いつも、すべてのゾーンに直接リンクする |
| 転送ルールセットのリンク `<払い出し>-<短縮名>` | なし（DNS プロキシが、DNS Private Resolver に転送する） | DNS Private Resolver があるとき、そのリージョンの `dnsfrs-<root_id>-<短縮名>` にリンクする。オンプレミスの名前も引ける |
| ファイアウォールのルール | 利用者が書いたものだけ | 基盤が `ai-entra-id`（`AzureActiveDirectory` へ TCP 443）と `ai-identity`（`login.microsoftonline.com`、`<リージョン>.login.microsoft.com`、`control-<リージョン>.identity.azure.net`）と `ai-code`（`mcr.microsoft.com`、`*.data.mcr.microsoft.com`、`*.login.microsoft.com`。ソースコードからエージェントを作るとき）を足す。ルールを書かなくても、ルールのまとまりと IP グループを作る |

- 作った後に、AI ワークロード用に変えたり、戻したりはできない。DNS の向きと、基盤が作るサブネットが変わり、動いているワークロードの名前の解決が変わるため。
  別のリージョンに、新しい VNet として足す。
- 払い出し用の ID は、ルールセットへのリンクの作成と削除の権限を持つ（`alz-vending-network`。[DES-002](DES-002-control-plane.md)）。
- ポータルのファイアウォールの台帳では、基盤が足したルールを、その払い出しの行として出す（申請では変えられない）。

### 7.3 AI の一式（FR-VND-11、FR-VND-12）

`services.ai` を書くと、7.2 の VNet の中に、すぐ使える AI の一式を基盤が作る（[ADR-0053](../adr/ADR-0053-ai-service.md)）。
リソースグループは `rg-<名前>-ai`、実装は `modules/ai-service`。ほかの利用者のリソースと違い、作った後も基盤が設定を保つ。

| 部品 | 使い道 | 閉じ方 |
|:--|:--|:--|
| Microsoft Foundry | モデルと、エージェントを動かす場所。エージェントは `snet-agents` で動く | プライベートエンドポイントだけ。外へは、許した名前にだけ出る |
| Cosmos DB、ストレージ、AI Search | エージェントの会話、ファイル、検索の索引 | 同上。鍵での接続は止める。ストレージは、Foundry からの書き込みだけを通すネットワーク セキュリティ境界で囲む |
| Key Vault | この一式の保存データを暗号化する鍵。期限の 120 日前に、自動で新しくする | 同上。信頼されたサービスだけが使う |
| API Management（`gateway`） | アプリがモデルを呼ぶ入口。呼び出し元の Entra ID からチームを決める | 同上。鍵は配らない |
| Container Registry（`registry`） | エージェントやアプリのコンテナー。チームごとに名前の頭で分ける。GitHub で作ったイメージを取り込む（`az acr import`） | 同上 |
| Log Analytics、Application Insights | エージェントの動きの記録。会話の中身が入るので、チームごとに分け、そのチームだけが見られる | 鍵は使わない |

- 使うチームは、共有の一式ならチームの定義の `ai`、専用なら `services.ai.users` に書く。どちらも、チームごとに Foundry の
  プロジェクトを 1 つ作り、メンバーのロール、月の費用の上限（米ドル）、アプリの権限を付ける。
- 共有の一式（`shared: true`）は会社に 1 つで、ファイアウォールのある構成でだけ置ける。ほかの払い出しからは、ファイアウォールを
  通って届く（基盤が、AI の接続先への HTTPS を許すルールを足す）。ハブにつながる、同じリージョンの払い出しとオンプレミスから使える。
- 費用の上限は、アプリからの呼び出しと、Foundry の画面で作ったエージェントの両方を、プロジェクトごとに合わせて数える。
- API Management は Standard v2。割り当て `Enforce-GR-APIM0` のうち 2 本を、`rg-<名前>-ai` だけ、適用除外にする。VNet に入れられる
  SKU だけを許すポリシーは、この SKU を知らない。古い管理用の口を閉じる自動修復は、この SKU にその口がないので、毎回失敗する。
- 申請では、一式を外すことと、共有と専用の入れ替えはできない（会話やファイルが消えるため）。外すときは、基盤管理者が
  `config/destroy-allowlist.yaml` に書く。
- モデルの枠（1 分あたりのトークン数）は、サブスクリプションごとに Azure が決める。作ったばかりのサブスクリプションでは、多くの
  モデルの枠が 0 のことがある。足りないときは、作り始める前に、いま枠のあるモデルの一覧を添えて止める。
- エージェントが使う外のツール（MCP サーバーなど）は、`services.ai.tool_hosts` に名前を書いたものだけにつながる。

### 7.4 データの一式（FR-VND-14、FR-VND-15）

`services.data` を書くと、すぐ使えるデータの一式（Microsoft Fabric）を基盤が作る（[ADR-0054](../adr/ADR-0054-data-service.md)）。
リソースグループは `rg-<名前>-data`、実装は `modules/data-service`。VNet は要らないので、`corp` にも `online` にも置ける。

```yaml
services:
  data:
    shared: true # 会社で共有する（1 つだけ）。省略すると、この払い出しに専用
    capacity: F2 # 計算の大きさ。F2 から F128
    hours: { start: 9, stop: 18 } # 省略できる。平日のこの時間だけ動かす（日本時間）
```

- 使うチームは、共有の一式ならチームの定義の `data: true`、専用なら `services.data.users` に書く。どちらも、チームごとに
  ワークスペース「`<チームの表示名> (<払い出しの名前>)`」を 1 つ作り、チームのグループを管理者にする。中に作るものは、チームのもの。同じ名前では作れないので、同じ一式を使う
  チームの表示名が重なると、申請のときに断る。
- 時間を書くと、Logic Apps が、平日の始まりの時刻に容量を動かし、毎日、終わりの時刻に止める。止めている間は、容量の料金が
  かからない。
- 容量が止まっていると、ワークスペースの作成と、大きさの変更が断られる。払い出しのパイプラインは、これから適用する plan を見て、
  要るときだけ容量を動かし、終わったら（失敗しても）元に戻す（`src/alzkit/capacity.py`）。
- PR の plan に使う ID は、Fabric の中を読めない。すでにデータの一式がある払い出しでは、plan は state と定義を比べる。
  実物との差は、適用の前と、毎日の定期実行で確かめる。
- Fabric のワークスペースは、`microsoft/fabric` プロバイダーで作る。新しいテナントでは、はじめに 1 回だけ、Fabric の管理者が、
  サービス プリンシパルにワークスペースの作成を許す（最初の申請の画面に、コマンドを出す）。
- 申請では、一式を外すこと、共有と専用の入れ替え、チームが使うのをやめることはできない（中のデータが消えるため）。

### 7.5 Databricks の一式（FR-VND-16、FR-VND-17）

`services.databricks` を書くと、すぐ使える Databricks の一式を基盤が作る（[ADR-0055](../adr/ADR-0055-databricks-service.md)）。
リソースグループは `rg-<名前>-databricks`、実装は `modules/databricks-service`。VNet は要らないので、`corp` にも `online` にも置ける。

```yaml
services:
  databricks:
    shared: true # 会社で共有する（1 つだけ）。省略すると、この払い出しに専用
    sql_size: 2X-Small # チームごとの SQL の計算の大きさ。2X-Small から Large
    hosts: [pypi.org, files.pythonhosted.org] # 省略できる。計算から外へつないでよい接続先
    client_ranges: [203.0.113.0/24] # 省略できる。手元の道具からの接続を許す、会社の出口のアドレス
```

| 作るもの | 中身 |
|:--|:--|
| ワークスペース | サーバーレス。仮想マシンも VNet も、サブスクリプションの中には作らない |
| ストレージ | チームごとにコンテナーを分ける。鍵での接続を止め、自社の鍵で暗号化し、ネットワークセキュリティ境界で閉じる |
| チームのカタログ | データの場所。共有の一式では `<チーム>`、専用では `<払い出し>_<チーム>`（`-` は `_` に変わる）。会社の中で重なる名前は、申請のときに断る。チームのグループだけが使える |
| チームの SQL の計算 | 名前は、チームの名前。1 台だけで、5 分使わないと止まる |
| 通信の決まり | 計算から外へは `hosts` だけ。手元の道具からは `client_ranges` だけ。画面は、どこからでも開ける（サインインが要る） |

- 使うチームは、共有の一式ならチームの定義の `databricks: true`、専用なら `services.databricks.users` に書く。
- 中の設定は、`databricks` プロバイダーが、払い出し用の ID で作る。この ID は、会社の Databricks のアカウントの管理者になる。
- 会社で初めてのときは、管理者にする作業を、人がする。払い出しのパイプラインは、ステップ「Set up Databricks first」で、ワークスペースを
  先に作り、作業が済むのを、最長 1 時間待つ（`src/alzkit/databricks.py`）。ポータルは、このステップが 3 分より長く動いていると、
  申請の画面に、値を入れ終えた手順を出す（基盤管理者にだけ）。時間までに済まなければ、適用は理由を出して止まり、
  「失敗したところをやり直す」で、続きから進む。
- 通信の決まりは、付けてから行き渡るまで（ふつう 1 時間以内。Databricks の文書）、同じ呼び出しが断られたり通ったりする。
  パイプラインは、断られたら、1 分おいて、続きから plan、検査、適用をやり直す（`uv run alzkit ci reapply`。1 時間まで）。
  ほかの理由の失敗は、間をあけて 2 回までやり直す（[DES-002](DES-002-control-plane.md) の 6 章）。
- PR の plan に使う ID は、Databricks の中を読めない。すでに一式がある払い出しでは、plan は state と定義を比べる。
  実物との差は、適用の前と、毎日の定期実行で確かめる。
- 通信の決まりは、ワークスペースを消した後、しばらく消せない。Terraform は消さず、取り消しや、一式を外した適用の最後に、パイプラインが消す。
- 申請では、一式を外すこと、共有と専用の入れ替え、チームが使うのをやめることはできない（中のデータが消えるため）。

## 8. 取り消し

定義に `removed: true` を書いて `main` にマージすると、その払い出しのために作ったものを消す。
申請は、ほかの申請と同じく、定義のファイル 1 つの変更で済む。払い出しのパイプラインが、その 1 件だけ片付ける。

| 消えるもの | 残るもの |
|:--|:--|
| ロール割り当て、予算、Defender for Cloud の通知先、アクティビティログを送る設定、サービス正常性の通知、エージェントのプロジェクト、AI、データ、Databricks の一式（中のデータも） | サブスクリプションそのもの（最上位の管理グループの直下に戻る） |
| ネットワークのリソースグループ（VNet、サブネット、NSG、経路表と、利用者が中に置いたもの） | 利用者がほかのリソースグループに作ったリソース |
| ネットワークグループの所属、DNS のリンク | リソースプロバイダーの登録 |
| 基盤が有効にした Defender for Cloud のプラン（無料の段階に戻る） | 利用者が自分で有効にした Defender for Cloud のプラン |
| Defender for Cloud が自分で置いたもの（有料のプランが 1 つも残らないとき）と、払い出しの名前のタグ | 予約を買った払い出しの、名前のタグ（予約を探す手がかり） |
| — | AI の一式の中で作ったエージェントの、Entra ID の ID（使われない。基盤をやめるときの「全部消す」で消える） |

- 最後から 2 行目の左は、Terraform が作ったものではないので、パイプラインが、スタックを消した後に探して消す（`alzkit leftovers`）。
- 取り消した払い出しは、定義がないものとして扱う（Terraform も、検証も、テストも）。
  消し終えると、パイプラインの対象から外れる。その後は、定義のファイルを消してよい。
  `removed` を外すと、もう一度作る。
- 定義のファイルを、`removed: true` を書かずに消すと、VNet、サービスの一式、新しく作ったサブスクリプションのどれかがあれば、
  削除ガード（[DES-002](DES-002-control-plane.md) の plan の検査）が止める。ファイルの名前を誤って変えたときに、
  消して作り直すことがないようにするため。
- 払い出しを残したまま VNet だけを消す（リージョンを外す）のは、利用者の申請ではできない。
  基盤管理者が、定義の変更と一緒に、`config/destroy-allowlist.yaml` に払い出しの名前つきで許可を書く。
- VNet にリソースが残っていると、削除は失敗する。利用者のリソースを先に片付ける。
- ふつうは、取り消しではなく廃止（6 章）を使う。取り消すのは、サブスクリプションを別の用途に回すとき。

## 9. 予約の購入

払い出しの定義の `purchases` に書いた予約（リザーブドインスタンス）を、承認（マージ）の後に買う
（[ADR-0037](../adr/ADR-0037-reservation-purchases.md)）。利用者は、ポータルの申請「予約の購入」で足す。
SKU の候補と、出す前の概算が出る（[DES-007](DES-007-portal.md) 10.7）。

```yaml
purchases:
  - name: web-vm                 # 項目の名前。予約の注文の名前は alz-<払い出し>-<項目>
    resource_type: VirtualMachines
    sku: Standard_D2s_v5         # 予約のカタログにある名前
    location: japaneast          # 基盤のリージョンだけ。リージョンのない種類では書かない
    quantity: 2                  # 単位は種類による（台数、仮想コア数、CU 数、PTU 数など）
    term: P1Y                    # P1M（プロビジョニング済みスループットだけ）、P1Y、P3Y
    billing: monthly             # monthly（月払い）か upfront（前払い）
    reason: Web の VM を 1 年は動かし続けるため。
  - name: chat-ptu
    resource_type: OpenAIPTU
    sku: openai_provisioned_managed_global
    location: japaneast
    quantity: 15
    term: P1M
    billing: upfront
    reason: 問い合わせの窓口のモデルを、来月の繁忙期だけ確保するため。
```

| 種類 | `resource_type` | リージョン |
|:--|:--|:--|
| 仮想マシン、App Service、SQL Database、PostgreSQL、MySQL、Redis、マネージドディスク、専用ホスト | `VirtualMachines`、`AppService`、`SqlDatabases`、`PostgreSql`、`MySql`、`RedisCache`、`ManagedDisk`、`DedicatedHost` | 書く |
| Microsoft Fabric の容量、Foundry のモデルのプロビジョニング済みスループット | `FabricCapacity`、`OpenAIPTU` | 書く |
| Synapse の専用 SQL プール、Data Factory、Blob Storage、Azure Files、Azure NetApp Files | `SqlDataWarehouse`、`DataFactory`、`BlockBlob`、`AzureFiles`、`NetAppStorage` | 書く |
| Cosmos DB、Azure Databricks、Data Explorer、Defender for Cloud の事前購入 | `CosmosDb`、`Databricks`、`AzureDataExplorer`、`MDC` | 書かない |

| 項目 | 内容 |
|:--|:--|
| 買うスタック | `purchases`。購入のある払い出しごとに 1 回ずつ、払い出しのスタックの後に動く。state も払い出しごと |
| 買う ID | `purchasing`。払い出しのスタックが、購入のあるサブスクリプションにだけ、予約の購入者のロールを直接付ける |
| 請求先と、効く範囲 | その払い出しのサブスクリプションだけ。自動更新はしない |
| 仮想マシン | 同じシリーズの別のサイズにも効かせる（インスタンスサイズの柔軟性。Azure の既定と同じ） |
| 変更と削除 | できない。plan の検査が断る。買い足すときは、新しい項目を足す。返品と交換は、基盤管理者が Azure portal で行う |
| 上限 | 新しく買う分の合計を、基盤の設定の `purchases.limit` と比べる。PR の plan では小売価格からの概算、apply の直前の plan では Azure の見積もり。超えれば、買わずに止まる |
| 概算 | 予約のカタログの項目にある料金メーターの、請求の通貨での小売価格 × 数。カタログにない SKU と、その SKU で選べない期間と支払い方法は、PR の plan で断る |
| 基盤の削除 | `purchases` スタックは削除しない（`config/stacks.yaml` の `destroy: never`）。state も残す |

- 新しいサブスクリプションを作る申請では、PR の plan の時点ではサブスクリプションがないので、購入は plan に出ない。
  マージの後、払い出しのスタックがサブスクリプションを作り、ロールを付けてから、購入のスタックが、見積もりで上限を確かめて買う。
- 見積もりの金額は、期間の全体の総額（月払いでも、12 か月分や 36 か月分の合計）。
- 上限を超えて止まった購入は、定義に残ったまま、毎日の実行で失敗し続ける。基盤管理者は、上限を変えるか、
  まだ買っていない項目を定義から消す（買っていない項目は、state にないので、消せる）。
- SQL Database のカタログは、古い版（2019-04-01）の API でしか読めず、`Microsoft.Sql` の登録が要る。払い出しのスタックが、どの払い出しにも登録する。
- 節約プランと、Sentinel の事前購入は、まだ扱わない（[要件定義書](../requirements/REQ-001-requirements.md) の 7 章と 8 章）。

## 10. 権限

払い出し用の ID（vending）が持つ権限。`bootstrap` スタックが与える（所有者だけは別）。

| 範囲 | ロール | 用途 |
|:--|:--|:--|
| 最上位の管理グループ（`alz`） | 管理グループ共同作成者 | サブスクリプションを、管理グループの間で動かす |
| 最上位の管理グループ（`alz`） | `alz-policy-exemption`（`bootstrap` スタックが作るロール） | ポリシーの割り当てとイニシアティブを読み、割り当てを適用除外の対象に指定する。操作は 3 個。割り当てや定義そのものは変えられない |
| 接続用サブスクリプション | `alz-vending-network`（`bootstrap` スタックが作るロール） | プールからの割り当て、ネットワークグループの所属、DNS のリンク（Private DNS ゾーンと転送ルールセット）、ハブの VNet をリンクの相手にする、ファイアウォールの経路とルール |
| カスタムの Private DNS ゾーンの置き場所（`rg-alz-dns-custom-jpe`） | `alz-vending-dns`（`bootstrap` スタックが作るロール） | カスタムのゾーンとリンクの作成・変更・削除。`connectivity` スタックが与える（[DES-005](DES-005-network.md) の 6.2） |
| 同上 | ロールベースのアクセス制御の管理者 | 使う人に、ゾーンのレコードのロール（`alz-dns-records`）と閲覧者を割り当てる。ほかのロールは割り当てられない（条件）。`connectivity` スタックが与える |
| 管理用とセキュリティ用のサブスクリプション | `alz-log-destination`（`bootstrap` スタックが作るロール） | アクティビティログの送り先に、運用ログと Sentinel のワークスペースを指定する。操作は 2 個（ワークスペースの読み取りと、送り先への指定）。ログは読めない |
| 管理用サブスクリプション | `alz-flow-log-destination`（`bootstrap` スタックが作るロール） | VNet のフローログの書き込み先に、運用ログのリソースグループのストレージを指定する。Traffic Analytics が有効なときは、そのデータ収集ルールとエンドポイントを作る（[DES-005](DES-005-network.md) の 7 章） |
| `tfstate-landing-zones` | ストレージ BLOB データ共同作成者 | state の読み書き |
| エージェントの置き場所（Foundry のリソース） | `alz-agent-projects`（種まきが作るロール） | 払い出しごとのエージェントのプロジェクトと、ARM MCP サーバーへの接続を作る・消す（5 章） |
| 常設部分のリソースグループ | 閲覧者 | 購入のあるサブスクリプションに、予約の購入者のロールを付けるため、購入用の ID のオブジェクト ID を読む。新しいサブスクリプションの請求先を、タグから読む |
| 払い出したサブスクリプション | 所有者 | 初期構成のすべて。新しく作ったものは作成者として得る。既存のものは、人が割り当てる |

- 既存のサブスクリプションの所有者は、ポータルからは割り当てない。ポータルの ID に、どのサブスクリプションにでも所有者を
  割り当てられる権限を持たせることになるため。そのサブスクリプションの持ち主が、[OPS-004](../operations/OPS-004-vending.md) の手順で 1 回だけ割り当てる。
  かわりに、ポータルは、申請の画面に、値を入れ終えたコマンドを出す（基盤管理者にだけ、承認の前の間）。
- 管理グループ共同作成者は、サブスクリプションの移動だけのカスタムロールに絞らない。Azure は、サブスクリプションを動かすとき、
  動かす前と後の管理グループの両方に `Microsoft.Management/managementGroups/write`（管理グループの作成と変更を含む）を求める。
  カスタムロールにしても外せるのは削除だけで、守りはほとんど変わらない。

`alz-vending-network` の操作は、次の 32 個。はじめの 6 個は、AI ワークロード用の VNet を転送ルールセットにリンクするためのもの（7.2）。
次の 13 個は、ファイアウォールがある構成のためのもの（7.1）。その次の 9 個のうち、はじめの 8 個で、作成、変更、削除が通ることを、
実環境で確かめた。9 個目は、カスタムの Private DNS ゾーンを、ハブの VNet にリンクするためのもの。
その次の 2 個は、広げた VNet の、ハブ側のピアリングを同期するためのもの（7 章）。
その次の 1 つは、DDoS 保護プランがある構成のためのもの。ポリシー（Modify）が、作る VNet にプランを付け、
Azure は、付いたプランへの参加を、VNet を作る ID の権限で確かめる。
最後の 1 つは、AI の一式のプライベートエンドポイントの名前を、Private DNS ゾーンに登録するためのもの
（ゾーンのレコードを直接書く権限ではない）。

```text
Microsoft.Network/dnsForwardingRulesets/read
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/read
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/write
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/delete
Microsoft.Network/locations/dnsResolverOperationResults/read
Microsoft.Network/locations/dnsResolverOperationStatuses/read
Microsoft.Network/virtualNetworks/read
Microsoft.Network/firewallPolicies/read
Microsoft.Network/firewallPolicies/ruleCollectionGroups/read
Microsoft.Network/firewallPolicies/ruleCollectionGroups/write
Microsoft.Network/firewallPolicies/ruleCollectionGroups/delete
Microsoft.Network/ipGroups/read
Microsoft.Network/ipGroups/write
Microsoft.Network/ipGroups/delete
Microsoft.Network/ipGroups/join/action
Microsoft.Network/routeTables/read
Microsoft.Network/routeTables/routes/read
Microsoft.Network/routeTables/routes/write
Microsoft.Network/routeTables/routes/delete
Microsoft.Network/networkManagers/ipamPools/read
Microsoft.Network/networkManagers/ipamPools/associateResourcesToPool/action
Microsoft.Network/networkManagers/networkGroups/staticMembers/read
Microsoft.Network/networkManagers/networkGroups/staticMembers/write
Microsoft.Network/networkManagers/networkGroups/staticMembers/delete
Microsoft.Network/privateDnsZones/virtualNetworkLinks/read
Microsoft.Network/privateDnsZones/virtualNetworkLinks/write
Microsoft.Network/privateDnsZones/virtualNetworkLinks/delete
Microsoft.Network/virtualNetworks/join/action
Microsoft.Network/virtualNetworks/virtualNetworkPeerings/read
Microsoft.Network/virtualNetworks/virtualNetworkPeerings/write
Microsoft.Network/ddosProtectionPlans/join/action
Microsoft.Network/privateDnsZones/join/action
```

- 所有者が要るのは、サブスクリプションを管理グループの間で動かすのに、条件のないロール割り当ての権限が要るため
  （[ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.md)）。使う人へのロール割り当てにも要る。
- vending は、基盤用と常設部分のサブスクリプションには、上の表のロールのほかに権限を持たない。実環境テストが確かめる。
- 残る危険は [DES-002](DES-002-control-plane.md) の 4 章にある。

## 11. 費用

払い出しそのものにかかる費用（2026 年 12 月の定価。実際の請求で確かめる）。

| もの | 料金 |
|:--|:--|
| サブスクリプション、管理グループ、ロール割り当て、予算 | 無料 |
| Defender for Cloud のプラン | `free` の既定（管理操作と Key Vault）では、サブスクリプション 1 つにつき月に約 5 ドルと、Key Vault 1 つにつき月に約 0.25 ドル。ほかのプランは、守るリソースの数に応じてかかる |
| VNet、サブネット、NSG、経路表 | 無料 |
| AVNM | 構成が反映されている VNet 1 つあたり、月に約 15 ドル（`corp` と `online` の VNet） |
| IPAM | 使用中の IP アドレス 1 つあたり、月に約 0.2 ドル |
| Private DNS ゾーンへのリンク | 無料（料金はゾーンと問い合わせの数にかかる） |

AVNM の料金は、基盤の費用として、利用額に比例して配分する（[ADR-0015](../adr/ADR-0015-platform-cost-allocation.md)）。
Defender for Cloud の料金は、払い出したサブスクリプションそのものに掛かるので、配分はしない。

## 12. テスト

- 実環境テストは `tests/spec/test_landing_zones.py`。払い出しごとに、置き場所、使う人、予算、リソースプロバイダー、ホストでの暗号化の機能、
  Defender for Cloud のプランと通知先、アクティビティログの送信、サービス正常性の通知、VNet のアドレス、サブネット（AI ワークロード用の
  サブネットと委任を含む）、ハブとの接続、DNS のリンク、転送ルールセットのリンク、適用除外を確かめる。パイプラインは、apply した払い出しだけを確かめる。
- 基盤全体を削除した後は `tests/spec/test_destroyed.py` が、払い出しのために作ったものが残っていないことを確かめる。
- vending の権限は `tests/spec/test_bootstrap.py` が確かめる。
- 予約を買う ID の権限（購入のあるサブスクリプションの予約の購入者と、自分の state だけ）は `tests/spec/test_purchases.py` が、
  購入の項目の変更と削除の拒否と、金額の上限は `tests/plan/test_purchases.py` が確かめる。
- 確かめることと、要件との対応は、[要件定義書の 9 章](../requirements/REQ-001-requirements.md)（自動生成）にある。

実環境で、払い出し用の ID と同じ権限のサービスプリンシパルを使って確かめたこと（2026-12-18）。

| 確かめたこと | 結果 |
|:--|:--|
| 既存のサブスクリプションへの払い出し（83 リソース）が、1 回の apply で通る | ○ |
| もう一度 plan して、差分がない | ○ |
| 所属の後、AVNM がハブとのピアリングを両側に作り、`Connected` になる | ○（1〜2 分） |
| 廃止と、その取り消し（管理グループの移動） | ○ |
| `corp` から `online` への変更（所属の付け替え、リンクの削除、ピアリングの解除）と、サブネットの追加 | ○ |
| 定義を消して apply（作ったものの削除、最上位の管理グループへ戻る） | ○ |
| 新しいサブスクリプションの作成（Microsoft Customer Agreement。2026-12-26、パイプラインで） | ○（2 段の流れを、1 回で） |

## 13. これから決めること

| 項目 | 時期 |
|:--|:--|
| Enterprise Agreement での確認（請求のロールの割り当てと、作成） | 確かめられる環境ができしだい |
