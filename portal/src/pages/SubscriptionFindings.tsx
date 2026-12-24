// セキュリティ、準拠、推奨事項のタブ。項目ごとに、影響、対策の手順、該当するリソースを出す。
// 説明と手順は、Azure が持っている文を出す（日本語の訳があれば日本語、なければ英語）。
import {
  ArrowUpRight,
  Ban,
  CircleAlert,
  Info,
  type LucideIcon,
  TriangleAlert,
  Wrench,
} from "lucide-react";
import { type ReactNode, useId, useState } from "react";
import { Link } from "react-router";
import {
  type ComplianceGroup,
  type Exemption,
  type Severity,
  type Subscription,
  useFindings,
} from "../api";
import { Badge } from "../components/Badge";
import { Columns, Meter, Tile } from "../components/Charts";
import { Empty, ErrorState, Loading } from "../components/States";
import { dayName, resourceName } from "../format";
import { defineText, locale, useText } from "../i18n";

/** 英語の数え方（1 resource / 2 resources）。 */
function plural(value: number, one: string, many: string) {
  return `${value} ${value === 1 ? one : many}`;
}

const TEXT = defineText(
  {
    levels: { high: "高", medium: "中", low: "低" },
    level: (what: string, label: string) => `${what} ${label}`,
    trendTitle: "セキュアスコアの推移（%）",
    trend: (fromDay: string, from: number, toDay: string, to: number) =>
      `${fromDay}の ${from}% から、${toDay}の ${to}% へ、${to === from ? "変わっていません" : `${Math.abs(to - from)} ポイント${to > from ? "上がりました" : "下がりました"}`}。定期通知を実行した日の点数です。`,
    showTable: "表で見る",
    checkedOn: "確かめた日",
    score: "スコア",
    wholeSubscription: "サブスクリプションの全体が対象です。",
    more: (count: number) => `ほか ${count} 件`,
    securityLoading: "セキュリティの状態を読み込んでいます",
    secureScore: "セキュアスコア",
    secureScoreNote:
      "Defender for Cloud が、Microsoft Cloud Security Benchmark に照らして採点した点数です。",
    scoreLabel: (score: number) => `100 点満点の ${score} 点`,
    points: (current: string, max: string) => `${current} ／ ${max} 点`,
    notScored: "まだ採点されていません。リソースを作ってから、最初の採点まで、1 日ほどかかります。",
    controlsCaption: "コントロールごとの得点",
    control: "コントロール（点数のまとまり）",
    controlPoints: "得点",
    unhealthy: "満たしていないリソース",
    ratio: (current: string, max: string) => `${current} ／ ${max}`,
    count: (count: number) => `${count} 件`,
    unmet: (count: number) => `満たしていない推奨事項（${count} 件）`,
    unmetNote: "重大度の高い順です。開くと、説明、対策の手順、該当するリソースが出ます。",
    noUnmet: "満たしていない推奨事項はありません",
    severity: "重大度",
    resources: (count: number) => `リソース ${count} 件`,
    controlOf: (control: string) => `コントロール「${control}」に数えられます。`,
    gain: (points: string) => `このコントロールをすべて満たすと、+${points} 点。`,
    remediation: "対策の手順",
    affected: "該当するリソース",
    exemptRecommendation: "この推奨事項の適用除外を申請する",
    notPolicy: "ポリシーから出たものではないので、ポータルの申請では除外できません。",
    openRecommendation: "Azure ポータルで、この推奨事項を開く",
    exemptNote:
      "承知のうえで受け入れる推奨事項は、開いた中から、適用除外を申請できます。Microsoft Cloud Security Benchmark の v1 と v2 の両方にあるものは、まとめて除外します。",
    effects: { deny: "拒否", audit: "記録", fix: "自動で直す" },
    unknown: "不明",
    complianceLoading: "準拠の状態を読み込んでいます",
    noncompliant: (count: number) => `ポリシーの非準拠（${count} 件）`,
    noncompliantNote:
      "割り当てごとにまとめています。「拒否」は、同じものを新しく作ろうとすると止められるもの。「記録」は、止めずに記録だけするもの。Microsoft Cloud Security Benchmark のものは、ここには出さず、セキュリティのタブの推奨事項に出します。",
    noNoncompliant: "非準拠はありません",
    exemptions: (count: number) => `効いている適用除外（${count} 件）`,
    exemptionsNote:
      "期限を付けたものは、期限を過ぎると消え、ポリシーがまた掛かります。期限のないものは、外す申請をするまで効きます。",
    noExemptions: "ありません。",
    message: "違反したときに出るメッセージ",
    referenceName: "適用除外の申請で、このポリシーだけを除外するときに書く名前:",
    assignmentName: "適用除外の申請に書く、割り当ての名前:",
    requestExemption: "適用除外を申請する",
    notPlatform: "基盤が割り当てたものではないので、ポータルの申請では除外できません。",
    categories: { waiver: "承知のうえで受け入れる", mitigated: "別の方法で満たしている" },
    name: "名前",
    target: "対象",
    reason: "理由",
    expires: "期限",
    mcsb: "Microsoft Cloud Security Benchmark（v1・v2）:",
    separator: "、",
    policies: (policies: string) => `（${policies}）`,
    scope: (scope: string) => `範囲: ${scope}`,
    because: (category: string, reason: string) => `${category}。${reason}`,
    none: "なし",
    advisorLoading: "推奨事項を読み込んでいます",
    advisor: (count: number) => `Azure Advisor の推奨事項（${count} 件）`,
    advisorNote:
      "費用、信頼性、性能、運用についての提案です。影響の大きい順。セキュリティの分は、セキュリティのタブに出ます。文は、Azure のもの（英語）のままです。",
    noAdvisor: "推奨事項はありません",
    impact: "影響",
    advisorMeta: (category: string, count: number) =>
      `${category} ・ ${count > 0 ? `リソース ${count} 件` : "全体"}`,
    solution: "対策",
    learn: "くわしい説明（Microsoft Learn）",
  },
  {
    levels: { high: "High", medium: "Medium", low: "Low" },
    level: (what: string, label: string) => `${what}: ${label}`,
    trendTitle: "Secure score over time (%)",
    trend: (fromDay: string, from: number, toDay: string, to: number) =>
      `${to === from ? "No change" : `${to > from ? "Up" : "Down"} ${plural(Math.abs(to - from), "point", "points")}`}, from ${from}% on ${fromDay} to ${to}% on ${toDay}. The scores are from the days the scheduled notifications ran.`,
    showTable: "Show as a table",
    checkedOn: "Checked on",
    score: "Score",
    wholeSubscription: "Applies to the whole subscription.",
    more: (count: number) => `${count} more`,
    securityLoading: "Loading the security state",
    secureScore: "Secure score",
    secureScoreNote:
      "The score that Defender for Cloud gives against the Microsoft Cloud Security Benchmark.",
    scoreLabel: (score: number) => `${score} out of 100 points`,
    points: (current: string, max: string) => `${current} / ${max} points`,
    notScored: "Not scored yet. The first score comes about a day after resources are created.",
    controlsCaption: "Points by control",
    control: "Control (group of points)",
    controlPoints: "Points",
    unhealthy: "Unhealthy resources",
    ratio: (current: string, max: string) => `${current} / ${max}`,
    count: (count: number) => `${count}`,
    unmet: (count: number) => `Unmet recommendations (${count})`,
    unmetNote:
      "Highest severity first. Open one to see the description, the remediation steps, and the affected resources.",
    noUnmet: "No unmet recommendations",
    severity: "Severity",
    resources: (count: number) => plural(count, "resource", "resources"),
    controlOf: (control: string) => `Counts toward the control “${control}”.`,
    gain: (points: string) => ` Meeting all of this control adds +${points} points.`,
    remediation: "Remediation steps",
    affected: "Affected resources",
    exemptRecommendation: "Request an exemption for this recommendation",
    notPolicy:
      "This does not come from a policy, so it cannot be exempted through a portal request.",
    openRecommendation: "Open this recommendation in the Azure portal",
    exemptNote:
      "For a recommendation you accept knowingly, you can request an exemption from inside it. A recommendation that is in both v1 and v2 of the Microsoft Cloud Security Benchmark is exempted from both at once.",
    effects: { deny: "Deny", audit: "Audit", fix: "Auto-fix" },
    unknown: "Unknown",
    complianceLoading: "Loading the compliance state",
    noncompliant: (count: number) => `Policy noncompliance (${count})`,
    noncompliantNote:
      "Grouped by assignment. “Deny” means that creating the same thing again is blocked. “Audit” means that it is only recorded, not blocked. Items from the Microsoft Cloud Security Benchmark are not listed here; they appear as recommendations on the Security tab.",
    noNoncompliant: "No noncompliance",
    exemptions: (count: number) => `Exemptions in effect (${count})`,
    exemptionsNote:
      "An exemption with an expiry date is removed after that date, and the policy applies again. One without an expiry date stays in effect until a request removes it.",
    noExemptions: "None.",
    message: "Message shown on a violation",
    referenceName: "Name to write in an exemption request to exempt only this policy:",
    assignmentName: "Assignment name to write in an exemption request:",
    requestExemption: "Request an exemption",
    notPlatform:
      "This was not assigned by the platform, so it cannot be exempted through a portal request.",
    categories: { waiver: "Accepted knowingly", mitigated: "Met another way" },
    name: "Name",
    target: "Target",
    reason: "Reason",
    expires: "Expires",
    mcsb: "Microsoft Cloud Security Benchmark (v1 and v2):",
    separator: ", ",
    policies: (policies: string) => ` (${policies})`,
    scope: (scope: string) => `Scope: ${scope}`,
    because: (category: string, reason: string) => `${category}. ${reason}`,
    none: "None",
    advisorLoading: "Loading recommendations",
    advisor: (count: number) => `Azure Advisor recommendations (${count})`,
    advisorNote:
      "Suggestions about cost, reliability, performance, and operations, with the highest impact first. Security suggestions are on the Security tab. The text is Azure's own, in English.",
    noAdvisor: "No recommendations",
    impact: "Impact",
    advisorMeta: (category: string, count: number) =>
      `${category} · ${count > 0 ? plural(count, "resource", "resources") : "Whole subscription"}`,
    solution: "Solution",
    learn: "Learn more (Microsoft Learn)",
  },
);

/** 点数。小数 1 桁まで。 */
function points(value: number) {
  return new Intl.NumberFormat(locale(), { maximumFractionDigits: 1 }).format(value);
}

/** 一度に並べるリソースの数。 */
const LISTED = 20;

// 重大度や影響の度合い。呼び方は TEXT.levels。
const LEVELS: Record<Severity, { tone: "danger" | "warn" | "neutral"; icon: LucideIcon }> = {
  high: { tone: "danger", icon: TriangleAlert },
  medium: { tone: "warn", icon: CircleAlert },
  low: { tone: "neutral", icon: Info },
};

/** 重大度や影響の札。`what` は、何の度合いか（「重大度」「影響」）。 */
export function SeverityBadge({ what, level }: { what: string; level: Severity }) {
  const text = useText(TEXT);
  const known = LEVELS[level] ? level : "low";
  const { tone, icon } = LEVELS[known];
  return (
    <Badge tone={tone} icon={icon}>
      {text.level(what, text.levels[known])}
    </Badge>
  );
}

/** セキュアスコアの推移。定期通知が、実行のたびに残した点数（Azure は、過去の点数を返さない）。 */
function ScoreTrend({ history }: { history: { date: string; score: number }[] }) {
  const text = useText(TEXT);
  const [table, setTable] = useState(false);
  const first = history[0];
  const last = history[history.length - 1];
  if (!first || !last) return null;
  const title = text.trendTitle;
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
              <th scope="col">{text.checkedOn}</th>
              <th scope="col">{text.score}</th>
            </tr>
          </thead>
          <tbody>
            {history.map((point) => (
              <tr key={point.date}>
                <th scope="row">{dayName(point.date)}</th>
                <td>{point.score}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Columns
          title={title}
          columns={history.map((point) => ({
            key: point.date,
            label: dayName(point.date),
            value: point.score,
          }))}
          format={(value) => `${value}%`}
          axis={(column, index) =>
            index === 0 || index === history.length - 1 ? column.label : ""
          }
        />
      )}
      <p className="figure__note">
        {text.trend(dayName(first.date), first.score, dayName(last.date), last.score)}
      </p>
    </figure>
  );
}

/** 開いて読む項目。見出しの行に、札、題、補足を並べる。 */
export function Finding({
  badge,
  title,
  meta,
  children,
}: {
  badge: ReactNode;
  title: string;
  meta: string;
  children: ReactNode;
}) {
  return (
    <li>
      <details className="finding">
        <summary>
          {badge}
          <span className="finding__title">{title}</span>
          <span className="finding__meta">{meta}</span>
        </summary>
        <div className="finding__body">{children}</div>
      </details>
    </li>
  );
}

/** Azure の文。「・」で始まる行は、箇条書きにまとめる。 */
export function Lines({ lines }: { lines: string[] }) {
  const blocks: { list: boolean; lines: string[] }[] = [];
  for (const line of lines) {
    const list = line.startsWith("・");
    const last = blocks[blocks.length - 1];
    if (last && last.list === list && list) last.lines.push(line);
    else blocks.push({ list, lines: [line] });
  }
  return (
    <>
      {blocks.map((block, index) =>
        block.list ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: 並びの変わらない文なので、位置を鍵にしてよい
          <ol key={index} className="finding__steps">
            {block.lines.map((line) => (
              <li key={line}>{line.slice(1)}</li>
            ))}
          </ol>
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: 並びの変わらない文なので、位置を鍵にしてよい
          <p key={index}>{block.lines[0]}</p>
        ),
      )}
    </>
  );
}

/** 該当するリソース。名前は、Azure ポータルの、そのリソースの画面へのリンク。 */
function Resources({ ids, total = ids.length }: { ids: string[]; total?: number }) {
  const text = useText(TEXT);
  if (ids.length === 0) return <p>{text.wholeSubscription}</p>;
  return (
    <>
      <ul className="resources">
        {ids.slice(0, LISTED).map((id) => {
          const { name, where } = resourceName(id);
          return (
            <li key={id}>
              <a
                href={`https://portal.azure.com/#@/resource${id}`}
                target="_blank"
                rel="noreferrer"
                title={id}
              >
                {name}
              </a>
              {where && <span className="resources__where">{where}</span>}
            </li>
          );
        })}
      </ul>
      {total > LISTED && <p className="finding__more">{text.more(total - LISTED)}</p>}
    </>
  );
}

export function Security({
  subscription,
  requestable,
}: {
  subscription: Subscription;
  /** 見ている人が、このサブスクリプションについて申請できるか。 */
  requestable: boolean;
}) {
  const text = useText(TEXT);
  const found = useFindings(subscription.id, "security");
  if (found.isPending) return <Loading label={text.securityLoading} />;
  if (found.isLoadingError)
    return <ErrorState error={found.error} onRetry={() => found.refetch()} />;
  const { score, controls, recommendations, history } = found.data;
  return (
    <>
      <section className="entry" aria-labelledby="score-title">
        <h2 className="entry__title" id="score-title">
          {text.secureScore}
        </h2>
        <p className="entry__note">{text.secureScoreNote}</p>
        <div className="entry__body">
          {score && score.percentage !== null ? (
            <ul className="tiles">
              <li>
                <Tile label={text.score} value={`${score.percentage}%`}>
                  <Meter value={score.percentage / 100} label={text.scoreLabel(score.percentage)} />
                  {text.points(points(score.current), points(score.max))}
                </Tile>
              </li>
            </ul>
          ) : (
            <p>{text.notScored}</p>
          )}
          {history.length > 1 && <ScoreTrend history={history} />}
          {controls.length > 0 && (
            <table className="plain stack">
              <caption className="visually-hidden">{text.controlsCaption}</caption>
              <thead>
                <tr>
                  <th scope="col">{text.control}</th>
                  <th scope="col">{text.controlPoints}</th>
                  <th scope="col">{text.unhealthy}</th>
                </tr>
              </thead>
              <tbody>
                {controls.map((control) => (
                  <tr key={control.name}>
                    <th scope="row" className="plain__wrap">
                      {control.name}
                    </th>
                    <td data-label={text.controlPoints}>
                      {text.ratio(points(control.current), points(control.max))}
                    </td>
                    <td data-label={text.unhealthy}>{text.count(control.unhealthy)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>

      <section className="entry" aria-labelledby="recommendations-title">
        <h2 className="entry__title" id="recommendations-title">
          {text.unmet(recommendations.length)}
        </h2>
        <p className="entry__note">{text.unmetNote}</p>
        <div className="entry__body">
          {recommendations.length === 0 ? (
            <Empty title={text.noUnmet} />
          ) : (
            <ul className="findings">
              {recommendations.map((item) => (
                <Finding
                  key={item.key}
                  badge={<SeverityBadge what={text.severity} level={item.severity} />}
                  title={item.title}
                  meta={text.resources(item.resources.length)}
                >
                  <Lines lines={item.description} />
                  {item.control && (
                    <p>
                      {text.controlOf(item.control)}
                      {item.gain > 0 && text.gain(points(item.gain))}
                    </p>
                  )}
                  <h3>{text.remediation}</h3>
                  <Lines lines={item.remediation} />
                  <h3>{text.affected}</h3>
                  <Resources ids={item.resources} />
                  {requestable && (
                    <p>
                      {item.mcsb ? (
                        <Link
                          to={`/requests/new/exemption?landing_zone=${encodeURIComponent(subscription.landing_zone)}&mcsb=${encodeURIComponent(item.mcsb)}`}
                        >
                          {text.exemptRecommendation}
                        </Link>
                      ) : (
                        text.notPolicy
                      )}
                    </p>
                  )}
                  {item.link && (
                    <p>
                      <a href={item.link} target="_blank" rel="noreferrer">
                        {text.openRecommendation}
                        <ArrowUpRight size={13} aria-hidden="true" />
                      </a>
                    </p>
                  )}
                </Finding>
              ))}
            </ul>
          )}
          {requestable && <p className="entry__note">{text.exemptNote}</p>}
        </div>
      </section>
    </>
  );
}

// ポリシーの効果。呼び方は TEXT.effects。
const EFFECTS: Record<
  string,
  { kind: "deny" | "audit" | "fix"; tone: "danger" | "warn" | "info"; icon: LucideIcon }
> = {
  deny: { kind: "deny", tone: "danger", icon: Ban },
  denyaction: { kind: "deny", tone: "danger", icon: Ban },
  audit: { kind: "audit", tone: "warn", icon: CircleAlert },
  auditifnotexists: { kind: "audit", tone: "warn", icon: CircleAlert },
  modify: { kind: "fix", tone: "info", icon: Wrench },
  deployifnotexists: { kind: "fix", tone: "info", icon: Wrench },
};

function EffectBadge({ effect }: { effect: string }) {
  const text = useText(TEXT);
  const found = EFFECTS[effect];
  if (!found) return <Badge>{effect || text.unknown}</Badge>;
  return (
    <Badge tone={found.tone} icon={found.icon}>
      {text.effects[found.kind]}
    </Badge>
  );
}

export function Compliance({
  subscription,
  requestable,
}: {
  subscription: Subscription;
  /** 見ている人が、このサブスクリプションについて申請できるか。 */
  requestable: boolean;
}) {
  const text = useText(TEXT);
  const found = useFindings(subscription.id, "compliance");
  if (found.isPending) return <Loading label={text.complianceLoading} />;
  if (found.isLoadingError)
    return <ErrorState error={found.error} onRetry={() => found.refetch()} />;
  const { groups, exemptions } = found.data;
  const total = groups.reduce((sum, group) => sum + group.items.length, 0);
  return (
    <>
      <section className="entry" aria-labelledby="noncompliant-title">
        <h2 className="entry__title" id="noncompliant-title">
          {text.noncompliant(total)}
        </h2>
        <p className="entry__note">{text.noncompliantNote}</p>
        <div className="entry__body">
          {groups.length === 0 ? (
            <Empty title={text.noNoncompliant} />
          ) : (
            groups.map((group) => (
              <Assignment
                key={group.name}
                group={group}
                landingZone={requestable ? subscription.landing_zone : ""}
              />
            ))
          )}
        </div>
      </section>

      <section className="entry" aria-labelledby="exemptions-title">
        <h2 className="entry__title" id="exemptions-title">
          {text.exemptions(exemptions.length)}
        </h2>
        <p className="entry__note">{text.exemptionsNote}</p>
        <div className="entry__body">
          {exemptions.length === 0 ? (
            <p>{text.noExemptions}</p>
          ) : (
            <Exemptions exemptions={exemptions} />
          )}
        </div>
      </section>
    </>
  );
}

/** 割り当て 1 つと、その中の非準拠。 */
function Assignment({ group, landingZone }: { group: ComplianceGroup; landingZone: string }) {
  const text = useText(TEXT);
  const id = useId();
  return (
    <section className="policy" aria-labelledby={id}>
      <h3 className="policy__title" id={id}>
        {group.title}
      </h3>
      {group.description && group.description !== group.title && (
        <p className="policy__about">{group.description}</p>
      )}
      <ul className="findings">
        {group.items.map((item) => (
          <Finding
            key={`${item.reference}|${item.title}`}
            badge={<EffectBadge effect={item.effect} />}
            title={item.title}
            meta={text.resources(item.total)}
          >
            {item.description && <p>{item.description}</p>}
            {item.message && (
              <>
                <h4>{text.message}</h4>
                <p className="quote">{item.message}</p>
              </>
            )}
            <h4>{text.affected}</h4>
            <Resources
              ids={item.resources.filter((resource) => resourceName(resource).where !== "")}
              total={item.total}
            />
            {group.exemptable && item.reference && (
              <p>
                {text.referenceName} <code>{item.reference}</code>
              </p>
            )}
          </Finding>
        ))}
      </ul>
      <p className="policy__exempt">
        {group.exemptable ? (
          <>
            {text.assignmentName} <code>{group.exemptable}</code>
            {landingZone && (
              <>
                {" "}
                <Link
                  to={`/requests/new/exemption?landing_zone=${encodeURIComponent(landingZone)}`}
                >
                  {text.requestExemption}
                </Link>
              </>
            )}
          </>
        ) : (
          text.notPlatform
        )}
      </p>
    </section>
  );
}

function Exemptions({ exemptions }: { exemptions: Exemption[] }) {
  const text = useText(TEXT);
  return (
    <table className="plain stack">
      <thead>
        <tr>
          <th scope="col">{text.name}</th>
          <th scope="col">{text.target}</th>
          <th scope="col">{text.reason}</th>
          <th scope="col">{text.expires}</th>
        </tr>
      </thead>
      <tbody>
        {exemptions.map((item) => (
          <tr key={item.name}>
            <th scope="row" className="mono">
              {item.name}
            </th>
            <td data-label={text.target}>
              {item.mcsb ? (
                <>
                  {text.mcsb} {(item.titles ?? item.mcsb).join(text.separator)}
                </>
              ) : (
                <code>{item.assignment}</code>
              )}
              {item.policies && text.policies(item.policies.join(text.separator))}
              {item.resource_group && (
                <>
                  <br />
                  {text.scope([item.resource_group, item.resource].filter(Boolean).join(" / "))}
                </>
              )}
            </td>
            <td data-label={text.reason}>
              {text.because(text.categories[item.category], item.reason)}
            </td>
            <td data-label={text.expires}>{item.expires ?? text.none}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Advisor({ subscription }: { subscription: Subscription }) {
  const text = useText(TEXT);
  const found = useFindings(subscription.id, "advisor");
  if (found.isPending) return <Loading label={text.advisorLoading} />;
  if (found.isLoadingError)
    return <ErrorState error={found.error} onRetry={() => found.refetch()} />;
  const { recommendations } = found.data;
  return (
    <section className="entry" aria-labelledby="advisor-title">
      <h2 className="entry__title" id="advisor-title">
        {text.advisor(recommendations.length)}
      </h2>
      <p className="entry__note">{text.advisorNote}</p>
      <div className="entry__body">
        {recommendations.length === 0 ? (
          <Empty title={text.noAdvisor} />
        ) : (
          <ul className="findings">
            {recommendations.map((item) => (
              <Finding
                key={`${item.category}|${item.problem}`}
                badge={<SeverityBadge what={text.impact} level={item.impact} />}
                title={item.problem}
                meta={text.advisorMeta(item.category, item.resources.length)}
              >
                <h3>{text.solution}</h3>
                <p>{item.solution}</p>
                <h3>{text.affected}</h3>
                <Resources ids={item.resources} />
                {item.learn && (
                  <p>
                    <a href={item.learn} target="_blank" rel="noreferrer">
                      {text.learn}
                      <ArrowUpRight size={13} aria-hidden="true" />
                    </a>
                  </p>
                )}
              </Finding>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
