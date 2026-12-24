// `main` の保護。使い捨ての GitHub App（throwaway.ts）で、リポジトリのルール
// （.github/rulesets/main.json）を GitHub に設定する。
import { PROTECTION_APP, type RepositoryClient } from "./github";
import { throwaway } from "./throwaway";

const RULES = "/contents/.github/rulesets/main.json";

/** ルールを設定する。何度しても同じ。 */
async function protect(repository: RepositoryClient): Promise<true> {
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
  return true;
}

export const { load, begin, resume } = throwaway("alzprotect", PROTECTION_APP, protect);
