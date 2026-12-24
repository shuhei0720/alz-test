// 管理の画面の、エージェントの部分。調査の入り口と、利用状況（FR-AGT-07、FR-AGT-11、FR-AGT-12）。

import { Search } from "lucide-react";
import { useId } from "react";
import { Link } from "react-router";
import { type AgentEvaluation, type AgentModel, type AgentStats, useAgentStats } from "../api";
import { Badge } from "../components/Badge";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, dateName, monthName } from "../format";
import { defineText, locale, useText } from "../i18n";
import { AGENTS, pathOf } from "./Agents";
import { when } from "./Requests";

const TEXT = defineText(
  {
    investigation: "調査",
    investigationNote: "基盤で起きたことを、エージェントと調べる",
    startInvestigation: "調査を始める",
    stats: "エージェントの利用状況",
    month: (month: string) => `${month}の分。`,
    costNote: "費用は、トークン数とモデルの単価から出した目安です。",
    loading: "利用状況を読み込んでいます",
    yen: (amount: string) => `${amount} 円`,
    byAgent: "エージェントとモデルごと",
    notUsed: "今月は、まだ使われていません。",
    agent: "エージェント",
    model: "モデル",
    answers: "回答",
    tokens: "トークン",
    cost: "費用の目安",
    times: (count: string) => `${count} 回`,
    byUser: "利用者ごと",
    user: "利用者",
    admin: "基盤管理者",
    models: "モデルの版と廃止の予定",
    lastEvaluation: "最後の評価",
    feedback: "回答の評価",
    feedbackNote: (good: string, bad: string) =>
      `役に立った ${good} 件・役に立たなかった ${bad} 件。役に立たなかった相談は、エージェントの評価（tests/agents/）に足す候補です。`,
    dot: "・",
    recent: "最近の相談",
    noRecent: "今月の相談は、まだありません",
    version: "版",
    uses: "使っているところ",
    retires: "廃止の予定",
    list: "、",
    unused: "使っていない",
    unknownRetires: "確かめられません（Foundry から読めませんでした）",
    noRetires: "決まっていません",
    daysLeft: (days: number) => `あと ${days} 日`,
    passed: "合格",
    notPassed: "不合格",
    unknownEvaluation: "確かめられません（評価の結果を読めませんでした）。",
    notEvaluated:
      "まだ評価していません。エージェントを変えて main にマージしたときと、週 1 回、パイプラインが評価します。",
    summary: (cases: string, passed: string, cost: string, commit: string) =>
      `${cases} 問のうち ${passed} 問が合格・費用の目安 ${cost}・コミット ${commit}`,
    perCase: "評価の質問ごと",
    question: "質問",
    verdict: "判定",
    score: "点",
    reason: "理由",
    secondTry: "（2 回目で合格）",
    noScore: "採点なし",
    sentence: "。",
  },
  {
    investigation: "Investigation",
    investigationNote: "Investigate what happened on the platform with an agent",
    startInvestigation: "Start an investigation",
    stats: "Agent usage",
    month: (month: string) => `For ${month}. `,
    costNote: "Costs are estimates from the token counts and the unit prices of the models.",
    loading: "Loading usage",
    yen: (amount: string) => `¥${amount}`,
    byAgent: "By agent and model",
    notUsed: "Not used yet this month.",
    agent: "Agent",
    model: "Model",
    answers: "Answers",
    tokens: "Tokens",
    cost: "Estimated cost",
    times: (count: string) => count,
    byUser: "By user",
    user: "User",
    admin: "Platform administrator",
    models: "Model versions and retirement dates",
    lastEvaluation: "Last evaluation",
    feedback: "Ratings of answers",
    feedbackNote: (good: string, bad: string) =>
      `Helpful: ${good} · Not helpful: ${bad}. Conversations rated not helpful are candidates to add to the agent evaluations (tests/agents/).`,
    dot: " · ",
    recent: "Recent conversations",
    noRecent: "No conversations yet this month",
    version: "Version",
    uses: "Used by",
    retires: "Retirement",
    list: ", ",
    unused: "Not used",
    unknownRetires: "Unknown (could not read it from Foundry)",
    noRetires: "Not scheduled",
    daysLeft: (days: number) => (days === 1 ? "1 day left" : `${days} days left`),
    passed: "Passed",
    notPassed: "Failed",
    unknownEvaluation: "Unknown (could not read the evaluation results).",
    notEvaluated:
      "Not evaluated yet. The pipeline evaluates the agents when a change to them is merged into main, and once a week.",
    summary: (cases: string, passed: string, cost: string, commit: string) =>
      `${passed} of ${cases} questions passed · estimated cost ${cost} · commit ${commit}`,
    perCase: "By evaluation question",
    question: "Question",
    verdict: "Result",
    score: "Score",
    reason: "Reason",
    secondTry: " (passed on the second try)",
    noScore: "Not scored",
    sentence: ". ",
  },
);

/** 調査のエージェントの入り口。 */
export function InvestigateSection() {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const id = useId();
  return (
    <section className="entry" aria-labelledby={id}>
      <h2 className="entry__title" id={id}>
        {text.investigation}
      </h2>
      <p className="entry__note">{text.investigationNote}</p>
      <div className="entry__body">
        <p>{agents.investigate.summary}</p>
        <p className="steps__actions">
          <Link className="button" to="/admin/investigate">
            <Search size={15} aria-hidden="true" />
            {text.startInvestigation}
          </Link>
        </p>
      </div>
    </section>
  );
}

/** 今月の利用状況、モデルの版と廃止の予定、最後の評価、回答の評価、最近の相談。 */
export function AgentStatsSection() {
  const text = useText(TEXT);
  const id = useId();
  const stats = useAgentStats(true);
  return (
    <section className="entry" aria-labelledby={id}>
      <h2 className="entry__title" id={id}>
        {text.stats}
      </h2>
      <p className="entry__note">
        {stats.data ? text.month(monthName(stats.data.month)) : ""}
        {text.costNote}
      </p>
      <div className="entry__body">
        {stats.isPending ? (
          <Loading label={text.loading} rows={2} />
        ) : stats.isLoadingError ? (
          <ErrorState error={stats.error} onRetry={() => stats.refetch()} />
        ) : (
          <Stats stats={stats.data} />
        )}
      </div>
    </section>
  );
}

function yen(value: number, text: (typeof TEXT)["ja"]) {
  return text.yen(new Intl.NumberFormat(locale(), { maximumFractionDigits: 1 }).format(value));
}

function Stats({ stats }: { stats: AgentStats }) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const { feedback } = stats;
  return (
    <>
      <h3>{text.byAgent}</h3>
      {stats.agents.length === 0 ? (
        <p>{text.notUsed}</p>
      ) : (
        <table className="plain stack" aria-label={text.byAgent}>
          <thead>
            <tr>
              <th scope="col">{text.agent}</th>
              <th scope="col">{text.model}</th>
              <th scope="col">{text.answers}</th>
              <th scope="col">{text.tokens}</th>
              <th scope="col">{text.cost}</th>
            </tr>
          </thead>
          <tbody>
            {stats.agents.map((item) => (
              <tr key={`${item.agent} ${item.model}`}>
                <th scope="row">{item.title}</th>
                <td data-label={text.model}>{item.model}</td>
                <td data-label={text.answers}>{text.times(count(item.answers))}</td>
                <td data-label={text.tokens}>{count(item.tokens)}</td>
                <td data-label={text.cost}>{yen(item.yen, text)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {stats.users.length > 0 && (
        <>
          <h3>{text.byUser}</h3>
          <table className="plain stack" aria-label={text.byUser}>
            <thead>
              <tr>
                <th scope="col">{text.user}</th>
                <th scope="col">{text.answers}</th>
                <th scope="col">{text.tokens}</th>
                <th scope="col">{text.cost}</th>
              </tr>
            </thead>
            <tbody>
              {stats.users.map((item) => (
                <tr key={item.name}>
                  <th scope="row">
                    {item.name} {item.admin && <Badge>{text.admin}</Badge>}
                  </th>
                  <td data-label={text.answers}>{text.times(count(item.answers))}</td>
                  <td data-label={text.tokens}>{count(item.tokens)}</td>
                  <td data-label={text.cost}>{yen(item.yen, text)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      <h3>{text.models}</h3>
      <Models models={stats.models} />

      <h3>{text.lastEvaluation}</h3>
      <Evaluation evaluation={stats.evaluation} />

      <h3>{text.feedback}</h3>
      <p>{text.feedbackNote(count(feedback.good), count(feedback.bad))}</p>
      {feedback.bad_recent.length > 0 && (
        <ul className="linklist">
          {feedback.bad_recent.map((item) => (
            <li key={`${item.conversation} ${item.at}`}>
              <Link to={pathOf(item.agent, item.conversation)}>{item.question}</Link>
              <span className="linklist__meta">
                {item.title}
                {text.dot}
                {item.who}
                {text.dot}
                {when(item.at)}
              </span>
            </li>
          ))}
        </ul>
      )}

      <h3>{text.recent}</h3>
      {stats.recent.length === 0 ? (
        <Empty title={text.noRecent} />
      ) : (
        <ul className="linklist">
          {stats.recent.map((item) => (
            <li key={item.conversation}>
              <Link to={pathOf(item.agent, item.conversation)}>{item.title}</Link>
              <span className="linklist__meta">
                {agents[item.agent].title}
                {text.dot}
                {item.who}
                {text.dot}
                {when(item.at)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** 廃止まで、これより短いものに印を付ける（日）。版の更新は、評価に合格してから（ADR-0036）。 */
const SOON = 90;

function Models({ models }: { models: AgentModel[] }) {
  const text = useText(TEXT);
  return (
    <table className="plain stack" aria-label={text.models}>
      <thead>
        <tr>
          <th scope="col">{text.model}</th>
          <th scope="col">{text.version}</th>
          <th scope="col">{text.uses}</th>
          <th scope="col">{text.retires}</th>
        </tr>
      </thead>
      <tbody>
        {models.map((model) => (
          <tr key={`${model.name} ${model.version}`}>
            <th scope="row">{model.name}</th>
            <td data-label={text.version}>{model.version}</td>
            <td data-label={text.uses}>{model.uses.join(text.list) || text.unused}</td>
            <td data-label={text.retires}>
              <Retires model={model} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Retires({ model }: { model: AgentModel }) {
  const text = useText(TEXT);
  if (!model.known) return <>{text.unknownRetires}</>;
  if (!model.retires) return <>{text.noRetires}</>;
  const days = Math.ceil((new Date(model.retires).getTime() - Date.now()) / 86_400_000);
  return (
    <>
      {dateName(model.retires)}{" "}
      {days <= SOON && (
        <Badge tone={days <= 30 ? "danger" : "warn"}>{text.daysLeft(Math.max(days, 0))}</Badge>
      )}
    </>
  );
}

function Verdict({ passed }: { passed: boolean }) {
  const text = useText(TEXT);
  return passed ? (
    <Badge tone="ok">{text.passed}</Badge>
  ) : (
    <Badge tone="danger">{text.notPassed}</Badge>
  );
}

/** 最後の評価。配る前と週 1 回、決まった質問を本物のモデルに聞いて確かめる（ADR-0036）。 */
function Evaluation({ evaluation }: { evaluation: AgentEvaluation }) {
  const text = useText(TEXT);
  const agents = useText(AGENTS);
  const { result } = evaluation;
  if (evaluation.state === "unknown") {
    return <p>{text.unknownEvaluation}</p>;
  }
  if (!result) {
    return <p>{text.notEvaluated}</p>;
  }
  const passed = result.cases.filter((item) => item.passed).length;
  return (
    <>
      <p>
        {when(result.at)}
        {text.dot}
        <Verdict passed={result.passed} />
        {text.dot}
        {text.summary(
          count(result.cases.length),
          count(passed),
          yen(result.yen, text),
          result.commit.slice(0, 7),
        )}
      </p>
      <table className="plain stack" aria-label={text.perCase}>
        <thead>
          <tr>
            <th scope="col">{text.question}</th>
            <th scope="col">{text.agent}</th>
            <th scope="col">{text.verdict}</th>
            <th scope="col">{text.score}</th>
            <th scope="col">{text.reason}</th>
          </tr>
        </thead>
        <tbody>
          {result.cases.map((item) => (
            <tr key={item.case}>
              <th scope="row">{item.case}</th>
              <td data-label={text.agent}>{agents[item.agent].title}</td>
              <td data-label={text.verdict}>
                <Verdict passed={item.passed} />
                {item.passed && item.attempts > 1 && text.secondTry}
              </td>
              <td data-label={text.score}>{item.score ?? text.noScore}</td>
              <td data-label={text.reason}>
                {[...item.problems, item.reason].filter(Boolean).join(text.sentence)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
