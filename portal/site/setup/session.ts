// 初期設定の進行。GitHub App を作り、作業（GitHub Actions）を始め、作業とやり取りする。
//
// GitHub の画面へ移っても、画面を閉じても続けられるように、途中のものをブラウザーに覚えておく。
// App の秘密鍵も含むので、終わったときと、1 日たったときに消す。Azure のトークンは、ここには来ない。
import { useSyncExternalStore } from "react";
import { currentLanguage, defineText, textOf } from "../../src/i18n";
import { Channel, createKeys, type Keys } from "./channel";
import { type App, convert, GitHubError, type Repository, register } from "./github";
import type { WorkState } from "./types";

const STORAGE_KEY = "alzsetup";
const KEEP = 24 * 60 * 60_000;
/** 答えを待つ時間の上限（ミリ秒）。Azure の一覧を読むのに、数十秒かかることがある。 */
const PATIENCE = 3 * 60_000;

const TEXT = defineText(
  {
    expired: "GitHub の画面を、この画面から開いてください。",
    code: "GitHub App を作れませんでした。もう一度作ってください。",
    old: "このリポジトリには、初期設定のワークフローがありません。いまのひな形から、作り直してください。",
    silent: "返事がありません。少し待って、もう一度試してください。",
    ended: "作業が終わっています。もう一度始めてください。",
  },
  {
    expired: "Open the GitHub page from this page.",
    code: "Could not create the GitHub App. Create it again.",
    old: "This repository does not have the setup workflow. Create it again from the current template.",
    silent: "There is no answer. Wait a moment and try again.",
    ended: "The work has ended. Start it again.",
  },
);

/** ブラウザーに覚えておくもの。 */
type Saved = {
  at: number;
  /** App を作りに GitHub へ送ったときの、当てられない文字列。 */
  asked?: string;
  app?: App;
  repository?: Repository;
  /** 始めた作業。`after` は、始める前の、いちばん新しい実行の番号。 */
  work?: { keys: Keys; after: number };
  /** できあがったポータルの URL。 */
  portal?: string;
};

export type View = {
  /** GitHub から戻ってきて、App を受け取っている間。 */
  loading: boolean;
  /** GitHub から戻ってきたときの失敗。 */
  problem: string;
  app?: App;
  repository?: Repository;
  /** none（始めていない）、starting（準備中）、open（つながった）、ended（途中で終わった）。 */
  work: "none" | "starting" | "open" | "ended";
  /** 作業の、GitHub の画面。 */
  runUrl: string;
  state?: WorkState;
  /** 続けてつながらないときの理由。 */
  trouble: string;
  portal: string;
};

/** ほかの「Setup」が動いていて、始められない。 */
export class StillRunning extends Error {
  constructor(readonly url: string) {
    super();
  }
}

type Reply = { id: number; body: unknown; error: string };
type Message = { state: WorkState; reply: Reply | null };

class Session {
  private saved: Saved = load();
  private view: View;
  private channel?: Channel;
  private readonly listeners = new Set<() => void>();
  private readonly waiting = new Map<number, (reply: Reply) => void>();
  private queue: Promise<unknown> = Promise.resolve();
  private last = 0;

  constructor() {
    const { app, repository, work, portal } = this.saved;
    this.view = {
      loading: false,
      problem: "",
      app,
      repository,
      work: work ? "starting" : "none",
      runUrl: "",
      trouble: "",
      portal: portal ?? "",
    };
    void this.arrive();
    if (work) this.watch();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  snapshot = () => this.view;

  private show(part: Partial<View>) {
    this.view = { ...this.view, ...part };
    for (const listener of this.listeners) listener();
  }

  private save(part: Partial<Saved>) {
    this.saved = { ...this.saved, ...part, at: Date.now() };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(this.saved));
  }

  // --- リポジトリをつなぐ -------------------------------------------------------

  /** App を作りに、GitHub へ移る。 */
  createApp(organization: string) {
    const asked = crypto.randomUUID().replaceAll("-", "");
    this.save({ asked });
    register(asked, organization);
  }

  /** GitHub から戻ってきたら、App を受け取る。 */
  private async arrive() {
    const query = new URLSearchParams(window.location.search);
    if (!query.size) return;
    // 符号を、履歴に残さない。
    window.history.replaceState(null, "", window.location.pathname);
    const code = query.get("code");
    if (!code) return;
    if (!this.saved.asked || query.get("state") !== this.saved.asked) {
      this.show({ problem: textOf(TEXT).expired });
      return;
    }
    this.show({ loading: true });
    try {
      const app = await convert(code);
      this.save({ app, asked: undefined });
      this.show({ app });
    } catch {
      this.show({ problem: textOf(TEXT).code });
    }
    this.show({ loading: false });
  }

  /** App を作り直す。 */
  forgetApp() {
    this.save({ app: undefined });
    this.show({ app: undefined, problem: "" });
  }

  /** 作業を始める。ほかの「Setup」が動いていれば、`replace` のときだけ、止めて始め直す。 */
  async start(repository: Repository, replace: boolean) {
    const { app } = this.saved;
    if (!app) return;
    const keys = await createKeys();
    const channel = new Channel(app, repository, keys);
    const runs = await channel.repository.runs().catch((error) => {
      if (error instanceof GitHubError && error.status === 404) throw new Error(textOf(TEXT).old);
      throw error;
    });
    const active = runs.filter((run) => run.status !== "completed");
    if (active[0] && !replace) throw new StillRunning(active[0].html_url);
    for (const run of active) {
      await channel.repository.request("POST", `/actions/runs/${run.id}/cancel`);
    }
    // 止めた作業は、終わるときにブランチを消す。それを待ってから作る。
    while (active.length > 0) {
      await pause(2000);
      const left = await channel.repository.runs();
      if (left.every((run) => run.status === "completed")) break;
    }
    await channel.reset();
    await channel.repository.request("POST", "/actions/workflows/setup.yaml/dispatches", {
      json: { ref: "main", inputs: { key: keys.public } },
    });
    this.save({ repository, work: { keys, after: runs[0]?.id ?? 0 } });
    this.show({ repository, work: "starting", state: undefined, runUrl: "", trouble: "" });
    this.watch();
  }

  /** 覚えているものを全部消して、はじめに戻る。 */
  clear() {
    localStorage.removeItem(STORAGE_KEY);
    window.location.reload();
  }

  // --- 作業とやり取りする --------------------------------------------------------

  /** 作業に頼み、答えを待つ。1 つずつ頼む。 */
  command<T>(name: string, body: object = {}): Promise<T> {
    const asked = this.queue.then(() => this.ask(name, body));
    this.queue = asked.catch(() => undefined);
    return asked as Promise<T>;
  }

  private async ask(name: string, body: object): Promise<unknown> {
    const { channel } = this;
    if (!channel || this.view.work !== "open") throw new Error(textOf(TEXT).ended);
    // 番号は増えていく。画面を読み込み直しても、前より大きい。
    this.last = Math.max(this.last + 1, Date.now());
    const id = this.last;
    let expired: ReturnType<typeof setTimeout> | undefined;
    const answered = new Promise<Reply>((resolve, reject) => {
      this.waiting.set(id, resolve);
      expired = setTimeout(() => reject(new Error(textOf(TEXT).silent)), PATIENCE);
    });
    try {
      const [reply] = await Promise.all([
        answered,
        channel.send({ id, name, body, language: currentLanguage() }),
      ]);
      if (reply.error) throw new Error(reply.error);
      return reply.body;
    } finally {
      clearTimeout(expired);
      this.waiting.delete(id);
    }
  }

  /** 作業からの知らせを、終わるまで読み続ける。 */
  private async watch() {
    const { app, repository, work } = this.saved;
    if (!app || !repository || !work) return;
    const channel = new Channel(app, repository, work.keys);
    this.channel = channel;
    let failures = 0;
    let greeted = -10;
    let inspected = 0;
    for (let turn = 0; this.channel === channel; turn += 1) {
      try {
        const message = (await channel.receive()) as Message | undefined | null;
        if (this.channel !== channel) return;
        if (message) this.hear(message);
        // 作業は、終わりの知らせを読む前に、片付けて終わることもある。GitHub に確かめる。
        else if (
          (message === null && this.view.work === "open") ||
          Date.now() > inspected + 15_000
        ) {
          inspected = Date.now();
          await this.inspect(channel, work.after);
        }
        const { state } = this.view;
        if (state && !state.connected && this.waiting.size === 0 && turn - greeted >= 10) {
          greeted = turn;
          void this.greet(app);
        }
        failures = 0;
        if (this.view.trouble) this.show({ trouble: "" });
      } catch (error) {
        failures += 1;
        if (failures >= 3) this.show({ trouble: error instanceof Error ? error.message : "" });
      }
      const working = this.view.state?.run?.state === "running" && this.waiting.size === 0;
      await pause(working || failures ? 5000 : 1500);
    }
  }

  private hear({ state, reply }: Message) {
    this.show({ work: "open", state, runUrl: state.run_url });
    if (reply) this.waiting.get(reply.id)?.(reply);
    if (state.run?.state === "done") this.finish(state.run.portal_url);
  }

  /** App の鍵を、作業に渡す。作業は、鍵でリポジトリに書き、できたポータルのキーコンテナーに入れる。 */
  private async greet({ id, slug, pem }: App) {
    try {
      await this.command("hello", { app_id: id, slug, pem });
    } catch (error) {
      this.show({ trouble: error instanceof Error ? error.message : "" });
    }
  }

  private async inspect(channel: Channel, after: number) {
    const run = (await channel.repository.runs()).find((item) => item.id > after);
    if (!run || this.channel !== channel) return;
    if (run.html_url !== this.view.runUrl) this.show({ runUrl: run.html_url });
    if (run.status !== "completed") return;
    if (run.conclusion === "success") {
      // 終わりの知らせを読む前に、作業が片付けた。ポータルの場所は、設定のファイルにある。
      const file = await channel.repository.request("GET", "/contents/config/seed.yaml", {
        headers: { Accept: "application/vnd.github.raw+json" },
      });
      const host = /portal_hostname: "([^"]+)"/.exec(await file.text())?.[1];
      this.finish(`https://${host}`);
      return;
    }
    this.channel = undefined;
    this.show({ work: "ended", state: undefined });
  }

  /** ポータルができた。鍵を消して、ポータルの場所だけを残す。 */
  private finish(portal: string) {
    this.channel = undefined;
    this.saved = { at: Date.now() };
    this.save({ portal });
    this.show({ portal, app: undefined, repository: undefined, work: "none", trouble: "" });
  }
}

function load(): Saved {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null") as Saved | null;
    if (saved && Date.now() - saved.at < KEEP) return saved;
  } catch {
    // 読めないものは、捨てる。
  }
  localStorage.removeItem(STORAGE_KEY);
  return { at: Date.now() };
}

function pause(milliseconds: number) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

/** この画面の進行。1 つだけ。 */
export const session = new Session();

export function useView(): View {
  return useSyncExternalStore(session.subscribe, session.snapshot);
}
