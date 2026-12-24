// サブスクリプション 1 つの画面。上に要約の札、その下に、費用、セキュリティ、準拠、推奨事項。
import { ArrowUpRight, PenLine } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";
import { type Insight, type Session, useInsights, useSubscription } from "../api";
import { LevelBadge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { BudgetMeter, Meter, Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { money, percent } from "../format";
import { defineText, useText } from "../i18n";
import { closedReason } from "./Requests";
import { SubscriptionCosts } from "./SubscriptionCosts";
import { Advisor, Compliance, Security } from "./SubscriptionFindings";

const TEXT = defineText(
  {
    tabs: { costs: "費用", security: "セキュリティ", compliance: "準拠", advisor: "推奨事項" },
    loading: "サブスクリプションを読み込んでいます",
    notFound: "サブスクリプションが見つかりません",
    notFoundNote: "ID が違うか、このサブスクリプションの Azure のロールを持っていません。",
    backHome: "ホームへ戻る",
    home: "ホーム",
    managementGroup: "管理グループ",
    none: "なし",
    azureName: "Azure での名前",
    id: "ID",
    level: "あなたの権限",
    request: "申請する",
    openInAzure: "Azure ポータルで開く",
    tabsLabel: "表示する内容",
    notDeployedTitle: "基盤がデプロイされていません",
    notDeployed: "費用、セキュリティ、準拠の表示は、基盤がある間だけ使えます。",
    summaryLoading: "要約を読み込んでいます",
    summary: "要約",
    secureScore: "セキュアスコア",
    scoreLabel: (score: number) => `100 点満点の ${score} 点`,
    notScored: "まだ採点されていません",
    high: (count: number) => `重大度「高」の推奨事項 ${count} 件`,
    noHigh: "重大度「高」の推奨事項はありません",
    noncompliant: "ポリシーの非準拠",
    count: (count: number) => `${count} 件`,
    noncompliantNote: "決まりに合っていない項目",
    advisor: "推奨事項",
    advisorNote: "Azure Advisor からの提案",
    costThisMonth: "今月の費用",
    pending: "集計中",
    reading: "Azure から読んでいます",
    failed: "読めませんでした",
    forecast: (amount: string) => `月末の見込み ${amount}`,
    ofBudget: (ratio: string) => `（予算の ${ratio}）`,
  },
  {
    tabs: {
      costs: "Costs",
      security: "Security",
      compliance: "Compliance",
      advisor: "Recommendations",
    },
    loading: "Loading the subscription",
    notFound: "Subscription not found",
    notFoundNote: "The ID is wrong, or you do not have an Azure role on this subscription.",
    backHome: "Back to home",
    home: "Home",
    managementGroup: "Management group",
    none: "None",
    azureName: "Name in Azure",
    id: "ID",
    level: "Your access",
    request: "Make a request",
    openInAzure: "Open in the Azure portal",
    tabsLabel: "What to show",
    notDeployedTitle: "The platform is not deployed",
    notDeployed: "Costs, security, and compliance can be shown only while the platform exists.",
    summaryLoading: "Loading the summary",
    summary: "Summary",
    secureScore: "Secure score",
    scoreLabel: (score: number) => `${score} out of 100 points`,
    notScored: "Not scored yet",
    high: (count: number) =>
      count === 1 ? "1 high-severity recommendation" : `${count} high-severity recommendations`,
    noHigh: "No high-severity recommendations",
    noncompliant: "Policy noncompliance",
    count: (count: number) => `${count}`,
    noncompliantNote: "Items that do not follow the rules",
    advisor: "Recommendations",
    advisorNote: "Suggestions from Azure Advisor",
    costThisMonth: "Cost this month",
    pending: "Calculating",
    reading: "Reading from Azure",
    failed: "Could not read",
    forecast: (amount: string) => `Month-end forecast: ${amount}`,
    ofBudget: (ratio: string) => ` (${ratio} of the budget)`,
  },
);

const TABS = ["costs", "security", "compliance", "advisor"] as const;

export function SubscriptionPage({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const subscription = useSubscription(id);

  if (subscription.isPending) return <Loading label={text.loading} />;
  if (subscription.isLoadingError) {
    return <ErrorState error={subscription.error} onRetry={() => subscription.refetch()} />;
  }
  const found = subscription.data;
  if (!found) {
    return (
      <Empty title={text.notFound}>
        <p>{text.notFoundNote}</p>
        <p>
          <Link className="button" to="/">
            {text.backHome}
          </Link>
        </p>
      </Empty>
    );
  }

  const tab = TABS.find((item) => item === params.get("tab")) ?? "costs";
  // 申請できるのは、払い出したもので、所有者か共同作成者のロールを持っているとき。
  const requestable =
    closedReason(session.platform) === "" && found.landing_zone !== "" && found.can_request;
  return (
    <>
      <p className="crumbs">
        <Link to="/">{text.home}</Link> › {found.display_name}
      </p>
      <header className="entry">
        <h1 className="entry__title">{found.display_name}</h1>
        <div className="entry__body">
          <dl className="kv">
            <dt>{text.managementGroup}</dt>
            <dd>{found.management_group || text.none}</dd>
            <dt>{text.azureName}</dt>
            <dd>{found.name}</dd>
            <dt>{text.id}</dt>
            <dd className="mono">{found.id}</dd>
            <dt>{text.level}</dt>
            <dd>
              <LevelBadge level={found.level} />
            </dd>
          </dl>
        </div>
        <p className="entry__foot">
          {requestable && (
            <Link to={`/requests/new?landing_zone=${encodeURIComponent(found.landing_zone)}`}>
              <PenLine size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
              {text.request}
            </Link>
          )}
          <a
            href={`https://portal.azure.com/#@/resource/subscriptions/${found.id}/overview`}
            target="_blank"
            rel="noreferrer"
          >
            {text.openInAzure}
            <ArrowUpRight size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />
          </a>
        </p>
      </header>

      {session.platform.deployed ? (
        <>
          <Summary id={found.id} />
          <nav className="tabs" aria-label={text.tabsLabel}>
            {TABS.map((item) => (
              <Link
                key={item}
                to={`?tab=${item}`}
                replace
                aria-current={item === tab ? "page" : undefined}
              >
                {text.tabs[item]}
              </Link>
            ))}
          </nav>
          {tab === "costs" && <SubscriptionCosts subscription={found} />}
          {tab === "security" && <Security subscription={found} requestable={requestable} />}
          {tab === "compliance" && <Compliance subscription={found} requestable={requestable} />}
          {tab === "advisor" && <Advisor subscription={found} />}
        </>
      ) : (
        <Callout tone="warn" title={text.notDeployedTitle}>
          <p>{text.notDeployed}</p>
        </Callout>
      )}
    </>
  );
}

/** 要約の札。押すと、その内容のタブに替わる。 */
function Summary({ id }: { id: string }) {
  const text = useText(TEXT);
  const insights = useInsights();
  if (insights.isPending) return <Loading label={text.summaryLoading} rows={1} />;
  if (insights.isLoadingError) {
    return <ErrorState error={insights.error} onRetry={() => insights.refetch()} />;
  }
  const insight = insights.data[id];
  if (!insight) return null;
  return (
    <ul className="tiles" aria-label={text.summary}>
      <li>
        <CostTile cost={insight.cost} />
      </li>
      <li>
        <Tile
          label={text.secureScore}
          value={insight.score === null ? "—" : `${insight.score}%`}
          to="?tab=security"
        >
          {insight.score !== null && (
            <Meter value={insight.score / 100} label={text.scoreLabel(insight.score)} />
          )}
          {insight.score === null
            ? text.notScored
            : insight.high > 0
              ? text.high(insight.high)
              : text.noHigh}
        </Tile>
      </li>
      <li>
        <Tile
          label={text.noncompliant}
          value={text.count(insight.noncompliant)}
          to="?tab=compliance"
        >
          {text.noncompliantNote}
        </Tile>
      </li>
      <li>
        <Tile label={text.advisor} value={text.count(insight.advisor)} to="?tab=advisor">
          {text.advisorNote}
        </Tile>
      </li>
    </ul>
  );
}

function CostTile({ cost }: { cost: Insight["cost"] }) {
  const text = useText(TEXT);
  if (cost.state !== "ready") {
    return (
      <Tile
        label={text.costThisMonth}
        value={cost.state === "pending" ? text.pending : "—"}
        to="?tab=costs"
      >
        {cost.state === "pending" ? text.reading : text.failed}
      </Tile>
    );
  }
  const { currency, total, forecast, budget } = cost;
  return (
    <Tile label={text.costThisMonth} value={money(total, currency)} to="?tab=costs">
      {budget !== null && <BudgetMeter amount={forecast} budget={budget} />}
      {text.forecast(money(forecast, currency))}
      {budget !== null && text.ofBudget(percent(forecast / budget))}
    </Tile>
  );
}
