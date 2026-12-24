// Azure にサインインする。作業が出したコードを、本人が Microsoft の画面に入れる。
import { type FormEvent, useState } from "react";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { session } from "./session";
import type { WorkState } from "./types";

const TEXT = defineText(
  {
    signedIn: (name: string, account: string, tenant: string) =>
      `${name}（${account}）で、${tenant || "テナント"} にサインインしています。`,
    waiting: "サインインのコードを用意しています",
    checking: "確かめています",
    how: "下のコードを写して、Microsoft の画面に入れてください。グローバル管理者のアカウントでサインインします。",
    app: "Microsoft の画面には「Microsoft Azure CLI」と出ます。サインインの後は、この画面に戻ってください。",
    codeLabel: "コード",
    copy: "コードを写す",
    copied: "写しました",
    open: "Microsoft の画面を開く",
    choose: "使うテナントを選んでください",
    second: "もう一度、サインインしてください",
    secondWhy: (tenant: string) =>
      `サインインはできました。ただ、${tenant} は、このテナントに向けたサインイン（多要素認証など）を求めています。下の新しいコードで、同じアカウントで、もう一度サインインしてください。`,
    problems: {
      tenant:
        "このテナントに入れませんでした。テナントの名前が合っているか確かめて、もう一度サインインしてください。",
      unknown:
        "サインインはできました。ただ、使うテナントを決められませんでした。下の欄に、テナントの名前か ID を書いて、新しいコードを出してください。名前と ID は、Azure portal の「Microsoft Entra ID」の「概要」に出ています。",
      person:
        "作業を始めた人とは、別のアカウントです。始めた人のアカウントで、もう一度サインインしてください。",
    },
    problem: "サインインできませんでした",
    undecided: "テナントを書いてください",
    again: "もう一度サインインする",
    other: "別のアカウントか、別のテナントを使う",
    tenant: "テナント（分かるときだけ）",
    tenantHelp:
      "contoso.onmicrosoft.com のような名前か、ID です。空のままなら、アカウントのテナントに入ります。個人の Microsoft アカウントを使うときは、書いてください。",
    start: "新しいコードを出す",
    blocked:
      "会社の決まりで、コードでのサインインが止められていることがあります。そのときは、初期設定の手順書の「コマンドで進める」を使ってください。",
    failed: "できませんでした。",
  },
  {
    signedIn: (name: string, account: string, tenant: string) =>
      `Signed in to ${tenant || "the tenant"} as ${name} (${account}).`,
    waiting: "Getting a sign-in code",
    checking: "Checking",
    how: "Copy the code below and enter it on the Microsoft page. Sign in with a Global Administrator account.",
    app: "The Microsoft page shows “Microsoft Azure CLI”. After you sign in, come back to this page.",
    codeLabel: "Code",
    copy: "Copy the code",
    copied: "Copied",
    open: "Open the Microsoft page",
    choose: "Choose the tenant to use",
    second: "Sign in once more",
    secondWhy: (tenant: string) =>
      `You are signed in. But ${tenant} asks for a sign-in made for this tenant (multifactor authentication, for example). Sign in once more with the same account, using the new code below.`,
    problems: {
      tenant: "Could not enter this tenant. Check that its name is correct, then sign in again.",
      unknown:
        "You are signed in. But the tenant to use could not be decided. Write the name or ID of the tenant in the field below, and get a new code. The name and the ID are shown in “Overview” of “Microsoft Entra ID” in the Azure portal.",
      person:
        "This is a different account from the one that started the work. Sign in again with the account that started it.",
    },
    problem: "Could not sign in",
    undecided: "Write the tenant",
    again: "Sign in again",
    other: "Use another account or another tenant",
    tenant: "Tenant (only if you know it)",
    tenantHelp:
      "A name such as contoso.onmicrosoft.com, or an ID. Leave it empty to enter the tenant of the account. Fill it in when you use a personal Microsoft account.",
    start: "Get a new code",
    blocked:
      "Some companies block signing in with a code. In that case, follow “Use the commands” in the initial setup document.",
    failed: "Could not do this.",
  },
);

export function SignInStep({ state }: { state: WorkState }) {
  const text = useText(TEXT);
  const { person, signin, run } = state;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async (name: string, body: object) => {
    setBusy(true);
    setError("");
    try {
      await session.command(name, body);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.failed);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {person ? (
        <p>{text.signedIn(person.name, person.account, person.tenant)}</p>
      ) : signin.tenants.length > 0 ? (
        <>
          <p>{text.choose}</p>
          <p className="steps__actions">
            {signin.tenants.map((tenant) => (
              <button
                key={tenant.id}
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void send("tenant", { id: tenant.id })}
              >
                {tenant.name || tenant.id}
              </button>
            ))}
          </p>
        </>
      ) : signin.prompt ? (
        <>
          {signin.again && (
            <Callout title={text.second}>
              <p>{text.secondWhy(signin.again)}</p>
            </Callout>
          )}
          <Code url={signin.prompt.url} code={signin.prompt.code} />
        </>
      ) : signin.problem ? (
        <div role="alert">
          <Callout
            tone={signin.problem === "unknown" ? "warn" : "danger"}
            title={signin.problem === "unknown" ? text.undecided : text.problem}
          >
            <p>{text.problems[signin.problem]}</p>
          </Callout>
        </div>
      ) : (
        <p role="status">{text.waiting}</p>
      )}
      {run?.state !== "running" && (
        <Other
          busy={busy}
          open={signin.problem === "unknown"}
          onStart={(tenant) => send("signin", { tenant })}
        />
      )}
      {error && (
        <p role="alert" className="form__error">
          {error}
        </p>
      )}
    </>
  );
}

function Code({ url, code }: { url: string; code: string }) {
  const text = useText(TEXT);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
    } catch {
      // 写せないブラウザーでは、文字を選んで写してもらう。
    }
  };
  return (
    <>
      <p>{text.how}</p>
      <p>
        <span className="visually-hidden">{text.codeLabel}: </span>
        <strong className="setup__code">{code}</strong>
      </p>
      <p className="steps__actions">
        <button type="button" className="button button--ghost" onClick={() => void copy()}>
          {copied ? text.copied : text.copy}
        </button>
        <a className="button" href={url} target="_blank" rel="noreferrer">
          {text.open}
        </a>
      </p>
      <p>{text.app}</p>
    </>
  );
}

function Other({
  busy,
  open,
  onStart,
}: {
  busy: boolean;
  /** テナントを書いてもらうので、はじめから開いておく。 */
  open: boolean;
  onStart: (tenant: string) => Promise<void>;
}) {
  const text = useText(TEXT);
  const [tenant, setTenant] = useState("");
  const start = (event: FormEvent) => {
    event.preventDefault();
    void onStart(tenant);
  };
  return (
    <details className="setup__other" open={open || undefined}>
      <summary>{text.other}</summary>
      <form className="form" onSubmit={start}>
        <label className="form__field">
          <span className="form__label">{text.tenant}</span>
          <span className="form__help">{text.tenantHelp}</span>
          <span className="form__input">
            <input
              value={tenant}
              maxLength={253}
              autoCapitalize="none"
              onChange={(event) => setTenant(event.target.value)}
            />
          </span>
        </label>
        <p className="steps__actions">
          <button type="submit" className="button button--ghost" disabled={busy}>
            {text.start}
          </button>
        </p>
        <p className="form__help">{text.blocked}</p>
      </form>
    </details>
  );
}
