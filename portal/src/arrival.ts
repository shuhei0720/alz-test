// 画面を移ったときの、読む位置。
// 移ったら先頭から、見出し（#）を指していればその位置から、戻る・進むでは読んでいた位置から、見せる。
// ブラウザーに任せると、戻ったときに先頭に飛ぶ（中身を後から描くので、ブラウザーが戻す時点では、
// まだ前の画面がある）。それで、履歴の項目ごとに位置を覚えて、ここで戻す。

import { useEffect, useLayoutEffect } from "react";
import { useLocation, useNavigationType } from "react-router";

/** 履歴の項目（`location.key`）ごとの、読んでいた位置。 */
const POSITIONS = new Map<string, number>();

/** 戻す位置まで、本文が伸びるのを待つ時間の上限（ミリ秒）。 */
const PATIENCE = 5000;

/** 読む人が自分で動かしたら、戻すのをやめる。 */
const GESTURES = ["wheel", "touchstart", "keydown", "mousedown"] as const;

/** 読んでいた位置を覚え、戻る・進むで来たときに、そこへ戻す。画面の入り口で、1 回だけ呼ぶ。 */
export function useScrollMemory() {
  const { key } = useLocation();
  const navigation = useNavigationType();

  useEffect(() => {
    window.history.scrollRestoration = "manual";
  }, []);

  // 画面を描き替えたその場で、覚える先を、新しい履歴の項目に切り替える（`useLayoutEffect`）。
  // 後から切り替えると、描き替えで位置が動いたのを、前の画面の位置として覚えてしまう。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 履歴の項目が変わったときにだけ動かす
  useLayoutEffect(() => {
    const target = navigation === "POP" ? POSITIONS.get(key) : undefined;
    const keep = () => POSITIONS.set(key, window.scrollY);
    window.addEventListener("scroll", keep, { passive: true });
    if (target === undefined) return () => window.removeEventListener("scroll", keep);

    // 本文は、読み込みが終わってから伸びる。届くようになるまで、待つ。
    const reach = () => {
      window.scrollTo({ top: target });
      return Math.abs(window.scrollY - target) < 2;
    };
    const stop = () => {
      observer.disconnect();
      window.clearTimeout(timer);
      for (const name of GESTURES) window.removeEventListener(name, stop);
    };
    const observer = new ResizeObserver(() => reach() && stop());
    const timer = window.setTimeout(stop, PATIENCE);
    if (!reach()) {
      observer.observe(document.body);
      for (const name of GESTURES) window.addEventListener(name, stop, { passive: true });
    }
    return () => {
      stop();
      window.removeEventListener("scroll", keep);
    };
  }, [key]);
}

/**
 * 文書の本文が出たら、先頭から見せる。見出し（#）を指していれば、その位置へ移る。
 * 戻る・進むで来たときは、動かさない（`useScrollMemory` が、読んでいた位置に戻す）。
 */
export function useArrival(id: string | undefined, shown: boolean) {
  const { hash, key } = useLocation();
  const navigation = useNavigationType();
  // biome-ignore lint/correctness/useExhaustiveDependencies: 本文が表示されたときと、行き先が変わったときにだけ動かす
  useEffect(() => {
    if (!shown) return;
    const back = navigation === "POP";
    if (back && POSITIONS.has(key)) return;
    const target = hash ? document.getElementById(decodeURIComponent(hash.slice(1))) : null;
    if (target) target.scrollIntoView();
    else if (!back) window.scrollTo({ top: 0 });
  }, [id, hash, shown]);
}
