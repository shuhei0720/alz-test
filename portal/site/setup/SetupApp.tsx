// 初期設定。上から順に進める 1 枚の画面。
//
// 画面は、GitHub Pages に置いた静的なファイルだけ。Azure の作業は、利用者のリポジトリの GitHub Actions
// （src/alzsetup）がする。どこまで進んだかは、作業が知らせてくる（session.ts）。
import type { ReactNode } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { Frame } from "./Frame";
import { ProgressStep } from "./ProgressStep";
import { RepositoryStep } from "./RepositoryStep";
import { SettingsStep } from "./SettingsStep";
import { SignInStep } from "./SignInStep";
import { session, useView, type View } from "./session";

const TEXT = defineText(
  {
    title: "Azure Landing Zones の初期設定",
    sub: "まだ何もないテナントに、ポータルを作る",
    lead: "上から順に進めると、最後に、あなた専用のポータルができます。その後の操作（基盤のデプロイ、申請、削除）は、全部ポータルで行います。",
    time: "画面の操作は 10 分ほど、その後の自動の作業は 1 時間ほどです。",
    needs: "はじめる前に、用意するもの",
    needsList: [
      "GitHub のアカウント",
      "グローバル管理者のロールを持つ、Azure のアカウント",
      "空のサブスクリプション 4 つ（ポータル、管理、接続、セキュリティ）",
    ],
    steps: ["リポジトリをつなぐ", "Azure にサインインする", "設定を決める", "実行する"],
    trouble: "つながっていません",
    troubleBody:
      "そのまま待つと、自動でつなぎ直します。数分たっても直らないときは、GitHub で、GitHub App がリポジトリにインストールされたままかを確かめてください。",
    ended: "作業が、途中で終わっています",
    endedBody:
      "1 時間、操作がなかったか、GitHub の画面で止められたか、作業の準備が失敗しました。もう一度始めると、できたところはそのまま使って、続きから進めます。すぐにまた終わるときは、下の「作業の記録（GitHub）」で、赤い印の段を確かめてください。",
    log: "作業の記録（GitHub）",
    done: "ポータルができました",
    protect: "main を保護する",
    protectBody:
      "検査に通らない変更が、main に入らないようにします。GitHub の画面で、ボタンを 2 回押すだけです。",
    open: "ポータルを開く",
    openBody:
      "サインインしてください。あなたが、最初の管理者です。「管理」の画面で、基盤の構成を選んでデプロイします。",
    another: "別の環境の初期設定を始める",
    previous: "前に作ったポータルがあります",
    previousBody: "間違えてこの画面を開いたときは、前の画面に戻れます。",
    back: "前の画面に戻る",
  },
  {
    title: "Azure Landing Zones setup",
    sub: "Create the portal in a tenant that has nothing yet",
    lead: "Work from top to bottom, and you end up with your own portal. Everything after that (deploying the platform, requests, removal) happens in the portal.",
    time: "The screens take about 10 minutes. The automated work after that takes about an hour.",
    needs: "What you need before you start",
    needsList: [
      "A GitHub account",
      "An Azure account with the Global Administrator role",
      "Four empty subscriptions (portal, management, connectivity, security)",
    ],
    steps: ["Connect a repository", "Sign in to Azure", "Choose the settings", "Run"],
    trouble: "Not connected",
    troubleBody:
      "Wait here, and the page reconnects by itself. If it stays like this for several minutes, check on GitHub that the GitHub App is still installed on the repository.",
    ended: "The work ended before it finished",
    endedBody:
      "There was no activity for an hour, it was stopped on GitHub, or preparing the work failed. Start it again: what is already done stays, and the work continues from there. If it ends again right away, open “Log of the work (GitHub)” below and look at the step with a red mark.",
    log: "Log of the work (GitHub)",
    done: "Your portal is ready",
    protect: "Protect main",
    protectBody:
      "Keeps changes that fail the checks out of main. It only takes two buttons on GitHub.",
    open: "Open the portal",
    openBody:
      "Sign in. You are its first administrator. On the Admin page, choose the configuration of the platform and deploy it.",
    another: "Set up another environment",
    previous: "You have a portal that you created earlier",
    previousBody: "If you opened this page by mistake, you can go back.",
    back: "Go back to that page",
  },
);

export function SetupApp() {
  const text = useText(TEXT);
  const view = useView();
  return (
    <Frame title={text.title} sub={text.sub}>
      {view.portal ? (
        <Done portal={view.portal} repository={view.repository?.name} />
      ) : (
        <Steps view={view} />
      )}
    </Frame>
  );
}

function Done({ portal, repository }: { portal: string; repository: string | undefined }) {
  const text = useText(TEXT);
  return (
    <>
      <Callout title={text.done}>
        <ol className="setup__next">
          {repository && (
            <li>
              <p>{text.protectBody}</p>
              <a className="button" href={`./protect.html#${repository}`}>
                {text.protect}
              </a>
            </li>
          )}
          <li>
            <p>{text.openBody}</p>
            <a className="button" href={portal}>
              {text.open}
            </a>
          </li>
        </ol>
      </Callout>
      <p>
        <button type="button" className="button button--ghost" onClick={() => session.another()}>
          {text.another}
        </button>
      </p>
    </>
  );
}

function Steps({ view }: { view: View }) {
  const text = useText(TEXT);
  const { state } = view;
  const run = state?.run;
  // いまする段。前の段が終わるまで、後の段は開かない。
  const current = !state?.connected ? 0 : run ? 3 : !state.person ? 1 : 2;
  return (
    <>
      {view.previous && !view.app && (
        <Callout title={text.previous}>
          <p>{text.previousBody}</p>
          <button type="button" className="button" onClick={() => session.back()}>
            {text.back}
          </button>
        </Callout>
      )}
      <p>{text.lead}</p>
      <p>{text.time}</p>
      {!view.app && (
        <Callout title={text.needs}>
          <ul>
            {text.needsList.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </Callout>
      )}
      {view.trouble && (
        <div role="alert">
          <Callout tone="warn" title={text.trouble}>
            <p>{view.trouble}</p>
            <p>{text.troubleBody}</p>
          </Callout>
        </div>
      )}
      {view.work === "ended" && (
        <div role="alert">
          <Callout tone="danger" title={text.ended}>
            <p>{text.endedBody}</p>
          </Callout>
        </div>
      )}
      <ol className="steps">
        <Step number={1} title={text.steps[0]} current={current}>
          <RepositoryStep view={view} />
        </Step>
        <Step number={2} title={text.steps[1]} current={current}>
          {state?.connected && <SignInStep state={state} />}
        </Step>
        <Step number={3} title={text.steps[2]} current={current}>
          {current === 2 && state && <SettingsStep tenant={state.person?.tenant ?? ""} />}
        </Step>
        <Step number={4} title={text.steps[3]} current={current}>
          {run && <ProgressStep run={run} signedIn={Boolean(state.person)} />}
        </Step>
      </ol>
      {view.runUrl && (
        <p>
          <a href={view.runUrl} target="_blank" rel="noreferrer">
            {text.log}
          </a>
        </p>
      )}
    </>
  );
}

function Step({
  number,
  title,
  current,
  children,
}: {
  number: number;
  title: string | undefined;
  current: number;
  children: ReactNode;
}) {
  const position = number - 1;
  const state = position < current ? "done" : position === current ? "current" : "waiting";
  return (
    <li
      className="steps__item"
      data-state={state}
      aria-current={state === "current" ? "step" : undefined}
    >
      <span className="steps__number" aria-hidden="true">
        {number}
      </span>
      <h2 className="steps__title">{title}</h2>
      {children && <div className="steps__body">{children}</div>}
    </li>
  );
}
