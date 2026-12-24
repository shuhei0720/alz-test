// `main` を保護する画面。初期設定の終わりと、ポータルの「管理」から開く。
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { Frame } from "./Frame";
import { installUrl } from "./github";
import { begin, load, type Protection, resume } from "./protection";
import { load as loadSetup } from "./saved";

const TEXT = defineText(
  {
    title: "main を保護する",
    sub: "検査に通らない変更を、main に入れない",
    lead: (repository: string) =>
      `${repository} の main に入れる前に、プル リクエストと、検査（Static checks）の合格を必須にします。`,
    how: "GitHub の画面へ移るので、次の順に押してください。終わると、この画面に戻ります。",
    create: "「Create GitHub App」を押す。",
    install: (repository: string) =>
      `続けて出る画面で「Only select repositories」を選び、${repository} だけを選んで「Install」を押す。`,
    why: "作るのは、この設定にだけ使う、使い捨ての GitHub App です。設定が終わると、自動でリポジトリから外し、鍵も捨てます。",
    start: "GitHub で始める",
    restart: "はじめからやり直す",
    installButton: "GitHub で入れる",
    working: "GitHub に設定しています",
    problem: "できませんでした",
    retry: "もう一度試す",
    unknown: "保護するリポジトリが、分かりません",
    unknownBody: "ポータルの「管理」か、初期設定の画面から、開いてください。",
    done: "main を保護しました",
    doneBody: "ポータルの「管理」で「確かめ直す」を押すと、「済み」に変わります。",
    used: "使い終わった GitHub App は、もう何もできません。",
    remove: "GitHub の画面で消す",
    portal: "ポータルを開く",
  },
  {
    title: "Protect main",
    sub: "Keep changes that fail the checks out of main",
    lead: (repository: string) =>
      `Requires a pull request and passing checks (Static checks) before anything goes into main of ${repository}.`,
    how: "You move to GitHub. Do these two things there, and you come back to this page.",
    create: "Choose Create GitHub App.",
    install: (repository: string) =>
      `On the next page, choose Only select repositories, select only ${repository}, and choose Install.`,
    why: "This creates a throwaway GitHub App that is used only for this setting. When it is done, the app is removed from the repository and its key is thrown away.",
    start: "Start on GitHub",
    restart: "Start over",
    installButton: "Install on GitHub",
    working: "Setting it up on GitHub",
    problem: "Could not do this",
    retry: "Try again",
    unknown: "The repository to protect is unknown",
    unknownBody: "Open this page from the Admin page of the portal, or from the setup page.",
    done: "main is protected",
    doneBody: "On the Admin page of the portal, choose Check again to see it as done.",
    used: "The GitHub App that was used can no longer do anything.",
    remove: "Delete it on GitHub",
    portal: "Open the portal",
  },
);

export function ProtectApp() {
  const text = useText(TEXT);
  const found = useQuery({ queryKey: ["protection"], queryFn: resume });
  const { repository, app, used } = found.data ?? load();
  return (
    <Frame title={text.title} sub={text.sub}>
      {used ? (
        <Done repository={repository} used={used} />
      ) : !repository ? (
        <Callout tone="warn" title={text.unknown}>
          <p>{text.unknownBody}</p>
        </Callout>
      ) : found.isFetching ? (
        <p role="status">{text.working}</p>
      ) : (
        <>
          {found.error && (
            <div role="alert">
              <Callout tone="danger" title={text.problem}>
                <p>{found.error.message}</p>
                <p className="steps__actions">
                  <button type="button" className="button" onClick={() => void found.refetch()}>
                    {text.retry}
                  </button>
                </p>
              </Callout>
            </div>
          )}
          <p>{text.lead(repository)}</p>
          <p>{text.how}</p>
          <ol>
            <li>{text.create}</li>
            <li>{text.install(repository)}</li>
          </ol>
          <p>{text.why}</p>
          <Actions repository={repository} app={app} />
        </>
      )}
    </Frame>
  );
}

function Actions({ repository, app }: Pick<Protection, "repository" | "app">) {
  const text = useText(TEXT);
  const [error, setError] = useState("");
  const start = () => {
    setError("");
    begin(repository).catch((failure: Error) => setError(failure.message));
  };
  return (
    <>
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

function Done({ repository, used }: { repository: string; used: string }) {
  const text = useText(TEXT);
  // この端末で初期設定をしたリポジトリなら、ポータルの場所を知っている。
  const setup = loadSetup();
  const portal = setup.repository?.name === repository && setup.portal;
  return (
    <>
      <Callout title={text.done}>
        <p>{text.doneBody}</p>
        {portal && (
          <p>
            <a className="button" href={portal}>
              {text.portal}
            </a>
          </p>
        )}
      </Callout>
      <p>
        {text.used}{" "}
        <a href={used} target="_blank" rel="noreferrer">
          {text.remove}
        </a>
      </p>
    </>
  );
}
