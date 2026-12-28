// 設定を決める。選ぶ値は Azure から読み、入力の誤りは、CI と同じ規則で確かめる。
import { useQuery } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useId, useState } from "react";
import { Callout } from "../../src/components/Callout";
import { Confirm } from "../../src/components/Confirm";
import { ErrorState, Loading } from "../../src/components/States";
import { defineText, useText } from "../../src/i18n";
import { session } from "./session";
import type { Answers, Fault, Options, Role } from "./types";

const ROLES: Role[] = ["control_plane", "management", "connectivity", "security"];
/** 副リージョンのアドレスの初期値。 */
const SECOND_SPACE = "10.20.0.0/16";

const TEXT = defineText(
  {
    loading: "Azure のサブスクリプションとリージョンを読んでいます",
    subscriptions: "サブスクリプション",
    subscriptionsHelp: "役割ごとに、別のサブスクリプションを選びます。",
    few: (count: number) => `サブスクリプションが 4 つ要ります（いまは ${count} つ）`,
    fewBody:
      "Azure ポータルの「サブスクリプション」→「追加」で足してから、この画面を読み直してください。",
    installed: (names: string) => `このテナントには、もう基盤があります（${names}）`,
    installedBody:
      "「リソースの名前の先頭」を同じにすると、いまのポータルを、このリポジトリのものに置き換えます。別に作るなら、違う名前にしてください。",
    choose: "選んでください",
    roles: {
      control_plane: {
        name: "ポータルとパイプライン",
        use: "ポータル、デプロイの状態の記録、鍵を置く",
      },
      management: { name: "管理", use: "ログを集める" },
      connectivity: { name: "接続", use: "ネットワークの中心と DNS を置く" },
      security: { name: "セキュリティ", use: "セキュリティの監視に使う" },
    } as Record<Role, { name: string; use: string }>,
    regions: "リージョン",
    primary: "主リージョン",
    primaryHelp: "後から変えられません。選べるのは、デプロイと削除を実物で確かめたリージョンです。",
    second: "2 つ目のリージョンも使う",
    secondHelp: "後から、ポータルで足せます。",
    secondary: "副リージョン",
    space: "ネットワークのアドレスの範囲",
    spaceHelp: "社内のネットワークやほかのクラウドと重ならない範囲を、/16 で書きます。",
    contacts: "通知先のメールアドレス",
    contactsHelp:
      "障害、セキュリティ、予算の知らせが届きます。1 行に 1 つ。設定のファイルに書くので、公開のリポジトリでは誰でも読めます。",
    budgets: "1 か月の予算",
    budgetsHelp:
      "超えそうなときに、メールで知らせます（止まりはしません）。単位は、契約の通貨です。",
    billing: "新しいサブスクリプションの請求先",
    billingHelp:
      "ポータルの申請から、サブスクリプションを新しく作れるようになります。請求先は、リポジトリには書きません。あなたが所有者になっている請求先だけを選べます。",
    billingNone: "使わない（すでにあるサブスクリプションだけを使う）",
    billingEmpty:
      "このアカウントで選べる請求先がありません。すでにあるサブスクリプションを使う申請は、できます。",
    names: "名前",
    rootId: "リソースの名前の先頭",
    rootIdHelp: "英小文字と数字。リソースと管理グループの名前に入ります。後から変えられません。",
    rootName: "最上位の管理グループの表示名",
    domain: "ポータルから作るアカウントのドメイン",
    domainHelp:
      "ポータルの申請で、Entra ID のアカウントを作るときに使います。設定のファイルに書くので、公開のリポジトリでは誰でも読めます。",
    domainNone: "使わない（ポータルからアカウントを作らない）",
    check: "確かめて、次へ",
    checking: "確かめています",
    faults: "直すところがあります",
    failed: "できませんでした。",
    confirm: "この内容で、実行しますか",
    run: "実行する",
    running: "始めています",
    willDo: "すること",
    actions: [
      "作業の間だけ、あなたのアカウントに、テナント全体の所有者の権限を付けます（終わったら外します）",
      "常設部分（パイプラインの ID、状態の置き場所、ポータル）を作ります。費用は、月に数百円ほどです",
      "設定を、リポジトリの main に書きます",
      "パイプラインを動かし、ポータルを作ります",
    ],
    removed: (count: number) => `ひな形に入っている、元の環境の定義 ${count} 件を消します`,
    notYet: "ネットワークなどの基盤は、まだ作りません。ポータルから、構成を選んでデプロイします。",
  },
  {
    loading: "Reading your Azure subscriptions and regions",
    subscriptions: "Subscriptions",
    subscriptionsHelp: "Choose a different subscription for each role.",
    few: (count: number) => `You need 4 subscriptions (you have ${count})`,
    fewBody: "Add them in the Azure portal under Subscriptions > Add, then reload this page.",
    installed: (names: string) => `This tenant already has a platform (${names})`,
    installedBody:
      "With the same prefix of resource names, the current portal is replaced with one that belongs to this repository. To create a separate one, choose a different prefix.",
    choose: "Choose one",
    roles: {
      control_plane: {
        name: "Portal and pipelines",
        use: "Holds the portal, the deployment state, and the keys",
      },
      management: { name: "Management", use: "Collects the logs" },
      connectivity: { name: "Connectivity", use: "Holds the network hub and DNS" },
      security: { name: "Security", use: "Used for security monitoring" },
    },
    regions: "Regions",
    primary: "Primary region",
    primaryHelp:
      "You cannot change this later. You can choose the regions where deployment and removal have been verified.",
    second: "Use a second region too",
    secondHelp: "You can also add it later in the portal.",
    secondary: "Secondary region",
    space: "Network address range",
    spaceHelp:
      "A /16 range that does not overlap with your on-premises network or your other clouds.",
    contacts: "Email addresses for notifications",
    contactsHelp:
      "They receive notices about outages, security, and budgets. One per line. They are written to a configuration file, so anyone can read them in a public repository.",
    budgets: "Monthly budgets",
    budgetsHelp:
      "You get an email when a budget is about to be exceeded (nothing stops). In the currency of your agreement.",
    billing: "Billing scope for new subscriptions",
    billingHelp:
      "Lets portal requests create new subscriptions. The billing scope is not written to the repository. You can choose one only if you are its owner.",
    billingNone: "Do not use this (use existing subscriptions only)",
    billingEmpty:
      "This account has no billing scope to choose from. Requests that use existing subscriptions still work.",
    names: "Names",
    rootId: "Prefix of resource names",
    rootIdHelp:
      "Lowercase letters and digits. It becomes part of the names of resources and management groups. You cannot change it later.",
    rootName: "Display name of the top management group",
    domain: "Domain of accounts created from the portal",
    domainHelp:
      "Used when a portal request creates an Entra ID account. It is written to a configuration file, so anyone can read it in a public repository.",
    domainNone: "Do not use this (no accounts from the portal)",
    check: "Check and continue",
    checking: "Checking",
    faults: "Some values need fixing",
    failed: "Could not do this.",
    confirm: "Run with these settings?",
    run: "Run",
    running: "Starting",
    willDo: "What happens",
    actions: [
      "Your account gets the Owner role on the whole tenant while the work is running (it is removed at the end)",
      "The always-on part is created: pipeline identities, the state storage, and the portal. It costs a few hundred JPY a month",
      "The settings are written to the main branch of your repository",
      "The pipelines run and create the portal",
    ],
    removed: (count: number) =>
      `${count} definitions of the original environment that came with the template are deleted`,
    notYet:
      "The platform itself (networks and so on) is not created yet. You choose its configuration in the portal and deploy it from there.",
  },
);

export function SettingsStep({ tenant }: { tenant: string }) {
  const text = useText(TEXT);
  const options = useQuery({
    queryKey: ["options", tenant],
    queryFn: () => session.command<Options>("options"),
    staleTime: Number.POSITIVE_INFINITY,
    // 実行した後に選び直すときは、前に実行した答えを、読み直す。
    gcTime: 0,
  });
  if (options.error)
    return <ErrorState error={options.error} onRetry={() => void options.refetch()} />;
  if (!options.data) return <Loading label={text.loading} />;
  return <SettingsForm options={options.data} />;
}

function SettingsForm({ options }: { options: Options }) {
  const text = useText(TEXT);
  const [answers, setAnswers] = useState(options.answers);
  const [contacts, setContacts] = useState(options.answers.contacts.join("\n"));
  const [faults, setFaults] = useState<Fault[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [removed, setRemoved] = useState<string[] | null>(null);

  const set = (part: Partial<Answers>) => setAnswers((before) => ({ ...before, ...part }));
  const complete: Answers = {
    ...answers,
    contacts: contacts
      .split(/[\s,]+/)
      .map((item) => item.trim())
      .filter(Boolean),
  };
  const faultsOf = (field: string) =>
    faults.filter((fault) => fault.field === field).map((fault) => fault.message);
  // 入力欄に結び付かないもの。上にまとめて出す。
  const others = faults.filter((fault) => !fault.field);
  const [primary, secondary] = answers.regions;
  const setRegion = (index: number, part: Partial<Answers["regions"][number]>) =>
    set({
      regions: answers.regions.map((region, at) =>
        at === index ? { ...region, ...part } : region,
      ),
    });
  const regionChoices = options.regions.map((region) => ({
    value: region.name,
    label: region.display_name,
  }));

  const primaryNames = new Set(
    options.regions.filter((region) => region.primary).map((region) => region.name),
  );

  const check = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const found = await session.command<{ faults: Fault[]; removed: string[] }>(
        "check",
        complete,
      );
      setFaults(found.faults);
      if (found.faults.length === 0) setRemoved(found.removed);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.failed);
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    const found = await session.command<{ faults: Fault[] }>("run", complete);
    setFaults(found.faults);
    setRemoved(null);
  };

  return (
    <>
      <form className="form" onSubmit={check} noValidate>
        {options.subscriptions.length < ROLES.length && (
          <Callout tone="warn" title={text.few(options.subscriptions.length)}>
            <p>{text.fewBody}</p>
          </Callout>
        )}
        {options.installed.length > 0 && (
          <Callout tone="warn" title={text.installed(options.installed.join(", "))}>
            <p>{text.installedBody}</p>
          </Callout>
        )}
        <fieldset className="form__group">
          <legend className="form__legend">{text.subscriptions}</legend>
          <p className="form__help">{text.subscriptionsHelp}</p>
          {ROLES.map((role) => (
            <Field
              key={role}
              label={text.roles[role].name}
              help={text.roles[role].use}
              errors={faultsOf(`subscriptions.${role}`)}
            >
              {(id) => (
                <Select
                  id={id}
                  value={answers.subscriptions[role]}
                  empty={text.choose}
                  choices={options.subscriptions.map((item) => ({
                    value: item.id,
                    // 名前は重なることがあるので、ID の先頭も出す。
                    label: `${item.name}（${item.id.slice(0, 8)}）`,
                  }))}
                  onChange={(value) =>
                    set({ subscriptions: { ...answers.subscriptions, [role]: value } })
                  }
                />
              )}
            </Field>
          ))}
        </fieldset>

        <fieldset className="form__group">
          <legend className="form__legend">{text.regions}</legend>
          <Field label={text.primary} help={text.primaryHelp} errors={faultsOf("regions.0.name")}>
            {(id) => (
              <Select
                id={id}
                value={primary?.name ?? ""}
                choices={regionChoices.filter((item) => primaryNames.has(item.value))}
                onChange={(value) =>
                  set({
                    regions: answers.regions.map((region, at) =>
                      at === 0
                        ? { ...region, name: value }
                        : { ...region, name: secondRegion(options, value) },
                    ),
                  })
                }
              />
            )}
          </Field>
          <Field
            label={text.space}
            help={text.spaceHelp}
            errors={faultsOf("regions.0.address_space")}
          >
            {(id) => (
              <input
                id={id}
                value={primary?.address_space ?? ""}
                onChange={(event) => setRegion(0, { address_space: event.target.value })}
              />
            )}
          </Field>
          <div>
            <label className="form__check">
              <input
                type="checkbox"
                checked={Boolean(secondary)}
                disabled={!secondary && !secondRegion(options, primary?.name)}
                onChange={(event) =>
                  set({
                    regions: event.target.checked
                      ? [
                          ...answers.regions.slice(0, 1),
                          {
                            name: secondRegion(options, primary?.name),
                            address_space: SECOND_SPACE,
                          },
                        ]
                      : answers.regions.slice(0, 1),
                  })
                }
              />
              {text.second}
            </label>
            <p className="form__help">{text.secondHelp}</p>
          </div>
          {secondary && (
            <>
              <Field label={text.secondary} errors={faultsOf("regions.1.name")}>
                {(id) => (
                  <Select
                    id={id}
                    value={secondary.name}
                    choices={regionChoices.filter(
                      (item) => item.value === secondRegion(options, primary?.name),
                    )}
                    onChange={(value) => setRegion(1, { name: value })}
                  />
                )}
              </Field>
              <Field label={text.space} errors={faultsOf("regions.1.address_space")}>
                {(id) => (
                  <input
                    id={id}
                    value={secondary.address_space}
                    onChange={(event) => setRegion(1, { address_space: event.target.value })}
                  />
                )}
              </Field>
            </>
          )}
        </fieldset>

        <Field label={text.contacts} help={text.contactsHelp} errors={faultsOf("contacts")}>
          {(id) => (
            <textarea
              id={id}
              rows={2}
              value={contacts}
              onChange={(event) => setContacts(event.target.value)}
            />
          )}
        </Field>

        <fieldset className="form__group">
          <legend className="form__legend">{text.budgets}</legend>
          <p className="form__help">{text.budgetsHelp}</p>
          {ROLES.map((role) => (
            <Field
              key={role}
              label={text.roles[role].name}
              errors={faultsOf(`budgets.${role}`)}
              kind="number"
            >
              {(id) => (
                <input
                  id={id}
                  type="number"
                  min={0}
                  value={answers.budgets[role]}
                  onChange={(event) =>
                    set({
                      budgets: {
                        ...answers.budgets,
                        [role]: Math.trunc(Number(event.target.value)),
                      },
                    })
                  }
                />
              )}
            </Field>
          ))}
        </fieldset>

        {options.billing_scopes.length > 0 ? (
          <Field label={text.billing} help={text.billingHelp} errors={faultsOf("billing_scope")}>
            {(id) => (
              <Select
                id={id}
                value={answers.billing_scope}
                unset={text.choose}
                empty={text.billingNone}
                choices={options.billing_scopes.map((item) => ({
                  value: item.id,
                  label: item.name,
                }))}
                onChange={(value) => set({ billing_scope: value })}
              />
            )}
          </Field>
        ) : (
          <Callout title={text.billing}>
            <p>{text.billingEmpty}</p>
          </Callout>
        )}

        <fieldset className="form__group">
          <legend className="form__legend">{text.names}</legend>
          <Field label={text.rootId} help={text.rootIdHelp} errors={faultsOf("root_id")}>
            {(id) => (
              <input
                id={id}
                value={answers.root_id}
                onChange={(event) => set({ root_id: event.target.value.trim() })}
              />
            )}
          </Field>
          <Field label={text.rootName} errors={faultsOf("root_display_name")}>
            {(id) => (
              <input
                id={id}
                value={answers.root_display_name}
                onChange={(event) => set({ root_display_name: event.target.value })}
              />
            )}
          </Field>
          <Field label={text.domain} help={text.domainHelp} errors={faultsOf("user_domain")}>
            {(id) => (
              <Select
                id={id}
                value={answers.user_domain}
                unset={text.choose}
                empty={text.domainNone}
                choices={options.domains.map((item) => ({ value: item, label: item }))}
                onChange={(value) => set({ user_domain: value })}
              />
            )}
          </Field>
        </fieldset>

        {(faults.length > 0 || error) && (
          <div role="alert">
            <Callout tone="danger" title={error || text.faults}>
              {others.length > 0 && (
                <ul>
                  {others.map((fault) => (
                    <li key={fault.message}>{fault.message}</li>
                  ))}
                </ul>
              )}
            </Callout>
          </div>
        )}
        <p className="steps__actions">
          <button type="submit" className="button" disabled={busy}>
            {busy ? text.checking : text.check}
          </button>
        </p>
      </form>
      {removed && (
        <Confirm
          title={text.confirm}
          submit={text.run}
          busyLabel={text.running}
          onSubmit={run}
          onClose={() => setRemoved(null)}
        >
          <p>{text.willDo}</p>
          <ol>
            {text.actions.map((action) => (
              <li key={action}>{action}</li>
            ))}
            {removed.length > 0 && <li>{text.removed(removed.length)}</li>}
          </ol>
          <p>{text.notYet}</p>
        </Confirm>
      )}
    </>
  );
}

/** 主リージョンと一緒に使えるリージョン（実物で確かめた組の相手）。なければ空。 */
function secondRegion(options: Options, primary: string | undefined): string {
  return options.regions.find((region) => region.name === primary)?.paired ?? "";
}

function Field({
  label,
  help,
  errors,
  kind,
  children,
}: {
  label: string;
  help?: string;
  errors: string[];
  kind?: "number";
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="form__field" data-invalid={errors.length > 0}>
      <label className="form__label" htmlFor={id}>
        {label}
      </label>
      {help && <p className="form__help">{help}</p>}
      <div className="form__input" data-kind={kind}>
        {children(id)}
      </div>
      {errors.map((message) => (
        <p key={message} className="form__error">
          {message}
        </p>
      ))}
    </div>
  );
}

/** まだ選んでいないことを表す、`<option>` の値。空は「使わない」に使う。 */
const UNSET = "unset";

function Select({
  id,
  value,
  unset,
  empty,
  choices,
  onChange,
}: {
  id: string;
  /** 空は、`empty` を選んだとき。`null` は、まだどれも選んでいないとき。 */
  value: string | null;
  /** `null` のときの文言。どれかを選ぶと消える。 */
  unset?: string;
  /** 空を選ぶ文言。なければ、必ずどれかを選ぶ。 */
  empty?: string;
  choices: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <select id={id} value={value ?? UNSET} onChange={(event) => onChange(event.target.value)}>
      {value === null && (
        <option value={UNSET} disabled>
          {unset}
        </option>
      )}
      {empty !== undefined && <option value="">{empty}</option>}
      {choices.map((choice) => (
        <option key={choice.value} value={choice.value}>
          {choice.label}
        </option>
      ))}
    </select>
  );
}
