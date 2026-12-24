// 枠（Shell）が、画面に渡すもの。サイドバーの場所と、メニューの欄に入れた「探す言葉」。
import { createContext, type ReactNode, useContext, useId } from "react";
import { createPortal } from "react-dom";

/** サイドバーの中の、画面ごとの箱を出す場所。 */
export const SideSlot = createContext<HTMLElement | null>(null);

/** メニューの「文書を探す」に入っている言葉。 */
export const SearchText = createContext("");

/** この画面だけの箱を、サイドバーに出す。 */
export function Side({ children }: { children: ReactNode }) {
  const slot = useContext(SideSlot);
  return slot ? createPortal(children, slot) : null;
}

/** サイドバーの箱。題と、その下の中身。 */
export function Module({
  title,
  nav = false,
  sticky = false,
  children,
}: {
  title: string;
  /** 中身がリンクの並びなら、移動のための領域にする。 */
  nav?: boolean;
  /** 画面を下へ動かしても、見えるところに残す。サイドバーの最後の箱にだけ使う。 */
  sticky?: boolean;
  children: ReactNode;
}) {
  const id = useId();
  const Tag = nav ? "nav" : "section";
  return (
    <Tag className={sticky ? "module module--sticky" : "module"} aria-labelledby={id}>
      <h2 className="module__title" id={id}>
        {title}
      </h2>
      <div className="module__body">{children}</div>
    </Tag>
  );
}
