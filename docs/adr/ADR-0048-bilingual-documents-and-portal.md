---
id: ADR-0048
title: 文書とポータルを、日本語と英語の 2 つの言語で提供する
status: approved
updated: 2026-12-20
---

# ADR-0048: 文書とポータルを、日本語と英語の 2 つの言語で提供する

## 状況

リポジトリを公開し、MIT ライセンスのオープンソースにした。日本語を読まない人も、文書を読み、ポータルを使う。
一方で、文書（64 本、約 1 万行）とポータルの画面は日本語で書いてきた。訳を一度作るだけでは、日本語の文書を
変えるたびに英語が古くなり、どちらが正しいか分からなくなる（[ADR-0013](ADR-0013-documentation.md) が避けたかったこと）。

## 決定

### 文書

- **正本は日本語**。英語版は訳として、同じディレクトリに `<元の名前>.en.md` で置く
  （例: `ADR-0013-documentation.md` と `ADR-0013-documentation.en.md`）。ID は同じ。
- 英語版の見出し情報に、訳したときの日本語の本文のハッシュ（`source_hash`）を書く。ハッシュは、見出し情報と
  自動生成ブロックの中身を除いた本文から作る（日付や生成した表が変わっただけでは、古くならない）。
- `uv run alzkit docs check` が確かめること:
  - 英語版の ID、状態、後継の文書が、日本語版と同じ
  - 英語版から、英語版のある文書へは、英語版にリンクしている
  - 英語版がない日本語の文書（**失敗**にする）
  - 訳が古い文書（`source_hash` が日本語の本文と合わない）。**失敗にはせず**、一覧を出す
- 訳を直したら、`uv run alzkit docs translated <英語版のファイル>` でハッシュを書き直す。
- 週 1 回の更新の確認（`.github/workflows/updates.yaml`）が、古い訳を `translations` の Issue にまとめる。
  なくなると閉じる。
- ポータルは、英語の表示では英語版を出す。訳が古いときは、そのことと、日本語版へのリンクを、本文の上に出す。
- 自動生成ブロック（文書一覧、切り替え項目、要件とテストの対応）は、言語ごとに生成する。
- リポジトリの直下の文書（README、CONTRIBUTING、SECURITY、MAINTAINING）は、GitHub の慣習に合わせて
  英語を `<名前>.md`、日本語を `<名前>.ja.md` にする。数が少なく、変わることも少ないので、ハッシュでは追わず、
  同じ PR で両方を直す。

### ポータル

- 画面の文言は、言語ごとの辞書に置く（画面ごとに `defineText` で置く。仕組みは `portal/src/i18n.tsx`）。
  英語の辞書は日本語の辞書と同じ形でなければ型の検査（`tsc`）が通らないので、訳し漏れはビルドで分かる。
- 言語は、利用者が画面で選ぶ（ブラウザーに覚えておく）。選んでいなければ、ブラウザーの言語が日本語なら日本語、
  それ以外は英語。
- API が返す文言（エラー、状態の説明、お知らせ）は、画面が送る `Accept-Language` で選ぶ。日本語と英語で
  同じ鍵がそろっていることを、単体テストで確かめる。
- エージェントは、利用者の言語で答える。
- 利用者のデータ（申請の中身、名前、Azure から読んだ値）は訳さない。
- 画面を通したテスト（`tests/e2e`）は、主な流れを両方の言語で動かす。英語の表示に、利用者のデータ以外の
  日本語が残っていないことも確かめる。
- 紹介ページと学習資料も、両方の言語で作る。画面の動画は、それぞれの言語の画面で撮る。

### 用語の訳

文書と画面で、同じ言葉は同じ訳にする。新しい言葉を訳したら、ここに足す。

| 日本語 | 英語 |
|:--|:--|
| 基盤 | platform |
| 基盤管理者 | platform administrator |
| 利用者 | user |
| ランディングゾーン | landing zone |
| 払い出し | vending（サブスクリプションの払い出しは subscription vending） |
| 払い出しの定義 | landing zone definition |
| 申請 / 承認 / 差し戻し / 取り下げ | request / approve / reject / withdraw |
| 常設部分 | always-on part |
| 制御用サブスクリプション | control plane subscription |
| 種まき | seeding（コマンドは `alzkit seed`） |
| スタック | stack |
| 検証用の階層（カナリア） | canary hierarchy |
| 管理グループ | management group |
| ガードレール | guardrail |
| 適用除外 | exemption（ポリシーの適用除外は policy exemption） |
| 拒否 / 監査 | deny / audit |
| 準拠 | compliance |
| 推奨事項 | recommendations |
| 切り替え項目 / プロファイル | toggle / profile |
| 台帳 | ledger |
| お知らせ | notices |
| 定期通知 | scheduled notifications |
| 構成図 | architecture diagram |
| 相談（エージェント） | advice |
| 構成の相談 / 問い合わせ / 管理者の調査 | configuration advice / questions / administrator investigation |
| 費用の配賦 | cost allocation |
| ハブ / スポーク | hub / spoke |
| 経路表 | route table |
| 不変ストレージ | immutable storage |
| デプロイ / 削除（基盤全体） | deploy / destroy |
| 切り離し | detach |
| 実環境での確認・実環境テスト（tests/spec） | live spec（実環境で確かめた は verified live） |
| 部品（production の部品） | part（production parts） |
| 基盤の設定（画面） | Platform settings |
| 構成図の状態: 削除中 / デプロイ中 / 失敗 / 差分あり / 正常 / 未デプロイ | Destroying / Deploying / Failed / Drifted / Healthy / Not deployed |
| 修復用の ID | remediation identity |
| 見積もり / 概算 | quote / estimate |
| ファイアウォールの穴あけ（の申請） | firewall opening (request) |
| 通し確認 | end-to-end check |
| 模擬利用者 / 見本のデータ | mock users / sample data |
| チーム / チームの管理者 | team / team administrator |
| 予約 / 節約プラン | reservation / savings plan |
| 見出し情報 / 自動生成ブロック | front matter / generated block |
| 作成中 / 承認済み / 廃止 | Draft / Approved / Superseded |
| 学習資料 / 確かめの問題 | course / quiz |
| 予約のカタログ / 料金メーター / 支払い方法 | reservation catalog / price meter / billing plan |
| 基盤用のプール / 払い出し用のプール | platform pool / landing zone pool |
| 週の枠 / 短い枠（AI の利用の上限） | weekly limit / limit for the short window |

### 変えないもの

- コードのコメント、コミットメッセージ、申請から作る PR の本文は、日本語のまま（リポジトリの言語）。
- 定期通知のメールは、基盤の言語（日本語）で送る。

## 理由

- 正本を 1 つにすれば、どちらが正しいかで迷わない。設計の議論は日本語で行っているので、日本語を正本にする。
- 訳が古いことを機械で見つけられれば、日本語の文書を直す人が、英語を同時に直さなくてもよい。
  訳がないことは見つけたらすぐ直せるので失敗にし、古いことは後で直せばよいので知らせにとどめる。
- 画面の文言を型で縛れば、訳し漏れが本番に出ない。英語の画面に日本語が残っていないことは、画面を通した
  テストでしか分からないので、そこで確かめる。

## 受け入れること

- 文書を変えると、英語版の更新が後から要る。週 1 回の Issue で、溜まらないようにする。
- 訳が古い間、英語の読者は古い内容を読む。ポータルは、そのことを本文の上に出す。

## 検討した代案

- **英語を正本にする**: 設計の議論と運用が日本語なので、正本を書く人の負担が大きい。採らない。
- **機械翻訳をその場で出す**: 用語（管理グループ、払い出し、適用除外など）がぶれ、表や手順が崩れる。
  訳をレビューできない。採らない。
- **翻訳管理のサービスを使う**: 64 本の規模では、仕組みのほうが重い。費用もかかる。採らない。
- **画面の文言に、汎用の国際化ライブラリを使う**: 2 つの言語と、型で縛る辞書だけで足りる。依存を増やさない。
