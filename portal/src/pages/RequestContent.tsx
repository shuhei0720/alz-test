// 申請の中身。変わるところ、予約の見積もり、検査の結果、変える前の問い合わせ。
import { ArrowUpRight, Check, CircleDashed, X } from "lucide-react";
import { type FormEvent, useState } from "react";
import { ApiError, type Check as CheckRun, post, type RequestItem } from "../api";
import { Badge } from "../components/Badge";
import { defineText, useText } from "../i18n";
import { EstimateTable } from "./RequestPurchase";
import { when } from "./Requests";

const TEXT = defineText(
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
    failedTitle: "失敗したところ",
    failedNote: "適用のパイプラインで、失敗したジョブと、その理由。",
    failedRun: "GitHub の実行",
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
    failedTitle: "What failed",
    failedNote: "The jobs that failed in the apply pipeline, and why. ",
    failedRun: "Run on GitHub",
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

export function Changes({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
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
export function Purchase({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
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

export function Checks({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
  if (item.checks.length === 0) return null;
  // 適用が失敗した申請では、PR の検査ではなく、適用のパイプラインの、失敗したジョブが入っている。
  const applying = item.state === "apply_failed";
  return (
    <section className="entry" aria-labelledby="checks-title">
      <h2 className="entry__title" id="checks-title">
        {applying ? text.failedTitle : text.checksTitle}
      </h2>
      <p className="entry__note">
        {applying ? text.failedNote : text.checksNote}
        {item.url && (
          <a href={item.url} target="_blank" rel="noreferrer">
            {applying ? text.failedRun : text.pullRequest}
            <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        )}
      </p>
      <div className="entry__body">
        <ul className="checks">
          {item.checks.map((check) => (
            <CheckRow key={`${check.name}\n${check.url}`} check={check} />
          ))}
        </ul>
      </div>
    </section>
  );
}

function CheckRow({ check }: { check: CheckRun }) {
  const text = useText(TEXT);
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

export function Question({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(TEXT);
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
