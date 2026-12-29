// 使い捨ての GitHub App を作って、入れてもらう手順。`main` の保護と、ひな形の取り込みの画面が使う。
import { type ReactNode, useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { type App, installUrl } from "./github";

const TEXT = defineText(
  {
    how: "GitHub の画面へ移るので、次の順に押してください。終わると、この画面に戻ります。",
    create: "「Create GitHub App」を押す。",
    install: (repository: string) =>
      `続けて出る画面で「Only select repositories」を選び、${repository} だけを選んで「Install」を押す。`,
    start: "GitHub で始める",
    restart: "はじめからやり直す",
    installButton: "GitHub で入れる",
    problem: "できませんでした",
    retry: "もう一度試す",
    used: "使い終わった GitHub App は、もう何もできません。",
    remove: "GitHub の画面で消す",
  },
  {
    how: "You move to GitHub. Do these two things there, and you come back to this page.",
    create: "Choose Create GitHub App.",
    install: (repository: string) =>
      `On the next page, choose Only select repositories, select only ${repository}, and choose Install.`,
    start: "Start on GitHub",
    restart: "Start over",
    installButton: "Install on GitHub",
    problem: "Could not do this",
    retry: "Try again",
    used: "The GitHub App that was used can no longer do anything.",
    remove: "Delete it on GitHub",
  },
);

export function ThrowawaySteps({
  repository,
  app,
  begin,
  failure,
  onRetry,
  lead,
  children,
}: {
  repository: string;
  /** 作った App。まだ作っていなければ、なし。 */
  app?: App;
  begin: (repository: string) => Promise<void>;
  /** 前にやってみて、できなかった理由。 */
  failure: Error | null;
  onRetry: () => void;
  /** 何をするか。手順の前に出す。 */
  lead: ReactNode;
  /** 手順の後の説明。 */
  children: ReactNode;
}) {
  const text = useText(TEXT);
  const [error, setError] = useState("");
  const start = () => {
    setError("");
    begin(repository).catch((failed: Error) => setError(failed.message));
  };
  return (
    <>
      {failure && (
        <div role="alert">
          <Callout tone="danger" title={text.problem}>
            <p>{failure.message}</p>
            <p className="steps__actions">
              <button type="button" className="button" onClick={onRetry}>
                {text.retry}
              </button>
            </p>
          </Callout>
        </div>
      )}
      {lead}
      <p>{text.how}</p>
      <ol>
        <li>{text.create}</li>
        <li>{text.install(repository)}</li>
      </ol>
      {children}
      <p className="steps__actions">
        {app && (
          <a className="button" href={installUrl(app)}>
            {text.installButton}
          </a>
        )}
        <button type="button" className={app ? "button button--ghost" : "button"} onClick={start}>
          {app ? text.restart : text.start}
        </button>
      </p>
      {error && (
        <p role="alert" className="form__error">
          {error}
        </p>
      )}
    </>
  );
}

/** 終わった後に残る GitHub App の消し方。`href` は、その App の設定の画面。 */
export function UsedApp({ href }: { href: string }) {
  const text = useText(TEXT);
  return (
    <p>
      {text.used}{" "}
      <a href={href} target="_blank" rel="noreferrer">
        {text.remove}
      </a>
    </p>
  );
}
