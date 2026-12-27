---
id: ADR-0045
title: AI ワークロード用の VNet は、DNS を Azure の既定に残し、ゾーンとルールセットに直接リンクする
status: approved
updated: 2026-12-27
---

# ADR-0045: AI ワークロード用の VNet は、DNS を Azure の既定に残し、ゾーンとルールセットに直接リンクする

## 状況

要件の FR-VND-06 は、AI ワークロード用の種別（/21 以上の VNet、エージェント用と MCP サーバー用のサブネット、
DNS Private Resolver のルールセットのリンク）を求める。対象は、Microsoft Foundry の Agent Service を、
利用者の VNet に入れて使う構成（標準のセットアップ、プライベートネットワーク）。

Learn（Foundry Agent Service の仮想ネットワーク、2026-12 に確認）にある決まり。

| 決まり | 内容 |
|:--|:--|
| エージェントのサブネット | /27 以上（本番の負荷なら /24 を推奨）。`Microsoft.App/environments` に委任する。Foundry のリソースごとに専用。Foundry と同じリージョン、同じサブスクリプション |
| DNS | VNet の DNS サーバーを、`10.0.0.0/8` の中のカスタムのアドレスにすると、エージェントから名前を引けないことがある |
| Private DNS ゾーン | `privatelink.cognitiveservices.azure.com`、`privatelink.openai.azure.com`、`privatelink.services.ai.azure.com`、`privatelink.search.windows.net`、`privatelink.documents.azure.com`、`privatelink.blob.core.windows.net` を引けること |
| ファイアウォール | エージェントのサブネットから、`login.microsoftonline.com`、`<リージョン>.login.microsoft.com`、`control-<リージョン>.identity.azure.net`、サービスタグ `AzureActiveDirectory` へ通す。TLS の検査はしない |

この基盤の `corp` の VNet は、ファイアウォールがある構成（`production`）では、DNS サーバーをファイアウォールの
DNS プロキシに向ける（[DES-006](../design/DES-006-vending.md) の 7.1）。DNS プロキシのアドレスはハブの範囲、
つまり `10.0.0.0/8` の中にあるので、上の DNS の決まりに当たる。

## 決定

- 払い出しの定義の `networks.<リージョン>.ai: true` で、その VNet を AI ワークロード用にする。`corp` にだけ置け、大きさは /21 以上。
  作った後に、AI ワークロード用に変えたり、戻したりはできない（検査とポータルの申請が止める）。
- 基盤が、利用者のサブネットより前に、次のサブネットを作る（`alzkit.naming.AI_NETWORK`）。

  | サブネット | 大きさ | 委任 |
  |:--|:--|:--|
  | `snet-agents` | /24 | `Microsoft.App/environments`（Agent Service） |
  | `snet-mcp` | /26 | `Microsoft.App/environments`（MCP サーバーを置く Container Apps の環境） |
  | `snet-pe` | /26 | なし（Foundry、AI Search、Cosmos DB、ストレージなどのプライベートエンドポイント） |
  | `snet-gateway` | /27 | `Microsoft.Web/serverFarms`（AI の入口の API Management から、閉域の Foundry への出口） |

- AI ワークロード用の VNet の DNS サーバーは、ファイアウォールがあっても Azure の既定（168.63.129.16）のままにする。
  名前は、次の 2 つで引けるようにする。
  - 基盤の Private DNS ゾーン（すべて）に、VNet を直接リンクする（ファイアウォールのない構成の `corp` と同じ）。
  - DNS Private Resolver があるとき、そのリージョンの転送ルールセット `dnsfrs-<root_id>-<短縮名>` に、VNet をリンクする。
    オンプレミスの名前（`dns_forwarding_rules`）も、ハブを通らずに引ける。
- ファイアウォールがあるとき、Learn の宛先を通すルール（`ai-entra-id`、`ai-identity`）を、その払い出しのルールのまとまりに基盤が足す。
  利用者は、同じ名前のルールを書けない。通信そのものは、ほかの `corp` と同じく、経路表でファイアウォールを通る。

## 理由

- DNS をファイアウォールに向けたままにすると、エージェントが名前を引けないことがある（Microsoft の文書にある制限）。
  直すために、ハブや DNS プロキシのアドレスを `10.0.0.0/8` の外へ移すと、すべてのリージョンの設計が変わる。
- ゾーンへの直接のリンクと、ルールセットのリンクは、どちらも Azure の既定の DNS で効く。DNS プロキシを通らないのは名前の解決だけで、
  通信の出口はファイアウォールのまま（経路表）なので、宛先の制限は変わらない。
- サブネットの大きさと委任は、Microsoft の推奨に合わせ、基盤が作る。DNS の向きも変わるので、種別は作るときに決める
  （サブネットの範囲は IPAM が選ぶ。[ADR-0046](ADR-0046-vnet-growth.md)）。

## 受け入れること

- AI ワークロード用の VNet の名前の解決は、ファイアウォールの DNS のログに出ない（ゾーンへのリンクと、ルールセットのリンクで引く）。
  通信は、ファイアウォールのログに出る。
- 利用者が、DNS サーバーを自分で変えても、次の実行で基盤が既定に戻す（ほかの `corp` と同じく、基盤が書き続ける）。
- `ai: true` だけでは、できるのはネットワークの器まで。Foundry のリソース、AI Search、Cosmos DB、ストレージ、
  プライベートエンドポイントは、利用者が自分で作るか、AI の一式を申請して基盤に作らせる（[ADR-0053](ADR-0053-ai-service.md)）。

## 検討した案

| 案 | 採らなかった理由 |
|:--|:--|
| ほかの `corp` と同じく、DNS をファイアウォールの DNS プロキシに向ける | Microsoft の文書にある制限に当たる。確かめられても、文書が直るまでは、いつ壊れるか分からない |
| AI ワークロード用に、別のハブを作る | ハブの部品（ファイアウォール、ゲートウェイ、DNS Private Resolver）が、リージョンごとに 2 組になる。費用が倍になる |
| サブネットを、利用者が自分で作る | 委任と大きさを間違えやすい。ポリシーが、経路表と NSG のないサブネットを拒否するので、作る手順も増える |
| `online` にも置けるようにする | `online` はハブにつながらず、ゾーンのリンクもない。Private Link を引けないので、標準のセットアップの前提に合わない |
