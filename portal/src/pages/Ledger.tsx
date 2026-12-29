// 台帳。サブスクリプションの一覧（FR-PRT-30）、Private DNS ゾーン（FR-PRT-31。DnsLedger.tsx）、
// 適用除外（FR-PRT-32。ExemptionLedger.tsx）、権限（FR-PRT-33。AccessLedger.tsx）。
// Azure にあるものと、払い出しの定義を、1 行にまとめて見せる。
// ポータルは、台帳を別に持たない。Azure と定義が正で、ここではそれを並べるだけ。費用は、ホームと同じ要約を重ねる。
import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router";
import {
  type Insight,
  type LedgerRow,
  type LedgerStatus,
  type Session,
  useInsights,
  useLedger,
} from "../api";
import { Badge } from "../components/Badge";
import { LedgerList, optionsOf } from "../components/LedgerList";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, dateName, money, percent, saveCsv } from "../format";
import { defineText, textOf, useText } from "../i18n";
import { AccessLedger } from "./AccessLedger";
import { DnsLedger } from "./DnsLedger";
import { ExemptionLedger } from "./ExemptionLedger";
import { FirewallLedger } from "./FirewallLedger";
import { closedReason } from "./Requests";

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";

const STATUSES: Record<LedgerStatus, { tone: Tone }> = {
  active: { tone: "ok" },
  pending: { tone: "info" },
  removing: { tone: "warn" },
  decommissioned: { tone: "neutral" },
  disabled: { tone: "danger" },
};

type LedgerView = "subscriptions" | "dns" | "firewall" | "exemptions" | "access";

const VIEWS: { key: LedgerView; to: string }[] = [
  { key: "subscriptions", to: "/ledger" },
  { key: "dns", to: "/ledger/dns" },
  { key: "firewall", to: "/ledger/firewall" },
  { key: "exemptions", to: "/ledger/exemptions" },
  { key: "access", to: "/ledger/access" },
];

const TEXT = defineText(
  {
    placements: {
      corp: "社内向け",
      online: "インターネット向け",
      sandbox: "試すための場所",
    },
    statuses: {
      active: "使用中",
      pending: "作成待ち",
      removing: "取り消し中",
      decommissioned: "廃止",
      disabled: "無効",
    },
    kinds: {
      "landing-zone": "払い出し",
      platform: "基盤用",
      other: "定義なし",
    },
    roles: {
      owner: "所有者",
      contributor: "共同作成者",
      reader: "閲覧者",
    },
    terms: { P1Y: "1 年", P3Y: "3 年", P5Y: "5 年" },
    views: {
      subscriptions: "サブスクリプション",
      dns: "DNS ゾーン",
      firewall: "ファイアウォール",
      exemptions: "適用除外",
      access: "権限",
    },
    /** 台帳の種類ごとの、上の説明。 */
    intros: {
      subscriptions: {
        admin:
          "基盤にあるサブスクリプションの一覧です。払い出しの定義と、Azure の状態を並べています。定義はあるのに、まだ Azure にないもの（作成待ち）も出します。",
        person:
          "あなたが Azure のロールを持つサブスクリプションの一覧です。払い出しの定義と、Azure の状態を並べています。",
      },
      dns: {
        admin:
          "基盤にある Private DNS ゾーンの一覧です。基盤の共有のゾーン、申請で作ったゾーン、サービスがスポークに作ったゾーンを並べています。",
        person:
          "基盤の共有の Private DNS ゾーンと、あなたが使う払い出しのゾーン（申請で作ったもの、サービスが作ったもの）の一覧です。",
      },
      firewall: {
        admin:
          "Azure Firewall のルールの一覧です。どのスポークにも効く共通ルールと、払い出しごとに申請で足したルールを並べています。ファイアウォールのポリシーに入ったかも確かめています。",
        person:
          "どのスポークにも効く共通ルールと、あなたが使う払い出しのルールの一覧です。通したい通信が足りなければ、ここから申請できます。",
      },
      exemptions: {
        admin:
          "ポリシーの適用除外の一覧です。払い出しごとに申請で作ったものと、基盤全体のもの（MCSB）を並べています。期限と、Azure にあるかも確かめています。",
        person:
          "あなたが使う払い出しの、ポリシーの適用除外と、どの払い出しにも掛かる基盤全体の適用除外の一覧です。",
      },
      access: {
        admin:
          "Azure のロールの割り当ての一覧です。払い出しのサブスクリプションと、基盤の管理グループとサブスクリプションのものを、だれが付けたものかで分けています。",
        person:
          "あなたが Azure のロールを持つサブスクリプションで、だれがどのロールを持っているかの一覧です。",
      },
    },
    title: "台帳",
    source:
      "ここに書いてあることは、払い出しの定義（GitHub）と Azure から読んでいます。変えるときは、申請してください。",
    viewsLabel: "台帳の種類",
    loading: "台帳を読み込んでいます",
    none: "見られるサブスクリプションがありません",
    noneNote: "サブスクリプションの Azure のロールを持つと、ここに出ます。",
    heading: "サブスクリプション",
    noMatch: "当てはまるサブスクリプションがありません",
    counts: "状態ごとの数",
    search: "台帳の中を探す",
    searchPlaceholder: "名前、ID、責任者、チームで探す",
    kind: "区分",
    placement: "払い出し先",
    status: "状態",
    caption: "サブスクリプションの台帳",
    subscription: "サブスクリプション",
    owner: "責任者",
    money: "予算と今月の費用",
    misplacedBadge: "置き場所が違う",
    budget: (value: string) => `予算 ${value}`,
    thisMonth: (value: string) => `今月 ${value}`,
    costPending: "費用を集計中",
    change: "変える",
    add: "足す",
    buy: "買う",
    changeLabel: (what: string, action: string) => `${what}を${action}`,
    /** 変える申請へのリンクの、読み上げる名前に入れる項目の名前。 */
    targets: {
      displayName: "表示名",
      owner: "責任者",
      budget: "予算",
      access: "使う人",
      network: "VNet",
      defender: "Defender のプラン",
      exemption: "適用除外",
      dns: "Private DNS ゾーン",
      firewall: "ファイアウォールのルール",
      purchase: "予約",
    },
    subscriptionId: "サブスクリプション ID",
    noId: "まだありません（作られると付きます）",
    azureName: "Azure での名前",
    managementGroup: "管理グループ",
    nothing: "なし",
    displayName: "表示名",
    monthlyBudget: "月の予算",
    workload: "種類",
    users: "使う人",
    team: (name: string) => `チーム ${name}`,
    application: (name: string) => `アプリ ${name}`,
    paren: (value: string) => `（${value}）`,
    network: (region: string, size: number, subnets: number) =>
      `${region}、/${size}、サブネット ${subnets} 個`,
    separator: "、",
    defenderPlans: "Defender のプラン",
    exemptions: "適用除外",
    until: (date: string) => `${date} まで`,
    noExpiry: "期限なし",
    privateDnsZones: "Private DNS ゾーン",
    firewallRules: "ファイアウォールのルール",
    commonRulesOnly: "なし（共通ルールだけ）",
    ledger: "台帳",
    purchases: "予約",
    requests: "承認された申請",
    closed: "いまは、申請を受け付けていません。",
    askOwner: "変えるときは、所有者か共同作成者に、申請を頼みます。",
    subscriptionPage: "サブスクリプションの画面",
    otherRequests: "ほかの申請",
    openInAzure: "Azure ポータルで開く",
    misplacedDecommissioned:
      "廃止用の管理グループと違います。払い出しのパイプラインが動くと、移ります。",
    misplacedPlacement: (placement: string) =>
      `定義の払い出し先（${placement}）と違います。払い出しのパイプラインが動くと、移ります。`,
    platformDefault: "全体の既定",
    yes: "はい",
    csv: [
      "表示名",
      "払い出しの名前",
      "サブスクリプション ID",
      "Azure での名前",
      "区分",
      "払い出し先",
      "管理グループ",
      "状態",
      "置き場所が違う",
      "責任者",
      "種類",
      "月の予算",
      "今月の費用",
      "月末の見込み",
      "通貨",
      "使う人",
      "VNet",
      "Defender のプラン",
      "適用除外",
      "予約",
      "Private DNS ゾーン",
      "承認された申請",
    ],
  },
  {
    placements: {
      corp: "Internal",
      online: "Internet-facing",
      sandbox: "Sandbox",
    },
    statuses: {
      active: "In use",
      pending: "To be created",
      removing: "Cancelling",
      decommissioned: "Decommissioned",
      disabled: "Disabled",
    },
    kinds: {
      "landing-zone": "Landing zone",
      platform: "Platform",
      other: "No definition",
    },
    roles: {
      owner: "Owner",
      contributor: "Contributor",
      reader: "Reader",
    },
    terms: { P1Y: "1 year", P3Y: "3 years", P5Y: "5 years" },
    views: {
      subscriptions: "Subscriptions",
      dns: "DNS zones",
      firewall: "Firewall",
      exemptions: "Exemptions",
      access: "Access",
    },
    intros: {
      subscriptions: {
        admin:
          "All subscriptions in the platform, with the landing zone definition next to the state in Azure. Subscriptions that are defined but not in Azure yet (to be created) are listed too.",
        person:
          "Subscriptions where you have an Azure role, with the landing zone definition next to the state in Azure.",
      },
      dns: {
        admin:
          "All Private DNS zones in the platform: the shared zones of the platform, zones created by request, and zones that services created in spokes.",
        person:
          "The shared Private DNS zones of the platform, and the zones of the landing zones you use (created by request or by services).",
      },
      firewall: {
        admin:
          "All Azure Firewall rules: the common rules that apply to every spoke, and the rules added by request for each landing zone. Whether each rule is in the firewall policy is checked too.",
        person:
          "The common rules that apply to every spoke, and the rules of the landing zones you use. If traffic you need is not allowed, you can request it from here.",
      },
      exemptions: {
        admin:
          "All policy exemptions: those created by request for each landing zone, and the platform-wide ones (MCSB). Expiry dates, and whether each one exists in Azure, are checked too.",
        person:
          "Policy exemptions of the landing zones you use, and the platform-wide exemptions that apply to every landing zone.",
      },
      access: {
        admin:
          "All Azure role assignments on landing zone subscriptions and on the management groups and subscriptions of the platform, grouped by who assigned them.",
        person: "Who has which role in the subscriptions where you have an Azure role.",
      },
    },
    title: "Ledger",
    source:
      "This is read from the landing zone definitions (GitHub) and from Azure. To change something, send a request.",
    viewsLabel: "Ledgers",
    loading: "Loading the ledger",
    none: "No subscriptions to show",
    noneNote: "Subscriptions appear here when you have an Azure role on them.",
    heading: "Subscriptions",
    noMatch: "No matching subscriptions",
    counts: "Count by state",
    search: "Search the ledger",
    searchPlaceholder: "Search by name, ID, owner or team",
    kind: "Category",
    placement: "Placement",
    status: "State",
    caption: "Subscription ledger",
    subscription: "Subscription",
    owner: "Owner",
    money: "Budget and cost this month",
    misplacedBadge: "Misplaced",
    budget: (value: string) => `Budget ${value}`,
    thisMonth: (value: string) => `This month ${value}`,
    costPending: "Totaling costs",
    change: "Change",
    add: "Add",
    buy: "Buy",
    changeLabel: (what: string, action: string) => `${action} ${what}`,
    targets: {
      displayName: "the display name",
      owner: "the owner",
      budget: "the budget",
      access: "the users",
      network: "the VNet",
      defender: "the Defender plans",
      exemption: "exemptions",
      dns: "a Private DNS zone",
      firewall: "the firewall rules",
      purchase: "a reservation",
    },
    subscriptionId: "Subscription ID",
    noId: "None yet (assigned when it is created)",
    azureName: "Name in Azure",
    managementGroup: "Management group",
    nothing: "None",
    displayName: "Display name",
    monthlyBudget: "Monthly budget",
    workload: "Workload",
    users: "Users",
    team: (name: string) => `Team ${name}`,
    application: (name: string) => `App ${name}`,
    paren: (value: string) => ` (${value})`,
    network: (region: string, size: number, subnets: number) =>
      `${region}, /${size}, ${subnets} ${subnets === 1 ? "subnet" : "subnets"}`,
    separator: ", ",
    defenderPlans: "Defender plans",
    exemptions: "Exemptions",
    until: (date: string) => `until ${date}`,
    noExpiry: "no expiry",
    privateDnsZones: "Private DNS zones",
    firewallRules: "Firewall rules",
    commonRulesOnly: "None (common rules only)",
    ledger: "Ledger",
    purchases: "Reservations",
    requests: "Approved requests",
    closed: "Requests are not accepted right now.",
    askOwner: "To change something, ask an Owner or a Contributor to send a request.",
    subscriptionPage: "Subscription page",
    otherRequests: "Other requests",
    openInAzure: "Open in the Azure portal",
    misplacedDecommissioned:
      "It is not in the management group for decommissioned subscriptions. It moves there when the vending pipeline runs.",
    misplacedPlacement: (placement: string) =>
      `It is not in the placement of its definition (${placement}). It moves there when the vending pipeline runs.`,
    platformDefault: "Platform default",
    yes: "Yes",
    csv: [
      "Display name",
      "Landing zone name",
      "Subscription ID",
      "Name in Azure",
      "Category",
      "Placement",
      "Management group",
      "State",
      "Misplaced",
      "Owner",
      "Workload",
      "Monthly budget",
      "Cost this month",
      "Forecast for the month",
      "Currency",
      "Users",
      "VNet",
      "Defender plans",
      "Exemptions",
      "Reservations",
      "Private DNS zones",
      "Approved requests",
    ],
  },
);

type Texts = (typeof TEXT)["ja"];

/** 表にない値（設定に足した払い出し先など）は、そのまま出す。 */
function nameIn(names: Record<string, string>, key: string) {
  return names[key] ?? key;
}

export function LedgerPage({
  session,
  view = "subscriptions",
}: {
  session: Session;
  view?: LedgerView;
}) {
  const text = useText(TEXT);
  const admin = session.user.admin;
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{admin ? text.intros[view].admin : text.intros[view].person}</p>
          <p className="entry__note">{text.source}</p>
        </div>
      </header>
      <nav className="tabs" aria-label={text.viewsLabel}>
        {VIEWS.map((item) => (
          <Link key={item.key} to={item.to} aria-current={item.key === view ? "page" : undefined}>
            {text.views[item.key]}
          </Link>
        ))}
      </nav>
      {view === "dns" ? (
        <DnsLedger session={session} />
      ) : view === "firewall" ? (
        <FirewallLedger session={session} />
      ) : view === "exemptions" ? (
        <ExemptionLedger session={session} />
      ) : view === "access" ? (
        <AccessLedger session={session} />
      ) : (
        <Subscriptions session={session} />
      )}
    </>
  );
}

/** サブスクリプションの台帳。 */
function Subscriptions({ session }: { session: Session }) {
  const text = useText(TEXT);
  const ledger = useLedger();
  const insights = useInsights();
  return (
    <>
      {ledger.isPending ? (
        <Loading label={text.loading} />
      ) : ledger.isLoadingError ? (
        <ErrorState error={ledger.error} onRetry={() => ledger.refetch()} />
      ) : ledger.data.length === 0 ? (
        <Empty title={text.none}>
          <p>{text.noneNote}</p>
        </Empty>
      ) : (
        <section className="entry" aria-labelledby="ledger-title">
          <h2 className="entry__title" id="ledger-title">
            {text.heading}
          </h2>
          <LedgerList
            name="ledger"
            text={text}
            rows={ledger.data}
            counts={(Object.keys(STATUSES) as LedgerStatus[])
              .map((status) => ({
                label: text.statuses[status],
                value: ledger.data.filter((row) => row.status === status).length,
              }))
              .filter((item) => item.value > 0)}
            choices={[
              {
                key: "kind",
                label: text.kind,
                of: (row) => row.kind,
                options: optionsOf(
                  ledger.data.map((row) => row.kind),
                  text.kinds,
                ),
              },
              {
                key: "placement",
                label: text.placement,
                of: (row) => row.placement,
                options: optionsOf(
                  ledger.data.map((row) => row.placement).filter(Boolean),
                  (placement) => nameIn(text.placements, placement),
                ),
              },
              {
                key: "status",
                label: text.status,
                of: (row) => row.status,
                options: optionsOf(
                  ledger.data.map((row) => row.status),
                  text.statuses,
                ),
              },
            ]}
            words={(row) => [
              row.display_name,
              row.landing_zone,
              row.id,
              row.name,
              row.owner,
              ...row.access.map((item) => item.team ?? item.application ?? item.principal_id),
              ...row.vnets.flatMap((vnet) => [vnet.name, ...vnet.prefixes]),
              ...row.private_dns_zones,
            ]}
            first={{
              title: text.subscription,
              name: (row) => row.display_name,
              note: (row) => <span className="ledger__sub mono">{row.landing_zone || row.id}</span>,
            }}
            columns={[
              {
                title: text.placement,
                cell: (row) => (
                  <>
                    {row.placement ? nameIn(text.placements, row.placement) : text.kinds[row.kind]}
                    {row.misplaced && (
                      <>
                        {" "}
                        <Badge tone="warn">{text.misplacedBadge}</Badge>
                      </>
                    )}
                  </>
                ),
              },
              {
                title: text.status,
                cell: (row) => (
                  <Badge tone={STATUSES[row.status].tone}>{text.statuses[row.status]}</Badge>
                ),
              },
              { title: text.owner, cell: (row) => row.owner },
              {
                title: text.money,
                cell: (row) => <Money row={row} insight={insights.data?.[row.id]} />,
              },
            ]}
            keyOf={keyOf}
            details={(row) => (
              <Details row={row} insight={insights.data?.[row.id]} session={session} />
            )}
            save={(rows) => save(rows, insights.data ?? {})}
          />
        </section>
      )}
    </>
  );
}

/** 予算は、請求の通貨で書く。通貨は、費用が読めたときに分かる。 */
function budgetName(budget: number, insight: Insight | undefined) {
  const cost = insight?.cost;
  return cost?.state === "ready" ? money(budget, cost.currency) : count(budget);
}

/** 予算と、今月のここまでの費用。費用は、読めたものだけ。 */
function Money({ row, insight }: { row: LedgerRow; insight: Insight | undefined }) {
  const text = useText(TEXT);
  const cost = insight?.cost;
  const ready = cost?.state === "ready" ? cost : null;
  const budget = row.budget === null ? "" : budgetName(row.budget, insight);
  return (
    <>
      {budget && <span className="ledger__line">{text.budget(budget)}</span>}
      {ready && (
        <span className="ledger__line">
          {text.thisMonth(money(ready.total, ready.currency))}
          {row.budget ? text.paren(percent(ready.total / row.budget)) : ""}
        </span>
      )}
      {cost?.state === "pending" && <span className="ledger__line muted">{text.costPending}</span>}
    </>
  );
}

function Details({
  row,
  insight,
  session,
}: {
  row: LedgerRow;
  insight: Insight | undefined;
  session: Session;
}) {
  const text = useText(TEXT);
  const exists = row.id !== "" && row.status !== "pending";
  const requestable =
    closedReason(session.platform) === "" && row.landing_zone !== "" && row.can_request;
  // 項目ごとに、それを変える申請へ進む。台帳を直接は書き換えない。
  const change = (kind: string, what: string, label = text.change) =>
    requestable ? (
      <>
        {" "}
        <Link
          className="ledger__change"
          to={`/requests/new/${kind}?landing_zone=${encodeURIComponent(row.landing_zone)}`}
          aria-label={text.changeLabel(what, label)}
        >
          {label}
        </Link>
      </>
    ) : null;
  return (
    <>
      <dl className="kv">
        <dt>{text.kind}</dt>
        <dd>{text.kinds[row.kind]}</dd>
        <dt>{text.subscriptionId}</dt>
        <dd className="mono">{row.id || text.noId}</dd>
        {row.name && (
          <>
            <dt>{text.azureName}</dt>
            <dd>{row.name}</dd>
          </>
        )}
        {exists && (
          <>
            <dt>{text.managementGroup}</dt>
            <dd>
              {row.management_group || text.nothing}
              {row.misplaced && <span className="ledger__line">{misplaced(row)}</span>}
            </dd>
          </>
        )}
        {row.kind === "landing-zone" && (
          <>
            <dt>{text.displayName}</dt>
            <dd>
              {row.display_name}
              {change("details", text.targets.displayName)}
            </dd>
            <dt>{text.owner}</dt>
            <dd>
              {row.owner || text.nothing}
              {change("details", text.targets.owner)}
            </dd>
            <dt>{text.monthlyBudget}</dt>
            <dd>
              {row.budget === null ? text.nothing : budgetName(row.budget, insight)}
              {change("budget", text.targets.budget)}
            </dd>
          </>
        )}
        {row.workload && (
          <>
            <dt>{text.workload}</dt>
            <dd>{row.workload}</dd>
          </>
        )}
        {(row.kind === "landing-zone" || row.access.length > 0) && (
          <>
            <dt>{text.users}</dt>
            <dd>
              {row.access.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {row.access.map((item) => (
                    <li key={`${item.team ?? item.application ?? item.principal_id}-${item.role}`}>
                      {item.team ? (
                        <Link to={`/teams/${item.team}`}>{text.team(item.team)}</Link>
                      ) : item.application ? (
                        <Link to={`/teams/${item.application.split("/")[0]}`}>
                          {text.application(item.application)}
                        </Link>
                      ) : (
                        <span className="mono">{item.principal_id}</span>
                      )}
                      {text.paren(nameIn(text.roles, item.role))}
                    </li>
                  ))}
                </ul>
              )}
              {change("access", text.targets.access)}
            </dd>
          </>
        )}
        {(row.kind === "landing-zone" || row.vnets.length > 0) && (
          <>
            <dt>VNet</dt>
            <dd>
              {row.networks.length === 0 && row.vnets.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {row.networks.map((item) => (
                    <li key={item.region}>{text.network(item.region, item.size, item.subnets)}</li>
                  ))}
                  {row.vnets.map((vnet) => (
                    <li key={vnet.name}>
                      <span className="mono">{vnet.name}</span>{" "}
                      <span className="mono">{vnet.prefixes.join(text.separator)}</span>
                    </li>
                  ))}
                </ul>
              )}
              {change("network", text.targets.network)}
            </dd>
          </>
        )}
        {row.kind === "landing-zone" && (
          <>
            <dt>{text.defenderPlans}</dt>
            <dd>
              {plans(row.defender_plans)}
              {change("defender", text.targets.defender)}
            </dd>
            <dt>{text.exemptions}</dt>
            <dd>
              {row.exemptions.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {row.exemptions.map((item) => (
                    <li key={item.name}>
                      <span className="mono">{item.name}</span>
                      {text.paren(
                        item.expires ? text.until(dateName(item.expires)) : text.noExpiry,
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {change("exemption", text.targets.exemption)}
            </dd>
            <dt>{text.privateDnsZones}</dt>
            <dd>
              {row.private_dns_zones.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {row.private_dns_zones.map((zone) => (
                    <li key={zone} className="mono">
                      {zone}
                    </li>
                  ))}
                </ul>
              )}
              {row.placement !== "sandbox" && change("dns", text.targets.dns, text.add)}
            </dd>
            {row.placement === "corp" && (
              <>
                <dt>{text.firewallRules}</dt>
                <dd>
                  {row.firewall_rules.length === 0 ? (
                    text.commonRulesOnly
                  ) : (
                    <ul className="ledger__list">
                      {row.firewall_rules.map((name) => (
                        <li key={name} className="mono">
                          {name}
                        </li>
                      ))}
                    </ul>
                  )}
                  {change("firewall", text.targets.firewall)}{" "}
                  <Link className="ledger__change" to="/ledger/firewall">
                    {text.ledger}
                  </Link>
                </dd>
              </>
            )}
            <dt>{text.purchases}</dt>
            <dd>
              {row.purchases.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {row.purchases.map((item) => (
                    <li key={item.name}>
                      {item.sku} × {item.quantity}
                      {text.paren(nameIn(text.terms, item.term))}
                    </li>
                  ))}
                </ul>
              )}
              {change("purchase", text.targets.purchase, text.buy)}
            </dd>
            <dt>{text.requests}</dt>
            <dd>
              {row.requests.length === 0 ? (
                text.nothing
              ) : (
                <ul className="ledger__list">
                  {[...row.requests].reverse().map((item) => (
                    <li key={item.id}>
                      {dateName(item.at)} {item.title}{" "}
                      {item.mine ? (
                        <Link to={`/requests/${item.id}`}>#{item.id}</Link>
                      ) : (
                        <span className="mono">#{item.id}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </dd>
          </>
        )}
      </dl>
      {row.kind === "landing-zone" && !requestable && row.status !== "pending" && (
        <p className="muted">{row.can_request ? text.closed : text.askOwner}</p>
      )}
      <p className="entry__foot">
        {exists && <Link to={`/subscriptions/${row.id}`}>{text.subscriptionPage}</Link>}
        {requestable && (
          <Link to={`/requests/new?landing_zone=${encodeURIComponent(row.landing_zone)}`}>
            {text.otherRequests}
          </Link>
        )}
        {exists && (
          <a
            href={`https://portal.azure.com/#@/resource/subscriptions/${row.id}/overview`}
            target="_blank"
            rel="noreferrer"
          >
            {text.openInAzure}
            <ArrowUpRight size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />
          </a>
        )}
      </p>
    </>
  );
}

/** 使う人の相手。チーム、チームのアプリ、オブジェクト ID。 */
function accessName(item: LedgerRow["access"][number], text: Texts) {
  if (item.team) return text.team(item.team);
  if (item.application) return text.application(item.application);
  return item.principal_id ?? "";
}

/** 置き場所の違いの説明。廃止したものは、廃止用の管理グループに移る。 */
function misplaced(row: LedgerRow) {
  const text = textOf(TEXT);
  return row.status === "decommissioned"
    ? text.misplacedDecommissioned
    : text.misplacedPlacement(nameIn(text.placements, row.placement));
}

function plans(found: string[] | null) {
  const text = textOf(TEXT);
  if (found === null) return text.platformDefault;
  return found.length === 0 ? text.nothing : found.join(text.separator);
}

function keyOf(row: LedgerRow) {
  return row.landing_zone || row.id;
}

/** 表示している行を、CSV で保存する。表計算ソフトが日本語を読めるよう、先頭に BOM を付ける。 */
function save(rows: LedgerRow[], insights: Record<string, Insight>) {
  const text = textOf(TEXT);
  const head = text.csv;
  const body = rows.map((row) => {
    const cost = insights[row.id]?.cost;
    const ready = cost?.state === "ready" ? cost : null;
    return [
      row.display_name,
      row.landing_zone,
      row.id,
      row.name,
      text.kinds[row.kind],
      nameIn(text.placements, row.placement),
      row.management_group,
      text.statuses[row.status],
      row.misplaced ? text.yes : "",
      row.owner,
      row.workload,
      row.budget ?? "",
      ready?.total ?? "",
      ready?.forecast ?? "",
      ready?.currency ?? "",
      row.access
        .map((item) => `${accessName(item, text)}${text.paren(nameIn(text.roles, item.role))}`)
        .join(" / "),
      row.vnets.map((vnet) => `${vnet.name} ${vnet.prefixes.join(" ")}`).join(" / "),
      row.kind === "landing-zone" ? plans(row.defender_plans) : "",
      row.exemptions
        .map((item) => `${item.name}${text.paren(item.expires || text.noExpiry)}`)
        .join(" / "),
      row.purchases
        .map((item) => `${item.sku} × ${item.quantity}${text.paren(item.term)}`)
        .join(" / "),
      row.private_dns_zones.join(" / "),
      row.requests.map((item) => `#${item.id} ${item.title}`).join(" / "),
    ];
  });
  saveCsv("subscriptions", [head, ...body]);
}
