// 全体の枠。上から、題字の帯、メニュー、記事とサイドバー、奥付。昔のブログの並び。
import { CircleCheck, CircleDashed, FlaskConical, Languages, Menu, Search, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate, useNavigationType } from "react-router";
import { type Demo, post, type Session, useDocuments } from "../api";
import { defineText, LANGUAGES, type Language, useLanguage, useText } from "../i18n";
import { KINDS } from "../kinds";
import { SITE_URL } from "../template";
import { Badge } from "./Badge";
import { Callout } from "./Callout";
import { Module, SearchText, SideSlot } from "./Frame";

const TEXT = defineText(
  {
    items: {
      home: "ホーム",
      diagram: "構成図",
      ledger: "台帳",
      costs: "費用",
      addresses: "IP アドレス",
      teams: "チーム",
      requests: "申請",
      consult: "相談",
      docs: "文書",
      learn: "学習",
      admin: "管理",
    },
    skip: "本文へ移動",
    title: "セルフサービスポータル",
    subtitle: (name: string) => `${name} ── Azure を使う人のための窓口`,
    openMenu: "メニューを開く",
    closeMenu: "メニューを閉じる",
    menu: "メニュー",
    search: "文書を探す",
    language: "表示する言語",
    sidebar: "サイドバー",
    source: "このポータルと基盤のソース:",
    intro: "ポータルの紹介",
    top: "▲ ページの先頭へ",
    profile: "プロフィール",
    admin: "基盤管理者",
    user: "利用者",
    signOut: "サインアウト",
    platform: "基盤の状態",
    name: "名前",
    profileName: "構成",
    state: "状態",
    destroying: "削除中",
    deploying: "デプロイ中",
    deployed: "デプロイ済み",
    notDeployed: "未デプロイ",
    categories: "カテゴリー",
    demo: "見本のデータ",
    demoNote: "見本のデータで表示しています",
    persona: "役",
    platformState: "基盤",
    unreadable: "いま、Azure から読み取れません",
    unreadableBody:
      "Azure を読む画面（サブスクリプション、費用、構成図など）は、出ないか、古い内容のままです。文書、申請の一覧、基盤のデプロイの進み具合は、見られます。読めるようになると、この知らせは自動で消えます。長く続くときは、Azure の状態のページ（status.azure.com）を確かめてください。",
    personaOption: (name: string, label: string) => `${name}（${label}）`,
  },
  {
    items: {
      home: "Home",
      diagram: "Diagram",
      ledger: "Ledger",
      costs: "Costs",
      addresses: "IP addresses",
      teams: "Teams",
      requests: "Requests",
      consult: "Advice",
      docs: "Documents",
      learn: "Course",
      // 「Administration」は、幅 1280px で 2 行に折り返す。
      admin: "Admin",
    },
    skip: "Skip to content",
    title: "Self-service portal",
    subtitle: (name: string) => `${name} ── the front desk for people who use Azure`,
    openMenu: "Open the menu",
    closeMenu: "Close the menu",
    menu: "Menu",
    search: "Search documents",
    language: "Language",
    sidebar: "Sidebar",
    source: "Source of this portal and platform:",
    intro: "About this portal",
    top: "▲ Back to top",
    profile: "Profile",
    admin: "Platform administrator",
    user: "User",
    signOut: "Sign out",
    platform: "Platform",
    name: "Name",
    profileName: "Profile",
    state: "State",
    destroying: "Destroying",
    deploying: "Deploying",
    deployed: "Deployed",
    notDeployed: "Not deployed",
    categories: "Categories",
    demo: "Sample data",
    demoNote: "Showing sample data",
    persona: "Role",
    platformState: "Platform",
    unreadable: "Azure cannot be read right now",
    unreadableBody:
      "Pages that read Azure (subscriptions, costs, the diagram and so on) do not appear or keep their old content. Documents, the list of requests and the progress of platform deployments still work. This notice goes away by itself when Azure can be read again. If it lasts, check the Azure status page (status.azure.com).",
    personaOption: (name: string, label: string) => `${name} (${label})`,
  },
);

// admin: 基盤管理者にだけ出す項目。
const ITEMS: {
  to: string;
  item: keyof (typeof TEXT)["ja"]["items"];
  end?: boolean;
  admin?: boolean;
}[] = [
  { to: "/", item: "home", end: true },
  { to: "/diagram", item: "diagram" },
  { to: "/ledger", item: "ledger" },
  { to: "/costs", item: "costs" },
  { to: "/addresses", item: "addresses" },
  { to: "/teams", item: "teams" },
  { to: "/requests", item: "requests" },
  { to: "/consult", item: "consult" },
  { to: "/docs", item: "docs" },
  { to: "/learn", item: "learn", admin: true },
  { to: "/admin", item: "admin", admin: true },
];

/**
 * タブと履歴の題名を、画面の見出しと、いまの言語のサイト名にする。ホームは、サイト名だけ。
 * 見出しは、読み込みが終わってから出る画面が多いので、本文の変化を見て合わせる。
 */
function useTitle(site: string, home: boolean) {
  useEffect(() => {
    const set = () => {
      const heading = home ? "" : document.querySelector("main h1")?.textContent?.trim();
      const title = heading ? `${heading} | ${site}` : site;
      if (document.title !== title) document.title = title;
    };
    set();
    const observer = new MutationObserver(set);
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [site, home]);
}

export function Shell({ session, children }: { session: Session; children: ReactNode }) {
  const text = useText(TEXT);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  useTitle(text.title, location.pathname === "/");

  const navigation = useNavigationType();

  // 画面を移ったら、たたんだメニューを閉じる。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 場所が変わったときにだけ閉じる
  useEffect(() => setOpen(false), [location.pathname]);

  // 画面を移ったら、先頭から見せる。戻る・進むでは、読んでいた位置に戻す（arrival.ts）。
  // 文書の中の見出しへのリンク（#）では、その見出しへ移る。同じ画面の中の切り替え（タブなど）では、動かさない。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 画面が変わったときにだけ動かす
  useEffect(() => {
    if (navigation !== "POP" && !location.hash) window.scrollTo({ top: 0 });
  }, [location.pathname]);

  // 探した結果は、文書の一覧の場所に出す。そこから文書を開いたり、ほかへ移ったりしたら、探すのを終える。
  useEffect(() => {
    if (location.pathname !== "/docs" || location.hash) setQuery("");
  }, [location.pathname, location.hash]);

  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);

  const search = (value: string) => {
    setQuery(value);
    if (location.pathname !== "/docs" || location.hash) navigate("/docs");
  };

  return (
    <>
      <a className="skip-link" href="#content">
        {text.skip}
      </a>
      {session.demo && <DemoBar demo={session.demo} />}
      <div className="site">
        {/* 幅の狭い画面では、この 2 つを画面の上に残す（layout.css）。 */}
        <div className="masthead">
          <header className="banner">
            <Link to="/" className="banner__title">
              <span className="banner__mark" aria-hidden="true">
                <svg viewBox="0 0 32 32" width="20" height="20" role="presentation">
                  <path d="M6 23.5 16 7l10 16.5h-5.2L16 15.4l-4.8 8.1z" fill="currentColor" />
                </svg>
              </span>
              {text.title}
            </Link>
            <p className="banner__sub">{text.subtitle(session.platform.name)}</p>
            <button
              type="button"
              className="banner__menu"
              aria-label={open ? text.closeMenu : text.openMenu}
              aria-expanded={open}
              aria-controls="menu"
              onClick={() => setOpen(!open)}
            >
              {open ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
            </button>
          </header>

          <nav id="menu" className="gnav" aria-label={text.menu} data-open={open}>
            <div className="gnav__links">
              {ITEMS.filter((item) => !item.admin || session.user.admin).map(
                ({ to, item, end }) => (
                  <NavLink key={to} to={to} end={end} className="gnav__link">
                    {text.items[item]}
                  </NavLink>
                ),
              )}
            </div>
            <div className="gnav__tools">
              <search className="gnav__search">
                <label className="field">
                  <Search className="field__icon" size={15} aria-hidden="true" />
                  <span className="visually-hidden">{text.search}</span>
                  <input
                    type="search"
                    placeholder={text.search}
                    value={query}
                    onChange={(event) => search(event.target.value)}
                  />
                </label>
              </search>
              <LanguageSwitch label={text.language} />
            </div>
          </nav>
        </div>

        <div className="columns">
          <main id="content" tabIndex={-1}>
            {!session.platform.azure_readable && (
              <Callout tone="warn" title={text.unreadable}>
                <p>{text.unreadableBody}</p>
              </Callout>
            )}
            <SideSlot value={slot}>
              <SearchText value={query}>{children}</SearchText>
            </SideSlot>
          </main>
          <aside className="side" aria-label={text.sidebar}>
            <Profile session={session} />
            <Platform platform={session.platform} />
            <Categories />
            <div ref={setSlot} className="side__slot" />
          </aside>
        </div>

        <footer className="footer">
          <span>
            {text.source}{" "}
            <a
              href={`https://github.com/${session.platform.repository}`}
              target="_blank"
              rel="noreferrer"
            >
              {session.platform.repository}
            </a>
          </span>
          {/* 公開の紹介ページ。ほかの人に、ポータルを紹介するときに使う。 */}
          <a href={SITE_URL} target="_blank" rel="noreferrer">
            {text.intro}
          </a>
          <button
            type="button"
            className="button button--ghost"
            onClick={() => window.scrollTo({ top: 0 })}
          >
            {text.top}
          </button>
        </footer>
      </div>
    </>
  );
}

/** 表示する言語を選ぶ。選んだ言語は、ブラウザーに覚えておく。 */
export function LanguageSwitch({ label }: { label: string }) {
  const { language, setLanguage } = useLanguage();
  return (
    <label className="language">
      <Languages size={15} aria-hidden="true" />
      <span className="visually-hidden">{label}</span>
      <select value={language} onChange={(event) => setLanguage(event.target.value as Language)}>
        {LANGUAGES.map((item) => (
          <option key={item.language} value={item.language} lang={item.language}>
            {item.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function Profile({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { user, demo } = session;
  return (
    <Module title={text.profile}>
      <div className="profile">
        <span className="profile__picture" aria-hidden="true">
          {user.name.slice(0, 1)}
        </span>
        <div className="profile__text">
          <p className="profile__name" title={user.email}>
            {user.name}
          </p>
          <p className="profile__role">{user.admin ? text.admin : text.user}</p>
        </div>
      </div>
      {!demo && (
        <p className="module__more">
          <a href="/.auth/logout">{text.signOut}</a>
        </p>
      )}
    </Module>
  );
}

function Platform({ platform }: { platform: Session["platform"] }) {
  const text = useText(TEXT);
  return (
    <Module title={text.platform}>
      <dl className="kv">
        <dt>{text.name}</dt>
        <dd>{platform.name}</dd>
        <dt>{text.profileName}</dt>
        <dd className="mono">{platform.profile}</dd>
        <dt>{text.state}</dt>
        <dd>
          {platform.operation ? (
            <Badge tone="info" icon={CircleDashed}>
              {platform.operation.action === "destroy" ? text.destroying : text.deploying}
            </Badge>
          ) : platform.deployed ? (
            <Badge tone="ok" icon={CircleCheck}>
              {text.deployed}
            </Badge>
          ) : (
            <Badge tone="warn" icon={CircleDashed}>
              {text.notDeployed}
            </Badge>
          )}
        </dd>
      </dl>
    </Module>
  );
}

/** 文書の種類と、その数。押すと、文書の一覧の、その種類のところへ移る。 */
function Categories() {
  const text = useText(TEXT);
  const kinds = useText(KINDS);
  const documents = useDocuments();
  if (!documents.data) return null;
  const counted = kinds
    .map((item) => ({
      ...item,
      count: documents.data.filter((document) => document.kind === item.kind).length,
    }))
    .filter((item) => item.count > 0);
  if (counted.length === 0) return null;
  return (
    <Module title={text.categories} nav>
      <ul className="module__list">
        {counted.map(({ kind, label, count }) => (
          <li key={kind}>
            <Link to={`/docs#${kind}`}>{label}</Link> ({count})
          </li>
        ))}
      </ul>
    </Module>
  );
}

/** 見本のデータで動いているときの帯。役と、基盤の状態を切り替える。 */
function DemoBar({ demo }: { demo: Demo }) {
  const text = useText(TEXT);
  const choosePersona = (key: string) => {
    // biome-ignore lint/suspicious/noDocumentCookie: 見本のデータのときだけ使う。Cookie Store API は対応していないブラウザーがある
    document.cookie = `${demo.persona_cookie}=${key}; path=/; SameSite=Lax`;
    window.location.assign("/");
  };
  const chooseState = async (key: string) => {
    await post("/api/demo/state", { state: key });
    window.location.reload();
  };

  return (
    <div className="demobar" role="note">
      <div className="demobar__inner">
        <span className="demobar__title">
          <FlaskConical size={15} aria-label={text.demo} />
          <span>{text.demoNote}</span>
        </span>
        <label>
          {text.persona}
          <select
            aria-label={text.persona}
            value={demo.persona}
            onChange={(event) => choosePersona(event.target.value)}
          >
            {demo.personas.map((persona) => (
              <option key={persona.key} value={persona.key}>
                {text.personaOption(persona.name, persona.label)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {text.platformState}
          <select
            aria-label={text.platformState}
            value={demo.state}
            onChange={(event) => chooseState(event.target.value)}
          >
            {demo.states.map((state) => (
              <option key={state.key} value={state.key}>
                {state.label}
              </option>
            ))}
          </select>
        </label>
      </div>
    </div>
  );
}
