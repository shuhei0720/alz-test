// 管理の画面の、初期設定（GitHub App を作って、リポジトリにインストールする）。

import { useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, Check, Download, RotateCw } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import ruleset from "../../../.github/rulesets/main.json?url&no-inline";
import { post, type Registration, type Session, type Setup, useSetup } from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { ErrorState, Loading } from "../components/States";
import { defineText, useText } from "../i18n";
import { SITE_URL } from "../template";

const TEXT = defineText(
  {
    title: "初期設定",
    note: "GitHub との連携。はじめに 1 回だけ行います",
    created: "GitHub App を作りました",
    createdBody: "続けて、下の 2 つ目の手順で、リポジトリにインストールしてください。",
    notCreated: "GitHub App を作れませんでした",
    stateBody:
      "この画面から始めた操作ではないか、始めてから 1 時間を過ぎています。GitHub に App ができていたら削除して、はじめからやり直してください。",
    owner: "GitHub App の持ち主が、リポジトリの持ち主と違います",
    ownerBody: (owner: string) =>
      `App は、リポジトリの持ち主（${owner}）のものとして作ります。GitHub で、いま作った App を削除してから、${owner} としてサインインして、やり直してください。`,
    vault: "GitHub App の鍵を、キーコンテナーに取り込めませんでした",
    vaultBody: (link: ReactNode) => (
      <>
        鍵は、どこにも残っていません。GitHub で、いま作った App
        を削除してから、やり直してください。繰り返すときは、{link}
        の「うまくいかないとき」を見てください。
      </>
    ),
    setupLink: "初期設定の手順",
    refused:
      "GitHub が、作成を受け付けませんでした。GitHub に App ができていたら削除して、はじめからやり直してください。",
    loading: "初期設定の状態を確かめています",
    checking: "確かめています",
    again: "確かめ直す",
    unknown: "いまは、初期設定の状態を確かめられません",
    unknownBody:
      "キーコンテナーか GitHub に、つながりません。少し待って、確かめ直してください。ポータルをデプロイした直後は、権限が効くまで数分かかることがあります。",
    lost: "GitHub に、App が見つかりません",
    lostBody: (slug: string) =>
      `鍵はキーコンテナーにありますが、GitHub の側で App（${slug}）が削除されています。1 つ目の手順から、作り直してください。`,
    unprotected: "main が保護されていません",
    unprotectedBody:
      "申請と、基盤のデプロイは使えます。ただし、ポータルが乗っ取られたときの守りが、まだ効いていません。3 つ目の手順を済ませてください。",
    done: "初期設定は済んでいます",
    doneBody: (app: ReactNode, repository: string) => (
      <>
        ポータルは、GitHub App（{app}）として、{repository} を操作します。
      </>
    ),
    step1: "GitHub App を作る",
    step1Body:
      "ポータルは、GitHub App として、申請を PR にし、基盤のデプロイと削除を起動します。App に与える権限は、次のものだけです。ワークフローのファイルを変える権限は、与えません。",
    step1Key:
      "App の秘密鍵は、キーコンテナーに取り込みます。取り込んだ鍵は、ポータルも、人も、取り出せません。ポータルは、署名だけを依頼します。",
    step1Start:
      "下のボタンを押すと、GitHub の画面が開きます。名前を確かめて「Create GitHub App」を押すと、この画面に戻ります。",
    step2: "App をリポジトリにインストールする",
    step2Body: (slug: string, repository: string) =>
      `作った App（${slug}）を、${repository} にインストールします。GitHub の画面で「Only select repositories」を選び、${repository} だけを選んでください。インストールすると、この画面に戻ります。`,
    step2NotYet: "まだ、インストールを確かめられていません。",
    step2Wait: (repository: string) =>
      `インストールした直後は、少し時間がかかることがあります。「確かめ直す」を押してください。変わらないときは、インストール先に ${repository} を選んだかを確かめてください。`,
    install: "GitHub でインストールする",
    afterStep1: "1 つ目の手順が済むと、進められます。",
    installed: (repository: string) => `${repository} にインストールされています。`,
    step3: "main を保護する",
    afterStep2: "2 つ目の手順が済むと、進められます。",
    protected: "main に入れるには、PR と、検査（Static checks）の合格が要ります。",
    step3Body:
      "ポータルが関わった変更は、払い出しとチームの定義と、基盤の設定のほかを変えていると、検査（Static checks）が失敗します。この守りは、main に入れる前に、PR と、この検査の合格を必須にして、はじめて効きます。",
    step3Admins:
      "下のボタンから開く画面で、GitHub のボタンを 2 回押すと、設定できます。リポジトリの管理者が行ってください。ポータルには、設定を変える権限を与えていません（乗っ取られたポータルに、外させないため）。",
    protect: "main を保護する",
    step3Again: "終わったら、この画面に戻り、「確かめ直す」を押します。",
    step3Hand: "自分で設定するとき",
    step3Save: (file: ReactNode) => (
      <>「ルールのファイルを保存する」を押します。{file} が、この端末に保存されます。</>
    ),
    save: "ルールのファイルを保存する",
    step3Import:
      "「GitHub のルールの画面を開く」を押します。「New ruleset」→「Import a ruleset」で、保存したファイルを選び、いちばん下の「Create」を押します。",
    step3Back: "この画面に戻り、「確かめ直す」を押します。",
    step3Unknown: "いまは、設定を確かめられません。",
    step3UnknownBody: "少し待って、「確かめ直す」を押してください。",
    rules: "GitHub のルールの画面を開く",
    details: (link: ReactNode) => <>くわしい手順は、{link}にあります。</>,
    doneBadge: "済み",
    access: { read: "読み取り", write: "読み書き" },
    permission: "権限",
    scope: "範囲",
    purpose: "使い道",
    startFailed: "始められませんでした。",
    create: "GitHub で App を作る",
  },
  {
    title: "Initial setup",
    note: "Connecting to GitHub. Done only once, at the start",
    created: "The GitHub App was created",
    createdBody: "Next, install it on the repository in the second step below.",
    notCreated: "Could not create the GitHub App",
    stateBody:
      "This was not started from this screen, or more than 1 hour has passed since it started. If the App was created on GitHub, delete it and start again from the beginning.",
    owner: "The owner of the GitHub App is not the owner of the repository",
    ownerBody: (owner: string) =>
      `The App is created as belonging to the owner of the repository (${owner}). On GitHub, delete the App you just created, then sign in as ${owner} and try again.`,
    vault: "Could not import the key of the GitHub App into the key vault",
    vaultBody: (link: ReactNode) => (
      <>
        The key is not kept anywhere. On GitHub, delete the App you just created, then try again. If
        it happens again, see "When it does not work" in {link}.
      </>
    ),
    setupLink: "Initial setup procedure",
    refused:
      "GitHub did not accept the creation. If the App was created on GitHub, delete it and start again from the beginning.",
    loading: "Checking the state of the initial setup",
    checking: "Checking",
    again: "Check again",
    unknown: "The state of the initial setup cannot be checked right now",
    unknownBody:
      "Cannot connect to the key vault or GitHub. Wait a little, then check again. Right after the portal is deployed, it can take a few minutes for permissions to take effect.",
    lost: "The App is not found on GitHub",
    lostBody: (slug: string) =>
      `The key is in the key vault, but the App (${slug}) was deleted on GitHub. Create it again from the first step.`,
    unprotected: "main is not protected",
    unprotectedBody:
      "Requests and platform deployment work. But the protection against a compromised portal is not in effect yet. Finish the third step.",
    done: "The initial setup is done",
    doneBody: (app: ReactNode, repository: string) => (
      <>
        The portal works on {repository} as a GitHub App ({app}).
      </>
    ),
    step1: "Create a GitHub App",
    step1Body:
      "As a GitHub App, the portal turns requests into PRs and starts deploying and destroying the platform. The App gets only the permissions below. It gets no permission to change workflow files.",
    step1Key:
      "The private key of the App is imported into the key vault. Neither the portal nor any person can take an imported key out. The portal only asks for signatures.",
    step1Start:
      'Press the button below to open GitHub. Check the name and press "Create GitHub App" to come back to this screen.',
    step2: "Install the App on the repository",
    step2Body: (slug: string, repository: string) =>
      `Install the App you created (${slug}) on ${repository}. On GitHub, choose "Only select repositories" and select only ${repository}. After installing, you come back to this screen.`,
    step2NotYet: "The installation is not confirmed yet.",
    step2Wait: (repository: string) =>
      `Right after installing, it can take a little time. Press "Check again". If nothing changes, check that you chose ${repository} as the installation target.`,
    install: "Install on GitHub",
    afterStep1: "Available once the first step is done.",
    installed: (repository: string) => `Installed on ${repository}.`,
    step3: "Protect main",
    afterStep2: "Available once the second step is done.",
    protected: "Changes to main need a PR and passing checks (Static checks).",
    step3Body:
      "If a change made through the portal changes anything other than landing zone and team definitions and the platform settings, the checks (Static checks) fail. This protection takes effect only when a PR and passing these checks are required before anything goes into main.",
    step3Admins:
      "The button below opens a page where two buttons on GitHub set this up. A repository administrator has to do it. The portal has no permission to change the setting (so that a compromised portal cannot remove it).",
    protect: "Protect main",
    step3Again: 'When it is done, come back to this screen and press "Check again".',
    step3Hand: "To set it up by hand",
    step3Save: (file: ReactNode) => (
      <>Press "Save the rules file". {file} is saved on this device.</>
    ),
    save: "Save the rules file",
    step3Import:
      'Press "Open the GitHub rules page". Under "New ruleset" → "Import a ruleset", select the saved file, then press "Create" at the bottom.',
    step3Back: 'Come back to this screen and press "Check again".',
    step3Unknown: "The setting cannot be checked right now.",
    step3UnknownBody: 'Wait a little, then press "Check again".',
    rules: "Open the GitHub rules page",
    details: (link: ReactNode) => <>The detailed steps are in {link}.</>,
    doneBadge: "Done",
    access: { read: "Read", write: "Read and write" },
    permission: "Permission",
    scope: "Access",
    purpose: "Used for",
    startFailed: "Could not start.",
    create: "Create the App on GitHub",
  },
);

export function SetupSection({ platform }: { platform: Session["platform"] }) {
  const text = useText(TEXT);
  return (
    <>
      <Returned repository={platform.repository} />
      <section className="entry" aria-labelledby="setup-title">
        <h2 className="entry__title" id="setup-title">
          {text.title}
        </h2>
        <p className="entry__note">{text.note}</p>
        <div className="entry__body">
          <SetupSteps platform={platform} />
        </div>
      </section>
    </>
  );
}

/** GitHub から戻ってきたときの知らせ。結果は、URL の `setup` に入っている。 */
function Returned({ repository }: { repository: string }) {
  const text = useText(TEXT);
  const [params] = useSearchParams();
  const owner = repository.split("/")[0];
  switch (params.get("setup")) {
    case null:
      return null;
    case "created":
      return (
        <Callout title={text.created}>
          <p>{text.createdBody}</p>
        </Callout>
      );
    case "state":
      return (
        <Callout tone="danger" title={text.notCreated}>
          <p>{text.stateBody}</p>
        </Callout>
      );
    case "owner":
      return (
        <Callout tone="danger" title={text.owner}>
          <p>{text.ownerBody(owner ?? "")}</p>
        </Callout>
      );
    case "vault":
      return (
        <Callout tone="danger" title={text.vault}>
          <p>{text.vaultBody(<Link to="/docs/OPS-001">{text.setupLink}</Link>)}</p>
        </Callout>
      );
    default:
      return (
        <Callout tone="danger" title={text.notCreated}>
          <p>{text.refused}</p>
        </Callout>
      );
  }
}

function SetupSteps({ platform }: { platform: Session["platform"] }) {
  const text = useText(TEXT);
  const { repository } = platform;
  const setup = useSetup();
  const [params] = useSearchParams();
  const client = useQueryClient();

  // ここで確かめ直した結果が、枠（ホームやメニュー）の持っている状態と違えば、枠も読み直す。
  const found = setup.data?.state;
  const known = platform.github_app;
  const guarded = setup.data?.protected;
  const knownGuarded = platform.main_protected;
  useEffect(() => {
    const differs = (found && found !== known) || (guarded != null && guarded !== knownGuarded);
    if (differs) client.invalidateQueries({ queryKey: ["session"] });
  }, [found, known, guarded, knownGuarded, client]);

  if (setup.isPending) return <Loading label={text.loading} rows={2} />;
  if (setup.isLoadingError)
    return <ErrorState error={setup.error} onRetry={() => setup.refetch()} />;

  const { state, slug, app_url, install_url, rules_url } = setup.data;
  const installed = state === "installed";
  const again = (
    <button type="button" className="button button--ghost" onClick={() => setup.refetch()}>
      <RotateCw size={15} aria-hidden="true" />
      {setup.isFetching ? text.checking : text.again}
    </button>
  );

  if (state === "unknown") {
    return (
      <Callout tone="warn" title={text.unknown}>
        <p>{text.unknownBody}</p>
        <p>{again}</p>
      </Callout>
    );
  }

  const created = state === "created" || state === "installed";
  return (
    <>
      {state === "lost" && (
        <Callout tone="danger" title={text.lost}>
          <p>{text.lostBody(slug)}</p>
        </Callout>
      )}
      {installed && setup.data.protected === false && (
        <Callout tone="warn" title={text.unprotected}>
          <p>{text.unprotectedBody}</p>
        </Callout>
      )}
      {installed && setup.data.protected !== false && (
        <Callout title={text.done}>
          <p>
            {text.doneBody(
              <a href={app_url} target="_blank" rel="noreferrer">
                {slug}
              </a>,
              repository,
            )}
          </p>
        </Callout>
      )}
      <ol className="steps">
        <Step number={1} title={text.step1} done={created}>
          <p>{text.step1Body}</p>
          <Permissions permissions={setup.data.permissions} />
          <p>{text.step1Key}</p>
          {!created && (
            <>
              <p>{text.step1Start}</p>
              <CreateApp />
            </>
          )}
        </Step>
        <Step number={2} title={text.step2} done={state === "installed"} waiting={!created}>
          {state === "created" && (
            <>
              <p>{text.step2Body(slug, repository)}</p>
              {params.has("setup_action") && (
                <p>
                  <strong>{text.step2NotYet}</strong>
                  {text.step2Wait(repository)}
                </p>
              )}
              <p className="steps__actions">
                <a className="button" href={install_url}>
                  {text.install}
                  <ArrowUpRight size={15} aria-hidden="true" />
                </a>
                {again}
              </p>
            </>
          )}
          {!created && <p>{text.afterStep1}</p>}
          {state === "installed" && <p>{text.installed(repository)}</p>}
        </Step>
        <Step
          number={3}
          title={text.step3}
          done={installed && setup.data.protected === true}
          waiting={!installed}
        >
          {!installed && <p>{text.afterStep2}</p>}
          {installed && setup.data.protected === true && <p>{text.protected}</p>}
          {installed && setup.data.protected !== true && (
            <>
              <p>{text.step3Body}</p>
              <p>{text.step3Admins}</p>
              <p>{text.step3Again}</p>
              {setup.data.protected === null && (
                <p>
                  <strong>{text.step3Unknown}</strong>
                  {text.step3UnknownBody}
                </p>
              )}
              <p className="steps__actions">
                <a
                  className="button"
                  href={`${SITE_URL}protect.html#${repository}`}
                  target="_blank"
                  rel="noreferrer"
                >
                  {text.protect}
                  <ArrowUpRight size={15} aria-hidden="true" />
                </a>
                {again}
              </p>
              <details>
                <summary>{text.step3Hand}</summary>
                <ol>
                  <li>{text.step3Save(<code>main.json</code>)}</li>
                  <li>{text.step3Import}</li>
                  <li>{text.step3Back}</li>
                </ol>
                <p className="steps__actions">
                  <a className="button button--ghost" href={ruleset} download="main.json">
                    {text.save}
                    <Download size={15} aria-hidden="true" />
                  </a>
                  <a
                    className="button button--ghost"
                    href={rules_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {text.rules}
                    <ArrowUpRight size={15} aria-hidden="true" />
                  </a>
                </p>
              </details>
              <p>{text.details(<Link to="/docs/OPS-001">{text.setupLink}</Link>)}</p>
            </>
          )}
        </Step>
      </ol>
    </>
  );
}

function Step({
  number,
  title,
  done,
  waiting = false,
  children,
}: {
  number: number;
  title: string;
  done: boolean;
  waiting?: boolean;
  children: ReactNode;
}) {
  const text = useText(TEXT);
  return (
    <li className="steps__item" data-state={done ? "done" : waiting ? "waiting" : "now"}>
      <span className="steps__number" aria-hidden="true">
        {number}
      </span>
      <h3 className="steps__title">
        {title}
        {done && (
          <Badge tone="ok" icon={Check}>
            {text.doneBadge}
          </Badge>
        )}
      </h3>
      <div className="steps__body">{children}</div>
    </li>
  );
}

function Permissions({ permissions }: { permissions: Setup["permissions"] }) {
  const text = useText(TEXT);
  return (
    <table className="plain stack">
      <thead>
        <tr>
          <th scope="col">{text.permission}</th>
          <th scope="col">{text.scope}</th>
          <th scope="col">{text.purpose}</th>
        </tr>
      </thead>
      <tbody>
        {permissions.map(({ name, access, purpose }) => (
          <tr key={name}>
            <th scope="row" className="mono">
              {name}
            </th>
            <td data-label={text.scope}>{text.access[access]}</td>
            <td data-label={text.purpose}>{purpose}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** GitHub の「App を作る」画面へ送る。App の設定は、フォームに入れて渡す（GitHub の決まり）。 */
function CreateApp() {
  const text = useText(TEXT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const { action, manifest } = await post<Registration>("/api/setup/github-app", {});
      const form = document.createElement("form");
      form.method = "post";
      form.action = action;
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "manifest";
      input.value = JSON.stringify(manifest);
      form.append(input);
      document.body.append(form);
      form.submit();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.startFailed);
      setBusy(false);
    }
  };

  return (
    <>
      <p className="steps__actions">
        <button type="button" className="button" onClick={start} disabled={busy}>
          {text.create}
          <ArrowUpRight size={15} aria-hidden="true" />
        </button>
      </p>
      {error && <p role="alert">{error}</p>}
    </>
  );
}
