// 台帳: ポリシーの適用除外の一覧（FR-PRT-32）。払い出しごとに申請で作ったものと、基盤全体のもの（MCSB）を並べる。
// 変えるときは、申請に進む。台帳は直接は書き換えない。
import { Link } from "react-router";
import { type ExemptionRow, type Session, useExemptionLedger } from "../api";
import { Badge } from "../components/Badge";
import { LedgerList, optionsOf } from "../components/LedgerList";
import { Empty, ErrorState, Loading } from "../components/States";
import { count, saveCsv } from "../format";
import { defineText, textOf, useText } from "../i18n";
import { closedReason } from "./Requests";

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";

const STATUSES: Record<ExemptionRow["status"], { tone: Tone }> = {
  active: { tone: "ok" },
  expiring: { tone: "warn" },
  expired: { tone: "danger" },
  pending: { tone: "info" },
  stopped: { tone: "neutral" },
};

const TEXT = defineText(
  {
    statuses: {
      active: "有効",
      expiring: "期限が近い",
      expired: "期限切れ",
      pending: "作成待ち",
      stopped: "廃止のため止めている",
    },
    categories: {
      waiver: "承知のうえで受け入れる（waiver）",
      mitigated: "別の方法で満たしている（mitigated）",
    },
    origins: {
      request: "払い出しの申請",
      added: "基盤管理者の申請",
      design: "基盤の設計",
      auto: "ALZ の割り当てと重なるもの",
    },
    loading: "台帳を読み込んでいます",
    heading: "適用除外",
    aboutLandingZone: (warnDays: number) =>
      `払い出しのもの: 払い出しの定義に書いた適用除外です。所有者と共同作成者が申請で足し、変え、外します。期限を書いたものは、期限の日の終わりまで効き、過ぎると消えます。 期限の ${warnDays} 日前から「期限が近い」になり、基盤管理者に知らせます。`,
    aboutPlatform:
      "基盤全体のもの: どの払い出しにも掛かる、MCSB（Defender for Cloud の推奨事項のもと）の適用除外です。基盤管理者が決めます。",
    guideBefore: "書き方と考え方は、",
    guide: "基盤の決まりと適用除外",
    guideAfter: "にあります。",
    none: "見られる適用除外がありません",
    noneNote: "払い出しの定義に適用除外を書くか、基盤をデプロイすると出ます。",
    noMatch: "当てはまる適用除外がありません",
    counts: "状態ごとの数",
    search: "適用除外を探す",
    searchPlaceholder: "名前、払い出し、割り当て、ポリシーで探す",
    range: "範囲",
    landingZones: "払い出しのもの",
    platform: "基盤全体のもの",
    status: "状態",
    caption: "適用除外の台帳",
    exemption: "適用除外",
    target: "対象",
    expires: "期限",
    resourceGroup: "リソースグループ",
    subscriptionId: "サブスクリプション ID",
    policies: "ポリシー",
    wholeAssignment: "割り当ての全体",
    category: "区分",
    reason: "理由",
    origin: "決めたところ",
    expiredNote:
      "期限を過ぎたので、効いていません。次に払い出しのパイプラインが動くと、Azure から消えます。続けて要るときは、期限を延ばす申請を出します。",
    pendingNote:
      "定義にはありますが、Azure にはまだありません。払い出しのパイプラインが動くと、作られます。",
    compliance: "このサブスクリプションの準拠",
    change: "変える・外す・期限を延ばす",
    wholePlatform: "基盤全体",
    platformOf: (scope: string | undefined) => `基盤全体（${scope}）`,
    mcsb: (value: number) => `MCSB のポリシー ${count(value)} 件`,
    nothing: "なし",
    passed: (expires: string) => `${expires}（過ぎた）`,
    daysLeft: (expires: string, days: number) => `${expires}（あと ${count(days)} 日）`,
    csv: [
      "名前",
      "範囲",
      "払い出しの名前",
      "リソースグループ",
      "リソース",
      "対象",
      "ポリシー",
      "区分",
      "期限",
      "状態",
      "理由",
      "決めたところ",
    ],
  },
  {
    statuses: {
      active: "Active",
      expiring: "Expiring soon",
      expired: "Expired",
      pending: "To be created",
      stopped: "Stopped (decommissioned)",
    },
    categories: {
      waiver: "Risk accepted (waiver)",
      mitigated: "Met in another way (mitigated)",
    },
    origins: {
      request: "Landing zone request",
      added: "Platform administrator request",
      design: "Platform design",
      auto: "Overlaps an ALZ assignment",
    },
    loading: "Loading the ledger",
    heading: "Exemptions",
    aboutLandingZone: (warnDays: number) =>
      `Landing zones: exemptions written in the landing zone definitions. Owners and Contributors add, change and remove them by request. An exemption with an expiry date is in effect until the end of that day and is removed after it. From ${warnDays} ${warnDays === 1 ? "day" : "days"} before the expiry date, it is shown as “Expiring soon” and platform administrators are notified.`,
    aboutPlatform:
      "Platform-wide: exemptions from MCSB (the basis of the Defender for Cloud recommendations) that apply to every landing zone. Platform administrators decide them.",
    guideBefore: "How to write them, and the thinking behind them, are in ",
    guide: "Guardrails and exemptions",
    guideAfter: ".",
    none: "No exemptions to show",
    noneNote:
      "Exemptions appear when they are written in a landing zone definition, or when the platform is deployed.",
    noMatch: "No matching exemptions",
    counts: "Count by state",
    search: "Search exemptions",
    searchPlaceholder: "Search by name, landing zone, assignment or policy",
    range: "Applies to",
    landingZones: "Landing zones",
    platform: "Platform-wide",
    status: "State",
    caption: "Exemption ledger",
    exemption: "Exemption",
    target: "Target",
    expires: "Expires",
    resourceGroup: "Resource group",
    subscriptionId: "Subscription ID",
    policies: "Policies",
    wholeAssignment: "The whole assignment",
    category: "Category",
    reason: "Reason",
    origin: "Origin",
    expiredNote:
      "The expiry date has passed, so it is not in effect. It is removed from Azure the next time the vending pipeline runs. If it is still needed, send a request to extend the expiry date.",
    pendingNote:
      "It is in the definition but not in Azure yet. It is created when the vending pipeline runs.",
    compliance: "Compliance of this subscription",
    change: "Change, remove or extend",
    wholePlatform: "Platform-wide",
    platformOf: (scope: string | undefined) => `Platform-wide (${scope})`,
    mcsb: (value: number) => `${count(value)} MCSB ${value === 1 ? "policy" : "policies"}`,
    nothing: "None",
    passed: (expires: string) => `${expires} (passed)`,
    daysLeft: (expires: string, days: number) =>
      `${expires} (${count(days)} ${days === 1 ? "day" : "days"} left)`,
    csv: [
      "Name",
      "Applies to",
      "Landing zone name",
      "Resource group",
      "Resource",
      "Target",
      "Policies",
      "Category",
      "Expires",
      "State",
      "Reason",
      "Origin",
    ],
  },
);

export function ExemptionLedger({ session }: { session: Session }) {
  const text = useText(TEXT);
  const ledger = useExemptionLedger();
  const open = closedReason(session.platform) === "";

  if (ledger.isPending) return <Loading label={text.loading} />;
  if (ledger.isLoadingError)
    return <ErrorState error={ledger.error} onRetry={() => ledger.refetch()} />;
  const { warn_days, exemptions } = ledger.data;
  return (
    <section className="entry" aria-labelledby="exemptions-title">
      <h2 className="entry__title" id="exemptions-title">
        {text.heading}
      </h2>
      <div className="entry__body">
        <ul className="ledger__list">
          <li>{text.aboutLandingZone(warn_days)}</li>
          <li>{text.aboutPlatform}</li>
        </ul>
        <p>
          {text.guideBefore}
          <Link to="/docs/GUIDE-002">{text.guide}</Link>
          {text.guideAfter}
        </p>
      </div>
      {exemptions.length === 0 ? (
        <Empty title={text.none}>
          <p>{text.noneNote}</p>
        </Empty>
      ) : (
        <LedgerList
          name="exemption"
          text={text}
          rows={exemptions}
          // 気にするもの（期限が近い、期限切れ、作成待ち）だけを、全部の数と並べる。
          counts={(["expiring", "expired", "pending"] as const)
            .map((status) => ({
              label: text.statuses[status],
              value: exemptions.filter((row) => row.status === status).length,
            }))
            .filter((item) => item.value > 0)}
          choices={[
            {
              key: "kind",
              label: text.range,
              of: (row) => row.kind,
              options: [
                ["landing_zone", text.landingZones],
                ["platform", text.platform],
              ],
            },
            {
              key: "status",
              label: text.status,
              of: (row) => row.status,
              options: optionsOf(
                exemptions.map((row) => row.status),
                text.statuses,
              ),
            },
          ]}
          words={(row) => [
            row.name,
            row.landing_zone,
            row.display_name,
            row.assignment,
            row.resource_group,
            ...row.policies.map((policy) => policy.title),
          ]}
          first={{ title: text.exemption, name: (row) => <span className="mono">{row.name}</span> }}
          columns={[
            { title: text.range, cell: scopeOf },
            { title: text.target, wrap: true, cell: targetOf },
            {
              title: text.status,
              cell: (row) => (
                <Badge tone={STATUSES[row.status].tone}>{text.statuses[row.status]}</Badge>
              ),
            },
            { title: text.expires, cell: expiryOf },
          ]}
          keyOf={(row) => `${row.kind}/${row.landing_zone || row.scope || ""}/${row.name}`}
          details={(row) => <Details row={row} open={open} />}
          save={save}
        />
      )}
    </section>
  );
}

function Details({ row, open }: { row: ExemptionRow; open: boolean }) {
  const text = useText(TEXT);
  return (
    <>
      <dl className="kv">
        <dt>{text.range}</dt>
        <dd>
          {scopeOf(row)}
          {row.resource_group && (
            <>
              {" "}
              › {text.resourceGroup} <span className="mono">{row.resource_group}</span>
            </>
          )}
          {row.resource && (
            <>
              {" "}
              › <span className="mono">{row.resource}</span>
            </>
          )}
        </dd>
        {row.subscription_id && (
          <>
            <dt>{text.subscriptionId}</dt>
            <dd className="mono">{row.subscription_id}</dd>
          </>
        )}
        <dt>{text.target}</dt>
        <dd>{targetOf(row)}</dd>
        <dt>{text.policies}</dt>
        <dd>
          {row.policies.length === 0 ? (
            text.wholeAssignment
          ) : (
            <ul className="ledger__list">
              {row.policies.map((policy) => (
                <li key={policy.id}>{policy.title}</li>
              ))}
            </ul>
          )}
        </dd>
        <dt>{text.category}</dt>
        <dd>{text.categories[row.category]}</dd>
        <dt>{text.reason}</dt>
        <dd>{row.reason}</dd>
        <dt>{text.origin}</dt>
        <dd>{text.origins[row.origin]}</dd>
      </dl>
      {row.status === "expired" && <p className="muted">{text.expiredNote}</p>}
      {row.status === "pending" && <p className="muted">{text.pendingNote}</p>}
      <p className="entry__foot">
        {row.subscription_id && (
          <Link to={`/subscriptions/${row.subscription_id}?tab=compliance`}>{text.compliance}</Link>
        )}
        {open && row.can_request && (
          <Link to={`/requests/new/exemption?landing_zone=${encodeURIComponent(row.landing_zone)}`}>
            {text.change}
          </Link>
        )}
      </p>
    </>
  );
}

function scopeOf(row: ExemptionRow) {
  const text = textOf(TEXT);
  if (row.kind === "platform") {
    return row.scope === "root" ? text.wholePlatform : text.platformOf(row.scope);
  }
  return row.display_name || row.landing_zone;
}

function targetOf(row: ExemptionRow) {
  if (row.mcsb) return textOf(TEXT).mcsb(row.policies.length);
  return row.assignment;
}

function expiryOf(row: ExemptionRow) {
  const text = textOf(TEXT);
  if (!row.expires) return text.nothing;
  if (row.days_left === null) return row.expires;
  if (row.days_left < 0) return text.passed(row.expires);
  return text.daysLeft(row.expires, row.days_left);
}

/** 表示している行を、CSV で保存する。表計算ソフトが日本語を読めるよう、先頭に BOM を付ける。 */
function save(rows: ExemptionRow[]) {
  const text = textOf(TEXT);
  const head = text.csv;
  const body = rows.map((row) => [
    row.name,
    scopeOf(row),
    row.landing_zone,
    row.resource_group,
    row.resource,
    targetOf(row),
    row.policies.map((policy) => policy.title).join(" / "),
    row.category,
    row.expires,
    text.statuses[row.status],
    row.reason,
    text.origins[row.origin],
  ]);
  saveCsv("policy-exemptions", [head, ...body]);
}
