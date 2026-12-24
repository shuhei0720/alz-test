---
id: ADR-0040
title: Microsoft Sentinel は、セキュリティ用サブスクリプションの専用のワークスペースで有効にし、費用の掛からないログと Entra ID のログだけを入れる
status: approved
updated: 2026-12-21
---

# ADR-0040: Microsoft Sentinel は、セキュリティ用サブスクリプションの専用のワークスペースで有効にし、費用の掛からないログと Entra ID のログだけを入れる

## 状況

`production` では、Microsoft Sentinel でセキュリティの監視をする（[要件定義書](../requirements/REQ-001-requirements.md) の FR-SEC-01）。
`free` では使わない（切り替え項目 `sentinel`）。

- Sentinel の料金は、有効にしたワークスペースに取り込んだ量の**すべて**に掛かる。運用ログのワークスペースで
  有効にすると、仮想マシンの性能や診断ログなど、セキュリティの監視に使わないログにも Sentinel の料金が掛かる。
- アクティビティログと、Defender for Cloud のアラートは、Sentinel でも取り込みに費用が掛からない。
- Sentinel を使い始める組織は、Defender ポータルで使う（Azure ポータルの Sentinel は、Defender ポータルへ移る）。
  Defender ポータルでは、Defender for Cloud のアラートは Defender XDR の統合で届き、ワークスペースのデータ コネクタは要らない。
- 運用ログのワークスペースは、基盤管理者と利用者の調査に使う（リソースの権限で読む）。セキュリティの監視は、
  セキュリティの担当が別の権限で行う。

## 決定

- Sentinel は、セキュリティ用サブスクリプションの専用のワークスペース `law-<root_id>-sentinel-<リージョン>`
  （リソースグループ `rg-<root_id>-security-<リージョン>`）で有効にする。作るのは `management` スタック。
- 入れるログは、次のものだけにする。

| ログ | 送る仕組み | Sentinel の取り込みの費用 |
|:--|:--|:--|
| アクティビティログ（すべてのサブスクリプション） | サブスクリプションごとの診断設定 `to-law-<root_id>-sentinel-<リージョン>`（`modules/subscription-settings`） | なし |
| 管理グループでの操作の記録 | 管理グループごとの診断設定（同じ名前） | なし |
| Entra ID の監査ログとサインインログ | テナント全体の診断設定（同じ名前）。`management` スタックが置く | あり |
| Defender for Cloud のアラート | Defender ポータルの統合（ワークスペースには入れない） | なし |

- 運用ログのワークスペースへ送る設定は、そのまま残す。Sentinel を無効にしても、運用ログの調査には影響しない。
- 分析用の保持は 90 日にする。Sentinel を有効にしたワークスペースでは、90 日まで保持の費用が掛からない。
  長期保管は、運用ログのワークスペース（365 日）で行う。
- 分析ルールは、Sentinel を有効にしたときに Azure が置くもの（Fusion）から始める。ほかのルールとコンテンツ ハブの
  ソリューションは、Defender ポータルで、セキュリティの担当が選ぶ（Terraform では持たない）。

## 結果

- `free` では、何も作らない。`production` では、Sentinel の料金は Entra ID のログの量だけで決まる。
- Sentinel を有効にしたあとは、Defender ポータルで、ワークスペースを接続する（[OPS-001](../operations/OPS-001-initial-setup.md)）。
  Entra ID のログを送る設定は、同じデプロイで置かれる（はじめは種まきが置いていたが、2026-12-24 に `management` スタックへ移した。
  送り先ができた後にもう一度種まきをする手間と、忘れたときの抜けを、なくすため）。
- Sentinel を無効にすると、ワークスペースと、送る設定（サブスクリプション、管理グループ、Entra ID）を消す。

## 検討した案

| 案 | 採らなかった理由 |
|:--|:--|
| 運用ログのワークスペースで Sentinel を有効にする | 運用のログ（性能、診断ログ）にも Sentinel の料金が掛かる |
| Defender for Cloud のデータ コネクタ（サブスクリプションごと、テナント単位）を置く | Defender ポータルでは、アラートが Defender XDR から届くので要らない。置くと同じアラートが二重に入る |
| 分析ルールを Terraform で持つ | テンプレートはコンテンツ ハブのソリューションの版に結び付き、更新に追い付けない。選ぶのはセキュリティの担当 |
