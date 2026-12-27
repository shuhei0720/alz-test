// チーム。一覧と、チーム 1 つの画面（メンバー、使えるサブスクリプション、アプリの登録、変更の履歴）。
// メンバーの追加と削除は、チームの管理者と基盤管理者が、申請なしで行う。
import { useQueryClient } from "@tanstack/react-query";
import { Crown, PenLine, Search, ShieldCheck, UserMinus, UserPlus, Users } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useParams } from "react-router";
import {
  ApiError,
  type Person,
  post,
  type Role,
  remove,
  type Team,
  useCandidates,
  useTeam,
  useTeamAi,
  useTeamData,
  useTeamDatabricks,
  useTeams,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Confirm } from "../components/Confirm";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, useText } from "../i18n";
import { when } from "./Requests";

const TEXT = defineText(
  {
    /** ユーザーでないメンバーの種類（Graph の @odata.type）。ポータルからは外せない */
    kinds: {
      group: "グループ",
      servicePrincipal: "アプリ",
      device: "デバイス",
      orgContact: "連絡先",
    } as Record<string, string>,
    roles: {
      owner: "所有者",
      contributor: "共同作成者",
      reader: "閲覧者",
    } as Record<Role, string>,
    you: {
      "team-admin": "チームの管理者",
      "platform-admin": "基盤管理者",
      member: "メンバー",
    },
    title: "チーム",
    intro:
      "チームは、Entra ID のセキュリティグループです。払い出しの権限をチームに付けると、メンバー全員に効きます。メンバーは、チームの管理者が、この画面から申請なしで足したり外したりできます。",
    requests: "チームを作ること、チームの管理者やアプリの登録を変えることは、申請で行います。",
    requestTeam: "チームの作成を申請する",
    loading: "チームを読み込んでいます",
    noTeams: "入っているチームは、まだありません",
    noTeamsBody: "チームに入るには、チームの管理者に頼んでください。",
    teams: "チーム",
    members: "メンバー",
    people: (count: number) => `${count} 人`,
    waiting: "グループの作成待ち",
    admins: "チームの管理者",
    subscriptions: "サブスクリプション",
    none: "なし",
    separator: "、",
    notFound: "チームが見つかりません",
    notFoundBody: "名前が違うか、このチームの管理者でもメンバーでもありません。",
    backToTeams: "チームの一覧へ戻る",
    name: "名前",
    group: "Entra ID のグループ",
    inParens: (value: string) => `（${value}）`,
    missing: " — Entra ID に見つかりません",
    yourRole: "あなたの立場",
    requestChange: "チームの変更を申請する",
    requestApplication: "アプリの登録を申請する",
    groupWaiting: "グループの作成を待っています",
    groupWaitingBody:
      "このチームの Entra ID のグループは、まだありません。チームを足した申請が適用されると、メンバーを足せるようになります。",
    membersNote: "。メンバーに、下の「使えるサブスクリプション」のロールが付きます。",
    noMembers: "メンバーは、まだいません。",
    signInName: "サインインの名前",
    actions: "操作",
    remove: "外す",
    removeWho: (name: string) => `${name} を外す`,
    removeTitle: (name: string) => `${name} をチームから外しますか`,
    removing: "外しています",
    removeBody:
      "このチームに付いているサブスクリプションのロールが、この人から外れます。Azure に反映されるまで、数分かかることがあります。",
    addFailed: "足せませんでした。",
    search: "メンバーに足す人を探す",
    searchLabel: "名前かサインインの名前",
    searchPlaceholder: "足す人の名前かサインインの名前（2 文字から）",
    searching: "探しています",
    nobody: "見つかりません。テナントにいない人は、下から申請してください。",
    found: "見つかった人",
    member: "メンバー",
    addWho: (name: string) => `${name} を足す`,
    adding: "足しています",
    add: "足す",
    account: (link: ReactNode) => (
      <>
        テナントにいない人は、{link}
        を申請します。承認されると、申請した人がはじめのパスワードを受け取り、その人はチームに入ります。
      </>
    ),
    accountLink: "アカウントの作成",
    grants: "使えるサブスクリプション",
    grantsNote: "払い出しの定義で、このチームにロールを付けているもの",
    noGrants: "まだありません。払い出しの「権限の付与」の申請で、チームを選ぶと付けられます。",
    landingZone: "払い出し",
    role: "ロール",
    ai: "AI",
    aiNote:
      "このチームが使えるモデルと、エージェントを作る場所。つなぐのは、社内のネットワークから",
    noAi: (link: ReactNode) => <>まだ使っていません。{link}を申請すると、使えるようになります。</>,
    aiLink: "「AI を使う」",
    aiShared: "会社で共有",
    aiDedicated: "専用",
    aiLimit: "月の費用の上限",
    dollars: (amount: number) => `${amount.toLocaleString("ja-JP")} 米ドル`,
    aiModels: "モデル",
    aiPortal: "人が使う画面",
    aiPortalNote: (link: ReactNode, project: string) => (
      <>
        {link} で、プロジェクト <span className="mono">{project}</span> を選ぶ
      </>
    ),
    aiProject: "プロジェクトの接続先",
    aiGateway: "アプリの接続先",
    aiRegistry: "コンテナーの置き場",
    aiWaiting: "作成を待っています",
    requestAi: "AI の使い方の変更を申請する",
    data: "データ",
    dataNote:
      "データをためて、加工し、レポートにする場所（Microsoft Fabric）。中に作るものは、チームのもの",
    noData: (link: ReactNode) => (
      <>まだ使っていません。{link}を申請すると、使えるようになります。</>
    ),
    dataLink: "「データを使う」",
    dataWorkspace: "ワークスペース",
    dataWorkspaceNote: (link: ReactNode) => (
      <>{link} に会社のアカウントでサインインし、この名前のワークスペースを開く</>
    ),
    dataCapacity: "容量",
    dataHours: "動く時間",
    dataAlways: "いつも",
    dataWeekdays: (start: number, stop: number) => `平日の ${start} 時から ${stop} 時まで`,
    databricks: "Databricks",
    databricksNote:
      "ノートブックと SQL で、大きなデータを加工し、分析し、機械学習のモデルを作る場所。データの場所に置いたものは、チームのもの",
    databricksLink: "「Databricks を使う」",
    databricksPlace: "使う画面",
    databricksOpen: "ワークスペースを開く",
    databricksCatalog: "データの場所（カタログ）",
    databricksSql: "SQL の計算",
    databricksSqlNote: (size: string) => `大きさは ${size}。使うと動き、5 分使わないと止まる`,
    dataStates: {
      active: "動いています",
      paused: "止まっています",
      waiting: "作成を待っています",
      changing: "切り替えの途中です",
    },
    applications: "アプリの登録",
    applicationsNote:
      "シークレットのないアプリの登録。足す、変えるのは申請（チームの管理者と基盤管理者）",
    noApplications: "ありません。",
    clientId: "クライアント ID",
    notCreated: "まだ作られていません",
    credentials: "アプリとして動けるもの",
    redirects: "サインインの後に戻る URL",
    history: "メンバーの変更の履歴",
    historyNote: "このポータルで行ったもの。新しい順",
    noHistory: "まだありません。",
    when: "いつ",
    who: "だれが",
    what: "何を",
    added: (person: string) => `${person} を足した`,
    removed: (person: string) => `${person} を外した`,
  },
  {
    kinds: {
      group: "Group",
      servicePrincipal: "App",
      device: "Device",
      orgContact: "Contact",
    },
    roles: {
      owner: "Owner",
      contributor: "Contributor",
      reader: "Reader",
    },
    you: {
      "team-admin": "Team administrator",
      "platform-admin": "Platform administrator",
      member: "Member",
    },
    title: "Teams",
    intro:
      "A team is an Entra ID security group. Permissions for a landing zone given to a team apply to all of its members. Team administrators add and remove members on this screen, without a request.",
    requests:
      "Creating a team, and changing its team administrators or app registrations, are done with requests.",
    requestTeam: "Request a team",
    loading: "Loading teams",
    noTeams: "You are not in any team yet",
    noTeamsBody: "To join a team, ask its team administrator.",
    teams: "Teams",
    members: "Members",
    people: (count: number) => `${count} ${count === 1 ? "person" : "people"}`,
    waiting: "Waiting for the group to be created",
    admins: "Team administrators",
    subscriptions: "Subscriptions",
    none: "None",
    separator: ", ",
    notFound: "Team not found",
    notFoundBody:
      "The name is wrong, or you are neither an administrator nor a member of this team.",
    backToTeams: "Back to teams",
    name: "Name",
    group: "Entra ID group",
    inParens: (value: string) => ` (${value})`,
    missing: " — not found in Entra ID",
    yourRole: "Your role",
    requestChange: "Request a change to the team",
    requestApplication: "Request an app registration",
    groupWaiting: "Waiting for the group to be created",
    groupWaitingBody:
      "The Entra ID group of this team does not exist yet. Members can be added once the request that added the team is applied.",
    membersNote: '. Members get the roles in "Subscriptions you can use" below.',
    noMembers: "No members yet.",
    signInName: "Sign-in name",
    actions: "Actions",
    remove: "Remove",
    removeWho: (name: string) => `Remove ${name}`,
    removeTitle: (name: string) => `Remove ${name} from the team?`,
    removing: "Removing",
    removeBody:
      "This person loses the subscription roles given to this team. It can take a few minutes for Azure to reflect this.",
    addFailed: "Could not add.",
    search: "Find people to add as members",
    searchLabel: "Name or sign-in name",
    searchPlaceholder: "Name or sign-in name of the person to add (2 characters or more)",
    searching: "Searching",
    nobody: "Not found. For people who are not in the tenant, request below.",
    found: "People found",
    member: "Member",
    addWho: (name: string) => `Add ${name}`,
    adding: "Adding",
    add: "Add",
    account: (link: ReactNode) => (
      <>
        For people who are not in the tenant, request {link}. Once it is approved, the requester
        receives the initial password, and the person joins the team.
      </>
    ),
    accountLink: "an account",
    grants: "Subscriptions you can use",
    grantsNote: "Landing zone definitions that give this team a role",
    noGrants:
      'None yet. They are added by choosing the team in a "Grant access" request for a landing zone.',
    landingZone: "Landing zone",
    role: "Role",
    ai: "AI",
    aiNote:
      "Models this team can use, and the place to build agents. Connect from the company network",
    noAi: (link: ReactNode) => <>Not used yet. Request {link} to start using it.</>,
    aiLink: '"Use AI"',
    aiShared: "Shared in the company",
    aiDedicated: "Dedicated",
    aiLimit: "Monthly cost limit",
    dollars: (amount: number) => `${amount.toLocaleString("en-US")} US dollars`,
    aiModels: "Models",
    aiPortal: "Screen for people",
    aiPortalNote: (link: ReactNode, project: string) => (
      <>
        In {link}, choose the project <span className="mono">{project}</span>
      </>
    ),
    aiProject: "Project endpoint",
    aiGateway: "Endpoint for apps",
    aiRegistry: "Container registry",
    aiWaiting: "Waiting to be created",
    requestAi: "Request a change to how the team uses AI",
    data: "Data",
    dataNote:
      "The place to store data, transform it and build reports (Microsoft Fabric). What you create inside belongs to the team",
    noData: (link: ReactNode) => <>Not used yet. Request {link} to start using it.</>,
    dataLink: '"Use data"',
    dataWorkspace: "Workspace",
    dataWorkspaceNote: (link: ReactNode) => (
      <>Sign in to {link} with your company account and open the workspace with this name</>
    ),
    dataCapacity: "Capacity",
    dataHours: "Running hours",
    dataAlways: "Always",
    databricks: "Databricks",
    databricksNote:
      "The place to process and analyze large data and build machine learning models with notebooks and SQL. What you put in the place for data belongs to the team",
    databricksLink: '"Use Databricks"',
    databricksPlace: "Where to work",
    databricksOpen: "Open the workspace",
    databricksCatalog: "Place for data (catalog)",
    databricksSql: "SQL compute",
    databricksSqlNote: (size: string) =>
      `Size ${size}. It starts when you use it and stops after 5 minutes without use`,
    dataWeekdays: (start: number, stop: number) =>
      `Weekdays from ${start}:00 to ${stop}:00 (Japan time)`,
    dataStates: {
      active: "Running",
      paused: "Paused",
      waiting: "Waiting to be created",
      changing: "Switching",
    },
    applications: "App registrations",
    applicationsNote:
      "App registrations without secrets. Adding and changing them is done with requests (team administrators and platform administrators)",
    noApplications: "None.",
    clientId: "Client ID",
    notCreated: "Not created yet",
    credentials: "What can act as the app",
    redirects: "Redirect URLs after sign-in",
    history: "History of member changes",
    historyNote: "Changes made in this portal, newest first",
    noHistory: "None yet.",
    when: "When",
    who: "Who",
    what: "What",
    added: (person: string) => `Added ${person}`,
    removed: (person: string) => `Removed ${person}`,
  },
);

function YouBadge({ you }: { you: Team["you"] }) {
  const text = useText(TEXT);
  return (
    <Badge tone={you === "member" ? "neutral" : "info"} icon={you === "member" ? Users : Crown}>
      {text.you[you]}
    </Badge>
  );
}

export function TeamsPage() {
  const text = useText(TEXT);
  const teams = useTeams();
  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.intro}</p>
          <p>{text.requests}</p>
        </div>
        <p className="entry__foot">
          <Link to="/requests/new/team">
            <PenLine size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
            {text.requestTeam}
          </Link>
        </p>
      </header>
      {teams.isPending ? (
        <Loading label={text.loading} />
      ) : teams.isLoadingError ? (
        <ErrorState error={teams.error} onRetry={() => teams.refetch()} />
      ) : teams.data.length === 0 ? (
        <Empty title={text.noTeams}>
          <p>{text.noTeamsBody}</p>
        </Empty>
      ) : (
        <ul className="grid" aria-label={text.teams}>
          {teams.data.map((team) => (
            <li key={team.name}>
              <TeamCard team={team} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function TeamCard({ team }: { team: Team }) {
  const text = useText(TEXT);
  return (
    <article className="card" aria-label={team.display_name}>
      <div className="card__head">
        <div style={{ minWidth: 0 }}>
          <h2 className="card__title">
            <Link to={`/teams/${team.name}`}>{team.display_name}</Link>
          </h2>
          <p className="card__meta">{team.description || team.name}</p>
        </div>
        <YouBadge you={team.you} />
      </div>
      <dl className="kv">
        <dt>{text.members}</dt>
        <dd>{team.group_id ? text.people(team.members.length) : text.waiting}</dd>
        <dt>{text.admins}</dt>
        <dd>{team.admins.map((person) => person.name).join(text.separator)}</dd>
        <dt>{text.subscriptions}</dt>
        <dd>
          {team.grants.length === 0
            ? text.none
            : team.grants.map((grant) => grant.display_name).join(text.separator)}
        </dd>
      </dl>
    </article>
  );
}

export function TeamPage() {
  const text = useText(TEXT);
  const { name = "" } = useParams();
  const team = useTeam(name);

  if (team.isPending) return <Loading label={text.loading} />;
  if (team.isLoadingError) {
    if (team.error instanceof ApiError && team.error.status === 404) {
      return (
        <Empty title={text.notFound}>
          <p>{text.notFoundBody}</p>
          <p>
            <Link className="button" to="/teams">
              {text.backToTeams}
            </Link>
          </p>
        </Empty>
      );
    }
    return <ErrorState error={team.error} onRetry={() => team.refetch()} />;
  }
  const found = team.data;
  return (
    <>
      <p className="crumbs">
        <Link to="/teams">{text.title}</Link> › {found.display_name}
      </p>
      <header className="entry">
        <h1 className="entry__title">{found.display_name}</h1>
        <div className="entry__body">
          {found.description && <p>{found.description}</p>}
          <dl className="kv">
            <dt>{text.name}</dt>
            <dd className="mono">{found.name}</dd>
            <dt>{text.group}</dt>
            <dd className="mono">{found.group_name}</dd>
            <dt>{text.admins}</dt>
            <dd>
              {found.admins.map((person) => (
                <span key={person.upn} style={{ display: "block" }}>
                  {person.name}
                  {person.upn !== person.name && (
                    <span className="muted">{text.inParens(person.upn)}</span>
                  )}
                  {!person.id && <span className="muted">{text.missing}</span>}
                </span>
              ))}
            </dd>
            <dt>{text.yourRole}</dt>
            <dd>
              <YouBadge you={found.you} />
            </dd>
          </dl>
        </div>
        {found.manageable && (
          <p className="entry__foot">
            <Link to={`/requests/new/team_change?team=${encodeURIComponent(found.name)}`}>
              <PenLine size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
              {text.requestChange}
            </Link>
            <Link to={`/requests/new/application?team=${encodeURIComponent(found.name)}`}>
              <PenLine size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
              {text.requestApplication}
            </Link>
          </p>
        )}
      </header>

      {!found.group_id && (
        <Callout tone="warn" title={text.groupWaiting}>
          <p>{text.groupWaitingBody}</p>
        </Callout>
      )}

      <Members team={found} />
      <Grants team={found} />
      <Ai team={found} />
      <Data team={found} />
      <Databricks team={found} />
      <Applications team={found} />
      <History team={found} />
    </>
  );
}

function Members({ team }: { team: Team }) {
  const text = useText(TEXT);
  const client = useQueryClient();
  const [leaving, setLeaving] = useState<Person | null>(null);
  const changed = (next: Team) => {
    client.setQueryData(["teams", team.name], next);
    client.invalidateQueries({ queryKey: ["teams"], exact: true });
  };
  return (
    <section className="entry" aria-labelledby="members-title">
      <h2 className="entry__title" id="members-title">
        {text.members}
      </h2>
      <p className="entry__note">
        {team.group_id ? text.people(team.members.length) : text.waiting}
        {text.membersNote}
      </p>
      <div className="entry__body">
        {team.manageable && team.group_id && <AddMember team={team} onAdded={changed} />}
        {team.members.length === 0 ? (
          <p>{text.noMembers}</p>
        ) : (
          <table className="plain stack" aria-label={text.members}>
            <thead>
              <tr>
                <th scope="col">{text.name}</th>
                <th scope="col">{text.signInName}</th>
                {team.manageable && (
                  <th scope="col">
                    <span className="visually-hidden">{text.actions}</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {team.members.map((person) => (
                <tr key={person.id}>
                  <th scope="row" className="plain__wrap">
                    {person.name}
                    {person.kind !== "user" && (
                      <span className="muted">
                        {text.inParens(text.kinds[person.kind] ?? person.kind)}
                      </span>
                    )}
                  </th>
                  <td data-label={text.signInName} className="mono">
                    {person.upn || "—"}
                  </td>
                  {team.manageable && (
                    <td data-label={text.actions}>
                      {person.kind === "user" && (
                        <button
                          type="button"
                          className="button button--ghost"
                          onClick={() => setLeaving(person)}
                          aria-label={text.removeWho(person.name)}
                        >
                          <UserMinus size={15} aria-hidden="true" />
                          {text.remove}
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {leaving && (
        <Confirm
          title={text.removeTitle(leaving.name)}
          submit={text.remove}
          busyLabel={text.removing}
          danger
          onSubmit={async () => {
            changed(
              await remove<Team>(
                `/api/teams/${encodeURIComponent(team.name)}/members/${leaving.id}`,
              ),
            );
            setLeaving(null);
          }}
          onClose={() => setLeaving(null)}
        >
          <p>{text.removeBody}</p>
        </Confirm>
      )}
    </section>
  );
}

function AddMember({ team, onAdded }: { team: Team; onAdded: (team: Team) => void }) {
  const words = useText(TEXT);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const candidates = useCandidates(team.name, text);
  const members = new Set(team.members.map((person) => person.id));

  const add = async (person: Person) => {
    setBusy(person.id);
    setError("");
    try {
      onAdded(await post<Team>(`/api/teams/${encodeURIComponent(team.name)}/members`, person));
      setText("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : words.addFailed);
    } finally {
      setBusy("");
    }
  };
  const searched = text.trim().length >= 2;
  return (
    <search className="team-search" aria-label={words.search}>
      <label className="field">
        <Search size={15} aria-hidden="true" className="field__icon" />
        <span className="visually-hidden">{words.searchLabel}</span>
        <input
          type="search"
          value={text}
          placeholder={words.searchPlaceholder}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      {error && (
        <p role="alert" className="form__error">
          {error}
        </p>
      )}
      {searched &&
        (candidates.isPending ? (
          <p className="muted">{words.searching}</p>
        ) : candidates.isLoadingError ? (
          <p role="alert" className="form__error">
            {candidates.error.message}
          </p>
        ) : candidates.data.length === 0 ? (
          <p className="muted">{words.nobody}</p>
        ) : (
          <ul className="team-search__results" aria-label={words.found}>
            {candidates.data.map((person) => (
              <li key={person.id}>
                <span>
                  {person.name} <span className="muted mono">{person.upn}</span>
                </span>
                {members.has(person.id) ? (
                  <Badge tone="ok" icon={ShieldCheck}>
                    {words.member}
                  </Badge>
                ) : (
                  <button
                    type="button"
                    className="button"
                    disabled={busy !== ""}
                    onClick={() => add(person)}
                    aria-label={words.addWho(person.name)}
                  >
                    <UserPlus size={15} aria-hidden="true" />
                    {busy === person.id ? words.adding : words.add}
                  </button>
                )}
              </li>
            ))}
          </ul>
        ))}
      <p className="muted">
        {words.account(
          <Link to={`/requests/new/account?team=${encodeURIComponent(team.name)}`}>
            {words.accountLink}
          </Link>,
        )}
      </p>
    </search>
  );
}

function Grants({ team }: { team: Team }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="grants-title">
      <h2 className="entry__title" id="grants-title">
        {text.grants}
      </h2>
      <p className="entry__note">{text.grantsNote}</p>
      <div className="entry__body">
        {team.grants.length === 0 ? (
          <p>{text.noGrants}</p>
        ) : (
          <table className="plain stack" aria-label={text.grants}>
            <thead>
              <tr>
                <th scope="col">{text.landingZone}</th>
                <th scope="col">{text.role}</th>
              </tr>
            </thead>
            <tbody>
              {team.grants.map((grant) => (
                <tr key={`${grant.landing_zone}/${grant.role}`}>
                  <th scope="row" className="plain__wrap">
                    {grant.display_name}
                  </th>
                  <td data-label={text.role}>{text.roles[grant.role]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}

/** チームが使える AI と、つなぐ先。 */
function Ai({ team }: { team: Team }) {
  const text = useText(TEXT);
  const ai = useTeamAi(team.name);
  const request = `/requests/new/team_ai?team=${encodeURIComponent(team.name)}`;
  return (
    <section className="entry" aria-labelledby="ai-title">
      <h2 className="entry__title" id="ai-title">
        {text.ai}
      </h2>
      <p className="entry__note">{text.aiNote}</p>
      <div className="entry__body">
        {ai.isPending ? (
          <Loading label={text.loading} />
        ) : ai.isLoadingError ? (
          <ErrorState error={ai.error} onRetry={() => ai.refetch()} />
        ) : ai.data.length === 0 ? (
          <p>{text.noAi(<Link to={request}>{text.aiLink}</Link>)}</p>
        ) : (
          ai.data.map((place) => (
            <article key={place.landing_zone} className="card" aria-label={place.display_name}>
              <h3 className="card__title">
                {place.display_name}{" "}
                <Badge tone="neutral">{place.shared ? text.aiShared : text.aiDedicated}</Badge>
              </h3>
              <dl className="kv">
                <dt>{text.aiLimit}</dt>
                <dd>{text.dollars(place.monthly_limit_usd)}</dd>
                <dt>{text.aiModels}</dt>
                <dd className="mono">{place.models.join(text.separator)}</dd>
                <dt>{text.aiPortal}</dt>
                <dd>
                  {text.aiPortalNote(
                    <a href="https://ai.azure.com" target="_blank" rel="noreferrer">
                      Microsoft Foundry
                    </a>,
                    team.name,
                  )}
                </dd>
                <dt>{text.aiProject}</dt>
                <Address value={place.project} />
                {place.gateway !== null && (
                  <>
                    <dt>{text.aiGateway}</dt>
                    <Address value={place.gateway} />
                  </>
                )}
                {place.registry !== null && (
                  <>
                    <dt>{text.aiRegistry}</dt>
                    <Address value={place.registry} />
                  </>
                )}
              </dl>
            </article>
          ))
        )}
      </div>
      {team.manageable && (ai.data ?? []).some((place) => place.shared) && (
        <p className="entry__foot">
          <Link to={request}>
            <PenLine size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />{" "}
            {text.requestAi}
          </Link>
        </p>
      )}
    </section>
  );
}

/** チームが使えるデータの一式と、そのワークスペース。 */
function Data({ team }: { team: Team }) {
  const text = useText(TEXT);
  const data = useTeamData(team.name);
  return (
    <section className="entry" aria-labelledby="data-title">
      <h2 className="entry__title" id="data-title">
        {text.data}
      </h2>
      <p className="entry__note">{text.dataNote}</p>
      <div className="entry__body">
        {data.isPending ? (
          <Loading label={text.loading} />
        ) : data.isLoadingError ? (
          <ErrorState error={data.error} onRetry={() => data.refetch()} />
        ) : data.data.length === 0 ? (
          <p>
            {text.noData(
              <Link to={`/requests/new/team_data?team=${encodeURIComponent(team.name)}`}>
                {text.dataLink}
              </Link>,
            )}
          </p>
        ) : (
          data.data.map((place) => (
            <article key={place.landing_zone} className="card" aria-label={place.display_name}>
              <h3 className="card__title">
                {place.display_name}{" "}
                <Badge tone="neutral">{place.shared ? text.aiShared : text.aiDedicated}</Badge>{" "}
                <Badge tone={place.state === "active" ? "ok" : "neutral"}>
                  {text.dataStates[place.state]}
                </Badge>
              </h3>
              <dl className="kv">
                <dt>{text.dataWorkspace}</dt>
                <dd>
                  <span className="mono">{place.workspace}</span>
                  <br />
                  {text.dataWorkspaceNote(
                    <a href="https://app.fabric.microsoft.com" target="_blank" rel="noreferrer">
                      Microsoft Fabric
                    </a>,
                  )}
                </dd>
                <dt>{text.dataCapacity}</dt>
                <dd className="mono">{place.capacity}</dd>
                <dt>{text.dataHours}</dt>
                <dd>{place.hours ? text.dataWeekdays(...place.hours) : text.dataAlways}</dd>
              </dl>
            </article>
          ))
        )}
      </div>
    </section>
  );
}

/** チームが使える Databricks と、その入口。 */
function Databricks({ team }: { team: Team }) {
  const text = useText(TEXT);
  const databricks = useTeamDatabricks(team.name);
  return (
    <section className="entry" aria-labelledby="databricks-title">
      <h2 className="entry__title" id="databricks-title">
        {text.databricks}
      </h2>
      <p className="entry__note">{text.databricksNote}</p>
      <div className="entry__body">
        {databricks.isPending ? (
          <Loading label={text.loading} />
        ) : databricks.isLoadingError ? (
          <ErrorState error={databricks.error} onRetry={() => databricks.refetch()} />
        ) : databricks.data.length === 0 ? (
          <p>
            {text.noData(
              <Link to={`/requests/new/team_databricks?team=${encodeURIComponent(team.name)}`}>
                {text.databricksLink}
              </Link>,
            )}
          </p>
        ) : (
          databricks.data.map((place) => (
            <article key={place.landing_zone} className="card" aria-label={place.display_name}>
              <h3 className="card__title">
                {place.display_name}{" "}
                <Badge tone="neutral">{place.shared ? text.aiShared : text.aiDedicated}</Badge>
              </h3>
              <dl className="kv">
                <dt>{text.databricksPlace}</dt>
                {place.url ? (
                  <dd>
                    <a href={place.url} target="_blank" rel="noreferrer">
                      {text.databricksOpen}
                    </a>
                  </dd>
                ) : (
                  <dd className="muted">{text.aiWaiting}</dd>
                )}
                <dt>{text.databricksCatalog}</dt>
                <dd className="mono">{place.catalog}</dd>
                <dt>{text.databricksSql}</dt>
                <dd>
                  <span className="mono">{place.warehouse}</span>
                  <br />
                  {text.databricksSqlNote(place.sql_size)}
                </dd>
              </dl>
            </article>
          ))
        )}
      </div>
    </section>
  );
}

/** つなぐ先。まだ作られていなければ、そう知らせる。 */
function Address({ value }: { value: string }) {
  const text = useText(TEXT);
  return value ? (
    <dd className="mono" style={{ overflowWrap: "anywhere" }}>
      {value}
    </dd>
  ) : (
    <dd className="muted">{text.aiWaiting}</dd>
  );
}

function Applications({ team }: { team: Team }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="applications-title">
      <h2 className="entry__title" id="applications-title">
        {text.applications}
      </h2>
      <p className="entry__note">{text.applicationsNote}</p>
      <div className="entry__body">
        {team.applications.length === 0 ? (
          <p>{text.noApplications}</p>
        ) : (
          team.applications.map((application) => (
            <article key={application.name} className="card" aria-label={application.display_name}>
              <h3 className="card__title">{application.display_name}</h3>
              <dl className="kv">
                <dt>{text.name}</dt>
                <dd className="mono">{application.name}</dd>
                <dt>{text.clientId}</dt>
                <dd className="mono">{application.client_id || text.notCreated}</dd>
                <dt>{text.credentials}</dt>
                <dd>
                  {application.credentials.length === 0
                    ? text.none
                    : application.credentials.map((item) => (
                        <span key={item} style={{ display: "block" }}>
                          {item}
                        </span>
                      ))}
                </dd>
                {application.redirect_uris.length > 0 && (
                  <>
                    <dt>{text.redirects}</dt>
                    <dd className="mono">
                      {application.redirect_uris.map((uri) => (
                        <span key={uri} style={{ display: "block", overflowWrap: "anywhere" }}>
                          {uri}
                        </span>
                      ))}
                    </dd>
                  </>
                )}
              </dl>
            </article>
          ))
        )}
      </div>
    </section>
  );
}

function History({ team }: { team: Team }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="history-title">
      <h2 className="entry__title" id="history-title">
        {text.history}
      </h2>
      <p className="entry__note">{text.historyNote}</p>
      <div className="entry__body">
        {team.history.length === 0 ? (
          <p>{text.noHistory}</p>
        ) : (
          <table className="plain stack" aria-label={text.history}>
            <thead>
              <tr>
                <th scope="col">{text.when}</th>
                <th scope="col">{text.who}</th>
                <th scope="col">{text.what}</th>
              </tr>
            </thead>
            <tbody>
              {team.history.map((change) => (
                <tr key={`${change.at}/${change.person}/${change.action}`}>
                  <th scope="row">{when(change.at)}</th>
                  <td data-label={text.who}>{change.who}</td>
                  <td data-label={text.what} className="plain__wrap">
                    {change.action === "added"
                      ? text.added(change.person)
                      : text.removed(change.person)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
