import { ArrowUpRight, Building2, Layers, PenLine, Search, Sparkles } from "lucide-react";
import { Link } from "react-router";
import {
  type AppState,
  type Insight,
  type Notice,
  type NoticeItem,
  type Session,
  type Subscription,
  useDocuments,
  useInsights,
  useNotices,
  useRequests,
  useSubscriptions,
} from "../api";
import { Badge, LevelBadge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Module, Side } from "../components/Frame";
import { Empty, ErrorState, Loading } from "../components/States";
import { money } from "../format";
import { defineText, locale, useText } from "../i18n";
import { SITE_URL } from "../template";
import { closedReason, nameOf, RequestBadge, UNFINISHED } from "./Requests";

/** 英語の数え方（1 item / 2 items）。 */
function plural(value: number, one: string, many: string) {
  return `${value} ${value === 1 ? one : many}`;
}

const TEXT = defineText(
  {
    greeting: (name: string) => `${name} さん、こんにちは`,
    intro: (name: string) =>
      `${name} の利用者向けの窓口です。自分のサブスクリプションの状態を確かめ、申請を出し、基盤の決まりと使い方を調べられます。`,
    adminPage: "管理の画面",
    setupTitle: "初期設定が済んでいません",
    setup: {
      before: "GitHub との連携がまだです。",
      after: "で進めてください。済むまで、申請と、基盤のデプロイは使えません。",
    },
    mainTitle: "main が保護されていません",
    main: {
      before: "ポータルが乗っ取られたときの守りが、まだ効いていません。",
      after: "の、初期設定の 3 つ目の手順を済ませてください。",
    },
    destroying: "基盤を削除しています",
    deploying: "基盤をデプロイしています",
    operation: "終わるまで、申請は受け付けません。",
    progress: { before: "進み具合は、", after: "で確かめられます。" },
    allSubscriptions: "すべてのサブスクリプション",
    yourSubscriptions: "あなたのサブスクリプション",
    allNote: "最上位の管理グループの下にあるものを表示しています",
    yourNote: "Azure のロールを持っているものを表示しています",
    notDeployedTitle: "基盤はデプロイされていません",
    notDeployedAdmin:
      "管理グループの階層、ポリシー、共有ネットワークがない状態です。申請と、費用・準拠の表示は止めています。文書は、このまま見られます。",
    deployFrom: { before: "基盤は、", after: "からデプロイできます。" },
    notDeployedUser:
      "いまは申請を受け付けていません。基盤管理者が基盤をデプロイすると、使えるようになります。文書は、このまま見られます。",
    waitingTitle: (count: number) => `あなたの対応を待っている申請が、${count} 件あります`,
    requestList: "申請の一覧",
    waiting: "で、内容を確かめて、承認するか、差し戻してください。",
    openTitle: "進行中の申請",
    openNote: "あなたが出して、まだ終わっていないもの",
    notices: "お知らせ",
    noticesNote: { before: "リスクの高い項目（", after: " に確かめたもの）" },
    noNotices: "あなたのサブスクリプションに、リスクの高い項目はありません。",
    items: (count: number) => `${count} 件`,
    newItems: (count: number) => `新しいもの ${count} 件`,
    newItem: "新",
    more: (count: number) => `ほか ${count} 件`,
    investigate: "この件を調査する",
    exemptionMeta: (expires: string, left: number) =>
      `適用除外・期限 ${expires}（${left < 0 ? "過ぎています" : `あと ${left} 日`}）`,
    findingMeta: (security: boolean, total: number) =>
      `${security ? "セキュリティ" : "ポリシー"}・リソース ${total} 件`,
    backupMeta: (total: number) =>
      `後片付け・Recovery Services コンテナー ${total} 個（保管料がかかり続けます）`,
    question: (name: string, id: string) =>
      `${name}（サブスクリプション ${id}）に、リスクの高い項目が出ています。`,
    questionItem: (title: string, meta: string, fresh: boolean) =>
      `- ${title}（${meta}${fresh ? "、新しいもの" : ""}）`,
    questionAsk: "いつから出ているか、影響の範囲、考えられる原因、次にやることを調べてください。",
    loading: "サブスクリプションを読み込んでいます",
    emptyTitle: "表示できるサブスクリプションがありません",
    emptyAdmin: "最上位の管理グループの下に、サブスクリプションがありません。",
    emptyUser:
      "Azure のロールを持っているサブスクリプションがありません。払い出しを受けると、ここに表示されます。",
    introLink: {
      before: "ポータルでできることは、",
      link: "ポータルの紹介",
      after: "で、実際の画面の動きで見られます。",
    },
    kinds: { platform: "基盤用", "landing-zone": "払い出し", other: "定義なし" },
    noManagementGroup: "管理グループなし",
    azureName: "Azure での名前",
    id: "ID",
    costThisMonth: "今月の費用",
    pending: "集計中",
    score: "スコア",
    noncompliant: "非準拠",
    advisor: "推奨事項",
    count: (count: number) => `${count} 件`,
    details: "費用と準拠を見る",
    request: "申請する",
    openInAzure: "Azure ポータルで開く",
    recent: "最近の文書",
    allDocuments: "すべての文書を見る",
  },
  {
    greeting: (name: string) => `Hello, ${name}`,
    intro: (name: string) =>
      `The front desk for users of ${name}. Check the state of your subscriptions, make requests, and look up the rules of the platform and how to use it.`,
    adminPage: "administration page",
    setupTitle: "Initial setup is not finished",
    setup: {
      before: "The connection to GitHub is not set up yet. Continue on the ",
      after: ". Until it is done, requests and platform deployments are not available.",
    },
    mainTitle: "main is not protected",
    main: {
      before:
        "The protection against a hijacked portal is not in effect yet. Finish the third step of the initial setup on the ",
      after: ".",
    },
    destroying: "Destroying the platform",
    deploying: "Deploying the platform",
    operation: "Requests are not accepted until it finishes.",
    progress: { before: " You can follow the progress on the ", after: "." },
    allSubscriptions: "All subscriptions",
    yourSubscriptions: "Your subscriptions",
    allNote: "Showing the subscriptions under the top-level management group",
    yourNote: "Showing the subscriptions you have an Azure role on",
    notDeployedTitle: "The platform is not deployed",
    notDeployedAdmin:
      "There is no management group hierarchy, no policies, and no shared network. Requests and the cost and compliance views are stopped. You can still read the documents.",
    deployFrom: { before: " You can deploy the platform from the ", after: "." },
    notDeployedUser:
      "Requests are not accepted right now. They become available when a platform administrator deploys the platform. You can still read the documents.",
    waitingTitle: (count: number) =>
      count === 1 ? "1 request is waiting for you" : `${count} requests are waiting for you`,
    requestList: "Requests",
    waiting: ": check what they ask for, then approve or reject them.",
    openTitle: "Requests in progress",
    openNote: "Requests you made that are not finished yet",
    notices: "Notices",
    noticesNote: { before: "High-risk items (checked ", after: ")" },
    noNotices: "Your subscriptions have no high-risk items.",
    items: (count: number) => plural(count, "item", "items"),
    newItems: (count: number) => `${count} new`,
    newItem: "New",
    more: (count: number) => `${count} more`,
    investigate: "Investigate this",
    exemptionMeta: (expires: string, left: number) =>
      `Exemption · expires ${expires} (${left < 0 ? "expired" : `${plural(left, "day", "days")} left`})`,
    findingMeta: (security: boolean, total: number) =>
      `${security ? "Security" : "Policy"} · ${plural(total, "resource", "resources")}`,
    backupMeta: (total: number) =>
      `Clean-up · ${plural(total, "Recovery Services vault", "Recovery Services vaults")} (storage charges continue)`,
    question: (name: string, id: string) => `${name} (subscription ${id}) has high-risk items.`,
    questionItem: (title: string, meta: string, fresh: boolean) =>
      `- ${title} (${meta}${fresh ? ", new" : ""})`,
    questionAsk:
      "Find out since when they have appeared, what they affect, what the likely causes are, and what to do next.",
    loading: "Loading subscriptions",
    emptyTitle: "No subscriptions to show",
    emptyAdmin: "There are no subscriptions under the top-level management group.",
    emptyUser:
      "You have no Azure role on any subscription. When a subscription is vended to you, it shows up here.",
    introLink: {
      before: "See what the portal can do, with recordings of the real screens, on the ",
      link: "introduction page",
      after: ".",
    },
    kinds: { platform: "Platform", "landing-zone": "Landing zone", other: "No definition" },
    noManagementGroup: "No management group",
    azureName: "Name in Azure",
    id: "ID",
    costThisMonth: "Cost this month",
    pending: "Calculating",
    score: "Score",
    noncompliant: "Noncompliant",
    advisor: "Recommendations",
    count: (count: number) => `${count}`,
    details: "See costs and compliance",
    request: "Make a request",
    openInAzure: "Open in the Azure portal",
    recent: "Recent documents",
    allDocuments: "See all documents",
  },
);
type Words = (typeof TEXT)["ja"];

/** お知らせの、サブスクリプションごとに並べる項目の数。 */
const NOTICE_ITEMS = 5;

/** 初期設定が残っている状態。確かめられないとき（unknown）は、知らせない。 */
const SETUP_LEFT: AppState[] = ["none", "created", "lost"];

export function Home({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { user, platform } = session;
  const now = new Date();
  return (
    <>
      <Side>
        <RecentDocuments />
      </Side>

      <header className="entry">
        <p className="entry__stamp">
          <time className="entry__date" dateTime={now.toISOString().slice(0, 10)}>
            {new Intl.DateTimeFormat(locale(), { dateStyle: "full" }).format(now)}
          </time>
        </p>
        <h1 className="entry__title">{text.greeting(user.name)}</h1>
        <div className="entry__body">
          <p>{text.intro(platform.name)}</p>
        </div>
      </header>

      {user.admin && SETUP_LEFT.includes(platform.github_app) && (
        <Callout tone="warn" title={text.setupTitle}>
          <p>
            {text.setup.before}
            <Link to="/admin">{text.adminPage}</Link>
            {text.setup.after}
          </p>
        </Callout>
      )}
      {user.admin && platform.github_app === "installed" && platform.main_protected === false && (
        <Callout tone="warn" title={text.mainTitle}>
          <p>
            {text.main.before}
            <Link to="/admin">{text.adminPage}</Link>
            {text.main.after}
          </p>
        </Callout>
      )}
      {platform.operation ? (
        <Callout title={platform.operation.action === "destroy" ? text.destroying : text.deploying}>
          <p>
            {text.operation}
            {user.admin && (
              <>
                {text.progress.before}
                <Link to="/admin">{text.adminPage}</Link>
                {text.progress.after}
              </>
            )}
          </p>
        </Callout>
      ) : (
        !platform.deployed && (
          <NotDeployed admin={user.admin} ready={platform.github_app === "installed"} />
        )
      )}

      <OpenRequests admin={user.admin} />
      {platform.deployed && <Notices admin={user.admin} />}

      <section className="entry" aria-labelledby="subscriptions-title">
        <h2 className="entry__title" id="subscriptions-title">
          {user.admin ? text.allSubscriptions : text.yourSubscriptions}
        </h2>
        <p className="entry__note">{user.admin ? text.allNote : text.yourNote}</p>
        <div className="entry__body">
          <Subscriptions admin={user.admin} open={closedReason(platform) === ""} />
        </div>
      </section>
    </>
  );
}

/** 基盤がないことの知らせ。基盤管理者には、デプロイできるとき（初期設定が済んだ後）だけ、行き先を出す。 */
function NotDeployed({ admin, ready }: { admin: boolean; ready: boolean }) {
  const text = useText(TEXT);
  return (
    <Callout tone="warn" title={text.notDeployedTitle}>
      {admin ? (
        <p>
          {text.notDeployedAdmin}
          {ready && (
            <>
              {text.deployFrom.before}
              <Link to="/admin">{text.adminPage}</Link>
              {text.deployFrom.after}
            </>
          )}
        </p>
      ) : (
        <p>{text.notDeployedUser}</p>
      )}
    </Callout>
  );
}

/** まだ終わっていない申請。基盤管理者には、対応を待っているものの数を知らせる。 */
function OpenRequests({ admin }: { admin: boolean }) {
  const text = useText(TEXT);
  const requests = useRequests();
  if (!requests.data) return null;
  const waiting = requests.data.filter((item) => item.state === "waiting" || item.state === "open");
  const mine = requests.data.filter((item) => item.mine && UNFINISHED.includes(item.state));
  return (
    <>
      {admin && waiting.length > 0 && (
        <Callout tone="warn" title={text.waitingTitle(waiting.length)}>
          <p>
            <Link to="/requests">{text.requestList}</Link>
            {text.waiting}
          </p>
        </Callout>
      )}
      {mine.length > 0 && (
        <section className="entry" aria-labelledby="requests-title">
          <h2 className="entry__title" id="requests-title">
            {text.openTitle}
          </h2>
          <p className="entry__note">{text.openNote}</p>
          <div className="entry__body">
            <ul className="linklist">
              {mine.map((item) => (
                <li key={item.id}>
                  <Link to={`/requests/${item.id}`}>{nameOf(item)}</Link>
                  <span className="linklist__meta">
                    <RequestBadge state={item.state} />
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}
    </>
  );
}

/** 定期通知のお知らせ。担当のサブスクリプションの、リスクの高い項目。前回からの新しいものに印を付ける。 */
function Notices({ admin }: { admin: boolean }) {
  const text = useText(TEXT);
  const notices = useNotices(true);
  // まだ一度も確かめていない（定期通知が動いていない）か、読めないときは、出さない。
  if (!notices.data?.checked_at) return null;
  const { checked_at, notices: found } = notices.data;
  return (
    <section className="entry" aria-labelledby="notices-title">
      <h2 className="entry__title" id="notices-title">
        {text.notices}
      </h2>
      <p className="entry__note">
        {text.noticesNote.before}
        <time dateTime={checked_at}>
          {new Intl.DateTimeFormat(locale(), { dateStyle: "long", timeStyle: "short" }).format(
            new Date(checked_at),
          )}
        </time>
        {text.noticesNote.after}
      </p>
      <div className="entry__body">
        {found.length === 0 ? (
          <p>{text.noNotices}</p>
        ) : (
          found.map((notice) => (
            <NoticeCard key={notice.subscription_id} notice={notice} admin={admin} />
          ))
        )}
      </div>
    </section>
  );
}

function NoticeCard({ notice, admin }: { notice: Notice; admin: boolean }) {
  const text = useText(TEXT);
  const base = `/subscriptions/${notice.subscription_id}`;
  const rest = notice.items.length - NOTICE_ITEMS;
  return (
    // サブスクリプションの札（article）とは分けて、区切り（section）にする。
    <section className="notice" aria-label={notice.display_name}>
      <h3 className="notice__title">
        <Link to={`${base}?tab=security`}>{notice.display_name}</Link>
        <span className="notice__count">{text.items(notice.items.length)}</span>
        {notice.new > 0 && (
          <Badge tone="warn" icon={Sparkles}>
            {text.newItems(notice.new)}
          </Badge>
        )}
      </h3>
      <ul className="linklist">
        {notice.items.slice(0, NOTICE_ITEMS).map((item) => (
          <li key={`${item.kind}:${item.key}`}>
            {item.new && <Badge tone="warn">{text.newItem}</Badge>}
            <Link to={noticeLink(base, item)}>{item.title}</Link>
            <span className="linklist__meta">{noticeMeta(text, item)}</span>
          </li>
        ))}
      </ul>
      {rest > 0 && <p className="notice__more">{text.more(rest)}</p>}
      {admin && (
        <p className="notice__more">
          <Link to={`/admin/investigate?q=${encodeURIComponent(investigation(text, notice))}`}>
            <Search size={13} aria-hidden="true" />
            {text.investigate}
          </Link>
        </p>
      )}
    </section>
  );
}

/**
 * 項目を開く先。適用除外は期限の分かる台帳、後片付けは手順の文書、ほかはサブスクリプションの
 * 画面のタブ。
 */
function noticeLink(base: string, item: NoticeItem) {
  if (item.kind === "exemption") return "/ledger/exemptions";
  if (item.kind === "followup") return "/docs/DES-003";
  return `${base}?tab=${item.kind === "security" ? "security" : "compliance"}`;
}

function noticeMeta(text: Words, item: NoticeItem) {
  if (item.kind === "exemption") {
    return text.exemptionMeta(item.expires ?? "", item.days_left ?? 0);
  }
  if (item.kind === "followup") return text.backupMeta(item.total);
  return text.findingMeta(item.kind === "security", item.total);
}

/** お知らせから開く調査の、はじめの質問（FR-AGT-07）。 */
function investigation(text: Words, notice: Notice) {
  const items = notice.items
    .slice(0, 10)
    .map((item) => text.questionItem(item.title, noticeMeta(text, item), item.new));
  return [
    text.question(notice.display_name, notice.subscription_id),
    ...items,
    text.questionAsk,
  ].join("\n");
}

function Subscriptions({ admin, open }: { admin: boolean; open: boolean }) {
  const text = useText(TEXT);
  const subscriptions = useSubscriptions();
  // 費用やスコアが読めなくても、一覧は出す。
  const insights = useInsights();
  if (subscriptions.isPending) return <Loading label={text.loading} />;
  if (subscriptions.isLoadingError) {
    return <ErrorState error={subscriptions.error} onRetry={() => subscriptions.refetch()} />;
  }
  if (subscriptions.data.length === 0) {
    return (
      <Empty title={text.emptyTitle}>
        <p>{admin ? text.emptyAdmin : text.emptyUser}</p>
        {!admin && (
          <p>
            {text.introLink.before}
            <a href={SITE_URL} target="_blank" rel="noreferrer">
              {text.introLink.link}
            </a>
            {text.introLink.after}
          </p>
        )}
      </Empty>
    );
  }
  return (
    <ul className="grid">
      {subscriptions.data.map((subscription) => (
        <li key={subscription.id}>
          <SubscriptionCard
            subscription={subscription}
            open={open}
            insight={insights.data?.[subscription.id]}
          />
        </li>
      ))}
    </ul>
  );
}

// サブスクリプションの種類の絵。呼び方は TEXT.kinds。
const KIND_ICONS = {
  platform: Layers,
  "landing-zone": Building2,
  other: Building2,
} as const;

function SubscriptionCard({
  subscription,
  open,
  insight,
}: {
  subscription: Subscription;
  open: boolean;
  /** 費用、スコア、件数。基盤がない間と、読めないときは、ない。 */
  insight: Insight | undefined;
}) {
  const text = useText(TEXT);
  // 申請できるのは、払い出したもので、所有者か共同作成者のロールを持っているとき。
  const requestable = open && subscription.landing_zone !== "" && subscription.can_request;
  return (
    <article className="card" aria-label={subscription.display_name}>
      <div className="card__head">
        <div style={{ minWidth: 0 }}>
          <h3 className="card__title">
            <Link to={`/subscriptions/${subscription.id}`}>{subscription.display_name}</Link>
          </h3>
          <p className="card__meta">{subscription.management_group || text.noManagementGroup}</p>
        </div>
        <Badge icon={KIND_ICONS[subscription.kind]}>{text.kinds[subscription.kind]}</Badge>
      </div>
      <dl className="kv">
        <dt>{text.azureName}</dt>
        <dd>{subscription.name}</dd>
        <dt>{text.id}</dt>
        <dd className="mono">{subscription.id}</dd>
      </dl>
      {insight && (
        <dl className="stats">
          <div>
            <dt>{text.costThisMonth}</dt>
            <dd>
              {insight.cost.state === "ready"
                ? money(insight.cost.total, insight.cost.currency)
                : insight.cost.state === "pending"
                  ? text.pending
                  : "—"}
            </dd>
          </div>
          <div>
            <dt>{text.score}</dt>
            <dd>{insight.score === null ? "—" : `${insight.score}%`}</dd>
          </div>
          <div>
            <dt>{text.noncompliant}</dt>
            <dd>{text.count(insight.noncompliant)}</dd>
          </div>
          <div>
            <dt>{text.advisor}</dt>
            <dd>{text.count(insight.advisor)}</dd>
          </div>
        </dl>
      )}
      <div className="card__foot">
        <LevelBadge level={subscription.level} />
        {insight && <Link to={`/subscriptions/${subscription.id}`}>{text.details}</Link>}
        {requestable && (
          <Link to={`/requests/new?landing_zone=${encodeURIComponent(subscription.landing_zone)}`}>
            <PenLine size={14} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
            {text.request}
          </Link>
        )}
        <a
          href={`https://portal.azure.com/#@/resource/subscriptions/${subscription.id}/overview`}
          target="_blank"
          rel="noreferrer"
        >
          {text.openInAzure}
          <ArrowUpRight size={14} aria-hidden="true" style={{ verticalAlign: "-2px" }} />
        </a>
      </div>
    </article>
  );
}

/** サイドバーの「最近の文書」。利用者ガイドを先に、あとは更新の新しい順に、いくつか見せる。 */
function RecentDocuments() {
  const text = useText(TEXT);
  const documents = useDocuments();
  if (!documents.data) return null;
  const guides = documents.data.filter((document) => document.kind === "guide");
  const others = documents.data
    // 学習資料（基盤管理者の章）は、学習の画面から読む。
    .filter((document) => !["guide", "decision", "learn"].includes(document.kind))
    .sort((a, b) => b.updated.localeCompare(a.updated));
  const shown = [...guides, ...others].slice(0, 6);
  if (shown.length === 0) return null;
  return (
    <Module title={text.recent} nav>
      <ul className="module__list">
        {shown.map((document) => (
          <li key={document.id}>
            <Link to={`/docs/${document.id}`}>{document.title}</Link>
            <span className="module__meta">{document.updated}</span>
          </li>
        ))}
      </ul>
      <p className="module__more">
        <Link to="/docs">{text.allDocuments}</Link>
      </p>
    </Module>
  );
}
