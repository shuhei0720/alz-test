// 作業（利用者のリポジトリの GitHub Actions）とのやり取り。決まりは src/alzsetup/channel.py と同じ。
//
// ブランチを 2 本、郵便受けに使う。画面は setup/to-run に書き、setup/to-page を読む。中身は暗号にする。
import {
  type App,
  fromBase64,
  GitHubError,
  type Repository,
  RepositoryClient,
  toBase64,
} from "./github";

const TO_RUN = "setup/to-run";
const TO_PAGE = "setup/to-page";
const FILE = "/contents/message.json";
const MESSAGE = "chore: 初期設定の画面とのやり取り（終わると消える）";
const CURVE = { name: "ECDH", namedCurve: "P-256" };

/** 画面の鍵の組。画面を読み込み直しても続けられるように、覚えておく（session.ts）。 */
export type Keys = { own: JsonWebKey; public: string };

export async function createKeys(): Promise<Keys> {
  const pair = await crypto.subtle.generateKey(CURVE, true, ["deriveBits"]);
  const point = await crypto.subtle.exportKey("raw", pair.publicKey);
  return {
    own: await crypto.subtle.exportKey("jwk", pair.privateKey),
    public: toBase64(new Uint8Array(point)),
  };
}

export class Channel {
  /** このリポジトリの、GitHub の API。 */
  readonly repository: RepositoryClient;
  private etag = "";
  private runKey = "";
  private keys?: { incoming: CryptoKey; outgoing: CryptoKey };

  constructor(
    app: App,
    repository: Repository,
    private readonly own: Keys,
  ) {
    this.repository = new RepositoryClient(app, repository);
  }

  /** ブランチを、`main` と同じ中身から始める。前のやり取りは消える。 */
  async reset() {
    const main = await (await this.repository.request("GET", "/git/ref/heads/main")).json();
    const { sha } = main.object;
    for (const branch of [TO_RUN, TO_PAGE]) {
      try {
        await this.repository.request("POST", "/git/refs", {
          json: { ref: `refs/heads/${branch}`, sha },
        });
      } catch (error) {
        if (!(error instanceof GitHubError && error.status === 422)) throw error;
        await this.repository.request("PATCH", `/git/refs/heads/${branch}`, {
          json: { sha, force: true },
        });
      }
    }
  }

  /** 作業からの、新しい知らせ。変わっていなければ undefined、ファイルがなければ null。 */
  async receive(): Promise<unknown> {
    let response: Response;
    try {
      response = await this.repository.request("GET", `${FILE}?ref=${TO_PAGE}`, {
        headers: {
          Accept: "application/vnd.github.raw+json",
          ...(this.etag ? { "If-None-Match": this.etag } : {}),
        },
      });
    } catch (error) {
      // まだ書いていないか、終わって消した。
      if (error instanceof GitHubError && error.status === 404) return null;
      throw error;
    }
    if (response.status === 304) return undefined;
    const { key, iv, data } = await response.json();
    await this.derive(key);
    if (!this.keys) return undefined;
    const text = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: fromBase64(iv) },
      this.keys.incoming,
      fromBase64(data),
    );
    this.etag = response.headers.get("etag") ?? "";
    return JSON.parse(new TextDecoder().decode(text));
  }

  /** 作業に頼む。知らせを 1 回受け取った後だけ、送れる（作業の鍵が要る）。 */
  async send(command: object) {
    if (!this.keys) throw new Error("no key yet");
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const data = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv },
      this.keys.outgoing,
      new TextEncoder().encode(JSON.stringify(command)),
    );
    const body = { iv: toBase64(iv), data: toBase64(new Uint8Array(data)) };
    await this.repository.request("PUT", FILE, {
      json: {
        message: MESSAGE,
        branch: TO_RUN,
        content: btoa(JSON.stringify(body)),
        sha: await this.current(),
      },
    });
  }

  /** いま置いてあるファイルの ID。書き換えに要る。 */
  private async current(): Promise<string | undefined> {
    try {
      return (await (await this.repository.request("GET", `${FILE}?ref=${TO_RUN}`)).json()).sha;
    } catch (error) {
      if (error instanceof GitHubError && error.status === 404) return undefined;
      throw error;
    }
  }

  /** 作業の公開鍵から、共通の鍵を作る（ECDH、HKDF）。向きごとに、別の鍵にする。 */
  private async derive(runKey: string) {
    if (runKey === this.runKey) return;
    const own = await crypto.subtle.importKey("jwk", this.own.own, CURVE, false, ["deriveBits"]);
    const run = await crypto.subtle.importKey("raw", fromBase64(runKey), CURVE, false, []);
    const shared = await crypto.subtle.deriveBits({ name: "ECDH", public: run }, own, 256);
    const base = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
    const direction = (name: string, usage: "encrypt" | "decrypt") =>
      crypto.subtle.deriveKey(
        {
          name: "HKDF",
          hash: "SHA-256",
          salt: new Uint8Array(),
          info: new TextEncoder().encode(name),
        },
        base,
        { name: "AES-GCM", length: 256 },
        false,
        [usage],
      );
    this.keys = {
      incoming: await direction(TO_PAGE, "decrypt"),
      outgoing: await direction(TO_RUN, "encrypt"),
    };
    this.runKey = runKey;
  }
}
