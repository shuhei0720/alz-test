// 紹介ページ（FR-PRT-35、DES-007 の 9.7）。使ったことのない人に、できることを見せ、初期設定（setup.html）へ案内する。
//
// - GitHub Pages に置く、静的なページ。ポータルがまだなくても、サインインしなくても、誰でも開ける。API は呼ばない。
// - 見た目は、ポータル本体（昔のブログ風）と分け、すっきりした 1 枚のページにする（intro.css）。
// - 画面の録画は portal/public/media/ にある。英語の画面では、英語の画面で撮ったもの（<名前>.en.gif）を出す。
// - 文書へのリンクは、GitHub のファイルを指す（ポータルの文書は、サインインが要る）。
import {
  ArrowDown,
  Eye,
  FlaskConical,
  Gauge,
  GitBranch,
  History,
  Hourglass,
  KeyRound,
  type LucideIcon,
  Pause,
  Play,
  ShieldCheck,
  User,
  UserCog,
  Users,
} from "lucide-react";
import { useEffect, useId, useState, useSyncExternalStore } from "react";
import { LanguageSwitch } from "../src/components/Shell";
import { defineText, type Language, useLanguage, useText } from "../src/i18n";
import { TEMPLATE } from "../src/template";

/** このポータルと基盤のソース。ページは公開なので、文書も、ここにあるものを指す。 */
const REPOSITORY = `https://github.com/${TEMPLATE}`;

/** 画面の録画（portal/public/media/）の名前と大きさ。大きさは、tests/unit/test_intro.py が確かめる。 */
const RECORDINGS = {
  consult: { width: 1100, height: 700 },
  request: { width: 1100, height: 700 },
  diagram: { width: 1100, height: 700 },
  dashboard: { width: 1100, height: 700 },
  phone: { width: 390, height: 760 },
  approve: { width: 1100, height: 700 },
  deploy: { width: 1100, height: 700 },
  settings: { width: 1100, height: 700 },
  recommendations: { width: 1100, height: 700 },
  "notice-investigation": { width: 1100, height: 700 },
} as const;
type Recorded = keyof typeof RECORDINGS;

const FOR_USERS: Recorded[] = ["consult", "request", "diagram", "dashboard", "phone"];
const FOR_ADMINS: Recorded[] = [
  "approve",
  "deploy",
  "settings",
  "recommendations",
  "notice-investigation",
];

/** 日本語版（`.md`）と英語版（`.en.md`）が並ぶ文書。 */
function translated(path: string) {
  return { ja: `${path}.md`, en: `${path}.en.md` };
}

/** リンクする文書。リポジトリの直下の文書は、英語が `<名前>.md`、日本語が `<名前>.ja.md`（ADR-0048）。 */
const DOCS = {
  license: { ja: "LICENSE", en: "LICENSE" },
  contributing: { ja: "CONTRIBUTING.ja.md", en: "CONTRIBUTING.md" },
  security: { ja: "SECURITY.ja.md", en: "SECURITY.md" },
  architecture: translated("docs/design/DES-001-architecture"),
  portal: translated("docs/design/DES-007-portal"),
  guardrails: translated("docs/guide/GUIDE-002-guardrails"),
  operations: translated("docs/operations/OPS-003-operations"),
  setup: translated("docs/operations/OPS-001-initial-setup"),
  pullRequests: translated("docs/adr/ADR-0009-portal-requests-become-pull-requests"),
  noSecrets: translated("docs/adr/ADR-0010-no-secrets"),
  cheaper: translated("docs/adr/ADR-0018-cost-efficiency"),
  canary: translated("docs/adr/ADR-0027-canary-first"),
  onlyMain: translated("docs/adr/ADR-0034-apply-identities-trust-only-main"),
} as const;
type Doc = keyof typeof DOCS;

function github(doc: Doc, language: Language) {
  return `${REPOSITORY}/blob/main/${DOCS[doc][language]}`;
}

const PROBLEMS: { key: "waiting" | "rules" | "changes" | "unseen"; icon: LucideIcon }[] = [
  { key: "waiting", icon: Hourglass },
  { key: "rules", icon: ShieldCheck },
  { key: "changes", icon: History },
  { key: "unseen", icon: Gauge },
];

const ROLES: { key: "user" | "team" | "admin"; icon: LucideIcon }[] = [
  { key: "user", icon: User },
  { key: "team", icon: Users },
  { key: "admin", icon: UserCog },
];

const SAFEGUARDS: {
  key: "guardrails" | "secrets" | "main" | "canary" | "readOnly";
  icon: LucideIcon;
  doc: Doc;
}[] = [
  { key: "guardrails", icon: ShieldCheck, doc: "guardrails" },
  { key: "secrets", icon: KeyRound, doc: "noSecrets" },
  { key: "main", icon: GitBranch, doc: "onlyMain" },
  { key: "canary", icon: FlaskConical, doc: "canary" },
  { key: "readOnly", icon: Eye, doc: "pullRequests" },
];

const QUESTIONS: {
  key:
    | "need"
    | "direct"
    | "time"
    | "advice"
    | "denied"
    | "cost"
    | "privacy"
    | "destroyed"
    | "fork"
    | "access";
  doc?: Doc;
}[] = [
  { key: "need" },
  { key: "direct", doc: "pullRequests" },
  { key: "time" },
  { key: "advice" },
  { key: "denied", doc: "guardrails" },
  { key: "cost", doc: "architecture" },
  { key: "privacy" },
  { key: "destroyed" },
  { key: "fork", doc: "setup" },
  { key: "access" },
];

/** 目次に出す節。 */
const CONTENTS = ["users", "admins", "how", "security", "cost", "faq"] as const;

/** 手元で、見本のデータで動かすコマンド（README の「Portal」）。 */
const DEMO_COMMANDS = ["(cd portal && npm ci && npm run build)", "uv run alzportal --demo"];

const TEXT = defineText(
  {
    title: "セルフサービスポータルの紹介 — Azure Landing Zones",
    description:
      "Azure を使いたい人が、相談、申請、利用開始までをポータルだけで進められる、Azure の基盤とセルフサービスポータル（オープンソース）の紹介。",
    skip: "本文へ移動",
    name: "セルフサービスポータル",
    language: "表示する言語",
    contents: "このページの目次",
    sections: {
      users: "利用者",
      admins: "基盤管理者",
      how: "しくみ",
      security: "安全と統制",
      cost: "費用",
      faq: "よくある質問",
    },
    begin: "はじめる",
    source: "ソースと設計書（GitHub）",
    play: "再生する",
    stop: "止める",
    hero: {
      eyebrow: "Azure Landing Zones ・ セルフサービスポータル",
      title: "Azure を使い始めるまでを、ポータルだけで。",
      lead: "社内で Azure を使うチームと、基盤を預かる基盤管理者のための、セルフサービスポータルと Azure の基盤です。どちらも Terraform でまとめて作り、運用する、オープンソースです。",
      more: "作りたいものを相談し、申請し、承認されたら自動で Azure に反映されます。ガードレール、ログ、セキュリティは基盤が持つので、利用者はアプリに集中できます。",
    },
    problems: {
      title: "解決すること",
      lead: "組織で Azure を使い始めると、よく起きること。",
      items: {
        waiting: {
          title: "使い始めるまで、待たされる",
          body: "サブスクリプション、ネットワーク、権限、適用除外まで、フォームから申請できます。申請はその場で PR になり、基盤管理者が承認すると、パイプラインが反映します。",
        },
        rules: {
          title: "決まりが、人の注意に頼っている",
          body: "ポリシーのガードレール、ログの集約、Defender for Cloud を、払い出したときから効かせます。決まりに反するリソースは作れず、通したいものは、理由を書いて適用除外を申請します。",
        },
        changes: {
          title: "だれが何を変えたか分からない",
          body: "基盤も払い出しも、設定ファイル（YAML）と Terraform で書きます。変更はすべて PR を通り、毎日の差分の確認が、手で変えたものを設定どおりに戻します。",
        },
        unseen: {
          title: "費用と危ないところが見えない",
          body: "今月の費用と月末の見込み、セキュアスコア、ポリシーの非準拠を、自分のサブスクリプションごとに見られます。リスクの高い項目は、お知らせ（設定によってはメールでも）で届きます。",
        },
      },
    },
    users: {
      title: "利用者ができること",
      lead: "サインインすると、Azure のロールを持っているサブスクリプションが並びます。所有者か共同作成者なら、そのサブスクリプションについて申請できます。新しい払い出しと問い合わせは、だれでも出せます。",
      recorded: "画面の動きは、見本のデータ（架空の人と会社）でポータルを動かして撮ったものです。",
      more: "ほかにできること",
      others: [
        {
          title: "台帳",
          body: "サブスクリプション、Private DNS ゾーン、ファイアウォールのルール、適用除外、権限を、探して絞り込める一覧で。CSV でも保存できます。",
        },
        {
          title: "IP アドレス",
          body: "プールの使用量と空き、割り当て済みの VNet、予約した範囲。VNet の申請では、いま払い出せる大きさが分かります。",
        },
        {
          title: "チーム",
          body: "メンバーの足し引きは、申請なしで。アプリの登録は、シークレットなしで。",
        },
        {
          title: "問い合わせ",
          body: "ここにない頼みごとは、問い合わせで。基盤管理者の答えは、同じ画面に出ます。",
        },
        {
          title: "文書",
          body: "設計書、利用者ガイド、決定の記録を、ポータルの中で読み、探せます。",
        },
      ],
    },
    admins: {
      title: "基盤管理者がすること",
      lead: "基盤管理者の操作は、ポータルで完結します。ポータルの外に残るのは、最初の 1 回の初期設定だけです。",
    },
    recordings: {
      consult: {
        step: "相談する",
        title: "作りたいものを書くと、推奨の構成が返ってくる",
        body: "構成の相談のエージェントが、基盤の設計と決まり、利用者ガイド、Microsoft Learn、小売価格を調べて、払い出し先、VNet の大きさ、使うサービスと SKU、守る決まり、月額の概算を出します。その構成から、払い出しの申請を始められます。",
        note: "エージェントは読むだけで、何も変えません。基盤管理者でない人には、使える量の上限があります。",
        alt: "相談の画面で、社内向けの問い合わせ窓口を作りたいと書いて相談すると、推奨の構成（払い出し先 corp、サブネット、使うサービス、守る決まり）が出て、そこから払い出しの申請のフォームが埋まった状態で開く様子。",
        caption: "相談 → 推奨の構成 → 埋まった申請のフォーム",
      },
      request: {
        step: "申請する",
        title: "申請は、承認されると自動で Azure に反映される",
        body: "フォームには、いまの内容が入っています。足りないところはその場で分かり、出すと検査が走ります。基盤管理者が承認すると、パイプラインが Azure に適用し、進み具合（検査中、承認待ち、適用中、完了）がそのまま見えます。",
        note: "申請の中身は GitHub の PR になります。申請した人の名前と理由は、ポータルの中だけに残ります。承認の前なら、取り下げられます。",
        alt: "利用者がサブネットを足す申請を出し、検査に通った後、基盤管理者が申請の一覧から開いて承認し、適用が終わるまでの様子。",
        caption: "申請 → 検査 → 基盤管理者の承認 → 適用の完了",
      },
      diagram: {
        step: "いまを見る",
        title: "構成図は、Azure を読んでそのまま描く",
        body: "管理グループとサブスクリプションの階層、ハブとスポークのネットワーク、基盤のスタックを、それぞれの切り口で描きます。正常、差分あり、失敗、デプロイ中などの状態は、色だけでなく、記号と文字でも示します。同じ内容を、一覧表でも見られます。",
        note: "",
        alt: "構成図の画面で、階層、ネットワーク、スタックの切り口を順に開き、要素ごとの状態の札が見える様子。",
        caption: "階層 → ネットワーク → スタック",
      },
      dashboard: {
        step: "守る",
        title: "費用、セキュリティ、準拠を、サブスクリプションごとに",
        body: "今月の費用と月末の見込み、セキュアスコアと上げ方、ポリシーの非準拠と適用除外の頼み方を、自分のサブスクリプションごとに見られます。基盤の費用の負担額も、計算式とともに出ます。",
        note: "",
        alt: "ホームのサブスクリプションの札から開き、費用、セキュリティ、準拠の内容を順に見る様子。",
        caption: "ホームの札 → 費用 → セキュリティ → 準拠",
      },
      phone: {
        step: "どこからでも",
        title: "スマホでも、横にずらさずに使える",
        body: "メニューは畳み、表はカードにします。申請の進み具合の確認も、相談も、そのままの画面でできます。キーボードだけでも操作でき、端末の設定に合わせて暗い配色にもなります。",
        note: "",
        alt: "スマホの幅で、ホームからメニューを開いて構成図と相談に移り、相談の答えを読む様子。",
        caption: "ホーム → メニュー → 構成図 → 相談",
      },
      approve: {
        step: "承認する",
        title: "対応を待っている申請が、先に並ぶ",
        body: "検査に通った申請と、まだ答えていない問い合わせは、ホームと申請の一覧で先に並びます。変わるところ、理由、検査の結果を確かめて、承認するか、理由を書いて差し戻します。承認すると、ポータルが PR をマージし、適用まで自動で進みます。",
        note: "",
        alt: "基盤管理者がホームで対応を待っている申請に気づき、申請の一覧から予算の変更の申請を開いて、変わるところと検査の結果を確かめてから承認し、適用が終わるまでの様子。",
        caption: "ホーム → 申請 → 中身を確かめて承認 → 適用が終わる",
      },
      deploy: {
        step: "デプロイする",
        title: "基盤全体のデプロイと削除も、管理の画面から",
        body: "押すとパイプラインが動き、常設部分、検証用の階層、本番の基盤、払い出しの順に、段階ごとの進み具合と結果が同じ画面に出ます。削除は、最上位の管理グループ ID を入力するまで押せません。",
        note: "",
        alt: "管理の画面で基盤をデプロイするを押し、確認のあとで、常設部分から払い出しまでの段階が順に実行中から成功に変わり、デプロイ済みになる様子。",
        caption: "管理 → 基盤をデプロイする → 段階ごとの進み具合",
      },
      settings: {
        step: "設定を変える",
        title: "基盤の設定と構成も、申請として",
        body: "リージョンとアドレス空間、予算、通知先、定期通知、共通タグ、プロファイル（free か production）と部品の有無や SKU を、スキーマから作ったフォームで選びます。費用のかかる項目には、何に費用がかかるかが出ます。変更は、ほかの申請と同じく PR になります。",
        note: "",
        alt: "基盤の構成の画面で、プロファイルを free から production に変え、費用のかかる部品の説明を確かめ、理由を書いて申請を出すと、変わるところの表が出る様子。",
        caption: "管理 → 基盤の構成を変える → production を選ぶ → 変わるところ",
      },
      recommendations: {
        step: "受け入れる",
        title: "推奨事項を、基盤全体でまとめて見る",
        body: "すべてのサブスクリプションの、満たしていない推奨事項をまとめて確かめられます。多くのサブスクリプションに出ていて、基盤全体で受け入れるものは、理由を書いて、基盤全体で除外する申請を出します。",
        note: "",
        alt: "推奨事項（基盤全体）の画面で、重大度の高い推奨事項を開いて当たっているサブスクリプションを確かめ、基盤全体で除外するから、区分と理由を書いた適用除外の申請を作る様子。",
        caption: "管理 → 推奨事項を見る → 開いて確かめる → 基盤全体で除外する",
      },
      "notice-investigation": {
        step: "調べる",
        title: "お知らせから、そのまま調査を始める",
        body: "調査のエージェントが、運用ログ、パイプラインの記録、基盤の設定を読み、「いつ何が起きたか」「影響の範囲」「考えられる原因」「次にやること」にまとめます。",
        note: "エージェントは読むだけです。直すのは、申請か PR です。",
        alt: "基盤管理者がホームのお知らせから調査を始め、エージェントの答えが 4 つの見出しで出る様子。",
        caption: "ホームのお知らせ → この件を調査する → 4 つの見出しの答え",
      },
    },
    how: {
      title: "しくみ",
      flowTitle: "申請が Azure に届くまで",
      flow: [
        {
          title: "申請",
          body: "フォームは、CI の検証と同じ JSON Schema から作ります。出すと、ポータルが同じ検証をします。",
        },
        {
          title: "PR",
          body: "申請は、その場で設定ファイル（config/）の変更の PR になり、検査と plan が走ります。",
        },
        {
          title: "承認",
          body: "基盤管理者が、変わるところと検査の結果を見て承認すると、ポータルが PR をマージします。",
        },
        {
          title: "パイプライン",
          body: "GitHub Actions と Terraform が、main の内容で apply します。払い出しの申請は、その 1 件だけに適用します。",
        },
        {
          title: "実環境テスト",
          body: "apply の後、実環境テストが Azure を直接読み、仕様どおりかを確かめます。進み具合は、ポータルに出ます。",
        },
      ],
      mapTitle: "全体の構成",
      people: { title: "利用者・基盤管理者", detail: "ブラウザー（スマホでも）" },
      toPortal: "サインイン、相談、申請、承認",
      portal: {
        title: "セルフサービスポータル",
        detail:
          "Container Apps（0 まで縮小）。常設部分にあり、基盤を消しても残る。Azure は読むだけ",
      },
      toGitHub: "PR を作る・マージする、ワークフローを起動する",
      repository: {
        title: "GitHub（このリポジトリ）",
        detail: "config/（YAML）、stacks/（Terraform）、docs/ と、GitHub Actions のパイプライン",
      },
      toAzure: "CI/CD（OIDC。main の内容だけ）",
      azure: {
        title: "Azure",
        parts: [
          "管理グループとポリシー",
          "ログ基盤と Defender for Cloud",
          "ハブとスポークのネットワーク",
          "払い出したサブスクリプション",
        ],
      },
      caption: "ポータルは Azure を読むだけで、変えるのはパイプラインです。",
      architecture: "全体の方式（基本設計書）",
      portalDesign: "ポータルの設計（ポータルの詳細設計書）",
    },
    roles: {
      title: "3 つの役",
      lead: "だれが何をできるかは、Azure のロール、チームの定義、アプリ登録のロールで決まります。ポータルは、権限の台帳を別に持ちません。",
      basis: "決まり方:",
      items: {
        user: {
          title: "利用者",
          who: "Azure を使う、社内のチームの人",
          can: [
            "ロールを持つサブスクリプションの、費用、セキュリティ、準拠を見る",
            "所有者か共同作成者なら、そのサブスクリプションについて申請する",
            "新しい払い出し、チームの作成、問い合わせを出す（だれでも）",
            "構成の相談をする",
          ],
          basis: "サブスクリプションの Azure のロール",
        },
        team: {
          title: "チームの管理者",
          who: "チーム（Entra ID のセキュリティグループ）を預かる人",
          can: [
            "メンバーを、申請なしで足したり外したりする",
            "チームの変更と、アプリの登録（シークレットなし）を申請する",
            "チームに入る人の、アカウントの作成を申請する",
          ],
          basis: "チームの定義（config/teams/）",
        },
        admin: {
          title: "基盤管理者",
          who: "基盤を預かり、申請を承認する人",
          can: [
            "申請の承認と差し戻し、問い合わせへの答え",
            "基盤のデプロイと削除、基盤の設定と構成の変更",
            "基盤全体の推奨事項と適用除外、調査",
          ],
          basis: "ポータルのアプリ登録の、アプリロール admin",
        },
      },
    },
    security: {
      title: "安全と統制",
      lead: "利用者に強い権限を配らずに、セルフサービスにします。",
      items: {
        guardrails: {
          title: "ガードレールは、はじめから効いている",
          body: "Azure Landing Zones のポリシーを、版を固定したライブラリから適用します。サービス別のガードレール 28 個も、どちらのプロファイルでも違反を拒否します。通したいものは、理由を書いて適用除外を申請します（期限は任意）。",
          doc: "基盤の決まりと適用除外（利用者ガイド）",
        },
        secrets: {
          title: "シークレットを持たない",
          body: "Azure へは、マネージド ID と GitHub の OIDC で認証します。例外は、ポータルが GitHub を操作するための鍵 1 つだけで、Key Vault から取り出せない形で持ちます。",
          doc: "ADR-0010",
        },
        main: {
          title: "main だけを信頼する",
          body: "Azure を変更する CI 用の ID は、main の内容で動く apply のジョブからしか使えません。ポータルが乗っ取られても、ポータルの経路で main に入れられるのは、払い出しの定義と、運用で変える設定だけです。",
          doc: "ADR-0034",
        },
        canary: {
          title: "検証用の階層が先",
          body: "基盤の変更は、本番と同じ構成の検証用の管理グループ階層に先にデプロイし、実環境テストに合格してから、本番に進めます。検証用で失敗した変更は、本番に届きません。",
          doc: "ADR-0027",
        },
        readOnly: {
          title: "ポータルは Azure を変えない",
          body: "ポータルが持つのは、Azure の読み取りと、申請を保存する権限だけです。エージェントも、読むだけです。申請した人の名前と理由は、公開のリポジトリに出しません。",
          doc: "ADR-0009",
        },
      },
    },
    cost: {
      title: "費用",
      lead: "プロファイルは 2 つあり、違うのは費用のかかる部品だけです。ポリシーの強制など、費用のかからない設定は同じです。どちらかを選んだうえで、部品の有無や SKU を、項目ごとに変えられます。",
      estimate: "月額の目安（2026 年 12 月の定価）",
      free: {
        body: "費用のかかる部品（Azure Firewall、ゲートウェイ、Bastion など）を置かない",
        price: "約 65〜75 ドルと、払い出し 1 件あたり約 5 ドル（VNet つきなら約 20 ドル）",
      },
      production: {
        body: "すべての部品を、上位の SKU で置く",
        price: "約 7,800 ドルと、ログの従量分",
      },
      paidTitle: "費用がかかるもの",
      paid: [
        "ネットワークの部品: Azure Firewall、Bastion、ゲートウェイ（ExpressRoute、VPN）、DNS Private Resolver、DDoS 保護",
        "セキュリティと監視: Microsoft Sentinel、Defender for Cloud の有料プラン、AMBA のアラート",
        "ログの取り込み: VM Insights、Traffic Analytics、すべての診断ログなど、集めるものを増やした分",
        "エージェント: 使ったトークンの分だけ。人ごとに、使える量の上限がある",
        "ポータル: 固定費のかかる部品を使わない。アクセスがなければ 0 まで縮小する",
      ],
      architecture: "部品ごとの違い（基本設計書の 3 章）",
      portal: "ポータルの部品と費用（ポータルの詳細設計書の 2 章）",
      cheaper: "安い方式を選ぶ決まり（ADR-0018）",
    },
    operations: {
      title: "自動で動く運用",
      lead: "決まった手順で済むことは、自動で動きます。正常なときは知らせず、失敗したときと、人の判断が要るときだけ知らせます。",
      items: [
        { when: "PR ごと", what: "静的検査、単体テスト、plan と、plan の検査" },
        {
          when: "main へのマージ",
          what: "apply と実環境テスト（基盤は、検証用の階層から。払い出しは、変わった 1 件だけ）",
        },
        {
          when: "毎日",
          what: "差分の検知と、設定どおりへの戻し、ポリシーの修復、実環境テスト、適用除外の期限の確かめ",
        },
        {
          when: "毎週",
          what: "依存の更新の PR、版の確認（Azure の API、ALZ と AMBA のライブラリ、Terraform など）、エージェントのモデルの確認と評価",
        },
        {
          when: "設定の頻度",
          what: "定期通知。リスクの高い項目をお知らせに出し、設定でオンならメールでも送る",
        },
      ],
      people: "人に残るのは、申請の承認、通知への対応、更新の確認です。",
      doc: "運用設計（自動で動くものと、人に残る作業）",
    },
    openSource: {
      title: "オープンソース",
      lead: "MIT ライセンスで公開しています。「はじめる」を押すと、初期設定の画面が開き、自分のリポジトリとポータルが、自分の環境にできます。環境に固有の値は config/ だけに置き、1 つのリポジトリが、1 つのテナントの 1 つの基盤に対応します。",
      points: [
        "Terraform は、Microsoft のプロバイダー（azapi、alz、msgraph）だけ。サードパーティのモジュールは使いません。",
        "単体テスト、plan の検査、実環境テスト、画面を通したテスト、エージェントの評価で、層ごとに確かめます。",
        "文書は日本語が正本で、英語版を並べて置きます。",
      ],
      repository: "リポジトリ（GitHub）",
      license: "MIT ライセンス",
      contributing: "貢献のしかた",
      security: "セキュリティの問題の報告",
      setup: "初期設定の手順",
    },
    faq: {
      title: "よくある質問",
      more: "くわしく",
      items: {
        need: {
          question: "ポータルを使うには、何が要りますか？",
          answer:
            "組織のアカウント（Microsoft Entra ID）だけです。ポータル専用の ID やパスワードはありません。このページは、サインインなしで見られます。",
        },
        direct: {
          question: "ポータルが、Azure を直接変えるのですか？",
          answer:
            "いいえ。ポータルは Azure を読むだけで、変更の権限を持ちません。申請は設定ファイルの変更の PR になり、検査、承認、パイプラインを通って反映されます。例外は、チームのメンバーの足し引きと、アカウントの作成（どちらも Entra ID）だけです。",
        },
        time: {
          question: "申請してから使えるまで、どれくらいかかりますか？",
          answer:
            "検査に数分、承認の後の適用に 10 分ほどです。その間に、基盤管理者の承認を待ちます。進み具合は、申請の画面に出ます。",
        },
        advice: {
          question: "どんな構成にすればよいか、分かりません。",
          answer:
            "構成の相談のエージェントに、作りたいもの（用途、使う人と数、扱うデータ、つなぐ先、インターネットへの公開、予算など）を伝えてください。推奨の構成と月額の概算、守る決まり、根拠の文書が返り、そこから申請の下書きを作れます。",
        },
        denied: {
          question: "基盤の決まりに、リソースの作成を拒否されました。",
          answer:
            "どの決まりに当たったかと、直し方は、利用者ガイドの「基盤の決まり（ガードレール）と適用除外」にあります。どうしても要るときは、理由を書いて適用除外を申請します。期限は、付けても付けなくてもかまいません。",
        },
        cost: {
          question: "費用は、どれくらいかかりますか？",
          answer:
            "free は月に約 65〜75 ドルと、払い出し 1 件あたり約 5 ドル（VNet つきなら約 20 ドル）、production は約 7,800 ドルとログの従量分です（2026 年 12 月の定価）。払い出したサブスクリプションのリソースの費用は、そのサブスクリプションにかかります。基盤の費用は、各サブスクリプションの費用に比例して配賦し、負担額をポータルに出します。",
        },
        privacy: {
          question: "申請した人の名前や理由は、公開のリポジトリに出ますか？",
          answer:
            "出ません。名前、理由、問い合わせの本文は、ポータルのデータベースに置きます。PR に出るのは、申請の番号と、設定の差だけです。",
        },
        destroyed: {
          question: "基盤を消している間、ポータルはどうなりますか？",
          answer:
            "ポータルは基盤の外（常設部分）にあり、基盤がなくても動きます。文書、過去の申請、管理の画面は使えます。申請と、費用・準拠の表示は、基盤をデプロイするまで止まります（問い合わせと、基盤の設定を変える申請は出せます）。",
        },
        fork: {
          question: "自分の組織でも使えますか？",
          answer:
            "使えます。「はじめる」から初期設定を始め、画面の案内に沿って、リポジトリと設定を決めます。ポータルができたら、基盤のデプロイは、ポータルのボタンから始めます。",
        },
        access: {
          question: "英語やスマホでも使えますか？",
          answer:
            "画面の上で、日本語と英語を切り替えられます。スマホ、キーボードだけの操作、読み上げ、暗い配色、動きを減らす設定にも合わせています。",
        },
      },
    },
    start: {
      title: "自分の環境に作る",
      lead: "「はじめる」を押すと、初期設定の画面が開きます。画面の操作は 10 分ほど、その後の自動の作業は 1 時間ほどで、あなたのテナントにポータルができます。手元で、見本のデータで動かすこともできます（Azure にも GitHub にもつながりません）。",
      local: "手元で動かす（Node.js と uv が要ります）",
    },
    footer: {
      recorded: "画面の動きは、見本のデータ（架空の人と会社）でポータルを動かして撮ったものです。",
      links: "リンク",
      github: "GitHub",
      license: "MIT ライセンス",
      contributing: "貢献のしかた",
      security: "セキュリティ",
    },
  },
  {
    title: "Self-service portal — Azure Landing Zones",
    description:
      "An open-source Azure platform and self-service portal: people who want to use Azure go from advice to a request to a working subscription, all in the portal.",
    skip: "Skip to content",
    name: "Self-service portal",
    language: "Language",
    contents: "On this page",
    sections: {
      users: "Users",
      admins: "Administrators",
      how: "How it works",
      security: "Security",
      cost: "Cost",
      faq: "FAQ",
    },
    begin: "Get started",
    source: "Source and design (GitHub)",
    play: "Play",
    stop: "Stop",
    hero: {
      eyebrow: "Azure Landing Zones · Self-service portal",
      title: "Get started on Azure, all from one portal.",
      lead: "A self-service portal and the Azure platform behind it, for the teams in an organization who use Azure and the platform administrators who run it. Both are built and run together with Terraform, as open source.",
      more: "Describe what you want to build, make a request, and once it is approved it is applied to Azure automatically. The platform takes care of guardrails, logs and security, so users can focus on their applications.",
    },
    problems: {
      title: "What it solves",
      lead: "What often happens when an organization starts using Azure.",
      items: {
        waiting: {
          title: "Waiting to get started",
          body: "Subscriptions, networks, access and exemptions are all requested from a form. A request becomes a pull request on the spot, and once a platform administrator approves it, the pipeline applies it.",
        },
        rules: {
          title: "Rules that rely on people being careful",
          body: "Policy guardrails, log collection and Defender for Cloud apply from the moment a subscription is vended. Resources that break the rules cannot be created; to let one through, request an exemption with a reason.",
        },
        changes: {
          title: "No one knows who changed what",
          body: "The platform and every vending are written as configuration files (YAML) and Terraform. Every change goes through a pull request, and a daily drift check puts manual changes back as configured.",
        },
        unseen: {
          title: "Costs and risks are hard to see",
          body: "This month's cost and the month-end forecast, the secure score, and policy noncompliance are shown for each of your subscriptions. High-risk items arrive as notices (and, depending on the settings, by email).",
        },
      },
    },
    users: {
      title: "What users can do",
      lead: "After signing in, you see the subscriptions you have an Azure role on. Owners and contributors can make requests for their subscriptions. Anyone can request a new subscription or ask a question.",
      recorded:
        "The screens were recorded by running the portal with sample data (fictional people and companies).",
      more: "Also in the portal",
      others: [
        {
          title: "Ledgers",
          body: "Subscriptions, Private DNS zones, firewall rules, exemptions and access, in lists you can search and filter, and save as CSV.",
        },
        {
          title: "IP addresses",
          body: "Pool usage and free space, assigned virtual networks and reserved ranges. Network requests show the largest size that can be vended now.",
        },
        {
          title: "Teams",
          body: "Add and remove members without a request. Register applications without secrets.",
        },
        {
          title: "Questions",
          body: "For anything else, ask a question. The platform administrator's answer appears on the same screen.",
        },
        {
          title: "Documents",
          body: "Read and search the design documents, user guides and decision records inside the portal.",
        },
      ],
    },
    admins: {
      title: "What platform administrators do",
      lead: "Platform administrators do all their work in the portal. The only thing left outside it is the one-time initial setup.",
    },
    recordings: {
      consult: {
        step: "Ask for advice",
        title: "Describe what you want to build, and get a recommended configuration",
        body: "The configuration advice agent looks up the platform's design and rules, the user guide, Microsoft Learn and retail prices, and proposes where to vend, the size of the virtual network, the services and SKUs to use, the rules to follow, and a monthly estimate. You can start a vending request from that configuration.",
        note: "The agent only reads and changes nothing. People who are not platform administrators have a usage limit.",
        alt: "On the advice screen, a user asks for an internal help desk; a recommended configuration (vend to corp, subnets, services to use, rules to follow) appears, and the vending request form opens already filled in from it.",
        caption: "Advice → recommended configuration → request form filled in",
      },
      request: {
        step: "Request",
        title: "Once approved, a request is applied to Azure automatically",
        body: "The form starts with the current values. Missing items are pointed out on the spot, and checks run when you submit. When a platform administrator approves, the pipeline applies it to Azure, and you can follow the progress (Checking, Waiting for approval, Applying, Done).",
        note: "What a request changes becomes a pull request on GitHub. The requester's name and reason stay in the portal. Until it is approved, you can withdraw it.",
        alt: "A user submits a request to add a subnet; after it passes the checks, a platform administrator opens it from the list of requests and approves it, and the apply finishes.",
        caption: "Request → checks → approval by a platform administrator → applied",
      },
      diagram: {
        step: "See what is there",
        title: "The architecture diagram is drawn from Azure itself",
        body: "It draws three views: the hierarchy of management groups and subscriptions, the hub-and-spoke network, and the stacks of the platform. States such as Healthy, Drifted, Failed and Deploying are shown with symbols and words, not by color alone. The same content is also available as a table.",
        note: "",
        alt: "On the architecture diagram, the hierarchy, network and stack views are opened in turn, showing the state label of each element.",
        caption: "Hierarchy → network → stacks",
      },
      dashboard: {
        step: "Stay in shape",
        title: "Cost, security and compliance for each subscription",
        body: "For each of your subscriptions: this month's cost and the month-end forecast, the secure score and how to raise it, and policy noncompliance with how to ask for an exemption. Your share of the platform cost is shown too, with the formula.",
        note: "",
        alt: "A subscription card on the home page is opened, and its cost, security and compliance are viewed in turn.",
        caption: "Home card → cost → security → compliance",
      },
      phone: {
        step: "Anywhere",
        title: "Works on a phone, without scrolling sideways",
        body: "The menu folds away and tables become cards. You can follow a request or ask for advice on the same screens. Everything also works with the keyboard alone, and the colors follow the device's dark setting.",
        note: "",
        alt: "At phone width, the menu is opened from the home page, the architecture diagram and then advice are opened, and an answer is read.",
        caption: "Home → menu → diagram → advice",
      },
      approve: {
        step: "Approve",
        title: "Requests waiting for you come first",
        body: "Requests that passed their checks and questions not yet answered come first, on the home page and in the list of requests. Check what changes, the reason and the check results, then approve, or reject with a reason. On approval, the portal merges the pull request, and the apply runs on its own.",
        note: "",
        alt: "A platform administrator notices a waiting request on the home page, opens a budget change request from the list, checks what changes and the check results, approves it, and the apply finishes.",
        caption: "Home → requests → check and approve → applied",
      },
      deploy: {
        step: "Deploy",
        title: "Deploy and destroy the whole platform from the administration page",
        body: "One button starts the pipeline, and the progress and result of each stage (the always-on part, the canary hierarchy, the production platform, then the landing zones) appear on the same page. Destroy cannot be pressed until you type the ID of the top-level management group.",
        note: "",
        alt: "On the administration page, the platform deploy is started; after the confirmation, the stages from the always-on part to the landing zones turn from running to succeeded in order, and the platform becomes deployed.",
        caption: "Administration → deploy the platform → progress of each stage",
      },
      settings: {
        step: "Change settings",
        title: "Platform settings and composition change through requests too",
        body: "Regions and address spaces, budgets, contacts, scheduled notifications, common tags, the profile (free or production), and each part and SKU are chosen in forms built from the schemas. Items that cost money say what costs money. Changes become pull requests, like any other request.",
        note: "",
        alt: "On the platform composition page, the profile is changed from free to production, the explanation of the parts that cost money is checked, a reason is written and the request is submitted, and a table of what changes appears.",
        caption: "Administration → change the composition → choose production → what changes",
      },
      recommendations: {
        step: "Accept",
        title: "See recommendations across the whole platform",
        body: "Check the unmet recommendations of every subscription in one place. When one appears in many subscriptions and the whole platform accepts it, request an exemption across the platform with a reason.",
        note: "",
        alt: "On the platform-wide recommendations page, a high-severity recommendation is opened to see the subscriptions it applies to, and an exemption request with a category and a reason is created to exempt it across the platform.",
        caption: "Administration → recommendations → open and check → exempt across the platform",
      },
      "notice-investigation": {
        step: "Investigate",
        title: "Start an investigation straight from a notice",
        body: "The administrator investigation agent reads the operations logs, the pipeline records and the platform settings, and sums up what happened when, what is affected, the likely causes, and what to do next.",
        note: "The agent only reads. Fixes are made with a request or a pull request.",
        alt: "A platform administrator starts an investigation from a notice on the home page, and the agent's answer appears under four headings.",
        caption: "Notice on the home page → investigate this → an answer under four headings",
      },
    },
    how: {
      title: "How it works",
      flowTitle: "From a request to Azure",
      flow: [
        {
          title: "Request",
          body: "Forms are built from the same JSON Schema that CI validates with, and the portal runs the same validation when you submit.",
        },
        {
          title: "Pull request",
          body: "The request immediately becomes a pull request that changes configuration files (config/), and checks and a plan run.",
        },
        {
          title: "Approval",
          body: "When a platform administrator approves after looking at the changes and the check results, the portal merges the pull request.",
        },
        {
          title: "Pipeline",
          body: "GitHub Actions and Terraform apply the content of main. A vending request is applied to that one landing zone only.",
        },
        {
          title: "Live specs",
          body: "After the apply, live specs read Azure directly and check that it matches the specification. The progress shows in the portal.",
        },
      ],
      mapTitle: "The architecture at a glance",
      people: {
        title: "Users and platform administrators",
        detail: "A browser (a phone works too)",
      },
      toPortal: "Sign in, ask, request, approve",
      portal: {
        title: "Self-service portal",
        detail:
          "Container Apps (scales to zero). In the always-on part, so it stays when the platform is destroyed. Only reads Azure",
      },
      toGitHub: "Creates and merges pull requests, starts workflows",
      repository: {
        title: "GitHub (this repository)",
        detail: "config/ (YAML), stacks/ (Terraform), docs/, and the GitHub Actions pipelines",
      },
      toAzure: "CI/CD (OIDC; only the content of main)",
      azure: {
        title: "Azure",
        parts: [
          "Management groups and policies",
          "Log platform and Defender for Cloud",
          "Hub-and-spoke network",
          "Vended subscriptions",
        ],
      },
      caption: "The portal only reads Azure; the pipeline makes the changes.",
      architecture: "How the platform is built (architecture document)",
      portalDesign: "How the portal is built (portal design document)",
    },
    roles: {
      title: "Three roles",
      lead: "Who can do what follows Azure roles, team definitions and an app role. The portal keeps no separate list of permissions.",
      basis: "Decided by:",
      items: {
        user: {
          title: "User",
          who: "People in the organization's teams who use Azure",
          can: [
            "See the cost, security and compliance of the subscriptions they have a role on",
            "Make requests for a subscription they are an owner or contributor of",
            "Request a new subscription or a new team, or ask a question (anyone)",
            "Ask for configuration advice",
          ],
          basis: "Azure roles on the subscription",
        },
        team: {
          title: "Team administrator",
          who: "The people in charge of a team (a Microsoft Entra ID security group)",
          can: [
            "Add and remove members without a request",
            "Request changes to the team and application registrations (without secrets)",
            "Request accounts for people who join the team",
          ],
          basis: "The team definition (config/teams/)",
        },
        admin: {
          title: "Platform administrator",
          who: "The people who run the platform and approve requests",
          can: [
            "Approve or reject requests, and answer questions",
            "Deploy and destroy the platform, and change its settings and composition",
            "Platform-wide recommendations and exemptions, and investigations",
          ],
          basis: "The admin app role of the portal's app registration",
        },
      },
    },
    security: {
      title: "Security and governance",
      lead: "Self-service, without handing out powerful permissions.",
      items: {
        guardrails: {
          title: "Guardrails are on from the start",
          body: "Azure Landing Zones policies are applied from a pinned library version. The 28 service guardrails also deny violations in both profiles. To let something through, request an exemption with a reason (an end date is optional).",
          doc: "Guardrails and exemptions (user guide)",
        },
        secrets: {
          title: "No secrets",
          body: "Azure is reached with managed identities and GitHub OIDC. The only exception is one key the portal uses to work with GitHub, kept in Key Vault in a form that cannot be taken out.",
          doc: "ADR-0010",
        },
        main: {
          title: "Trust only main",
          body: "CI identities that can change Azure can only be used by apply jobs that run the content of main. Even if the portal were taken over, the only changes it could get into main are landing zone definitions and the settings changed in operations.",
          doc: "ADR-0034",
        },
        canary: {
          title: "Canary first",
          body: "Every platform change is deployed first to a canary management group hierarchy built like production, and goes on to production only after its live specs pass. A change that fails on the canary never reaches production.",
          doc: "ADR-0027",
        },
        readOnly: {
          title: "The portal does not change Azure",
          body: "The portal can only read Azure and store requests. The agents only read, too. Requesters' names and reasons are never put in the public repository.",
          doc: "ADR-0009",
        },
      },
    },
    cost: {
      title: "Cost",
      lead: "There are two profiles, and they differ only in the parts that cost money. No-cost settings such as policy enforcement are the same. After choosing one, each part and SKU can be changed one by one.",
      estimate: "Monthly estimate (list prices, December 2026)",
      free: {
        body: "Leaves out the costly parts (Azure Firewall, gateways, Bastion, and so on)",
        price:
          "About USD 65–75, plus about USD 5 per landing zone (about USD 20 with a virtual network)",
      },
      production: {
        body: "All parts, with the higher SKUs",
        price: "About USD 7,800, plus log ingestion",
      },
      paidTitle: "What costs money",
      paid: [
        "Network parts: Azure Firewall, Bastion, gateways (ExpressRoute, VPN), DNS Private Resolver, DDoS protection",
        "Security and monitoring: Microsoft Sentinel, paid Defender for Cloud plans, AMBA alerts",
        "Log ingestion: whatever is collected beyond the default, such as VM Insights, Traffic Analytics or all diagnostic logs",
        "Agents: only the tokens used. Each person has a usage limit",
        "Portal: no parts with a fixed cost. It scales to zero when nobody uses it",
      ],
      architecture: "Differences per part (chapter 3 of the architecture document)",
      portal: "Parts and cost of the portal (chapter 2 of the portal design document)",
      cheaper: "Choosing the cheaper way (ADR-0018)",
    },
    operations: {
      title: "Operations that run by themselves",
      lead: "Anything that follows a fixed procedure runs on its own. Nothing is reported while all is well; you hear about it only when something fails or needs a decision.",
      items: [
        {
          when: "Every pull request",
          what: "Static checks, unit tests, the plan, and checks on the plan",
        },
        {
          when: "Every merge to main",
          what: "Apply and live specs (the platform starts with the canary hierarchy; a vending only touches the landing zone that changed)",
        },
        {
          when: "Every day",
          what: "Drift detection and correction, policy remediation, live specs, and exemption end dates",
        },
        {
          when: "Every week",
          what: "Dependency update pull requests, version checks (Azure APIs, the ALZ and AMBA libraries, Terraform, and more), and checks and evaluations of the agent models",
        },
        {
          when: "On the configured schedule",
          what: "Scheduled notifications: high-risk items go to the notices, and also by email when that is turned on",
        },
      ],
      people:
        "What is left to people: approving requests, responding to notifications, and reviewing updates.",
      doc: "Operations design (what runs automatically, and what is left to people)",
    },
    openSource: {
      title: "Open source",
      lead: "Published under the MIT License. Choose Get started, and the initial setup screens create your own repository and portal in your environment. Values specific to an environment live only in config/, and one repository serves one platform in one tenant.",
      points: [
        "Terraform with Microsoft providers only (azapi, alz and msgraph). No third-party modules.",
        "Tested at every layer: unit tests, checks on plans, live specs, browser end-to-end tests and agent evaluations.",
        "Documents are written in Japanese, with an English version next to each.",
      ],
      repository: "Repository (GitHub)",
      license: "MIT License",
      contributing: "Contributing",
      security: "Reporting security problems",
      setup: "Initial setup procedure",
    },
    faq: {
      title: "Frequently asked questions",
      more: "Read more",
      items: {
        need: {
          question: "What do I need to use the portal?",
          answer:
            "Only your organization's account (Microsoft Entra ID). The portal has no IDs or passwords of its own. This page can be read without signing in.",
        },
        direct: {
          question: "Does the portal change Azure directly?",
          answer:
            "No. The portal only reads Azure and has no permission to change it. A request becomes a pull request that changes configuration files, and it is applied through checks, approval and the pipeline. The only exceptions are adding and removing team members and creating accounts (both in Microsoft Entra ID).",
        },
        time: {
          question: "How long does it take from a request until I can use it?",
          answer:
            "The checks take a few minutes, and the apply after approval about 10 minutes. In between, the request waits for a platform administrator's approval. The request page shows the progress.",
        },
        advice: {
          question: "I don't know which configuration I need.",
          answer:
            "Tell the configuration advice agent what you want to build (purpose, who and how many will use it, the data, what it connects to, whether it is exposed to the internet, the budget, and so on). It returns a recommended configuration with a monthly estimate, the rules to follow and the documents it is based on, and you can draft a request from it.",
        },
        denied: {
          question: "A platform rule denied a resource I tried to create.",
          answer:
            "The user guide on guardrails and exemptions explains which rule you hit and how to fix it. If you really need it, request an exemption with a reason. An end date is optional.",
        },
        cost: {
          question: "How much does it cost?",
          answer:
            "free is about USD 65–75 a month plus about USD 5 per landing zone (about USD 20 with a virtual network); production is about USD 7,800 plus log ingestion (list prices, December 2026). Resources in a vended subscription are charged to that subscription. The platform cost is allocated in proportion to each subscription's cost, and the portal shows each share.",
        },
        privacy: {
          question: "Are requesters' names and reasons published in the public repository?",
          answer:
            "No. Names, reasons and the text of questions are kept in the portal's database. Pull requests show only the request number and the change to the configuration.",
        },
        destroyed: {
          question: "What happens to the portal while the platform is destroyed?",
          answer:
            "The portal lives outside the platform (in the always-on part) and keeps working without it. Documents, past requests and the administration pages stay available. Requests and the cost and compliance views stop until the platform is deployed again (questions and requests that change the platform settings can still be made).",
        },
        fork: {
          question: "Can my organization use it?",
          answer:
            "Yes. Choose Get started to begin the initial setup, and choose the repository and settings as the screens guide you. Once the portal is up, start deploying the platform from a button in the portal.",
        },
        access: {
          question: "Does it work in English, and on a phone?",
          answer:
            "Switch between Japanese and English at the top of the screen. It also works on phones, with the keyboard alone and with screen readers, and follows the dark and reduced-motion settings.",
        },
      },
    },
    start: {
      title: "Create your own",
      lead: "Choose Get started to open the initial setup screens. The screens take about 10 minutes and the automated work after that about an hour, and then your tenant has its own portal. You can also run it on your own machine with sample data (it connects to neither Azure nor GitHub).",
      local: "Run it locally (needs Node.js and uv)",
    },
    footer: {
      recorded:
        "The screens were recorded by running the portal with sample data (fictional people and companies).",
      links: "Links",
      github: "GitHub",
      license: "MIT License",
      contributing: "Contributing",
      security: "Security",
    },
  },
);

export function Intro() {
  const text = useText(TEXT);
  useHead(text.title, text.description);
  useScrollToHash();
  return (
    <div className="intro">
      <a className="skip-link" href="#intro-main">
        {text.skip}
      </a>
      <Header />
      <main id="intro-main" tabIndex={-1}>
        <Hero />
        <Problems />
        <ForUsers />
        <ForAdmins />
        <How />
        <Roles />
        <Security />
        <Cost />
        <Operations />
        <OpenSource />
        <Faq />
        <Start />
      </main>
      <Footer />
    </div>
  );
}

/** 題名と説明（検索や共有のときに出るもの）を、言語に合わせる。 */
function useHead(title: string, description: string) {
  useEffect(() => {
    document.title = title;
    document.querySelector('meta[name="description"]')?.setAttribute("content", description);
  }, [title, description]);
}

/** 節へのリンク（#）で開いたときは、その節へ動かす。中身は後から描くので、ブラウザーは動かせない。 */
function useScrollToHash() {
  useEffect(() => {
    const { hash } = window.location;
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, []);
}

/** 動きを減らす設定か。設定を変えたら、その場で従う。 */
const STILL = "(prefers-reduced-motion: reduce)";
function useReducedMotion() {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia(STILL);
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => window.matchMedia(STILL).matches,
  );
}

/** 初期設定の画面（setup.html）へのボタン。 */
function StartButton({ className }: { className: string }) {
  return (
    <a href="./setup.html" className={className}>
      {useText(TEXT).begin}
    </a>
  );
}

function Header() {
  const text = useText(TEXT);
  return (
    <header className="intro-header">
      <div className="intro-wrap intro-header__inner">
        <p className="intro-brand">
          <span className="intro-brand__mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" width="18" height="18" role="presentation">
              <path d="M6 23.5 16 7l10 16.5h-5.2L16 15.4l-4.8 8.1z" fill="currentColor" />
            </svg>
          </span>
          {text.name}
        </p>
        <nav className="intro-header__nav" aria-label={text.contents}>
          <ul>
            {CONTENTS.map((section) => (
              <li key={section}>
                <a href={`#${section}`}>{text.sections[section]}</a>
              </li>
            ))}
          </ul>
        </nav>
        <div className="intro-header__tools">
          <LanguageSwitch label={text.language} />
          <StartButton className="intro-button intro-button--primary" />
        </div>
      </div>
    </header>
  );
}

function Hero() {
  const text = useText(TEXT);
  return (
    <section className="intro-hero" aria-labelledby="intro-title">
      <div className="intro-wrap">
        <p className="intro-hero__eyebrow">{text.hero.eyebrow}</p>
        <h1 id="intro-title">{text.hero.title}</h1>
        <p className="intro-hero__lead">{text.hero.lead}</p>
        <p className="intro-hero__lead">{text.hero.more}</p>
        <p className="intro-actions">
          <StartButton className="intro-button intro-button--light" />
          <a className="intro-button intro-button--outline" href={REPOSITORY}>
            {text.source}
          </a>
        </p>
      </div>
    </section>
  );
}

/** 節の見出しと、リード文。 */
function Heading({ id, title, lead }: { id: string; title: string; lead?: string }) {
  return (
    <div className="intro-heading">
      <h2 id={`${id}-title`}>{title}</h2>
      {lead && <p>{lead}</p>}
    </div>
  );
}

function Problems() {
  const text = useText(TEXT).problems;
  return (
    <section id="problems" className="intro-section intro-wrap" aria-labelledby="problems-title">
      <Heading id="problems" title={text.title} lead={text.lead} />
      <ul className="intro-cards">
        {PROBLEMS.map(({ key, icon: Icon }) => (
          <li key={key} className="intro-card">
            <Icon className="intro-card__icon" size={22} aria-hidden="true" />
            <h3>{text.items[key].title}</h3>
            <p>{text.items[key].body}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ForUsers() {
  const text = useText(TEXT).users;
  return (
    <section id="users" className="intro-section intro-wrap" aria-labelledby="users-title">
      <Heading id="users" title={text.title} lead={text.lead} />
      <p className="intro-note">{text.recorded}</p>
      {FOR_USERS.map((name, index) => (
        <Feature key={name} name={name} reverse={index % 2 === 1} />
      ))}
      <h3 className="intro-subtitle">{text.more}</h3>
      <ul className="intro-cards intro-cards--small">
        {text.others.map((item) => (
          <li key={item.title} className="intro-card intro-card--flat">
            <h4>{item.title}</h4>
            <p>{item.body}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ForAdmins() {
  const text = useText(TEXT).admins;
  return (
    <section id="admins" className="intro-section intro-wrap" aria-labelledby="admins-title">
      <Heading id="admins" title={text.title} lead={text.lead} />
      {FOR_ADMINS.map((name, index) => (
        <Feature key={name} name={name} reverse={index % 2 === 1} />
      ))}
    </section>
  );
}

/** 画面の動き 1 つと、その説明。 */
function Feature({ name, reverse }: { name: Recorded; reverse: boolean }) {
  const words = useText(TEXT).recordings[name];
  const tall = RECORDINGS[name].height > RECORDINGS[name].width;
  const classes = [
    "intro-feature",
    reverse && "intro-feature--reverse",
    tall && "intro-feature--tall",
  ];
  return (
    <div className={classes.filter(Boolean).join(" ")}>
      <div className="intro-feature__text">
        <p className="intro-feature__step">{words.step}</p>
        <h3>{words.title}</h3>
        <p>{words.body}</p>
        {words.note && <p className="intro-feature__note">{words.note}</p>}
      </div>
      <Recording name={name} />
    </div>
  );
}

/**
 * 画面の録画。動きを減らす設定の人には、止まった画面（最後の絵）を出し、押せば動かせる。
 * 動いているものは、押せば止められる（GIF は途中で止められないので、最後の絵に替える）。
 * 英語の画面では、英語の画面で撮ったもの（`.en.gif`）を出す。まだ撮っていなければ、日本語の画面のもの。
 */
function Recording({ name }: { name: Recorded }) {
  const text = useText(TEXT);
  const words = text.recordings[name];
  const { language } = useLanguage();
  const still = useReducedMotion();
  // 押したら、その選び方に従う。押すまでは、端末の設定に従う。
  const [chosen, choose] = useState<boolean>();
  const [untranslated, setUntranslated] = useState(false);
  const moving = chosen ?? !still;
  const caption = useId();
  const { width, height } = RECORDINGS[name];
  const english = language === "en" && !untranslated;
  const file = `./media/${name}${english ? ".en" : ""}.${moving ? "gif" : "png"}`;
  return (
    <figure className="intro-shot">
      <img
        src={file}
        width={width}
        height={height}
        alt={words.alt}
        loading="lazy"
        decoding="async"
        onError={() => setUntranslated(english)}
      />
      <figcaption className="intro-shot__caption">
        <span id={caption}>{words.caption}</span>
        <button
          type="button"
          className="intro-shot__toggle"
          aria-describedby={caption}
          onClick={() => choose(!moving)}
        >
          {moving ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
          {moving ? text.stop : text.play}
        </button>
      </figcaption>
    </figure>
  );
}

function How() {
  const { language } = useLanguage();
  const text = useText(TEXT).how;
  return (
    <section id="how" className="intro-section intro-wrap" aria-labelledby="how-title">
      <Heading id="how" title={text.title} />
      <h3 className="intro-subtitle">{text.flowTitle}</h3>
      <ol className="intro-flow">
        {text.flow.map((step) => (
          <li key={step.title}>
            <strong>{step.title}</strong>
            <span>{step.body}</span>
          </li>
        ))}
      </ol>

      <h3 className="intro-subtitle" id="map-title">
        {text.mapTitle}
      </h3>
      <figure className="intro-map" aria-labelledby="map-title">
        <div className="intro-map__grid">
          <Node area="people" title={text.people.title} detail={text.people.detail} />
          <Arrow area="to-portal" label={text.toPortal} />
          <Node area="portal" title={text.portal.title} detail={text.portal.detail} />
          <Arrow area="to-github" label={text.toGitHub} />
          <Node area="github" title={text.repository.title} detail={text.repository.detail} />
          <Arrow area="to-azure" label={text.toAzure} />
          <div className="intro-map__node intro-map__node--azure">
            <strong>{text.azure.title}</strong>
            <ul>
              {text.azure.parts.map((part) => (
                <li key={part}>{part}</li>
              ))}
            </ul>
          </div>
        </div>
        <figcaption>{text.caption}</figcaption>
      </figure>
      <ul className="intro-links">
        <li>
          <a href={github("architecture", language)}>{text.architecture}</a>
        </li>
        <li>
          <a href={github("portal", language)}>{text.portalDesign}</a>
        </li>
      </ul>
    </section>
  );
}

function Node({ area, title, detail }: { area: string; title: string; detail: string }) {
  return (
    <div className={`intro-map__node intro-map__node--${area}`}>
      <strong>{title}</strong>
      <span>{detail}</span>
    </div>
  );
}

/** 構成図の矢印。向きは、画面の幅で変わる（intro.css）。 */
function Arrow({ area, label }: { area: string; label: string }) {
  return (
    <div className={`intro-map__arrow intro-map__arrow--${area}`}>
      <ArrowDown className="intro-map__icon" size={20} aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

function Roles() {
  const text = useText(TEXT).roles;
  return (
    <section id="roles" className="intro-section intro-wrap" aria-labelledby="roles-title">
      <Heading id="roles" title={text.title} lead={text.lead} />
      <ul className="intro-cards intro-cards--three">
        {ROLES.map(({ key, icon: Icon }) => {
          const role = text.items[key];
          return (
            <li key={key} className="intro-card">
              <Icon className="intro-card__icon" size={22} aria-hidden="true" />
              <h3>{role.title}</h3>
              <p className="intro-card__who">{role.who}</p>
              <ul className="intro-card__list">
                {role.can.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              <p className="intro-card__basis">
                <span>{text.basis}</span> {role.basis}
              </p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Security() {
  const { language } = useLanguage();
  const text = useText(TEXT).security;
  return (
    <section id="security" className="intro-section intro-wrap" aria-labelledby="security-title">
      <Heading id="security" title={text.title} lead={text.lead} />
      <ul className="intro-cards intro-cards--three">
        {SAFEGUARDS.map(({ key, icon: Icon, doc }) => (
          <li key={key} className="intro-card">
            <Icon className="intro-card__icon" size={22} aria-hidden="true" />
            <h3>{text.items[key].title}</h3>
            <p>{text.items[key].body}</p>
            <p className="intro-card__more">
              <a href={github(doc, language)}>{text.items[key].doc}</a>
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Cost() {
  const { language } = useLanguage();
  const text = useText(TEXT).cost;
  return (
    <section id="cost" className="intro-section intro-wrap" aria-labelledby="cost-title">
      <Heading id="cost" title={text.title} lead={text.lead} />
      <div className="intro-cost">
        <div className="intro-cost__profiles">
          {(["free", "production"] as const).map((profile) => (
            <div key={profile} className="intro-card intro-profile">
              <h3>
                <code>{profile}</code>
              </h3>
              <p>{text[profile].body}</p>
              <p className="intro-profile__price">
                <span>{text.estimate}</span>
                {text[profile].price}
              </p>
            </div>
          ))}
        </div>
        <div className="intro-cost__paid">
          <h3>{text.paidTitle}</h3>
          <ul className="intro-card__list">
            {text.paid.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>
      <ul className="intro-links">
        <li>
          <a href={github("architecture", language)}>{text.architecture}</a>
        </li>
        <li>
          <a href={github("portal", language)}>{text.portal}</a>
        </li>
        <li>
          <a href={github("cheaper", language)}>{text.cheaper}</a>
        </li>
      </ul>
    </section>
  );
}

function Operations() {
  const { language } = useLanguage();
  const text = useText(TEXT).operations;
  return (
    <section
      id="operations"
      className="intro-section intro-wrap"
      aria-labelledby="operations-title"
    >
      <Heading id="operations" title={text.title} lead={text.lead} />
      <dl className="intro-schedule">
        {text.items.map((item) => (
          <div key={item.when}>
            <dt>{item.when}</dt>
            <dd>{item.what}</dd>
          </div>
        ))}
      </dl>
      <p className="intro-schedule__people">{text.people}</p>
      <ul className="intro-links">
        <li>
          <a href={github("operations", language)}>{text.doc}</a>
        </li>
      </ul>
    </section>
  );
}

function OpenSource() {
  const { language } = useLanguage();
  const text = useText(TEXT).openSource;
  return (
    <section
      id="open-source"
      className="intro-section intro-wrap"
      aria-labelledby="open-source-title"
    >
      <div className="intro-band">
        <Heading id="open-source" title={text.title} lead={text.lead} />
        <ul className="intro-card__list">
          {text.points.map((point) => (
            <li key={point}>{point}</li>
          ))}
        </ul>
        <ul className="intro-links">
          <li>
            <a href={REPOSITORY}>{text.repository}</a>
          </li>
          <li>
            <a href={github("license", language)}>{text.license}</a>
          </li>
          <li>
            <a href={github("contributing", language)}>{text.contributing}</a>
          </li>
          <li>
            <a href={github("security", language)}>{text.security}</a>
          </li>
          <li>
            <a href={github("setup", language)}>{text.setup}</a>
          </li>
        </ul>
      </div>
    </section>
  );
}

function Faq() {
  const { language } = useLanguage();
  const text = useText(TEXT).faq;
  return (
    <section id="faq" className="intro-section intro-wrap" aria-labelledby="faq-title">
      <Heading id="faq" title={text.title} />
      <div className="intro-faq">
        {QUESTIONS.map(({ key, doc }) => (
          <details key={key}>
            <summary>{text.items[key].question}</summary>
            <p>{text.items[key].answer}</p>
            {doc && (
              <p>
                <a href={github(doc, language)}>{text.more}</a>
              </p>
            )}
          </details>
        ))}
      </div>
    </section>
  );
}

function Start() {
  const text = useText(TEXT);
  return (
    <section id="start" className="intro-section intro-wrap" aria-labelledby="start-title">
      <div className="intro-start">
        <Heading id="start" title={text.start.title} lead={text.start.lead} />
        <p className="intro-actions">
          <StartButton className="intro-button intro-button--primary" />
          <a className="intro-button intro-button--quiet" href={REPOSITORY}>
            {text.source}
          </a>
        </p>
        <p className="intro-start__label">{text.start.local}</p>
        <pre className="intro-code">
          <code>{DEMO_COMMANDS.join("\n")}</code>
        </pre>
      </div>
    </section>
  );
}

function Footer() {
  const { language } = useLanguage();
  const text = useText(TEXT).footer;
  return (
    <footer className="intro-footer">
      <div className="intro-wrap">
        <p>{text.recorded}</p>
        <ul className="intro-footer__links" aria-label={text.links}>
          <li>
            <a href={REPOSITORY}>{text.github}</a>
          </li>
          <li>
            <a href={github("license", language)}>{text.license}</a>
          </li>
          <li>
            <a href={github("contributing", language)}>{text.contributing}</a>
          </li>
          <li>
            <a href={github("security", language)}>{text.security}</a>
          </li>
        </ul>
      </div>
    </footer>
  );
}
