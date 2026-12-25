// 費用のタブ。この月の費用、前月や予算との比較、日ごとの推移、内訳。
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { type CostRow, type CostView, type Subscription, useCosts } from "../api";
import { Callout } from "../components/Callout";
import { type Bar, BudgetMeter, Columns, Ranked, Tile } from "../components/Charts";
import { ErrorState, Loading } from "../components/States";
import { change, dayName, money, monthName, percent, resourceName } from "../format";
import { defineText, useText } from "../i18n";
import { when } from "./Requests";

type Ready = Extract<CostView, { state: "ready" }>;

const TEXT = defineText(
  {
    dimensions: {
      service: "サービス",
      resource_group: "リソースグループ",
      resource: "リソース",
      tag: "タグ",
    },
    loading: "費用を読み込んでいます",
    title: (month: string) => `${month}の費用`,
    asOf: {
      before: "Azure の費用のデータは、使ってから反映まで 1 日ほどかかります。最後に読んだのは",
      after: "。",
    },
    breakdown: "内訳",
    breakdownBy: "内訳の分け方",
    tagName: "タグの名前",
    pendingTitle: "費用を集計しています",
    pending:
      "Azure から読んでいます。1 分ほどで、この画面に出ます（開いたままで、切り替わります）。",
    failedTitle: "費用を読めませんでした",
    failed:
      "Azure が混んでいるか、費用を読む権限がありません。10 分ほどして、もう一度開いてください。",
    month: "月",
    monthOption: (current: boolean, month: string) => `${current ? "今月" : "前月"}（${month}）`,
    soFar: "ここまでの費用",
    wholeMonth: "1 か月の費用",
    compared: (amount: string) => `前月の同じ日までは ${amount}`,
    change: (change: string) => `（${change}）`,
    forecast: "月末の見込み",
    againstBudget: "予算との比較",
    noBudget: "予算は決めていません",
    forecastAmount: (amount: string) => `見込み ${amount} ／ `,
    budget: (amount: string) => `予算 ${amount}`,
    allocation: "基盤の費用の負担",
    allocationPending: "集計中",
    share: (total: string, share: string) => `基盤の費用 ${total} の ${share}。`,
    allocationLink: "内訳と計算の式",
    daily: (currency: string) => `日ごとの費用（${currency}）`,
    showTable: "表で見る",
    date: "日付",
    cost: "費用",
    today: "最後の日（今日）の分は、まだ途中の額です。",
    noTagged: "タグの付いたリソースに、費用がありません。",
    noCost: "この月の費用は、ありません。",
    notCountedTitle: "費用は、まだ出ていません",
    notCounted:
      "このサブスクリプションは、Azure の費用の集計に、まだ出ていません。作ったばかりのサブスクリプションは、出るまで 1〜2 日かかります。それまでは、0 と出ます。",
    by: (dimension: string) => `${dimension}ごとの費用`,
  },
  {
    dimensions: {
      service: "Service",
      resource_group: "Resource group",
      resource: "Resource",
      tag: "Tag",
    },
    loading: "Loading costs",
    title: (month: string) => `Costs for ${month}`,
    asOf: {
      before: "Azure cost data shows up about a day after use. Last read",
      after: ".",
    },
    breakdown: "Breakdown",
    breakdownBy: "Break down by",
    tagName: "Tag name",
    pendingTitle: "Calculating costs",
    pending:
      "Reading from Azure. The costs show up on this page in about a minute (it updates while it stays open).",
    failedTitle: "Could not read the costs",
    failed:
      "Azure is busy, or you do not have permission to read costs. Wait about 10 minutes and open this page again.",
    month: "Month",
    monthOption: (current: boolean, month: string) =>
      `${current ? "This month" : "Last month"} (${month})`,
    soFar: "Costs so far",
    wholeMonth: "Costs for the month",
    compared: (amount: string) => `${amount} by the same day last month`,
    change: (change: string) => ` (${change})`,
    forecast: "Month-end forecast",
    againstBudget: "Against the budget",
    noBudget: "No budget is set",
    forecastAmount: (amount: string) => `Forecast ${amount} / `,
    budget: (amount: string) => `Budget ${amount}`,
    allocation: "Allocated platform costs",
    allocationPending: "Calculating",
    share: (total: string, share: string) => `${share} of the platform costs (${total}). `,
    allocationLink: "Breakdown and formula",
    daily: (currency: string) => `Daily costs (${currency})`,
    showTable: "Show as a table",
    date: "Date",
    cost: "Cost",
    today: "The last day (today) is not complete yet.",
    noTagged: "There are no costs for tagged resources.",
    noCost: "There are no costs for this month.",
    notCountedTitle: "No costs yet",
    notCounted:
      "This subscription is not in the Azure cost data yet. A new subscription takes one to two days to appear. Until then, the costs show as 0.",
    by: (dimension: string) => `Costs by ${dimension.toLowerCase()}`,
  },
);

const DIMENSIONS = ["service", "resource_group", "resource", "tag"] as const;
type Dimension = (typeof DIMENSIONS)[number];

export function SubscriptionCosts({ subscription }: { subscription: Subscription }) {
  const text = useText(TEXT);
  const [params, setParams] = useSearchParams();
  const [dimension, setDimension] = useState<Dimension>("service");
  const costs = useCosts(subscription.id, params.get("month") ?? "", params.get("tag") ?? "");

  if (costs.isPending) return <Loading label={text.loading} />;
  if (costs.isLoadingError)
    return <ErrorState error={costs.error} onRetry={() => costs.refetch()} />;
  const view = costs.data;
  if (view.state !== "ready") return <CostNotReady state={view.state} />;

  /** 月やタグを替える。ほかの指定（タブなど）は、残す。 */
  const choose = (key: "month" | "tag", value: string) =>
    setParams(
      (before) => {
        const next = new URLSearchParams(before);
        next.set(key, value);
        return next;
      },
      { replace: true },
    );
  const current = view.month === view.months[0];
  return (
    <section className="entry" aria-labelledby="costs-title">
      <h2 className="entry__title" id="costs-title">
        {text.title(monthName(view.month))}
      </h2>
      <p className="entry__note">
        {text.asOf.before} {when(view.as_of)}
        {text.asOf.after}
      </p>
      {/* 月やタグを替えて読み直している間は、前の表示を薄くして残す。 */}
      <div className="entry__body" data-stale={costs.isPlaceholderData || undefined}>
        {!view.counted && (
          <Callout title={text.notCountedTitle}>
            <p>{text.notCounted}</p>
          </Callout>
        )}
        <Months
          months={view.months}
          month={view.month}
          choose={(month) => choose("month", month)}
        />
        <Figures view={view} current={current} />
        <Daily view={view} current={current} />

        <figure className="figure">
          <figcaption className="figure__head">
            <span className="figure__title">{text.breakdown}</span>
            <fieldset className="segmented">
              <legend className="visually-hidden">{text.breakdownBy}</legend>
              {DIMENSIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={item === dimension}
                  onClick={() => {
                    setDimension(item);
                    // タグ別は、タグの名前を選んでから出す。はじめは、1 つ目の名前。
                    if (item === "tag" && !view.tag && view.tag_keys[0]) {
                      choose("tag", view.tag_keys[0]);
                    }
                  }}
                >
                  {text.dimensions[item]}
                </button>
              ))}
            </fieldset>
          </figcaption>
          {dimension === "tag" && view.tag_keys.length > 0 && (
            <label className="figure__option">
              {text.tagName}
              <select value={view.tag} onChange={(event) => choose("tag", event.target.value)}>
                {view.tag_keys.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Breakdown view={view} dimension={dimension} />
        </figure>
      </div>
    </section>
  );
}

/** 費用を、まだ読めていないとき。読んでいる途中は、数秒おきに聞き直している。 */
export function CostNotReady({ state }: { state: "pending" | "failed" }) {
  const text = useText(TEXT);
  return state === "pending" ? (
    <Callout title={text.pendingTitle}>
      <p>{text.pending}</p>
    </Callout>
  ) : (
    <Callout tone="warn" title={text.failedTitle}>
      <p>{text.failed}</p>
    </Callout>
  );
}

/** 月の切り替え。今月と前月。 */
export function Months({
  months,
  month,
  choose,
}: {
  months: string[];
  month: string;
  choose: (month: string) => void;
}) {
  const text = useText(TEXT);
  return (
    <fieldset className="segmented">
      <legend className="visually-hidden">{text.month}</legend>
      {months.map((item, index) => (
        <button key={item} type="button" aria-pressed={item === month} onClick={() => choose(item)}>
          {text.monthOption(index === 0, monthName(item))}
        </button>
      ))}
    </fieldset>
  );
}

function Figures({ view, current }: { view: Ready; current: boolean }) {
  const text = useText(TEXT);
  const { currency, total, compared, forecast, budget, allocation } = view;
  const against = forecast ?? total;
  return (
    <ul className="tiles">
      <li>
        <Tile label={current ? text.soFar : text.wholeMonth} value={money(total, currency)}>
          {compared !== null && (
            <>
              {text.compared(money(compared, currency))}
              {change(total, compared) && text.change(change(total, compared))}
            </>
          )}
        </Tile>
      </li>
      <li>
        <Tile
          label={current ? text.forecast : text.againstBudget}
          value={budget === null ? money(against, currency) : percent(against / budget)}
        >
          {budget === null ? (
            text.noBudget
          ) : (
            <>
              <BudgetMeter amount={against} budget={budget} />
              {current && text.forecastAmount(money(against, currency))}
              {text.budget(money(budget, currency))}
            </>
          )}
        </Tile>
      </li>
      {allocation && (
        <li>
          <Tile
            label={text.allocation}
            value={
              allocation.state === "ready"
                ? money(allocation.amount, currency)
                : text.allocationPending
            }
          >
            {allocation.state === "ready" &&
              text.share(money(allocation.platform_total, currency), percent(allocation.share, 1))}
            <Link to={`/costs?month=${view.month}`}>{text.allocationLink}</Link>
          </Tile>
        </li>
      )}
    </ul>
  );
}

function Daily({ view, current }: { view: Ready; current: boolean }) {
  const text = useText(TEXT);
  const [table, setTable] = useState(false);
  const title = text.daily(view.currency);
  return (
    <figure className="figure">
      <figcaption className="figure__head">
        <span className="figure__title">{title}</span>
        <button
          type="button"
          className="button button--ghost"
          aria-pressed={table}
          onClick={() => setTable(!table)}
        >
          {text.showTable}
        </button>
      </figcaption>
      {table ? (
        <table className="plain figure__table">
          <thead>
            <tr>
              <th scope="col">{text.date}</th>
              <th scope="col">{text.cost}</th>
            </tr>
          </thead>
          <tbody>
            {view.days.map((day) => (
              <tr key={day.date}>
                <th scope="row">{dayName(day.date)}</th>
                <td>{money(day.cost, view.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Columns
          title={title}
          columns={view.days.map((day) => ({
            key: day.date,
            label: dayName(day.date),
            value: day.cost,
          }))}
          format={(value) => money(value, view.currency)}
          axis={(_, index) => (index === 0 || (index + 1) % 5 === 0 ? `${index + 1}` : "")}
        />
      )}
      {current && <p className="figure__note">{text.today}</p>}
    </figure>
  );
}

function Breakdown({ view, dimension }: { view: Ready; dimension: Dimension }) {
  const text = useText(TEXT);
  const label = text.dimensions[dimension];
  const rows: CostRow[] = view.by[dimension] ?? [];
  if (dimension === "tag" && view.tag_keys.length === 0) {
    return <p className="figure__note">{text.noTagged}</p>;
  }
  if (rows.length === 0) return <p className="figure__note">{text.noCost}</p>;
  const bars: Bar[] = rows.map((row) => {
    const resource = dimension === "resource" ? resourceName(row.name) : null;
    return {
      key: row.name,
      title: resource ? row.name : undefined,
      name: resource ? (
        <>
          {resource.name}
          {resource.where && <small>{resource.where}</small>}
        </>
      ) : (
        row.name
      ),
      value: row.cost,
      // まとめた行（その他）は、色を抑える。
      quiet: Boolean(row.folded),
    };
  });
  return (
    <Ranked
      caption={text.by(label)}
      head={[label, text.cost]}
      bars={bars}
      format={(value) => money(value, view.currency)}
    />
  );
}
