// 申請 1 件。進み具合、変わるところ、理由、検査。
// 基盤管理者は、ここで承認するか、差し戻す。申請した人は、決まる前なら、取り下げられる。
// アカウントの作成は、承認のあと、申請した人がここで受け取る（はじめのパスワードを 1 回だけ出す）。
import { useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, Check, CircleDashed, Copy, KeyRound, Undo2, X } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import {
  ApiError,
  type Check as CheckRun,
  post,
  type Received,
  type RequestItem,
  type RequestState,
  type Session,
  useRequest,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Confirm } from "../components/Confirm";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, useText } from "../i18n";
import { EstimateTable } from "./RequestPurchase";
import { nameOf, RequestBadge, when } from "./Requests";

const TEXT = defineText(
  {
    loading: "申請を読み込んでいます",
    notFound: "申請が見つかりません",
    notFoundNote: "番号が違うか、あなたの申請ではありません。",
    toList: "申請の一覧へ",
    requests: "申請",
    state: "状態",
    id: "番号",
    asker: "聞いた人",
    requester: "申請した人",
    you: "（あなた）",
    separator: " ・ ",
    target: "対象",
    joinTeam: "入るチーム",
    platformSettings: "基盤の設定",
    reason: "申請の理由",
    steps: {
      pull: ["提出", "検査", "承認", "適用", "完了"],
      account: ["提出", "承認", "受け取り", "完了"],
    },
    progress: "申請の進み具合",
    stepDone: "（済み）",
    stepCurrent: "（いま）",
    stepFailed: "（失敗）",
    viewOnGitHub: "GitHub で見る",
    checkingTitle: "検査が動いています",
    checkingNote:
      "数分で終わります。検査に通ると、基盤管理者の承認を待ちます。この画面は、自動で変わります。",
    checkFailedTitle: "検査に通りませんでした",
    checkFailedAdmin:
      "下の「検査」から、原因を確かめられます。差し戻すと、申請した人が、直して出し直せます。",
    checkFailedUser:
      "このままでは、承認されません。取り下げて、内容を直してから、出し直してください。わからないときは、問い合わせてください。",
    waitingTitle: "承認を待っています",
    waitingAdmin:
      "検査に通りました。変わるところと理由を確かめて、承認するか、差し戻してください。承認すると、すぐに適用が始まります。",
    waitingUser: "検査に通りました。基盤管理者が承認すると、適用が始まります。",
    applyingEntra: "Entra ID に適用しています",
    applyingAzure: "Azure に適用しています",
    approved: (who: string) => `${who} が承認しました。`,
    applyingPlatform:
      "基盤のパイプラインが、適用しています。変わるところが多いと、30 分ほどかかります。",
    applyingTeam:
      "払い出しのパイプラインが、チームのグループとアプリの登録を作っています。数分かかります。",
    applyingLandingZone: "払い出しのパイプラインが、適用しています。数分から十数分かかります。",
    doneTitle: "適用が終わりました",
    approvedAnd: (who: string) => `${who} が承認し、`,
    donePlatform:
      "基盤の設定が変わりました。基盤がデプロイされていれば、Azure にも適用されています（されていなければ、次のデプロイで反映されます）。",
    doneTeam: "Entra ID に適用されました。チームの画面で確かめられます。",
    doneLandingZone: "Azure に適用されました。",
    applyFailedTitle: "適用の途中で、失敗しました",
    applyFailedAdmin: {
      before:
        "失敗した実行を確かめ、原因を直してから、GitHub でやり直してください。やり直しが通ると、この申請は完了になります。手順は ",
      link: "日々の運用の手順",
      after: " にあります。",
    },
    applyFailedUser: "基盤管理者が、原因を確かめます。申請を出し直す必要は、ありません。",
    rejectedTitle: "差し戻されました",
    requestAgain: { before: "内容を直して、", link: "もう一度、申請", after: "できます。" },
    withdrawnTitle: "取り下げました",
    notSentTitle: "GitHub に出せませんでした",
    notSentNote:
      "申請は、進んでいません。少し待って、同じ内容で、もう一度、申請してください。続くときは、基盤管理者に知らせてください。",
  },
  {
    loading: "Loading the request",
    notFound: "Request not found",
    notFoundNote: "The ID is wrong, or the request is not yours.",
    toList: "Back to requests",
    requests: "Requests",
    state: "State",
    id: "ID",
    asker: "Asked by",
    requester: "Requested by",
    you: " (you)",
    separator: " · ",
    target: "Target",
    joinTeam: "Team to join",
    platformSettings: "Platform settings",
    reason: "Reason for the request",
    steps: {
      pull: ["Submit", "Check", "Approve", "Apply", "Done"],
      account: ["Submit", "Approve", "Receive", "Done"],
    },
    progress: "Progress of the request",
    stepDone: " (done)",
    stepCurrent: " (current)",
    stepFailed: " (failed)",
    viewOnGitHub: "View on GitHub",
    checkingTitle: "The checks are running",
    checkingNote:
      "They finish in a few minutes. When the checks pass, the request waits for approval by a platform administrator. This page updates by itself.",
    checkFailedTitle: "The checks did not pass",
    checkFailedAdmin:
      "See the cause under “Checks” below. If you reject the request, the requester can fix it and send it again.",
    checkFailedUser:
      "The request cannot be approved as it is. Withdraw it, fix the content, and send it again. If you are not sure what to do, ask a question.",
    waitingTitle: "Waiting for approval",
    waitingAdmin:
      "The checks passed. Check the changes and the reason, then approve or reject. When you approve, applying starts right away.",
    waitingUser: "The checks passed. Applying starts when a platform administrator approves.",
    applyingEntra: "Applying to Entra ID",
    applyingAzure: "Applying to Azure",
    approved: (who: string) => `${who} approved it. `,
    applyingPlatform:
      "The platform pipeline is applying it. With many changes, it takes about 30 minutes.",
    applyingTeam:
      "The vending pipeline is creating the team's group and app registrations. It takes a few minutes.",
    applyingLandingZone:
      "The vending pipeline is applying it. It takes from a few minutes to about 15 minutes.",
    doneTitle: "Applying finished",
    approvedAnd: (who: string) => `${who} approved it, and `,
    donePlatform:
      "the platform settings were changed. If the platform is deployed, the change is also applied to Azure (if not, it is applied at the next deployment). ",
    doneTeam: "it was applied to Entra ID. You can check it on the team page. ",
    doneLandingZone: "it was applied to Azure. ",
    applyFailedTitle: "Failed while applying",
    applyFailedAdmin: {
      before:
        "Check the failed run, fix the cause, and re-run it on GitHub. When the re-run passes, this request becomes done. The steps are in ",
      link: "daily operations",
      after: ". ",
    },
    applyFailedUser:
      "A platform administrator will look into the cause. You do not need to send the request again.",
    rejectedTitle: "Rejected",
    requestAgain: { before: "You can fix the content and ", link: "request again", after: "." },
    withdrawnTitle: "Withdrawn",
    notSentTitle: "Could not send to GitHub",
    notSentNote:
      "The request did not go ahead. Wait a moment and make the same request again. If it keeps happening, tell a platform administrator.",
  },
);

const ACCOUNT_TEXT = defineText(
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

const DECIDE_TEXT = defineText(
  {
    approve: "承認する",
    reject: "差し戻す",
    withdraw: "取り下げる",
    onlyChecked: "承認できるのは、検査に通った申請だけです。",
    approveTitle: "この申請を承認しますか",
    approving: "承認しています",
    approveAccount:
      "承認すると、申請した人が、アカウントを受け取れるようになります（はじめのパスワードは、申請した人だけに出ます）。承認した人として、あなたの名前が記録に残ります。",
    approveChange: {
      before: "承認すると、この変更が ",
      after: (platform: boolean) =>
        ` に入り、${platform ? "基盤" : "払い出し"}のパイプラインが、Azure に適用します。承認した人として、あなたの名前が記録に残ります。`,
    },
    purchaseStrong: "予約を買います。取り消せません。",
    purchaseRest: "買う直前に、Azure の見積もりが上限を超えていれば、買わずに止まります。",
    rejectTitle: "この申請を差し戻しますか",
    rejecting: "差し戻しています",
    rejectNote: "差し戻すと、この申請は終わります。申請した人は、直して、出し直せます。",
    rejectReason: "差し戻す理由（申請した人に見えます）",
    withdrawTitle: "この申請を取り下げますか",
    withdrawing: "取り下げています",
    withdrawNote: "取り下げると、この申請は終わります。あとから、同じ内容で出し直せます。",
  },
  {
    approve: "Approve",
    reject: "Reject",
    withdraw: "Withdraw",
    onlyChecked: "Only requests that passed the checks can be approved.",
    approveTitle: "Approve this request?",
    approving: "Approving",
    approveAccount:
      "When you approve, the requester can receive the account (the initial password is shown only to the requester). Your name is recorded as the approver.",
    approveChange: {
      before: "When you approve, this change goes into ",
      after: (platform: boolean) =>
        `, and the ${platform ? "platform" : "vending"} pipeline applies it to Azure. Your name is recorded as the approver.`,
    },
    purchaseStrong: "This buys reservations. It cannot be undone.",
    purchaseRest:
      " Just before buying, if the quote from Azure is over the limit, it stops without buying.",
    rejectTitle: "Reject this request?",
    rejecting: "Rejecting",
    rejectNote: "Rejecting ends this request. The requester can fix it and send it again.",
    rejectReason: "Reason for rejecting (the requester can see it)",
    withdrawTitle: "Withdraw this request?",
    withdrawing: "Withdrawing",
    withdrawNote: "Withdrawing ends this request. You can send the same request again later.",
  },
);

const CONTENT_TEXT = defineText(
  {
    separator: " ・ ",
    changes: "変わるところ",
    changesAccount: "作る人（名前は、ポータルの記録にだけ置き、リポジトリには出しません）",
    changesNote: "定義のうち、この申請で変わる項目",
    item: "項目",
    now: "いま",
    requested: "申請の内容",
    none: "（なし）",
    removed: "（外す）",
    estimate: "概算",
    estimateNote:
      "受け付けたときの、小売価格からの概算（期間の全体の総額）。買う直前に、Azure の見積もりで上限と比べ直します。",
    noEstimate:
      "受け付けたときには、概算を出せませんでした。承認の前の検査（plan）が、金額を確かめます。",
    checks: { running: "実行中", passed: "合格", failed: "失敗" },
    checksTitle: "検査",
    checksNote: "設定の検証と、Azure に何が起きるかの確認（plan）。",
    pullRequest: "GitHub の PR",
    log: "ログ",
    reasons: (name: string) => `${name} の落ちた理由`,
    sendFailed: "送れませんでした。",
    question: "内容",
    answerTitle: "基盤管理者の答え",
    answer: "答え",
    sending: "送っています",
    send: "答える",
    noAnswer: "まだ、答えていません。答えると、ここに出ます。",
  },
  {
    separator: " · ",
    changes: "Changes",
    changesAccount:
      "The person to create (the name is kept only in the portal's records, not in the repository)",
    changesNote: "Items of the definition that this request changes",
    item: "Item",
    now: "Now",
    requested: "Requested",
    none: "(none)",
    removed: "(removed)",
    estimate: "Estimate",
    estimateNote:
      "The estimate from retail prices when the request was received (the total for the whole term). Just before buying, it is checked again against the limit with a quote from Azure.",
    noEstimate:
      "No estimate could be made when the request was received. The check before approval (plan) checks the amount.",
    checks: { running: "Running", passed: "Passed", failed: "Failed" },
    checksTitle: "Checks",
    checksNote: "Validation of the settings, and what will happen in Azure (plan). ",
    pullRequest: "Pull request on GitHub",
    log: "Log",
    reasons: (name: string) => `Why ${name} failed`,
    sendFailed: "Could not send.",
    question: "Details",
    answerTitle: "Answer from the platform administrator",
    answer: "Answer",
    sending: "Sending",
    send: "Send the answer",
    noAnswer: "No answer yet. The answer will appear here.",
  },
);

/** まだ決まっていない（承認も、差し戻しも、取り下げも、されていない）状態。 */
const UNDECIDED: RequestState[] = ["checking", "check_failed", "waiting"];

export function RequestDetail({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { id } = useParams();
  const request = useRequest(id);
  const client = useQueryClient();
  // 受け取ったアカウント。この画面にいる間だけ持つ（読み込み直すと、消える）。
  // どの申請のものかも持つ。画面の中のリンクで、ほかの申請に移っても、そちらには出さない。
  const [kept, setKept] = useState<{ id: string; upn: string; password: string } | null>(null);
  const received = kept && kept.id === id ? kept : null;

  // 適用が終わったら、サブスクリプションを読み直す（権限や、新しい払い出しが、変わっている）。
  const state = request.data?.state;
  const before = useRef(state);
  useEffect(() => {
    if (before.current && before.current !== state) {
      client.invalidateQueries({ queryKey: ["requests"], exact: true });
      if (state === "done") client.invalidateQueries({ queryKey: ["subscriptions"] });
    }
    before.current = state;
  }, [state, client]);

  if (request.isPending) return <Loading label={text.loading} />;
  if (request.isLoadingError) {
    if (request.error instanceof ApiError && request.error.status === 404) {
      return (
        <Empty title={text.notFound}>
          <p>{text.notFoundNote}</p>
          <p>
            <Link className="button" to="/requests">
              {text.toList}
            </Link>
          </p>
        </Empty>
      );
    }
    return <ErrorState error={request.error} onRetry={() => request.refetch()} />;
  }

  const item = request.data;
  const account = item.kind === "account";
  const changed = (next: RequestItem) => {
    client.setQueryData(["requests", next.id], next);
    client.invalidateQueries({ queryKey: ["requests"], exact: true });
  };
  const receive = async () => {
    // パスワードは、問い合わせの結果（キャッシュ）には入れない。
    const { upn, password, ...next } = await post<Received>(`/api/requests/${item.id}/account`, {});
    setKept({ id: item.id, upn, password });
    changed(next);
  };
  return (
    <>
      <p className="crumbs">
        <Link to="/requests">{text.requests}</Link> › <span className="mono">{item.id}</span>
      </p>
      <article className="entry">
        <h1 className="entry__title">{nameOf(item)}</h1>
        <div className="entry__body">
          <dl className="kv">
            <dt>{text.state}</dt>
            <dd>
              <RequestBadge state={item.state} />
            </dd>
            <dt>{text.id}</dt>
            <dd className="mono">{item.id}</dd>
            <dt>{item.kind === "inquiry" ? text.asker : text.requester}</dt>
            <dd>
              {item.who}
              {item.mine && text.you}
              {text.separator}
              {when(item.at)}
            </dd>
            {item.landing_zone && (
              <>
                <dt>{text.target}</dt>
                <dd>
                  {item.display_name} <span className="mono">{item.landing_zone}</span>
                </dd>
              </>
            )}
            {item.team && (
              <>
                <dt>{account ? text.joinTeam : text.target}</dt>
                <dd>
                  <Link to={`/teams/${item.team}`}>
                    {account ? item.team : item.display_name || item.team}
                  </Link>{" "}
                  {!account && <span className="mono">{item.team}</span>}
                </dd>
              </>
            )}
            {item.platform && (
              <>
                <dt>{text.target}</dt>
                <dd>{text.platformSettings}</dd>
              </>
            )}
          </dl>
          {item.kind !== "inquiry" && <Track item={item} />}
          {received ? (
            <Password upn={received.upn} password={received.password} />
          ) : (
            <Guide item={item} admin={session.user.admin} onReceive={receive} />
          )}
          <Actions item={item} admin={session.user.admin} onChanged={changed} />
        </div>
      </article>

      {item.kind === "inquiry" ? (
        <Question item={item} admin={session.user.admin} onChanged={changed} />
      ) : (
        <>
          <Changes item={item} />
          {item.kind === "purchase" && <Purchase item={item} />}
          <section className="entry" aria-labelledby="reason-title">
            <h2 className="entry__title" id="reason-title">
              {text.reason}
            </h2>
            <div className="entry__body">
              <p className="quote">{item.reason}</p>
            </div>
          </section>
          <Checks item={item} />
        </>
      )}
    </>
  );
}

// --- 進み具合 --------------------------------------------------------------

/** 進み具合の段と、状態ごとの位置。`at` は、進んでいるところ（その前は、済んでいる）。 */
type Steps = {
  steps: keyof (typeof TEXT)["ja"]["steps"];
  at: Partial<Record<RequestState, { at: number; failed?: boolean }>>;
};

/** PR にする申請。 */
const PULL: Steps = {
  steps: "pull",
  at: {
    checking: { at: 1 },
    check_failed: { at: 1, failed: true },
    waiting: { at: 2 },
    applying: { at: 3 },
    apply_failed: { at: 3, failed: true },
    done: { at: 5 },
  },
};

const TRACKS: Record<string, Steps> = {
  // アカウントの作成は、PR にしない。承認のあと、申請した人が受け取る。
  account: {
    steps: "account",
    at: {
      waiting: { at: 1 },
      ready: { at: 2 },
      apply_failed: { at: 2, failed: true },
      done: { at: 4 },
    },
  },
};

function Track({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
  const track = TRACKS[item.kind] ?? PULL;
  const position = track.at[item.state];
  // 差し戻し、取り下げで終わったものには、出さない。
  if (!position) return null;
  return (
    <ol className="track" aria-label={text.progress}>
      {text.steps[track.steps].map((label, index) => {
        const step =
          index < position.at
            ? "done"
            : index > position.at
              ? "todo"
              : position.failed
                ? "failed"
                : "current";
        return (
          <li key={label} data-state={step} aria-current={step === "current" ? "step" : undefined}>
            <span className="track__mark" aria-hidden="true">
              {step === "done" ? (
                <Check size={13} />
              ) : step === "failed" ? (
                <X size={13} />
              ) : (
                index + 1
              )}
            </span>
            <span>
              {label}
              <span className="visually-hidden">
                {step === "done"
                  ? text.stepDone
                  : step === "current"
                    ? text.stepCurrent
                    : step === "failed"
                      ? text.stepFailed
                      : ""}
              </span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** いまの状態と、次に起きること。 */
function Guide({
  item,
  admin,
  onReceive,
}: {
  item: RequestItem;
  admin: boolean;
  onReceive: () => Promise<void>;
}) {
  const text = useText(TEXT);
  if (item.kind === "account" && ACCOUNT_STATES.includes(item.state)) {
    return <AccountGuide item={item} admin={admin} onReceive={onReceive} />;
  }
  const github = item.url && (
    <a href={item.url} target="_blank" rel="noreferrer">
      {text.viewOnGitHub}
      <ArrowUpRight size={13} aria-hidden="true" />
    </a>
  );
  switch (item.state) {
    case "checking":
      return (
        <Callout title={text.checkingTitle}>
          <p>{text.checkingNote}</p>
        </Callout>
      );
    case "check_failed":
      return (
        <Callout tone="danger" title={text.checkFailedTitle}>
          <p>{admin ? text.checkFailedAdmin : text.checkFailedUser}</p>
        </Callout>
      );
    case "waiting":
      return (
        <Callout tone={admin ? "warn" : "info"} title={text.waitingTitle}>
          <p>{admin ? text.waitingAdmin : text.waitingUser}</p>
        </Callout>
      );
    case "applying":
      return (
        <Callout title={item.team ? text.applyingEntra : text.applyingAzure}>
          <p>
            {text.approved(item.decided_by)}
            {item.platform
              ? text.applyingPlatform
              : item.team
                ? text.applyingTeam
                : text.applyingLandingZone}
          </p>
        </Callout>
      );
    case "done":
      return (
        <Callout title={text.doneTitle}>
          <p>
            {text.approvedAnd(item.decided_by)}
            {item.platform ? text.donePlatform : item.team ? text.doneTeam : text.doneLandingZone}
            {admin && github}
          </p>
        </Callout>
      );
    case "apply_failed":
      return (
        <Callout tone="danger" title={text.applyFailedTitle}>
          <p>
            {admin ? (
              <>
                {text.applyFailedAdmin.before}
                <Link to="/docs/OPS-003">{text.applyFailedAdmin.link}</Link>
                {text.applyFailedAdmin.after}
                {github}
              </>
            ) : (
              text.applyFailedUser
            )}
          </p>
        </Callout>
      );
    case "rejected":
      return (
        <Callout tone="warn" title={text.rejectedTitle}>
          <p className="quote">{item.note}</p>
          <p>
            {item.decided_by && (
              <>
                {item.decided_by}
                {text.separator}
              </>
            )}
            {item.decided_at && when(item.decided_at)}
          </p>
          {item.mine && (
            <p>
              {text.requestAgain.before}
              <Link to="/requests/new">{text.requestAgain.link}</Link>
              {text.requestAgain.after}
            </p>
          )}
        </Callout>
      );
    case "withdrawn":
      return <Callout title={text.withdrawnTitle} />;
    case "not_sent":
      return (
        <Callout tone="danger" title={text.notSentTitle}>
          <p>{text.notSentNote}</p>
        </Callout>
      );
    default:
      return null;
  }
}

/** アカウントの作成の申請で、書き分ける状態。差し戻し、取り下げは、ほかの申請と同じ。 */
const ACCOUNT_STATES: RequestState[] = ["waiting", "ready", "done", "apply_failed"];

/** アカウントの作成の、いまの状態と、次に起きること。 */
function AccountGuide({
  item,
  admin,
  onReceive,
}: {
  item: RequestItem;
  admin: boolean;
  onReceive: () => Promise<void>;
}) {
  const text = useText(ACCOUNT_TEXT);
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
function Password({ upn, password }: { upn: string; password: string }) {
  const text = useText(ACCOUNT_TEXT);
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

type Deciding = "approve" | "reject" | "withdraw" | null;

function Actions({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(DECIDE_TEXT);
  const [asking, setAsking] = useState<Deciding>(null);
  const [note, setNote] = useState("");
  if (!UNDECIDED.includes(item.state)) return null;

  const decide = async (action: Exclude<Deciding, null>, body: Record<string, string> = {}) => {
    onChanged(await post<RequestItem>(`/api/requests/${item.id}/${action}`, body));
    setAsking(null);
  };
  const close = () => setAsking(null);

  return (
    <>
      <p className="steps__actions">
        {admin && (
          <>
            <button
              type="button"
              className="button"
              disabled={item.state !== "waiting"}
              onClick={() => setAsking("approve")}
            >
              <Check size={15} aria-hidden="true" />
              {text.approve}
            </button>
            <button
              type="button"
              className="button button--danger"
              onClick={() => setAsking("reject")}
            >
              <Undo2 size={15} aria-hidden="true" />
              {text.reject}
            </button>
          </>
        )}
        {item.mine && (
          <button
            type="button"
            className="button button--ghost"
            onClick={() => setAsking("withdraw")}
          >
            {text.withdraw}
          </button>
        )}
      </p>
      {admin && item.state !== "waiting" && <p className="entry__note">{text.onlyChecked}</p>}

      {asking === "approve" && (
        <Confirm
          title={text.approveTitle}
          submit={text.approve}
          busyLabel={text.approving}
          onSubmit={() => decide("approve")}
          onClose={close}
        >
          {item.kind === "account" ? (
            <p>{text.approveAccount}</p>
          ) : (
            <p>
              {text.approveChange.before}
              <span className="mono">main</span>
              {text.approveChange.after(item.platform)}
            </p>
          )}
          {item.kind === "purchase" && (
            <p>
              <strong>{text.purchaseStrong}</strong>
              {text.purchaseRest}
            </p>
          )}
        </Confirm>
      )}
      {asking === "reject" && (
        <Confirm
          title={text.rejectTitle}
          submit={text.reject}
          busyLabel={text.rejecting}
          danger
          ready={note.trim().length >= 5}
          onSubmit={() => decide("reject", { note })}
          onClose={close}
        >
          <p>{text.rejectNote}</p>
          <label className="dialog__field">
            {text.rejectReason}
            <span className="form__input">
              <textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
            </span>
          </label>
        </Confirm>
      )}
      {asking === "withdraw" && (
        <Confirm
          title={text.withdrawTitle}
          submit={text.withdraw}
          busyLabel={text.withdrawing}
          danger
          onSubmit={() => decide("withdraw")}
          onClose={close}
        >
          <p>{text.withdrawNote}</p>
        </Confirm>
      )}
    </>
  );
}

// --- 中身 ------------------------------------------------------------------

function Changes({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  return (
    <section className="entry" aria-labelledby="changes-title">
      <h2 className="entry__title" id="changes-title">
        {text.changes}
      </h2>
      <p className="entry__note">
        {item.kind === "account" ? text.changesAccount : text.changesNote}
      </p>
      <div className="entry__body">
        <table className="plain stack" aria-label={text.changes}>
          <thead>
            <tr>
              <th scope="col">{text.item}</th>
              <th scope="col">{text.now}</th>
              <th scope="col">{text.requested}</th>
            </tr>
          </thead>
          <tbody>
            {item.changes.map((change) => (
              <tr key={`${change.label} ${change.before} ${change.after}`}>
                <th scope="row" className="plain__wrap">
                  {change.label}
                </th>
                <td data-label={text.now} className="diff">
                  {change.before || <span className="diff__none">{text.none}</span>}
                </td>
                <td data-label={text.requested} className="diff diff--after">
                  {change.after || <span className="diff__none">{text.removed}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** 予約の購入の申請の、受け付けたときの概算。 */
function Purchase({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  return (
    <section className="entry" aria-labelledby="estimate-title">
      <h2 className="entry__title" id="estimate-title">
        {text.estimate}
      </h2>
      <p className="entry__note">{text.estimateNote}</p>
      <div className="entry__body">
        {item.estimate ? <EstimateTable estimate={item.estimate} /> : <p>{text.noEstimate}</p>}
      </div>
    </section>
  );
}

const CHECKS = {
  running: { tone: "info", icon: CircleDashed },
  passed: { tone: "ok", icon: Check },
  failed: { tone: "danger", icon: X },
} as const;

function Checks({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  if (item.checks.length === 0) return null;
  return (
    <section className="entry" aria-labelledby="checks-title">
      <h2 className="entry__title" id="checks-title">
        {text.checksTitle}
      </h2>
      <p className="entry__note">
        {text.checksNote}
        {item.url && (
          <a href={item.url} target="_blank" rel="noreferrer">
            {text.pullRequest}
            <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        )}
      </p>
      <div className="entry__body">
        <ul className="checks">
          {item.checks.map((check) => (
            <CheckRow key={check.name} check={check} />
          ))}
        </ul>
      </div>
    </section>
  );
}

function CheckRow({ check }: { check: CheckRun }) {
  const text = useText(CONTENT_TEXT);
  const { tone, icon } = CHECKS[check.state];
  return (
    <li>
      <Badge tone={tone} icon={icon}>
        {text.checks[check.state]}
      </Badge>
      <span className="checks__name">{check.name}</span>
      {check.url && (
        <a href={check.url} target="_blank" rel="noreferrer">
          {text.log}
          <ArrowUpRight size={13} aria-hidden="true" />
        </a>
      )}
      {check.reasons.length > 0 && (
        <ul className="checks__reasons" aria-label={text.reasons(check.name)}>
          {check.reasons.map((reason) => (
            <li key={`${reason.title}\n${reason.message}`}>
              {reason.title && <strong>{reason.title}</strong>}
              <span className="checks__reason">{reason.message}</span>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

// --- 問い合わせ ------------------------------------------------------------

function Question({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(CONTENT_TEXT);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const answer = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onChanged(await post<RequestItem>(`/api/requests/${item.id}/answer`, { note }));
    } catch (failure) {
      const problems = failure instanceof ApiError ? failure.problems : [];
      setError(
        problems.map((problem) => problem.message).join(" / ") ||
          (failure instanceof Error ? failure.message : text.sendFailed),
      );
    }
    setBusy(false);
  };

  return (
    <>
      <section className="entry" aria-labelledby="question-title">
        <h2 className="entry__title" id="question-title">
          {text.question}
        </h2>
        <div className="entry__body">
          <p className="quote">{item.reason}</p>
        </div>
      </section>
      <section className="entry" aria-labelledby="answer-title">
        <h2 className="entry__title" id="answer-title">
          {text.answerTitle}
        </h2>
        <div className="entry__body">
          {item.note ? (
            <>
              <p className="quote">{item.note}</p>
              <p className="entry__note">
                {item.decided_by}
                {text.separator}
                {item.decided_at && when(item.decided_at)}
              </p>
            </>
          ) : admin ? (
            <form className="form" onSubmit={answer} noValidate>
              <div className="form__field">
                <label className="form__label" htmlFor="answer">
                  {text.answer}
                </label>
                <span className="form__input">
                  <textarea
                    id="answer"
                    rows={4}
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </span>
                {error && (
                  <p role="alert" className="form__error">
                    {error}
                  </p>
                )}
              </div>
              <p className="steps__actions">
                <button type="submit" className="button" disabled={busy || note.trim().length < 5}>
                  {busy ? text.sending : text.send}
                </button>
              </p>
            </form>
          ) : (
            <p>{text.noAnswer}</p>
          )}
        </div>
      </section>
    </>
  );
}
