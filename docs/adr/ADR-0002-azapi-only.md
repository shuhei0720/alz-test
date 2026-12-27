---
id: ADR-0002
title: Terraform のプロバイダーは azapi だけを使う
status: approved
updated: 2026-12-19
---

# ADR-0002: Terraform のプロバイダーは azapi だけを使う

## 状況

Azure のリソースを Terraform で作る方法には、`azurerm`、`azapi`、Azure Verified Modules（AVM）がある。
複数を混ぜると、同じ種類のリソースでも書き方、再試行の挙動、対応している API のバージョンが揃わない。

## 決定

- リソースの作成と読み取りは `azapi` だけで行う。
- 例外は `alz` プロバイダー。ALZ のポリシーライブラリを読むデータソースとしてだけ使う。リソースは作らせない。
- もう 1 つの例外は `msgraph` プロバイダー（Microsoft 製）。Entra ID のオブジェクト（チームのグループ、アプリの登録）を
  作り、読むためだけに使う（[ADR-0038](ADR-0038-teams-in-entra.md)）。Azure のリソースには使わない。
- さらに 1 つの例外は `fabric` プロバイダー（Microsoft 製）。Microsoft Fabric のワークスペースと、その権限を作るためだけに使う
  （[ADR-0054](ADR-0054-data-service.md)）。Fabric の容量は Azure のリソースなので、`azapi` で作る。
- 最後の例外は `databricks` プロバイダー（Databricks 公式）。Databricks の中の設定（データの場所、権限、計算、通信の決まり）を
  作るためだけに使う（[ADR-0055](ADR-0055-databricks-service.md)）。ワークスペースは `azapi` で作る。
- AVM などの外部モジュールは使わない。

## 理由

- Azure Resource Manager の API をそのまま書くので、新しい機能（AVNM の IPAM など）をプロバイダーの対応を待たずに使える。
- 再試行の条件をリソースごとに指定できる。1 回の apply で完了させやすい。
- ALZ のライブラリは、定義の継承と上書きを解決する処理が要る。自作すると ALZ の更新に追従できなくなるので、`alz` に任せる。

## 受け入れること

- API のバージョンと本文の形を自分で管理する。バージョンは定期的に見直す。
- `azapi` で作れないもの（Entra ID のオブジェクト）は、`msgraph` で作る。`msgraph` は `azapi` と同じく API をそのまま書くので、
  本文の形と再試行の条件は、同じ考え方で扱う。種まきが作るもの（ポータルのサインイン用のアプリの登録）は、
  Terraform の外で Microsoft Graph を呼んで作る。
