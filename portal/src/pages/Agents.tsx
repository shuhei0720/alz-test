// エージェントとの相談（FR-AGT-01〜13）。構成の相談と問い合わせは全員が、調査は基盤管理者だけが使う。
// 相談を始め、続きを聞き、回答に評価を付ける。構成の相談の推奨の構成からは、払い出しの申請を始められる。
// 使える量（2 つの枠）を、質問の欄のそばに出す。基盤管理者には上限がない。

import { useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, MessageSquarePlus, Send } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useId, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import {
  type AgentKind,
  type AgentUsage,
  ApiError,
  type Conversation,
  post,
  type Session,
  useAgentUsage,
  useConversation,
  useConversations,
  useSubscriptions,
} from "../api";
import { Callout } from "../components/Callout";
import { Empty, ErrorState, Loading } from "../components/States";
import { count } from "../format";
import { defineText, useText } from "../i18n";
import { TurnView } from "./AgentAnswer";
import { when } from "./Requests";

type Agent = {
  title: string;
  /** 何を相談できるか。 */
  summary: string;
  /** 質問の欄の、書き方の例。 */
  example: string;
};

export const AGENTS = defineText<Record<AgentKind, Agent>>(
  {
    consult: {
      title: "構成の相談",
      summary:
        "作りたいものを伝えると、基盤の設計と決まり、利用者ガイド、Microsoft Learn の文書を踏まえて、推奨の構成（払い出し先、VNet の大きさ、使うサービス、月額の概算）を出します。推奨の構成から、払い出しの申請を始められます。使い始める前でも、使い始めた後でも、相談できます。",
      example:
        "例: 社内向けの問い合わせ窓口の Web アプリを作りたい。使うのは社員 300 人ほどで、社内のデータベースにつなぐ。予算は月 2 万円まで。",
    },
    inquiry: {
      title: "問い合わせ",
      summary:
        "基盤の使い方や決まり、申請の進み具合、サブスクリプションの状態（セキュリティ、準拠、費用、払い出しの定義）について、基盤の文書と Microsoft Learn を踏まえて答えます。どう作ればよいかを聞くと、推奨の構成も出します。エージェントで解決しないときは、基盤管理者への問い合わせを案内します。",
      example: "例: ポリシーの適用除外は、どう申請すればいいですか。",
    },
    investigate: {
      title: "調査",
      summary:
        "テナント全体の構成、ログ（アクティビティログ、正常性、アラート、Defender for Cloud のアラート）、基盤のパイプラインと申請の履歴を読んで、いつ何が起きたか、影響の範囲、考えられる原因、次にやることをまとめます。",
      example:
        "例: 昨日の夜から、sales-portal のルートテーブルの更新が失敗している。何が起きたか調べて。",
    },
  },
  {
    consult: {
      title: "Configuration advice",
      summary:
        "Tell the agent what you want to build. Based on the design and rules of the platform, the user guides and Microsoft Learn, it proposes a recommended configuration (management group, VNet size, services, monthly estimate). From the recommended configuration, you can start a subscription vending request. You can ask for advice before or after you start using Azure.",
      example:
        "Example: We want to build a web app for an internal help desk. About 300 employees will use it, and it connects to an internal database. The budget is up to ¥20,000 a month.",
    },
    inquiry: {
      title: "Questions",
      summary:
        "Answers questions about how to use the platform and its rules, the progress of requests, and the state of subscriptions (security, compliance, costs, landing zone definition), based on the platform documents and Microsoft Learn. If you ask how to build something, it also proposes a recommended configuration. If the agent cannot solve it, it points you to a question for the platform administrators.",
      example: "Example: How do I request a policy exemption?",
    },
    investigate: {
      title: "Investigation",
      summary:
        "Reads the configuration of the whole tenant, the logs (activity log, health, alerts, Defender for Cloud alerts), and the history of platform pipelines and requests, then summarizes when and what happened, the impact, possible causes and what to do next.",
      example:
        "Example: Since last night, route table updates in sales-portal have been failing. Find out what happened.",
    },
  },
);

const TEXT = defineText(
  {
    advice: "相談",
    intro:
      "AI のエージェントに、Azure とこの基盤のことを相談できます。エージェントは読むだけで、Azure を変えることはありません。答えは誤ることがあるので、大事なことは、根拠の文書と申請で確かめてください。",
    kinds: "相談の種類",
    adminOnly: "基盤管理者だけが使えます",
    adminOnlyNote: {
      before: "調査のエージェントは、基盤管理者のためのものです。",
      link: "相談",
      after: "は、だれでも使えます。",
    },
    admin: "管理",
    investigation: "調査",
    investigateIntro:
      "基盤で起きたことの調査を、エージェントに手伝わせます。エージェントは読むだけで、Azure を変えることはありません。",
    newInvestigation: "新しい調査",
    newConversation: "新しい相談",
    whatToInvestigate: "調べること",
    whatToAsk: "相談したいこと",
    ask: "相談する",
    subscription: "サブスクリプション",
    optional: "任意",
    subscriptionHelp:
      "選ぶと、エージェントが、そのサブスクリプションの今の構成と状態（リソース、セキュリティ、準拠、費用）を読んで答えます。選ばないときは、Azure のリソースを読まずに答えます。",
    subscriptionAdmin: "基盤管理者は、どのサブスクリプションも選べます。",
    noSubscription: "選ばない",
    option: (name: string, key: string) => `${name}（${key}）`,
    waiting: "答えを待っています",
    thinking: "答えを考えています。Azure や文書を調べるので、1 分ほどかかることがあります。",
    usedUp: "使える量を使い切りました",
    failed: "答えられませんでした",
    retry: "少し待って、もう一度試してください。",
    pastInvestigations: "これまでの調査",
    pastConversations: "これまでの相談",
    historyNote: (title: string) =>
      `${title}の、新しい順に 50 件。60 日たったものは、読めますが、続けられません。`,
    loadingHistory: "履歴を読み込んでいます",
    noneYet: "まだありません",
    dot: "・",
    turns: (count: string) => `${count} 回`,
    loadingConversation: "相談を読み込んでいます",
    started: { before: "・", after: " に始めた" },
    about: (name: string, key: string) => `・${name}（${key}）について`,
    whose: (who: string) => `・${who} さんの相談`,
    readOnly: "ほかの人の相談なので、読むだけです。",
    closedTitle: "この相談は、続けられません",
    closedNote: "長くなったか、60 日たちました。続きは、新しい相談で聞いてください。",
    startNew: "新しい相談を始める",
    followUp: "続けて聞く",
    followUpHelp:
      "前の回答を踏まえて答えます。別の話題は、新しい相談にすると、費用が抑えられます。",
    askAgain: "聞く",
  },
  {
    advice: "Advice",
    intro:
      "Ask an AI agent for advice about Azure and this platform. The agent only reads; it never changes Azure. Answers can be wrong, so check important points against the source documents and through requests.",
    kinds: "Types of advice",
    adminOnly: "Only platform administrators can use this",
    adminOnlyNote: {
      before: "The investigation agent is for platform administrators. Anyone can use ",
      link: "advice",
      after: ".",
    },
    admin: "Administration",
    investigation: "Investigation",
    investigateIntro:
      "Have an agent help you investigate what happened on the platform. The agent only reads; it never changes Azure.",
    newInvestigation: "New investigation",
    newConversation: "New conversation",
    whatToInvestigate: "What to investigate",
    whatToAsk: "What you want advice on",
    ask: "Ask",
    subscription: "Subscription",
    optional: "Optional",
    subscriptionHelp:
      "If you choose one, the agent reads the current configuration and state of that subscription (resources, security, compliance, costs) before it answers. If you do not, it answers without reading Azure resources.",
    subscriptionAdmin: " Platform administrators can choose any subscription.",
    noSubscription: "None",
    option: (name: string, key: string) => `${name} (${key})`,
    waiting: "Waiting for the answer",
    thinking:
      "Working on the answer. The agent looks things up in Azure and the documents, so it can take about a minute.",
    usedUp: "You have used up your allowance",
    failed: "Could not answer",
    retry: "Wait a moment and try again.",
    pastInvestigations: "Past investigations",
    pastConversations: "Past conversations",
    historyNote: (title: string) =>
      `${title}: the 50 newest. Those older than 60 days can be read, but not continued.`,
    loadingHistory: "Loading the history",
    noneYet: "None yet",
    dot: " · ",
    turns: (count: string) => (count === "1" ? "1 question" : `${count} questions`),
    loadingConversation: "Loading the conversation",
    started: { before: " · started ", after: "" },
    about: (name: string, key: string) => ` · about ${name} (${key})`,
    whose: (who: string) => ` · conversation of ${who}`,
    readOnly: "This is someone else's conversation, so you can only read it.",
    closedTitle: "This conversation cannot be continued",
    closedNote: "It got too long, or 60 days have passed. Ask the rest in a new conversation. ",
    startNew: "Start a new conversation",
    followUp: "Ask a follow-up question",
    followUpHelp:
      "The agent answers based on the earlier answers. For a different topic, a new conversation keeps the cost down.",
    askAgain: "Ask",
  },
);

const USAGE_TEXT = defineText(
  {
    weekly: "週の枠（7 日）",
    window: (hours: number) => `${hours} 時間の枠`,
    allowance: "使える量",
    unlimited: "上限なし（基盤管理者）。使った分は、利用状況に数えます。",
    usedValue: (percent: number) => `${percent}% を使った`,
    used: (percent: number) => `${percent}% を使いました`,
    resets: { before: "・", after: " に戻ります" },
    usedUp: "使える量を使い切りました",
    resetsAt: { before: "", after: " に戻ります。" },
    untilThen: {
      before: "それまでは、質問できません。急ぐときは、",
      link: "基盤管理者に問い合わせ",
      after: "てください。",
    },
    over: (warn: number) => `使える量の ${warn}% を超えました`,
    overNote: "使い切ると、枠が戻るまで質問できません。聞きたいことを、まとめて聞いてください。",
  },
  {
    weekly: "Weekly window (7 days)",
    window: (hours: number) => `${hours}-hour window`,
    allowance: "Allowance",
    unlimited:
      "No limit (platform administrator). What you use is counted in the usage statistics.",
    usedValue: (percent: number) => `${percent}% used`,
    used: (percent: number) => `${percent}% used`,
    resets: { before: " · resets ", after: "" },
    usedUp: "You have used up your allowance",
    resetsAt: { before: "It resets ", after: ". " },
    untilThen: {
      before: "Until then, you cannot ask questions. If it is urgent, ",
      link: "ask a platform administrator",
      after: ".",
    },
    over: (warn: number) => `Over ${warn}% of your allowance`,
    overNote:
      "Once it is used up, you cannot ask questions until the window resets. Put what you want to ask together.",
  },
);

/** 相談の種類の画面。調査は、管理の下に置く。 */
function homeOf(agent: AgentKind) {
  if (agent === "investigate") return "/admin/investigate";
  return agent === "inquiry" ? "/consult?agent=inquiry" : "/consult";
}

/** 1 つの相談の画面。 */
export function pathOf(agent: AgentKind, id: string) {
  return agent === "investigate" ? `/admin/investigate/${id}` : `/consult/${id}`;
}

const TABS: AgentKind[] = ["consult", "inquiry"];

/**
 * 相談の画面（全員）。構成の相談と、問い合わせを、耳で切り替える。
 * 構成図から開くときは、`?subscription=` に、選んだサブスクリプションが入っている。
 */
export function AgentsPage({ session }: { session: Session }) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const [params] = useSearchParams();
  const agent: AgentKind = params.get("agent") === "inquiry" ? "inquiry" : "consult";
  const subscription = params.get("subscription") ?? "";
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.advice}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
        </div>
      </header>
      <nav className="tabs" aria-label={text.kinds}>
        {TABS.map((key) => (
          <Link
            key={key}
            to={`?agent=${key}`}
            replace
            aria-current={key === agent ? "page" : undefined}
          >
            {agents[key].title}
          </Link>
        ))}
      </nav>
      <AgentSection
        key={`${agent} ${subscription}`}
        agent={agent}
        admin={session.user.admin}
        subscription={subscription}
      />
    </>
  );
}

/** 調査の画面（基盤管理者）。お知らせから開くときは、`?q=` に調べることが入っている。 */
export function InvestigatePage({ session }: { session: Session }) {
  const text = useText(TEXT);
  const [params] = useSearchParams();
  if (!session.user.admin) {
    return (
      <Empty title={text.adminOnly}>
        <p>
          {text.adminOnlyNote.before}
          <Link to="/consult">{text.adminOnlyNote.link}</Link>
          {text.adminOnlyNote.after}
        </p>
      </Empty>
    );
  }
  return (
    <>
      <header className="entry">
        <p className="entry__stamp">
          <Link to="/admin">{text.admin}</Link> › {text.investigation}
        </p>
        <h1 className="entry__title">{text.investigation}</h1>
        <div className="entry__body">
          <p>{text.investigateIntro}</p>
        </div>
      </header>
      <AgentSection
        key={params.get("q") ?? ""}
        agent="investigate"
        admin
        initial={params.get("q") ?? ""}
      />
    </>
  );
}

function AgentSection({
  agent,
  admin,
  initial = "",
  subscription = "",
}: {
  agent: AgentKind;
  admin: boolean;
  /** はじめに入れておく質問。 */
  initial?: string;
  /** はじめに選んでおくサブスクリプション。 */
  subscription?: string;
}) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const id = useId();
  return (
    <>
      <section className="entry" aria-labelledby={id}>
        <h2 className="entry__title" id={id}>
          {agent === "investigate" ? text.newInvestigation : text.newConversation}
        </h2>
        <div className="entry__body">
          <p>{agents[agent].summary}</p>
          <Starter agent={agent} admin={admin} initial={initial} chosen={subscription} />
        </div>
      </section>
      <History agent={agent} />
    </>
  );
}

// --- 始める ----------------------------------------------------------------

function Starter({
  agent,
  admin,
  initial,
  chosen,
}: {
  agent: AgentKind;
  admin: boolean;
  initial: string;
  chosen: string;
}) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const navigate = useNavigate();
  const [question, setQuestion] = useState(initial);
  const [subscription, setSubscription] = useState(chosen);
  const asking = useAsking();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const answered = await asking.ask("/api/agents/conversations", {
      agent,
      subscription_id: subscription,
      question,
    });
    if (answered) navigate(pathOf(agent, answered.id));
  };

  return (
    <form className="form" onSubmit={submit} noValidate>
      {agent !== "investigate" && (
        <SubscriptionChoice
          admin={admin}
          value={subscription}
          onChange={setSubscription}
          disabled={asking.busy}
        />
      )}
      <QuestionField
        label={agent === "investigate" ? text.whatToInvestigate : text.whatToAsk}
        help={agents[agent].example}
        value={question}
        onChange={setQuestion}
        disabled={asking.busy}
      />
      {asking.status}
      <Actions busy={asking.busy} empty={!question.trim()} label={text.ask} />
    </form>
  );
}

/** 相談で選ぶサブスクリプション。払い出したもののうち、見られるもの。 */
function SubscriptionChoice({
  admin,
  value,
  onChange,
  disabled,
}: {
  admin: boolean;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const text = useText(TEXT);
  const id = useId();
  const subscriptions = useSubscriptions();
  const choices = (subscriptions.data ?? []).filter(
    (item) => item.kind === "landing-zone" && item.landing_zone,
  );
  const unknown = subscriptions.data !== undefined && !choices.some((item) => item.id === value);

  // 選べないもの（見られない、払い出したものでない）を指定されたら、選ばないことにする。
  useEffect(() => {
    if (value && unknown) onChange("");
  }, [value, unknown, onChange]);

  if (choices.length === 0) return null;
  return (
    <div className="form__field">
      <label className="form__label" htmlFor={id}>
        {text.subscription}
        <span className="form__mark">{text.optional}</span>
      </label>
      <p className="form__help" id={`${id}-help`}>
        {text.subscriptionHelp}
        {admin && text.subscriptionAdmin}
      </p>
      <span className="form__input">
        <select
          id={id}
          value={value}
          disabled={disabled}
          aria-describedby={`${id}-help`}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">{text.noSubscription}</option>
          {choices.map((item) => (
            <option key={item.id} value={item.id}>
              {text.option(item.display_name, item.landing_zone)}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}

function QuestionField({
  label,
  help,
  value,
  onChange,
  disabled,
}: {
  label: string;
  help: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const id = useId();
  return (
    <div className="form__field">
      <label className="form__label" htmlFor={id}>
        {label}
      </label>
      <p className="form__help" id={`${id}-help`}>
        {help}
      </p>
      <span className="form__input">
        <textarea
          id={id}
          rows={5}
          maxLength={4000}
          value={value}
          disabled={disabled}
          aria-describedby={`${id}-help`}
          onChange={(event) => onChange(event.target.value)}
        />
      </span>
    </div>
  );
}

/** 送るボタンと、使える量。使い切っていれば、送れない。 */
function Actions({
  busy,
  empty,
  label,
  children,
}: {
  busy: boolean;
  empty: boolean;
  label: string;
  children?: ReactNode;
}) {
  const text = useText(TEXT);
  const usage = useAgentUsage();
  const exhausted = usage.data ? exhaustedOf(usage.data) : null;
  return (
    <>
      {usage.data && <UsageMeter usage={usage.data} />}
      <p className="steps__actions">
        <button type="submit" className="button" disabled={busy || empty || exhausted !== null}>
          <Send size={15} aria-hidden="true" />
          {busy ? text.waiting : label}
        </button>
        {children}
      </p>
    </>
  );
}

type Answered = Conversation & { answered: number };

/**
 * 質問を送る。答えが出るまで（ツールで調べるので、1 分ほどかかることがある）、待っていることを出す。
 * 答えられなかったときは、その理由を出す。書いた質問は、消さない。
 */
function useAsking() {
  const text = useText(TEXT);
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const ask = async (path: string, body: unknown): Promise<Answered | null> => {
    setBusy(true);
    setError(null);
    try {
      const answered = await post<Answered>(path, body);
      client.setQueryData(["agents", "conversation", answered.id], answered);
      return answered;
    } catch (failure) {
      setError(failure);
      return null;
    } finally {
      setBusy(false);
      // 答えられなくても、使った分は数える。
      await Promise.all([
        client.invalidateQueries({ queryKey: ["agents", "usage"] }),
        client.invalidateQueries({ queryKey: ["agents", "conversations"] }),
      ]);
    }
  };

  const status = busy ? (
    <p className="chat__waiting" role="status">
      <LoaderCircle size={16} aria-hidden="true" />
      {text.thinking}
    </p>
  ) : error ? (
    <div role="alert">
      <Callout
        tone="danger"
        title={error instanceof ApiError && error.status === 429 ? text.usedUp : text.failed}
      >
        <p>{error instanceof Error ? error.message : text.retry}</p>
      </Callout>
    </div>
  ) : null;

  return { ask, busy, status };
}

// --- 使える量 --------------------------------------------------------------

/** 使い切った枠。なければ null。 */
function exhaustedOf(usage: AgentUsage) {
  if (!usage.limited) return null;
  return usage.windows.find((window) => window.percent >= 100) ?? null;
}

function windowName(window: AgentUsage["windows"][number], text: (typeof USAGE_TEXT)["ja"]) {
  return window.key === "weekly" ? text.weekly : text.window(window.hours);
}

/** 2 つの枠の、使った割合と、戻る時刻（FR-AGT-13）。基盤管理者には、上限がないことを出す。 */
function UsageMeter({ usage }: { usage: AgentUsage }) {
  const text = useText(USAGE_TEXT);
  if (!usage.limited) {
    return (
      <p className="usage usage--free">
        <span className="usage__title">{text.allowance}</span>
        {text.unlimited}
      </p>
    );
  }
  const exhausted = exhaustedOf(usage);
  const most = Math.max(...usage.windows.map((window) => window.percent));
  return (
    <div className="usage">
      <p className="usage__title">{text.allowance}</p>
      <ul className="usage__windows">
        {usage.windows.map((window) => (
          <li key={window.key} data-tone={tone(window.percent, usage.warn)}>
            <span>{windowName(window, text)}</span>
            <div
              className="meter"
              role="progressbar"
              aria-label={windowName(window, text)}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={window.percent}
              aria-valuetext={text.usedValue(window.percent)}
            >
              <span style={{ width: `${window.percent}%` }} />
            </div>
            <span className="usage__text">
              {text.used(window.percent)}
              {window.resets && (
                <>
                  {text.resets.before}
                  {when(window.resets)}
                  {text.resets.after}
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
      {exhausted ? (
        <Callout tone="danger" title={text.usedUp}>
          <p>
            {exhausted.resets && (
              <>
                {text.resetsAt.before}
                {when(exhausted.resets)}
                {text.resetsAt.after}
              </>
            )}
            {text.untilThen.before}
            <Link to="/requests/new/inquiry">{text.untilThen.link}</Link>
            {text.untilThen.after}
          </p>
        </Callout>
      ) : (
        most >= usage.warn && (
          <Callout tone="warn" title={text.over(usage.warn)}>
            <p>{text.overNote}</p>
          </Callout>
        )
      )}
    </div>
  );
}

function tone(percent: number, warn: number) {
  if (percent >= 100) return "danger";
  return percent >= warn ? "warn" : "ok";
}

// --- 履歴 ------------------------------------------------------------------

function History({ agent }: { agent: AgentKind }) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const id = useId();
  const found = useConversations(agent);
  return (
    <section className="entry" aria-labelledby={id}>
      <h2 className="entry__title" id={id}>
        {agent === "investigate" ? text.pastInvestigations : text.pastConversations}
      </h2>
      <p className="entry__note">{text.historyNote(agents[agent].title)}</p>
      <div className="entry__body">
        {found.isPending ? (
          <Loading label={text.loadingHistory} rows={2} />
        ) : found.isLoadingError ? (
          <ErrorState error={found.error} onRetry={() => found.refetch()} />
        ) : found.data.length === 0 ? (
          <Empty title={text.noneYet} />
        ) : (
          <ul className="linklist">
            {found.data.map((item) => (
              <li key={item.id}>
                <Link to={pathOf(agent, item.id)}>{item.title}</Link>
                <span className="linklist__meta">
                  {when(item.updated)}
                  {text.dot}
                  {text.turns(count(item.turns))}
                  {item.subscription && `${text.dot}${item.subscription.display_name}`}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

// --- 1 つの相談 ------------------------------------------------------------

/** 1 つの相談。質問と回答を順に並べ、最後に、続けて聞く欄を置く。 */
export function ConversationPage() {
  const text = useText(TEXT);
  const { id } = useParams();
  const conversation = useConversation(id);
  if (conversation.isPending) return <Loading label={text.loadingConversation} />;
  if (conversation.isLoadingError) {
    return <ErrorState error={conversation.error} onRetry={() => conversation.refetch()} />;
  }
  return <ConversationView conversation={conversation.data} />;
}

function ConversationView({ conversation }: { conversation: Conversation }) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const { agent, subscription, mine } = conversation;
  const [answered, setAnswered] = useState<number | null>(null);

  // 続けて聞いた答えが出たら、そこへ移る（読み上げも、そこから）。
  useEffect(() => {
    if (answered === null) return;
    const found = document.getElementById(`turn-${answered}`);
    found?.focus();
    found?.scrollIntoView({ block: "start" });
  }, [answered]);

  return (
    <>
      <p className="crumbs">
        {agent === "investigate" ? (
          <>
            <Link to="/admin">{text.admin}</Link> ›{" "}
            <Link to="/admin/investigate">{text.investigation}</Link>
          </>
        ) : (
          <>
            <Link to="/consult">{text.advice}</Link> ›{" "}
            <Link to={homeOf(agent)}>{agents[agent].title}</Link>
          </>
        )}
      </p>
      <article className="entry">
        <h1 className="entry__title">{conversation.title}</h1>
        <p className="entry__note">
          {agents[agent].title}
          {text.started.before}
          {when(conversation.at)}
          {text.started.after}
          {subscription && text.about(subscription.display_name, subscription.landing_zone)}
          {!mine && text.whose(conversation.who)}
        </p>
        <div className="entry__body">
          <ol className="chat">
            {conversation.turns.map((turn) => (
              <TurnView key={turn.number} turn={turn} conversation={conversation} />
            ))}
          </ol>
          {conversation.can_continue ? (
            <FollowUp conversation={conversation} onAnswered={setAnswered} />
          ) : (
            <Closed conversation={conversation} />
          )}
        </div>
      </article>
    </>
  );
}

function Closed({ conversation }: { conversation: Conversation }) {
  const text = useText(TEXT);
  if (!conversation.mine) {
    return <p className="entry__note">{text.readOnly}</p>;
  }
  return (
    <Callout title={text.closedTitle}>
      <p>
        {text.closedNote}
        <Link to={homeOf(conversation.agent)}>{text.startNew}</Link>
      </p>
    </Callout>
  );
}

function FollowUp({
  conversation,
  onAnswered,
}: {
  conversation: Conversation;
  onAnswered: (number: number) => void;
}) {
  const text = useText(TEXT);
  const [question, setQuestion] = useState("");
  const asking = useAsking();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const answered = await asking.ask(
      `/api/agents/conversations/${encodeURIComponent(conversation.id)}/questions`,
      { question },
    );
    if (answered) {
      setQuestion("");
      onAnswered(answered.answered);
    }
  };

  return (
    <form className="form chat__follow" onSubmit={submit} noValidate>
      <QuestionField
        label={text.followUp}
        help={text.followUpHelp}
        value={question}
        onChange={setQuestion}
        disabled={asking.busy}
      />
      {asking.status}
      <Actions busy={asking.busy} empty={!question.trim()} label={text.askAgain}>
        <Link className="button button--ghost" to={homeOf(conversation.agent)}>
          <MessageSquarePlus size={15} aria-hidden="true" />
          {text.newConversation}
        </Link>
      </Actions>
    </form>
  );
}
