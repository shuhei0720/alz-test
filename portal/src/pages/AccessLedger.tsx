// 台帳: 権限の一覧（FR-PRT-33）。Azure のロールの割り当てを、払い出しごとに並べ、だれが付けたものかを出す。
// IaC の外で付けたもの、相手が消えたものを見つけるのが目当て。変えるときは、使う人を変える申請に進む。
import { ChevronDown, ChevronRight, Download, Search } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router";
import { type AccessRow, type Session, useAccessLedger } from "../api";
import { Badge } from "../components/Badge";
import { Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, saveCsv } from "../format";
import { defineText, textOf, useText } from "../i18n";
import { closedReason } from "./Requests";

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";

const STATUSES: Record<AccessRow["status"], { tone: Tone }> = {
  active: { tone: "ok" },
  orphaned: { tone: "danger" },
  pending: { tone: "info" },
};

const ORIGINS: Record<AccessRow["origin"], { tone: Tone }> = {
  definition: { tone: "ok" },
  platform: { tone: "neutral" },
  azure: { tone: "neutral" },
  manual: { tone: "warn" },
};

const TEXT = defineText(
  {
    statuses: {
      active: "有効",
      orphaned: "相手がいない",
      pending: "作成待ち",
    },
    origins: {
      definition: "払い出しの定義",
      platform: "基盤（IaC）",
      azure: "Azure のサービス",
      manual: "IaC の外",
    },
    roles: {
      owner: "所有者",
      contributor: "共同作成者",
      reader: "閲覧者",
    },
    loading: "台帳を読み込んでいます",
    heading: "権限",
    intro: "Azure のロールの割り当てを、だれが付けたものかで分けています。",
    aboutDefinition:
      "払い出しの定義: 払い出しの定義の「使う人」から、払い出しのパイプラインが付けたものです。変えるときは、使う人を変える申請を出します。",
    aboutPlatform:
      "基盤（IaC）: 基盤のパイプラインが付けたものと、基盤の ID（払い出しのパイプラインなど）のものです。",
    aboutAzure: "Azure のサービス: ポリシーや Defender for Cloud が、自分の ID に付けたものです。",
    aboutManual:
      "IaC の外: それ以外の、だれかが手で付けたものです。続けて要るなら定義の使う人に移し、要らなければ外してください。",
    adminOnly:
      "管理グループから受け継ぐ権限（基盤の ID、ポリシーの ID）は、基盤管理者だけが見られます。",
    unavailable: "Azure からロールの割り当てを読めませんでした。",
    none: "見られる権限がありません",
    noneNote: "サブスクリプションのロールを持つと、そのサブスクリプションの権限が出ます。",
    unnamed: "相手の名前を Entra ID から読めませんでした。オブジェクト ID で出しています。",
    shown: (shown: number, all: number) =>
      `${count(shown)} 件を表示しています（全部で ${count(all)} 件）。`,
    save: "CSV で保存",
    noMatch: "当てはまる権限がありません",
    noMatchNote: "絞り込みを変えてください。",
    counts: "気にするものの数",
    all: "全部",
    number: (value: number) => `${count(value)} 件`,
    search: "権限を探す",
    searchPlaceholder: "相手、ロール、払い出し、スコープで探す",
    range: "範囲",
    everything: "すべて",
    landingZones: "払い出しのもの",
    platform: "基盤のもの",
    origin: "付けたもの",
    status: "状態",
    caption: "権限の台帳",
    principal: "相手",
    role: "ロール",
    appRegistration: "チームのアプリの登録",
    teamGroup: "チームのグループ",
    paren: (value: string) => `（${value}）`,
    teamPage: "チームの画面",
    signInName: "サインインの名前",
    objectId: "オブジェクト ID",
    identityResource: "ID の元のリソース",
    customRole: "（基盤が作ったロール）",
    conditioned: "（条件つき）",
    scope: "スコープ",
    entry: "定義の書き方",
    entryRole: (name: string, role: string) => `${name}に${role}`,
    entryZone: (zone: string) => `（カスタムの Private DNS ゾーン ${zone} のレコード）`,
    created: "付けた日",
    manualNote:
      "IaC の外で付けたものです。続けて要るなら、払い出しの定義の使う人に書く申請を出してください。要らなければ、Azure ポータルなどで外してください。",
    orphanedNote:
      "相手が Entra ID にいません（消した人、グループ、ID）。割り当てだけが残っているので、外してください。",
    pendingNote: (maker: string) =>
      `定義にはありますが、Azure にはまだありません。${maker}ができると、払い出しのパイプラインが付けます。`,
    thisSubscription: "このサブスクリプション",
    changeUsers: "使う人を変える",
    team: (name: string) => `チーム ${name}`,
    application: (name: string) => `アプリ ${name}`,
    objectIdOf: (id: string) => `オブジェクト ID ${id}`,
    unknownPrincipal: "（不明）",
    types: {
      user: "ユーザー",
      group: "グループ",
      foreignGroup: "ほかのテナントのグループ",
      managedIdentity: "マネージド ID",
      microsoft: "Microsoft のアプリ",
      application: "アプリ",
      unknown: "不明",
    },
    platformOf: (name: string) => `基盤（${name}）`,
    platformRange: "基盤",
    scopes: {
      subscription: "サブスクリプション全体",
      resourceGroup: (name: string) => `リソースグループ ${name}`,
      zone: (name: string) => `Private DNS ゾーン ${name}`,
      resource: (name: string) => `リソース ${name}`,
      managementGroup: (name: string) => `管理グループ ${name}`,
      root: "テナントのルート",
    },
    csv: [
      "相手",
      "相手の種類",
      "サインインの名前",
      "オブジェクト ID",
      "ロール",
      "範囲",
      "払い出しの名前",
      "スコープ",
      "付けたもの",
      "状態",
      "付けた日",
    ],
  },
  {
    statuses: {
      active: "Active",
      orphaned: "Principal not found",
      pending: "To be created",
    },
    origins: {
      definition: "Landing zone definition",
      platform: "Platform (IaC)",
      azure: "Azure services",
      manual: "Outside IaC",
    },
    roles: {
      owner: "Owner",
      contributor: "Contributor",
      reader: "Reader",
    },
    loading: "Loading the ledger",
    heading: "Access",
    intro: "Azure role assignments, grouped by who assigned them.",
    aboutDefinition:
      "Landing zone definition: assigned by the vending pipeline from “Users” in the landing zone definition. To change them, send a request to change the users.",
    aboutPlatform:
      "Platform (IaC): assigned by the platform pipeline, or held by identities of the platform (such as the vending pipeline).",
    aboutAzure:
      "Azure services: assigned by Azure Policy or Defender for Cloud to their own identities.",
    aboutManual:
      "Outside IaC: assigned by hand by someone else. If it is still needed, move it to the users in the definition. If not, remove it.",
    adminOnly:
      "Access inherited from management groups (platform identities, policy identities) is shown only to platform administrators.",
    unavailable: "Could not read the role assignments from Azure.",
    none: "No role assignments to show",
    noneNote: "When you have a role on a subscription, its role assignments appear here.",
    unnamed: "Could not read the names of principals from Entra ID. Showing object IDs instead.",
    shown: (shown: number, all: number) => `Showing ${count(shown)} of ${count(all)}.`,
    save: "Save as CSV",
    noMatch: "No matching role assignments",
    noMatchNote: "Change the filters.",
    counts: "Assignments that need attention",
    all: "All",
    number: (value: number) => count(value),
    search: "Search role assignments",
    searchPlaceholder: "Search by principal, role, landing zone or scope",
    range: "Applies to",
    everything: "All",
    landingZones: "Landing zones",
    platform: "Platform",
    origin: "Assigned by",
    status: "State",
    caption: "Access ledger",
    principal: "Principal",
    role: "Role",
    appRegistration: "the app registration of the team",
    teamGroup: "the group of the team",
    paren: (value: string) => ` (${value})`,
    teamPage: "Team page",
    signInName: "Sign-in name",
    objectId: "Object ID",
    identityResource: "Resource of the identity",
    customRole: " (custom role of the platform)",
    conditioned: " (with conditions)",
    scope: "Scope",
    entry: "In the definition",
    entryRole: (name: string, role: string) => `${role} for ${name}`,
    entryZone: (zone: string) => ` (records of the custom Private DNS zone ${zone})`,
    created: "Assigned on",
    manualNote:
      "This was assigned outside IaC. If it is still needed, send a request to add it to the users of the landing zone definition. If not, remove it in the Azure portal or another tool.",
    orphanedNote:
      "The principal is not in Entra ID (a deleted user, group or identity). Only the assignment is left, so remove it.",
    pendingNote: (maker: string) =>
      `It is in the definition but not in Azure yet. The vending pipeline assigns it once ${maker} exists.`,
    thisSubscription: "This subscription",
    changeUsers: "Change the users",
    team: (name: string) => `Team ${name}`,
    application: (name: string) => `App ${name}`,
    objectIdOf: (id: string) => `Object ID ${id}`,
    unknownPrincipal: "(unknown)",
    types: {
      user: "User",
      group: "Group",
      foreignGroup: "Group in another tenant",
      managedIdentity: "Managed identity",
      microsoft: "Microsoft app",
      application: "App",
      unknown: "Unknown",
    },
    platformOf: (name: string) => `Platform (${name})`,
    platformRange: "Platform",
    scopes: {
      subscription: "Whole subscription",
      resourceGroup: (name: string) => `Resource group ${name}`,
      zone: (name: string) => `Private DNS zone ${name}`,
      resource: (name: string) => `Resource ${name}`,
      managementGroup: (name: string) => `Management group ${name}`,
      root: "Tenant root",
    },
    csv: [
      "Principal",
      "Principal type",
      "Sign-in name",
      "Object ID",
      "Role",
      "Applies to",
      "Landing zone name",
      "Scope",
      "Assigned by",
      "State",
      "Assigned on",
    ],
  },
);

/** 表にない値（カスタムのロールなど）は、そのまま出す。 */
function nameIn(names: Record<string, string>, key: string) {
  return names[key] ?? key;
}

type Filter = { text: string; kind: string; origin: string; status: string };

export function AccessLedger({ session }: { session: Session }) {
  const text = useText(TEXT);
  const ledger = useAccessLedger();
  const [filter, setFilter] = useState<Filter>({ text: "", kind: "", origin: "", status: "" });
  const all = ledger.data?.assignments;
  const rows = useMemo(() => (all ?? []).filter(matches(filter)), [all, filter]);
  const open = closedReason(session.platform) === "";

  if (ledger.isPending) return <Loading label={text.loading} />;
  if (ledger.isLoadingError)
    return <ErrorState error={ledger.error} onRetry={() => ledger.refetch()} />;
  const { available, named } = ledger.data;
  const items = all ?? [];
  return (
    <section className="entry" aria-labelledby="access-title">
      <h2 className="entry__title" id="access-title">
        {text.heading}
      </h2>
      <div className="entry__body">
        <p>{text.intro}</p>
        <ul className="ledger__list">
          <li>{text.aboutDefinition}</li>
          <li>{text.aboutPlatform}</li>
          <li>{text.aboutAzure}</li>
          <li>{text.aboutManual}</li>
        </ul>
        {session.user.admin ? null : <p className="entry__note">{text.adminOnly}</p>}
      </div>
      {!available ? (
        <ErrorState error={new Error(text.unavailable)} onRetry={() => ledger.refetch()} />
      ) : items.length === 0 ? (
        <Empty title={text.none}>
          <p>{text.noneNote}</p>
        </Empty>
      ) : (
        <>
          {!named && (
            <p className="callout" role="status">
              {text.unnamed}
            </p>
          )}
          <Counts rows={items} />
          <Filters rows={items} filter={filter} change={setFilter} />
          <div className="ledger__tools">
            <p className="entry__note" aria-live="polite">
              {text.shown(rows.length, items.length)}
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
            <Table rows={rows} open={open} />
          )}
        </>
      )}
    </section>
  );
}

/** 気にするもの（IaC の外、相手がいない、作成待ち）の数を、全部の数と並べる。 */
function Counts({ rows }: { rows: AccessRow[] }) {
  const text = useText(TEXT);
  const manual = rows.filter((row) => row.origin === "manual").length;
  const shown = (["orphaned", "pending"] as const)
    .map((status) => ({ status, number: rows.filter((row) => row.status === status).length }))
    .filter((item) => item.number > 0);
  return (
    <ul className="tiles" aria-label={text.counts}>
      <li>
        <Tile label={text.all} value={text.number(rows.length)} />
      </li>
      {manual > 0 && (
        <li>
          <Tile label={text.origins.manual} value={text.number(manual)} />
        </li>
      )}
      {shown.map(({ status, number }) => (
        <li key={status}>
          <Tile label={text.statuses[status]} value={text.number(number)} />
        </li>
      ))}
    </ul>
  );
}

function Filters({
  rows,
  filter,
  change,
}: {
  rows: AccessRow[];
  filter: Filter;
  change: (next: Filter) => void;
}) {
  const text = useText(TEXT);
  const kinds = new Set(rows.map((row) => row.kind));
  const origins = (Object.keys(ORIGINS) as AccessRow["origin"][]).filter((origin) =>
    rows.some((row) => row.origin === origin),
  );
  const statuses = (Object.keys(STATUSES) as AccessRow["status"][]).filter((status) =>
    rows.some((row) => row.status === status),
  );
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
      {kinds.size > 1 && (
        <label className="ledger__choice">
          {text.range}
          <select
            value={filter.kind}
            onChange={(event) => change({ ...filter, kind: event.target.value })}
          >
            <option value="">{text.everything}</option>
            <option value="landing_zone">{text.landingZones}</option>
            <option value="platform">{text.platform}</option>
          </select>
        </label>
      )}
      <label className="ledger__choice">
        {text.origin}
        <select
          value={filter.origin}
          onChange={(event) => change({ ...filter, origin: event.target.value })}
        >
          <option value="">{text.everything}</option>
          {origins.map((origin) => (
            <option key={origin} value={origin}>
              {text.origins[origin]}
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

function Table({ rows, open }: { rows: AccessRow[]; open: boolean }) {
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
          <th scope="col">{text.principal}</th>
          <th scope="col">{text.role}</th>
          <th scope="col">{text.range}</th>
          <th scope="col">{text.origin}</th>
          <th scope="col">{text.status}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const key = `${row.scope}/${row.name}`;
          const shown = expanded.includes(key);
          const more = `access-more-${row.name.replaceAll(/[^a-z0-9-]/g, "-")}`;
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
                    <span className="ledger__name">{whoOf(row)}</span>
                  </button>
                  <span className="muted ledger__sub">{typeOf(row)}</span>
                </th>
                <td data-label={text.role} className="plain__wrap">
                  {row.role}
                </td>
                <td data-label={text.range} className="plain__wrap">
                  {rangeOf(row)}
                  <span className="ledger__line muted">{scopeOf(row)}</span>
                </td>
                <td data-label={text.origin}>
                  <Badge tone={ORIGINS[row.origin].tone}>{text.origins[row.origin]}</Badge>
                </td>
                <td data-label={text.status}>
                  <Badge tone={STATUSES[row.status].tone}>{text.statuses[row.status]}</Badge>
                </td>
              </tr>
              {shown && (
                <tr className="ledger__more" id={more}>
                  <td colSpan={5}>
                    <Details row={row} open={open} />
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

function Details({ row, open }: { row: AccessRow; open: boolean }) {
  const text = useText(TEXT);
  const { principal, entry } = row;
  // チームのアプリは、そのチームの画面に、アプリの登録が出る。
  const team = principal.team || principal.application?.split("/")[0];
  // 作成待ちのものは、相手ができるのを待っている。
  const maker = principal.application ? text.appRegistration : text.teamGroup;
  return (
    <>
      <dl className="kv">
        <dt>{text.principal}</dt>
        <dd>
          {whoOf(row)}
          {text.paren(typeOf(row))}
          {team && (
            <>
              {" "}
              › <Link to={`/teams/${team}`}>{text.teamPage}</Link>
            </>
          )}
        </dd>
        {principal.detail && (
          <>
            <dt>{text.signInName}</dt>
            <dd className="mono">{principal.detail}</dd>
          </>
        )}
        {principal.id && (
          <>
            <dt>{text.objectId}</dt>
            <dd className="mono">{principal.id}</dd>
          </>
        )}
        {principal.resource && (
          <>
            <dt>{text.identityResource}</dt>
            <dd className="mono ledger__path">{principal.resource}</dd>
          </>
        )}
        <dt>{text.role}</dt>
        <dd>
          {row.role}
          {row.custom_role && text.customRole}
          {row.conditioned && text.conditioned}
        </dd>
        <dt>{text.scope}</dt>
        <dd className="mono ledger__path">{row.scope}</dd>
        {entry && (
          <>
            <dt>{text.entry}</dt>
            <dd>
              {text.entryRole(entryName(entry), nameIn(text.roles, entry.role))}
              {entry.zone && text.entryZone(entry.zone)}
            </dd>
          </>
        )}
        {row.created && (
          <>
            <dt>{text.created}</dt>
            <dd>{row.created}</dd>
          </>
        )}
      </dl>
      {row.origin === "manual" && row.status !== "orphaned" && (
        <p className="muted">{text.manualNote}</p>
      )}
      {row.status === "orphaned" && <p className="muted">{text.orphanedNote}</p>}
      {row.status === "pending" && <p className="muted">{text.pendingNote(maker)}</p>}
      <p className="entry__foot">
        {row.subscription_id && row.kind === "landing_zone" && (
          <Link to={`/subscriptions/${row.subscription_id}`}>{text.thisSubscription}</Link>
        )}
        {open && row.can_request && (
          <Link to={`/requests/new/access?landing_zone=${encodeURIComponent(row.landing_zone)}`}>
            {text.changeUsers}
          </Link>
        )}
      </p>
    </>
  );
}

function whoOf(row: AccessRow) {
  const text = textOf(TEXT);
  const { principal } = row;
  if (principal.team) return text.team(principal.team);
  if (principal.application) return text.application(principal.application);
  return principal.display_name || principal.id || text.unknownPrincipal;
}

/** 払い出しの定義の、使う人の書き方。 */
function entryName(entry: NonNullable<AccessRow["entry"]>) {
  const text = textOf(TEXT);
  if (entry.team) return text.team(entry.team);
  if (entry.application) return text.application(entry.application);
  return text.objectIdOf(entry.principal_id);
}

function typeOf(row: AccessRow) {
  const { types } = textOf(TEXT);
  const { principal } = row;
  if (principal.type === "User") return types.user;
  if (principal.type === "Group") return types.group;
  if (principal.type === "ForeignGroup") return types.foreignGroup;
  if (principal.type === "ServicePrincipal") {
    if (principal.service_type === "ManagedIdentity") return types.managedIdentity;
    if (principal.microsoft) return types.microsoft;
    return types.application;
  }
  return types.unknown;
}

function rangeOf(row: AccessRow) {
  const text = textOf(TEXT);
  if (row.kind === "landing_zone") return row.display_name || row.landing_zone;
  return row.display_name ? text.platformOf(row.display_name) : text.platformRange;
}

function scopeOf(row: AccessRow) {
  const { scopes } = textOf(TEXT);
  switch (row.scope_kind) {
    case "subscription":
      return scopes.subscription;
    case "resource_group":
      return scopes.resourceGroup(row.scope_name);
    case "resource":
      return row.resource_type === "microsoft.network/privatednszones"
        ? scopes.zone(row.scope_name)
        : scopes.resource(row.scope_name);
    case "management_group":
      return scopes.managementGroup(row.scope_name);
    default:
      return scopes.root;
  }
}

function matches(filter: Filter) {
  const words = filter.text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return (row: AccessRow) => {
    if (filter.kind && row.kind !== filter.kind) return false;
    if (filter.origin && row.origin !== filter.origin) return false;
    if (filter.status && row.status !== filter.status) return false;
    const haystack = [
      whoOf(row),
      row.principal.detail,
      row.principal.id,
      row.role,
      row.landing_zone,
      row.display_name,
      scopeOf(row),
    ]
      .join(" ")
      .toLowerCase();
    return words.every((word) => haystack.includes(word));
  };
}

/** 表示している行を、CSV で保存する。表計算ソフトが日本語を読めるよう、先頭に BOM を付ける。 */
function save(rows: AccessRow[]) {
  const text = textOf(TEXT);
  const head = text.csv;
  const body = rows.map((row) => [
    whoOf(row),
    typeOf(row),
    row.principal.detail ?? "",
    row.principal.id,
    row.role,
    rangeOf(row),
    row.landing_zone,
    row.scope,
    text.origins[row.origin],
    text.statuses[row.status],
    row.created,
  ]);
  saveCsv("role-assignments", [head, ...body]);
}
