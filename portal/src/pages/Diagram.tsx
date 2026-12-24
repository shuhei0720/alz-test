// 構成図。Azure にあるものを、設定と、パイプラインの実行状況に重ねて見せる
// （docs/design/DES-007-portal.md の 9.1）。
// どの要素が、どの要素の中にあるかは、API が決める。ここは、それを入れ子の箱として描くだけ。
// 箱は、幅に合わせて折り返す。幅の狭い画面では、縦に積まれる。

import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight,
  Boxes,
  Box as BoxIcon,
  BrickWall,
  Check,
  CircleDashed,
  Diff,
  FolderTree,
  Globe,
  KeyRound,
  Layers,
  Link2,
  List as ListIcon,
  LoaderCircle,
  type LucideIcon,
  MapPin,
  Maximize2,
  Minimize2,
  Network,
  Package,
  Router,
  ScrollText,
  Search,
  ShieldCheck,
  ShieldHalf,
  Signpost,
  SquareTerminal,
  Trash2,
  Unlink2,
  Waypoints,
  Workflow,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
  type DiagramElement,
  type DiagramNode,
  type DiagramView,
  type ElementState,
  type Insight,
  type Session,
  useDiagram,
  useInsights,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { ErrorState, Loading } from "../components/States";
import { money } from "../format";
import { defineText, locale, useText } from "../i18n";
import { stackLabel } from "../stacks";
import { when } from "./Requests";

type Known = Exclude<ElementState, "">;

const TEXT = defineText(
  {
    states: {
      destroying: "削除中",
      deploying: "デプロイ中",
      failed: "失敗",
      drifted: "差分あり",
      ok: "正常",
      missing: "未デプロイ",
    },
    kinds: {
      "management-group": "管理グループ",
      subscription: "サブスクリプション",
      hub: "ハブ VNet",
      spoke: "スポーク VNet",
      "network-manager": "Virtual Network Manager",
      dns: "Private DNS",
      workspace: "Log Analytics",
      policy: "Azure Policy",
      region: "リージョン",
      shared: "リージョンによらないもの",
      firewall: "Azure Firewall",
      gateway: "仮想ネットワーク ゲートウェイ",
      bastion: "Azure Bastion",
      resolver: "DNS Private Resolver",
      ddos: "DDoS Protection",
      stack: "スタック",
      "landing-zone": "払い出し",
    } as Record<string, string>,
    links: { connected: "ハブと接続済み", pending: "ハブとの接続待ち" },
    title: "構成図",
    note: "Azure にあるものを読んで、そのまま描いています",
    lastRead: "── 最後に読んだのは",
    loading: "構成図を読み込んでいます",
    views: "切り口",
    search: "構成図の中を探す",
    searchPlaceholder: "名前やアドレスで探す",
    zoomOut: "縮小",
    zoomIn: "拡大",
    zoom: (percent: number) => `いまの大きさは ${percent}%。元の大きさに戻す`,
    zoomReset: "元の大きさに戻す",
    showDiagram: "図で見る",
    showList: "一覧で見る",
    leaveLarge: "元の画面に戻る",
    large: "大きく表示",
    filter: "状態で絞り込む",
    clear: "絞り込みをやめる",
    hits: (hits: number, shown: number) => `${shown} 個のうち、${hits} 個が当てはまります。`,
    active: "パイプラインが動いています。動いている間は、数秒おきに読み直します。",
    canvas: (title: string) => `${title}の図`,
    notDeployedTitle: "基盤は、まだデプロイされていません",
    notDeployed: "設定にあるものを「未デプロイ」として描いています。",
    noPipelineTitle: "パイプラインの実行状況を読めません",
    noPipeline: "状態は、Azure にあるかどうかだけで出しています。",
    staleTitle: "最新の状態を読めませんでした",
    stale: "最後に読めたときの図を出しています。",
    list: (title: string) => `${title}の一覧`,
    name: "名前",
    kind: "種類",
    state: "状態",
    parent: "どこにあるか",
    detail: "補足",
    costThisMonth: "今月の費用",
    cost: (total: string, forecast: string) => `${total}（月末の見込み ${forecast}）`,
    pending: "集計中",
    failed: "読めませんでした",
    secureScore: "セキュアスコア",
    notScored: "まだ採点されていません",
    noncompliant: "ポリシーの非準拠",
    count: (count: number) => `${count} 件`,
    advisor: "推奨事項",
    high: (count: number) => `（ほかに、重大度「高」のセキュリティの推奨事項 ${count} 件）`,
    selected: "選んだ要素",
    close: "閉じる",
    since: { before: "（もとになった実行が始まったのは ", after: "）" },
    stack: "作るスタック",
    details: "費用と準拠をくわしく見る",
    consult: "このサブスクリプションについて相談する",
    request: "このサブスクリプションについて申請する",
    admin: "デプロイと削除の画面へ",
    run: "もとになった実行を GitHub で見る",
  },
  {
    states: {
      destroying: "Destroying",
      deploying: "Deploying",
      failed: "Failed",
      drifted: "Drifted",
      ok: "Healthy",
      missing: "Not deployed",
    },
    kinds: {
      "management-group": "Management group",
      subscription: "Subscription",
      hub: "Hub VNet",
      spoke: "Spoke VNet",
      "network-manager": "Virtual Network Manager",
      dns: "Private DNS",
      workspace: "Log Analytics",
      policy: "Azure Policy",
      region: "Region",
      shared: "Not tied to a region",
      firewall: "Azure Firewall",
      gateway: "Virtual network gateway",
      bastion: "Azure Bastion",
      resolver: "DNS Private Resolver",
      ddos: "DDoS Protection",
      stack: "Stack",
      "landing-zone": "Landing zone",
    },
    links: { connected: "Connected to the hub", pending: "Waiting to connect to the hub" },
    title: "Architecture diagram",
    note: "Drawn directly from what is in Azure",
    lastRead: "── last read at",
    loading: "Loading the architecture diagram",
    views: "Views",
    search: "Search the diagram",
    searchPlaceholder: "Search by name or address",
    zoomOut: "Zoom out",
    zoomIn: "Zoom in",
    zoom: (percent: number) => `The size is ${percent}%. Reset to the original size`,
    zoomReset: "Reset to the original size",
    showDiagram: "Show as a diagram",
    showList: "Show as a list",
    leaveLarge: "Back to the page",
    large: "Expand",
    filter: "Filter by state",
    clear: "Clear the filters",
    hits: (hits: number, shown: number) =>
      `${hits} of ${shown} ${hits === 1 ? "matches" : "match"}. `,
    active: "A pipeline is running. While it runs, the diagram is read again every few seconds.",
    canvas: (title: string) => `Diagram of ${title}`,
    notDeployedTitle: "The platform is not deployed yet",
    notDeployed: "What is in the configuration is drawn as “Not deployed”.",
    noPipelineTitle: "Cannot read the pipeline runs",
    noPipeline: "The state shows only whether each item exists in Azure.",
    staleTitle: "Could not read the latest state",
    stale: "Showing the diagram from the last successful read.",
    list: (title: string) => `List of ${title}`,
    name: "Name",
    kind: "Kind",
    state: "State",
    parent: "Located in",
    detail: "Details",
    costThisMonth: "Cost this month",
    cost: (total: string, forecast: string) => `${total} (month-end forecast ${forecast})`,
    pending: "Calculating",
    failed: "Could not read",
    secureScore: "Secure score",
    notScored: "Not scored yet",
    noncompliant: "Policy noncompliance",
    count: (count: number) => `${count}`,
    advisor: "Recommendations",
    high: (count: number) =>
      count === 1
        ? " (plus 1 high-severity security recommendation)"
        : ` (plus ${count} high-severity security recommendations)`,
    selected: "Selected element",
    close: "Close",
    since: { before: " (the run this is based on started at ", after: ")" },
    stack: "Created by the stack",
    details: "See costs and compliance in detail",
    consult: "Ask for advice about this subscription",
    request: "Make a request for this subscription",
    admin: "Go to deploying and destroying",
    run: "See the run on GitHub",
  },
);
type Words = (typeof TEXT)["ja"];

// 状態。重いものから並べる。色だけに頼らず、記号と文字を必ず出す。呼び方は TEXT.states。
const STATES: Record<
  Known,
  { tone: "neutral" | "ok" | "warn" | "danger" | "info"; icon: LucideIcon }
> = {
  destroying: { tone: "warn", icon: Trash2 },
  deploying: { tone: "info", icon: LoaderCircle },
  failed: { tone: "danger", icon: X },
  drifted: { tone: "warn", icon: Diff },
  ok: { tone: "ok", icon: Check },
  missing: { tone: "neutral", icon: CircleDashed },
};
const ORDER = Object.keys(STATES) as Known[];

// 要素の種類の絵。呼び方は TEXT.kinds。
const KINDS: Record<string, LucideIcon> = {
  "management-group": FolderTree,
  subscription: KeyRound,
  hub: Waypoints,
  spoke: Network,
  "network-manager": Workflow,
  dns: Globe,
  workspace: ScrollText,
  policy: ShieldCheck,
  region: MapPin,
  shared: Boxes,
  firewall: BrickWall,
  gateway: Router,
  bastion: SquareTerminal,
  resolver: Signpost,
  ddos: ShieldHalf,
  stack: Layers,
  "landing-zone": Package,
};

// ハブとスポークの、つながり方。呼び方は TEXT.links。
const LINKS = {
  connected: Link2,
  pending: Unlink2,
};

const ZOOMS = [0.5, 0.65, 0.8, 1, 1.25, 1.5];

type Tree = { element: DiagramElement; link: DiagramNode["link"]; children: Tree[] };

/** 切り口の中の要素を、入れ子に組む。 */
function grow(view: DiagramView, elements: Map<string, DiagramElement>): Tree[] {
  const trees = new Map<string, Tree>();
  for (const node of view.nodes) {
    const element = elements.get(node.id);
    if (element) trees.set(node.id, { element, link: node.link, children: [] });
  }
  const top: Tree[] = [];
  for (const node of view.nodes) {
    const tree = trees.get(node.id);
    if (tree) (trees.get(node.parent)?.children ?? top).push(tree);
  }
  return top;
}

function nameOf(element: DiagramElement) {
  return element.kind === "stack" ? stackLabel(element.name) : element.name;
}

function kindOf(text: Words, element: DiagramElement) {
  const icon = KINDS[element.kind];
  return icon ? { label: text.kinds[element.kind] ?? "", icon } : { label: "", icon: BoxIcon };
}

/** 探す言葉が、この要素のどこかにあるか。 */
function mentions(text: Words, element: DiagramElement, query: string) {
  const words = [nameOf(element), element.name, element.detail, kindOf(text, element).label];
  const all = [...words, ...element.facts.map(([, value]) => value)].join("\n").toLowerCase();
  return all.includes(query.trim().toLowerCase());
}

export function Diagram({ session }: { session: Session }) {
  const text = useText(TEXT);
  const diagram = useDiagram();
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState("");
  const [wanted, setWanted] = useState<Known[]>([]);
  const [selected, setSelected] = useState("");
  const [zoom, setZoom] = useState(3);
  const [large, setLarge] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (large) dialog.current?.showModal();
  }, [large]);

  // 動いていたものが終わったら、基盤の状態（枠が持っている）と、サブスクリプションを読み直す。
  const active = diagram.data?.active ?? false;
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !active) {
      client.invalidateQueries({ queryKey: ["session"] });
      client.invalidateQueries({ queryKey: ["subscriptions"] });
    }
    wasActive.current = active;
  }, [active, client]);

  const title = (
    <header className="entry">
      <h1 className="entry__title">{text.title}</h1>
      <p className="entry__note">
        {text.note}
        {diagram.dataUpdatedAt > 0 && (
          <>
            {" "}
            {text.lastRead}{" "}
            <time dateTime={new Date(diagram.dataUpdatedAt).toISOString()}>
              {new Intl.DateTimeFormat(locale(), { timeStyle: "medium" }).format(
                diagram.dataUpdatedAt,
              )}
            </time>
          </>
        )}
      </p>
    </header>
  );

  if (!diagram.data) {
    return (
      <>
        {title}
        {diagram.isPending ? (
          <Loading label={text.loading} />
        ) : (
          <ErrorState error={diagram.error} onRetry={() => diagram.refetch()} />
        )}
      </>
    );
  }

  const { data } = diagram;
  const elements = new Map(data.elements.map((element) => [element.id, element]));
  const view = data.views.find((found) => found.key === params.get("view")) ?? data.views[0];
  if (!view) return title;
  const listed = params.get("show") === "list";
  const shown = view.nodes.flatMap((node) => elements.get(node.id) ?? []);
  const parents = new Map(view.nodes.map((node) => [node.id, elements.get(node.parent)]));
  const filtering = query.trim() !== "" || wanted.length > 0;
  const matches = (element: DiagramElement) =>
    (wanted.length === 0 || wanted.some((state) => state === element.state)) &&
    mentions(text, element, query);
  const hits = shown.filter(matches);
  const chosen = elements.get(selected);

  /** いまの絞り込みを残したまま、切り口や見せ方を変える行き先。 */
  const to = (change: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(change)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    return `?${next}`;
  };
  const toggle = (state: Known) =>
    setWanted(wanted.includes(state) ? wanted.filter((one) => one !== state) : [...wanted, state]);
  const context: Context = {
    selected,
    select: (id) => setSelected(id === selected ? "" : id),
    filtering,
    matches,
  };

  const frame = (
    <div>
      <nav className="tabs" aria-label={text.views}>
        {data.views.map((found) => (
          <Link
            key={found.key}
            to={to({ view: found.key })}
            replace
            aria-current={found.key === view.key ? "page" : undefined}
          >
            {found.title}
          </Link>
        ))}
      </nav>

      <div className="dg-tools">
        <label className="field dg-tools__search">
          <Search className="field__icon" size={15} aria-hidden="true" />
          <span className="visually-hidden">{text.search}</span>
          <input
            type="search"
            placeholder={text.searchPlaceholder}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="dg-tools__buttons">
          {!listed && (
            <>
              <button
                type="button"
                className="button button--ghost button--icon"
                aria-label={text.zoomOut}
                title={text.zoomOut}
                disabled={zoom === 0}
                onClick={() => setZoom(zoom - 1)}
              >
                <ZoomOut size={16} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="button button--ghost dg-tools__zoom"
                aria-label={text.zoom(Math.round((ZOOMS[zoom] ?? 1) * 100))}
                title={text.zoomReset}
                onClick={() => setZoom(3)}
              >
                {Math.round((ZOOMS[zoom] ?? 1) * 100)}%
              </button>
              <button
                type="button"
                className="button button--ghost button--icon"
                aria-label={text.zoomIn}
                title={text.zoomIn}
                disabled={zoom === ZOOMS.length - 1}
                onClick={() => setZoom(zoom + 1)}
              >
                <ZoomIn size={16} aria-hidden="true" />
              </button>
            </>
          )}
          <button
            type="button"
            className="button button--ghost"
            onClick={() => setParams(to({ show: listed ? "" : "list" }), { replace: true })}
          >
            {listed ? (
              <Boxes size={16} aria-hidden="true" />
            ) : (
              <ListIcon size={16} aria-hidden="true" />
            )}
            {listed ? text.showDiagram : text.showList}
          </button>
          <button
            type="button"
            className="button button--ghost"
            onClick={() => (large ? dialog.current?.close() : setLarge(true))}
          >
            {large ? (
              <Minimize2 size={16} aria-hidden="true" />
            ) : (
              <Maximize2 size={16} aria-hidden="true" />
            )}
            {large ? text.leaveLarge : text.large}
          </button>
        </div>
      </div>

      {/* biome-ignore lint/a11y/useSemanticElements: ボタンをまとめるだけで、入力欄の組ではない */}
      <div className="dg-chips" role="group" aria-label={text.filter}>
        {ORDER.map((state) => {
          const { icon: Icon } = STATES[state];
          const count = shown.filter((element) => element.state === state).length;
          return (
            <button
              key={state}
              type="button"
              className="dg-chip"
              data-state={state}
              aria-pressed={wanted.includes(state)}
              disabled={count === 0 && !wanted.includes(state)}
              onClick={() => toggle(state)}
            >
              <Icon size={13} aria-hidden="true" />
              {text.states[state]} <span className="dg-chip__count">{count}</span>
            </button>
          );
        })}
        {filtering && (
          <button
            type="button"
            className="button button--ghost dg-chips__clear"
            onClick={() => {
              setQuery("");
              setWanted([]);
            }}
          >
            {text.clear}
          </button>
        )}
      </div>
      <p className="dg-hits" role="status">
        {filtering && text.hits(hits.length, shown.length)}
        {data.active && text.active}
      </p>

      {listed ? (
        <Rows
          title={view.title}
          rows={filtering ? hits : shown}
          parents={parents}
          context={context}
        />
      ) : (
        // biome-ignore lint/a11y/noNoninteractiveTabindex: はみ出した図を、キーボードでも動かせるようにする
        <section className="dg-canvas" aria-label={text.canvas(view.title)} tabIndex={0}>
          <ul className="dg" style={{ zoom: ZOOMS[zoom] }}>
            {grow(view, elements).map((tree) => (
              <Box key={tree.element.id} tree={tree} context={context} />
            ))}
          </ul>
        </section>
      )}

      {chosen && (
        <Sheet element={chosen} admin={session.user.admin} close={() => setSelected("")} />
      )}
    </div>
  );

  return (
    <>
      {title}
      {!session.platform.deployed && !data.active && (
        <Callout title={text.notDeployedTitle}>
          <p>{text.notDeployed}</p>
        </Callout>
      )}
      {!data.pipeline && (
        <Callout title={text.noPipelineTitle}>
          <p>{text.noPipeline}</p>
        </Callout>
      )}
      {diagram.isRefetchError && (
        <Callout tone="warn" title={text.staleTitle}>
          <p>{text.stale}</p>
        </Callout>
      )}
      {large ? (
        <dialog
          ref={dialog}
          className="dg-dialog"
          aria-label={text.title}
          onClose={() => setLarge(false)}
        >
          {frame}
        </dialog>
      ) : (
        frame
      )}
    </>
  );
}

type Context = {
  selected: string;
  select: (id: string) => void;
  /** 探す言葉か、状態で、絞り込んでいるか。 */
  filtering: boolean;
  matches: (element: DiagramElement) => boolean;
};

function StateBadge({ state }: { state: Known }) {
  const text = useText(TEXT);
  const { tone, icon } = STATES[state];
  return (
    <Badge tone={tone} icon={icon}>
      {text.states[state]}
    </Badge>
  );
}

/** 要素 1 つ。中に要素があれば、それを囲む箱になる。 */
function Box({ tree, context }: { tree: Tree; context: Context }) {
  const text = useText(TEXT);
  const { element, link, children } = tree;
  const { label, icon: Icon } = kindOf(text, element);
  const hit = context.filtering && context.matches(element);
  const state = element.state
    ? { label: text.states[element.state], icon: STATES[element.state].icon }
    : null;
  const tie = link ? { label: text.links[link], icon: LINKS[link] } : null;
  return (
    <li
      className={children.length > 0 ? "dg__node dg__node--group" : "dg__node"}
      data-state={element.state || undefined}
      data-dim={context.filtering && !hit ? "" : undefined}
      data-hit={hit ? "" : undefined}
    >
      <button
        type="button"
        className="dg__head"
        aria-pressed={context.selected === element.id}
        onClick={() => context.select(element.id)}
      >
        <Icon className="dg__icon" size={18} aria-hidden="true" />
        <span className="dg__text">
          {label && <span className="dg__kind">{label} </span>}
          <span className="dg__name">{nameOf(element)} </span>
          {element.detail && <span className="dg__detail">{element.detail} </span>}
        </span>
        {tie && (
          <span className="dg__tag" data-link={link}>
            <tie.icon size={12} aria-hidden="true" />
            {tie.label}{" "}
          </span>
        )}
        {state && (
          <span className="dg__tag" data-state={element.state}>
            <state.icon size={12} aria-hidden="true" />
            {state.label}
          </span>
        )}
      </button>
      {children.length > 0 && (
        <ul className="dg__children">
          {children.map((child) => (
            <Box key={child.element.id} tree={child} context={context} />
          ))}
        </ul>
      )}
    </li>
  );
}

/** 図と同じ内容の一覧表。 */
function Rows({
  title,
  rows,
  parents,
  context,
}: {
  title: string;
  rows: DiagramElement[];
  parents: Map<string, DiagramElement | undefined>;
  context: Context;
}) {
  const text = useText(TEXT);
  return (
    <table className="plain stack" aria-label={text.list(title)}>
      <thead>
        <tr>
          <th scope="col">{text.name}</th>
          <th scope="col">{text.kind}</th>
          <th scope="col">{text.state}</th>
          <th scope="col">{text.parent}</th>
          <th scope="col">{text.detail}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((element) => {
          const parent = parents.get(element.id);
          return (
            <tr key={element.id}>
              <th scope="row" className="plain__wrap">
                <button
                  type="button"
                  className="dg-row"
                  aria-pressed={context.selected === element.id}
                  onClick={() => context.select(element.id)}
                >
                  {nameOf(element)}
                </button>
              </th>
              <td data-label={text.kind}>{kindOf(text, element).label}</td>
              <td data-label={text.state}>
                {element.state && <StateBadge state={element.state} />}
              </td>
              <td data-label={text.parent}>{parent && nameOf(parent)}</td>
              <td data-label={text.detail}>{element.detail}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** サブスクリプションの、費用、スコア、件数。 */
function Numbers({ insight }: { insight: Insight }) {
  const text = useText(TEXT);
  const { cost } = insight;
  return (
    <>
      <dt>{text.costThisMonth}</dt>
      <dd>
        {cost.state === "ready"
          ? text.cost(money(cost.total, cost.currency), money(cost.forecast, cost.currency))
          : cost.state === "pending"
            ? text.pending
            : text.failed}
      </dd>
      <dt>{text.secureScore}</dt>
      <dd>{insight.score === null ? text.notScored : `${insight.score}%`}</dd>
      <dt>{text.noncompliant}</dt>
      <dd>{text.count(insight.noncompliant)}</dd>
      <dt>{text.advisor}</dt>
      <dd>
        {text.count(insight.advisor)}
        {insight.high > 0 && text.high(insight.high)}
      </dd>
    </>
  );
}

/** 選んだ要素の情報。図を動かしても、画面の下に残る。 */
function Sheet({
  element,
  admin,
  close,
}: {
  element: DiagramElement;
  admin: boolean;
  close: () => void;
}) {
  const text = useText(TEXT);
  const stack = element.stack && stackLabel(element.stack);
  // サブスクリプションなら、費用、スコア、件数も出す（見られるものだけ。基盤がない間は、ない）。
  const subscription = /^\/subscriptions\/([^/]+)$/.exec(element.id)?.[1] ?? "";
  const insight = useInsights().data?.[subscription];
  return (
    <section className="dg-sheet" aria-label={text.selected} aria-live="polite">
      <div className="dg-sheet__head">
        <p className="dg-sheet__kind">{kindOf(text, element).label}</p>
        <h2 className="dg-sheet__title">{nameOf(element)}</h2>
        {element.state && <StateBadge state={element.state} />}
        <button
          type="button"
          className="button button--ghost button--icon dg-sheet__close"
          aria-label={text.close}
          title={text.close}
          onClick={close}
        >
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      {element.reason && (
        <p className="dg-sheet__reason">
          {element.reason}
          {element.since && (
            <>
              {text.since.before}
              {when(element.since)}
              {text.since.after}
            </>
          )}
        </p>
      )}
      <dl className="kv">
        {stack && element.kind !== "stack" && (
          <>
            <dt>{text.stack}</dt>
            <dd>{stack}</dd>
          </>
        )}
        {element.facts.map(([label, value]) => (
          <Fragment key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </Fragment>
        ))}
        {insight && <Numbers insight={insight} />}
      </dl>
      <p className="dg-sheet__links">
        {insight && <Link to={`/subscriptions/${subscription}`}>{text.details}</Link>}
        {insight && element.landing_zone && (
          <Link to={`/consult?agent=inquiry&subscription=${subscription}`}>{text.consult}</Link>
        )}
        {element.landing_zone && (
          <Link to={`/requests/new?landing_zone=${encodeURIComponent(element.landing_zone)}`}>
            {text.request}
          </Link>
        )}
        {admin && element.kind === "stack" && <Link to="/admin">{text.admin}</Link>}
        {element.url && (
          <a href={element.url} target="_blank" rel="noreferrer">
            {text.run}
            <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        )}
      </p>
    </section>
  );
}
