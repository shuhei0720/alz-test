// 台帳: ファイアウォールのルールの一覧（FR-PRT-34）。基盤の共通ルールと、払い出しごとのルール（穴あけ）を並べる。
// 共通ルールを変えられるのは基盤管理者だけ。利用者は、自分の払い出しのルールを、ここから申請に進んで変える。
import { ChevronDown, ChevronRight, Download, Search } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router";
import {
  type FirewallRule,
  type FirewallLedger as Ledger,
  type Session,
  useFirewallLedger,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, saveCsv } from "../format";
import { defineText, textOf, useText } from "../i18n";
import { closedReason } from "./Requests";

/** 区分の並び。 */
const SCOPES: FirewallRule["scope"][] = ["common", "landing_zone"];

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";

const STATUSES: Record<FirewallRule["status"], { tone: Tone }> = {
  active: { tone: "ok" },
  pending: { tone: "info" },
  inactive: { tone: "neutral" },
  removing: { tone: "warn" },
};

const TEXT = defineText(
  {
    scopes: {
      common: "共通ルール",
      landing_zone: "払い出しのルール",
    },
    statuses: {
      active: "効いている",
      pending: "反映待ち",
      inactive: "効いていない",
      removing: "削除待ち",
    },
    loading: "台帳を読み込んでいます",
    heading: "ファイアウォールのルール",
    aboutFirewall:
      "corp のスポークから外への通信は、ハブの Azure Firewall を通ります。ルールに書いた通信だけを通し、ほかは通しません。",
    aboutCommon:
      "共通ルール: どのスポークからも通す通信です（Windows Update や時刻の同期など）。変えられるのは、基盤管理者だけです。",
    aboutLandingZone:
      "払い出しのルール: 払い出しごとに、申請で足す通信（穴あけ）です。送信元は、その払い出しの VNet です。外から VNet への通信（inbound）も書けます。",
    noFirewall: "この基盤には、いま Azure Firewall がありません",
    noFirewallNote:
      "free の構成です。ルールは定義に残り、基盤管理者が Azure Firewall を置く構成（production）にすると効きます。それまで、corp のスポークは、インターネットへの出口を持ちません。",
    requestFor: (name: string) => `${name} のルールを申請する`,
    changeCommon: "共通ルールを変える",
    none: "見られるルールがありません",
    noneNote: "共通ルールは、基盤の設定（config/settings.yaml）に書きます。",
    shown: (shown: number, all: number) =>
      `${count(shown)} 件を表示しています（全部で ${count(all)} 件）。`,
    save: "CSV で保存",
    noMatch: "当てはまるルールがありません",
    noMatchNote: "絞り込みを変えてください。",
    usage: (limit: number) =>
      `払い出しのルールのまとまり（リージョンごとに ${count(limit)} 件まで）:`,
    used: (region: string, used: number) => `${region} ${count(used)} 件`,
    separator: "、",
    counts: "区分ごとの数",
    all: "全部",
    number: (value: number) => `${count(value)} 件`,
    search: "ルールを探す",
    searchPlaceholder: "ルールの名前、目的、宛先で探す",
    scope: "区分",
    everything: "すべて",
    landingZone: "払い出し",
    status: "状態",
    caption: "ファイアウォールのルールの台帳",
    rule: "ルール",
    direction: "向き",
    destination: "宛先",
    common: "共通",
    inbound: "外から",
    outbound: "外へ",
    more: (value: number) => `（ほか ${count(value)} 件）`,
    purpose: "目的",
    open: "（",
    close: "）",
    type: "種類",
    application: "application（宛先を名前で決め、HTTP と HTTPS を通す）",
    network: "network（宛先をアドレス、サービスタグ、名前で決める）",
    source: "送信元",
    ports: "プロトコルとポート",
    regions: "リージョン",
    pendingNote:
      "定義にはあり、ファイアウォールのポリシーにまだ入っていません。パイプラインが動くと入ります。",
    removingNote:
      "払い出しを取り消しました。次に払い出しのパイプラインが動くと、ルールも消えます。",
    changeLandingZone: "この払い出しのルールを変える",
    fromOutside: "外から VNet へ",
    toOutside: "VNet から外へ",
    allSpokes: (networks: string) => `すべてのスポーク（${networks}）`,
    thisVnetOf: (networks: string) => `この払い出しの VNet（${networks}）`,
    thisVnet: "この払い出しの VNet",
    tag: (tag: string) => `${tag}（タグ）`,
    csv: [
      "ルール",
      "目的",
      "区分",
      "払い出し",
      "種類",
      "向き",
      "送信元",
      "宛先",
      "プロトコルとポート",
      "リージョン",
      "状態",
    ],
  },
  {
    scopes: {
      common: "Common rules",
      landing_zone: "Landing zone rules",
    },
    statuses: {
      active: "In effect",
      pending: "To be applied",
      inactive: "Not in effect",
      removing: "To be removed",
    },
    loading: "Loading the ledger",
    heading: "Firewall rules",
    aboutFirewall:
      "Outbound traffic from corp spokes goes through the Azure Firewall in the hub. Only the traffic written in the rules is allowed, and everything else is blocked.",
    aboutCommon:
      "Common rules: traffic allowed from every spoke (Windows Update, time sync and so on). Only platform administrators can change them.",
    aboutLandingZone:
      "Landing zone rules: traffic added by request for each landing zone. The source is the VNet of that landing zone. Traffic from outside to the VNet (inbound) can be written too.",
    noFirewall: "This platform has no Azure Firewall right now",
    noFirewallNote:
      "This is the free profile. The rules stay in the definitions and take effect when a platform administrator switches to a profile with Azure Firewall (production). Until then, corp spokes have no way out to the internet.",
    requestFor: (name: string) => `Request rules for ${name}`,
    changeCommon: "Change the common rules",
    none: "No rules to show",
    noneNote: "Common rules are written in the platform settings (config/settings.yaml).",
    shown: (shown: number, all: number) => `Showing ${count(shown)} of ${count(all)}.`,
    save: "Save as CSV",
    noMatch: "No matching rules",
    noMatchNote: "Change the filters.",
    usage: (limit: number) =>
      `Rule collections for landing zones (up to ${count(limit)} per region):`,
    used: (region: string, used: number) => `${region} ${count(used)}`,
    separator: ", ",
    counts: "Count by category",
    all: "All",
    number: (value: number) => count(value),
    search: "Search rules",
    searchPlaceholder: "Search by rule name, purpose or destination",
    scope: "Category",
    everything: "All",
    landingZone: "Landing zone",
    status: "State",
    caption: "Firewall rule ledger",
    rule: "Rule",
    direction: "Direction",
    destination: "Destination",
    common: "Common",
    inbound: "Inbound",
    outbound: "Outbound",
    more: (value: number) => ` (and ${count(value)} more)`,
    purpose: "Purpose",
    open: " (",
    close: ")",
    type: "Type",
    application: "application (destinations by name; allows HTTP and HTTPS)",
    network: "network (destinations by address, service tag or name)",
    source: "Source",
    ports: "Protocols and ports",
    regions: "Regions",
    pendingNote:
      "It is in the definition but not in the firewall policy yet. It is added when the pipeline runs.",
    removingNote:
      "The landing zone was cancelled. Its rules are removed the next time the vending pipeline runs.",
    changeLandingZone: "Change the rules of this landing zone",
    fromOutside: "From outside to the VNet",
    toOutside: "From the VNet to outside",
    allSpokes: (networks: string) => `All spokes (${networks})`,
    thisVnetOf: (networks: string) => `The VNet of this landing zone (${networks})`,
    thisVnet: "The VNet of this landing zone",
    tag: (tag: string) => `${tag} (tag)`,
    csv: [
      "Rule",
      "Purpose",
      "Category",
      "Landing zone",
      "Type",
      "Direction",
      "Source",
      "Destination",
      "Protocols and ports",
      "Regions",
      "State",
    ],
  },
);

const DEFAULT_PORTS: Record<string, string> = { Https: "443", Http: "80" };

type Filter = { text: string; scope: string; landingZone: string; status: string };

export function FirewallLedger({ session }: { session: Session }) {
  const text = useText(TEXT);
  const ledger = useFirewallLedger();
  const [filter, setFilter] = useState<Filter>({
    text: "",
    scope: "",
    landingZone: "",
    status: "",
  });
  const rules = ledger.data?.rules;
  const rows = useMemo(() => (rules ?? []).filter(matches(filter)), [rules, filter]);
  const open = closedReason(session.platform) === "";
  const settingsOpen = closedReason(session.platform, true) === "";

  if (ledger.isPending) return <Loading label={text.loading} />;
  if (ledger.isLoadingError)
    return <ErrorState error={ledger.error} onRetry={() => ledger.refetch()} />;
  const data = ledger.data;
  const requestable = data.landing_zones.filter((item) => item.can_request);
  return (
    <section className="entry" aria-labelledby="firewall-title">
      <h2 className="entry__title" id="firewall-title">
        {text.heading}
      </h2>
      <div className="entry__body">
        <ul className="ledger__list">
          <li>{text.aboutFirewall}</li>
          <li>{text.aboutCommon}</li>
          <li>{text.aboutLandingZone}</li>
        </ul>
        {!data.firewall && (
          <Callout title={text.noFirewall}>
            <p>{text.noFirewallNote}</p>
          </Callout>
        )}
        {session.user.admin && <Usage ledger={data} />}
        {((open && requestable.length > 0) || (settingsOpen && session.user.admin)) && (
          <p className="ledger__actions">
            {open &&
              requestable.map((item) => (
                <Link
                  key={item.landing_zone}
                  className="button"
                  to={`/requests/new/firewall?landing_zone=${encodeURIComponent(item.landing_zone)}`}
                >
                  {text.requestFor(item.display_name)}
                </Link>
              ))}
            {settingsOpen && session.user.admin && (
              <Link className="button button--ghost" to="/requests/new/firewall_common">
                {text.changeCommon}
              </Link>
            )}
          </p>
        )}
      </div>
      {(rules ?? []).length === 0 ? (
        <Empty title={text.none}>
          <p>{text.noneNote}</p>
        </Empty>
      ) : (
        <>
          <Counts rules={rules ?? []} />
          <Filters rules={rules ?? []} filter={filter} change={setFilter} />
          <div className="ledger__tools">
            <p className="entry__note" aria-live="polite">
              {text.shown(rows.length, (rules ?? []).length)}
            </p>
            <button
              type="button"
              className="button button--ghost"
              disabled={rows.length === 0}
              onClick={() => save(rows)}
            >
              <Download size={15} aria-hidden="true" /> {text.save}
            </button>
          </div>
          {rows.length === 0 ? (
            <Empty title={text.noMatch}>
              <p>{text.noMatchNote}</p>
            </Empty>
          ) : (
            <Table rows={rows} open={open} settingsOpen={settingsOpen} />
          )}
        </>
      )}
    </section>
  );
}

/** ポリシー 1 つに置ける、払い出しのルールのまとまりの数と、使っている数（基盤管理者だけ）。 */
function Usage({ ledger }: { ledger: Ledger }) {
  const text = useText(TEXT);
  const regions = Object.entries(ledger.used);
  if (regions.length === 0) return null;
  return (
    <p className="entry__note">
      {text.usage(ledger.limit)}{" "}
      {regions.map(([region, used]) => text.used(region, used)).join(text.separator)}
    </p>
  );
}

function Counts({ rules }: { rules: FirewallRule[] }) {
  const text = useText(TEXT);
  const shown = SCOPES.map((scope) => ({
    scope,
    number: rules.filter((rule) => rule.scope === scope).length,
  }));
  return (
    <ul className="tiles" aria-label={text.counts}>
      <li>
        <Tile label={text.all} value={text.number(rules.length)} />
      </li>
      {shown.map(({ scope, number }) => (
        <li key={scope}>
          <Tile label={text.scopes[scope]} value={text.number(number)} />
        </li>
      ))}
    </ul>
  );
}

function Filters({
  rules,
  filter,
  change,
}: {
  rules: FirewallRule[];
  filter: Filter;
  change: (next: Filter) => void;
}) {
  const text = useText(TEXT);
  const owners = [
    ...new Map(
      rules
        .filter((rule) => rule.landing_zone)
        .map((rule) => [rule.landing_zone, rule.display_name] as const),
    ),
  ];
  const statuses = [...new Set(rules.map((rule) => rule.status))];
  return (
    <div className="ledger__filters">
      <label className="field ledger__search">
        <Search className="field__icon" size={15} aria-hidden="true" />
        <span className="visually-hidden">{text.search}</span>
        <input
          type="search"
          placeholder={text.searchPlaceholder}
          value={filter.text}
          onChange={(event) => change({ ...filter, text: event.target.value })}
        />
      </label>
      <label className="ledger__choice">
        {text.scope}
        <select
          value={filter.scope}
          onChange={(event) => change({ ...filter, scope: event.target.value })}
        >
          <option value="">{text.everything}</option>
          {SCOPES.map((scope) => (
            <option key={scope} value={scope}>
              {text.scopes[scope]}
            </option>
          ))}
        </select>
      </label>
      {owners.length > 1 && (
        <label className="ledger__choice">
          {text.landingZone}
          <select
            value={filter.landingZone}
            onChange={(event) => change({ ...filter, landingZone: event.target.value })}
          >
            <option value="">{text.everything}</option>
            {owners.map(([name, display]) => (
              <option key={name} value={name}>
                {display}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="ledger__choice">
        {text.status}
        <select
          value={filter.status}
          onChange={(event) => change({ ...filter, status: event.target.value })}
        >
          <option value="">{text.everything}</option>
          {statuses.map((status) => (
            <option key={status} value={status}>
              {text.statuses[status]}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

function Table({
  rows,
  open,
  settingsOpen,
}: {
  rows: FirewallRule[];
  open: boolean;
  settingsOpen: boolean;
}) {
  const text = useText(TEXT);
  const [expanded, setExpanded] = useState<string[]>([]);
  const toggle = (key: string) =>
    setExpanded(
      expanded.includes(key) ? expanded.filter((item) => item !== key) : [...expanded, key],
    );
  return (
    <table className="plain stack ledger">
      <caption className="visually-hidden">{text.caption}</caption>
      <thead>
        <tr>
          <th scope="col">{text.rule}</th>
          <th scope="col">{text.scope}</th>
          <th scope="col">{text.direction}</th>
          <th scope="col">{text.destination}</th>
          <th scope="col">{text.status}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((rule) => {
          const key = keyOf(rule);
          const shown = expanded.includes(key);
          const more = `firewall-more-${key.replaceAll(/[^a-z0-9-]/g, "-")}`;
          return (
            <Fragment key={key}>
              <tr data-open={shown}>
                <th scope="row" className="plain__wrap">
                  <button
                    type="button"
                    className="ledger__toggle"
                    aria-expanded={shown}
                    aria-controls={more}
                    onClick={() => toggle(key)}
                  >
                    {shown ? (
                      <ChevronDown size={15} aria-hidden="true" />
                    ) : (
                      <ChevronRight size={15} aria-hidden="true" />
                    )}
                    <span className="mono">{rule.name}</span>
                  </button>
                  <span className="ledger__line">{rule.description}</span>
                </th>
                <td data-label={text.scope}>
                  {rule.scope === "common" ? text.common : rule.display_name}
                </td>
                <td data-label={text.direction}>
                  {rule.direction === "inbound" ? text.inbound : text.outbound}
                </td>
                <td data-label={text.destination} className="plain__wrap">
                  <Destinations rule={rule} />
                </td>
                <td data-label={text.status}>
                  <Badge tone={STATUSES[rule.status].tone}>{text.statuses[rule.status]}</Badge>
                </td>
              </tr>
              {shown && (
                <tr className="ledger__more" id={more}>
                  <td colSpan={5}>
                    <Details rule={rule} open={rule.scope === "common" ? settingsOpen : open} />
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

/** 宛先の要約。長いときは、はじめの 2 つと、残りの数。 */
function Destinations({ rule }: { rule: FirewallRule }) {
  const text = useText(TEXT);
  const all = destinations(rule);
  return (
    <span className="mono">
      {all.slice(0, 2).join(", ")}
      {all.length > 2 && <span className="muted">{text.more(all.length - 2)}</span>}
    </span>
  );
}

function Details({ rule, open }: { rule: FirewallRule; open: boolean }) {
  const text = useText(TEXT);
  return (
    <>
      <dl className="kv">
        <dt>{text.purpose}</dt>
        <dd>{rule.description}</dd>
        {rule.landing_zone && (
          <>
            <dt>{text.landingZone}</dt>
            <dd>
              {rule.display_name}
              {text.open}
              <span className="mono">{rule.landing_zone}</span>
              {text.close}
            </dd>
          </>
        )}
        <dt>{text.direction}</dt>
        <dd>{direction(rule)}</dd>
        <dt>{text.type}</dt>
        <dd>{rule.type === "application" ? text.application : text.network}</dd>
        <dt>{text.source}</dt>
        <dd className="mono">{sources(rule).join(", ")}</dd>
        <dt>{text.destination}</dt>
        <dd className="mono">{destinations(rule).join(", ")}</dd>
        <dt>{text.ports}</dt>
        <dd className="mono">{ports(rule)}</dd>
        <dt>{text.regions}</dt>
        <dd>{rule.regions.join(text.separator)}</dd>
      </dl>
      {rule.status === "pending" && <p className="muted">{text.pendingNote}</p>}
      {rule.status === "removing" && <p className="muted">{text.removingNote}</p>}
      {open && rule.can_request && (
        <p className="entry__foot">
          {rule.scope === "common" ? (
            <Link to="/requests/new/firewall_common">{text.changeCommon}</Link>
          ) : (
            <Link
              to={`/requests/new/firewall?landing_zone=${encodeURIComponent(rule.landing_zone)}`}
            >
              {text.changeLandingZone}
            </Link>
          )}
        </p>
      )}
    </>
  );
}

function direction(rule: FirewallRule) {
  const text = textOf(TEXT);
  return rule.direction === "inbound" ? text.fromOutside : text.toOutside;
}

/** 送信元。書いていなければ、共通ルールはすべてのスポーク、払い出しのルールはその VNet。 */
function sources(rule: FirewallRule) {
  const text = textOf(TEXT);
  if (rule.sources.length > 0) return rule.sources;
  if (rule.scope === "common") return [text.allSpokes(rule.networks.join(", "))];
  return rule.networks.length > 0 ? [text.thisVnetOf(rule.networks.join(", "))] : [text.thisVnet];
}

/** 宛先。inbound の宛先は、その払い出しの VNet。 */
function destinations(rule: FirewallRule) {
  const text = textOf(TEXT);
  if (rule.direction === "inbound") {
    return rule.networks.length > 0 ? rule.networks : [text.thisVnet];
  }
  return [...rule.fqdns, ...rule.fqdn_tags.map((tag) => text.tag(tag)), ...rule.addresses];
}

function ports(rule: FirewallRule) {
  if (rule.type === "network") {
    return `${rule.protocols.join(", ")} / ${rule.ports.join(", ")}`;
  }
  const protocols = rule.protocols.length > 0 ? rule.protocols : ["Https"];
  return protocols
    .map(
      (protocol) =>
        `${protocol} ${(rule.ports.length > 0 ? rule.ports : [DEFAULT_PORTS[protocol]]).join(", ")}`,
    )
    .join(" / ");
}

function keyOf(rule: FirewallRule) {
  return `${rule.scope}/${rule.landing_zone}/${rule.name}`;
}

function matches(filter: Filter) {
  const words = filter.text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return (rule: FirewallRule) => {
    if (filter.scope && rule.scope !== filter.scope) return false;
    if (filter.landingZone && rule.landing_zone !== filter.landingZone) return false;
    if (filter.status && rule.status !== filter.status) return false;
    const haystack = [
      rule.name,
      rule.description,
      rule.landing_zone,
      rule.display_name,
      ...rule.sources,
      ...destinations(rule),
    ]
      .join(" ")
      .toLowerCase();
    return words.every((word) => haystack.includes(word));
  };
}

/** 表示している行を、CSV で保存する。表計算ソフトが日本語を読めるよう、先頭に BOM を付ける。 */
function save(rows: FirewallRule[]) {
  const text = textOf(TEXT);
  const head = text.csv;
  const body = rows.map((rule) => [
    rule.name,
    rule.description,
    text.scopes[rule.scope],
    rule.landing_zone,
    rule.type,
    direction(rule),
    sources(rule).join(" / "),
    destinations(rule).join(" / "),
    ports(rule),
    rule.regions.join(" / "),
    text.statuses[rule.status],
  ]);
  saveCsv("firewall-rules", [head, ...body]);
}
