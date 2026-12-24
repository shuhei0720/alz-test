// ひな形の直しを取り込む。使い捨ての GitHub App（throwaway.ts）で、直しを入れたブランチを、
// 利用者のリポジトリに置く。プル リクエストを作ってマージするのは、本人。
//
// ポータルの App には、この権限を渡さない。ワークフローを書き換えられると、検査に通ったことに
// して、main に何でも入れられるから（docs/adr/ADR-0009-portal-requests-become-pull-requests.md）。
import { defineText, textOf } from "../../src/i18n";
import { TEMPLATE } from "../../src/template";
import {
  anonymous,
  fromBase64,
  GitHubError,
  type Reader,
  type RepositoryClient,
  UPDATE_APP,
} from "./github";
import { throwaway } from "./throwaway";

/** 取り込んだひな形の版（コミット）を控えるファイル。ひな形には置かない。 */
const VERSION = ".github/template-version";
/** 利用者が書く設定。ひな形の側でも変わっていたら、利用者のものを残す。 */
const SETTINGS = "config/";
/** 1 回の書き込みに入れる、文字の数の上限。 */
const CHUNK = 300_000;

const TEXT = defineText(
  {
    message: (version: string) => `chore: ひな形の直しを取り込む（${version}）`,
    source: (from: string, to: string) =>
      `ひな形（${TEMPLATE}）の ${from} から ${to} までの直しを取り込む。`,
    large: "ファイルが多すぎて、一覧を読み切れませんでした。",
    differs: (path: string) =>
      `取り込んだ内容が、ひな形と同じになりませんでした（${path}）。もう一度試してください。`,
  },
  {
    message: (version: string) => `chore: take in the template's changes (${version})`,
    source: (from: string, to: string) =>
      `Takes in the changes of the template (${TEMPLATE}) from ${from} to ${to}.`,
    large: "There are too many files to list.",
    differs: (path: string) =>
      `What was taken in is not the same as the template (${path}). Try again.`,
  },
);

type Entry = { mode: string; sha: string };
type Tree = Map<string, Entry>;
type Commit = { sha: string; commit: { tree: { sha: string }; committer: { date: string } } };

/** 取り込むもの。 */
type Plan = {
  /** ひな形の版に合わせるファイル。 */
  put: string[];
  /** 消すファイル。 */
  remove: string[];
  /** 利用者も変えていたので、ひな形の版で置き換えるファイル（put か remove にも入る）。 */
  overwritten: string[];
  /** ひな形の側でも変わった設定。利用者のものを残す。 */
  kept: string[];
};

/** 調べた結果。 */
export type Survey = Plan & {
  /** 前に取り込んだ版。分からなければ、空。 */
  base: string;
  /** ひな形の、いちばん新しい版。 */
  latest: string;
  /** 前の版からの、ひな形の直しの題。新しい順。 */
  titles: string[];
};

/** 取り込んだ結果。`branch` が空なら、取り込むものがなかった。 */
export type Outcome = Survey & { branch: string };

const same = (one?: Entry, other?: Entry) => one?.mode === other?.mode && one?.sha === other?.sha;
const nothing = (): Plan => ({ put: [], remove: [], overwritten: [], kept: [] });

/** 取り込むものを決める。ファイルごとに、前の版（`base`）・ひな形の最新（`latest`）・利用者の
 * いま（`ours`）を比べる。文の中身は混ぜない。`base` が分からないときは、設定のほかを全部
 * 最新に合わせ、ひな形で消えたファイルは、そのままにする。 */
function plan(base: Tree | null, latest: Tree, ours: Tree): Plan {
  const found = nothing();
  for (const path of [...new Set([...(base?.keys() ?? []), ...latest.keys()])].sort()) {
    const [before, now, mine] = [base?.get(path), latest.get(path), ours.get(path)];
    // ひな形が変えていないものと、もう同じものは、触らない。
    if (same(mine, now) || (base && same(before, now))) continue;
    const untouched = base ? same(mine, before) : !path.startsWith(SETTINGS);
    if (!untouched && path.startsWith(SETTINGS)) {
      // 利用者が消した設定（見本の払い出しなど）は、戻さないし、知らせない。
      if (mine || !base) found.kept.push(path);
      continue;
    }
    (now ? found.put : found.remove).push(path);
    if (!untouched) found.overwritten.push(path);
  }
  return found;
}

/** 文字のファイルなら、その文字。そうでなければ null。 */
function textOfFile(base64: string): string | null {
  const bytes = fromBase64(base64);
  if (bytes.includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return null;
  }
}

// --- 調べる ---------------------------------------------------------------------

async function tree(read: Reader, repository: string, sha: string): Promise<Tree> {
  const response = await read(`/repos/${repository}/git/trees/${sha}?recursive=1`);
  const listed = await response.json();
  if (listed.truncated) throw new Error(textOf(TEXT).large);
  const files = (listed.tree as (Entry & { path: string; type: string })[]).filter(
    (item) => item.type === "blob",
  );
  return new Map(files.map(({ path, mode, sha: blob }) => [path, { mode, sha: blob }]));
}

/** 前に取り込んだ版。控え（`recorded`）がなければ、ひな形から作ったときの、最初のコミットと
 * 同じ中身の版。 */
async function baseOf(template: Reader, ours: Reader, repository: string, recorded?: Entry) {
  if (recorded) {
    const blob = await (await ours(`/repos/${repository}/git/blobs/${recorded.sha}`)).json();
    const [version] = /^[0-9a-f]{40}$/m.exec(textOfFile(blob.content) ?? "") ?? [];
    if (version) return version;
  }
  // いちばん古いコミットは、一覧の最後のページにある。
  const commits = `/repos/${repository}/commits?sha=main&per_page=1`;
  const [, last = "1"] =
    /[?&]page=(\d+)>; rel="last"/.exec((await ours(commits)).headers.get("Link") ?? "") ?? [];
  const [root] = (await (await ours(`${commits}&page=${last}`)).json()) as Commit[];
  if (!root) return "";
  const until = encodeURIComponent(root.commit.committer.date);
  const before = await template(`/repos/${TEMPLATE}/commits?sha=main&per_page=30&until=${until}`);
  const origin = ((await before.json()) as Commit[]).find(
    (item) => item.commit.tree.sha === root.commit.tree.sha,
  );
  return origin?.sha ?? "";
}

/** ひな形にない版（控えの書き間違いなど）は、分からないものとして扱う。 */
function unknown(failure: unknown): null {
  if (failure instanceof GitHubError && [404, 409, 422].includes(failure.status)) return null;
  throw failure;
}

async function survey(template: Reader, ours: Reader, repository: string) {
  const latest: Commit = await (await template(`/repos/${TEMPLATE}/commits/main`)).json();
  const head: Commit = await (await ours(`/repos/${repository}/commits/main`)).json();
  const mine = await tree(ours, repository, head.commit.tree.sha);
  const base = await baseOf(template, ours, repository, mine.get(VERSION));
  const found: Survey = { base, latest: latest.sha, titles: [], ...nothing() };
  let files: Tree = new Map();
  if (base === latest.sha) return { found, head, files };
  files = await tree(template, TEMPLATE, latest.sha);
  const before = base ? await tree(template, TEMPLATE, base).catch(unknown) : null;
  if (!before) found.base = "";
  Object.assign(found, plan(before, files, mine));
  if (before) {
    const compared = await template(`/repos/${TEMPLATE}/compare/${base}...${latest.sha}`);
    const { commits } = (await compared.json()) as { commits: { commit: { message: string } }[] };
    found.titles = commits.map((item) => item.commit.message.split("\n")[0] ?? "").reverse();
  }
  return { found, head, files };
}

/** App を作る前に、取り込むものがあるかを見る。公開のリポジトリだけで分かる。 */
export async function look(repository: string): Promise<Survey> {
  return (await survey(anonymous, anonymous, repository)).found;
}

// --- 取り込む -------------------------------------------------------------------

type Write = { path: string; mode: string; type: "blob"; content?: string; sha?: string | null };

/** 続けて書き込むときは、1 秒あける（GitHub の決まり）。 */
const pause = () => new Promise((done) => setTimeout(done, 1000));

/** ひな形のファイルを、利用者のリポジトリに書く形にする。`plain` なら、文字のファイルは、
 * まとめて送れる形にする。そのほかは、先に、中身だけを 1 つずつ置く。 */
async function copies(
  repository: RepositoryClient,
  template: Reader,
  paths: string[],
  files: Tree,
  plain: boolean,
) {
  const contents: string[] = [];
  // 読むのは、6 つずつ。
  for (let next = 0; next < paths.length; next += 6) {
    const read = paths.slice(next, next + 6).map(async (path) => {
      const blob = `/repos/${TEMPLATE}/git/blobs/${files.get(path)?.sha}`;
      return (await (await template(blob)).json()).content as string;
    });
    contents.push(...(await Promise.all(read)));
  }
  const writes: Write[] = [];
  for (const [index, path] of paths.entries()) {
    const base64 = contents[index] ?? "";
    const write = { path, mode: files.get(path)?.mode ?? "100644", type: "blob" as const };
    const content = plain ? textOfFile(base64) : null;
    if (content !== null) {
      writes.push({ ...write, content });
      continue;
    }
    await pause();
    const json = { content: base64, encoding: "base64" };
    const placed = await (await repository.request("POST", "/git/blobs", { json })).json();
    writes.push({ ...write, sha: placed.sha });
  }
  return writes;
}

/** `base` のツリーに、`writes` を重ねたツリーを作る。大きければ、分けて送る。 */
async function place(repository: RepositoryClient, base: string, writes: Write[]) {
  let made = base;
  let [part, size]: [Write[], number] = [[], 0];
  for (const [index, write] of writes.entries()) {
    part.push(write);
    size += write.content?.length ?? 0;
    if (size < CHUNK && index < writes.length - 1) continue;
    const json = { base_tree: made, tree: part };
    made = (await (await repository.request("POST", "/git/trees", { json })).json()).sha;
    [part, size] = [[], 0];
    await pause();
  }
  return made;
}

/** 直しを入れたブランチを置く。何度しても同じ。 */
async function update(repository: RepositoryClient, name: string): Promise<Outcome> {
  // ひな形は公開している。App の鍵で読めなければ、鍵なしで読む。
  const template: Reader = (path, headers) =>
    repository.read(path, headers).catch((failure) => {
      if (!(failure instanceof GitHubError) || !failure.status) throw failure;
      return anonymous(path, headers);
    });
  const { found, head, files } = await survey(template, repository.read, name);
  const paths = [...found.put, ...found.remove];
  if (!paths.length) return { ...found, branch: "" };
  const version = found.latest.slice(0, 7);

  const file = { mode: "100644", type: "blob" as const };
  let made = await place(repository, head.commit.tree.sha, [
    ...found.remove.map((path) => ({ ...file, path, sha: null })),
    ...(await copies(repository, template, found.put, files, true)),
    { ...file, path: VERSION, content: `${found.latest}\n` },
  ]);
  // 置いたものが、ひな形と 1 バイトも違わないことを確かめてから、ブランチにする。
  const differing = async () => {
    const placed = await tree(repository.read, name, made);
    return paths.filter((path) => !same(placed.get(path), files.get(path)));
  };
  let wrong = await differing();
  if (wrong.length) {
    // 文字として送って、中身が変わったものは、中身をそのまま置き直す。
    const again = wrong.filter((path) => files.has(path));
    made = await place(repository, made, await copies(repository, template, again, files, false));
    wrong = await differing();
  }
  if (wrong[0]) throw new Error(textOf(TEXT).differs(wrong[0]));

  const text = textOf(TEXT);
  const body = [
    text.source(found.base.slice(0, 7) || "?", version),
    ...found.titles.map((title) => `- ${title}`),
  ];
  const message = `${text.message(version)}\n\n${body.join("\n")}\n`;
  const commit = { message, tree: made, parents: [head.sha] };
  const { sha } = await (await repository.request("POST", "/git/commits", { json: commit })).json();
  const branch = `update/${version}`;
  await repository
    .request("POST", "/git/refs", { json: { ref: `refs/heads/${branch}`, sha } })
    .catch((failure) => {
      // 前に置いたブランチがあれば、置き直す。
      if (!(failure instanceof GitHubError) || failure.status !== 422) throw failure;
      const json = { sha, force: true };
      return repository.request("PATCH", `/git/refs/heads/${branch}`, { json });
    });
  return { ...found, branch };
}

export const { load, begin, resume } = throwaway("alzupdate", UPDATE_APP, update);
