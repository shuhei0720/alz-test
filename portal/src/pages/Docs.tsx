import { ArrowUpRight } from "lucide-react";
import { useContext, useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useParams } from "react-router";
import {
  type DocumentSummary,
  type Session,
  useDocument,
  useDocumentSearch,
  useDocuments,
} from "../api";
import { useArrival } from "../arrival";
import { Badge } from "../components/Badge";
import { Module, SearchText, Side } from "../components/Frame";
import { documentPath, Markdown } from "../components/Markdown";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, useLanguage, useText } from "../i18n";
import { KINDS } from "../kinds";

const TONE: Record<string, "ok" | "neutral" | "warn"> = {
  approved: "ok",
  draft: "neutral",
  superseded: "warn",
};

const TEXT = defineText(
  {
    status: { approved: "承認済み", draft: "作成中", superseded: "廃止" } as Record<string, string>,
    loading: "文書を読み込んでいます",
    title: "文書",
    lead: "基盤の決まり、使い方、設計を調べられます。リポジトリで管理している文書と同じ内容です。",
    none: "文書がありません",
    hits: "見つかった文書",
    searched: (text: string, count: number) =>
      `「${text}」を、題名と本文から探しました。${count > 0 ? `${count} 件。` : ""}`,
    searching: "探しています",
    notFound: "見つかりませんでした",
    tryOther: "言葉を変えて試してください。",
    missing: "文書が見つかりません",
    contents: "この文書の見出し",
    category: "カテゴリー:",
    number: "文書番号:",
    updated: "更新日:",
    github: "GitHub で見る",
    pager: "前後の文書",
    list: "一覧",
    japaneseOnly: "この文書には、英語版がまだありません。正本の日本語版を出しています。",
    stale: "訳したあとに日本語版（正本）が変わったので、古いところがあるかもしれません。",
    original: "日本語版を読む",
  },
  {
    status: { approved: "Approved", draft: "Draft", superseded: "Superseded" },
    loading: "Loading the document",
    title: "Documents",
    lead: "The rules, usage and design of the platform. The same content as the documents managed in the repository.",
    none: "No documents",
    hits: "Documents found",
    searched: (text: string, count: number) =>
      `Searched titles and text for "${text}".${count > 0 ? ` ${count === 1 ? "1 document" : `${count} documents`}.` : ""}`,
    searching: "Searching",
    notFound: "Nothing found",
    tryOther: "Try other words.",
    missing: "Document not found",
    contents: "Headings in this document",
    category: "Category:",
    number: "Document number:",
    updated: "Updated:",
    github: "View on GitHub",
    pager: "Previous and next documents",
    list: "List",
    japaneseOnly:
      "This document has no English version yet. It is shown in Japanese, the original.",
    stale:
      "The Japanese original changed after this translation was made, so parts of it may be out of date.",
    original: "Read the Japanese original",
  },
);

/** 文書の画面。一覧、探した結果、1 つの文書のどれかを、記事の欄に出す。 */
export function Docs({ session }: { session: Session }) {
  const { id } = useParams();
  const documents = useDocuments();
  const text = useContext(SearchText);
  const words = useText(TEXT);

  if (id) {
    return <Reader id={id} index={documents.data ?? []} repository={session.platform.repository} />;
  }
  if (text.trim()) return <Hits text={text.trim()} />;
  if (documents.isPending) return <Loading label={words.loading} />;
  if (documents.isLoadingError) {
    return <ErrorState error={documents.error} onRetry={() => documents.refetch()} />;
  }
  return <Index documents={documents.data} />;
}

/** 文書の題名のリンク。番号でも探せるように、番号を前に付ける。 */
function Title({ document }: { document: DocumentSummary }) {
  return (
    <Link to={documentPath(document)}>
      <span className="docs__id">{document.id}</span> {document.title}
    </Link>
  );
}

function Index({ documents }: { documents: DocumentSummary[] }) {
  const { hash } = useLocation();
  const text = useText(TEXT);
  const kinds = useText(KINDS);

  // サイドバーのカテゴリーから来たときは、その種類のところへ移る。
  useEffect(() => {
    if (hash) window.document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
  }, [hash]);

  return (
    <>
      <header className="entry">
        <h1 className="entry__title">{text.title}</h1>
        <div className="entry__body">
          <p>{text.lead}</p>
        </div>
      </header>
      {documents.length === 0 && <Empty title={text.none} />}
      {kinds.map(({ kind, label, note }) => {
        const items = documents.filter((document) => document.kind === kind);
        if (items.length === 0) return null;
        return (
          <section className="entry docs__kind" key={kind} id={kind} aria-label={label}>
            <h2 className="entry__title">{label}</h2>
            <p className="entry__note">{note}</p>
            <ul className="linklist entry__body">
              {items.map((document) => (
                <li key={document.id}>
                  <Title document={document} />
                  <span className="linklist__meta">{document.updated}</span>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

function Hits({ text }: { text: string }) {
  const search = useDocumentSearch(text);
  const words = useText(TEXT);
  const hits = search.data;
  return (
    <section className="entry" aria-labelledby="hits-title">
      <h1 className="entry__title" id="hits-title">
        {words.hits}
      </h1>
      <p className="entry__note">{words.searched(text, hits?.length ?? 0)}</p>
      <div className="entry__body">
        {search.isLoadingError ? (
          <ErrorState error={search.error} onRetry={() => search.refetch()} />
        ) : !hits ? (
          <Loading label={words.searching} rows={2} />
        ) : hits.length === 0 ? (
          <Empty title={words.notFound}>
            <p>{words.tryOther}</p>
          </Empty>
        ) : (
          <ul className="linklist">
            {hits.map((hit) => (
              <li key={hit.id}>
                <Title document={hit} />
                <span className="linklist__meta">{hit.updated}</span>
                <span className="linklist__snippet">{hit.snippet}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

type Heading = { id: string; text: string; level: number };

function Reader({
  id,
  index,
  repository,
}: {
  id: string;
  index: DocumentSummary[];
  repository: string;
}) {
  const document_ = useDocument(id);
  const text = useText(TEXT);
  const kinds = useText(KINDS);
  const article = useRef<HTMLElement>(null);
  const [headings, setHeadings] = useState<Heading[]>([]);
  const { hash } = useLocation();
  const markdown = document_.data?.markdown;

  // 表示した本文から、見出しの一覧を作る。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 本文が変わったら、作り直す
  useEffect(() => {
    const found = article.current?.querySelectorAll<HTMLElement>("h2[id], h3[id]") ?? [];
    setHeadings(
      Array.from(found, (element) => ({
        id: element.id,
        text: element.textContent ?? "",
        level: Number(element.tagName.slice(1)),
      })),
    );
  }, [markdown]);

  // 文書を開いたら先頭へ、見出しを指定していればその位置へ。
  useArrival(id, Boolean(markdown));

  if (document_.isPending) return <Loading label={text.loading} rows={2} />;
  if (document_.isLoadingError) {
    return <ErrorState error={document_.error} onRetry={() => document_.refetch()} />;
  }
  const current = document_.data;
  if (!current) return <Empty title={text.missing} />;
  // 学習資料の章は、学習の画面で開く（章の一覧と、読み終えた印がある）。
  if (current.kind === "learn") return <Navigate to={`${documentPath(current)}${hash}`} replace />;

  const status = text.status[current.status];
  const tone = TONE[current.status] ?? "neutral";
  const kind = kinds.find((item) => item.kind === current.kind);
  // 同じ種類の中での、前と次。
  const siblings = index.filter((document) => document.kind === current.kind);
  const position = siblings.findIndex((document) => document.id === current.id);
  const previous = position > 0 ? siblings[position - 1] : undefined;
  const next = position >= 0 ? siblings[position + 1] : undefined;
  const list = kind ? `/docs#${kind.kind}` : "/docs";

  const contents = headings.length > 1 && (
    <div className="toc">
      {headings.map((heading) => (
        <a key={heading.id} href={`#${heading.id}`} data-level={heading.level}>
          {heading.text}
        </a>
      ))}
    </div>
  );

  return (
    <>
      <Side>
        {contents && (
          <Module title={text.contents} nav sticky>
            {contents}
          </Module>
        )}
      </Side>

      <article ref={article} className="entry">
        <p className="entry__stamp">
          <time className="entry__date" dateTime={current.updated}>
            {current.updated}
          </time>
          {status && <Badge tone={tone}>{status}</Badge>}
        </p>
        <TranslationNotice document={current} repository={repository} />
        {/* サイドバーが本文の下に回る幅では、見出しの一覧を、ここでたたんで出す（docs.css）。 */}
        {contents && (
          <details className="contents">
            <summary>{text.contents}</summary>
            <nav aria-label={text.contents}>{contents}</nav>
          </details>
        )}
        <div className="prose">
          <Markdown
            markdown={current.markdown}
            current={current}
            index={index}
            repository={repository}
          />
        </div>
        <footer className="entry__foot">
          {kind && (
            <span>
              {text.category} <Link to={list}>{kind.label}</Link>
            </span>
          )}
          <span>
            {text.number} <span className="mono">{current.id}</span>
          </span>
          <span>
            {text.updated} {current.updated}
          </span>
          <span>
            <a
              href={`https://github.com/${repository}/blob/main/docs/${current.path}`}
              target="_blank"
              rel="noreferrer"
            >
              {text.github}
              <ArrowUpRight size={13} aria-hidden="true" style={{ verticalAlign: "-2px" }} />
            </a>
          </span>
        </footer>
      </article>

      <nav className="pager" aria-label={text.pager}>
        <span>{previous && <Link to={`/docs/${previous.id}`}>« {previous.title}</Link>}</span>
        <Link to={list}>{text.list}</Link>
        <span className="pager__next">
          {next && <Link to={`/docs/${next.id}`}>{next.title} »</Link>}
        </span>
      </nav>
    </>
  );
}

/** 英語の画面で、日本語版を出しているときと、訳が古いときの知らせ。本文の上に出す（学習の画面でも使う）。 */
export function TranslationNotice({
  document,
  repository,
}: {
  document: DocumentSummary;
  repository: string;
}) {
  const text = useText(TEXT);
  const { language } = useLanguage();
  const notice =
    language === "en" && document.language === "ja"
      ? text.japaneseOnly
      : document.stale
        ? text.stale
        : "";
  if (!notice) return null;
  return (
    <p className="callout callout--warn docs__translation" role="note">
      {notice}{" "}
      {document.source_path && (
        <a
          href={`https://github.com/${repository}/blob/main/docs/${document.source_path}`}
          target="_blank"
          rel="noreferrer"
        >
          {text.original}
        </a>
      )}
    </p>
  );
}
