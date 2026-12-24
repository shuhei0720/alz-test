// 基盤管理者の、基盤全体の推奨事項（FR-SEC-08）。すべてのサブスクリプションで出ている
// Defender for Cloud の推奨事項を、推奨事項ごとにまとめて出す。承知のうえで受け入れるものは、
// 基盤全体で除外する（申請。承認すると、基盤のパイプラインが適用する）。

import { ShieldOff } from "lucide-react";
import { Link } from "react-router";
import {
  type PlatformExemption,
  type PlatformRecommendation,
  type Session,
  usePlatformSecurity,
} from "../api";
import { Badge } from "../components/Badge";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, useText } from "../i18n";
import { Finding, Lines, SeverityBadge } from "./SubscriptionFindings";

const TEXT = defineText(
  {
    origins: {
      added: "管理者の申請",
      design: "基盤の設計",
      auto: "ALZ と重なる",
    },
    categories: {
      waiver: "承知のうえで受け入れる",
      mitigated: "別の方法で満たしている",
    } as Record<string, string>,
    adminsOnly: "基盤管理者だけが使えます",
    adminsOnlyBody: "この画面は、基盤管理者のためのものです。",
    admin: "管理",
    crumb: "推奨事項",
    title: "推奨事項（基盤全体）",
    intro:
      "すべてのサブスクリプションで出ている、Defender for Cloud の推奨事項です。承知のうえで受け入れるものは、基盤全体で除外できます。除外は申請になり、承認すると、基盤のパイプラインが Azure に適用します。払い出しごとに除外するものは、利用者が「ポリシーの適用除外」で申請します。",
    notDeployed: "基盤がデプロイされていません",
    notDeployedBody: "基盤をデプロイすると、推奨事項が出ます。",
    loading: "推奨事項を読み込んでいます",
    unmet: (count: number) => `満たしていない推奨事項（${count} 件）`,
    order: "重大度の高い順です。同じ重大度では、当たっているサブスクリプションの多いものが先です。",
    noUnmet: "満たしていない推奨事項はありません",
    severity: "重大度",
    counts: (subscriptions: number, resources: number) =>
      `サブスクリプション ${subscriptions} 件・リソース ${resources} 件`,
    affected: "当たっているサブスクリプション",
    exempt: "基盤全体で除外する",
    notPolicy: "ポリシーから出たものではないので、ポータルの申請では除外できません。",
    exemptions: (count: number) => `基盤全体の適用除外（${count} 件）`,
    exemptionsNote:
      "いま Azure に置いてあるものです。Microsoft Cloud Security Benchmark の v1 と v2 は、まとめて 1 つにしています。",
    noExemptions: "基盤全体の適用除外はありません",
    policies: (count: number) => `ポリシー ${count} 件`,
    category: "区分",
    reason: "理由",
    scope: "置いた場所",
    root: "基盤全体（最上位の管理グループ）",
    versions: "版",
    separator: "、",
    exempted: "除外しているポリシー",
    change: "基盤全体の適用除外を変える",
    changeNote:
      "申請で変えられるのは、管理者の申請で足したものだけです。ALZ と重なるものは、自動で除外しています。基盤の設計で除外したもの（基盤の別の仕組みで満たしているもの、廃止された機能など）は、リポジトリの config/policy.yaml にあり、変えるときは PR にします。",
  },
  {
    origins: {
      added: "Administrator request",
      design: "Platform design",
      auto: "Overlaps with ALZ",
    },
    categories: {
      waiver: "Accepted knowingly",
      mitigated: "Met another way",
    },
    adminsOnly: "Only platform administrators can use this",
    adminsOnlyBody: "This screen is for platform administrators.",
    admin: "Administration",
    crumb: "Recommendations",
    title: "Recommendations (whole platform)",
    intro:
      'Defender for Cloud recommendations from all subscriptions. Ones you accept knowingly can be exempted for the whole platform. An exemption is a request; once approved, the platform pipeline applies it to Azure. Exemptions for a single landing zone are requested by users with "Policy exemption".',
    notDeployed: "The platform is not deployed",
    notDeployedBody: "Recommendations appear once the platform is deployed.",
    loading: "Loading recommendations",
    unmet: (count: number) => `Unmet recommendations (${count})`,
    order:
      "Highest severity first. Within the same severity, the ones that affect more subscriptions come first.",
    noUnmet: "No unmet recommendations",
    severity: "Severity",
    counts: (subscriptions: number, resources: number) =>
      `${subscriptions} ${subscriptions === 1 ? "subscription" : "subscriptions"} · ${resources} ${resources === 1 ? "resource" : "resources"}`,
    affected: "Affected subscriptions",
    exempt: "Exempt for the whole platform",
    notPolicy: "This does not come from a policy, so it cannot be exempted with a portal request.",
    exemptions: (count: number) => `Exemptions for the whole platform (${count})`,
    exemptionsNote:
      "What is in Azure now. Versions v1 and v2 of the Microsoft Cloud Security Benchmark are shown together as one.",
    noExemptions: "No exemptions for the whole platform",
    policies: (count: number) => `${count} ${count === 1 ? "policy" : "policies"}`,
    category: "Category",
    reason: "Reason",
    scope: "Scope",
    root: "Whole platform (top-level management group)",
    versions: "Versions",
    separator: ", ",
    exempted: "Exempted policies",
    change: "Change exemptions for the whole platform",
    changeNote:
      "Only the ones added by administrator requests can be changed with a request. Ones that overlap with ALZ are exempted automatically. Ones exempted by the platform design (met by another mechanism of the platform, retired features and so on) are in config/policy.yaml in the repository, and are changed with a PR.",
  },
);

const ORIGINS: Record<PlatformExemption["origin"], "info" | "neutral" | "ok"> = {
  added: "info",
  design: "neutral",
  auto: "ok",
};

export function AdminRecommendations({ session }: { session: Session }) {
  const text = useText(TEXT);
  const admin = session.user.admin;
  const deployed = session.platform.deployed;
  const found = usePlatformSecurity(admin && deployed);

  if (!admin) {
    return (
      <Empty title={text.adminsOnly}>
        <p>{text.adminsOnlyBody}</p>
      </Empty>
    );
  }
  return (
    <>
      <header className="entry">
        <p className="entry__stamp">
          <Link to="/admin">{text.admin}</Link> › {text.crumb}
        </p>
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
        </div>
      </header>
      {!deployed ? (
        <Empty title={text.notDeployed}>
          <p>{text.notDeployedBody}</p>
        </Empty>
      ) : found.isPending ? (
        <Loading label={text.loading} rows={4} />
      ) : found.isLoadingError ? (
        <ErrorState error={found.error} onRetry={() => found.refetch()} />
      ) : (
        <>
          <Recommendations items={found.data.recommendations} />
          <Exemptions items={found.data.exemptions} />
        </>
      )}
    </>
  );
}

function Recommendations({ items }: { items: PlatformRecommendation[] }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="platform-recommendations-title">
      <h2 className="entry__title" id="platform-recommendations-title">
        {text.unmet(items.length)}
      </h2>
      <p className="entry__note">{text.order}</p>
      <div className="entry__body">
        {items.length === 0 ? (
          <Empty title={text.noUnmet} />
        ) : (
          <ul className="findings">
            {items.map((item) => (
              <Finding
                key={item.key}
                badge={<SeverityBadge what={text.severity} level={item.severity} />}
                title={item.title}
                meta={text.counts(item.subscriptions.length, item.resources)}
              >
                <Lines lines={item.description} />
                <h3>{text.affected}</h3>
                <ul className="resources">
                  {item.subscriptions.map((subscription) => (
                    <li key={subscription.id}>
                      <Link to={`/subscriptions/${subscription.id}?tab=security`}>
                        {subscription.name}
                      </Link>
                    </li>
                  ))}
                </ul>
                <p>
                  {item.mcsb ? (
                    <Link
                      className="button"
                      to={`/requests/new/benchmark?mcsb=${encodeURIComponent(item.mcsb)}`}
                    >
                      <ShieldOff size={15} aria-hidden="true" />
                      {text.exempt}
                    </Link>
                  ) : (
                    text.notPolicy
                  )}
                </p>
              </Finding>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function Exemptions({ items }: { items: PlatformExemption[] }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="platform-exemptions-title">
      <h2 className="entry__title" id="platform-exemptions-title">
        {text.exemptions(items.length)}
      </h2>
      <p className="entry__note">{text.exemptionsNote}</p>
      <div className="entry__body">
        {items.length === 0 ? (
          <Empty title={text.noExemptions} />
        ) : (
          <ul className="findings">
            {items.map((item) => (
              <Finding
                key={`${item.scope}/${item.name}`}
                badge={<Badge tone={ORIGINS[item.origin]}>{text.origins[item.origin]}</Badge>}
                title={item.name}
                meta={text.policies(item.policies.length)}
              >
                <dl className="kv">
                  <dt>{text.category}</dt>
                  <dd>{text.categories[item.category] ?? item.category}</dd>
                  <dt>{text.reason}</dt>
                  <dd>{item.reason}</dd>
                  <dt>{text.scope}</dt>
                  <dd>{item.scope === "root" ? text.root : item.scope}</dd>
                  <dt>{text.versions}</dt>
                  <dd>{item.versions.join(text.separator)}</dd>
                </dl>
                <h3>{text.exempted}</h3>
                <ul className="resources">
                  {item.policies.map((policy) => (
                    <li key={policy.id}>{policy.title}</li>
                  ))}
                </ul>
              </Finding>
            ))}
          </ul>
        )}
        <p className="steps__actions">
          <Link className="button" to="/requests/new/benchmark">
            {text.change}
          </Link>
        </p>
        <p className="entry__note">{text.changeNote}</p>
      </div>
    </section>
  );
}
