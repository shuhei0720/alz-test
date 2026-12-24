// 新しい申請。種類を選び、対象の払い出し（チームの申請では、チーム）を選び、フォームを書いて、出す。
// フォームは、設定のスキーマから作る。はじめに入っているのは、いまの内容。
// 基盤の設定を変える申請（アドレスの予約、基盤の設定）と、新しく作る申請には、対象がない。
import { useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import {
  ApiError,
  type Problem,
  type ProposalView,
  post,
  type RequestForm,
  type RequestItem,
  type RequestKind,
  type Schema,
  type Session,
  useFirewallLedger,
  useProposal,
  useRequestForm,
  useRequestKinds,
  useSubscriptions,
  useTeams,
} from "../api";
import { Callout } from "../components/Callout";
import { fieldId, labelOf, SchemaForm } from "../components/SchemaForm";
import { Empty, ErrorState, Loading } from "../components/States";
import { defineText, type Language, useText } from "../i18n";
import { Bought, EstimatePanel, SkuLists, skuLists } from "./RequestPurchase";
import { closedReason } from "./Requests";

const TEXT = defineText(
  {
    inquiryTitle: "問い合わせ",
    inquirySummary: "ここにない申請や、わからないことを、基盤管理者に聞く。",
    requests: "申請",
    newRequest: "新しい申請",
    choose: "何を申請するかを、選んでください",
    closedTitle: "いまは、申請を受け付けていません",
    closedNote: (titles: string[]) =>
      `問い合わせは、できます。${titles.length > 0 ? `${titles.join("、")}も、申請できます。` : ""}`,
    loadingKinds: "申請の種類を読み込んでいます",
    guide: { before: "申請の進み方は、", link: "利用者ガイド", after: "にあります。" },
    noKind: "この種類の申請は、ありません",
    chooseKind: "申請の種類を選ぶ",
    kindClosedTitle: "いまは、この申請を受け付けていません",
    inquiryOpen: { before: "", link: "問い合わせ", after: "は、できます。" },
    loadingSubscriptions: "サブスクリプションを読み込んでいます",
    noSubscriptions: "申請できるサブスクリプションがありません",
    needRole: {
      before:
        "この申請には、対象のサブスクリプションの、所有者か共同作成者のロールが要ります。新しく使い始めるときは、",
      link: "サブスクリプションの払い出し",
      after: "を申請してください。",
    },
    targetLandingZone: "対象の払い出し",
    pick: "選んでください",
    option: (name: string, key: string) => `${name}（${key}）`,
    loadingTeams: "チームを読み込んでいます",
    noTeams: "申請できるチームがありません",
    needTeamAdmin: {
      before: "この申請は、チームの管理者と基盤管理者が出せます。新しく作るときは、",
      link: "チームの作成",
      after: "を申請してください。",
    },
    targetTeam: "対象のチーム",
    loadingForm: "フォームを読み込んでいます",
    proposalFailed: "推奨の構成を読み込めませんでした",
    emptyForm: "フォームは、空のまま書けます。",
    proposalReason: (summary: string) => `エージェントへの相談で出た推奨の構成です。${summary}`,
    current: "いまの内容が、入っています。変えたいところだけを、書き換えてください。",
    zonesNow: "いまあるゾーン",
    noneYet: "まだありません。",
    zonesHelp: {
      before: "ほかの払い出しのゾーンと名前が重ならないかは、",
      link: "台帳",
      after:
        "で確かめられます。作られたゾーンのレコードは、Azure ポータルか Azure CLI で、自分で登録します。",
    },
    purchaseTitle: "承認されると、そのまま買います",
    purchaseNote:
      "予約は、取り消せない取引です。期間のあいだ使わなくなっても、払い続けます。買ったものは、変えることも消すこともできません。",
    proposalTitle: "エージェントが出した、推奨の構成を入れました",
    proposalNote:
      "払い出し先、種類、予算（月額の概算の 2 割増し）、VNet とサブネットが入っています。責任者や使う人など、残りを書いてから出してください。",
    backToAdvice: "相談に戻る",
    reason: "申請の理由",
    reasonHelp:
      "なぜ要るのかを、基盤管理者に伝えます（10 文字以上）。理由と、あなたの名前は、ポータルの中だけに残します。",
    send: "申請を出す",
    commonRules: "共通ルールで、もう通っている通信",
    loading: "読み込んでいます。",
    none: "ありません。",
    noFirewall:
      "この基盤には、いま Azure Firewall がありません（free）。書いたルールは、Azure Firewall を置く構成になると効きます。",
    rulesHelp: {
      before: "宛先と送信元の詳しい中身は、",
      link: "台帳",
      after: "で確かめられます。要らなくなったルールは、「外す」で消せます。",
    },
    subject: "件名",
    required: "必須",
    body: "内容",
    bodyHelp:
      "聞きたいこと、困っていることを、書いてください（10 文字以上）。基盤管理者が、ここで答えます。",
    sendInquiry: "問い合わせを送る",
    sendFailed: "送れませんでした。",
    problems: (count: number) => `直すところが、${count} つあります`,
    whole: "全体",
    sending: "送っています",
    cancel: "やめる",
  },
  {
    inquiryTitle: "Question",
    inquirySummary:
      "Ask a platform administrator about a request that is not listed here, or about anything you are not sure of.",
    requests: "Requests",
    newRequest: "New request",
    choose: "Choose what to request",
    closedTitle: "Requests are not accepted right now",
    closedNote: (titles: string[]) =>
      `You can still ask questions.${titles.length > 0 ? ` You can also request: ${titles.join(", ")}.` : ""}`,
    loadingKinds: "Loading request types",
    guide: { before: "How requests proceed is explained in the ", link: "user guide", after: "." },
    noKind: "There is no request of this type",
    chooseKind: "Choose a request type",
    kindClosedTitle: "This request is not accepted right now",
    inquiryOpen: { before: "You can still ", link: "ask a question", after: "." },
    loadingSubscriptions: "Loading subscriptions",
    noSubscriptions: "No subscriptions you can make this request for",
    needRole: {
      before:
        "This request needs the Owner or Contributor role on the subscription. To start using a new one, request ",
      link: "subscription vending",
      after: ".",
    },
    targetLandingZone: "Landing zone",
    pick: "Choose one",
    option: (name: string, key: string) => `${name} (${key})`,
    loadingTeams: "Loading teams",
    noTeams: "No teams you can make this request for",
    needTeamAdmin: {
      before:
        "Team administrators and platform administrators can make this request. To create a new team, request ",
      link: "team creation",
      after: ".",
    },
    targetTeam: "Team",
    loadingForm: "Loading the form",
    proposalFailed: "Could not load the recommended configuration",
    emptyForm: "You can still fill in the empty form.",
    proposalReason: (summary: string) =>
      `The configuration recommended by the agent in configuration advice. ${summary}`,
    current: "The form shows the current settings. Change only what you want to change.",
    zonesNow: "Current zones",
    noneYet: "None yet.",
    zonesHelp: {
      before: "Check in the ",
      link: "ledger",
      after:
        " that the zone names do not overlap with the zones of other landing zones. You add the records in the created zones yourself, with the Azure portal or the Azure CLI.",
    },
    purchaseTitle: "Once approved, it is bought right away",
    purchaseNote:
      "A reservation cannot be cancelled. You keep paying for the whole term, even if you stop using it. What you buy cannot be changed or removed.",
    proposalTitle: "The configuration recommended by the agent is filled in",
    proposalNote:
      "The management group, workload type, budget (the monthly estimate plus 20%), VNet and subnets are filled in. Fill in the rest, such as the owner and the users, before you send it. ",
    backToAdvice: "Back to advice",
    reason: "Reason for the request",
    reasonHelp:
      "Tell the platform administrators why you need it (10 characters or more). The reason and your name are kept only in the portal.",
    send: "Send the request",
    commonRules: "Traffic already allowed by the common rules",
    loading: "Loading.",
    none: "None.",
    noFirewall:
      "This platform has no Azure Firewall right now (free). The rules you write take effect when the platform moves to a configuration with Azure Firewall.",
    rulesHelp: {
      before: "See the details of destinations and sources in the ",
      link: "ledger",
      after: ". Rules you no longer need can be taken out with “Remove”.",
    },
    subject: "Subject",
    required: "Required",
    body: "Details",
    bodyHelp:
      "Write what you want to ask or what you are stuck on (10 characters or more). A platform administrator answers here.",
    sendInquiry: "Send the question",
    sendFailed: "Could not send.",
    problems: (count: number) =>
      count === 1 ? "There is 1 thing to fix" : `There are ${count} things to fix`,
    whole: "General",
    sending: "Sending",
    cancel: "Cancel",
  },
);

const INQUIRY = { key: "inquiry" };

export function RequestNew({ session }: { session: Session }) {
  const { kind } = useParams();
  const [params] = useSearchParams();
  const landingZone = params.get("landing_zone") ?? "";
  const team = params.get("team") ?? "";

  if (!kind) {
    return <KindPicker platform={session.platform} landingZone={landingZone} team={team} />;
  }
  if (kind === INQUIRY.key) return <Inquiry />;
  return (
    <Definition platform={session.platform} kindKey={kind} landingZone={landingZone} team={team} />
  );
}

function Page({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  const text = useText(TEXT);
  return (
    <>
      <p className="crumbs">
        <Link to="/requests">{text.requests}</Link> › {text.newRequest}
      </p>
      <article className="entry">
        <h1 className="entry__title">{title}</h1>
        {note && <p className="entry__note">{note}</p>}
        <div className="entry__body">{children}</div>
      </article>
    </>
  );
}

// --- 種類を選ぶ ------------------------------------------------------------

function KindPicker({
  platform,
  landingZone,
  team,
}: {
  platform: Session["platform"];
  landingZone: string;
  team: string;
}) {
  const text = useText(TEXT);
  const kinds = useRequestKinds();
  // 払い出しやチームの画面から来たときは、対象を選んだままにする。
  const targetOf = (kind: RequestKind) => {
    if (kind.new || kind.platform) return "";
    if (kind.team) return team ? `?team=${encodeURIComponent(team)}` : "";
    return landingZone ? `?landing_zone=${encodeURIComponent(landingZone)}` : "";
  };
  const closed = closedReason(platform);
  // 基盤がない間も、基盤の設定を変える申請は、出せる。
  const open = (kinds.data ?? []).filter((kind) => !closedReason(platform, kind.platform));
  return (
    <Page title={text.newRequest} note={text.choose}>
      {closed && (
        <Callout tone="warn" title={text.closedTitle}>
          <p>
            {closed} {text.closedNote(open.map((kind) => kind.title))}
          </p>
        </Callout>
      )}
      {kinds.isPending ? (
        <Loading label={text.loadingKinds} />
      ) : kinds.isLoadingError ? (
        <ErrorState error={kinds.error} onRetry={() => kinds.refetch()} />
      ) : (
        <ul className="kinds">
          {kinds.data.map((kind) => (
            <li key={kind.key}>
              {open.includes(kind) ? (
                <Link className="kinds__title" to={`/requests/new/${kind.key}${targetOf(kind)}`}>
                  {kind.title}
                </Link>
              ) : (
                <span className="kinds__title">{kind.title}</span>
              )}
              <span className="kinds__summary">{kind.summary}</span>
            </li>
          ))}
          <li>
            <Link className="kinds__title" to={`/requests/new/${INQUIRY.key}`}>
              {text.inquiryTitle}
            </Link>
            <span className="kinds__summary">{text.inquirySummary}</span>
          </li>
        </ul>
      )}
      <p className="entry__note">
        {text.guide.before}
        <Link to="/docs/GUIDE-001">{text.guide.link}</Link>
        {text.guide.after}
      </p>
    </Page>
  );
}

// --- 設定を変える申請 ------------------------------------------------------

function Definition({
  platform,
  kindKey,
  landingZone,
  team,
}: {
  platform: Session["platform"];
  kindKey: string;
  landingZone: string;
  team: string;
}) {
  const text = useText(TEXT);
  const kinds = useRequestKinds();
  if (kinds.isPending) return <Loading label={text.loadingKinds} />;
  if (kinds.isLoadingError)
    return <ErrorState error={kinds.error} onRetry={() => kinds.refetch()} />;
  const kind = kinds.data.find((item) => item.key === kindKey);
  if (!kind) {
    return (
      <Empty title={text.noKind}>
        <p>
          <Link className="button" to="/requests/new">
            {text.chooseKind}
          </Link>
        </p>
      </Empty>
    );
  }
  const closed = closedReason(platform, kind.platform);
  return (
    <Page title={kind.title} note={kind.summary}>
      {closed ? (
        <Callout tone="warn" title={text.kindClosedTitle}>
          <p>
            {closed} {text.inquiryOpen.before}
            <Link to="/requests/new/inquiry">{text.inquiryOpen.link}</Link>
            {text.inquiryOpen.after}
          </p>
        </Callout>
      ) : kind.new || kind.platform ? (
        <Loaded kind={kind} />
      ) : kind.team ? (
        <TeamTarget kind={kind} chosen={team} />
      ) : (
        <Target kind={kind} chosen={landingZone} />
      )}
    </Page>
  );
}

/** 対象の払い出しを選ぶ。申請できるのは、所有者か共同作成者のロールを持っているものだけ。 */
function Target({ kind, chosen: asked }: { kind: RequestKind; chosen: string }) {
  const text = useText(TEXT);
  const subscriptions = useSubscriptions();
  const [, setParams] = useSearchParams();
  const targets = (subscriptions.data ?? []).filter(
    (item) => item.kind === "landing-zone" && item.landing_zone && item.can_request,
  );
  // 申請できないものを指定されても、選んだことにしない。
  const chosen = targets.some((item) => item.landing_zone === asked) ? asked : "";
  const only = targets.length === 1 ? (targets[0]?.landing_zone ?? "") : "";

  // 選べるものが 1 つなら、それにする。
  useEffect(() => {
    if (!chosen && only) setParams({ landing_zone: only }, { replace: true });
  }, [chosen, only, setParams]);

  if (subscriptions.isPending) return <Loading label={text.loadingSubscriptions} />;
  if (subscriptions.isLoadingError) {
    return <ErrorState error={subscriptions.error} onRetry={() => subscriptions.refetch()} />;
  }
  if (targets.length === 0) {
    return (
      <Empty title={text.noSubscriptions}>
        <p>
          {text.needRole.before}
          <Link to="/requests/new/subscription">{text.needRole.link}</Link>
          {text.needRole.after}
        </p>
      </Empty>
    );
  }
  return (
    <>
      <div className="form__field">
        <label className="form__label" htmlFor="target">
          {text.targetLandingZone}
        </label>
        <span className="form__input">
          <select
            id="target"
            value={chosen}
            onChange={(event) => setParams({ landing_zone: event.target.value }, { replace: true })}
          >
            {!chosen && <option value="">{text.pick}</option>}
            {targets.map((item) => (
              <option key={item.landing_zone} value={item.landing_zone}>
                {text.option(item.display_name, item.landing_zone)}
              </option>
            ))}
          </select>
        </span>
      </div>
      {chosen && <Loaded key={chosen} kind={kind} landingZone={chosen} />}
    </>
  );
}

/** 対象のチームを選ぶ。申請できるのは、チームの管理者と基盤管理者だけ。 */
function TeamTarget({ kind, chosen: asked }: { kind: RequestKind; chosen: string }) {
  const text = useText(TEXT);
  const teams = useTeams();
  const [, setParams] = useSearchParams();
  const targets = (teams.data ?? []).filter((item) => item.manageable);
  const chosen = targets.some((item) => item.name === asked) ? asked : "";
  const only = targets.length === 1 ? (targets[0]?.name ?? "") : "";

  useEffect(() => {
    if (!chosen && only) setParams({ team: only }, { replace: true });
  }, [chosen, only, setParams]);

  if (teams.isPending) return <Loading label={text.loadingTeams} />;
  if (teams.isLoadingError)
    return <ErrorState error={teams.error} onRetry={() => teams.refetch()} />;
  if (targets.length === 0) {
    return (
      <Empty title={text.noTeams}>
        <p>
          {text.needTeamAdmin.before}
          <Link to="/requests/new/team">{text.needTeamAdmin.link}</Link>
          {text.needTeamAdmin.after}
        </p>
      </Empty>
    );
  }
  return (
    <>
      <div className="form__field">
        <label className="form__label" htmlFor="target">
          {text.targetTeam}
        </label>
        <span className="form__input">
          <select
            id="target"
            value={chosen}
            onChange={(event) => setParams({ team: event.target.value }, { replace: true })}
          >
            {!chosen && <option value="">{text.pick}</option>}
            {targets.map((item) => (
              <option key={item.name} value={item.name}>
                {text.option(item.display_name, item.name)}
              </option>
            ))}
          </select>
        </span>
      </div>
      {chosen && <Loaded key={chosen} kind={kind} team={chosen} />}
    </>
  );
}

function Loaded({
  kind,
  landingZone = "",
  team = "",
}: {
  kind: RequestKind;
  landingZone?: string;
  team?: string;
}) {
  const text = useText(TEXT);
  const [params] = useSearchParams();
  const form = useRequestForm(kind.key, landingZone, team);
  // エージェントが出した推奨の構成から来たとき（`?proposal=<ID>`）は、それを下書きにする（FR-AGT-09）。
  const proposalId = kind.new ? params.get("proposal") : null;
  const proposal = useProposal(proposalId);
  if (form.isPending || (proposalId && proposal.isPending)) {
    return <Loading label={text.loadingForm} />;
  }
  if (form.isLoadingError) return <ErrorState error={form.error} onRetry={() => form.refetch()} />;
  return (
    <>
      {proposal.isLoadingError && (
        <Callout tone="warn" title={text.proposalFailed}>
          <p>
            {proposal.error.message} {text.emptyForm}
          </p>
        </Callout>
      )}
      <Filling
        kind={kind}
        landingZone={landingZone}
        team={team}
        form={form.data}
        proposal={proposal.data ?? null}
      />
    </>
  );
}

function Filling({
  kind,
  landingZone,
  team,
  form,
  proposal,
}: {
  kind: RequestKind;
  landingZone: string;
  team: string;
  form: RequestForm;
  proposal: ProposalView | null;
}) {
  const text = useText(TEXT);
  const [params] = useSearchParams();
  const [value, setValue] = useState(() =>
    proposal
      ? { ...form.value, ...proposal.draft }
      : withBenchmark(kind.key, form.value, params.get("mcsb")),
  );
  const [reason, setReason] = useState(() =>
    proposal ? text.proposalReason(proposal.summary) : "",
  );
  const sending = useSending(form.schema);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    sending.send({ kind: kind.key, landing_zone: landingZone, team, value, reason });
  };

  const purchase = kind.key === "purchase";
  const zones = (form.existing?.private_dns_zones ?? []) as string[];
  return (
    <form className="form" onSubmit={submit} noValidate>
      {!kind.new && !form.existing && <p className="form__help">{text.current}</p>}
      {kind.key === "dns" && (
        <section aria-labelledby="zones-now">
          <h2 className="form__legend" id="zones-now">
            {text.zonesNow}
          </h2>
          {zones.length === 0 ? (
            <p className="form__help">{text.noneYet}</p>
          ) : (
            <ul className="ledger__list">
              {zones.map((zone) => (
                <li key={zone} className="mono">
                  {zone}
                </li>
              ))}
            </ul>
          )}
          <p className="form__help">
            {text.zonesHelp.before}
            <Link to="/ledger/dns">{text.zonesHelp.link}</Link>
            {text.zonesHelp.after}
          </p>
        </section>
      )}
      {kind.key === "firewall" && <CommonRules />}
      {purchase && (
        <>
          <Callout tone="warn" title={text.purchaseTitle}>
            <p>{text.purchaseNote}</p>
          </Callout>
          <Bought existing={(form.existing?.purchases ?? []) as Record<string, unknown>[]} />
          <SkuLists landingZone={landingZone} value={value} />
        </>
      )}
      {proposal && (
        <Callout title={text.proposalTitle}>
          <p>
            {text.proposalNote}
            <Link to={`/consult/${proposal.conversation}`}>{text.backToAdvice}</Link>
          </p>
        </Callout>
      )}
      {sending.summary}
      <SchemaForm
        schema={form.schema}
        value={value}
        onChange={setValue}
        problems={sending.problems}
        lists={purchase ? skuLists(value) : []}
      />
      {purchase && <EstimatePanel landingZone={landingZone} value={value} />}
      <Reason
        label={text.reason}
        help={text.reasonHelp}
        path="/reason"
        value={reason}
        onChange={setReason}
        problems={sending.problems}
      />
      {sending.actions(text.send)}
    </form>
  );
}

/** 穴あけの申請の前に、共通ルールで通っている通信を見せる（同じ通信を、申請しなくてよいように）。 */
function CommonRules() {
  const text = useText(TEXT);
  const ledger = useFirewallLedger();
  const common = (ledger.data?.rules ?? []).filter((rule) => rule.scope === "common");
  return (
    <section aria-labelledby="common-rules">
      <h2 className="form__legend" id="common-rules">
        {text.commonRules}
      </h2>
      {ledger.isPending ? (
        <p className="form__help">{text.loading}</p>
      ) : common.length === 0 ? (
        <p className="form__help">{text.none}</p>
      ) : (
        <ul className="ledger__list">
          {common.map((rule) => (
            <li key={rule.name}>
              <span className="mono">{rule.name}</span>: {rule.description}
            </li>
          ))}
        </ul>
      )}
      {ledger.data && !ledger.data.firewall && <p className="form__help">{text.noFirewall}</p>}
      <p className="form__help">
        {text.rulesHelp.before}
        <Link to="/ledger/firewall">{text.rulesHelp.link}</Link>
        {text.rulesHelp.after}
      </p>
    </section>
  );
}

/**
 * 推奨事項から来たとき（`?mcsb=<ポリシーの定義の名前>`）は、その MCSB のポリシーを除外する行を、
 * 足しておく。すでにあれば、足さない。払い出しごと（セキュリティのタブから）は `mcsb` に、
 * 基盤全体（管理の推奨事項から）は `policies` に書く。
 */
function withBenchmark(kind: string, value: Record<string, unknown>, mcsb: string | null) {
  const fields: Record<string, [list: string, key: string]> = {
    exemption: ["exemptions", "mcsb"],
    benchmark: ["benchmark_exemptions", "policies"],
  };
  const field = fields[kind];
  if (!field || !mcsb || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(mcsb)) {
    return value;
  }
  const [list, key] = field;
  const items = (value[list] ?? []) as Record<string, string[] | undefined>[];
  if (items.some((item) => item[key]?.includes(mcsb))) return value;
  return { ...value, [list]: [...items, { name: `mcsb-${mcsb.slice(0, 8)}`, [key]: [mcsb] }] };
}

// --- 問い合わせ ------------------------------------------------------------

function Inquiry() {
  const text = useText(TEXT);
  const fields = useText(INQUIRY_FIELDS);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const sending = useSending(fields);
  const id = fieldId("/subject");
  const found = sending.problems.filter((problem) => problem.location === "/subject");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    sending.send({ kind: INQUIRY.key, subject, reason: body });
  };

  return (
    <Page title={text.inquiryTitle} note={text.inquirySummary}>
      <form className="form" onSubmit={submit} noValidate>
        {sending.summary}
        <div className="form__field" data-invalid={found.length > 0}>
          <label className="form__label" htmlFor={id}>
            {text.subject}
            <span className="form__mark form__mark--required">{text.required}</span>
          </label>
          <span className="form__input">
            <input
              id={id}
              type="text"
              value={subject}
              aria-invalid={found.length > 0 || undefined}
              onChange={(event) => setSubject(event.target.value)}
            />
          </span>
          {found.length > 0 && (
            <p className="form__error">{found.map((problem) => problem.message).join(" / ")}</p>
          )}
        </div>
        <Reason
          label={text.body}
          help={text.bodyHelp}
          path="/body"
          value={body}
          onChange={setBody}
          problems={sending.problems}
        />
        {sending.actions(text.sendInquiry)}
      </form>
    </Page>
  );
}

const INQUIRY_FIELDS: Record<Language, Schema> = {
  ja: { properties: { subject: { title: TEXT.ja.subject }, body: { title: TEXT.ja.body } } },
  en: { properties: { subject: { title: TEXT.en.subject }, body: { title: TEXT.en.body } } },
};

// --- 送る ------------------------------------------------------------------

/** 自由に書く欄。理由、問い合わせの内容。 */
function Reason({
  label,
  help,
  path,
  value,
  onChange,
  problems,
}: {
  label: string;
  help: string;
  path: string;
  value: string;
  onChange: (value: string) => void;
  problems: Problem[];
}) {
  const text = useText(TEXT);
  const id = fieldId(path);
  const found = problems.filter((problem) => problem.location === path);
  return (
    <div className="form__field" data-invalid={found.length > 0}>
      <label className="form__label" htmlFor={id}>
        {label}
        <span className="form__mark form__mark--required">{text.required}</span>
      </label>
      <p className="form__help" id={`${id}-help`}>
        {help}
      </p>
      <span className="form__input">
        <textarea
          id={id}
          rows={4}
          value={value}
          aria-describedby={`${id}-help`}
          aria-invalid={found.length > 0 || undefined}
          onChange={(event) => onChange(event.target.value)}
        />
      </span>
      {found.length > 0 && (
        <p className="form__error">{found.map((problem) => problem.message).join(" / ")}</p>
      )}
    </div>
  );
}

/** 申請を送る。直すところが返ってきたら、まとめて上に出し、そこへ移る。送れたら、その申請の画面へ移る。 */
function useSending(schema: Schema) {
  const text = useText(TEXT);
  const labels = useText(LABELS);
  const client = useQueryClient();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [problems, setProblems] = useState<Problem[]>([]);
  const box = useRef<HTMLDivElement>(null);
  const failed = error !== "" || problems.length > 0;

  // 直すところを知らせる箱へ、読み上げと表示の位置を移す。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 送るたびに、移す
  useEffect(() => {
    if (failed) box.current?.focus();
  }, [failed, problems, error]);

  const send = async (body: Record<string, unknown>) => {
    setBusy(true);
    setError("");
    setProblems([]);
    try {
      const sent = await post<RequestItem>("/api/requests", body);
      await client.invalidateQueries({ queryKey: ["requests"] });
      navigate(`/requests/${sent.id}`);
    } catch (failure) {
      if (failure instanceof ApiError && failure.problems.length > 0) setProblems(failure.problems);
      else setError(failure instanceof Error ? failure.message : text.sendFailed);
      setBusy(false);
    }
  };

  const summary = failed && (
    <div ref={box} tabIndex={-1} role="alert" className="callout callout--danger form__summary">
      <div>
        <p className="callout__title">{error || text.problems(problems.length)}</p>
        {problems.length > 0 && (
          <ul className="callout__body">
            {problems.map((problem) => (
              <li key={`${problem.location} ${problem.message}`}>
                {labels[problem.location] ?? (labelOf(schema, problem.location) || text.whole)}:{" "}
                {problem.message}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );

  const actions = (label: string) => (
    <p className="steps__actions">
      <button type="submit" className="button" disabled={busy}>
        <Send size={15} aria-hidden="true" />
        {busy ? text.sending : label}
      </button>
      <Link className="button button--ghost" to="/requests">
        {text.cancel}
      </Link>
    </p>
  );

  return { send, problems, summary, actions };
}

// スキーマにない欄の、名前。
const LABELS = defineText<Record<string, string>>(
  { "/reason": TEXT.ja.reason },
  { "/reason": TEXT.en.reason },
);
