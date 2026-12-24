// 初期設定の途中のもの。ブラウザーに、1 日だけ覚えておく。
import type { Keys } from "./channel";
import type { App, Repository } from "./github";

const STORAGE_KEY = "alzsetup";
const KEEP = 24 * 60 * 60_000;

export type Saved = {
  at: number;
  /** App を作りに GitHub へ送ったときの、当てられない文字列。 */
  asked?: string;
  app?: App;
  repository?: Repository;
  /** 始めた作業。`after` は、始める前の、いちばん新しい実行の番号。 */
  work?: { keys: Keys; after: number };
  /** できあがったポータルの URL。 */
  portal?: string;
  /** 別の環境の初期設定を始める前の、できあがったもの。押し間違えたときに、戻る。 */
  previous?: Pick<Saved, "portal" | "repository">;
};

export function load(): Saved {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null") as Saved | null;
    if (saved && Date.now() - saved.at < KEEP) return saved;
  } catch {
    // 読めないものは、捨てる。
  }
  localStorage.removeItem(STORAGE_KEY);
  return { at: Date.now() };
}

export function store(saved: Saved) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
}
