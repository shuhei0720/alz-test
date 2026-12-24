// 文書（Markdown）の表示。表、図（Mermaid）、文書どうしのリンク、画面の録画（GIF）、確かめの問題を扱う。
import { CircleCheck, CircleX, Maximize2, Pause, Play, X } from "lucide-react";
import {
  type ComponentProps,
  type CSSProperties,
  createContext,
  type FormEvent,
  isValidElement,
  type ReactNode,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import { Link } from "react-router";
import rehypeSlug from "rehype-slug";
import remarkGfm from "remark-gfm";
import type { DocumentSummary } from "../api";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    diagram: "図",
    enlarge: "図を大きく表示",
    large: "大きく表示",
    close: "閉じる",
    recording: "画面の録画",
    enlargeRecording: "画面の録画を大きく表示",
    play: "動きを再生する",
    stop: "動きを止める",
    quiz: "確かめの問題",
    check: "答えを確かめる",
    choose: "選択肢を 1 つ選んでから、確かめてください。",
    right: "正解です。",
    wrong: "違います。ほかの選択肢を選んで、もう一度確かめられます。",
    solved: "前に正解しました",
  },
  {
    diagram: "Diagram",
    enlarge: "Show the diagram larger",
    large: "Show larger",
    close: "Close",
    recording: "Screen recording",
    enlargeRecording: "Show the screen recording larger",
    play: "Play the motion",
    stop: "Stop the motion",
    quiz: "Check your understanding",
    check: "Check the answer",
    choose: "Choose one of the answers, then check.",
    right: "Correct.",
    wrong: "Not correct. Choose another answer and check again.",
    solved: "Answered correctly before",
  },
);

type Target = { to: string } | { href: string; external: boolean };

/**
 * 文書の中のリンクの行き先を決める。
 * ほかの文書へのリンクは、ポータルの中の文書の画面へ。文書でないファイルへのリンクは、GitHub へ。
 */
export function resolveLink(
  href: string,
  current: DocumentSummary,
  index: DocumentSummary[],
  repository: string,
): Target {
  if (href.startsWith("#")) return { href, external: false };
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return { href, external: true };

  const url = new URL(href, `https://repository.invalid/docs/${current.path}`);
  const path = decodeURIComponent(url.pathname.slice(1));
  const found = index.find((document) => `docs/${document.path}` === path);
  if (found) return { to: `${documentPath(found)}${url.hash}` };
  return { href: `https://github.com/${repository}/blob/main/${path}${url.hash}`, external: true };
}

/** 文書の場所（/docs/<ID>）。学習資料の章は、学習の画面（/learn/<ID>）で開く。 */
export function documentPath(document: DocumentSummary): string {
  return document.kind === "learn" ? `/learn/${document.id}` : `/docs/${document.id}`;
}

/** サイトの直下から配るファイルの、リポジトリの中の場所（ビルドすると、画面と一緒に配られる）。 */
const PUBLIC = "portal/public/";

/**
 * 文書の中の画像の場所。portal/public/ の下のファイルは、サイトの直下から出す
 * （`../../portal/public/media/x.gif` は `/media/x.gif`）。
 * ほかのファイルと外の画像は、画面には出さず（CSP が、外の画像を読ませない）、リンクにする。
 */
export function resolveImage(
  src: string,
  current: DocumentSummary,
  repository: string,
): { src: string } | { href: string } {
  if (/^[a-z][a-z0-9+.-]*:/i.test(src) || src.startsWith("//")) return { href: src };
  const url = new URL(src, `https://repository.invalid/docs/${current.path}`);
  const path = decodeURIComponent(url.pathname.slice(1));
  if (path.startsWith(PUBLIC)) return { src: `/${path.slice(PUBLIC.length)}` };
  return { href: `https://github.com/${repository}/blob/main/${path}` };
}

/** 確かめの問題の答え。学習の画面が、正解した問題を覚えておくのに使う。問題は、文書の中の順の番号。 */
export type QuizMemory = { solved: number[]; onSolved: (quiz: number) => void };

const QuizMemoryContext = createContext<QuizMemory | undefined>(undefined);

export function Markdown({
  markdown,
  current,
  index,
  repository,
  quizzes,
}: {
  markdown: string;
  current: DocumentSummary;
  index: DocumentSummary[];
  repository: string;
  quizzes?: QuizMemory;
}) {
  // 確かめの問題の、始まりの行。問題に、文書の中の順の番号を付ける（言語を変えても同じ番号）。
  const starts = useMemo(() => quizStarts(markdown), [markdown]);
  // 部品の関数は、描き直しても同じものを使う。変わると、その下（問題の答え、図）が作り直しになる。
  // 正解した問題は描き直しのたびに変わるので、部品の外から渡す（QuizMemoryContext）。
  const components = useMemo<Components>(
    () => ({
      a({ href = "", children }) {
        const target = resolveLink(href, current, index, repository);
        if ("to" in target) return <Link to={target.to}>{children}</Link>;
        return target.external ? (
          <a href={target.href} target="_blank" rel="noreferrer">
            {children}
          </a>
        ) : (
          <a href={target.href}>{children}</a>
        );
      },
      table({ children }) {
        return <Table>{children}</Table>;
      },
      // 画面の録画（figure）は、段落（p）の中に置けない。画像のある段落は、div にする。
      p({ node, children }) {
        const pictures = node?.children.some(
          (child) => child.type === "element" && child.tagName === "img",
        );
        return pictures ? <div className="paragraph">{children}</div> : <p>{children}</p>;
      },
      img({ src, alt = "" }) {
        const target = resolveImage(typeof src === "string" ? src : "", current, repository);
        if ("href" in target) {
          return (
            <a href={target.href} target="_blank" rel="noreferrer">
              {alt || target.href}
            </a>
          );
        }
        if (/\.gif$/i.test(target.src)) return <Recording src={target.src} alt={alt} />;
        return <img src={target.src} alt={alt} loading="lazy" />;
      },
      pre({ node, children, ...rest }) {
        const chart = codeSource(children, "mermaid");
        if (chart !== null) return <Diagram chart={chart} />;
        const source = codeSource(children, "quiz");
        const quiz = source === null ? null : parseQuiz(source);
        if (quiz === null) return <pre {...rest}>{children}</pre>;
        const number = starts.indexOf(node?.position?.start.line ?? 0);
        return (
          <Quiz
            quiz={quiz}
            number={number}
            explanation={
              <Explanation
                markdown={quiz.explanation}
                current={current}
                index={index}
                repository={repository}
              />
            }
          />
        );
      },
    }),
    [current, index, repository, starts],
  );
  return (
    <QuizMemoryContext.Provider value={quizzes}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSlug]}
        components={components}
      >
        {markdown}
      </ReactMarkdown>
    </QuizMemoryContext.Provider>
  );
}

/**
 * 表。幅の狭い画面では、行を 1 枚の札にして、欄の見出しを値の前に出す（components.css の stack）。
 * そのために、表示したあとで、それぞれの欄に、列の見出しを書いておく。
 */
export function Table({ children }: { children: ReactNode }) {
  const table = useRef<HTMLTableElement>(null);
  useEffect(() => {
    const heads = Array.from(
      table.current?.querySelectorAll("thead th") ?? [],
      (head) => head.textContent ?? "",
    );
    for (const row of table.current?.querySelectorAll("tbody tr") ?? []) {
      Array.from(row.children).forEach((cell, column) => {
        cell.setAttribute("data-label", heads[column] ?? "");
      });
    }
  });
  return (
    <div className="table-wrap">
      <table ref={table} className="stack">
        {children}
      </table>
    </div>
  );
}

/** コードブロックが、その言語（mermaid、quiz）のものなら、その中身を返す。 */
function codeSource(children: ReactNode, language: string): string | null {
  if (!isValidElement<ComponentProps<"code">>(children)) return null;
  const { className = "", children: text } = children.props;
  return className.split(" ").includes(`language-${language}`) && typeof text === "string"
    ? text
    : null;
}

let diagrams = 0;

/** 図を描く。図の部品は大きいので、図のある文書を開いたときに読み込む。 */
function Diagram({ chart }: { chart: string }) {
  const text = useText(TEXT);
  const [svg, setSvg] = useState<string | null>(null);
  const [width, setWidth] = useState("720px");
  const [failed, setFailed] = useState(false);
  const [large, setLarge] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    let current = true;
    const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    import("mermaid")
      .then(async ({ default: mermaid }) => {
        // 図の色を、画面の色（tokens.css）に合わせる。
        const tokens = getComputedStyle(document.documentElement);
        const color = (name: string) => tokens.getPropertyValue(name).trim();
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: "base",
          themeVariables: {
            darkMode: dark,
            background: color("--paper"),
            primaryColor: color("--paper-2"),
            primaryTextColor: color("--ink"),
            primaryBorderColor: color("--rule-strong"),
            secondaryColor: color("--paper-2"),
            tertiaryColor: color("--paper"),
            lineColor: color("--ink-2"),
            clusterBkg: color("--paper"),
            clusterBorder: color("--rule-strong"),
            edgeLabelBackground: color("--paper"),
          },
          // 文字の幅を測るのに使うので、「inherit」ではなく、実際の書体の名前を渡す。
          fontFamily: getComputedStyle(document.body).fontFamily,
        });
        diagrams += 1;
        const result = await mermaid.render(`diagram-${diagrams}`, chart);
        if (!current) return;
        setSvg(result.svg);
        // Mermaid は、図の元の幅を、SVG の max-width に書く。
        setWidth(/max-width:\s*([\d.]+px)/.exec(result.svg)?.[1] ?? "720px");
      })
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [chart]);

  useEffect(() => {
    if (large) dialog.current?.showModal();
  }, [large]);

  if (failed) {
    return (
      <pre>
        <code>{chart}</code>
      </pre>
    );
  }
  if (svg === null) return <div className="diagram skeleton" style={{ height: 180 }} />;
  // Mermaid が、securityLevel: strict で無害にした SVG を返す。
  const picture = { __html: svg };
  return (
    <div className="diagram">
      {/* biome-ignore lint/security/noDangerouslySetInnerHtml: 上の説明のとおり */}
      <div role="img" aria-label={text.diagram} dangerouslySetInnerHTML={picture} />
      <button
        type="button"
        className="button button--ghost diagram__zoom"
        aria-label={text.enlarge}
        title={text.large}
        onClick={() => setLarge(true)}
      >
        <Maximize2 size={16} aria-hidden="true" />
        <span className="diagram__zoom-text">{text.large}</span>
      </button>
      {large && (
        <dialog
          ref={dialog}
          className="diagram__dialog"
          aria-label={text.diagram}
          // 図の元の幅。大きく表示したときは、この幅で見せる（docs.css）。
          style={{ "--natural": width } as CSSProperties}
          onClose={() => setLarge(false)}
        >
          <form method="dialog">
            <button
              type="submit"
              className="button button--ghost button--icon"
              aria-label={text.close}
              title={text.close}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </form>
          {/* biome-ignore lint/security/noDangerouslySetInnerHtml: 上の説明のとおり */}
          <div className="diagram__large" dangerouslySetInnerHTML={picture} />
        </dialog>
      )}
    </div>
  );
}

// --- 画面の録画 -------------------------------------------------------------

const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

/** 動きを減らす設定か。設定を変えたら、すぐに映す。 */
function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia(REDUCED_MOTION);
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => window.matchMedia(REDUCED_MOTION).matches,
  );
}

/**
 * 画面の録画（GIF）。説明（alt）を、絵の下に出す。押すと、大きく表示する。
 * 動きを減らす設定の人には、最後の絵（隣に置いた PNG）を出し、頼まれたときだけ動かす。
 * 絵を読み込む前と後で、記事の高さが変わらないように、録画の縦横の比（1100 × 700）の枠に入れる。
 */
function Recording({ src, alt }: { src: string; alt: string }) {
  const text = useText(TEXT);
  const still = useReducedMotion();
  const [playing, setPlaying] = useState(false);
  const [large, setLarge] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const shown = still && !playing ? src.replace(/\.gif$/i, ".png") : src;
  const Motion = playing ? Pause : Play;

  useEffect(() => {
    if (large) dialog.current?.showModal();
  }, [large]);

  return (
    <figure className="recording">
      <div className="recording__frame">
        <button
          type="button"
          className="recording__open"
          aria-label={text.enlargeRecording}
          aria-haspopup="dialog"
          onClick={() => setLarge(true)}
        >
          <img src={shown} alt={alt} loading="lazy" decoding="async" />
          <span className="recording__zoom" aria-hidden="true">
            <Maximize2 size={16} />
          </span>
        </button>
        {still && (
          <button
            type="button"
            className="button recording__play"
            onClick={() => setPlaying(!playing)}
          >
            <Motion size={15} aria-hidden="true" />
            {playing ? text.stop : text.play}
          </button>
        )}
      </div>
      <figcaption className="recording__caption">{alt}</figcaption>
      {large && (
        // 大きく表示したときの見た目は、図と同じ（docs.css）。
        <dialog
          ref={dialog}
          className="diagram__dialog"
          aria-label={alt || text.recording}
          onClose={() => setLarge(false)}
        >
          <form method="dialog">
            <button
              type="submit"
              className="button button--ghost button--icon"
              aria-label={text.close}
              title={text.close}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </form>
          <img className="recording__large" src={shown} alt={alt} />
        </dialog>
      )}
    </figure>
  );
}

// --- 確かめの問題 -----------------------------------------------------------

type Question = {
  question: string;
  choices: { text: string; correct: boolean }[];
  explanation: string;
};

/** 確かめの問題の、始まりの行の番号（1 から）。 */
function quizStarts(markdown: string): number[] {
  return markdown.split("\n").flatMap((line, at) => (line.trimEnd() === "```quiz" ? [at + 1] : []));
}

/**
 * 確かめの問題（```quiz）を読む。`? 問い` の 1 行、`- 選択肢` と `+ 正しい選択肢`（正しいものは 1 つ、
 * 全部で 2〜5 個）、`> 説明` の行（alzkit docs が同じ形を検査する）。形が違えば null（ただのコードとして出す）。
 */
export function parseQuiz(source: string): Question | null {
  const [first, ...rest] = source.split("\n").filter((line) => line.trim());
  if (!first?.startsWith("? ")) return null;
  const choices: Question["choices"] = [];
  const explanation: string[] = [];
  for (const line of rest) {
    const mark = line.slice(0, 2);
    const value = line.slice(2).trim();
    if (mark === "- " || mark === "+ ") choices.push({ text: value, correct: mark === "+ " });
    else if (mark === "> ") explanation.push(value);
    else return null;
  }
  const correct = choices.filter((choice) => choice.correct).length;
  if (correct !== 1 || choices.length < 2 || choices.length > 5 || explanation.length === 0) {
    return null;
  }
  return { question: first.slice(2).trim(), choices, explanation: explanation.join("\n") };
}

/** 問いと選択肢の中の `コード` だけを、コードとして出す。 */
function inline(text: string): ReactNode {
  return text.split(/`([^`]+)`/).map((part, at) =>
    // biome-ignore lint/suspicious/noArrayIndexKey: 並びが変わらない文の切れ目なので、位置を鍵にしてよい
    at % 2 === 1 ? <code key={at}>{part}</code> : part,
  );
}

/** 問題の説明。本文と同じく、Markdown で書ける（文書へのリンクなど）。 */
function Explanation(props: {
  markdown: string;
  current: DocumentSummary;
  index: DocumentSummary[];
  repository: string;
}) {
  return <Markdown {...props} />;
}

/**
 * 確かめの問題。選んで確かめると、正しいかどうか（記号と文）と、説明を出す。
 * 選び直して、何度でも確かめられる。結果は、画面の読み上げにも伝える（aria-live）。
 */
function Quiz({
  quiz,
  number,
  explanation,
}: {
  quiz: Question;
  /** 文書の中の順の番号。正解したことを覚えておくのに使う。 */
  number: number;
  explanation: ReactNode;
}) {
  const text = useText(TEXT);
  const memory = useContext(QuizMemoryContext);
  const solved = memory?.solved.includes(number) ?? false;
  const name = useId();
  const [chosen, setChosen] = useState<number | null>(null);
  const [checked, setChecked] = useState<number | null>(null);
  const [asked, setAsked] = useState(false);
  const right = checked !== null && quiz.choices[checked]?.correct === true;

  const check = (event: FormEvent) => {
    event.preventDefault();
    setAsked(chosen === null);
    setChecked(chosen);
    if (chosen !== null && quiz.choices[chosen]?.correct) memory?.onSolved(number);
  };
  const choose = (choice: number) => {
    setChosen(choice);
    // 選び直したら、前の結果は消す（もう一度確かめる）。
    setChecked(null);
    setAsked(false);
  };

  return (
    <form className="quiz" onSubmit={check}>
      <fieldset className="quiz__set">
        <legend className="quiz__question">
          <span className="quiz__label">{text.quiz}</span>
          {inline(quiz.question)}
        </legend>
        {solved && (
          <p className="quiz__solved">
            <CircleCheck size={14} aria-hidden="true" />
            {text.solved}
          </p>
        )}
        <div className="quiz__choices">
          {quiz.choices.map((choice, at) => (
            <label key={choice.text} className="form__check quiz__choice">
              <input type="radio" name={name} checked={chosen === at} onChange={() => choose(at)} />
              <span>{inline(choice.text)}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <p className="quiz__actions">
        <button type="submit" className="button">
          {text.check}
        </button>
      </p>
      <div className="quiz__result" aria-live="polite">
        {asked && <p>{text.choose}</p>}
        {checked !== null && (
          <>
            <p className={right ? "quiz__verdict quiz__verdict--right" : "quiz__verdict"}>
              {right ? (
                <CircleCheck size={18} aria-hidden="true" />
              ) : (
                <CircleX size={18} aria-hidden="true" />
              )}
              {right ? text.right : text.wrong}
            </p>
            <div className="quiz__explanation">{explanation}</div>
          </>
        )}
      </div>
    </form>
  );
}
