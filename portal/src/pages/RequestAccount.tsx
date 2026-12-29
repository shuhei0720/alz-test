// アカウントの申請の案内。はじめのパスワードは、申請した人が、ここで 1 回だけ受け取る。
import { Copy, KeyRound } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import type { RequestItem, RequestState } from "../api";
import { Callout } from "../components/Callout";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    teamPage: "チームの画面",
    receiveFailed: "受け取れませんでした。",
    waitingTitle: "承認を待っています",
    waitingAdmin: "作る人と理由を確かめて、承認するか、差し戻してください。",
    waitingUser: "基盤管理者が承認すると、この画面で、アカウントを受け取れます。",
    readyOtherTitle: "受け取りを待っています",
    readyOther: (who: string) =>
      `${who} が承認しました。申請した人が、この画面でアカウントを作り、はじめのパスワードを受け取ります。`,
    readyTitle: "アカウントを受け取れます",
    ready: (who: string) =>
      `${who} が承認しました。押すと、アカウントを作り、はじめのパスワードを 1 回だけ出します。あとから出し直すことはできないので、本人に渡せるときに押してください。`,
    creating: "作っています",
    receive: "アカウントを作って、パスワードを受け取る",
    doneTitle: "アカウントを作りました",
    doneNote:
      "パスワードは、受け取ったときに 1 回だけ出しました。忘れたときは、問い合わせてください。",
    joined: { before: "チームに入れました。", after: "で確かめられます。" },
    notJoined: {
      before: "チームには、まだ入っていません。",
      after: "から、メンバーに足してください。",
    },
    failedTitle: "アカウントを作れませんでした",
    passwordTitle: "はじめのパスワード（この画面を離れると、二度と出ません）",
    signInName: "サインインの名前",
    password: "パスワード",
    handOver:
      "本人に、直接か、別々の経路で渡してください（チャットやメールに、サインインの名前と一緒に残さない）。本人は、はじめのサインインで、パスワードを変えます。",
    copied: "コピーしました",
    copy: "パスワードをコピー",
    copyFailed: "コピーできませんでした。上のパスワードを選んで、コピーしてください。",
    leave: "この画面を離れると、パスワードは二度と出ません。離れますか？",
  },
  {
    teamPage: "the team page",
    receiveFailed: "Could not receive the account.",
    waitingTitle: "Waiting for approval",
    waitingAdmin: "Check the person to create and the reason, then approve or reject.",
    waitingUser:
      "When a platform administrator approves, you can receive the account on this page.",
    readyOtherTitle: "Waiting to be received",
    readyOther: (who: string) =>
      `${who} approved it. The requester creates the account on this page and receives the initial password.`,
    readyTitle: "You can receive the account",
    ready: (who: string) =>
      `${who} approved it. Pressing the button creates the account and shows the initial password only once. It cannot be shown again later, so press it when you can hand it over to the person.`,
    creating: "Creating",
    receive: "Create the account and receive the password",
    doneTitle: "The account was created",
    doneNote:
      "The password was shown only once, when it was received. If it is lost, ask a question.",
    joined: { before: "Added to the team. You can check it on ", after: "." },
    notJoined: { before: "Not in the team yet. Add the person as a member on ", after: "." },
    failedTitle: "Could not create the account",
    passwordTitle: "Initial password (it is never shown again once you leave this page)",
    signInName: "Sign-in name",
    password: "Password",
    handOver:
      "Give it to the person directly, or through a separate channel (do not leave it in chat or e-mail together with the sign-in name). The person changes the password at the first sign-in.",
    copied: "Copied",
    copy: "Copy the password",
    copyFailed: "Could not copy. Select the password above and copy it.",
    leave: "Once you leave this page, the password is never shown again. Leave?",
  },
);

export const ACCOUNT_STATES: RequestState[] = ["waiting", "ready", "done", "apply_failed"];

/** アカウントの作成の、いまの状態と、次に起きること。 */
export function AccountGuide({
  item,
  admin,
  onReceive,
}: {
  item: RequestItem;
  admin: boolean;
  onReceive: () => Promise<void>;
}) {
  const text = useText(TEXT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const team = <Link to={`/teams/${item.team}`}>{text.teamPage}</Link>;
  const receive = async () => {
    setBusy(true);
    setError("");
    try {
      await onReceive();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.receiveFailed);
      setBusy(false);
    }
  };
  switch (item.state) {
    case "waiting":
      return (
        <Callout tone={admin ? "warn" : "info"} title={text.waitingTitle}>
          <p>{admin ? text.waitingAdmin : text.waitingUser}</p>
        </Callout>
      );
    case "ready":
      if (!item.mine) {
        return (
          <Callout title={text.readyOtherTitle}>
            <p>{text.readyOther(item.decided_by)}</p>
          </Callout>
        );
      }
      return (
        <Callout tone="warn" title={text.readyTitle}>
          <p>{text.ready(item.decided_by)}</p>
          <p>
            <button type="button" className="button" disabled={busy} onClick={receive}>
              <KeyRound size={15} aria-hidden="true" />
              {busy ? text.creating : text.receive}
            </button>
          </p>
          {error && (
            <p role="alert" className="form__error">
              {error}
            </p>
          )}
        </Callout>
      );
    case "done":
      return (
        <Callout title={text.doneTitle}>
          <p>{text.doneNote}</p>
          <p>
            {item.joined ? (
              <>
                {text.joined.before}
                {team}
                {text.joined.after}
              </>
            ) : (
              <>
                {text.notJoined.before}
                {team}
                {text.notJoined.after}
              </>
            )}
          </p>
        </Callout>
      );
    case "apply_failed":
      return (
        <Callout tone="danger" title={text.failedTitle}>
          <p>{item.note}</p>
        </Callout>
      );
    default:
      return null;
  }
}

/** 受け取ったアカウント。この画面を離れると、パスワードは二度と出ない。 */
export function Password({ upn, password }: { upn: string; password: string }) {
  const text = useText(TEXT);
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  useEffect(() => {
    // 閉じる、読み込み直す前に、確かめる。
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    // 画面の中のリンクで離れる前にも、確かめる（React が受け取る前に、止める）。
    const leave = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!link || link.getAttribute("target") === "_blank") return;
      if (!window.confirm(text.leave)) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", warn);
    document.addEventListener("click", leave, true);
    return () => {
      window.removeEventListener("beforeunload", warn);
      document.removeEventListener("click", leave, true);
    };
  }, [text.leave]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(password);
      setCopied("yes");
    } catch {
      // ブラウザーが、クリップボードへの書き込みを断った。
      setCopied("failed");
    }
  };
  return (
    <Callout tone="warn" title={text.passwordTitle}>
      <dl className="kv">
        <dt>{text.signInName}</dt>
        <dd className="mono">{upn}</dd>
        <dt>{text.password}</dt>
        <dd className="mono">{password}</dd>
      </dl>
      <p>{text.handOver}</p>
      <p>
        <button type="button" className="button button--ghost" onClick={copy}>
          <Copy size={15} aria-hidden="true" />
          {copied === "yes" ? text.copied : text.copy}
        </button>
      </p>
      {copied === "failed" && <p role="alert">{text.copyFailed}</p>}
    </Callout>
  );
}

// --- 決める ----------------------------------------------------------------
