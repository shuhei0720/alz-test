// 申請の一覧。自分が出したもの。基盤管理者には、全員の分を出し、承認を待っているものを先に並べる。
import {
  Ban,
  Check,
  CircleDashed,
  Hourglass,
  KeyRound,
  type LucideIcon,
  MessageCircle,
  PenLine,
  Undo2,
  X,
} from "lucide-react";
import { Link } from "react-router";
import { type RequestItem, type RequestState, type Session, useRequests } from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Empty, ErrorState, Loading, Stale } from "../components/States";
import { timeName } from "../format";
import { defineText, textOf, useText } from "../i18n";

const STATES: Record<
  RequestState,
  { tone: "neutral" | "ok" | "warn" | "danger" | "info"; icon: LucideIcon }
> = {
  checking: { tone: "info", icon: CircleDashed },
  check_failed: { tone: "danger", icon: X },
  waiting: { tone: "warn", icon: Hourglass },
  applying: { tone: "info", icon: CircleDashed },
  ready: { tone: "warn", icon: KeyRound },
  done: { tone: "ok", icon: Check },
  apply_failed: { tone: "danger", icon: X },
  rejected: { tone: "danger", icon: Undo2 },
  withdrawn: { tone: "neutral", icon: Ban },
  not_sent: { tone: "danger", icon: X },
  open: { tone: "warn", icon: MessageCircle },
  answered: { tone: "ok", icon: Check },
};

const STATE_LABELS = defineText<Record<RequestState, string>>(
  {
    checking: "検査中",
    check_failed: "検査で失敗",
    waiting: "承認待ち",
    applying: "適用中",
    ready: "受け取り待ち",
    done: "完了",
    apply_failed: "適用で失敗",
    rejected: "差し戻し",
    withdrawn: "取り下げ",
    not_sent: "出せなかった",
    open: "回答待ち",
    answered: "回答済み",
  },
  {
    checking: "Checking",
    check_failed: "Check failed",
    waiting: "Waiting for approval",
    applying: "Applying",
    ready: "Ready to receive",
    done: "Done",
    apply_failed: "Apply failed",
    rejected: "Rejected",
    withdrawn: "Withdrawn",
    not_sent: "Not sent",
    open: "Waiting for an answer",
    answered: "Answered",
  },
);

const TEXT = defineText(
  {
    closedGitHub: "初期設定（GitHub との連携）が済むまで、申請は受け付けられません。",
    closedOperation: "基盤のデプロイか削除が動いています。終わるまで、申請は受け付けられません。",
    closedNotDeployed:
      "基盤がデプロイされていません。基盤管理者が基盤をデプロイすると、申請できるようになります。",
    nameOf: (title: string, target: string) => `${title}（${target}）`,
    title: "申請",
    intro:
      "サブスクリプションの払い出し、VNet、権限、予算、ポリシーの適用除外などを、ここから申請します。申請は、基盤管理者が承認すると、自動で適用されます。",
    newRequest: "新しい申請を出す",
    closedTitle: "いまは、申請を受け付けていません",
    closedNote: "これまでの申請を見ることと、問い合わせは、できます。",
    loading: "申請を読み込んでいます",
    waitingTitle: "あなたの対応を待っているもの",
    waitingNote: "検査に通った申請と、まだ答えていない問い合わせ",
    none: "いまは、ありません。",
    waitingLabel: "対応を待っているもの",
    all: "すべての申請",
    mine: "あなたの申請",
    newest: "新しい順",
    empty: "申請は、まだありません",
    emptyNote: "「新しい申請を出す」から、始められます。",
    request: "申請",
    id: "番号",
    who: "だれが",
    when: "いつ",
    state: "状態",
  },
  {
    closedGitHub:
      "Requests cannot be accepted until the initial setup (the GitHub connection) is done.",
    closedOperation:
      "A deployment or destruction of the platform is running. Requests cannot be accepted until it finishes.",
    closedNotDeployed:
      "The platform is not deployed. Requests can be made after a platform administrator deploys it.",
    nameOf: (title: string, target: string) => `${title} (${target})`,
    title: "Requests",
    intro:
      "Request subscription vending, VNets, access, budgets, policy exemptions and more here. When a platform administrator approves a request, it is applied automatically.",
    newRequest: "Make a new request",
    closedTitle: "Requests are not accepted right now",
    closedNote: "You can still see past requests and ask questions.",
    loading: "Loading requests",
    waitingTitle: "Waiting for you",
    waitingNote: "Requests that passed the checks, and questions not answered yet",
    none: "Nothing right now.",
    waitingLabel: "Waiting for you",
    all: "All requests",
    mine: "Your requests",
    newest: "Newest first",
    empty: "No requests yet",
    emptyNote: "Start with “Make a new request”.",
    request: "Request",
    id: "ID",
    who: "Who",
    when: "When",
    state: "State",
  },
);

/** まだ終わっていない状態。 */
export const UNFINISHED: RequestState[] = [
  "checking",
  "check_failed",
  "waiting",
  "applying",
  "ready",
  "apply_failed",
  "open",
];

/** 日時。読み上げや機械が読めるよう、`time` で囲む。 */
export function when(at: string) {
  return <time dateTime={at}>{timeName(at)}</time>;
}

export function RequestBadge({ state }: { state: RequestState }) {
  const labels = useText(STATE_LABELS);
  const { tone, icon } = STATES[state];
  return (
    <Badge tone={tone} icon={icon}>
      {labels[state]}
    </Badge>
  );
}

/**
 * 申請を受け付けられない理由。受け付けられるときは、空。
 * 基盤の設定を変える申請（`settings`）は、基盤がデプロイされていなくても、受け付ける。
 */
export function closedReason(platform: Session["platform"], settings = false) {
  const text = textOf(TEXT);
  if (platform.github_app !== "installed") {
    return text.closedGitHub;
  }
  if (platform.operation) {
    return text.closedOperation;
  }
  if (!platform.deployed && !settings) {
    return text.closedNotDeployed;
  }
  return "";
}

/** 申請の呼び名。「VNet の払い出しと拡張（営業ポータル）」の形。基盤の設定には、対象の名前がない。 */
export function nameOf(item: RequestItem) {
  if (item.kind === "inquiry") return item.display_name;
  const target = item.display_name || item.landing_zone || item.team;
  return target ? textOf(TEXT).nameOf(item.title, target) : item.title;
}

export function Requests({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { user, platform } = session;
  const requests = useRequests();
  const closed = closedReason(platform);
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
          <p className="steps__actions">
            <Link className="button" to="/requests/new">
              <PenLine size={15} aria-hidden="true" />
              {text.newRequest}
            </Link>
          </p>
        </div>
      </header>

      {closed && (
        <Callout tone="warn" title={text.closedTitle}>
          <p>
            {closed} {text.closedNote}
          </p>
        </Callout>
      )}

      {requests.isPending ? (
        <Loading label={text.loading} />
      ) : requests.isLoadingError ? (
        <ErrorState error={requests.error} onRetry={() => requests.refetch()} />
      ) : (
        <>
          <Stale query={requests} />
          <Lists items={requests.data} admin={user.admin} />
        </>
      )}
    </>
  );
}

function Lists({ items, admin }: { items: RequestItem[]; admin: boolean }) {
  const text = useText(TEXT);
  // 基盤管理者が決めるもの。承認を待っている申請と、答えを待っている問い合わせ。
  const waiting = items.filter((item) => item.state === "waiting" || item.state === "open");
  return (
    <>
      {admin && (
        <section className="entry" aria-labelledby="waiting-title">
          <h2 className="entry__title" id="waiting-title">
            {text.waitingTitle}
          </h2>
          <p className="entry__note">{text.waitingNote}</p>
          <div className="entry__body">
            {waiting.length === 0 ? (
              <p>{text.none}</p>
            ) : (
              <Table items={waiting} admin label={text.waitingLabel} />
            )}
          </div>
        </section>
      )}
      <section className="entry" aria-labelledby="all-title">
        <h2 className="entry__title" id="all-title">
          {admin ? text.all : text.mine}
        </h2>
        <p className="entry__note">{text.newest}</p>
        <div className="entry__body">
          {items.length === 0 ? (
            <Empty title={text.empty}>
              <p>{text.emptyNote}</p>
            </Empty>
          ) : (
            <Table items={items} admin={admin} label={admin ? text.all : text.mine} />
          )}
        </div>
      </section>
    </>
  );
}

function Table({ items, admin, label }: { items: RequestItem[]; admin: boolean; label: string }) {
  const text = useText(TEXT);
  return (
    <table className="plain stack" aria-label={label}>
      <thead>
        <tr>
          <th scope="col">{text.request}</th>
          <th scope="col">{text.id}</th>
          {admin && <th scope="col">{text.who}</th>}
          <th scope="col">{text.when}</th>
          <th scope="col">{text.state}</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.id}>
            <th scope="row" className="plain__wrap">
              <Link to={`/requests/${item.id}`}>{nameOf(item)}</Link>
            </th>
            <td data-label={text.id} className="mono">
              {item.id}
            </td>
            {admin && <td data-label={text.who}>{item.who}</td>}
            <td data-label={text.when}>{when(item.at)}</td>
            <td data-label={text.state}>
              <RequestBadge state={item.state} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
