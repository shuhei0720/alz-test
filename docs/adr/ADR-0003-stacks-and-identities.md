---
id: ADR-0003
title: スタック、state、ID を信頼境界ごとに分ける
status: approved
updated: 2026-12-29
---

# ADR-0003: スタック、state、ID を信頼境界ごとに分ける

## 状況

基盤全体を 1 つの state と 1 つの ID で扱うと、次の問題が起きる。

- ファイアウォールルール 1 行の変更でも、全リソースの plan が走る。失敗すると全体が止まる。
- CI の ID が、テナント全体の所有者に相当する権限を持ち続ける。PR のワークフローから同じ ID を使えると、承認の前に権限を使える。

## 決定

- state をスタックごとに分ける。スタックの一覧は[基本設計書](../design/DES-001-architecture.md)の 4 章にある。
- plan 用の ID（読み取り）と apply 用の ID を分ける。PR では plan 用だけを使う。
- apply 用の ID を、ガバナンス、管理・セキュリティ、接続、チーム（Entra ID）、払い出し、予約の購入、ポータルの境界ごとに分ける。
  ガバナンスのうち、管理グループの階層は bootstrap の ID が、ポリシーは governance の ID が扱う
  （[ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.md) で改めた）。
- apply 用の ID は、`main` の内容で動く apply のジョブからしか使えないようにする
  （[ADR-0034](ADR-0034-apply-identities-trust-only-main.md) で改めた。GitHub の環境の承認者は、設定してもしなくてもよい）。
- スタック間で state を読まない。値は命名規則から組み立てるか、実環境から読む。

## 理由

- 変更の影響と、失敗したときの被害を、スタックの中に閉じ込められる。
- 1 つの ID が乗っ取られても、その境界の外には手が届かない。
- ほかのスタックの state を読むと、読む側の ID に相手の state 全体の読み取り権限が要る。state には機密になりうる値が入る。

## 受け入れること

- スタックをまたぐ変更は、複数回の apply になる。順序はワークフローで決める。
- ロール割り当てを作れる ID（bootstrap、governance）は、それ自体が権限昇格の経路になる。
  割り当てられるロールを条件で絞るが、なくすことはできない。bootstrap は、サブスクリプションを
  管理グループの間で動かすために、基盤の最上位の管理グループで条件のない権限を持つ
  （[ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.md)）。
- management と connectivity は、受け持つ基盤用サブスクリプションの所有者にする（条件は付けない）。Defender for Cloud の
  保護を有効にするのに要る（[ADR-0016](ADR-0016-defender-for-cloud.md)）。それぞれのサブスクリプションの外には手が届かない。
- 命名規則を変えると、それを前提にしたスタックがすべて影響を受ける。
