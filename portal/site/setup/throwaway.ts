// 使い捨ての GitHub App で、1 回だけの作業をする。App を作って入れてもらい、作業が済んだら、
// App を外して、鍵を捨てる。
//
// ポータルの App には、ここで使う権限を渡さない。乗っ取られたポータルに、同じことをさせないため。
// 鍵は、このタブにだけ置く。タブを閉じると消える。
import { defineText, textOf } from "../../src/i18n";
import {
  type App,
  appsUrl,
  convert,
  installUrl,
  organizationOf,
  type Purpose,
  RepositoryClient,
  register,
  repositories,
  uninstall,
} from "./github";

const TEXT = defineText(
  {
    expired: "GitHub の画面を、この画面から開いてください。",
    code: "GitHub App を作れませんでした。もう一度始めてください。",
    elsewhere: (name: string) =>
      `GitHub App が、${name} に入っていません。もう一度入れて、${name} を選んでください。`,
  },
  {
    expired: "Open the GitHub page from this page.",
    code: "Could not create the GitHub App. Start again.",
    elsewhere: (name: string) =>
      `The GitHub App is not installed on ${name}. Install it again and select ${name}.`,
  },
);

/** このタブに覚えておくもの。`Result` は、済んだ作業の結果。 */
export type Session<Result> = {
  /** 作業をするリポジトリ（`<所有者>/<名前>`）。この画面を開くリンクが、`#` の後ろで渡す。 */
  repository: string;
  /** 持ち主が組織なら、その名前。 */
  organization?: string;
  /** App を作りに GitHub へ送ったときの、当てられない文字列。 */
  asked?: string;
  app?: App;
  /** App を入れる画面から、戻ってきた。 */
  installed?: boolean;
  /** 作業が済んだ。その結果と、使い終わった App の、GitHub の画面。 */
  done?: { result: Result; used: string };
};

/** `key` は、このタブに覚える名前。`work` は、App を入れたリポジトリでする作業。何度しても同じ
 * 結果になるように書く（うまくいかなければ、もう一度呼ぶ）。 */
export function throwaway<Result>(
  key: string,
  purpose: Purpose,
  work: (repository: RepositoryClient, name: string) => Promise<Result>,
) {
  function load(): Session<Result> {
    const [, repository] = /^#([\w.-]+\/[\w.-]+)$/.exec(window.location.hash) ?? [];
    if (repository) return { repository };
    return JSON.parse(sessionStorage.getItem(key) ?? '{"repository":""}');
  }

  function save(session: Session<Result>): Session<Result> {
    sessionStorage.setItem(key, JSON.stringify(session));
    return session;
  }

  /** 使い捨ての App を作りに、GitHub へ移る。 */
  async function begin(repository: string) {
    const organization = await organizationOf(repository);
    const asked = crypto.randomUUID().replaceAll("-", "");
    save({ repository, organization, asked });
    register(purpose, asked, organization);
  }

  /** 続きをする。GitHub から戻ってきたときと、うまくいかなくて、もう一度試すとき。 */
  async function resume(): Promise<Session<Result>> {
    const query = new URLSearchParams(window.location.search);
    const saved = save(load());
    // 符号を、履歴に残さない。
    window.history.replaceState(null, "", window.location.pathname);
    const code = query.get("code");
    if (code) {
      if (!saved.asked || query.get("state") !== saved.asked) throw new Error(textOf(TEXT).expired);
      const app = await convert(code).catch(() => {
        throw new Error(textOf(TEXT).code);
      });
      // 続けて、リポジトリに入れる画面へ移る。
      window.location.assign(installUrl(app));
      return save({ ...saved, asked: undefined, app });
    }
    const installed = saved.installed || query.has("installation_id");
    const { repository: name, organization = "", app } = saved;
    if (!app || !installed) return saved;
    save({ ...saved, installed });
    const found = (await repositories(app)).find(
      (item) => item.name.toLowerCase() === name.toLowerCase(),
    );
    if (!found) throw new Error(textOf(TEXT).elsewhere(name));
    const result = await work(new RepositoryClient(app, found), found.name);
    await uninstall(app, found);
    const used = `${appsUrl(organization)}/${app.slug}/advanced`;
    return save({ repository: name, done: { result, used } });
  }

  return { load, begin, resume };
}
