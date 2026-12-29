// エージェントとのやり取りの 1 回分。質問、回答、使った道具、評価、推奨の構成。

import { useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, FilePlus2, ThumbsDown, ThumbsUp, Wrench } from "lucide-react";
import { useId, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";
import remarkGfm from "remark-gfm";
import { type Conversation, type Proposal, post, type ToolUse, type Turn } from "../api";
import { Badge } from "../components/Badge";
import { Table } from "../components/Markdown";
import { count } from "../format";
import { defineText, useText } from "../i18n";
import { when } from "./Requests";

const CHAT_TEXT = defineText(
  {
    you: "あなた",
    answer: (number: number) => `${number} 回目の回答`,
    agent: "エージェント",
    blocked: "答えられない質問",
    dot: "・",
    seconds: (seconds: number) => `${seconds} 秒`,
    rated: "評価: ",
    good: "役に立った",
    bad: "役に立たなかった",
    noTools: "ツールは使っていません",
    tool: (label: string, calls: number, failed: number) =>
      `${label} ${calls} 回${failed ? `（うち失敗 ${failed}）` : ""}`,
    lookedUp: (parts: string[]) => `調べたもの: ${parts.join("、")}`,
    rateFailed: "付けられませんでした。",
    thisAnswer: "この回答は:",
  },
  {
    you: "You",
    answer: (number: number) => `Answer ${number}`,
    agent: "Agent",
    blocked: "Question that cannot be answered",
    dot: " · ",
    seconds: (seconds: number) => (seconds === 1 ? "1 second" : `${seconds} seconds`),
    rated: "Rating: ",
    good: "Helpful",
    bad: "Not helpful",
    noTools: "No tools used",
    tool: (label: string, calls: number, failed: number) =>
      `${label} (${calls === 1 ? "1 call" : `${calls} calls`}${failed ? `, ${failed} failed` : ""})`,
    lookedUp: (parts: string[]) => `Looked up: ${parts.join(", ")}`,
    rateFailed: "Could not save the rating.",
    thisAnswer: "This answer was:",
  },
);

export function TurnView({ turn, conversation }: { turn: Turn; conversation: Conversation }) {
  const text = useText(CHAT_TEXT);
  const functions = useText(FUNCTIONS);
  return (
    <li className="chat__turn">
      <div>
        <p className="chat__who">{conversation.mine ? text.you : conversation.who}</p>
        <p className="quote">{turn.question}</p>
      </div>
      <section
        className="chat__answer"
        id={`turn-${turn.number}`}
        tabIndex={-1}
        aria-label={text.answer(turn.number)}
      >
        <p className="chat__who">
          {text.agent}
          {turn.blocked && <Badge tone="warn">{text.blocked}</Badge>}
        </p>
        <div className="prose chat__text">
          <AnswerText markdown={turn.answer} />
        </div>
        {turn.proposal && <ProposalCard proposal={turn.proposal} mine={conversation.mine} />}
        <p className="chat__meta">
          <Wrench size={13} aria-hidden="true" />
          {toolsNote(turn.tools, text, functions)}
          {text.dot}
          {when(turn.at)}
          {text.dot}
          {text.seconds(turn.seconds)}
        </p>
        {conversation.mine && !turn.blocked ? (
          <Feedback conversation={conversation} turn={turn} />
        ) : (
          turn.feedback && (
            <p className="chat__meta">
              {text.rated}
              {turn.feedback === "good" ? text.good : text.bad}
            </p>
          )
        )}
      </section>
    </li>
  );
}

/** 回答の本文（Markdown）。文書へのリンクはポータルの中で、ほかは新しいタブで開く。 */
function AnswerText({ markdown }: { markdown: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a({ href = "", children }) {
          if (href.startsWith("/")) return <Link to={href}>{children}</Link>;
          return (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          );
        },
        table({ children }) {
          return <Table>{children}</Table>;
        },
      }}
    >
      {markdown}
    </ReactMarkdown>
  );
}

const SERVERS: Record<string, string> = { azure: "Azure", learn: "Microsoft Learn" };

/** ポータルのツールの呼び名。読んだ画面の名前に合わせる。 */
const FUNCTIONS = defineText<Record<string, string>>(
  {
    platform_overview: "基盤の概要",
    search_docs: "文書",
    read_doc: "文書",
    my_requests: "申請",
    request_detail: "申請",
    my_subscriptions: "サブスクリプション",
    subscription_posture: "サブスクリプションの状態",
    subscription_costs: "費用",
    landing_zone_definition: "払い出しの定義",
    ledger: "台帳",
    notices: "お知らせ",
    ip_addresses: "IP アドレス",
    cost_allocation: "基盤の費用の配賦",
    retail_prices: "小売価格",
    submit_proposal: "推奨の構成",
    platform_settings: "基盤の設定",
    platform_security: "基盤全体の推奨事項",
    query_logs: "ログ",
    pipeline_runs: "パイプライン",
    platform_events: "ポータルの出来事",
  },
  {
    platform_overview: "Platform overview",
    search_docs: "Documents",
    read_doc: "Documents",
    my_requests: "Requests",
    request_detail: "Requests",
    my_subscriptions: "Subscriptions",
    subscription_posture: "Subscription state",
    subscription_costs: "Costs",
    landing_zone_definition: "Landing zone definition",
    ledger: "Ledger",
    notices: "Notices",
    ip_addresses: "IP addresses",
    cost_allocation: "Platform cost allocation",
    retail_prices: "Retail prices",
    submit_proposal: "Recommended configuration",
    platform_settings: "Platform settings",
    platform_security: "Platform-wide recommendations",
    query_logs: "Logs",
    pipeline_runs: "Pipelines",
    platform_events: "Portal events",
  },
);

/** 使ったツールを、読んだものごとにまとめる（Azure 3 回、文書 1 回）。 */
function toolsNote(
  tools: ToolUse[],
  text: (typeof CHAT_TEXT)["ja"],
  functions: Record<string, string>,
) {
  if (tools.length === 0) return text.noTools;
  const counted = new Map<string, { calls: number; failed: number }>();
  for (const tool of tools) {
    const label =
      tool.server === "portal"
        ? (functions[tool.name] ?? tool.name)
        : (SERVERS[tool.server] ?? tool.server);
    const item = counted.get(label) ?? { calls: 0, failed: 0 };
    item.calls += 1;
    if (tool.failed) item.failed += 1;
    counted.set(label, item);
  }
  const parts = Array.from(counted, ([label, { calls, failed }]) =>
    text.tool(label, calls, failed),
  );
  return text.lookedUp(parts);
}

function Feedback({ conversation, turn }: { conversation: Conversation; turn: Turn }) {
  const text = useText(CHAT_TEXT);
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const rate = async (rating: "good" | "bad") => {
    setBusy(true);
    setError("");
    try {
      await post(
        `/api/agents/conversations/${encodeURIComponent(conversation.id)}/turns/${turn.number}/feedback`,
        { rating },
      );
      client.setQueryData<Conversation>(["agents", "conversation", conversation.id], (current) =>
        current
          ? {
              ...current,
              turns: current.turns.map((item) =>
                item.number === turn.number ? { ...item, feedback: rating } : item,
              ),
            }
          : current,
      );
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.rateFailed);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="chat__feedback">
      <span className="chat__meta">{text.thisAnswer}</span>
      <button
        type="button"
        className="button button--ghost"
        aria-pressed={turn.feedback === "good"}
        disabled={busy}
        onClick={() => rate("good")}
      >
        <ThumbsUp size={15} aria-hidden="true" />
        {text.good}
      </button>
      <button
        type="button"
        className="button button--ghost"
        aria-pressed={turn.feedback === "bad"}
        disabled={busy}
        onClick={() => rate("bad")}
      >
        <ThumbsDown size={15} aria-hidden="true" />
        {text.bad}
      </button>
      {error && (
        <span className="form__error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

// --- 推奨の構成 ------------------------------------------------------------

const GROUPS = defineText<Record<string, string>>(
  {
    corp: "corp（社内向け。ハブにつながる）",
    online: "online（インターネット向け）",
    sandbox: "sandbox（試すための場所）",
  },
  {
    corp: "corp (internal, connected to the hub)",
    online: "online (facing the internet)",
    sandbox: "sandbox (a place to try things)",
  },
);

const PROPOSAL_TEXT = defineText(
  {
    title: (name: string) => `推奨の構成: ${name}`,
    managementGroup: "払い出し先",
    workload: "種類",
    production: "本番",
    devTest: "開発と検証",
    noVnet: "置かない",
    vnet: (size: number, region: string) => `/${size}（${region}）`,
    monthly: "月額の概算",
    monthlyNote: (amount: string) =>
      `${amount} 円（使うサービスの合計。小売価格、税抜き。基盤の費用の配賦は含まない）`,
    subnets: "サブネット",
    name: "名前",
    size: "大きさ",
    purpose: "置くもの",
    services: "使うサービス",
    service: "サービス",
    perMonth: "月額",
    reason: "理由",
    yen: (amount: string) => `${amount} 円`,
    rules: "守る必要のある基盤の決まり",
    openQuestions: "決まっていないこと",
    references: "根拠の文書",
    request: "この構成で払い出しを申請する",
    requestNote:
      "申請のフォームに、この構成を入れておきます。出す前に、内容を確かめて直せます。申請は、ほかの申請と同じく、基盤管理者が承認します。",
  },
  {
    title: (name: string) => `Recommended configuration: ${name}`,
    managementGroup: "Management group",
    workload: "Workload",
    production: "Production",
    devTest: "Development and testing",
    noVnet: "None",
    vnet: (size: number, region: string) => `/${size} (${region})`,
    monthly: "Monthly estimate",
    monthlyNote: (amount: string) =>
      `¥${amount} (total of the services, at retail prices before tax; platform cost allocation not included)`,
    subnets: "Subnets",
    name: "Name",
    size: "Size",
    purpose: "Used for",
    services: "Services",
    service: "Service",
    perMonth: "Monthly",
    reason: "Reason",
    yen: (amount: string) => `¥${amount}`,
    rules: "Platform rules to follow",
    openQuestions: "Open questions",
    references: "Sources",
    request: "Request subscription vending with this configuration",
    requestNote:
      "This configuration is filled in on the request form. You can check and change it before you send it. Like any other request, a platform administrator approves it.",
  },
);

/** 推奨の構成（FR-AGT-09）。本人には、払い出しの申請を始めるボタンを出す。 */
function ProposalCard({ proposal, mine }: { proposal: Proposal; mine: boolean }) {
  const text = useText(PROPOSAL_TEXT);
  const groups = useText(GROUPS);
  const id = useId();
  return (
    <section className="proposal" aria-labelledby={id}>
      <h3 className="proposal__title" id={id}>
        {text.title(proposal.display_name)}
      </h3>
      <p>{proposal.summary}</p>
      <dl className="proposal__facts">
        <dt>{text.managementGroup}</dt>
        <dd>
          {groups[proposal.management_group] ?? proposal.management_group}
          {proposal.management_group_reason && (
            <span className="proposal__why">{proposal.management_group_reason}</span>
          )}
        </dd>
        <dt>{text.workload}</dt>
        <dd>{proposal.workload === "Production" ? text.production : text.devTest}</dd>
        <dt>VNet</dt>
        <dd>
          {proposal.vnet_size === null
            ? text.noVnet
            : text.vnet(proposal.vnet_size, proposal.region)}
        </dd>
        <dt>{text.monthly}</dt>
        <dd>{text.monthlyNote(count(proposal.monthly_yen))}</dd>
      </dl>
      {proposal.subnets.length > 0 && (
        <>
          <h4>{text.subnets}</h4>
          <table className="plain stack" aria-label={text.subnets}>
            <thead>
              <tr>
                <th scope="col">{text.name}</th>
                <th scope="col">{text.size}</th>
                <th scope="col">{text.purpose}</th>
              </tr>
            </thead>
            <tbody>
              {proposal.subnets.map((subnet) => (
                <tr key={subnet.name}>
                  <th scope="row">{subnet.name}</th>
                  <td data-label={text.size}>/{subnet.size}</td>
                  <td data-label={text.purpose}>{subnet.purpose}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {proposal.services.length > 0 && (
        <>
          <h4>{text.services}</h4>
          <table className="plain stack" aria-label={text.services}>
            <thead>
              <tr>
                <th scope="col">{text.service}</th>
                <th scope="col">SKU</th>
                <th scope="col" className="num">
                  {text.perMonth}
                </th>
                <th scope="col">{text.reason}</th>
              </tr>
            </thead>
            <tbody>
              {proposal.services.map((service) => (
                <tr key={`${service.name} ${service.sku}`}>
                  <th scope="row" className="plain__wrap">
                    {service.name}
                  </th>
                  <td data-label="SKU">{service.sku}</td>
                  <td data-label={text.perMonth} className="num">
                    {service.monthly_yen === undefined ? "—" : text.yen(count(service.monthly_yen))}
                  </td>
                  <td data-label={text.reason}>{service.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <Items title={text.rules} items={proposal.rules} />
      <Items title={text.openQuestions} items={proposal.open_questions} />
      {proposal.references.length > 0 && (
        <>
          <h4>{text.references}</h4>
          <ul>
            {proposal.references.map((reference) => (
              <li key={reference.url}>
                <a href={reference.url} target="_blank" rel="noreferrer">
                  {reference.title}
                  <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              </li>
            ))}
          </ul>
        </>
      )}
      {mine && (
        <>
          <p className="steps__actions">
            <Link
              className="button"
              to={`/requests/new/subscription?proposal=${encodeURIComponent(proposal.id)}`}
            >
              <FilePlus2 size={15} aria-hidden="true" />
              {text.request}
            </Link>
          </p>
          <p className="form__help">{text.requestNote}</p>
        </>
      )}
    </section>
  );
}

function Items({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </>
  );
}
