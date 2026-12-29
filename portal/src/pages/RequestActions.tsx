// 申請を、承認する、差し戻す、取り下げる。
import { Check, Undo2 } from "lucide-react";
import { useState } from "react";
import { post, type RequestItem, type RequestState } from "../api";
import { Confirm } from "../components/Confirm";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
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

/** まだ決まっていない（承認も、差し戻しも、取り下げも、されていない）状態。 */
const UNDECIDED: RequestState[] = ["checking", "check_failed", "waiting"];

type Deciding = "approve" | "reject" | "withdraw" | null;

export function Actions({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(TEXT);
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
