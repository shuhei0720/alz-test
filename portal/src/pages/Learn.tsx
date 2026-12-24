// 基盤管理者の学習資料（docs/learn/ の章）。章の一覧と進み具合、1 つの章を読む画面。
// 章は文書と同じく API から読む（画面の言語の版。英語版がなければ日本語版）。
// 進み具合（読み終えた章と、正解した確かめの問題）は、このブラウザーに、章の ID ごとに覚えておく。
// ID ごとなので、言語を変えても同じ進み具合になる。
import { Circle, CircleCheck } from "lucide-react";
import { useSyncExternalStore } from "react";
import { Link, Navigate, useParams } from "react-router";
import { type DocumentSummary, type Session, useDocument, useDocuments } from "../api";
import { useArrival } from "../arrival";
import { Badge } from "../components/Badge";
import { Module, Side } from "../components/Frame";
import { documentPath, Markdown } from "../components/Markdown";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, useText } from "../i18n";
import { TranslationNotice } from "./Docs";

const TEXT = defineText(
  {
    loading: "学習資料を読み込んでいます",
    loadingChapter: "章を読み込んでいます",
    title: "基盤管理者の学習資料",
    lead: "基盤を運用する基盤管理者のための学習資料です。基盤の仕組み、設定、そう決めた理由、コードを、章を追って学びます。読み終えると、基盤がなぜ今の形なのかを説明でき、どの部分のコードも見つけて、安全に変えられるようになります。",
    how: "章は、上から順に読むことを前提にしています。章ごとに、画面の録画と、確かめの問題があります。",
    none: "まだ章がありません",
    progress: "進み具合",
    doneCount: (done: number, total: number) => `${total} 章のうち ${done} 章を読み終えました。`,
    start: (chapter: string) => `最初の章から読む: ${chapter}`,
    resume: (chapter: string) => `続きを読む: ${chapter}`,
    finished: "すべての章を読み終えました。",
    kept: "進み具合（読み終えた章と、正解した確かめの問題）は、このブラウザーにだけ覚えておきます。ほかの端末やブラウザーとは分け合いません。",
    chapters: "章の一覧",
    number: (number: number) => `第 ${number} 章`,
    chapter: (number: number, title: string) => `第 ${number} 章 ${title}`,
    minutes: (minutes: number) => `約 ${minutes} 分`,
    done: "読み終えた",
    notDone: "未読",
    doneSuffix: "（読み終えた）",
    markDone: "この章を読み終えた",
    pager: "前後の章",
  },
  {
    loading: "Loading the course",
    loadingChapter: "Loading the chapter",
    title: "Platform administrator course",
    lead: "A course for the platform administrators who run the platform. Chapter by chapter, you learn how the platform works, how it is configured, why it was decided that way, and its code. When you finish, you can explain why the platform is shaped the way it is, find the code for any part of it, and change it safely.",
    how: "The chapters are meant to be read in order. Each chapter has screen recordings and questions to check your understanding.",
    none: "No chapters yet",
    progress: "Progress",
    doneCount: (done: number, total: number) => `${done} of ${total} chapters done.`,
    start: (chapter: string) => `Start with ${chapter}`,
    resume: (chapter: string) => `Continue with ${chapter}`,
    finished: "You have finished all the chapters.",
    kept: "Your progress (chapters done and questions answered correctly) is kept only in this browser. It is not shared with other devices or browsers.",
    chapters: "Chapters",
    number: (number: number) => `Chapter ${number}`,
    chapter: (number: number, title: string) => `Chapter ${number}: ${title}`,
    minutes: (minutes: number) => `About ${minutes} min`,
    done: "Done",
    notDone: "Not done",
    doneSuffix: "(done)",
    markDone: "Finished reading this chapter",
    pager: "Previous and next chapters",
  },
);

// --- 進み具合（このブラウザーに覚えておく） ----------------------------------

const STORAGE_PREFIX = "alzportal.learn.";

type Progress = {
  /** 読み終えた印を付けた章。 */
  done: boolean;
  /** 正解した確かめの問題（章の中の順の番号）。 */
  solved: number[];
};

const NOTHING: Progress = { done: false, solved: [] };
const remembered = new Map<string, Progress>();
const listeners = new Set<() => void>();
let version = 0;

function load(id: string): Progress {
  try {
    const saved: Partial<Progress> | null = JSON.parse(
      window.localStorage.getItem(STORAGE_PREFIX + id) ?? "null",
    );
    return {
      done: saved?.done === true,
      solved: Array.isArray(saved?.solved) ? saved.solved.filter(Number.isInteger) : [],
    };
  } catch {
    // 読めないもの（ブラウザーが保存を許さない、壊れている）は、まだ何もしていないことにする。
    return NOTHING;
  }
}

function progressOf(id: string): Progress {
  const known = remembered.get(id);
  if (known) return known;
  const loaded = load(id);
  remembered.set(id, loaded);
  return loaded;
}

function save(id: string, progress: Progress) {
  remembered.set(id, progress);
  try {
    window.localStorage.setItem(STORAGE_PREFIX + id, JSON.stringify(progress));
  } catch {
    // 覚えておけなくても、この画面の間は映す。
  }
  version += 1;
  for (const listener of listeners) listener();
}

function subscribe(changed: () => void) {
  // ほかのタブで変えたときも、映す。
  const storage = (event: StorageEvent) => {
    if (event.key !== null && !event.key.startsWith(STORAGE_PREFIX)) return;
    remembered.clear();
    version += 1;
    changed();
  };
  listeners.add(changed);
  window.addEventListener("storage", storage);
  return () => {
    listeners.delete(changed);
    window.removeEventListener("storage", storage);
  };
}

/** 章の進み具合。変わったら、使っている画面を描き直す。 */
function useProgress(): (id: string) => Progress {
  useSyncExternalStore(subscribe, () => version);
  return progressOf;
}

function markDone(id: string, done: boolean) {
  save(id, { ...progressOf(id), done });
}

function markSolved(id: string, quiz: number) {
  const progress = progressOf(id);
  if (!progress.solved.includes(quiz))
    save(id, { ...progress, solved: [...progress.solved, quiz] });
}

// --- 画面 -------------------------------------------------------------------

/** 学習の画面。/learn は章の一覧と進み具合、/learn/<ID> は 1 つの章。 */
export function Learn({ session }: { session: Session }) {
  const { id } = useParams();
  const documents = useDocuments();
  const text = useText(TEXT);

  if (documents.isPending) return <Loading label={text.loading} />;
  if (documents.isLoadingError) {
    return <ErrorState error={documents.error} onRetry={() => documents.refetch()} />;
  }
  const chapters = documents.data.filter((document) => document.kind === "learn");
  if (!id) return <Overview chapters={chapters} />;
  return (
    <Chapter
      id={id}
      chapters={chapters}
      index={documents.data}
      repository={session.platform.repository}
    />
  );
}

/** 読み終えたかどうかの印。色だけでなく、記号と文字で示す。 */
function DoneMark({ done }: { done: boolean }) {
  const text = useText(TEXT);
  return done ? (
    <Badge tone="ok" icon={CircleCheck}>
      {text.done}
    </Badge>
  ) : (
    <Badge icon={Circle}>{text.notDone}</Badge>
  );
}

function Overview({ chapters }: { chapters: DocumentSummary[] }) {
  const text = useText(TEXT);
  const progress = useProgress();
  const done = chapters.filter((chapter) => progress(chapter.id).done).length;
  // 続きは、ID の順で、まだ読み終えていない最初の章。
  const next = chapters.findIndex((chapter) => !progress(chapter.id).done);

  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.lead}</p>
          <p>{text.how}</p>
        </div>
      </header>
      {chapters.length === 0 ? (
        <Empty title={text.none} />
      ) : (
        <>
          <section className="entry" aria-labelledby="learn-progress">
            <h2 className="entry__title" id="learn-progress">
              {text.progress}
            </h2>
            <div className="entry__body">
              <p>{text.doneCount(done, chapters.length)}</p>
              <div className="meter" aria-hidden="true">
                <span style={{ width: `${(100 * done) / chapters.length}%` }} />
              </div>
              {next < 0 ? (
                <p>{text.finished}</p>
              ) : (
                <p>
                  <Link className="button" to={`/learn/${chapters[next]?.id}`}>
                    {(done === 0 ? text.start : text.resume)(
                      text.chapter(next + 1, chapters[next]?.title ?? ""),
                    )}
                  </Link>
                </p>
              )}
              <p className="entry__note">{text.kept}</p>
            </div>
          </section>
          <section className="entry" aria-labelledby="learn-chapters">
            <h2 className="entry__title" id="learn-chapters">
              {text.chapters}
            </h2>
            <ol className="learn__chapters entry__body">
              {chapters.map((chapter, at) => (
                <li key={chapter.id} className="learn__chapter">
                  <p className="learn__number">{text.number(at + 1)}</p>
                  <h3 className="learn__title">
                    <Link to={`/learn/${chapter.id}`}>{chapter.title}</Link>
                  </h3>
                  {chapter.summary && <p className="learn__summary">{chapter.summary}</p>}
                  <p className="learn__meta">
                    {chapter.minutes !== undefined && <span>{text.minutes(chapter.minutes)}</span>}
                    <DoneMark done={progress(chapter.id).done} />
                  </p>
                </li>
              ))}
            </ol>
          </section>
        </>
      )}
    </>
  );
}

/** 章の一覧（サイドバーと、幅の狭い画面で本文の前にたたんで出すもの）。 */
function ChapterList({ chapters, current }: { chapters: DocumentSummary[]; current: string }) {
  const text = useText(TEXT);
  const progress = useProgress();
  return (
    <ol className="toc learn__toc">
      {chapters.map((chapter, at) => (
        <li key={chapter.id}>
          <Link
            to={`/learn/${chapter.id}`}
            aria-current={chapter.id === current ? "page" : undefined}
          >
            {at + 1}. {chapter.title}
            {progress(chapter.id).done && (
              <>
                <CircleCheck className="learn__toc-done" size={13} aria-hidden="true" />
                <span className="visually-hidden">{text.doneSuffix}</span>
              </>
            )}
          </Link>
        </li>
      ))}
    </ol>
  );
}

function Chapter({
  id,
  chapters,
  index,
  repository,
}: {
  id: string;
  chapters: DocumentSummary[];
  index: DocumentSummary[];
  repository: string;
}) {
  const text = useText(TEXT);
  const chapter = useDocument(id);
  const progress = useProgress();
  // 章を開いたら先頭へ、見出しを指定していればその位置へ（文書の画面と同じ）。
  useArrival(id, Boolean(chapter.data?.markdown));

  if (chapter.isPending) return <Loading label={text.loadingChapter} rows={2} />;
  if (chapter.isLoadingError) {
    return <ErrorState error={chapter.error} onRetry={() => chapter.refetch()} />;
  }
  const current = chapter.data;
  // 学習資料でない文書は、文書の画面で開く。
  if (current.kind !== "learn") return <Navigate to={documentPath(current)} replace />;

  const position = chapters.findIndex((item) => item.id === current.id);
  const previous = position > 0 ? chapters[position - 1] : undefined;
  const next = position >= 0 ? chapters[position + 1] : undefined;
  const mine = progress(current.id);
  const list = <ChapterList chapters={chapters} current={current.id} />;

  return (
    <>
      <Side>
        <Module title={text.chapters} nav sticky>
          {list}
        </Module>
      </Side>

      <article className="entry">
        <p className="entry__stamp">
          {position >= 0 && <span className="entry__date">{text.number(position + 1)}</span>}
          {current.minutes !== undefined && (
            <span className="learn__minutes">{text.minutes(current.minutes)}</span>
          )}
          <DoneMark done={mine.done} />
        </p>
        <TranslationNotice document={current} repository={repository} />
        {/* サイドバーが本文の下に回る幅では、章の一覧を、ここでたたんで出す（docs.css）。 */}
        <details className="contents">
          <summary>{text.chapters}</summary>
          <nav aria-label={text.chapters}>{list}</nav>
        </details>
        <div className="prose">
          <Markdown
            markdown={current.markdown}
            current={current}
            index={index}
            repository={repository}
            quizzes={{ solved: mine.solved, onSolved: (quiz) => markSolved(current.id, quiz) }}
          />
        </div>
        <footer className="learn__finish">
          <label className="form__check learn__done">
            <input
              type="checkbox"
              checked={mine.done}
              onChange={(event) => markDone(current.id, event.target.checked)}
            />
            {text.markDone}
          </label>
        </footer>
      </article>

      <nav className="pager" aria-label={text.pager}>
        <span>{previous && <Link to={`/learn/${previous.id}`}>« {previous.title}</Link>}</span>
        <Link to="/learn">{text.chapters}</Link>
        <span className="pager__next">
          {next && <Link to={`/learn/${next.id}`}>{next.title} »</Link>}
        </span>
      </nav>
    </>
  );
}
