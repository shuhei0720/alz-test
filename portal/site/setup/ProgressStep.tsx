// 進み具合。止まったら、理由と、続けるボタンを出す。
import { useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useLanguage, useText } from "../../src/i18n";
import { session } from "./session";
import type { RunView, StepName, StepState } from "./types";

const TEXT = defineText(
  {
    names: {
      access: "作業の間の権限を付ける",
      seed: "常設部分を作る",
      key: "GitHub App の鍵を、キーコンテナーに入れる",
      commit: "設定を、リポジトリに書く",
      pipelines: "パイプラインで、ポータルを作る（40 分ほど）",
      portal: "ポータルが動いているか確かめる",
      restore: "作業の間の権限を外す",
    } as Record<StepName, string>,
    states: {
      waiting: "まだ",
      running: "実行中",
      done: "済み",
      failed: "止まりました",
    } as Record<StepState, string>,
    count: (count: number) => `${count} 件`,
    workflow: (done: boolean, ok: boolean) => (done ? (ok ? "成功" : "失敗") : "実行中"),
    keep: "この画面を閉じても、作業は続きます。同じブラウザーで開き直すと、続きを見られます。",
    failed: "途中で止まりました",
    retry: "やり直す",
    retrying: "始めています",
    retryBody: "「やり直す」を押すと、止まったところから続けます。",
    signIn: "上の「Azure にサインインする」で、もう一度サインインしてから、続けてください。",
    change: "設定を選び直す",
    held: "作業の間だけ付けた、テナントの最上位の権限を、まだ外せていません。「やり直す」を押すと、最後に外します。",
    ask: "プル リクエストを作ってください",
    askBody:
      "main が保護されているので、直接は書けません。下のボタンで GitHub を開き、プル リクエストを作ってください。検査が合格したらマージすると、続きが自動で進みます。",
    askButton: "プル リクエストを作る",
    error: "できませんでした。",
  },
  {
    names: {
      access: "Get the permissions for the work",
      seed: "Create the always-on part",
      key: "Store the GitHub App key in the key vault",
      commit: "Write the settings to the repository",
      pipelines: "Create the portal with the pipelines (about 40 minutes)",
      portal: "Check that the portal responds",
      restore: "Remove the permissions for the work",
    },
    states: { waiting: "Not yet", running: "Running", done: "Done", failed: "Stopped" },
    count: (count: number) => `${count} items`,
    workflow: (done: boolean, ok: boolean) => (done ? (ok ? "Succeeded" : "Failed") : "Running"),
    keep: "The work continues even if you close this page. Open it again in the same browser to see the progress.",
    failed: "The work stopped",
    retry: "Retry",
    retrying: "Starting",
    retryBody: "Retry continues from where it stopped.",
    signIn: "Sign in again under “Sign in to Azure” above, then continue.",
    change: "Change the settings",
    held: "The permissions at the top of the tenant, granted only for the work, are still there. Choose Retry, and they are removed at the end.",
    ask: "Create a pull request",
    askBody:
      "The main branch is protected, so the settings cannot be written to it directly. Open GitHub with the button below and create the pull request. Merge it once the check passes, and the rest continues by itself.",
    askButton: "Create the pull request",
    error: "Could not do this.",
  },
);

/** `.progress__steps` の見た目の名前。 */
const LOOK: Record<StepState, string> = {
  waiting: "queued",
  running: "running",
  done: "succeeded",
  failed: "failed",
};

export function ProgressStep({ run, signedIn }: { run: RunView; signedIn: boolean }) {
  const text = useText(TEXT);
  const { language } = useLanguage();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const stopped = run.steps.find((step) => step.state === "failed");
  const asked = run.steps.find((step) => step.ask);

  const send = async (name: string) => {
    setBusy(true);
    setError("");
    try {
      await session.command(name);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.error);
    }
    setBusy(false);
  };

  return (
    <>
      {run.state === "running" && <p>{text.keep}</p>}
      <ol className="progress__steps" aria-live="polite">
        {run.steps.map((step, index) => (
          <li key={step.name} data-state={LOOK[step.state]}>
            <span className="progress__number" aria-hidden="true">
              {index + 1}
            </span>
            <span className="progress__name">
              {text.names[step.name]}
              {step.latest && <span className="setup__latest">{step.latest}</span>}
              {step.name === "pipelines" &&
                run.workflows.map((workflow) => (
                  <span key={workflow.name} className="setup__latest">
                    <a href={workflow.url} target="_blank" rel="noreferrer">
                      {workflow.name}
                    </a>{" "}
                    {text.workflow(workflow.done, workflow.ok)}
                  </span>
                ))}
            </span>
            <span className="progress__state">
              {step.count > 0 && `${text.count(step.count)} `}
              {text.states[step.state]}
            </span>
          </li>
        ))}
      </ol>
      {asked && (
        <div role="alert">
          <Callout tone="warn" title={text.ask}>
            <p>{text.askBody}</p>
            <p>
              <a className="button" href={asked.ask} target="_blank" rel="noreferrer">
                {text.askButton}
              </a>
            </p>
          </Callout>
        </div>
      )}
      {stopped && (
        <div role="alert">
          <Callout tone="danger" title={text.failed}>
            {/* パイプラインが失敗したときは、失敗したところを 1 行ずつ出す。 */}
            <p style={{ whiteSpace: "pre-line" }}>{stopped.error?.[language]}</p>
            {run.held && <p>{text.held}</p>}
            <p>{signedIn ? text.retryBody : text.signIn}</p>
            <p className="steps__actions">
              <button
                type="button"
                className="button"
                disabled={busy || !signedIn}
                onClick={() => void send("retry")}
              >
                {busy ? text.retrying : text.retry}
              </button>
              <button
                type="button"
                className="button button--ghost"
                disabled={busy}
                onClick={() => void send("change")}
              >
                {text.change}
              </button>
            </p>
            {error && <p className="form__error">{error}</p>}
          </Callout>
        </div>
      )}
    </>
  );
}
