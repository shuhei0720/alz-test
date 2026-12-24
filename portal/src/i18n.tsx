// 画面の言語（ADR-0048）。日本語が正本で、英語の文言は日本語と同じ形の辞書に置く。
//
// - 利用者が選んだ言語は、ブラウザーに覚えておく。選んでいなければ、ブラウザーの言語が日本語なら日本語、
//   それ以外は英語。
// - API には、選んだ言語を Accept-Language で送る（api.ts）。API の返す文言（エラー、フォームの項目名など）
//   も、その言語になる。
// - 文言は、画面ごとに `defineText(日本語, 英語)` で置き、`useText` で選ぶ。英語の辞書は日本語の辞書と
//   同じ形でなければ、型の検査が通らない（訳し漏れは、ビルドで分かる）。
import { useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from "react";

export type Language = "ja" | "en";
export const LANGUAGES: { language: Language; label: string }[] = [
  { language: "ja", label: "日本語" },
  { language: "en", label: "English" },
];

const STORAGE_KEY = "alzportal.language";

function initialLanguage(): Language {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "ja" || stored === "en") return stored;
  } catch {
    // ブラウザーが保存を許さないときは、ブラウザーの言語で決める。
  }
  const preferred = window.navigator.languages?.[0] ?? window.navigator.language ?? "";
  return preferred.toLowerCase().startsWith("ja") ? "ja" : "en";
}

let current: Language = initialLanguage();
document.documentElement.lang = current;

/** いまの言語。部品の外（API の呼び出し、数や日付の書き方）から使う。 */
export function currentLanguage(): Language {
  return current;
}

/** 数や日付を書くときのロケール。 */
export function locale(): string {
  return current === "ja" ? "ja-JP" : "en-US";
}

type LanguageState = { language: Language; setLanguage: (language: Language) => void };

const LanguageContext = createContext<LanguageState>({
  language: current,
  setLanguage: () => undefined,
});

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [language, setState] = useState<Language>(current);
  const queryClient = useQueryClient();
  const setLanguage = useCallback(
    (next: Language) => {
      current = next;
      document.documentElement.lang = next;
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch {
        // 覚えておけなくても、この画面の間は切り替える。
      }
      setState(next);
      // API の返した文言も、選んだ言語で読み直す。
      void queryClient.invalidateQueries();
    },
    [queryClient],
  );
  const value = useMemo(() => ({ language, setLanguage }), [language, setLanguage]);
  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>;
}

export function useLanguage(): LanguageState {
  return useContext(LanguageContext);
}

/** 文字列の型を、文字列に広げる（`"題名"` ではなく `string`）。英語の辞書の型に使う。 */
type Widen<T> = T extends string
  ? string
  : T extends (...args: infer A) => infer R
    ? (...args: A) => Widen<R>
    : T extends readonly (infer U)[]
      ? Widen<U>[]
      : T extends object
        ? { [K in keyof T]: Widen<T[K]> }
        : T;

export type Text<T> = Record<Language, Widen<T>>;

/** 画面の文言。英語は、日本語と同じ鍵と型を持つ。 */
export function defineText<T>(ja: T, en: Widen<T>): Text<T> {
  return { ja: ja as Widen<T>, en };
}

/** いまの言語の文言。 */
export function useText<T>(text: Record<Language, T>): T {
  return text[useLanguage().language];
}

/** 部品の外で使う文言（いまの言語）。部品の中では `useText` を使う。 */
export function textOf<T>(text: Record<Language, T>): T {
  return text[current];
}
