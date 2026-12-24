// 文書の種類。読む人の多い順に並べる。
import type { DocumentKind } from "./api";
import { defineText } from "./i18n";

type Kind = { kind: DocumentKind; label: string; note: string };

export const KINDS = defineText<Kind[]>(
  [
    { kind: "guide", label: "利用者ガイド", note: "申請の手順、ネットワークとポリシーの決まり" },
    { kind: "operations", label: "運用手順", note: "初期設定、デプロイと削除、日々の運用" },
    { kind: "learn", label: "学習資料", note: "基盤管理者が、基盤の仕組みとコードを章ごとに学ぶ" },
    { kind: "design", label: "設計", note: "基盤とポータルの設計" },
    { kind: "requirements", label: "要件", note: "この基盤が満たすこと" },
    { kind: "decision", label: "設計判断の記録", note: "なぜそう決めたか" },
  ],
  [
    {
      kind: "guide",
      label: "User guides",
      note: "How to request, and the rules for networks and policies",
    },
    {
      kind: "operations",
      label: "Operations",
      note: "Initial setup, deploying and destroying, daily operations",
    },
    {
      kind: "learn",
      label: "Course",
      note: "Platform administrators learn how the platform and its code work, chapter by chapter",
    },
    { kind: "design", label: "Design", note: "Design of the platform and the portal" },
    { kind: "requirements", label: "Requirements", note: "What this platform provides" },
    { kind: "decision", label: "Decision records", note: "Why it was decided that way" },
  ],
);
