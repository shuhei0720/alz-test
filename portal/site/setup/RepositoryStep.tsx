// リポジトリをつなぐ。ひな形から作り、GitHub App を作って入れ、使うリポジトリを選ぶ。選ぶと、作業が始まる。
import { useQuery } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { TEMPLATE } from "../../src/template";
import { installUrl, type Repository, repositories } from "./github";
import { StillRunning, session, type View } from "./session";

// 作業の準備は、ふつう 1〜2 分。これを過ぎても始まらなければ、待つだけでは進まないかもしれない。
const LATE_MS = 5 * 60_000;

const TEXT = defineText(
  {
    connected: "つないだリポジトリ: ",
    preparing:
      "GitHub Actions で、作業の準備をしています（1〜2 分）。このまま待つと、次へ進みます。",
    late: "作業が、まだ始まりません",
    lateBody: (link: ReactNode) => (
      <>
        GitHub Actions が混んでいるか、このリポジトリで Actions が止められています。{link}{" "}
        を開いて、「Setup」の実行があるかを確かめてください。黄色い印（順番待ち）なら、そのまま待ちます。実行が無いか、赤い印なら、下のボタンで始め直してください。
      </>
    ),
    lateLink: "リポジトリの Actions（GitHub）",
    create: "1. あなたのリポジトリを作る",
    createBody:
      "この基盤のひな形から、あなたの GitHub に、リポジトリを作ります。もう作ってあれば、次へ進んでください。",
    createButton: "GitHub でリポジトリを作る",
    visibility: "公開（Public）と非公開（Private）",
    visibilityBody:
      "GitHub の無料のプランでは、公開（Public）を選んでください。「main」の保護と、デプロイの前の承認は、非公開のリポジトリでは有料のプランが要ります。公開すると、設定のファイル（サブスクリプションの ID、通知先のメールアドレスなど）は、誰でも読めます。",
    app: "2. GitHub App を作る",
    appBody:
      "ポータルが、申請をプルリクエストにし、デプロイを始めるのに使います。GitHub の画面で、緑のボタンを押すだけです。",
    owner: "リポジトリの持ち主",
    personal: "個人",
    organization: "組織（Organization）",
    organizationName: "組織の名前",
    appButton: "GitHub App を作る",
    appDone: (slug: string) => `作りました（${slug}）。`,
    appAgain: "作り直す",
    receiving: "GitHub App を受け取っています",
    install: "3. GitHub App を、リポジトリに入れる",
    installBody:
      "GitHub の画面で「Only select repositories」を選び、作ったリポジトリだけを選んで「Install」を押します。",
    installButton: "GitHub で入れる",
    choose: "4. 使うリポジトリを選ぶ",
    chooseBody:
      "選ぶと、そのリポジトリの GitHub Actions で、初期設定の作業が始まります。Azure にサインインするのも、設定を書くのも、この作業です。",
    none: "まだ、どのリポジトリにも入っていません。",
    use: (name: string) => `${name} を使う`,
    again: "もう一度始める",
    busy: "始めています",
    active: "このリポジトリで、前に始めた「Setup」が、まだ動いています。",
    activeOpen: "動いているものを見る（GitHub）",
    replace: "止めて、始め直す",
    failed: "できませんでした。",
    refresh: "もう一度確かめる",
  },
  {
    connected: "Connected repository: ",
    preparing:
      "Getting ready on GitHub Actions (1 to 2 minutes). Wait here, and the page moves on by itself.",
    late: "The work has not started yet",
    lateBody: (link: ReactNode) => (
      <>
        GitHub Actions is busy, or Actions is turned off in this repository. Open {link} and check
        whether there is a Setup run. If it has a yellow mark (queued), keep waiting. If there is no
        run, or it has a red mark, start again with the button below.
      </>
    ),
    lateLink: "Actions of the repository (GitHub)",
    create: "1. Create your repository",
    createBody:
      "Create a repository in your GitHub account from the template of this platform. If you already have one, move on.",
    createButton: "Create the repository on GitHub",
    visibility: "Public or private",
    visibilityBody:
      "On GitHub's free plan, choose Public. Protecting the main branch and approvals before a deployment need a paid plan in a private repository. In a public repository, anyone can read the configuration files (subscription IDs, notification email addresses, and so on).",
    app: "2. Create a GitHub App",
    appBody:
      "The portal uses it to turn requests into pull requests and to start deployments. Just choose the green button on GitHub.",
    owner: "Owner of the repository",
    personal: "Personal account",
    organization: "Organization",
    organizationName: "Organization name",
    appButton: "Create the GitHub App",
    appDone: (slug: string) => `Created (${slug}).`,
    appAgain: "Create another",
    receiving: "Receiving the GitHub App",
    install: "3. Install the GitHub App on the repository",
    installBody:
      "On GitHub, choose Only select repositories, select only the repository you created, and choose Install.",
    installButton: "Install on GitHub",
    choose: "4. Choose the repository",
    chooseBody:
      "The setup starts in GitHub Actions of the repository you choose. It is what signs in to Azure and writes the settings.",
    none: "It is not installed on any repository yet.",
    use: (name: string) => `Use ${name}`,
    again: "Start again",
    busy: "Starting",
    active: "An earlier Setup run is still active in this repository.",
    activeOpen: "Open that run (GitHub)",
    replace: "Stop it and start again",
    failed: "Could not do this.",
    refresh: "Check again",
  },
);

export function RepositoryStep({ view }: { view: View }) {
  const text = useText(TEXT);
  const { app, repository, work } = view;
  if (app && repository && work !== "none") {
    return (
      <>
        <p>
          {text.connected}
          <a href={`https://github.com/${repository.name}`} target="_blank" rel="noreferrer">
            {repository.name}
          </a>
        </p>
        {work === "ended" ? (
          <Start choices={[repository]} label={() => text.again} />
        ) : (
          !view.state?.connected && <Preparing repository={repository} />
        )}
      </>
    );
  }
  const [owner = "", name = ""] = TEMPLATE.split("/");
  const create = new URLSearchParams({
    template_owner: owner,
    template_name: name,
    name,
    visibility: "public",
  });
  return (
    <>
      <section>
        <h3>{text.create}</h3>
        <p>{text.createBody}</p>
        <Callout title={text.visibility}>
          <p>{text.visibilityBody}</p>
        </Callout>
        <p className="steps__actions">
          <a
            className={app ? "button button--ghost" : "button"}
            href={`https://github.com/new?${create}`}
            target="_blank"
            rel="noreferrer"
          >
            {text.createButton}
          </a>
        </p>
      </section>
      <section>
        <h3>{text.app}</h3>
        {view.problem && (
          <p role="alert" className="form__error">
            {view.problem}
          </p>
        )}
        {view.loading ? (
          <p role="status">{text.receiving}</p>
        ) : app ? (
          <p className="steps__actions">
            <span>{text.appDone(app.slug)}</span>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => session.forgetApp()}
            >
              {text.appAgain}
            </button>
          </p>
        ) : (
          <>
            <p>{text.appBody}</p>
            <CreateApp />
          </>
        )}
      </section>
      {app && (
        <>
          <section>
            <h3>{text.install}</h3>
            <p>{text.installBody}</p>
            <p className="steps__actions">
              <a className="button" href={installUrl(app)}>
                {text.installButton}
              </a>
            </p>
          </section>
          <section>
            <h3>{text.choose}</h3>
            <p>{text.chooseBody}</p>
            <Choose view={view} />
          </section>
        </>
      )}
    </>
  );
}

/** GitHub へ、App の設定をフォームで送る。GitHub の画面へ移る。 */
function CreateApp() {
  const text = useText(TEXT);
  const [organization, setOrganization] = useState<string | null>(null);

  const start = (event: FormEvent) => {
    event.preventDefault();
    session.createApp(organization?.trim() ?? "");
  };

  return (
    <form className="form" onSubmit={start}>
      <fieldset className="form__group">
        <legend className="form__legend">{text.owner}</legend>
        <div className="form__choices">
          <label className="form__check">
            <input
              type="radio"
              name="owner"
              checked={organization === null}
              onChange={() => setOrganization(null)}
            />
            {text.personal}
          </label>
          <label className="form__check">
            <input
              type="radio"
              name="owner"
              checked={organization !== null}
              onChange={() => setOrganization("")}
            />
            {text.organization}
          </label>
        </div>
        {organization !== null && (
          <label className="form__field">
            <span className="form__label">{text.organizationName}</span>
            <span className="form__input">
              <input
                value={organization}
                required
                maxLength={39}
                onChange={(event) => setOrganization(event.target.value)}
              />
            </span>
          </label>
        )}
      </fieldset>
      <p className="steps__actions">
        <button type="submit" className="button">
          {text.appButton}
        </button>
      </p>
    </form>
  );
}

function Choose({ view }: { view: View }) {
  const text = useText(TEXT);
  const { app } = view;
  const found = useQuery({
    queryKey: ["repositories", app?.id],
    queryFn: () => (app ? repositories(app) : []),
  });
  return (
    <>
      {found.isSuccess && found.data.length === 0 && <p>{text.none}</p>}
      <Start choices={found.data ?? []} label={(repository) => text.use(repository.name)} />
      <p className="steps__actions">
        <button
          type="button"
          className="button button--ghost"
          disabled={found.isFetching}
          onClick={() => void found.refetch()}
        >
          {text.refresh}
        </button>
      </p>
      {found.error && (
        <p role="alert" className="form__error">
          {found.error.message}
        </p>
      )}
    </>
  );
}

/** 作業を始めるボタン。前の作業が動いていれば、止めるかを聞く。 */
/** 作業の準備を待つ。長く始まらないときは、確かめる場所と、始め直すボタンを出す。 */
function Preparing({ repository }: { repository: Repository }) {
  const text = useText(TEXT);
  const [late, setLate] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setLate(true), LATE_MS);
    return () => window.clearTimeout(timer);
  }, []);
  if (!late) return <p role="status">{text.preparing}</p>;
  return (
    <div role="alert">
      <Callout tone="warn" title={text.late}>
        <p>
          {text.lateBody(
            <a
              href={`https://github.com/${repository.name}/actions/workflows/setup.yaml`}
              target="_blank"
              rel="noreferrer"
            >
              {text.lateLink}
            </a>,
          )}
        </p>
        <Start choices={[repository]} label={() => text.again} />
      </Callout>
    </div>
  );
}

function Start({
  choices,
  label,
}: {
  choices: Repository[];
  label: (repository: Repository) => string;
}) {
  const text = useText(TEXT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [active, setActive] = useState<{ repository: Repository; url: string }>();

  const start = async (repository: Repository, replace = false) => {
    setBusy(true);
    setError("");
    try {
      await session.start(repository, replace);
    } catch (failure) {
      if (failure instanceof StillRunning) setActive({ repository, url: failure.url });
      else setError(failure instanceof Error ? failure.message : text.failed);
    }
    setBusy(false);
  };

  if (active) {
    return (
      <Callout tone="warn" title={text.active}>
        <p className="steps__actions">
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void start(active.repository, true)}
          >
            {busy ? text.busy : text.replace}
          </button>
          <a href={active.url} target="_blank" rel="noreferrer">
            {text.activeOpen}
          </a>
        </p>
        {error && <p className="form__error">{error}</p>}
      </Callout>
    );
  }
  return (
    <>
      <p className="steps__actions">
        {choices.map((repository) => (
          <button
            key={repository.id}
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void start(repository)}
          >
            {busy ? text.busy : label(repository)}
          </button>
        ))}
      </p>
      {error && (
        <p role="alert" className="form__error">
          {error}
        </p>
      )}
    </>
  );
}
