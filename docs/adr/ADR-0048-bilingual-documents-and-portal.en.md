---
id: ADR-0048
title: Provide the documents and the portal in two languages, Japanese and English
status: approved
updated: 2026-12-20
source_hash: "bdc54b6c639e"
---

# ADR-0048: Provide the documents and the portal in two languages, Japanese and English

## Context

The repository was made public as MIT-licensed open source. People who do not read Japanese also read the documents
and use the portal.
On the other hand, the documents (64 of them, about 10,000 lines) and the portal screens have been written in
Japanese. If a translation is made only once, the English goes out of date every time a Japanese document changes,
and nobody knows which one is right (what [ADR-0013](ADR-0013-documentation.en.md) wanted to avoid).

## Decision

### Documents

- **The Japanese version is the source of truth**. The English version is a translation, placed in the same
  directory as `<original name>.en.md`
  (for example, `ADR-0013-documentation.md` and `ADR-0013-documentation.en.md`). The ID is the same.
- The front matter of the English version holds a hash of the Japanese body at the time of translation
  (`source_hash`). The hash is made from the body without the front matter and without the contents of generated
  blocks (a change of a date or of a generated table alone does not make the translation out of date).
- What `uv run alzkit docs check` checks:
  - The English version has the same ID, status and successor document as the Japanese version
  - From the English version, links to documents that have an English version point to the English version
  - Japanese documents without an English version (these are **failures**)
  - Out-of-date translations (`source_hash` does not match the Japanese body). These are **not failures**; a list is
    shown
- After fixing a translation, rewrite the hash with `uv run alzkit docs translated <English file>`.
- The weekly update check (`.github/workflows/updates.yaml`) collects out-of-date translations in a `translations`
  Issue.
  When there are none left, the Issue is closed.
- When the portal is shown in English, it shows the English version. When the translation is out of date, it shows
  that, and a link to the Japanese version, above the body.
- Generated blocks (the document list, the toggles, the mapping of requirements to tests) are generated for each
  language.
- For the documents at the root of the repository (README, CONTRIBUTING, SECURITY, MAINTAINING), following GitHub
  conventions, English is `<name>.md` and Japanese is `<name>.ja.md`. They are few and rarely change, so they are not
  tracked by hash; both are fixed in the same pull request.

### Portal

- The screen text is kept in a dictionary per language (placed per screen with `defineText`; the mechanism is in
  `portal/src/i18n.tsx`). The type check (`tsc`) does not pass
  unless the English dictionary has the same shape as the Japanese dictionary, so missing translations are found at
  build time.
- The user chooses the language on the screen (the browser remembers it). If none is chosen, Japanese is used when
  the browser language is Japanese, and English otherwise.
- Text returned by the API (errors, explanations of states, notices) is chosen by the `Accept-Language` sent by the
  screens. Unit tests confirm that Japanese and English have the same keys.
- The agents answer in the user's language.
- User data (the contents of requests, names, values read from Azure) is not translated.
- The tests through the screens (`tests/e2e`) run the main flows in both languages. They also confirm that no
  Japanese other than user data remains on the English screens.
- The introduction page and the course are also made in both languages. The screen recordings are taken on
  the screens in each language.

### Translation of terms

The same word is translated the same way in the documents and on the screens. When a new word is translated, add it
here.

| Japanese | English |
|:--|:--|
| 基盤 | platform |
| 基盤管理者 | platform administrator |
| 利用者 | user |
| ランディングゾーン | landing zone |
| 払い出し | vending (vending of subscriptions is subscription vending) |
| 払い出しの定義 | landing zone definition |
| 申請 / 承認 / 差し戻し / 取り下げ | request / approve / reject / withdraw |
| 常設部分 | always-on part |
| 制御用サブスクリプション | control plane subscription |
| 種まき | seeding (the command is `alzkit seed`) |
| スタック | stack |
| 検証用の階層（カナリア） | canary hierarchy |
| 管理グループ | management group |
| ガードレール | guardrail |
| 適用除外 | exemption (an exemption from a policy is a policy exemption) |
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
| 実環境での確認・実環境テスト（tests/spec） | live spec (verified live for 実環境で確かめた) |
| 部品（production の部品） | part (production parts) |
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

### What does not change

- Code comments, commit messages and the body of the pull requests made from requests stay in Japanese (the language
  of the repository).
- Scheduled notification emails are sent in the language of the platform (Japanese).

## Reasons

- With one source of truth, there is no doubt about which one is right. Design discussions are held in Japanese, so
  Japanese is the source of truth.
- If out-of-date translations can be found by machine, the person who fixes a Japanese document does not have to fix
  the English at the same time.
  A missing translation can be fixed as soon as it is found, so it is a failure; an out-of-date one can be fixed
  later, so it is only reported.
- If the screen text is bound by types, missing translations do not reach production. Whether Japanese remains on
  the English screens can only be found by tests through the screens, so it is checked there.

## Consequences

- When a document changes, the English version needs an update later. The weekly Issue keeps these from piling up.
- While a translation is out of date, English readers read old content. The portal shows this above the body.

## Alternatives considered

- **Make English the source of truth**: Design discussions and operations are in Japanese, so the burden on the
  people who write the source would be large. Not chosen.
- **Show machine translation on the fly**: Terms (management group, vending, exemption and so on) would vary, and
  tables and procedures would break.
  The translation could not be reviewed. Not chosen.
- **Use a translation management service**: At the scale of 64 documents, the mechanism would be heavier than the
  work. It also costs money. Not chosen.
- **Use a general-purpose internationalization library for the screen text**: Two languages and a dictionary bound by
  types are enough. Dependencies are not added.
