// 読み込み中、0 件、失敗の表示。どの画面でも同じ部品を使う。
import { ArrowUpRight, CircleAlert, Inbox, RotateCw } from "lucide-react";
import { Component, type ReactNode } from "react";
import { useLocation } from "react-router";
import { defineText, useText } from "../i18n";
import { TEMPLATE } from "../template";
import { Callout } from "./Callout";

const TEXT = defineText(
  {
    loading: "読み込んでいます",
    failed: "読み込めませんでした。",
    title: "表示できませんでした",
    retry: "もう一度読み込む",
    staleTitle: "最新の状態を、読めていません",
    staleBody:
      "下に出ているのは、前に読めたときの内容です。読めるようになると、この知らせは消えます。",
    brokenTitle: "この画面を表示できませんでした",
    brokenBody: (link: ReactNode) => (
      <>
        ポータルの不具合です。ほかの画面は、メニューから使えます。読み込み直しても同じなら、{link}{" "}
        に、開いた画面と、その前にした操作を書いて知らせてください。
      </>
    ),
    issueLink: "ひな形のリポジトリの Issue",
    reload: "読み込み直す",
  },
  {
    loading: "Loading",
    failed: "Could not load.",
    title: "Could not show this",
    retry: "Load again",
    staleTitle: "The latest state could not be read",
    staleBody:
      "What is shown below is from the last time it could be read. This notice goes away once it can be read again.",
    brokenTitle: "This page could not be shown",
    brokenBody: (link: ReactNode) => (
      <>
        This is a fault in the portal. The other pages still work from the menu. If reloading does
        not help, report the page you opened and what you did before it in {link}.
      </>
    ),
    issueLink: "an issue on the template repository",
    reload: "Reload",
  },
);

export function Loading({ label, rows = 3 }: { label?: string; rows?: number }) {
  const text = useText(TEXT);
  return (
    <div role="status" aria-live="polite">
      <span className="visually-hidden">{label ?? text.loading}</span>
      <div className="loading" aria-hidden="true">
        {Array.from({ length: rows }, (_, index) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: 並びが変わらない飾りなので、位置を鍵にしてよい
          <div key={index} className="skeleton" style={{ height: 72 }} />
        ))}
      </div>
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state">
      <Inbox className="state__icon" size={28} aria-hidden="true" />
      <p className="state__title">{title}</p>
      {children && <div>{children}</div>}
    </div>
  );
}

/** 前に読めた内容を出したまま、読み直しに失敗しているときの知らせ（進み具合が、止まって見えるため）。 */
export function Stale({
  query,
}: {
  query: { isRefetchError: boolean; error: unknown; refetch: () => unknown };
}) {
  const text = useText(TEXT);
  if (!query.isRefetchError) return null;
  return (
    <div role="status">
      <Callout tone="warn" title={text.staleTitle}>
        <p>{query.error instanceof Error ? query.error.message : text.failed}</p>
        <p>{text.staleBody}</p>
        <p>
          <button type="button" className="button" onClick={() => query.refetch()}>
            <RotateCw size={15} aria-hidden="true" />
            {text.retry}
          </button>
        </p>
      </Callout>
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const text = useText(TEXT);
  const message = error instanceof Error ? error.message : text.failed;
  return (
    <div className="state" role="alert">
      <CircleAlert className="state__icon" size={28} aria-hidden="true" />
      <p className="state__title">{text.title}</p>
      <p>{message}</p>
      {onRetry && (
        <button type="button" className="button" onClick={onRetry}>
          <RotateCw size={15} aria-hidden="true" />
          {text.retry}
        </button>
      )}
    </div>
  );
}

class Boundary extends Component<
  { fallback: ReactNode; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

/** 画面の表示で起きた例外を受ける。真っ白にせず、枠を残す（ほかの画面へ移ると、元に戻る）。 */
export function PageBoundary({ children }: { children: ReactNode }) {
  const text = useText(TEXT);
  const { pathname } = useLocation();
  const fallback = (
    <div className="state" role="alert">
      <CircleAlert className="state__icon" size={28} aria-hidden="true" />
      <p className="state__title">{text.brokenTitle}</p>
      <p>
        {text.brokenBody(
          <a
            href={`https://github.com/${TEMPLATE}/issues/new/choose`}
            target="_blank"
            rel="noreferrer"
          >
            {text.issueLink}
            <ArrowUpRight size={13} aria-hidden="true" />
          </a>,
        )}
      </p>
      <button type="button" className="button" onClick={() => window.location.reload()}>
        <RotateCw size={15} aria-hidden="true" />
        {text.reload}
      </button>
    </div>
  );
  return (
    <Boundary key={pathname} fallback={fallback}>
      {children}
    </Boundary>
  );
}
