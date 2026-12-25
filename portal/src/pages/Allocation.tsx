// 基盤の費用と、その配賦。計算の式、基盤の費用の内訳、払い出しごとの割合と負担額を見せる。
import { Link, useSearchParams } from "react-router";
import { type Allocation, type Session, useAllocation } from "../api";
import { Callout } from "../components/Callout";
import { Ranked, Tile } from "../components/Charts";
import { ErrorState, Loading } from "../components/States";
import { money, monthName, percent } from "../format";
import { defineText, useText } from "../i18n";
import { CostNotReady, Months } from "./SubscriptionCosts";

type Ready = Extract<Allocation, { state: "ready" }>;

const TEXT = defineText(
  {
    title: "基盤の費用と配賦",
    intro:
      "ハブのネットワーク、ログ、ポリシー、このポータルなど、みんなで使う基盤の費用は、払い出したサブスクリプションの費用に比例して、利用者が負担します。ここでは、基盤の費用の内訳と、負担額の計算を確かめられます。",
    notDeployedTitle: "基盤がデプロイされていません",
    notDeployed: "費用の表示は、基盤がある間だけ使えます。",
    loading: "費用を読み込んでいます",
    rules: {
      proportional: "",
      equal: "この月は、どの払い出しにも費用がないので、等分しています。",
      none: "払い出したサブスクリプションがないので、配賦していません。",
    },
    shares: (month: string) => `${month}の配賦`,
    provisional:
      "今月の分は、ここまでの実費で計算した見込みです。月が替わると、前月の分として固まります。",
    unreadTitle: "費用を読めていないサブスクリプションがあります",
    unread: (count: number) =>
      `${count} 件のサブスクリプションの費用を、まだ読めていません。その分は、費用を 0 として計算しています。作ったばかりのサブスクリプションは、読めるまで 30 分ほどかかります。読めたら、計算し直します。`,
    platform: "基盤の費用",
    platformNote: "基盤用と、常設部分用のサブスクリプションの合計",
    base: "払い出し全体の費用",
    baseNote: "割合を出すときの分母",
    mine: "あなたのサブスクリプションの負担",
    mineNote: "下の表の負担額の合計",
    formula: "負担額 ＝ 基盤の費用 × （そのサブスクリプションの費用 ÷ 払い出し全体の費用）",
    rounding: "通貨の最小の単位に丸め、負担額の合計が、基盤の費用にちょうど合うようにしています。",
    sharesCaption: "払い出しごとの負担額",
    subscription: "サブスクリプション",
    cost: "費用",
    share: "割合",
    allocated: "負担額",
    onlyYours:
      "表には、あなたが Azure のロールを持っているサブスクリプションの分だけを出しています。",
    breakdown: "基盤の費用の内訳",
    bySubscription: "サブスクリプションごと",
    bySubscriptionCaption: "基盤の費用（サブスクリプションごと）",
    byService: "サービスごと",
    byServiceCaption: "基盤の費用（サービスごと）",
    service: "サービス",
    noCost: "この月の費用は、ありません。",
  },
  {
    title: "Platform costs and cost allocation",
    intro:
      "Users pay for the shared platform (the hub network, logs, policies, this portal, and so on) in proportion to the costs of their vended subscriptions. Here you can check the breakdown of the platform costs and how each share is calculated.",
    notDeployedTitle: "The platform is not deployed",
    notDeployed: "Costs can be shown only while the platform exists.",
    loading: "Loading costs",
    rules: {
      proportional: "",
      equal: "No vended subscription has costs this month, so the costs are split equally. ",
      none: "There are no vended subscriptions, so nothing is allocated. ",
    },
    shares: (month: string) => `Cost allocation for ${month}`,
    provisional:
      "This month is an estimate from the actual costs so far. It becomes final when the month ends.",
    unreadTitle: "Some subscriptions could not be read",
    unread: (count: number) =>
      `The costs of ${count} subscription(s) could not be read yet. They are counted as 0 for now. A new subscription takes about 30 minutes to become readable. The allocation is recalculated once they can be read.`,
    platform: "Platform costs",
    platformNote: "Total of the platform and always-on part subscriptions",
    base: "Costs of all vended subscriptions",
    baseNote: "The denominator of each share",
    mine: "Allocated to your subscriptions",
    mineNote: "Total of the allocated amounts in the table below",
    formula:
      "Allocated amount = platform costs × (costs of the subscription ÷ costs of all vended subscriptions)",
    rounding:
      "Amounts are rounded to the smallest unit of the currency, so that they add up to exactly the platform costs.",
    sharesCaption: "Allocated amount for each vended subscription",
    subscription: "Subscription",
    cost: "Cost",
    share: "Share",
    allocated: "Allocated",
    onlyYours: "The table shows only the subscriptions you have an Azure role on.",
    breakdown: "Breakdown of the platform costs",
    bySubscription: "By subscription",
    bySubscriptionCaption: "Platform costs (by subscription)",
    byService: "By service",
    byServiceCaption: "Platform costs (by service)",
    service: "Service",
    noCost: "There are no costs for this month.",
  },
);

export function AllocationPage({ session }: { session: Session }) {
  const text = useText(TEXT);
  const [params, setParams] = useSearchParams();
  const { deployed } = session.platform;
  const allocation = useAllocation(params.get("month") ?? "", deployed);
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
        </div>
      </header>
      {!deployed ? (
        <Callout tone="warn" title={text.notDeployedTitle}>
          <p>{text.notDeployed}</p>
        </Callout>
      ) : allocation.isPending ? (
        <Loading label={text.loading} />
      ) : allocation.isLoadingError ? (
        <ErrorState error={allocation.error} onRetry={() => allocation.refetch()} />
      ) : allocation.data.state !== "ready" ? (
        <CostNotReady state={allocation.data.state} />
      ) : (
        <div data-stale={allocation.isPlaceholderData || undefined}>
          <div className="filters">
            <Months
              months={allocation.data.months}
              month={allocation.data.month}
              choose={(month) => setParams({ month }, { replace: true })}
            />
          </div>
          <Shares view={allocation.data} admin={session.user.admin} />
        </div>
      )}
    </>
  );
}

function Shares({ view, admin }: { view: Ready; admin: boolean }) {
  const text = useText(TEXT);
  const { currency, platform, base, rows } = view;
  const mine = rows.reduce((sum, row) => sum + row.allocated, 0);
  const format = (value: number) => money(value, currency);
  return (
    <>
      <section className="entry" aria-labelledby="shares-title">
        <h2 className="entry__title" id="shares-title">
          {text.shares(monthName(view.month))}
        </h2>
        {view.provisional && <p className="entry__note">{text.provisional}</p>}
        <div className="entry__body">
          {view.unread > 0 && (
            <Callout tone="warn" title={text.unreadTitle}>
              <p>{text.unread(view.unread)}</p>
            </Callout>
          )}
          <ul className="tiles">
            <li>
              <Tile label={text.platform} value={format(platform.total)}>
                {text.platformNote}
              </Tile>
            </li>
            <li>
              <Tile label={text.base} value={format(base)}>
                {text.baseNote}
              </Tile>
            </li>
            {!admin && (
              <li>
                <Tile label={text.mine} value={format(mine)}>
                  {text.mineNote}
                </Tile>
              </li>
            )}
          </ul>
          <p className="formula">{text.formula}</p>
          <p className="entry__note">
            {text.rules[view.rule]}
            {text.rounding}
          </p>
          {rows.length > 0 && (
            <table className="plain stack">
              <caption className="visually-hidden">{text.sharesCaption}</caption>
              <thead>
                <tr>
                  <th scope="col">{text.subscription}</th>
                  <th scope="col">{text.cost}</th>
                  <th scope="col">{text.share}</th>
                  <th scope="col">{text.allocated}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <th scope="row">
                      <Link to={`/subscriptions/${row.id}`}>{row.name}</Link>
                    </th>
                    <td data-label={text.cost}>{format(row.cost)}</td>
                    <td data-label={text.share}>{percent(row.share, 1)}</td>
                    <td data-label={text.allocated}>{format(row.allocated)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!admin && <p className="entry__note">{text.onlyYours}</p>}
        </div>
      </section>

      <section className="entry" aria-labelledby="platform-title">
        <h2 className="entry__title" id="platform-title">
          {text.breakdown}
        </h2>
        <div className="entry__body">
          <figure className="figure">
            <figcaption className="figure__head">
              <span className="figure__title">{text.bySubscription}</span>
            </figcaption>
            <Ranked
              caption={text.bySubscriptionCaption}
              head={[text.subscription, text.cost]}
              bars={platform.subscriptions.map((row) => ({
                key: row.name,
                name: row.name,
                value: row.cost,
              }))}
              format={format}
            />
          </figure>
          <figure className="figure">
            <figcaption className="figure__head">
              <span className="figure__title">{text.byService}</span>
            </figcaption>
            {platform.services.length === 0 ? (
              <p className="figure__note">{text.noCost}</p>
            ) : (
              <Ranked
                caption={text.byServiceCaption}
                head={[text.service, text.cost]}
                bars={platform.services.map((row) => ({
                  key: row.name,
                  name: row.name,
                  value: row.cost,
                  quiet: Boolean(row.folded),
                }))}
                format={format}
              />
            )}
          </figure>
        </div>
      </section>
    </>
  );
}
