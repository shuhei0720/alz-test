// 基盤管理者の画面。基盤のデプロイと削除、基盤の設定、推奨事項、調査、定期通知、Entra ID のログ、
// エージェントの利用状況、ひな形の更新、初期設定（GitHub との連携）。

import { ArrowUpRight, Blocks, ShieldCheck, SlidersHorizontal } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Session } from "../api";
import { Empty } from "../components/States";
import { defineText, useText } from "../i18n";
import { SITE_URL, TEMPLATE } from "../template";
import { AgentStatsSection, InvestigateSection } from "./AdminAgents";
import { EntraLogsSection } from "./AdminEntraLogs";
import { NotificationsSection } from "./AdminNotifications";
import { PlatformSection } from "./AdminPlatform";
import { SetupSection } from "./AdminSetup";

const TEXT = defineText(
  {
    adminsOnly: "基盤管理者だけが使えます",
    adminsOnlyBody: "この画面は、基盤管理者のためのものです。",
    home: "ホームへ戻る",
    title: "管理",
    intro:
      "基盤管理者のための画面です。基盤のデプロイと削除を起動し、進み具合を確かめられます。基盤の設定、基盤全体の推奨事項、調査のエージェント、定期通知、Entra ID のログ、エージェントの利用状況も、ここから扱います。",
    learn: (link: ReactNode) => (
      <>基盤の仕組み、設定、そう決めた理由、コードは、{link}で、章を追って学べます。</>
    ),
    learnLink: "基盤管理者の学習資料",
    recommendations: "推奨事項",
    recommendationsNote:
      "すべてのサブスクリプションで出ている、Defender for Cloud の推奨事項と、基盤全体の適用除外",
    recommendationsBody:
      "推奨事項を、サブスクリプションをまたいでまとめて見られます。承知のうえで受け入れるものは、基盤全体で除外できます（申請になります）。",
    seeRecommendations: "推奨事項を見る",
    settings: "基盤の設定",
    settingsNote:
      "リージョンとアドレス空間、予算、通知先、定期通知、共通タグ、基盤の構成（プロファイルと部品の切り替え）",
    settingsBody:
      "基盤全体の設定は、申請として変えます。検査に通ったあと、承認すると、基盤のパイプラインが Azure に適用します。基盤をデプロイする前にも、変えられます（決めてから、デプロイする）。",
    changeSettings: "基盤の設定を変える",
    changeToggles: "基盤の構成を変える",
    changeReservations: "アドレスの予約を変える",
    togglesBody:
      "基盤の構成では、プロファイル（free、production）を選び、部品を置くか、どの SKU にするかを、項目ごとに変えられます。費用のかかる項目には、何に費用がかかるかが出ます。",
    seeded:
      "最上位の管理グループ、テナント、基盤用のサブスクリプション、リポジトリは、初期設定（種まき）で決めるもので、ここからは変えられません。変えるときは、リポジトリの config/platform.yaml を変えて、種まきをやり直します。主リージョンも、種まきの後は変えられません。",
    update: "ひな形の更新",
    updateNote: (template: string) =>
      `ひな形（${template}）の新しい版の直しを、このリポジトリに取り込む`,
    updateBody:
      "開いた画面で、GitHub のボタンを 2 回押すと、直しを入れたブランチが、このリポジトリに置かれます。続けて、GitHub でプル リクエストを作り、検査と plan を見てから、マージします。config/ の、ここで決めた設定は、書き換えません。",
    updateWhy:
      "ポータルには、コードやワークフローを書き換える権限を持たせていません。そのため、取り込みは、ポータルの外の画面で、その場限りの GitHub App を使ってします。",
    takeUpdate: "ひな形の直しを取り込む",
  },
  {
    adminsOnly: "Only platform administrators can use this",
    adminsOnlyBody: "This screen is for platform administrators.",
    home: "Back to home",
    title: "Administration",
    intro:
      "The screen for platform administrators. Start deploying or destroying the platform and follow the progress. Platform settings, recommendations for the whole platform, the investigation agent, scheduled notifications, Entra ID logs and agent usage are also handled here.",
    learn: (link: ReactNode) => (
      <>
        How the platform works, how it is configured, why it was decided that way, and its code can
        be learned chapter by chapter in the {link}.
      </>
    ),
    learnLink: "platform administrator course",
    recommendations: "Recommendations",
    recommendationsNote:
      "Defender for Cloud recommendations from all subscriptions, and exemptions for the whole platform",
    recommendationsBody:
      "See recommendations across all subscriptions in one place. Ones you accept knowingly can be exempted for the whole platform (this is a request).",
    seeRecommendations: "See recommendations",
    settings: "Platform settings",
    settingsNote:
      "Regions and address spaces, budgets, notification contacts, scheduled notifications, common tags, platform configuration (profile and toggles)",
    settingsBody:
      "Settings for the whole platform are changed with a request. Once it passes the checks and is approved, the platform pipeline applies it to Azure. They can also be changed before the platform is deployed (decide first, then deploy).",
    changeSettings: "Change platform settings",
    changeToggles: "Change platform configuration",
    changeReservations: "Change address reservations",
    togglesBody:
      "In the platform configuration, choose a profile (free, production), then change for each toggle whether a part is deployed and which SKU it uses. Toggles that cost money show what the cost is for.",
    seeded:
      "The top-level management group, tenant, platform subscriptions and repository are decided in the initial setup (seeding) and cannot be changed here. To change them, change config/platform.yaml in the repository and seed again. The primary region also cannot be changed after seeding.",
    update: "Template updates",
    updateNote: (template: string) =>
      `Take the changes of the new version of the template (${template}) into this repository`,
    updateBody:
      "On the page that opens, choose two buttons on GitHub, and a branch with the changes is placed in this repository. Then open a pull request on GitHub, look at the checks and the plan, and merge it. The settings decided here under config/ are not rewritten.",
    updateWhy:
      "The portal is not allowed to rewrite code or workflows. So the update is done on a page outside the portal, with a GitHub App that is used once.",
    takeUpdate: "Take in the template's changes",
  },
);

export function Admin({ session }: { session: Session }) {
  const text = useText(TEXT);
  if (!session.user.admin) {
    return (
      <Empty title={text.adminsOnly}>
        <p>{text.adminsOnlyBody}</p>
        <p>
          <Link className="button" to="/">
            {text.home}
          </Link>
        </p>
      </Empty>
    );
  }
  const { platform } = session;
  // 初期設定が済むまでは、それを先に出す。済んだら、ふだん使う、基盤のデプロイと削除を先に出す。
  const ready = platform.github_app === "installed" && platform.main_protected !== false;
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
          <p>{text.learn(<Link to="/learn">{text.learnLink}</Link>)}</p>
        </div>
      </header>
      {!ready && <SetupSection platform={platform} />}
      <PlatformSection platform={platform} />
      <SettingsSection />
      <RecommendationsSection />
      <InvestigateSection />
      <NotificationsSection deployed={platform.deployed} />
      <EntraLogsSection deployed={platform.deployed} />
      <AgentStatsSection />
      <UpdateSection repository={platform.repository} />
      {ready && <SetupSection platform={platform} />}
    </>
  );
}

/** ひな形の直しの取り込み。するのは、公開の紹介ページの画面（FR-SET-07）。 */
function UpdateSection({ repository }: { repository: string }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="update-title">
      <h2 className="entry__title" id="update-title">
        {text.update}
      </h2>
      <p className="entry__note">{text.updateNote(TEMPLATE)}</p>
      <div className="entry__body">
        <p>{text.updateBody}</p>
        <p className="steps__actions">
          <a
            className="button"
            href={`${SITE_URL}update.html#${repository}`}
            target="_blank"
            rel="noreferrer"
          >
            {text.takeUpdate}
            <ArrowUpRight size={15} aria-hidden="true" />
          </a>
        </p>
        <p className="entry__note">{text.updateWhy}</p>
      </div>
    </section>
  );
}

/** 基盤全体の推奨事項。見るのは別の画面、除外するのは申請（FR-SEC-08）。 */
function RecommendationsSection() {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="recommendations-title">
      <h2 className="entry__title" id="recommendations-title">
        {text.recommendations}
      </h2>
      <p className="entry__note">{text.recommendationsNote}</p>
      <div className="entry__body">
        <p>{text.recommendationsBody}</p>
        <p className="steps__actions">
          <Link className="button" to="/admin/recommendations">
            <ShieldCheck size={15} aria-hidden="true" />
            {text.seeRecommendations}
          </Link>
        </p>
      </div>
    </section>
  );
}

/** 基盤の設定。変えるのは、申請として（検査、承認、パイプラインでの適用は、ほかの申請と同じ）。 */
function SettingsSection() {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="settings-title">
      <h2 className="entry__title" id="settings-title">
        {text.settings}
      </h2>
      <p className="entry__note">{text.settingsNote}</p>
      <div className="entry__body">
        <p>{text.settingsBody}</p>
        <p className="steps__actions">
          <Link className="button" to="/requests/new/settings">
            <SlidersHorizontal size={15} aria-hidden="true" />
            {text.changeSettings}
          </Link>
          <Link className="button" to="/requests/new/toggles">
            <Blocks size={15} aria-hidden="true" />
            {text.changeToggles}
          </Link>
          <Link className="button button--ghost" to="/requests/new/reservation">
            {text.changeReservations}
          </Link>
        </p>
        <p>{text.togglesBody}</p>
        <p className="entry__note">{text.seeded}</p>
      </div>
    </section>
  );
}
