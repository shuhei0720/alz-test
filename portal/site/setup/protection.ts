// `main` の保護。使い捨ての GitHub App を作って入れてもらい、リポジトリのルール
// （.github/rulesets/main.json）を GitHub に設定したら、App を外して、鍵を捨てる。
//
// ポータルの App には、この権限を渡さない。乗っ取られたポータルに、保護を外させないため。
// 鍵は、このタブにだけ置く。タブを閉じると消える。
import { defineText, textOf } from "../../src/i18n";
import {
  type App,
  appsUrl,
  convert,
  installUrl,
  organizationOf,
  PROTECTION_APP,
  RepositoryClient,
  register,
  repositories,
  uninstall,
} from "./github";

const STORAGE_KEY = "alzprotect";
const RULES = "/contents/.github/rulesets/main.json";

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

/** このタブに覚えておくもの。 */
export type Protection = {
  /** 保護するリポジトリ（`<所有者>/<名前>`）。この画面を開くリンクが、`#` の後ろで渡す。 */
  repository: string;
  /** 持ち主が組織なら、その名前。 */
  organization?: string;
  /** App を作りに GitHub へ送ったときの、当てられない文字列。 */
  asked?: string;
  app?: App;
  /** App を入れる画面から、戻ってきた。 */
  installed?: boolean;
  /** 保護した。使い終わった App の、GitHub の画面。 */
  used?: string;
};

export function load(): Protection {
  const [, repository] = /^#([\w.-]+\/[\w.-]+)$/.exec(window.location.hash) ?? [];
  if (repository) return { repository };
  return JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '{"repository":""}');
}

function save(protection: Protection): Protection {
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(protection));
  return protection;
}

/** 使い捨ての App を作りに、GitHub へ移る。 */
export async function begin(repository: string) {
  const organization = await organizationOf(repository);
  const asked = crypto.randomUUID().replaceAll("-", "");
  save({ repository, organization, asked });
  register(PROTECTION_APP, asked, organization);
}

/** 続きをする。GitHub から戻ってきたときと、うまくいかなくて、もう一度試すとき。 */
export async function resume(): Promise<Protection> {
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
  return saved.app && installed ? protect(save({ ...saved, installed }), saved.app) : saved;
}

/** ルールを設定する。何度しても同じ。 */
async function protect(protection: Protection, app: App): Promise<Protection> {
  const { repository: name, organization = "" } = protection;
  const found = (await repositories(app)).find(
    (item) => item.name.toLowerCase() === name.toLowerCase(),
  );
  if (!found) throw new Error(textOf(TEXT).elsewhere(name));
  const repository = new RepositoryClient(app, found);
  const file = await repository.request("GET", RULES, {
    headers: { Accept: "application/vnd.github.raw+json" },
  });
  const rules = await file.json();
  const listed = await repository.request("GET", "/rulesets?includes_parents=false");
  const same = ((await listed.json()) as { id: number; name: string }[]).find(
    (item) => item.name === rules.name,
  );
  await repository.request(same ? "PUT" : "POST", `/rulesets${same ? `/${same.id}` : ""}`, {
    json: rules,
  });
  await uninstall(app, found);
  return save({ repository: name, used: `${appsUrl(organization)}/${app.slug}/advanced` });
}
