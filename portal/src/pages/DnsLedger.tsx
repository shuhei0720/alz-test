// 台帳: Private DNS ゾーンの一覧（FR-PRT-31）。基盤の共有のゾーン、申請で作ったゾーン（カスタム）、
// サービスがスポークに作ったゾーンを並べる。ゾーンを足すときは、申請に進む。レコードは、利用者が Azure で登録する。
import { ArrowUpRight, ChevronDown, ChevronRight, Download, Search } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router";
import { type DnsCategory, type DnsZone, type Session, useDnsLedger } from "../api";
import { Badge } from "../components/Badge";
import { Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, saveCsv } from "../format";
import { defineText, textOf, useText } from "../i18n";
import { closedReason } from "./Requests";

/** 区分の並び（数の札の順）。 */
const CATEGORIES: DnsCategory[] = ["custom", "service", "shared", "other"];

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";

const STATUSES: Record<DnsZone["status"], { tone: Tone }> = {
  active: { tone: "ok" },
  pending: { tone: "info" },
  removing: { tone: "warn" },
};

const TEXT = defineText(
  {
    categories: {
      custom: "申請で作ったもの",
      service: "サービスが作ったもの",
      shared: "基盤の共有",
      other: "その他",
    },
    statuses: {
      active: "使用中",
      pending: "作成待ち",
      removing: "削除待ち",
    },
    loading: "台帳を読み込んでいます",
    heading: "Private DNS ゾーン",
    aboutShared:
      "基盤の共有: Private Endpoint の名前を登録するゾーンです。登録は、基盤のポリシーが自動で行います。",
    aboutCustom: (suffixes: string[]) =>
      `申請で作ったもの: 社内だけで使う名前のゾーンです。基盤が持ち、すべてのハブと、払い出しの VNet にリンクします。所有者と共同作成者は、Azure ポータルか Azure CLI で、レコードを自由に登録できます。${
        suffixes.length > 0
          ? `名前は、${suffixes.join("、")} のどれかの下にします。`
          : "この基盤では、名前の末尾が決まっていないので、作れません。"
      }ほかのゾーンと同じ名前や、重なる名前は申請できません。`,
    aboutService:
      "サービスが作ったもの: AKS や PostgreSQL などが、スポークに自分で作るゾーンです。ハブへのリンクは、基盤のポリシーが自動で作ります。ほかの名前のゾーンは、スポークには作れません。",
    request: "Private DNS ゾーンを申請する",
    none: "見られる Private DNS ゾーンがありません",
    noneNote: "基盤をデプロイすると、共有のゾーンが出ます。",
    shown: (shown: number, all: number) =>
      `${count(shown)} 件を表示しています（全部で ${count(all)} 件）。`,
    save: "CSV で保存",
    noMatch: "当てはまるゾーンがありません",
    noMatchNote: "絞り込みを変えてください。",
    counts: "区分ごとの数",
    all: "全部",
    number: (value: number) => `${count(value)} 件`,
    search: "ゾーンを探す",
    searchPlaceholder: "ゾーンの名前、払い出し、VNet で探す",
    category: "区分",
    everything: "すべて",
    status: "状態",
    caption: "Private DNS ゾーンの台帳",
    zone: "ゾーン",
    landingZone: "払い出し",
    hubLinks: "ハブへのリンク",
    nothing: "なし",
    notApplicable: "対象外",
    linkedWhenCreated: "作られると、リンクします",
    allHubs: "すべてのハブ",
    someHubs: "一部",
    missing: (hubs: string[]) => `足りない: ${hubs.join("、")}`,
    open: "（",
    close: "）",
    subscriptionId: "サブスクリプション ID",
    resourceGroup: "リソースグループ",
    decidedWhenCreated: "作られると決まります",
    records: "レコード",
    recordsWhenCreated: "作られると、登録できます",
    recordCount: (value: number) => `${count(value)} 件（SOA を除く）`,
    links: "リンク",
    hubOf: (region: string) => `（${region} のハブ）`,
    otherLinks: (value: number) => `ほかの払い出しの VNet ${count(value)} 件`,
    removingNote:
      "払い出しの定義から外したゾーンです。次に払い出しのパイプラインが動くと、レコードとともに消えます。",
    openInAzure: "Azure ポータルで開く",
    addZone: "この払い出しにゾーンを足す",
    csv: [
      "ゾーン",
      "区分",
      "払い出し",
      "状態",
      "サブスクリプション ID",
      "レコード",
      "リンク",
      "リンクのないハブ",
    ],
  },
  {
    categories: {
      custom: "Created by request",
      service: "Created by services",
      shared: "Shared by the platform",
      other: "Other",
    },
    statuses: {
      active: "In use",
      pending: "To be created",
      removing: "To be removed",
    },
    loading: "Loading the ledger",
    heading: "Private DNS zones",
    aboutShared:
      "Shared by the platform: zones where the names of private endpoints are registered. The policies of the platform register them automatically.",
    aboutCustom: (suffixes: string[]) =>
      `Created by request: zones for names used only inside the organization. The platform owns them and links them to every hub and to the VNets of the landing zone. Owners and Contributors can add records freely with the Azure portal or the Azure CLI. ${
        suffixes.length > 0
          ? `Names go under one of ${suffixes.join(", ")}.`
          : "This platform has no name suffixes set, so these zones cannot be created."
      } A name that is the same as, or overlaps with, another zone cannot be requested.`,
    aboutService:
      "Created by services: zones that services such as AKS and PostgreSQL create in spokes themselves. The policies of the platform link them to the hubs automatically. Zones with other names cannot be created in spokes.",
    request: "Request a Private DNS zone",
    none: "No Private DNS zones to show",
    noneNote: "The shared zones appear once the platform is deployed.",
    shown: (shown: number, all: number) => `Showing ${count(shown)} of ${count(all)}.`,
    save: "Save as CSV",
    noMatch: "No matching zones",
    noMatchNote: "Change the filters.",
    counts: "Count by category",
    all: "All",
    number: (value: number) => count(value),
    search: "Search zones",
    searchPlaceholder: "Search by zone name, landing zone or VNet",
    category: "Category",
    everything: "All",
    status: "State",
    caption: "Private DNS zone ledger",
    zone: "Zone",
    landingZone: "Landing zone",
    hubLinks: "Links to hubs",
    nothing: "None",
    notApplicable: "Not applicable",
    linkedWhenCreated: "Linked once created",
    allHubs: "All hubs",
    someHubs: "Some",
    missing: (hubs: string[]) => `Missing: ${hubs.join(", ")}`,
    open: " (",
    close: ")",
    subscriptionId: "Subscription ID",
    resourceGroup: "Resource group",
    decidedWhenCreated: "Decided when it is created",
    records: "Records",
    recordsWhenCreated: "Records can be added once it is created",
    recordCount: (value: number) =>
      `${count(value)} ${value === 1 ? "record" : "records"} (not counting SOA)`,
    links: "Links",
    hubOf: (region: string) => ` (${region} hub)`,
    otherLinks: (value: number) =>
      `${count(value)} ${value === 1 ? "VNet" : "VNets"} of other landing zones`,
    removingNote:
      "This zone was removed from the landing zone definition. It is deleted with its records the next time the vending pipeline runs.",
    openInAzure: "Open in the Azure portal",
    addZone: "Add a zone to this landing zone",
    csv: [
      "Zone",
      "Category",
      "Landing zone",
      "State",
      "Subscription ID",
      "Records",
      "Links",
      "Hubs without a link",
    ],
  },
);

type Filter = { text: string; category: string; status: string };

export function DnsLedger({ session }: { session: Session }) {
  const text = useText(TEXT);
  const ledger = useDnsLedger();
  const [filter, setFilter] = useState<Filter>({ text: "", category: "", status: "" });
  const zones = ledger.data?.zones;
  const rows = useMemo(() => (zones ?? []).filter(matches(filter)), [zones, filter]);
  const open = closedReason(session.platform) === "";

  if (ledger.isPending) return <Loading label={text.loading} />;
  if (ledger.isLoadingError)
    return <ErrorState error={ledger.error} onRetry={() => ledger.refetch()} />;
  const { suffixes, regions } = ledger.data;
  return (
    <section className="entry" aria-labelledby="dns-title">
      <h2 className="entry__title" id="dns-title">
        {text.heading}
      </h2>
      <div className="entry__body">
        <ul className="ledger__list">
          <li>{text.aboutShared}</li>
          <li>{text.aboutCustom(suffixes)}</li>
          <li>{text.aboutService}</li>
        </ul>
        {open && suffixes.length > 0 && (
          <p>
            <Link className="button" to="/requests/new/dns">
              {text.request}
            </Link>
          </p>
        )}
      </div>
      {(zones ?? []).length === 0 ? (
        <Empty title={text.none}>
          <p>{text.noneNote}</p>
        </Empty>
      ) : (
        <>
          <Counts zones={zones ?? []} />
          <Filters zones={zones ?? []} filter={filter} change={setFilter} />
          <div className="ledger__tools">
            <p className="entry__note" aria-live="polite">
              {text.shown(rows.length, (zones ?? []).length)}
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
            <Table rows={rows} regions={regions} open={open} />
          )}
        </>
      )}
    </section>
  );
}

/** 区分ごとの数。 */
function Counts({ zones }: { zones: DnsZone[] }) {
  const text = useText(TEXT);
  const shown = CATEGORIES.map((category) => ({
    category,
    number: zones.filter((zone) => zone.category === category).length,
  })).filter((item) => item.number > 0);
  return (
    <ul className="tiles" aria-label={text.counts}>
      <li>
        <Tile label={text.all} value={text.number(zones.length)} />
      </li>
      {shown.map(({ category, number }) => (
        <li key={category}>
          <Tile label={text.categories[category]} value={text.number(number)} />
        </li>
      ))}
    </ul>
  );
}

function Filters({
  zones,
  filter,
  change,
}: {
  zones: DnsZone[];
  filter: Filter;
  change: (next: Filter) => void;
}) {
  const text = useText(TEXT);
  const categories = [...new Set(zones.map((zone) => zone.category))];
  const statuses = [...new Set(zones.map((zone) => zone.status))];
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
        {text.category}
        <select
          value={filter.category}
          onChange={(event) => change({ ...filter, category: event.target.value })}
        >
          <option value="">{text.everything}</option>
          {categories.map((category) => (
            <option key={category} value={category}>
              {text.categories[category]}
            </option>
          ))}
        </select>
      </label>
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

function Table({ rows, regions, open }: { rows: DnsZone[]; regions: string[]; open: boolean }) {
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
          <th scope="col">{text.zone}</th>
          <th scope="col">{text.category}</th>
          <th scope="col">{text.landingZone}</th>
          <th scope="col">{text.status}</th>
          <th scope="col">{text.hubLinks}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((zone) => {
          const key = keyOf(zone);
          const shown = expanded.includes(key);
          const more = `dns-more-${key.replaceAll(/[^a-z0-9-]/g, "-")}`;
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
                    <span className="mono">{zone.name}</span>
                  </button>
                </th>
                <td data-label={text.category}>{text.categories[zone.category]}</td>
                <td data-label={text.landingZone}>
                  {zone.display_name || zone.landing_zone || text.nothing}
                </td>
                <td data-label={text.status}>
                  <Badge tone={STATUSES[zone.status].tone}>{text.statuses[zone.status]}</Badge>
                </td>
                <td data-label={text.hubLinks}>
                  <Hubs zone={zone} regions={regions} />
                </td>
              </tr>
              {shown && (
                <tr className="ledger__more" id={more}>
                  <td colSpan={5}>
                    <Details zone={zone} open={open} />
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

/** ハブへのリンク。確かめるのは、カスタムとサービスが作ったものだけ。 */
function Hubs({ zone, regions }: { zone: DnsZone; regions: string[] }) {
  const text = useText(TEXT);
  if (zone.category !== "custom" && zone.category !== "service") {
    return <span className="muted">{text.notApplicable}</span>;
  }
  if (zone.status === "pending") return <span className="muted">{text.linkedWhenCreated}</span>;
  if (zone.missing_hubs.length === 0) return <Badge tone="ok">{text.allHubs}</Badge>;
  const linked = regions.length - zone.missing_hubs.length;
  return (
    <>
      <Badge tone="warn">{linked === 0 ? text.nothing : text.someHubs}</Badge>
      <span className="ledger__line">{text.missing(zone.missing_hubs)}</span>
    </>
  );
}

function Details({ zone, open }: { zone: DnsZone; open: boolean }) {
  const text = useText(TEXT);
  const group = zone.id.split("/")[4] ?? "";
  return (
    <>
      <dl className="kv">
        <dt>{text.category}</dt>
        <dd>{text.categories[zone.category]}</dd>
        {zone.landing_zone && (
          <>
            <dt>{text.landingZone}</dt>
            <dd>
              {zone.display_name}
              {text.open}
              <span className="mono">{zone.landing_zone}</span>
              {text.close}
            </dd>
          </>
        )}
        <dt>{text.subscriptionId}</dt>
        <dd className="mono">{zone.subscription_id}</dd>
        <dt>{text.resourceGroup}</dt>
        <dd className="mono">{group || text.decidedWhenCreated}</dd>
        <dt>{text.records}</dt>
        <dd>{zone.records === null ? text.recordsWhenCreated : text.recordCount(zone.records)}</dd>
        <dt>{text.links}</dt>
        <dd>
          {zone.links.length === 0 && zone.other_links === 0 ? (
            text.nothing
          ) : (
            <ul className="ledger__list">
              {zone.links.map((link) => (
                <li key={link.name}>
                  <span className="mono">{link.network}</span>
                  {link.hub && text.hubOf(link.hub)}
                </li>
              ))}
              {zone.other_links > 0 && (
                <li className="muted">{text.otherLinks(zone.other_links)}</li>
              )}
            </ul>
          )}
        </dd>
      </dl>
      {zone.status === "removing" && <p className="muted">{text.removingNote}</p>}
      <p className="entry__foot">
        {zone.id && (
          <a
            href={`https://portal.azure.com/#@/resource${zone.id}/overview`}
            target="_blank"
            rel="noreferrer"
          >
            {text.openInAzure}
            <ArrowUpRight size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />
          </a>
        )}
        {open && zone.can_request && (
          <Link to={`/requests/new/dns?landing_zone=${encodeURIComponent(zone.landing_zone)}`}>
            {text.addZone}
          </Link>
        )}
      </p>
    </>
  );
}

function keyOf(zone: DnsZone) {
  return zone.id || `${zone.landing_zone}/${zone.name}`;
}

function matches(filter: Filter) {
  const words = filter.text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return (zone: DnsZone) => {
    if (filter.category && zone.category !== filter.category) return false;
    if (filter.status && zone.status !== filter.status) return false;
    const haystack = [
      zone.name,
      zone.landing_zone,
      zone.display_name,
      ...zone.links.map((link) => link.network),
    ]
      .join(" ")
      .toLowerCase();
    return words.every((word) => haystack.includes(word));
  };
}

/** 表示している行を、CSV で保存する。表計算ソフトが日本語を読めるよう、先頭に BOM を付ける。 */
function save(rows: DnsZone[]) {
  const text = textOf(TEXT);
  const head = text.csv;
  const body = rows.map((zone) => [
    zone.name,
    text.categories[zone.category],
    zone.landing_zone,
    text.statuses[zone.status],
    zone.subscription_id,
    zone.records ?? "",
    zone.links.map((link) => link.network).join(" / "),
    zone.missing_hubs.join(" / "),
  ]);
  saveCsv("private-dns-zones", [head, ...body]);
}
