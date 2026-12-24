// GitHub の API。紹介ページで作った GitHub App として、ブラウザーから直接呼ぶ。
//
// App の権限は、ポータルが使うものと同じ（src/alzportal/github.py の permissions。
// 同じことは、tests/unit/setup/test_site.py が確かめる）。
import { defineText, textOf } from "../../src/i18n";
import { SITE_URL } from "../../src/template";

const API = "https://api.github.com";
const WEB = "https://github.com";

const PERMISSIONS = {
  actions: "write",
  checks: "read",
  contents: "write",
  metadata: "read",
  pull_requests: "write",
};

const TEXT = defineText(
  {
    offline: "GitHub につながりませんでした。通信を確かめて、もう一度試してください。",
    refused: (status: number, reason: string) => `GitHub に断られました（${status} ${reason}）。`,
  },
  {
    offline: "Could not connect to GitHub. Check your connection and try again.",
    refused: (status: number, reason: string) => `GitHub refused (${status} ${reason}).`,
  },
);

export type App = { id: number; slug: string; pem: string };
export type Repository = { id: number; name: string; installation: number };
export type WorkflowRun = {
  id: number;
  html_url: string;
  status: string;
  conclusion: string | null;
};

/** GitHub の答えが、成功ではない。`status` が 0 なら、つながらなかった。 */
export class GitHubError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

type Options = { token?: string; json?: unknown; headers?: Record<string, string> };

async function request(method: string, path: string, options: Options = {}): Promise<Response> {
  const headers: Record<string, string> = {
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    ...options.headers,
  };
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  let response: Response;
  try {
    response = await fetch(API + path, {
      method,
      headers,
      // 304 は自分で扱う（channel.ts）。ブラウザーの控えは使わない。
      cache: "no-store",
      body: options.json === undefined ? undefined : JSON.stringify(options.json),
    });
  } catch {
    throw new GitHubError(0, textOf(TEXT).offline);
  }
  if (response.ok || response.status === 304) return response;
  const reason = await response
    .json()
    .then((body: { message?: string }) => body.message ?? "")
    .catch(() => "");
  throw new GitHubError(response.status, textOf(TEXT).refused(response.status, reason));
}

// --- App を作る ---------------------------------------------------------------

/** App の設定を付けて、GitHub の画面へ移る。`organization` が空なら、個人の App。 */
export function register(state: string, organization: string) {
  const page = (name: string) => new URL(name, window.location.href).href;
  const owner = organization ? `organizations/${encodeURIComponent(organization)}/` : "";
  const form = document.createElement("form");
  form.method = "post";
  form.action = `${WEB}/${owner}settings/apps/new?state=${state}`;
  const input = document.createElement("input");
  input.type = "hidden";
  input.name = "manifest";
  input.value = JSON.stringify({
    // GitHub 全体で一意の名前が要る。作り直しても重ならないように、末尾を変える。
    name: `alz-portal-${state.slice(0, 8)}`,
    url: SITE_URL,
    description: "セルフサービスポータルが、申請を PR にするのに使う。",
    redirect_url: page("setup.html"),
    setup_url: page("setup.html"),
    hook_attributes: { url: `${SITE_URL}unused`, active: false },
    public: false,
    default_permissions: PERMISSIONS,
    default_events: [],
  });
  form.append(input);
  document.body.append(form);
  form.submit();
}

/** GitHub から戻ってきた符号を、App の ID と秘密鍵に引き換える。1 回だけできる。 */
export async function convert(code: string): Promise<App> {
  const path = `/app-manifests/${encodeURIComponent(code)}/conversions`;
  const { id, slug, pem } = await (await request("POST", path)).json();
  return { id, slug, pem };
}

export function installUrl(app: App) {
  return `${WEB}/apps/${app.slug}/installations/new`;
}

// --- App として呼ぶ -------------------------------------------------------------

/** App を入れたリポジトリ。 */
export async function repositories(app: App): Promise<Repository[]> {
  const installations = await request("GET", "/app/installations", { token: await appToken(app) });
  const found: Repository[] = [];
  for (const { id } of (await installations.json()) as { id: number }[]) {
    const { token } = await installationToken(app, id);
    const path = "/installation/repositories?per_page=100";
    const listed = await (await request("GET", path, { token })).json();
    for (const item of listed.repositories as { id: number; full_name: string }[]) {
      found.push({ id: item.id, name: item.full_name, installation: id });
    }
  }
  return found;
}

/** 1 つのリポジトリ。トークンは、メモリーにだけ置き、切れる前に取り直す。 */
export class RepositoryClient {
  private token = "";
  private expires = 0;

  constructor(
    private readonly app: App,
    private readonly repository: Repository,
  ) {}

  async request(method: string, path: string, options: Omit<Options, "token"> = {}) {
    if (Date.now() > this.expires - 5 * 60_000) {
      const issued = await installationToken(this.app, this.repository.installation);
      this.token = issued.token;
      this.expires = Date.parse(issued.expires_at);
    }
    const target = `/repos/${this.repository.name}${path}`;
    return request(method, target, { ...options, token: this.token });
  }

  /** ワークフロー「Setup」の実行。新しい順。 */
  async runs(): Promise<WorkflowRun[]> {
    const response = await this.request("GET", "/actions/workflows/setup.yaml/runs?per_page=10");
    return (await response.json()).workflow_runs;
  }
}

async function installationToken(app: App, installation: number) {
  const path = `/app/installations/${installation}/access_tokens`;
  const response = await request("POST", path, { token: await appToken(app) });
  return (await response.json()) as { token: string; expires_at: string };
}

/** App としての、短い間だけ使えるトークン（RS256 の JWT）。 */
async function appToken(app: App): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  // 時計のずれを見込んで、1 分前から 9 分後までにする（GitHub の上限は 10 分）。
  const claims = { iat: now - 60, exp: now + 9 * 60, iss: String(app.id) };
  const text = `${url64({ alg: "RS256", typ: "JWT" })}.${url64(claims)}`;
  const algorithm = { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" };
  const key = await crypto.subtle.importKey("pkcs8", pkcs8(app.pem), algorithm, false, ["sign"]);
  const signature = await crypto.subtle.sign(algorithm.name, key, new TextEncoder().encode(text));
  return `${text}.${unpadded(toBase64(new Uint8Array(signature)))}`;
}

function url64(value: object) {
  return unpadded(btoa(JSON.stringify(value)));
}

function unpadded(base64: string) {
  return base64.replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}

/** GitHub の鍵は PKCS#1 の形。ブラウザーが読める PKCS#8 の形に包む。 */
function pkcs8(pem: string): Uint8Array<ArrayBuffer> {
  const key = fromBase64(pem.replace(/-----[^-]+-----|\s/g, ""));
  if (!pem.includes("RSA PRIVATE KEY")) return key;
  // INTEGER 0、AlgorithmIdentifier（rsaEncryption、NULL）。
  const head = [2, 1, 0, 48, 13, 6, 9, 42, 134, 72, 134, 247, 13, 1, 1, 1, 5, 0];
  return tlv(48, [...head, ...tlv(4, [...key])]);
}

/** ASN.1 の 1 項目（種類、長さ、中身）。 */
function tlv(tag: number, body: number[]): Uint8Array<ArrayBuffer> {
  const { length } = body;
  const size =
    length < 128 ? [length] : length < 256 ? [129, length] : [130, length >> 8, length & 255];
  return new Uint8Array([tag, ...size, ...body]);
}

export function toBase64(bytes: Uint8Array): string {
  return btoa(Array.from(bytes, (byte) => String.fromCharCode(byte)).join(""));
}

export function fromBase64(text: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(atob(text.replace(/\s/g, "")), (letter) => letter.charCodeAt(0));
}
