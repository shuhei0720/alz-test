// ひな形の直しを取り込む画面。ポータルの「管理」から開く。
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { TEMPLATE } from "../../src/template";
import { Frame } from "./Frame";
import { type App, installUrl } from "./github";
import { begin, load, look, type Outcome, resume, type Survey } from "./update";

/** 一覧に出す数の上限。 */
const SHOWN = 20;

const TEXT = defineText(
  {
    title: "ひな形の直しを取り込む",
    sub: "新しい版の直しを、プル リクエストにする",
    lead: (repository: string) =>
      `ひな形（${TEMPLATE}）の新しい版の直しを、${repository} のブランチに置きます。main には、あなたがプル リクエストを作って、検査に通してから入れます。`,
    how: "GitHub の画面へ移るので、次の順に押してください。終わると、この画面に戻ります。",
    create: "「Create GitHub App」を押す。",
    install: (repository: string) =>
      `続けて出る画面で「Only select repositories」を選び、${repository} だけを選んで「Install」を押す。`,
    why: "作るのは、この取り込みにだけ使う、使い捨ての GitHub App です。ブランチを置くと、自動でリポジトリから外し、鍵も捨てます。ワークフローを書き換える権限は、ポータルには持たせていないので、ここで 1 回だけ使います。",
    settings: "config/ の、あなたが書いた設定は、書き換えません。",
    start: "GitHub で始める",
    restart: "はじめからやり直す",
    installButton: "GitHub で入れる",
    working: "取り込んでいます。数分かかることがあります。この画面を、閉じないでください。",
    problem: "できませんでした",
    retry: "もう一度試す",
    unknown: "取り込む先のリポジトリが、分かりません",
    unknownBody: "ポータルの「管理」から、開いてください。",
    current: "最新です",
    currentBody: "取り込む直しは、ありません。",
    news: (count: number) => `取り込める直しが、${count} 件あります`,
    files: (put: number, removed: number) =>
      `ひな形の版に合わせるファイル: ${put}、消すファイル: ${removed}`,
    more: (count: number) => `ほか ${count} 件`,
    done: "直しを入れたブランチを置きました",
    doneBody: (branch: string) =>
      `ブランチ ${branch} を置きました。GitHub でプル リクエストを作り、検査（Static checks）と plan の結果を見てから、マージしてください。`,
    after:
      "マージすると、main のパイプラインが動いて、基盤とポータルに適用します。Azure で変わるものは、プル リクエストの plan に出ます。",
    pull: "GitHub でプル リクエストを作る",
    overwritten: "あなたも変えていたファイルを、ひな形の版にしました",
    overwrittenBody:
      "残したい変更は、プル リクエストのブランチに、入れ直してください。前の中身は、main に残っています。",
    kept: "ひな形の側でも変わった設定があります",
    keptBody:
      "config/ のファイルは、あなたのものを残しました。リンクから、ひな形の側の変更を見て、要るものを、手で取り込んでください。",
    lost: "前に取り込んだ版が、分かりませんでした",
    lostBody:
      "config/ のほかのファイルを、すべて、ひな形の最新の版に合わせました。ひな形で消されたファイルと、config/ のファイルは、そのままです。",
    used: "使い終わった GitHub App は、もう何もできません。",
    remove: "GitHub の画面で消す",
  },
  {
    title: "Take in the template's changes",
    sub: "Turn the changes of the new version into a pull request",
    lead: (repository: string) =>
      `Puts the changes of the new version of the template (${TEMPLATE}) on a branch of ${repository}. You open a pull request and merge it into main after the checks pass.`,
    how: "You move to GitHub. Do these two things there, and you come back to this page.",
    create: "Choose Create GitHub App.",
    install: (repository: string) =>
      `On the next page, choose Only select repositories, select only ${repository}, and choose Install.`,
    why: "This creates a throwaway GitHub App that is used only for this update. When the branch is in place, the app is removed from the repository and its key is thrown away. The portal is not allowed to rewrite workflows, so that permission is used here, once.",
    settings: "The settings you wrote under config/ are not rewritten.",
    start: "Start on GitHub",
    restart: "Start over",
    installButton: "Install on GitHub",
    working: "Taking in the changes. This can take a few minutes. Do not close this page.",
    problem: "Could not do this",
    retry: "Try again",
    unknown: "The repository to update is unknown",
    unknownBody: "Open this page from the Admin page of the portal.",
    current: "Up to date",
    currentBody: "There are no changes to take in.",
    news: (count: number) => `${count} changes can be taken in`,
    files: (put: number, removed: number) =>
      `Files set to the template's version: ${put}; files deleted: ${removed}`,
    more: (count: number) => `${count} more`,
    done: "The branch with the changes is in place",
    doneBody: (branch: string) =>
      `The branch ${branch} is in place. Open a pull request on GitHub, look at the checks (Static checks) and the plan, and merge it.`,
    after:
      "After the merge, the pipelines on main apply it to the platform and the portal. What changes in Azure is shown in the plan of the pull request.",
    pull: "Open a pull request on GitHub",
    overwritten: "Files you had also changed were set to the template's version",
    overwrittenBody:
      "Put the changes you want to keep back on the branch of the pull request. The previous content is still on main.",
    kept: "Some settings also changed in the template",
    keptBody:
      "Your files under config/ were kept. Follow the links to see what changed in the template, and take in what you need by hand.",
    lost: "The version taken in before is unknown",
    lostBody:
      "Every file outside config/ was set to the latest version of the template. Files the template deleted, and the files under config/, are left as they are.",
    used: "The GitHub App that was used can no longer do anything.",
    remove: "Delete it on GitHub",
  },
);

export function UpdateApp() {
  const text = useText(TEXT);
  const found = useQuery({ queryKey: ["update"], queryFn: resume });
  const { repository, app, done } = found.data ?? load();
  // App を作る前に、取り込むものがあるかを見る。読めなければ（非公開のリポジトリ）、出さない。
  const seen = useQuery({
    queryKey: ["update", "look", repository],
    queryFn: () => look(repository),
    enabled: Boolean(repository) && !app && !done && !found.isFetching,
  });
  const current = seen.data && !seen.data.put.length && !seen.data.remove.length;
  return (
    <Frame title={text.title} sub={text.sub}>
      {done ? (
        <Done repository={repository} outcome={done.result} used={done.used} />
      ) : !repository ? (
        <Callout tone="warn" title={text.unknown}>
          <p>{text.unknownBody}</p>
        </Callout>
      ) : found.isFetching ? (
        <p role="status">{text.working}</p>
      ) : current ? (
        <Callout title={text.current}>
          <p>{text.currentBody}</p>
        </Callout>
      ) : (
        <>
          {found.error && (
            <div role="alert">
              <Callout tone="danger" title={text.problem}>
                <p>{found.error.message}</p>
                <p className="steps__actions">
                  <button type="button" className="button" onClick={() => void found.refetch()}>
                    {text.retry}
                  </button>
                </p>
              </Callout>
            </div>
          )}
          <p>{text.lead(repository)}</p>
          {seen.data && <News survey={seen.data} />}
          <p>{text.how}</p>
          <ol>
            <li>{text.create}</li>
            <li>{text.install(repository)}</li>
          </ol>
          <p>{text.why}</p>
          <p>{text.settings}</p>
          <Actions repository={repository} app={app} />
        </>
      )}
    </Frame>
  );
}

/** 取り込めるもの。前の版が分かるときは、ひな形の直しの題を並べる。 */
function News({ survey }: { survey: Survey }) {
  const text = useText(TEXT);
  const { titles, put, remove } = survey;
  return (
    <Callout
      title={titles.length ? text.news(titles.length) : text.files(put.length, remove.length)}
    >
      {titles.length > 0 && <p>{text.files(put.length, remove.length)}</p>}
      <Listed items={titles} />
    </Callout>
  );
}

function Listed({ items, link }: { items: string[]; link?: (item: string) => string }) {
  const text = useText(TEXT);
  if (!items.length) return null;
  return (
    <ul>
      {items.slice(0, SHOWN).map((item) => (
        <li key={item}>
          {link ? (
            <a href={link(item)} target="_blank" rel="noreferrer">
              {item}
            </a>
          ) : (
            item
          )}
        </li>
      ))}
      {items.length > SHOWN && <li>{text.more(items.length - SHOWN)}</li>}
    </ul>
  );
}

function Actions({ repository, app }: { repository: string; app?: App }) {
  const text = useText(TEXT);
  const [error, setError] = useState("");
  const start = () => {
    setError("");
    begin(repository).catch((failure: Error) => setError(failure.message));
  };
  return (
    <>
      <p className="steps__actions">
        {app && (
          <a className="button" href={installUrl(app)}>
            {text.installButton}
          </a>
        )}
        <button type="button" className={app ? "button button--ghost" : "button"} onClick={start}>
          {app ? text.restart : text.start}
        </button>
      </p>
      {error && (
        <p role="alert" className="form__error">
          {error}
        </p>
      )}
    </>
  );
}

function Done({
  repository,
  outcome,
  used,
}: {
  repository: string;
  outcome: Outcome;
  used: string;
}) {
  const text = useText(TEXT);
  const { branch, latest, base, put, remove, overwritten, kept } = outcome;
  // ひな形で消えたファイルでも開けるように、ファイルではなく、その変更の履歴を指す。
  const history = (path: string) => `https://github.com/${TEMPLATE}/commits/${latest}/${path}`;
  return (
    <>
      {branch ? (
        <Callout title={text.done}>
          <p>{text.doneBody(branch)}</p>
          <p>{text.files(put.length, remove.length)}</p>
          <p>{text.after}</p>
          <p>
            <a
              className="button"
              href={`https://github.com/${repository}/compare/main...${branch}?quick_pull=1`}
            >
              {text.pull}
            </a>
          </p>
        </Callout>
      ) : (
        <Callout title={text.current}>
          <p>{text.currentBody}</p>
        </Callout>
      )}
      {overwritten.length > 0 && (
        <Callout tone="warn" title={text.overwritten}>
          <p>{text.overwrittenBody}</p>
          <Listed items={overwritten} />
        </Callout>
      )}
      {kept.length > 0 && (
        <Callout tone="warn" title={text.kept}>
          <p>{text.keptBody}</p>
          <Listed items={kept} link={history} />
        </Callout>
      )}
      {branch && !base && (
        <Callout tone="warn" title={text.lost}>
          <p>{text.lostBody}</p>
        </Callout>
      )}
      <p>
        {text.used}{" "}
        <a href={used} target="_blank" rel="noreferrer">
          {text.remove}
        </a>
      </p>
    </>
  );
}
