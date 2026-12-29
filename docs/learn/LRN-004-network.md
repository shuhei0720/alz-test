---
id: LRN-004
title: ネットワーク
status: approved
updated: 2026-12-29
summary: AVNM と IPAM、ハブとスポーク、DNS、production の部品、VNet の拡張、部品を外す前の切り離し
minutes: 40
---

# ネットワーク

この章は、基盤のネットワークを扱います。アドレスの配り方、ハブとスポークのつなぎ方、名前解決、`production` だけの部品です。
ネットワークは、払い出し、ポリシー、ファイアウォールの穴あけの申請など、多くの仕事の土台になります。
どの設定がどのスタックにあり、何を変えると何が動くかを、コードの場所と合わせて押さえます。

## この章で分かること

- AVNM（Azure Virtual Network Manager）と IPAM で、アドレスと接続をどう管理しているかを説明できる
- スポークの名前解決が、ファイアウォールの有無と AI ワークロード用の VNet で、どう変わるかを説明できる
- ファイアウォール、ルーティング、ゲートウェイ、Bastion、DDoS 保護のコードの場所と、切り替え項目が分かる
- VNet を広げる仕組みと、部品を外す前の切り離しが、なぜ要るかを説明できる
- 共通ルール、予約、DNS の転送ルールなどを変えるとき、どのファイルを変えるかが分かる

前提: LRN-001（全体像と思想）、[LRN-002（管理グループとポリシー）](LRN-002-management-groups-and-policy.md)。主な設計は [DES-005](../design/DES-005-network.md) にあります。

## 1. 全体の地図

まず言葉をそろえます。

| 言葉 | 意味 |
|:--|:--|
| ハブ | リージョンごとに 1 つ、接続用サブスクリプションに置く VNet。基盤の部品（ファイアウォールなど）を置く |
| スポーク | 払い出しが、利用者のサブスクリプションに作る VNet。リージョンごとに 1 つ |
| AVNM | 多くの VNet を、まとめて管理する Azure のサービス。ここではアドレス、接続、経路、拒否ルールを持つ |
| IPAM | AVNM の、アドレスの管理の機能。プールから、重ならないようにアドレスを割り当てる |
| プール | アドレスのまとまり。リージョン → 用途の 2 段 |

```mermaid
flowchart TB
  subgraph CONN[接続用サブスクリプション]
    AVNM[ネットワークの管理<br>AVNM]
    POOL[アドレスのプール]
    HUB[ハブ VNet<br>リージョンごと]
    DNS[Private DNS ゾーン<br>70 個]
    FW[Firewall など<br>production の部品]
  end
  subgraph LZ[払い出したサブスクリプション]
    CORP[corp のスポーク]
    ONL[online のスポーク]
  end
  POOL -. アドレス .-> HUB
  POOL -. アドレス .-> CORP
  POOL -. アドレス .-> ONL
  AVNM -- ピアリング --> CORP
  CORP <--> HUB
  HUB --- FW
  AVNM -- 拒否ルール --> ONL
  CORP -. 名前解決 .-> DNS
```

作るスタックは、次のとおりです。順番は `connectivity` → `policy` → `landing-zones` です（[config/stacks.yaml](../../config/stacks.yaml)）。

| スタック | 作るもの | 主なファイル |
|:--|:--|:--|
| `connectivity` | AVNM、プール、予約、グループ、接続構成、拒否ルール、ハブ VNet、Private DNS ゾーン、`production` の部品 | [stacks/connectivity/](../../stacks/connectivity/main.tf) の `main.tf`、`network-manager.tf`、`dns.tf`、`hub.tf` |
| `policy` | IPAM 以外のアドレスの拒否、ゾーンへのレコードの登録、利用者のゾーンのハブへのリンク、ハブのサブネットの適用除外 | `modules/policy/hub-links.tf`、`modules/policy/hub-exemptions.tf` など |
| `landing-zones` | スポーク VNet、サブネット、経路表、グループへの所属、DNS のリンク、ファイアウォールのルール | [stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf)、`firewall.tf`、`dns.tf` |

名前と ID は、[modules/config](../../modules/config/main.tf) が命名規則から組み立てます。払い出しとポリシーのスタックは、同じ規則で ID を作るので、
接続のスタックの state を読みません。

## 2. ネットワークの管理（AVNM）

AVNM で、次の 4 つを管理します。[ADR-0005](../adr/ADR-0005-network-manager.md) で決めました。

| 機能 | 用途 |
|:--|:--|
| IPAM | VNet のアドレスを、プールから割り当てる |
| 接続構成 | ハブとスポークをつなぐ |
| ルーティング構成 | スポークの既定の経路を、ファイアウォールへ向ける（ファイアウォールがあるときだけ） |
| セキュリティ管理ルール | 組織共通の拒否を、NSG より先に評価させる |

個別のリソースで組むと、スポークが増えるたびに、空いているアドレスを探し、両方向のピアリングを作り、NSG に共通の拒否を入れる作業が要ります。
AVNM なら、スポークを足してもハブ側の設定は変わらず、利用者が NSG を変えても共通の拒否は外れません。

AVNM が管理する範囲は、本番の階層の最上位の管理グループです。

```hcl
  body = {
    properties = {
      description                 = "ハブとスポークの接続、スポークの経路、組織共通の拒否ルール、アドレスのプール"
      networkManagerScopes        = { managementGroups = [local.root_group_id] }
      networkManagerScopeAccesses = ["Connectivity", "Routing", "SecurityAdmin"]
    }
  }
```

（[stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf) の 32〜38 行目）

- `Routing` は、どちらのプロファイルでも入れます。費用はかからず、切り替えのたびに AVNM の本体を変えずに済むからです。
- 管理グループを範囲にするには、その管理グループに `Microsoft.Network` が登録されている必要があります。登録は種まきが行います。

### 構成の反映

AVNM の構成は、作っただけでは効きません。リージョンに反映（`commit`）して、はじめて効きます。

- 反映は「このリージョンで効かせる構成の一覧」を渡す操作で、渡した一覧がそのまま目標の状態になります。
- `azapi_resource_action.commit` が、接続構成とセキュリティ管理の構成を、すべてのリージョンに反映します。構成やルールを変えると、作り直されて反映がやり直されます（`replace_triggered_by`）。
- ルーティング構成は、`routing_commit` が別に反映します（ファイアウォールがあるときだけ）。
- 削除するときは、`uncommit` が空の一覧を反映して、構成を外します。外さないと、構成を消せません。

## 3. アドレスの管理（IPAM）

### 3.1 プールの分け方

アドレスの台帳は、AVNM の IPAM だけです。設定ファイルにも表計算にも、割り当て済みのアドレスは書きません。
設定に書くのは、リージョンごとの範囲（`config/settings.yaml` の `regions.<名前>.address_space`）と、予約だけです。

| プール | 名前 | 範囲の決め方 | この環境の例（東日本） |
|:--|:--|:--|:--|
| リージョン | `ipam-<root_id>-<短縮名>` | `address_space` | `10.10.0.0/16` |
| 基盤用 | `ipam-<root_id>-<短縮名>-platform` | 先頭の 16 分の 1 | `10.10.0.0/20` |
| 払い出し用 | `ipam-<root_id>-<短縮名>-landingzones` | 後ろ半分 | `10.10.128.0/17` |

分け方の式は [modules/config/main.tf](../../modules/config/main.tf) の `ipam_pools` にあります（`cidrsubnet(region.address_space, 4, 0)` と `cidrsubnet(region.address_space, 1, 1)`）。
残り（例では `10.10.16.0/20` から `10.10.127.255` まで）は、用途を足すときのために空けてあります。

VNet を作る側は、プールと大きさだけを書きます。ハブは、基盤用のプールから 1,024 個（/22）を取ります。

```hcl
  body = {
    properties = {
      addressSpace = {
        ipamPoolPrefixAllocations = [{
          numberOfIpAddresses = "1024"
          pool                = { id = azapi_resource.purpose_pool["${each.key}/platform"].id }
        }]
      }
    }
  }
```

（[stacks/connectivity/main.tf](../../stacks/connectivity/main.tf) の 80〜89 行目）

リージョンの範囲は、デプロイした後は変えません。プールに割り当てが残っている間は縮められず、ポータルの申請も変えさせません。

### 3.2 予約

Azure の外（事業所やオンプレミス）で使っている範囲が、リージョンの範囲に入るときは、その範囲を予約して VNet に割り当てないようにします。
予約は `config/settings.yaml` の `reservations` に書き（名前、範囲、使いみち）、`connectivity` スタックが IPAM の静的な割り当て（`staticCidrs`）として作ります。
入れるプールは、範囲から決まります（範囲を含むプールのうち、いちばん狭いもの。`modules/config` の `reservation_pool_ids`）。
この環境には、見本の予約 `onprem-sample`（`10.10.252.0/22`）があり、払い出し用のプールに入ります。

予約を足すのも外すのも、ポータルの申請「アドレスの予約と解放」で行います。だれでも出せます。

### 3.3 プール以外のアドレスを拒否する

`corp` と `online` では、プール以外からアドレスを取った VNet を、ポリシー `Deny-VNet-Without-Ipam` が拒否します。
アドレスを手で書いた VNet、基盤のものではない AVNM のプールから取った VNet、プールのアドレスに手で書いたアドレスを足した VNet が対象です。
利用者は基盤のプールを使う権限を持たないので、VNet は申請で足します。サブネットや NSG の変更は、利用者が自分で行えます。

プールごとの使用量と空き、割り当て済みの VNet は、ポータルの「IP アドレス」で見られます。数字は、開くたびに Azure から読みます。

![IP アドレスの画面で、プールの使い方と空きを見る](../../portal/public/media/addresses.gif)

## 4. ハブとスポーク

### 4.1 ハブ VNet

ハブは、リージョンごとに `rg-<root_id>-network-<短縮名>` の中の `vnet-<root_id>-hub-<短縮名>` です。
`free` では、サブネットのない VNet です。`production` の部品を置くと、その部品のサブネットができます（7.1）。

VNet の本体は、作った後は書き直しません（`ignore_changes = [body, tags]`）。本体を書き直すと、書いていないサブネットが消えるからです。
DDoS 保護プランへの関連付けは、ポリシーが行います。
タグだけは、タグの API で書き続けます（`stacks/connectivity/main.tf` の `hub_tags`）。設定のタグを変えると、本体を書き直さずに、ハブの VNet と GatewaySubnet の経路表に届きます。

### 4.2 つなぎ方

スポークは、払い出しが作り、払い出し先に応じたグループに入れます（静的な所属）。

| グループ | 入れるもの | ハブとの接続 | 組織共通の拒否ルール |
|:--|:--|:--|:--|
| `ng-<root_id>-corp-<短縮名>` | そのリージョンの `corp` の VNet | つなぐ | 掛ける |
| `ng-<root_id>-online-<短縮名>` | そのリージョンの `online` の VNet | つながない | 掛ける |

接続構成 `cc-<root_id>-hub-and-spoke-<短縮名>` は、リージョンごとに、`corp` のグループをハブにつなぎます。

```hcl
      connectivityTopology = "HubAndSpoke"
      hubs = [{
        resourceId   = azapi_resource.hub[each.key].id
        resourceType = "Microsoft.Network/virtualNetworks"
      }]
      appliesToGroups = [{
        networkGroupId    = azapi_resource.spoke_group["${each.key}/corp"].id
        groupConnectivity = "None"
        # ハブにゲートウェイがあれば、スポークから使わせる。
        useHubGateway = local.gateway ? "True" : "False"
        isGlobal      = "False"
      }]
      isGlobal              = "False"
      deleteExistingPeering = "True"
```

（[stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf) の 156〜169 行目）

- スポークどうしは、直接はつなぎません（`groupConnectivity = "None"`）。ほかのリージョンのハブにも、つなぎません。
- ゲートウェイがあると、スポークはハブのゲートウェイを使います（`useHubGateway`）。
- スポークに手で作ったピアリングは、AVNM が消します（`deleteExistingPeering`）。接続は AVNM だけが決めます。
- `sandbox` の VNet は、どのグループにも入れません。

`free` にはファイアウォールがないので、`corp` のスポークはハブにつながっても、インターネットへの出口を持たない閉じたネットワークです。

### 4.3 組織共通の拒否ルール

インターネットから管理用のポートへの接続を、すべてのスポークで拒否します。AVNM のセキュリティ管理ルールなので、利用者が NSG で許可しても、こちらが先に効きます。

```hcl
  # インターネットから受け付けないポート。NSG で許可しても、この拒否が先に効く。
  # 足すときは、ここに足す。優先度は、キーの名前の順に 100 から付ける（rdp、smb、ssh、winrm）。
  denied_from_internet = {
    ssh   = { protocol = "Tcp", ports = ["22"] }
    rdp   = { protocol = "Any", ports = ["3389"] }
    winrm = { protocol = "Tcp", ports = ["5985", "5986"] }
    smb   = { protocol = "Tcp", ports = ["445"] }
  }
```

（[stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf) の 15〜22 行目）

ルールの名前は `deny-<キー>-from-internet` です。優先度は 100 から、キーの名前の順に付きます（Terraform の `keys` は名前順に返します）。どれも拒否のルールなので、順番で結果は変わりません。ハブには掛けません。

### 4.4 スポーク VNet

スポークは、[stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf) が作ります。払い出しの定義には、大きさとサブネットだけを書きます。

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

（`config/landing-zones/sales-portal.yaml` から。申請で書き換わるファイルなので、リンクにも、行番号にもしません。この見本では、`japanwest` に AI ワークロード用の VNet もあります）

| もの | 名前 | 作った後 |
|:--|:--|:--|
| リソースグループ | `rg-<払い出し>-network-<短縮名>` | 基盤が持つ |
| VNet | `vnet-<払い出し>-<短縮名>` | 本体は利用者に任せる。大きさと DNS サーバーは基盤が持つ（`azapi_update_resource.network`）。`corp` でファイアウォールがあれば DNS プロキシ、ほかは Azure の既定 |
| NSG | `nsg-<払い出し>-<短縮名>`（ルールは空）。基盤のサブネットがなくても、VNet ごとに置く | 利用者に任せる |
| サブネット | 定義の `subnets`。IPAM から大きさだけで取り、既定の送信アクセスを無効にする | 利用者に任せる |
| 経路表 | `rt-<払い出し>-<短縮名>`。プロファイルによらず作り、基盤のサブネットに付ける | 付ける経路表は基盤が持つ。経路は利用者が足してよい |
| グループへの所属 | `<払い出し>-<短縮名>` | 基盤が持つ |
| タグ | VNet、NSG、経路表に、設定の `tags` | 基盤が持つ（`azapi_update_resource.tags`。タグだけを書く API で、本体は書き直さない） |

経路表をプロファイルによらず作るのは、`production` だけで作ると、`free` に戻すときに使われている経路表を消せず、apply が止まるからです。
また、経路表のないサブネットは、`free` でもガードレール（`Enforce-GR-Network0` の `Deny-Subnet-Without-Udr`）が拒否します。

グループに入れるのは、VNet の中（サブネット、経路表、DNS のリンク）を作り終えてからです。同時に入れると、AVNM が VNet を変更できず、所属が失敗の状態になりました。
そのため、`azapi_resource.member` の `depends_on` に、それらを並べています。

## 5. VNet を広げる

払い出した VNet は、申請で広げられます（定義の `size` の数を小さくする）。狭めることはできません。[ADR-0046](../adr/ADR-0046-vnet-growth.md) で決めました。

| 仕組み | 内容 |
|:--|:--|
| サブネットの範囲 | 基盤は範囲を計算しない。VNet と同じプールの割り当てとして大きさだけを書き、Azure に選ばせる |
| 広げ方 | `azapi_update_resource.network` が、割り当ての個数を書き換える。Azure は同じ場所で広げるか、離れた範囲を足す（範囲が 2 つ以上になる） |
| 範囲を使うもの | IP グループ（ファイアウォールのルール）と GatewaySubnet の経路は、広げた後のすべての範囲を使う |
| 順番 | VNet を広げてから、サブネットを作る（広げた分に入るサブネットを先に作ると、IPAM が拒否する） |
| ハブとのピアリング | 広げた後に、ハブ側のピアリングを同期する（`azapi_update_resource.hub_peering_sync`）。AVNM はハブ＆スポークのピアリングを同期しない（自動で同期するのは mesh だけ）ので、同期しないと、ハブから広げた分に届かない |

GatewaySubnet の経路は、範囲を「払い出したときの大きさ」の区切りに分けて、1 つずつ書きます。払い出したときの大きさは `terraform_data.network_unit` が覚えます。
`for_each` のキーは plan の時に決まっていなければなりません。区切りで分ければ、数は定義の大きさだけで決まります（/24 で払い出して /22 に広げたら 4 つ）。
分けられなければ、`stacks/landing-zones/firewall.tf` の事前条件（`precondition`）が apply を止めます。

更新の中では、範囲（`addressPrefixes`）を空で送ります（`sensitive_body`）。読み取り専用の割り当て済みの範囲が書き戻されず、範囲だけが残ると、
`Deny-VNet-Without-Ipam` に拒否されるためです。

## 6. 名前解決（DNS）

### 6.1 Private Link 用のゾーン

Private Endpoint の名前解決に使うゾーン（`privatelink.*` など）を、接続用サブスクリプションの `rg-<root_id>-dns-<短縮名>` に 1 組だけ作ります（70 個）。
一覧は [config/private-dns-zones.yaml](../../config/private-dns-zones.yaml) にあり、リージョンの名前が入る 4 つは、主リージョンの分だけを作ります。

- `corp` に作った Private Endpoint のレコードは、ポリシー（`Deploy-Private-DNS-Zones`）が、このゾーンに登録します。
- 一覧は、そのポリシーが登録先にするものと同じにします。実環境テストが一致を確かめるので、ALZ ライブラリを上げてずれたら、この一覧を合わせます。
- ゾーンを作るのは [stacks/connectivity/dns.tf](../../stacks/connectivity/dns.tf) です。

### 6.2 スポークからの引き方

スポークからの名前解決は、ファイアウォールの有無と、AI ワークロード用の VNet かどうかで変わります。

| 場合 | スポークの DNS サーバー | ゾーンのリンク先 |
|:--|:--|:--|
| ファイアウォールがある（`production`）、ふつうの `corp` | そのリージョンのファイアウォールの DNS プロキシ | ハブ（`hub-<短縮名>`） |
| ファイアウォールがない（`free`）、`corp` | Azure の既定 | スポーク（`<払い出し>-<短縮名>`） |
| AI ワークロード用の VNet（`corp`） | Azure の既定（ファイアウォールがあっても） | スポーク |
| `online` | Azure の既定（基盤が書き続ける） | リンクしない |

払い出しの側の条件は、次の 1 行です。

```hcl
  # ファイアウォールがないとき、corp のスポークは、ゾーンに直接リンクして名前を解決する。
  # ゾーンにない名前は、インターネットの DNS に問い合わせる（フォールバック）。
  # AI ワークロード用の VNet は、ファイアウォールがあっても DNS を Azure の既定のままにするので、同じくリンクする。
  dns_links = merge([
    for region, network in local.networks : {
      for zone in module.config.private_dns_zone_names : "${region}/${zone}" => {
        region = region
        zone   = zone
      }
    } if local.corp && (!local.toggles.firewall || network.ai)
  ]...)
```

（[stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf) の 49〜59 行目）

DNS サーバーは、`corp` でも `online` でも、`azapi_update_resource.network` が毎回書きます。利用者が変えても、次の実行で戻ります。
ファイアウォールの IP は、ファイアウォールを読まずに、ハブの範囲から同じ式で出します（7.2）。

### 6.3 インターネットへのフォールバック

ゾーンのリンクでは、インターネットへのフォールバック（`resolutionPolicy = "NxDomainRedirect"`）を有効にします。[ADR-0006](../adr/ADR-0006-dns-internet-fallback.md) で決めました。
`privatelink.*` のゾーンをリンクすると、ゾーンにレコードのない名前は引けなくなります。たとえば、ほかのテナントが Private Endpoint を付けたストレージに、公開の入口でつなごうとすると失敗します。
フォールバックがあれば、ゾーンにない名前を公開の DNS で引き直します。通信の可否は、名前解決ではなくファイアウォールとポリシーで決めます。

代わりに、レコードが登録されていないと名前が公開 IP に引かれ、閉域のつもりで公開の入口へ向かうことがあります。そのため、実環境テストがレコードの登録とプライベート IP への解決を確かめます。

### 6.4 利用者のゾーンと、カスタムのゾーン

利用者のサブスクリプションには、サービスがクラスターやサーバーごとに作るゾーンだけを置けます。[ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.md) で決めました。

| 種類 | 置き場所 | 作る人 | ハブへのリンク |
|:--|:--|:--|:--|
| サービスが作るゾーン（AKS、PostgreSQL、MySQL の、クラスターやサーバーごとの名前） | 利用者のサブスクリプション | サービス | ポリシー `Deploy-Hub-Dns-Link-<短縮名>`（ハブごとに 1 つ。[modules/policy/hub-links.tf](../../modules/policy/hub-links.tf)） |
| カスタムのゾーン（`sales-portal.internal` など） | 接続用サブスクリプションの `rg-<root_id>-dns-custom-<短縮名>` | 払い出しのスタック（[stacks/landing-zones/dns.tf](../../stacks/landing-zones/dns.tf)） | すべてのハブと、その払い出しの VNet |
| ほかのゾーン | 置けない（ポリシー `Deny-Spoke-Dns-Zones` が拒否する） | - | - |

利用者が好きな名前のゾーンをハブにリンクできると、ほかの人の名前やインターネットの名前を、自分のレコードに向け替えられます。それを防ぐためです。
カスタムのゾーンの名前は、`alzkit validate` が確かめます（[src/alzkit/dns.py](../../src/alzkit/dns.py)）。

- 基盤の設定 `custom_dns_suffixes` に書いた末尾の下にする（この環境は `internal`）
- ほかのゾーンと重ならない（上下の関係にある名前も重なりとみなす）
- `privatelink` を含まない

> **やってみよう**: `config/landing-zones/sales-portal.yaml` の `private_dns_zones` の `sales-portal.internal` を `sales-portal.example.com` に変えて、`uv run alzkit validate` を実行します。
> 「名前は、次のどれかの下にしてください: internal」と出て失敗します。確かめたら、`git checkout -- config` で戻します。

### 6.5 DNS Private Resolver

切り替え項目 `dns_private_resolver` で、ハブに DNS Private Resolver（`dnspr-<root_id>-<短縮名>`）を置きます。オンプレミスとの名前解決と、ファイアウォールの DNS プロキシの問い合わせ先に使います。

| 部品 | 内容 |
|:--|:--|
| 受け口 `in`（`snet-dns-in`） | オンプレミスと、ファイアウォールの DNS プロキシが問い合わせる |
| 送り口 `out`（`snet-dns-out`） | 転送ルールに当てはまる名前を、オンプレミスなどの DNS サーバーへ送る |
| 転送ルールセット `dnsfrs-<root_id>-<短縮名>` | `config/settings.yaml` の `dns_forwarding_rules`（名前、ドメイン、DNS サーバー）。すべてのリージョンに同じものを作る。この環境には、まだ書いていない |

`production` の名前解決は、スポーク → ファイアウォールの DNS プロキシ → 受け口 → ハブにリンクしたゾーン、転送ルール、インターネットの順です。

### 6.6 AI ワークロード用の VNet

払い出しの定義の `networks.<リージョン>.ai: true` で、その VNet を AI ワークロード用（Microsoft Foundry の Agent Service を VNet に入れる構成）にします。
[ADR-0045](../adr/ADR-0045-ai-workload-network.md) で決めました。`corp` にだけ置け、大きさは /21 以上です。作った後に切り替えることはできません。

- 基盤が、利用者のサブネットより先に、`snet-agents`（/24）、`snet-mcp`（/26。どちらも `Microsoft.App/environments` に委任）、`snet-pe`（/26）、`snet-gateway`（/27。AI の入口の出口）を作ります（`modules/config` の `ai_network`）。
- DNS サーバーは、ファイアウォールがあっても Azure の既定のままにします。DNS サーバーを `10.0.0.0/8` の中のアドレスにすると、エージェントから名前を引けないことがあるからです（Microsoft の文書の制限）。
- 代わりに、ゾーンに直接リンクし、DNS Private Resolver があれば転送ルールセットにもリンクします（`azapi_resource.forwarding_link`）。
- ファイアウォールがあれば、エージェントが Entra ID にサインインするためのルール（`ai-entra-id`、`ai-identity`）と、ソースコードから作るときに土台のコンテナーを取るためのルール（`ai-code`）を、基盤が払い出しのルールに足します。通信の出口は、ほかの `corp` と同じくファイアウォールです。

## 7. production の部品

ハブに置く `production` だけの部品は、[stacks/connectivity/hub.tf](../../stacks/connectivity/hub.tf) が作ります。どれも切り替え項目で、置くかどうかを決めます。

| 部品 | 切り替え項目 | `free` | `production` |
|:--|:--|:--|:--|
| Azure Firewall とルーティング構成 | `firewall`、`firewall_sku` | なし | `Premium` |
| Bastion | `bastion`、`bastion_sku` | なし | `Premium` |
| DNS Private Resolver | `dns_private_resolver` | なし | あり |
| ExpressRoute ゲートウェイ | `expressroute_gateway` | なし | あり |
| VPN ゲートウェイ | `vpn_gateway` | なし | あり |
| DDoS 保護 | `ddos_protection`（`none`、`ip`、`network`） | `none` | `network` |

費用は大きく、ファイアウォールだけで月に 1,800 ドルを超えます（[DES-005](../design/DES-005-network.md) の 11 章）。

### 7.1 ハブのサブネット

サブネットの範囲は、ハブの範囲（/22）から決まった位置で切り出します。位置は `modules/config` の `hub_subnet_layout` にあり、部品を足しても外しても、ほかのサブネットは動きません。

| サブネット | 大きさ | 位置（東日本の例） | 部品 | NSG |
|:--|:--|:--|:--|:--|
| `AzureFirewallSubnet` | /26 | `10.10.0.0/26` | ファイアウォール | なし |
| `AzureFirewallManagementSubnet` | /26 | `10.10.0.64/26` | ファイアウォールの管理 NIC | なし |
| `GatewaySubnet` | /26 | `10.10.0.128/26` | ゲートウェイ | なし |
| `AzureBastionSubnet` | /26 | `10.10.0.192/26` | Bastion | `nsg-<root_id>-bas-<短縮名>`（Bastion に要る規則） |
| `snet-dns-in`、`snet-dns-out` | /28 | `10.10.1.0/28`、`10.10.1.16/28` | DNS Private Resolver | `nsg-<root_id>-dns-<短縮名>`（既定の規則だけ） |

- 置かない部品のサブネットは作りません。
- ハブのサブネットのアドレスは、IPAM から取りません。IPAM から取ったサブネットは、ゲートウェイ、ファイアウォール、委任したサブネットで使えないためです。ハブの範囲そのものは IPAM から取っています。
- 経路表のないサブネットを拒否するガードレールから、接続用サブスクリプション全体を外してあります（`modules/policy/hub-exemptions.tf` の `hub-subnets-without-route-table`）。部品やリージョンを足す前から外すので、部品を足しても、リージョンを足しても、ハブのサブネットは拒否されません。
- 同じ VNet への操作は、Azure が 1 つずつしか受けません。サブネット、DNS Private Resolver、ファイアウォール、ゲートウェイ、Bastion の順に `depends_on` で並べ、`locks` とやり直しも入れています。

### 7.2 Azure Firewall

ファイアウォール（`afw-<root_id>-<短縮名>`）とポリシー（`afwp-<root_id>-<短縮名>-<SKU の小文字>`）は、リージョンごとに 1 つです。どのポリシーも同じ定義から作ります。

```hcl
    properties = merge(
      {
        sku = { tier = local.toggles.firewall_sku }
        # 脅威インテリジェンスで既知の悪い宛先は、拒否する。
        threatIntelMode = "Deny"
        # スポークの DNS は、ファイアウォールに向ける。ハブにリンクした Private DNS ゾーンを引き、
        # network のルールで名前（FQDN）を使えるようにする。DNS Private Resolver があれば、そこへ問い合わせる。
        dnsSettings = {
          enableProxy = true
          servers     = local.toggles.dns_private_resolver ? [azapi_resource.resolver_inbound[each.key].output.properties.ipConfigurations[0].privateIpAddress] : []
        }
      },
      # 侵入の検知と防止（Premium だけ）。検知したら拒否する。
      local.toggles.firewall_sku == "Premium" ? { intrusionDetection = { mode = "Deny" } } : {},
    )
```

（[stacks/connectivity/hub.tf](../../stacks/connectivity/hub.tf) の 252〜266 行目）

- SKU は `Standard` か `Premium` です。`Basic` は DNS プロキシがないので選べません。
- ポリシーの名前に SKU が入ります。上の SKU のポリシーは、下の SKU のファイアウォールに付けられないからです。SKU を変えると、新しい SKU のポリシーを先に作り、ファイアウォールを切り替えてから、古いポリシーを消します。払い出しごとのルールは、古いポリシーと一緒に消え、同じ実行の払い出しのスタックが作り直すので、その間（最長で 35 分ほど）止まります（[ADR-0049](../adr/ADR-0049-firewall-sku-change.md)）。
- ゾーンは書きません。ゾーンのあるリージョンでは、Azure が使えるゾーンを選んでゾーン冗長に置きます。ゾーンを書くと、容量の制限のあるリージョンで作れません（Japan East で拒否されました）。
- 管理 NIC は、作るときにしか有効にできないので、最初から付けます。既定の経路をオンプレミスへ向けるとき（強制トンネリング）に要ります。
- プライベート IP は、`AzureFirewallSubnet` の 5 番目のアドレス（先頭の 4 つは Azure の予約。東日本の例では `10.10.0.4`）です。払い出しのスタックは、ファイアウォールを読まずに同じ式で出します。ファイアウォールを足す変更の plan では、まだファイアウォールがないからです。作ったファイアウォールの IP が違えば、`postcondition` が apply を止めます。

### 7.3 ルールと台帳

ルールは許可だけを書きます。書いていない通信は、ファイアウォールが拒否します。

| ルールのまとまり | 優先度 | 書く場所 | 変える人 | 作るスタック |
|:--|:--|:--|:--|:--|
| `rcg-<root_id>-common`（共通ルール） | 200 | `config/settings.yaml` の `firewall_rules` | 基盤管理者（申請「ファイアウォールの共通ルール」） | `connectivity` |
| `rcg-lz-<払い出し>`（払い出しのルール） | 20000 | 払い出しの定義の `firewall_rules` | 利用者の申請（ファイアウォールの穴あけ）を基盤管理者が承認 | `landing-zones` |

いまの共通ルールは、どの VM でも要る 7 つだけです。4 つは、基盤のポリシーと Defender が VM に入れるエージェントのため（`azure-monitor`、`guest-configuration`、`attestation`、`defender-for-endpoint`）、3 つは、Windows の更新・ライセンス認証・時刻の同期のため（`windows-update`、`windows-activation`、`time`）です。

```yaml
firewall_rules:
- name: azure-monitor
  description: Azure Monitor エージェントが、ログと性能のデータを送る
  type: network
  protocols:
  - TCP
  addresses:
  - AzureMonitor
  ports:
  - '443'
```

（[config/settings.yaml](../../config/settings.yaml) から。申請で書き換わるファイルなので、行番号では指しません）

- ルールの形は、どちらも同じです（[schemas/firewall-rules.schema.json](../../schemas/firewall-rules.schema.json)）。`application`（名前で宛先を書く。HTTP、HTTPS）と `network`（アドレスか名前。TCP、UDP、ICMP）の 2 種類です。
- Azure の形に直すのは、どちらも [modules/firewall-rules](../../modules/firewall-rules/main.tf) です。
- 共通ルールの送信元を書かなければ、そのリージョンの払い出し用のプールになります。払い出しのルールの送信元は、その払い出しの VNet の範囲を入れた IP グループ `ipg-<払い出し>-<短縮名>` です。
- 1 つのポリシーに置けるルールのまとまりは 90 個までです。共通ルールで 1 つ使うので、ルールを持つ払い出しは、リージョンごとに 89 個までです（[src/alzkit/firewall.py](../../src/alzkit/firewall.py) の `RULE_COLLECTION_GROUP_LIMIT`）。
- 種類と項目の組み合わせ、アドレスとポートの書き方、名前の重なりは、`alzkit validate` が確かめます。ポータルの申請のフォームも同じ規則を使います。

ルールの一覧と状態は、ポータルの「台帳」の「ファイアウォール」で見られます。状態は、ファイアウォールのポリシーにまとまりが入ったか（Resource Graph）から決まります。

| 状態 | 意味 |
|:--|:--|
| 効いている | ファイアウォールのポリシーに入っている |
| 反映待ち | 定義にはあるが、ファイアウォールのポリシーに、まとまりがまだない |
| 削除待ち | 払い出しを取り消した（`removed`）。次の払い出しのパイプラインで消える |
| 効いていない | ファイアウォールのない構成（`free`）。定義には残り、ファイアウォールを置くと効く |

![台帳で、ファイアウォールのルールと適用除外を見る](../../portal/public/media/ledger.gif)

### 7.4 ルーティング

ファイアウォールがあるとき、AVNM のルーティング構成 `rtc-<root_id>` が、`corp` のグループに既定の経路（`0.0.0.0/0` → ファイアウォールのプライベート IP）を配ります。

- 経路表は、スポークのサブネットに付いているものを使います（`routeTableUsageMode = "UseExisting"`）。払い出しが付けた `rt-<払い出し>-<短縮名>` に、AVNM が経路を書き足します。
- BGP の経路は、スポークに伝えません（`disableBgpRoutePropagation`）。オンプレミスへの通信も、ファイアウォールを通します。
- 利用者が宛先 `0.0.0.0/0` の経路を書くと、AVNM はその経路表に自分の経路を入れません（AVNM の決まり）。ファイアウォールを通らなくなるので、利用者のガイドで書かないよう示し、実環境テストが確かめます。
- `online` のスポークには掛けません。

ゲートウェイもあるときは、オンプレミスからスポークへの通信もファイアウォールに通します。接続のスタックが `GatewaySubnet` に経路表 `rt-<root_id>-gateway-<短縮名>` を付け、
払い出しのスタックが、スポークごとの正確なプレフィックスで経路を足します（`stacks/landing-zones/firewall.tf` の `gateway_route`）。AVNM のルーティング構成では、VNet の範囲の変化に追従できないためです。

### 7.5 ゲートウェイ、Bastion、DDoS 保護

| 部品 | 名前 | 内容 |
|:--|:--|:--|
| ExpressRoute ゲートウェイ | `vgw-<root_id>-er-<短縮名>` | ゾーンのあるリージョンでは `ErGw1AZ`、ないリージョンでは `Standard` |
| VPN ゲートウェイ | `vgw-<root_id>-vpn-<短縮名>` | `VpnGw2AZ` か `VpnGw2`。ルートベース、第 2 世代、BGP あり |
| Bastion | `bas-<root_id>-<短縮名>` | ハブに 1 つ。`Basic` 以外では、手元の SSH や RDP の道具からつなげる（`enableTunneling`） |
| DDoS 保護 | `ddos-<root_id>-<主リージョンの短縮名>`（`network` のとき） | `network` はプランを 1 つ作り、VNet への関連付けはポリシー（`Enable-DDoS-VNET`、`Enforce-GR-Network0`）が行う。`ip` はハブのパブリック IP ごとに有効にする |

ゲートウェイの接続（ExpressRoute の回線、オンプレミスの機器）は、相手の情報が要るので、このスタックでは作りません。基盤管理者が作ります（[OPS-003](../operations/OPS-003-operations.md)）。

### 7.6 変え方

部品は、ポータルの「管理」の「基盤の構成を変える」から、プロファイルや項目ごとに申請します（LRN-003 の 12 章）。
すぐに Azure で作るのではなく、承認の後のパイプラインが作ります。費用が大きいので、実環境に常には置きません。形は、ローカルの plan とポリシーの事前判定で確かめ、`production` の構成も数時間だけ実環境に置いて確かめました（DES-005 の 8.9）。
東日本では、ゾーンを指定した Azure Firewall の新しいデプロイが断られます。この基盤はゾーンを書かないので作れます。`production` に切り替える前に、使うリージョンに新しいデプロイの制限がないことを確かめます（OPS-003）。

## 8. 部品を外す前に手放す（切り離し）

部品は、`connectivity` → `policy` → `landing-zones` の順に作り、後のものが前のものを使います。外すときは逆で、使っている側が先に手放さないと、Azure が消すのを断ります。
パイプラインはいつも作る順に動くので、外す部品があるときだけ、使っている側に先に手放させます。[ADR-0047](../adr/ADR-0047-detach-before-removal.md) で決めました。

```mermaid
flowchart LR
  PLAN[plan のジョブ<br>--dry-run で表示] --> POL[detach policy<br>強制をやめる]
  POL --> LZD[detach landing-zones<br>VNet と rcg-lz を外す]
  LZD --> CON[detach connectivity<br>ハブの VNet を外す]
  CON --> APPLY[接続のスタックの apply<br>部品を消す]
```

| 部品 | 使っているもの | 手放す側 | すること |
|:--|:--|:--|:--|
| DDoS 保護プラン | ハブと払い出しの VNet の関連付け | `policy`、`landing-zones`、`connectivity` | 関連付けるポリシーの効果を止めてから、VNet をプランから外す |
| DNS Private Resolver の転送ルールセット | AI ワークロード用の VNet のリンク | `landing-zones` | リンクを消す |
| ファイアウォールのポリシー | 払い出しのルールのまとまり（`rcg-lz-*`） | `landing-zones` | まとまりを消す |
| ゲートウェイ | スポークのピアリングの「ハブのゲートウェイを使う」 | `connectivity` | `useHubGateway` を `False` にした接続を反映し、全リージョンで終わるまで待つ |
| 切り替え項目で外す割り当て（AMBA など） | ポリシーが作り直すもの | `policy` | 強制をやめる（`management` スタックの前） |

- 中身は [src/alzkit/detach.py](../../src/alzkit/detach.py)（`uv run alzkit detach policy|landing-zones|connectivity`）です。それぞれ、そのリソースを作った ID で実行します。
- `.github/workflows/terraform.yaml` の plan のジョブが `--dry-run --github-output` で手放すものを表示し、何かあるときだけ `detach-policy` と `detach-landing-zones` のジョブが動きます。`connectivity` は、接続のスタックの apply のジョブの「Detach hub networks」の手順です。
- 何を手放すかは、切り替え項目と Azure の実際の状態で決まります。外す部品がないとき（ふだん）は何もせず、何度実行しても同じです。
- ポリシーの変更が行き渡るまでは、VNet を外しても付け直されます。60 秒おきに、最大 30 分やり直します。

## 9. 使わないもの: Network Security Perimeter

基盤の PaaS（ワークスペース、ストレージ）は、Network Security Perimeter で囲みません。[ADR-0043](../adr/ADR-0043-no-network-security-perimeter.md) で決めました。
強制のモードでは、Entra ID のログ、すべてのリソースの診断設定、Traffic Analytics、フローログ、書き出しが止まります。移行のモードでは、拒否を何もせず、費用と見る手間だけが増えます。
ストレージは公開アクセスを無効にして共有キーを禁止し、ワークスペースは Entra ID の認証と RBAC で守ります（LRN-003 の 2 章と 8 章）。
払い出したサブスクリプションの PaaS に、利用者が自分で使うことは止めません。
例外は、基盤が払い出しの中に作る AI の一式と Databricks の一式のストレージです。公開の口を使うサービスがあるので、境界で囲み、決めた相手だけを通します
（[modules/encrypted-storage/perimeter.tf](../../modules/encrypted-storage/perimeter.tf)）。

## 10. 変えるときの早見表

| 変えたいこと | 変えるところ | 確かめ方 |
|:--|:--|:--|
| 組織共通の拒否ルールを足す | `stacks/connectivity/network-manager.tf` の `denied_from_internet` | PR の plan |
| 共通のファイアウォールルール | `config/settings.yaml` の `firewall_rules`（申請「ファイアウォールの共通ルール」） | `uv run alzkit validate` |
| 払い出しのファイアウォールルール | 払い出しの定義の `firewall_rules`（穴あけの申請） | 同上、台帳の「ファイアウォール」 |
| アドレスの予約 | `config/settings.yaml` の `reservations`（申請「アドレスの予約と解放」） | 同上、ポータルの「IP アドレス」 |
| VNet の大きさ、サブネット | 払い出しの定義の `networks`（申請「VNet の払い出しと拡張」） | 同上 |
| カスタムの DNS ゾーン | 払い出しの定義の `private_dns_zones` | 同上、台帳の「DNS ゾーン」 |
| DNS の転送ルール | `config/settings.yaml` の `dns_forwarding_rules` | 同上 |
| Private Link 用のゾーンの一覧 | `config/private-dns-zones.yaml` | `uv run alzkit validate --strict`、実環境テスト |
| `production` の部品 | 切り替え項目（ポータルの「基盤の構成を変える」） | PR の plan、手放すものの表示 |

実環境テストは [tests/spec/test_connectivity.py](../../tests/spec/test_connectivity.py) と [tests/spec/test_landing_zones.py](../../tests/spec/test_landing_zones.py) です。

## 確かめよう

```quiz
? 払い出したスポークのアドレスは、どこで決まりますか。
- 払い出しの定義に書いたアドレス
+ AVNM の IPAM が、払い出し用のプールから、定義に書いた大きさで割り当てる
- 基盤管理者が表計算の台帳を見て決める
> ADR-0005 のとおり、アドレスの台帳は IPAM だけです。定義には大きさだけを書きます。
> プール以外から取った VNet は、Deny-VNet-Without-Ipam が拒否します。
```

```quiz
? production で、ふつうの corp のスポークの名前は、どう引かれますか。
+ VNet の DNS がファイアウォールの DNS プロキシを向き、ハブにリンクしたゾーンで引く
- スポークに直接リンクしたゾーンで、Azure の既定の DNS が引く
- 利用者が設定したオンプレミスの DNS サーバーで引く
> ファイアウォールがあるときは、払い出しが VNet の DNS をファイアウォールのプライベート IP に向け、ゾーンはハブにリンクします。
> 直接リンクするのは、ファイアウォールがない構成と、AI ワークロード用の VNet です。
```

```quiz
? AI ワークロード用の VNet で、ファイアウォールがあっても DNS を Azure の既定のままにするのは、なぜですか。
- AI のサービスは、名前解決を使わないから
+ DNS サーバーを 10.0.0.0/8 の中のアドレスにすると、エージェントから名前を引けないことがあるから
- ファイアウォールの DNS プロキシは、AI のサービスを拒否するから
> ADR-0045 のとおり、Microsoft の文書にある制限です。代わりに、ゾーンと転送ルールセットに直接リンクします。
> 通信の出口は、ほかの corp と同じく、経路表でファイアウォールを通ります。
```

```quiz
? GatewaySubnet の経路を、VNet の範囲ごとではなく、払い出したときの大きさの区切りで書くのは、なぜですか。
- 経路表に書ける経路の数を減らすため
- Azure が、範囲ごとの経路を受け付けないため
+ for_each のキーは plan の時に決まっていなければならず、区切りの数なら定義の大きさだけで決まるため
> 広げた後に範囲がいくつになるかは Azure が決めるので、plan の時には分かりません（ADR-0046）。
> 区切りで分けられないときは、事前条件が apply を止めます。
```

```quiz
? production から free に戻すとき、接続のスタックの apply の前に何が動きますか。
- 何も動かない。接続のスタックが部品を消せば、使っている側は一緒に消える
+ 使っている側（policy、landing-zones、connectivity）が、部品を手放す切り離しが動く
- 払い出しのスタックが、先にすべての VNet を消す
> ADR-0047 のとおりです。DDoS 保護プランは関連付いた VNet があると消せず、ゲートウェイも使っているピアリングがあると消せないことがあります。
> plan のジョブが --dry-run で手放すものを表示し、あるときだけ動きます。
```

## まとめ

- ネットワークの中心は AVNM です。IPAM がアドレスを配り、接続構成が `corp` をハブにつなぎ、セキュリティ管理ルールが全スポークに共通の拒否を掛けます。
- アドレスの台帳は IPAM だけです。定義には大きさだけを書き、プール以外のアドレスはポリシーが拒否します。VNet は申請で広げられます。
- 名前解決は、ファイアウォールがあれば DNS プロキシとハブのリンク、なければスポークのリンクです。AI ワークロード用の VNet は、いつも直接リンクです。
- ファイアウォール、ルーティング、ゲートウェイ、Bastion、DNS Private Resolver、DDoS 保護は `production` の部品で、`stacks/connectivity/hub.tf` にあります。
- 部品を外すときは、使っている側が先に手放す切り離しが、パイプラインの中で動きます。

払い出しの流れは LRN-005（払い出しとチーム）、パイプラインの中身は LRN-006（パイプラインと ID）で扱います。

## もっと詳しく

- [DES-005 詳細設計書（ネットワーク）](../design/DES-005-network.md): この章の主な設計。アドレス、接続、DNS、部品、費用、一時的なエラーへの対処
- [ADR-0005](../adr/ADR-0005-network-manager.md): ネットワークを AVNM で管理する判断
- [ADR-0006](../adr/ADR-0006-dns-internet-fallback.md): Private DNS のインターネットへのフォールバック
- [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.md): 利用者のサブスクリプションに置けるゾーンと、カスタムのゾーン
- [ADR-0043](../adr/ADR-0043-no-network-security-perimeter.md): 基盤の PaaS を Network Security Perimeter で囲まない判断
- [ADR-0045](../adr/ADR-0045-ai-workload-network.md): AI ワークロード用の VNet の DNS とサブネット
- [ADR-0046](../adr/ADR-0046-vnet-growth.md): サブネットの範囲を IPAM に選ばせ、VNet を広げられるようにした判断
- [ADR-0047](../adr/ADR-0047-detach-before-removal.md): 部品を外す前に、使っている側から手放す
- [DES-006 詳細設計書（払い出し）](../design/DES-006-vending.md): スポーク VNet、ファイアウォールのルール、AI ワークロード用の VNet の払い出し（7 章）
- [DES-007 詳細設計書（ポータル）](../design/DES-007-portal.md): IP アドレスの画面と台帳（9.3、9.6）
- [OPS-003](../operations/OPS-003-operations.md): ゲートウェイの接続など、ふだんの運用
