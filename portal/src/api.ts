// API との通信。画面は Azure や GitHub を直接呼ばない。すべて、ポータルの API から受け取る。
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { currentLanguage, defineText, textOf } from "./i18n";

export type Session = {
  user: { name: string; email: string; admin: boolean };
  platform: {
    name: string;
    root_id: string;
    profile: string;
    deployed: boolean;
    /** Azure から読めたか。読めなかったときの deployed は、最後に読めたときのもの。 */
    azure_readable: boolean;
    repository: string;
    github_app: AppState;
    /** main が保護されているか。基盤管理者にだけ届く。確かめられないときは null。 */
    main_protected: boolean | null;
    /** 基盤のデプロイか削除が動いている間だけある。 */
    operation: { action: "deploy" | "destroy"; state: RunState } | null;
  };
  demo: Demo | null;
};

/** GitHub App の初期設定が、どこまで進んでいるか。 */
export type AppState = "none" | "created" | "installed" | "lost" | "unknown";

export type Setup = {
  state: AppState;
  slug: string;
  app_url: string;
  install_url: string;
  /** main が、PR と検査の合格を必須にしているか。確かめられないときは null。 */
  protected: boolean | null;
  rules_url: string;
  permissions: { name: string; access: "read" | "write"; purpose: string }[];
};

/** 基盤のパイプラインの実行と、その中のスタックの状態。 */
export type RunState = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "skipped";

/** 基盤のパイプラインの実行。 */
export type Run = {
  id: number;
  action: "deploy" | "destroy" | "plan" | "change" | "daily" | "manual";
  state: RunState;
  started: string;
  url: string;
  /** ポータルから起動した人。ポータルの外から起動したものは、空。 */
  by: string;
  /** GitHub の環境の承認を待って、止まっているか。 */
  approval: boolean;
};

/** スタックごとの進み具合。 */
export type Step = {
  name: string;
  state: RunState;
  phase: "" | "plan" | "apply" | "spec";
  url: string;
  /** 失敗した理由。失敗したスタックだけ。理由を書いていない失敗（ログを見る）は、空。 */
  reasons: CheckReason[];
};

/** スタックのジョブでないところ（設定の検査など）での失敗。 */
export type RunFailure = { name: string; url: string; reasons: CheckReason[] };

/** 進み具合を見せる実行。 */
export type ShownRun = Run & {
  steps: Step[];
  failures: RunFailure[];
  /** 順番を待っているときの、先に動いている実行。 */
  ahead: (Run & { steps: Step[] }) | null;
  /** 失敗したデプロイの後で、残りを適用して成功した「変更の反映」か「毎日の実行」。 */
  recovered: Run | null;
};

/** いちばん新しい「変更の反映」か「毎日の実行」が、失敗している。 */
export type BrokenRun = Run & { steps: Step[]; failures: RunFailure[] };

export type PipelineView = { runs: Run[]; shown: ShownRun | null; broken: BrokenRun | null };

/** GitHub App を作るために、GitHub へ送るもの。 */
export type Registration = { action: string; manifest: unknown };

export type Demo = {
  personas: { key: string; label: string; name: string }[];
  persona: string;
  persona_cookie: string;
  states: { key: string; label: string }[];
  state: string;
};

export type Level = "reader" | "contributor" | "owner" | "admin";

export type Subscription = {
  id: string;
  name: string;
  display_name: string;
  kind: "platform" | "landing-zone" | "other";
  landing_zone: string;
  management_group: string;
  state: string;
  level: Level;
  can_request: boolean;
};

export type DocumentKind =
  "guide" | "requirements" | "design" | "decision" | "operations" | "learn" | "other";

export type DocumentSummary = {
  id: string;
  title: string;
  kind: DocumentKind;
  status: string;
  updated: string;
  path: string;
  /** この版の言語。英語版がなく、日本語版を返したときは ja。 */
  language: "ja" | "en";
  /** 英語版で、訳したあとに日本語版（正本）が変わったもの。 */
  stale: boolean;
  /** 日本語版（正本）の場所。英語版のときだけ。 */
  source_path: string;
  /** ひとことの説明。学習資料（章）だけ。 */
  summary?: string;
  /** 読むのにかかる時間（分）。学習資料（章）だけ。 */
  minutes?: number;
};

export type DocumentBody = DocumentSummary & { markdown: string };
export type DocumentHit = DocumentSummary & { snippet: string };

/** 申請の状態。 */
export type RequestState =
  | "checking"
  | "check_failed"
  | "waiting"
  | "applying"
  | "ready"
  | "done"
  | "apply_failed"
  | "rejected"
  | "withdrawn"
  | "not_sent"
  | "open"
  | "answered";

/**
 * 申請の種類。`new` は、新しい払い出しを作る申請。`platform` は、基盤の設定を変える申請。
 * どちらも、対象の払い出しを選ばない。
 */
export type RequestKind = {
  key: string;
  title: string;
  summary: string;
  new: boolean;
  platform: boolean;
  /** チームの定義を変える申請か。対象は、払い出しではなくチーム。 */
  team: boolean;
  /** チームに入る人のアカウントを作る申請か。PR にしない。 */
  account: boolean;
};

/** 申請で変わるところ。 */
export type Change = { label: string; before: string; after: string };

/** PR の検査。 */
/** 検査が落ちた理由。パイプラインが、検査の結果に書いたもの。 */
export type CheckReason = { title: string; message: string };

export type Check = {
  name: string;
  state: "running" | "passed" | "failed";
  url: string;
  /** 落ちた理由。失敗した検査だけ。 */
  reasons: CheckReason[];
};

export type RequestItem = {
  id: string;
  /** 種類の名前。問い合わせは `inquiry`。 */
  kind: string;
  title: string;
  landing_zone: string;
  /** 払い出しの表示名。問い合わせでは、件名。 */
  display_name: string;
  at: string;
  who: string;
  /** 見ている人が出した申請か。 */
  mine: boolean;
  reason: string;
  state: RequestState;
  /** 差し戻しの理由。問い合わせでは、答え。 */
  note: string;
  decided_by: string;
  decided_at: string;
  /** GitHub の、PR か、失敗した実行のページ。 */
  url: string;
  changes: Change[];
  /** PR の検査。適用が失敗した申請では、失敗したジョブ。 */
  checks: Check[];
  /** 基盤の設定を変える申請か（払い出しを対象にしない）。 */
  platform: boolean;
  /** チームの定義を変える申請の、チームの名前。払い出しの申請では空。 */
  team: string;
  /** 予約の購入の申請の、受け付けたときの概算。出せなかったときは null。 */
  estimate: Estimate | null;
  /** アカウントの作成の申請で、作った人を、チームに入れられたか。まだ作っていなければ null。 */
  joined: boolean | null;
  /** 検査中か適用中のまま、進んでいない理由。GitHub の承認待ち、始まらない、Databricks の設定待ち。進んでいれば空。 */
  stuck: "" | "approval" | "late" | "databricks";
  /** 会社で初めての Databricks を作る申請か。途中で 1 回だけ、人の設定が要る。基盤管理者にだけ届く。 */
  first_databricks: boolean;
  /** その設定に要るもの。設定を待っているあいだと、待ちきれずに止まった後だけ、基盤管理者に届く。 */
  databricks: DatabricksSetup | null;
  /** 既存のサブスクリプションを使う払い出しで、承認の前に実行するコマンド。基盤管理者にだけ届く。要らなければ空。 */
  prepare: string;
  /** サブスクリプションを新しく作る払い出しの申請か。適用に、ふだんより長くかかる。 */
  creates: boolean;
  /** 基盤の構成の申請で、適用すると、ログの書き出し先が消せなくなる日数。ロックしないなら null。 */
  locks: number | null;
};

/** 会社で初めて Databricks を使うときの設定に要るもの。 */
export type DatabricksSetup = {
  /** できたワークスペースの入口。 */
  url: string;
  /** Databricks の管理者にする相手（基盤のパイプラインの ID）。 */
  name: string;
  application_id: string;
};

/** 受け取ったアカウント。サインインの名前とパスワードは、この応答にだけ載る。 */
export type Received = RequestItem & { upn: string; password: string };

/** 予約の購入の概算（小売価格から。期間の全体の総額）。 */
export type Estimate = {
  currency: string;
  /** 1 回の申請で新しく買う分の、合計の上限。 */
  limit: number;
  total: number;
  items: { name: string; amount: number | null; problem: string }[];
};

/** フォームに使う、JSON Schema のうち、払い出しの定義と、基盤の設定に出てくる部分。 */
export type Schema = {
  title?: string;
  description?: string;
  type?: "object" | "array" | "string" | "integer" | "boolean";
  enum?: string[];
  /** 決まった値。変えられない。 */
  const?: string;
  default?: unknown;
  properties?: Record<string, Schema>;
  /** 名前から値への対応（リージョン、タグ）の、値の形。 */
  additionalProperties?: Schema | boolean;
  /** 対応の、名前の形。 */
  propertyNames?: { pattern?: string };
  required?: string[];
  items?: Schema;
  minItems?: number;
  minimum?: number;
  maximum?: number;
  maxLength?: number;
  pattern?: string;
  /** 画面では変えられない（払い出した VNet の種別など）。値は見せる。 */
  readOnly?: boolean;
  /** 並びのうち、フォームを開いたときからある項目は、変えられない（外すことはできる。払い出したサブネット）。 */
  "x-kept"?: boolean;
  /** 有効にしたときに、何に費用がかかるか（切り替え項目）。 */
  "x-cost"?: string;
  /** いまは有効にできない理由（切り替え項目）。ある項目は、選べない。 */
  "x-unavailable"?: string;
  /** 選んだ値ごとの、ほかの項目の値（プロファイルを選ぶと、切り替え項目の値が決まる）。 */
  "x-presets"?: Record<string, Record<string, unknown>>;
  /** 選択肢の、画面に出す名前（チームの表示名など）。ないものは、値のまま出す。 */
  "x-labels"?: Record<string, string>;
};

export type RequestForm = {
  schema: Schema;
  value: Record<string, unknown>;
  /** 足すだけの申請（予約の購入、Private DNS ゾーンの作成）の、いまある項目。フォームには出さない。 */
  existing?: Record<string, unknown[]>;
};

/** 申請の内容の、直すところ。`location` は、フォームの中の位置（`/networks/japaneast/size` の形）。 */
export type Problem = { location: string; message: string };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly problems: Problem[] = [],
  ) {
    super(message);
  }
}

const TEXT = defineText(
  {
    failed: "読み込めませんでした。少し待って、もう一度試してください。",
    offline: "つながりませんでした。通信を確かめて、もう一度試してください。",
    expired:
      "サインインの期限が切れています。画面を読み込み直してサインインし直してから、もう一度試してください。この操作は、まだ実行していません。",
  },
  {
    failed: "Could not load. Wait a moment and try again.",
    offline: "Could not connect. Check your connection and try again.",
    expired:
      "Your sign-in has expired. Reload the page, sign in again, and then try again. This action has not been carried out.",
  },
);

/** サインインの画面へ送るために、読み込み直した時刻。読み込み直しを繰り返さないために覚える。 */
const RELOADED_AT = "alzportal.reloadedForSignIn";

/**
 * 読み込み直して、サインインの画面へ送る（サインインの後は、同じ画面に戻る）。
 * 1 分以内に読み込み直したばかりなら、繰り返さない（期限切れのほかの理由で、転送が続くとき）。
 */
function reloadToSignIn() {
  const last = Number(window.sessionStorage.getItem(RELOADED_AT) ?? 0);
  if (Date.now() - last < 60_000) return;
  window.sessionStorage.setItem(RELOADED_AT, String(Date.now()));
  window.location.reload();
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      // サインインの期限が切れると、組み込み認証は API への要求を、サインインの画面（別のサイト）へ転送する。
      // 転送に従うと、ブラウザーが止めて、何が起きたか分からない "Failed to fetch" になる。転送には従わず、
      // 期限切れとして扱う。API は転送を返さない。
      redirect: "manual",
      // API の返す文言（エラー、フォームの項目名など）を、画面と同じ言語にする（ADR-0048）。
      headers: {
        Accept: "application/json",
        "Accept-Language": currentLanguage(),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError(0, textOf(TEXT).offline);
  }
  if (response.status === 401 || response.type === "opaqueredirect") {
    // 読むだけなら、読み込み直してサインインし直してもらう。変える操作（申請、デプロイなど）は、
    // 読み込み直すと押したことが分からなくなるので、実行していないことを伝えるだけにする。
    if ((init?.method ?? "GET") === "GET") reloadToSignIn();
    throw new ApiError(401, textOf(TEXT).expired);
  }
  if (!response.ok) {
    let detail = textOf(TEXT).failed;
    let problems: Problem[] = [];
    try {
      const body = (await response.json()) as { detail?: unknown; problems?: Problem[] };
      if (typeof body.detail === "string") detail = body.detail;
      if (Array.isArray(body.problems)) problems = body.problems;
    } catch {
      // 本文が JSON でなければ、上の文言のままにする。
    }
    throw new ApiError(response.status, detail, problems);
  }
  return (await response.json()) as T;
}

export function get<T>(path: string): Promise<T> {
  return request<T>(path);
}

/** 消す。`post` と同じく、別のサイトからの送信を防ぐヘッダーを付ける。 */
export function remove<T>(path: string): Promise<T> {
  return request<T>(path, { method: "DELETE", headers: { "X-Alzportal-Request": "1" } });
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    // このヘッダーのないリクエストを、API は受け付けない（別のサイトからの送信を防ぐ）。
    headers: { "Content-Type": "application/json", "X-Alzportal-Request": "1" },
    body: JSON.stringify(body),
  });
}

/** これより長くほかの画面にいたら、戻ったときに読み直す。 */
const AWAY = 5 * 60_000;

/**
 * しばらくほかのタブやアプリにいて戻ったら、表示中の内容を読み直す。古い内容のまま操作させないため。
 * サインインの期限が切れていれば、読み直しで分かり、サインインの画面へ送られる。
 */
export function useRefreshAfterAway() {
  const queryClient = useQueryClient();
  useEffect(() => {
    let hiddenAt = document.hidden ? Date.now() : 0;
    const changed = () => {
      if (document.hidden) {
        hiddenAt = Date.now();
      } else if (hiddenAt && Date.now() - hiddenAt >= AWAY) {
        hiddenAt = 0;
        void queryClient.invalidateQueries();
      }
    };
    document.addEventListener("visibilitychange", changed);
    return () => document.removeEventListener("visibilitychange", changed);
  }, [queryClient]);
}

export function useSession() {
  return useQuery({
    queryKey: ["session"],
    queryFn: () => get<Session>("/api/session"),
    // 基盤のデプロイか削除が動いている間は、終わったことに気づけるように、聞き直す。
    // Azure が読めない間も、読めるようになったことに気づけるように、聞き直す。
    refetchInterval: (query) => {
      const platform = query.state.data?.platform;
      if (platform?.operation) return 10_000;
      return platform?.azure_readable === false ? 30_000 : false;
    },
  });
}

const ACTIVE: RunState[] = ["queued", "running"];

export function isActive(state: RunState | undefined) {
  return state !== undefined && ACTIVE.includes(state);
}

/** 基盤のパイプラインの履歴と、進み具合。動いている間は、3 秒おきに聞き直す。 */
export function usePipeline() {
  return useQuery({
    queryKey: ["pipeline"],
    queryFn: () => get<PipelineView>("/api/platform/pipeline"),
    refetchInterval: (query) => (isActive(query.state.data?.shown?.state) ? 3000 : false),
  });
}

/** 基盤を消すと一緒に消える、利用者のリソース（払い出しのネットワークのリソースグループに置いたもの）。 */
export type PlacedResource = {
  landing_zone: string;
  resource_group: string;
  name: string;
  type: string;
  id: string;
};

export type DestroyCheck = { readable: boolean; placed: PlacedResource[] };

/** デプロイすると、ログの書き出し先が消せなくなる日数。ロックしないなら null。 */
export type DeployCheck = { readable: boolean; lock_days: number | null };

/** デプロイの確認を開くたびに、読み直す。 */
export function useDeployCheck() {
  return useQuery({
    queryKey: ["deploy-check"],
    queryFn: () => get<DeployCheck>("/api/platform/deploy/check"),
    staleTime: 0,
    gcTime: 0,
  });
}

/** 削除の確認を開くたびに、読み直す。 */
export function useDestroyCheck() {
  return useQuery({
    queryKey: ["destroy-check"],
    queryFn: () => get<DestroyCheck>("/api/platform/destroy/check"),
    staleTime: 0,
    gcTime: 0,
  });
}

export function useSetup() {
  return useQuery({ queryKey: ["setup"], queryFn: () => get<Setup>("/api/setup") });
}

export function useSubscriptions() {
  return useQuery({
    queryKey: ["subscriptions"],
    queryFn: () => get<Subscription[]>("/api/subscriptions"),
  });
}

export function useSubscription(id: string | undefined) {
  const subscriptions = useSubscriptions();
  return { ...subscriptions, data: subscriptions.data?.find((item) => item.id === id) };
}

/** 台帳の行の状態。作成待ちは、定義はあるが Azure にまだないもの（基盤管理者だけに見える）。 */
export type LedgerStatus = "active" | "pending" | "removing" | "decommissioned" | "disabled";

/** サブスクリプションの台帳の 1 行（FR-PRT-30）。定義の項目は、定義のないものでは空。 */
export type LedgerRow = {
  id: string;
  name: string;
  display_name: string;
  kind: Subscription["kind"];
  landing_zone: string;
  management_group: string;
  level: Level;
  can_request: boolean;
  status: LedgerStatus;
  azure_state: string;
  /** Azure での管理グループが、定義の払い出し先と違う。 */
  misplaced: boolean;
  placement: string;
  owner: string;
  workload: string;
  budget: number | null;
  access: { team?: string; application?: string; principal_id?: string; role: string }[];
  networks: { region: string; size: number; subnets: number }[];
  /** null は、全体の既定のまま。 */
  defender_plans: string[] | null;
  exemptions: { name: string; expires: string }[];
  purchases: { name: string; resource_type: string; sku: string; quantity: number; term: string }[];
  /** 定義のカスタムの Private DNS ゾーン。 */
  private_dns_zones: string[];
  /** ファイアウォールのルール（穴あけ）の名前。 */
  firewall_rules: string[];
  /** IPAM が割り当てた VNet。 */
  vnets: { name: string; prefixes: string[] }[];
  /** 承認された申請。承認の古い順。mine は、申請の画面を開けるか。 */
  requests: { id: string; title: string; at: string; mine: boolean }[];
};

export function useLedger() {
  return useQuery({
    queryKey: ["ledger", "subscriptions"],
    queryFn: () => get<LedgerRow[]>("/api/ledger/subscriptions"),
  });
}

/** Private DNS ゾーンの区分。共有（Private Link 用）、カスタム（申請で作る）、サービスが作ったもの、その他。 */
export type DnsCategory = "shared" | "custom" | "service" | "other";

/** Private DNS ゾーンの台帳の 1 行（FR-PRT-31）。 */
export type DnsZone = {
  /** Azure の ID。作成待ちは、空。 */
  id: string;
  name: string;
  category: DnsCategory;
  /** 持ち主の払い出し。共有とその他は、空。 */
  landing_zone: string;
  display_name: string;
  subscription_id: string;
  status: "active" | "pending" | "removing";
  /** SOA を除いたレコードセットの数。作成待ちは null。 */
  records: number | null;
  /** hub は、ハブへのリンクのリージョン。ハブでなければ空。 */
  links: { name: string; network: string; hub: string }[];
  /** 見せていない、ほかの払い出しの VNet へのリンクの数。 */
  other_links: number;
  /** リンクのないハブのリージョン（カスタムとサービスが作ったものだけ）。 */
  missing_hubs: string[];
  /** この払い出しに、ゾーンを足す申請を出せるか。 */
  can_request: boolean;
};

export type DnsLedger = {
  zones: DnsZone[];
  /** カスタムのゾーンを作れる名前の末尾。 */
  suffixes: string[];
  /** ハブのあるリージョン。 */
  regions: string[];
};

export function useDnsLedger() {
  return useQuery({
    queryKey: ["ledger", "dns"],
    queryFn: () => get<DnsLedger>("/api/ledger/dns"),
  });
}

/** ファイアウォールのルールの台帳の 1 行（FR-PRT-34）。共通ルールと、払い出しのルール。 */
export type FirewallRule = {
  scope: "common" | "landing_zone";
  name: string;
  description: string;
  type: "application" | "network";
  direction: "outbound" | "inbound";
  /** 書いた送信元。書いていなければ、空（networks から）。 */
  sources: string[];
  fqdns: string[];
  fqdn_tags: string[];
  addresses: string[];
  /** 書いていなければ、空（application は Https）。 */
  protocols: string[];
  /** 書いていなければ、空（application は Https が 443、Http が 80）。 */
  ports: string[];
  /** 共通ルールは、空。 */
  landing_zone: string;
  display_name: string;
  /** ルールを入れるファイアウォールのリージョン。 */
  regions: string[];
  /**
   * 共通ルールは、払い出し用のプール（送信元を書いていないときの送信元）。払い出しのルールは、
   * その払い出しの VNet の範囲（outbound の送信元、inbound の宛先）。
   */
  networks: string[];
  status: "active" | "pending" | "inactive" | "removing";
  /** 変える申請を出せるか（共通ルールは、基盤管理者だけ）。 */
  can_request: boolean;
};

export type FirewallLedger = {
  /** ファイアウォールのある構成か。ない（free）なら、どのルールも効いていない。 */
  firewall: boolean;
  rules: FirewallRule[];
  /** ルールを書ける払い出し（corp で VNet のあるもの）のうち、見られるもの。 */
  landing_zones: {
    landing_zone: string;
    display_name: string;
    rules: number;
    can_request: boolean;
  }[];
  /** ファイアウォールのポリシー 1 つに置ける、払い出しのルールのまとまりの数。 */
  limit: number;
  /** リージョンごとの、ルールのまとまりのある払い出しの数（基盤管理者だけ）。 */
  used: Record<string, number>;
};

export function useFirewallLedger() {
  return useQuery({
    queryKey: ["ledger", "firewall"],
    queryFn: () => get<FirewallLedger>("/api/ledger/firewall"),
  });
}

/** 適用除外の台帳の 1 行（FR-PRT-32）。払い出しのものと、基盤全体のもの。 */
export type ExemptionRow = {
  kind: "landing_zone" | "platform";
  name: string;
  landing_zone: string;
  display_name: string;
  subscription_id: string;
  /** 基盤全体のものの、置いた管理グループ。root は、最上位。 */
  scope?: string;
  resource_group: string;
  resource: string;
  /** 対象の割り当て（<管理グループ>/<割り当ての名前>）。MCSB のものは空。 */
  assignment: string;
  policies: { id: string; title: string }[];
  mcsb: boolean;
  category: "waiver" | "mitigated";
  reason: string;
  expires: string;
  /** 期限までの日数。期限がなければ null。過ぎていれば負。 */
  days_left: number | null;
  status: "active" | "expiring" | "expired" | "pending" | "stopped";
  /** request は払い出しの申請。added、design、auto は基盤全体のもの（PlatformExemption と同じ）。 */
  origin: "request" | PlatformExemption["origin"];
  can_request: boolean;
};

export type ExemptionLedger = {
  exemptions: ExemptionRow[];
  /** 期限の何日前から知らせるか。 */
  warn_days: number;
};

/** 権限の台帳の 1 行（FR-PRT-33）。Azure のロールの割り当て 1 つか、定義にあってまだないもの。 */
export type AccessRow = {
  kind: "landing_zone" | "platform";
  landing_zone: string;
  display_name: string;
  subscription_id: string;
  can_request: boolean;
  scope: string;
  scope_kind: "subscription" | "resource_group" | "resource" | "management_group" | "root";
  scope_name: string;
  resource_group?: string;
  resource_type?: string;
  name: string;
  role_id: string;
  role: string;
  custom_role: boolean;
  principal: {
    id: string;
    type: string;
    display_name?: string;
    /** ユーザーの、サインインの名前。 */
    detail?: string;
    /** チームのグループなら、チームの名前。 */
    team?: string;
    /** 定義に書いたチームのアプリなら、<チーム>/<アプリ>。 */
    application?: string;
    service_type?: string;
    microsoft?: boolean;
    /** マネージド ID の、元のリソース。 */
    resource?: string;
  };
  conditioned: boolean;
  created: string;
  /** 払い出しの定義の、使う人の書き方。定義から作ったものだけ。 */
  entry: {
    team: string;
    /** チームのアプリ（<チーム>/<アプリ>）。 */
    application: string;
    principal_id: string;
    principal_type: string;
    role: string;
    zone: string;
  } | null;
  origin: "definition" | "platform" | "azure" | "manual";
  status: "active" | "orphaned" | "pending";
};

export type AccessLedger = {
  assignments: AccessRow[];
  /** Azure（Resource Graph）から読めたか。 */
  available: boolean;
  /** 相手の名前を、Entra ID から読めたか。 */
  named: boolean;
};

export function useAccessLedger() {
  return useQuery({
    queryKey: ["ledger", "access"],
    queryFn: () => get<AccessLedger>("/api/ledger/access"),
  });
}

export function useExemptionLedger() {
  return useQuery({
    queryKey: ["ledger", "exemptions"],
    queryFn: () => get<ExemptionLedger>("/api/ledger/exemptions"),
  });
}

/** 費用を読めているか。pending は、Azure から読んでいる途中（少し待つと ready になる）。 */
type NotReady = { state: "pending" | "failed" };

export type CostSummary =
  | NotReady
  | { state: "ready"; currency: string; total: number; forecast: number; budget: number | null };

/** サブスクリプション 1 つの要約。スコアは、採点できるものがなければ null。 */
export type Insight = {
  cost: CostSummary;
  score: number | null;
  /** 重大度が「高」の、セキュリティの推奨事項の数。 */
  high: number;
  noncompliant: number;
  advisor: number;
};

/** 費用を読んでいる途中は、この間隔で聞き直す。 */
const WAITING = 5000;

/** 見られるサブスクリプションごとの要約。基盤がない間は、空。 */
export function useInsights() {
  return useQuery({
    queryKey: ["insights"],
    queryFn: () => get<Record<string, Insight>>("/api/insights"),
    refetchInterval: (query) =>
      Object.values(query.state.data ?? {}).some((item) => item.cost.state === "pending")
        ? WAITING
        : false,
  });
}

/** 内訳の 1 行。`folded` は、残りをまとめた行（その他）。 */
export type CostRow = { name: string; cost: number; folded?: boolean };

/** 基盤の費用のうち、このサブスクリプションが負担する分。 */
export type Share =
  { state: "pending" } | { state: "ready"; amount: number; share: number; platform_total: number };

export type CostView =
  | NotReady
  | {
      state: "ready";
      /** Azure から読んだ時刻。 */
      as_of: string;
      currency: string;
      /** 選べる月（今月、前月）。 */
      months: string[];
      month: string;
      total: number;
      /** 前月の、同じ日までの費用。前月を見ているときは null。 */
      compared: number | null;
      previous_total: number;
      /** 月末の見込み。前月を見ているときは null。 */
      forecast: number | null;
      budget: number | null;
      days: { date: string; cost: number }[];
      by: { service: CostRow[]; resource_group: CostRow[]; resource: CostRow[]; tag?: CostRow[] };
      tag: string;
      tag_keys: string[];
      /** 払い出したサブスクリプションにだけある。 */
      allocation: Share | null;
      /** Azure の費用の集計に、もう出ているか。作ったばかりのサブスクリプションは、1〜2 日、出ない。 */
      counted: boolean;
    };

export function useCosts(id: string, month: string, tag: string) {
  const query = new URLSearchParams({ month, tag });
  return useQuery({
    queryKey: ["costs", id, month, tag],
    queryFn: () => get<CostView>(`/api/subscriptions/${encodeURIComponent(id)}/costs?${query}`),
    // 月やタグを替えても、読み込みが終わるまで、前の表示を残す。
    placeholderData: (previous) => previous,
    refetchInterval: (query) => (query.state.data?.state === "pending" ? WAITING : false),
  });
}

export type AllocationRow = {
  id: string;
  name: string;
  cost: number;
  share: number;
  allocated: number;
};

export type Allocation =
  | NotReady
  | {
      state: "ready";
      months: string[];
      month: string;
      /** 今月の分は、ここまでの実費で計算した見込み。 */
      provisional: boolean;
      currency: string;
      platform: { total: number; subscriptions: CostRow[]; services: CostRow[] };
      /** 払い出したサブスクリプションの費用の合計（割合の分母）。 */
      base: number;
      rule: "proportional" | "equal" | "none";
      /** 費用を読めていない払い出しの数。その分は、0 として計算してある。 */
      unread: number;
      rows: AllocationRow[];
    };

/** 基盤の費用と、その配賦。 */
export function useAllocation(month: string, enabled: boolean) {
  return useQuery({
    queryKey: ["costs", "allocation", month],
    queryFn: () => get<Allocation>(`/api/costs?${new URLSearchParams({ month })}`),
    enabled,
    placeholderData: (previous) => previous,
    refetchInterval: (query) => (query.state.data?.state === "pending" ? WAITING : false),
  });
}

export type Severity = "high" | "medium" | "low";

/** Defender for Cloud の推奨事項。説明と手順は、Azure の文（英語）を、行に分けたもの。 */
export type SecurityItem = {
  key: string;
  title: string;
  severity: Severity;
  description: string[];
  remediation: string[];
  link: string;
  /** 点数のまとまり（コントロール）の名前と、それを満たすと増える点数。 */
  control: string;
  gain: number;
  resources: string[];
  /** もとになった MCSB のポリシーの定義の名前（GUID）。MCSB のものでなければ、空（申請で除外できない）。 */
  mcsb: string;
};

export type SecurityView = {
  score: { current: number; max: number; percentage: number | null } | null;
  controls: { name: string; current: number; max: number; unhealthy: number }[];
  recommendations: SecurityItem[];
  /** セキュアスコア（%）の推移。定期通知が実行のたびに残したもの。古い順。 */
  history: { date: string; score: number }[];
};

/** 基盤全体の推奨事項の 1 つ。すべてのサブスクリプションの分を、まとめたもの。 */
export type PlatformRecommendation = {
  key: string;
  title: string;
  severity: Severity;
  description: string[];
  /** もとになった MCSB のポリシーの定義の名前（GUID）。MCSB のものでなければ、空（除外できない）。 */
  mcsb: string;
  resources: number;
  subscriptions: { id: string; name: string }[];
};

/** 基盤全体の、MCSB の適用除外。版（v1、v2）は、まとめてある。 */
export type PlatformExemption = {
  name: string;
  /** 置いた管理グループ。root は、最上位（基盤全体）。 */
  scope: string;
  category: "waiver" | "mitigated";
  reason: string;
  /** どこで決めたものか。added は基盤管理者の申請、design は基盤の設計、auto は ALZ の割り当てと重なるもの。 */
  origin: "added" | "design" | "auto";
  versions: string[];
  policies: { id: string; title: string }[];
};

export type PlatformSecurity = {
  recommendations: PlatformRecommendation[];
  exemptions: PlatformExemption[];
};

export function usePlatformSecurity(enabled: boolean) {
  return useQuery({
    queryKey: ["platform-security"],
    queryFn: () => get<PlatformSecurity>("/api/platform/security"),
    enabled,
  });
}

/** Entra ID のログの種類ごとの、届き方（FR-MGT-04）。 */
export type EntraLog = {
  category: string;
  table: string;
  title: string;
  /** 直近 `days` 日に届いた行の数。 */
  rows: number;
  /** 最後に届いた時刻。届いていなければ null。 */
  last: string | null;
};

export function useEntraLogs() {
  return useQuery({
    queryKey: ["entra-logs"],
    queryFn: () => get<{ days: number; logs: EntraLog[] }>("/api/platform/entra-logs"),
  });
}

export type ComplianceItem = {
  /** 割り当ての中での、ポリシーの名前。適用除外の申請に書く。 */
  reference: string;
  title: string;
  description: string;
  effect: string;
  message: string;
  total: number;
  resources: string[];
};

export type ComplianceGroup = {
  name: string;
  title: string;
  description: string;
  /** 適用除外の申請に書く形。申請で除外できないものは、空。 */
  exemptable: string;
  items: ComplianceItem[];
};

export type Exemption = {
  name: string;
  /** 割り当てを決めて除外するもの。MCSB のポリシー（mcsb）を除外するものには、ない。 */
  assignment?: string;
  policies?: string[];
  /** MCSB のポリシーの定義の名前（GUID）と、その名前。v1 と v2 の割り当てに、まとめて掛かる。 */
  mcsb?: string[];
  titles?: string[];
  resource_group?: string;
  resource?: string;
  category: "waiver" | "mitigated";
  reason: string;
  /** 期限の日（YYYY-MM-DD）。期限を付けていなければ、ない。 */
  expires?: string;
};

export type ComplianceView = { groups: ComplianceGroup[]; exemptions: Exemption[] };

export type AdvisorItem = {
  category: string;
  impact: Severity;
  problem: string;
  solution: string;
  learn: string;
  resources: string[];
};

export type AdvisorView = { recommendations: AdvisorItem[] };

export type FindingKind = "security" | "compliance" | "advisor";
type Findings = { security: SecurityView; compliance: ComplianceView; advisor: AdvisorView };

/** セキュリティ、準拠、推奨事項。 */
export function useFindings<K extends FindingKind>(id: string, kind: K) {
  return useQuery({
    queryKey: ["findings", id, kind],
    queryFn: () => get<Findings[K]>(`/api/subscriptions/${encodeURIComponent(id)}/${kind}`),
  });
}

/** アドレスのプール。使用量と空きは、IPAM が返したもの。 */
export type Pool = {
  name: string;
  /** 上のプールの名前。いちばん上なら、空。 */
  parent: string;
  description: string;
  prefixes: string[];
  total: number;
  allocated: number;
  reserved: number;
  available: number;
  /** 空いている範囲。アドレスの若い順。 */
  free: string[];
  /** いちばん大きい空きの、プレフィックス長。空きがなければ null。 */
  largest: number | null;
};

/** プールに結び付いたもの。VNet か、予約（Azure の外で使っている範囲）。 */
export type Allocated = {
  pool: string;
  id: string;
  name: string;
  description: string;
  prefixes: string[];
  addresses: number;
  since: string;
  /** サブスクリプションの呼び名。VNet だけ。 */
  subscription?: string;
};

export type AddressView = {
  pools: Pool[];
  allocations: Allocated[];
  /** ほかの人のサブスクリプションへの割り当ての数。 */
  hidden: number;
  reservations: Allocated[];
  /** リージョンごとの、払い出しに使える空き。 */
  regions: Record<string, { name: string; available: number; largest: number | null }>;
};

/** アドレスのプールの使用量と空き、割り当て。 */
export function useAddresses(enabled: boolean) {
  return useQuery({
    queryKey: ["addresses"],
    queryFn: () => get<AddressView>("/api/addresses"),
    enabled,
    refetchInterval: 60_000,
  });
}

/** 進んでいる途中の状態。この間は、聞き直す。 */
const MOVING: RequestState[] = ["checking", "applying"];

/** 申請の一覧。自分の分。基盤管理者は、全員の分。 */
export function useRequests() {
  return useQuery({
    queryKey: ["requests"],
    queryFn: () => get<RequestItem[]>("/api/requests"),
    refetchInterval: (query) =>
      query.state.data?.some((item) => MOVING.includes(item.state)) ? 10_000 : false,
  });
}

export function useRequest(id: string | undefined) {
  return useQuery({
    queryKey: ["requests", id],
    queryFn: () => get<RequestItem>(`/api/requests/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
    refetchInterval: (query) =>
      query.state.data && MOVING.includes(query.state.data.state) ? 3000 : false,
  });
}

export function useRequestKinds() {
  return useQuery({
    queryKey: ["requests", "kinds"],
    queryFn: () => get<RequestKind[]>("/api/requests/kinds"),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** 申請のフォームと、いまの値。開くたびに、読み直す（ほかの申請で変わっているかもしれない）。 */
export function useRequestForm(kind: string | undefined, landingZone: string, team = "") {
  const query = new URLSearchParams({ kind: kind ?? "", landing_zone: landingZone, team });
  return useQuery({
    queryKey: ["requests", "form", kind, landingZone, team],
    queryFn: () => get<RequestForm>(`/api/requests/form?${query}`),
    enabled: Boolean(kind),
    staleTime: 0,
    gcTime: 0,
  });
}

/** この種類（とリージョン）で買える、予約の SKU。種類を選ぶまでは、読まない。 */
export function usePurchaseSkus(landingZone: string, resourceType: string, location: string) {
  const query = new URLSearchParams({
    landing_zone: landingZone,
    resource_type: resourceType,
    location,
  });
  return useQuery({
    queryKey: ["purchases", "skus", landingZone, resourceType, location],
    queryFn: () => get<string[]>(`/api/purchases/skus?${query}`),
    enabled: Boolean(resourceType),
    staleTime: 60 * 60 * 1000,
    retry: false,
  });
}

/** 構成図の要素の状態。空は、状態を持たない要素（まとめるだけのもの、確かめられないもの）。 */
export type ElementState =
  "" | "ok" | "missing" | "deploying" | "destroying" | "drifted" | "failed";

/** 構成図の要素。Azure にあるもの 1 つか、それをまとめるもの。 */
export type DiagramElement = {
  id: string;
  kind: string;
  name: string;
  /** 名前の下に出す 1 行（アドレスの範囲、役割など）。 */
  detail: string;
  /** これを作るスタック。スタックが作らないものは、空。 */
  stack: string;
  /** 払い出しの名前。払い出しのスタックが作るものだけ。 */
  item: string;
  state: ElementState;
  /** なぜ、その状態か。 */
  reason: string;
  /** 状態のもとになった実行が、始まった時刻。 */
  since: string;
  /** その実行の、GitHub のページ。基盤管理者にだけ届く。 */
  url: string;
  /** 選んだときに出す情報。（見出し、値）。 */
  facts: [string, string][];
  /** 見ている人が申請できる払い出しなら、その名前。 */
  landing_zone: string;
};

/** 切り口の中での、要素の置き場所。`link` は、親とのつなぎ方（ハブとスポーク）。 */
export type DiagramNode = { id: string; parent: string; link: "" | "connected" | "pending" };

export type DiagramView = { key: string; title: string; nodes: DiagramNode[] };

export type Diagram = {
  /** パイプラインが、いま動いているか。 */
  active: boolean;
  /** 次に読み直すまでの秒数。動いている間は、短い。 */
  refresh: number;
  /** パイプラインの実行状況を、読めたか。 */
  pipeline: boolean;
  elements: DiagramElement[];
  views: DiagramView[];
};

/** 構成図。開いている間は、サーバーが決めた間隔で読み直す。画面が隠れている間は、読み直さない。 */
export function useDiagram() {
  return useQuery({
    queryKey: ["diagram"],
    queryFn: () => get<Diagram>("/api/diagram"),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.refresh ?? 60) * 1000,
  });
}

/** 定期通知が知らせる、リスクの高い項目。 */
export type NoticeItem = {
  /**
   * exemption は、期限まで 30 日以内か、期限を過ぎた適用除外。followup は、部品を切り替えた
   * あとに、パイプラインでは片付かないもの。
   */
  kind: "exemption" | "followup" | "security" | "policy";
  /**
   * セキュリティは推奨事項の名前、ポリシーは割り当て（<管理グループ>/<割り当ての名前>）、
   * 適用除外は exemption:<適用除外の名前>、後片付けは followup:<種類>。
   */
  key: string;
  title: string;
  /** 該当するリソースの数（適用除外は 0）。 */
  total: number;
  /** 前回の定期通知になかった項目。 */
  new: boolean;
  /** 適用除外の期限（YYYY-MM-DD）と、残りの日数（過ぎたら負）。 */
  expires?: string;
  days_left?: number;
};

export type Notice = {
  subscription_id: string;
  display_name: string;
  at: string;
  new: number;
  items: NoticeItem[];
};

/** ホームの「お知らせ」。見られるサブスクリプションのうち、項目があるものだけ。 */
export function useNotices(enabled: boolean) {
  return useQuery({
    queryKey: ["notices"],
    queryFn: () => get<{ checked_at: string | null; notices: Notice[] }>("/api/notices"),
    enabled,
  });
}

export type NotifyRun = {
  at: string;
  trigger: "schedule" | "manual";
  who: string;
  /** stopped は、終わらないまま、時間が過ぎたもの。 */
  state: "running" | "done" | "failed" | "stopped";
  subscriptions: number | null;
  notified: number | null;
  items: number | null;
  mail: boolean | null;
  sent: number | null;
  /** 送れなかった宛先。 */
  failed: string;
  /** 失敗した実行の、例外の名前。 */
  error: string;
};

export type NotificationSettings = {
  frequency: "weekly" | "daily";
  policies: string[];
  email: boolean;
  /** 差出人。メールの送信の窓口がまだないとき（設定でオフのときを含む）は null。 */
  sender: string | null;
  runs: NotifyRun[];
};

/**
 * 定期通知の設定と、実行の記録（基盤管理者）。動いている間と、`since`（画面から始めた時刻）より
 * 新しい実行が終わるまでは、5 秒おきに聞き直す。
 */
/** 頼んでから、実行の記録が出るまで待つ時間の上限（ミリ秒）。裏側（notices.py の STARTING）と同じ。 */
const NOTIFY_STARTING = 10 * 60_000;

/**
 * 画面から頼んだ実行（`since` は、頼んだ 1 分前の時刻）が、まだ記録に出ていなくて、待っているか。
 * 上限を過ぎたら、待たない（ジョブを起動できていない）。
 */
export function notifyWaiting(since: string | null, runs: NotificationSettings["runs"]) {
  if (since === null || runs.some((run) => run.at >= since)) return false;
  return Date.now() - Date.parse(`${since}Z`) < NOTIFY_STARTING + 60_000;
}

export function useNotifications(since: string | null) {
  return useQuery({
    queryKey: ["notifications"],
    queryFn: () => get<NotificationSettings>("/api/platform/notifications"),
    refetchInterval: (query) => {
      const runs = query.state.data?.runs ?? [];
      const running = runs.some((run) => run.state === "running");
      return running || notifyWaiting(since, runs) ? 5000 : false;
    },
  });
}

export function useDocuments() {
  return useQuery({
    queryKey: ["docs", currentLanguage()],
    queryFn: () => get<DocumentSummary[]>("/api/docs"),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export function useDocument(id: string | undefined) {
  return useQuery({
    queryKey: ["docs", currentLanguage(), id],
    queryFn: () => get<DocumentBody>(`/api/docs/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export function useDocumentSearch(text: string) {
  return useQuery({
    queryKey: ["docs", currentLanguage(), "search", text],
    queryFn: () => get<DocumentHit[]>(`/api/docs/search?q=${encodeURIComponent(text)}`),
    enabled: text.trim().length > 0,
    placeholderData: (previous) => previous,
  });
}

// --- エージェント（構成の相談、問い合わせ、調査） --------------------------

/** エージェントの種類。調査は、基盤管理者だけが使える。 */
export type AgentKind = "consult" | "inquiry" | "investigate";

/** 使える量の枠。`window` は短い枠、`weekly` は 7 日の枠。 */
export type UsageWindow = {
  key: "window" | "weekly";
  hours: number;
  /** 使った割合（0〜100）。 */
  percent: number;
  /** 0 に戻る時刻。枠が始まっていなければ null。 */
  resets: string | null;
};

/** 使える量。基盤管理者には上限がない（`limited` が偽）。 */
export type AgentUsage = { limited: boolean; warn: number; windows: UsageWindow[] };

export function useAgentUsage() {
  return useQuery({
    queryKey: ["agents", "usage"],
    queryFn: () => get<AgentUsage>("/api/agents/usage"),
    staleTime: 0,
  });
}

/** 相談で選んだサブスクリプション。 */
export type ChosenSubscription = { id: string; landing_zone: string; display_name: string };

export type ConversationSummary = {
  id: string;
  agent: AgentKind;
  title: string;
  subscription: ChosenSubscription | null;
  at: string;
  updated: string;
  turns: number;
};

/** エージェントが使ったツール。`server` は、MCP サーバー（azure、learn）か、ポータル（portal）。 */
export type ToolUse = { name: string; server: string; failed: boolean };

/** 構成の相談のエージェントが出した、推奨の構成。 */
export type Proposal = {
  id: string;
  display_name: string;
  summary: string;
  management_group: string;
  management_group_reason: string;
  workload: string;
  region: string;
  vnet_size: number | null;
  subnets: { name: string; size: number; purpose: string }[];
  /** `monthly_yen` は、サービスごとの月額の概算（前の版の推奨の構成にはない）。 */
  services: { name: string; sku: string; reason: string; monthly_yen?: number }[];
  rules: string[];
  /** サービスごとの概算の合計（ポータルが出す）。 */
  monthly_yen: number;
  references: { title: string; url: string }[];
  open_questions: string[];
};

export type Turn = {
  number: number;
  at: string;
  question: string;
  answer: string;
  tools: ToolUse[];
  /** 質問が、コンテンツフィルターで止められたか。 */
  blocked: boolean;
  proposal: Proposal | null;
  feedback: "" | "good" | "bad";
  /** この回答にかかった費用の概算（円）。 */
  yen: number;
  model: string;
  seconds: number;
};

export type Conversation = {
  id: string;
  agent: AgentKind;
  title: string;
  subscription: ChosenSubscription | null;
  at: string;
  /** 見ている人が始めた相談か。基盤管理者は、ほかの人の相談も読める。 */
  mine: boolean;
  who: string;
  turns: Turn[];
  /** 続けて質問できるか（本人で、長すぎず、古すぎない）。 */
  can_continue: boolean;
};

export function useConversations(agent: AgentKind) {
  return useQuery({
    queryKey: ["agents", "conversations", agent],
    queryFn: () =>
      get<ConversationSummary[]>(`/api/agents/conversations?agent=${encodeURIComponent(agent)}`),
  });
}

export function useConversation(id: string | undefined) {
  return useQuery({
    queryKey: ["agents", "conversation", id],
    queryFn: () => get<Conversation>(`/api/agents/conversations/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
  });
}

/** 推奨の構成と、払い出しの申請の下書き（払い出しの定義の項目）。 */
export type ProposalView = Proposal & {
  conversation: string;
  at: string;
  draft: Record<string, unknown>;
};

export function useProposal(id: string | null) {
  return useQuery({
    queryKey: ["agents", "proposal", id],
    queryFn: () => get<ProposalView>(`/api/agents/proposals/${encodeURIComponent(id ?? "")}`),
    enabled: Boolean(id),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

type Tally = { answers: number; tokens: number; yen: number };

/** 使っているモデルの版と、廃止の予定。`known` が偽なら、予定を確かめられなかった。 */
export type AgentModel = {
  name: string;
  version: string;
  uses: string[];
  retires: string | null;
  known: boolean;
};

/** エージェントの評価の、質問 1 つの結果。質問と答えの本文は入っていない。 */
export type EvaluationCase = {
  case: string;
  agent: AgentKind;
  passed: boolean;
  /** 聞いた回数。1 回目に落ちたら、もう 1 回聞く。 */
  attempts: number;
  /** 採点のモデルが付けた点（1〜5）。機械の判定で落ちたら、採点しない。 */
  score: number | null;
  reason: string;
  problems: string[];
  model: string;
  yen: number;
};

/** 最後の評価（tests/agents）。`state` が ready のときだけ `result` がある。 */
export type AgentEvaluation = {
  state: "ready" | "none" | "unknown";
  result: {
    at: string;
    commit: string;
    passed: boolean;
    models: Record<string, string>;
    yen: number;
    cases: EvaluationCase[];
  } | null;
};

/** 今月のエージェントの利用状況（基盤管理者）。 */
export type AgentStats = {
  month: string;
  agents: (Tally & { agent: AgentKind; title: string; model: string })[];
  users: (Tally & { name: string; admin: boolean })[];
  /** 最近の相談（全員の分。新しい順）。 */
  recent: { conversation: string; agent: AgentKind; title: string; who: string; at: string }[];
  feedback: {
    good: number;
    bad: number;
    bad_recent: {
      conversation: string;
      agent: AgentKind;
      title: string;
      question: string;
      who: string;
      at: string;
    }[];
  };
  models: AgentModel[];
  evaluation: AgentEvaluation;
};

export function useAgentStats(enabled: boolean) {
  return useQuery({
    queryKey: ["agents", "stats"],
    queryFn: () => get<AgentStats>("/api/agents/stats"),
    enabled,
  });
}

/** Entra ID の人（または、グループの中のグループ）。 */
export type Person = { id: string; name: string; upn: string; kind: string };

export type TeamApplication = {
  name: string;
  display_name: string;
  /** アプリケーション（クライアント）ID。まだ作られていなければ空。 */
  client_id: string;
  credentials: string[];
  redirect_uris: string[];
};

export type Role = "owner" | "contributor" | "reader";

export type Team = {
  name: string;
  display_name: string;
  description: string;
  /** Entra ID のグループの ID。まだ作られていなければ空。 */
  group_id: string;
  group_name: string;
  admins: Person[];
  members: Person[];
  applications: TeamApplication[];
  /** このチームにロールを付けている払い出し。 */
  grants: { landing_zone: string; display_name: string; role: Role }[];
  /** 見ている人が、メンバーを変えられるか。 */
  manageable: boolean;
  you: "team-admin" | "platform-admin" | "member";
  /** メンバーの変更の履歴。新しい順。一覧には入らない。 */
  history: { at: string; who: string; action: "added" | "removed"; person: string }[];
};

export function useTeams() {
  return useQuery({ queryKey: ["teams"], queryFn: () => get<Team[]>("/api/teams") });
}

/** チームが使える AI の一式と、その接続先。まだ作られていなければ空、その一式にないものは null。 */
export type TeamAi = {
  landing_zone: string;
  display_name: string;
  shared: boolean;
  monthly_limit_usd: number;
  models: string[];
  project: string;
  gateway: string | null;
  registry: string | null;
};

export function useTeamAi(name: string) {
  return useQuery({
    queryKey: ["teams", name, "ai"],
    queryFn: () => get<TeamAi[]>(`/api/teams/${encodeURIComponent(name)}/ai`),
  });
}

/** チームが使えるデータの一式（Microsoft Fabric）と、そのワークスペース。 */
export type TeamData = {
  landing_zone: string;
  display_name: string;
  shared: boolean;
  capacity: string;
  /** 平日に動かす時間（日本時間の、始めと終わりの時）。いつも動かすなら null。 */
  hours: [number, number] | null;
  workspace: string;
  state: "active" | "paused" | "waiting" | "changing";
};

export function useTeamData(name: string) {
  return useQuery({
    queryKey: ["teams", name, "data"],
    queryFn: () => get<TeamData[]>(`/api/teams/${encodeURIComponent(name)}/data`),
  });
}

/** チームが使える Databricks と、その入口。 */
export type TeamDatabricks = {
  landing_zone: string;
  display_name: string;
  shared: boolean;
  sql_size: string;
  warehouse: string;
  catalog: string;
  /** ワークスペースの入口。まだ作られていなければ、空。 */
  url: string;
};

export function useTeamDatabricks(name: string) {
  return useQuery({
    queryKey: ["teams", name, "databricks"],
    queryFn: () => get<TeamDatabricks[]>(`/api/teams/${encodeURIComponent(name)}/databricks`),
  });
}

export function useTeam(name: string) {
  return useQuery({
    queryKey: ["teams", name],
    queryFn: () => get<Team>(`/api/teams/${encodeURIComponent(name)}`),
  });
}

/** メンバーに足せる人を、名前の頭で探す。2 文字から。 */
/** 値が、`wait` ミリ秒のあいだ変わらなかったら、その値にする。 */
function useSettled<T>(value: T, wait: number) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), wait);
    return () => window.clearTimeout(timer);
  }, [value, wait]);
  return settled;
}

export function useCandidates(team: string, text: string) {
  // 打っている途中の 1 文字ごとには、探さない（テナントの検索を、呼びすぎない）。
  const query = useSettled(text.trim(), 300);
  return useQuery({
    queryKey: ["teams", team, "candidates", query],
    queryFn: () =>
      get<Person[]>(
        `/api/teams/${encodeURIComponent(team)}/candidates?q=${encodeURIComponent(query)}`,
      ),
    enabled: query.length >= 2,
  });
}
