---
id: ADR-0008
title: Terraform 以外のコードは Python で書く
status: approved
updated: 2026-12-29
---

# ADR-0008: Terraform 以外のコードは Python で書く

## 状況

Terraform のほかに、設定の検証、plan の検査、実環境テスト、申請を設定ファイルに変換する処理、ポータルが要る。
言語を分けると、設定の読み方や切り替え項目の解決を、言語の数だけ実装することになる。

## 決定

Terraform とポータルの画面のほかは、Python で書く。共通の処理は `src/alzkit` に置き、テスト、CI、ポータルから使う。

- パッケージと仮想環境の管理は `uv`。依存のバージョンは `uv.lock` で固定する。
- 書式と lint は `ruff`、テストは `pytest`。
- ポータルの API は FastAPI で作る。画面だけは TypeScript（React）で作る（[ADR-0031](ADR-0031-portal-on-container-apps.md)
  で改めた。はじめは、サーバー側のテンプレートで作り、JavaScript のビルドを持たないことにしていた）。
- plan の検査も pytest で書く。ポリシー専用の言語（OPA など）は使わない。

## 理由

- 設定の読み方と検証が 1 か所になる。ポータルのフォームの検証と CI の検証が、同じコードになる。
- 保守する人が読む言語が、ポータルの画面のほかは、Terraform と Python の 2 つで済む。

## 受け入れること

- 切り替え項目の解決だけは、Terraform 側にも実装が要る（[ADR-0004](ADR-0004-yaml-and-profiles.md)）。
- ポータルの画面のために、言語が 1 つ増える（TypeScript）。画面は表示だけを受け持ち、決まりは Python に置く。
