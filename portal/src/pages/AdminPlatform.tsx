// 管理の画面の、基盤のデプロイと削除。ポータルは、GitHub のパイプラインを起動して、進み具合を見せるだけ。
// Azure を変えるのは、パイプライン（docs/design/DES-007-portal.md の 8 章）。

import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight,
  Ban,
  Check,
  CircleDashed,
  Hourglass,
  type LucideIcon,
  Minus,
  Rocket,
  Trash2,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import {
  type BrokenRun,
  type CheckReason,
  type DestroyCheck,
  isActive,
  post,
  type Run,
  type RunState,
  type Session,
  type ShownRun,
  type Step,
  useDeployCheck,
  useDestroyCheck,
  usePipeline,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Confirm } from "../components/Confirm";
import { ErrorState, Loading, Stale } from "../components/States";
import { timeName } from "../format";
import { defineText, useText } from "../i18n";
import { isKnownStack, STACK_NAMES } from "../stacks";
import { TEMPLATE } from "../template";

const TEXT = defineText(
  {
    actions: {
      deploy: "デプロイ",
      destroy: "削除",
      plan: "差分の表示",
      change: "変更の反映",
      daily: "毎日の実行",
      manual: "手動の実行",
    },
    states: {
      queued: "待ち",
      running: "実行中",
      succeeded: "成功",
      failed: "失敗",
      cancelled: "中止",
      skipped: "実行なし",
    },
    phases: { plan: "差分の確認", apply: "適用", spec: "実環境テスト" },
    destroyPhase: "削除",
    byMerge: "main へのマージ",
    bySchedule: "定期実行",
    byGitHub: "GitHub から",
    title: "基盤",
    note: "デプロイと削除。Azure を変えるのは GitHub のパイプラインで、ポータルは起動するだけです",
    notReady: "初期設定（GitHub との連携）が済むと、ここから基盤をデプロイできます。",
    checking: "基盤のパイプラインを確かめています",
    state: "状態",
    profile: "構成",
    deploy: "基盤をデプロイする",
    destroy: "基盤を削除する",
    busy: "動いている間は、次のデプロイや削除を始められません。",
    destroying: "削除中",
    deploying: "デプロイ中",
    deployed: "デプロイ済み",
    notDeployed: "未デプロイ",
    current: (action: string) => `いまの${action}`,
    last: (action: string) => `最後の${action}`,
    onGitHub: "GitHub で見る",
    dot: " ・ ",
    finished: "終わったスタック",
    finishedOf: (done: number, total: number) => `${total} 個のうち ${done} 個が終わった`,
    log: "ログ",
    reasons: (name: string) => `${name} の失敗した理由`,
    otherFailures: "スタックの外で失敗したところ",
    waiting: (action: string) => `先に、「${action}」が動いています`,
    waitingBody: (action: string, by: string) =>
      `基盤のパイプラインは、1 つずつ動きます。先の実行（${by}）が終わると、この${action}が自動で始まります。待つだけで大丈夫です。`,
    waitingAt: (stack: string, phase: string) => `先の実行は、いま「${stack}」の${phase}です。`,
    approval: "GitHub で、承認を待っています",
    approvalBody:
      "リポジトリの環境（Environments）に承認者を設定してあるので、適用の前に止まります。「GitHub で見る」を開き、「Review deployments」で承認すると、進みます。",
    broken: (action: string) => `「${action}」が、失敗しました`,
    brokenLead:
      "main の設定の一部が、Azure に適用されていないかもしれません。次の順に進めてください。",
    brokenWhere: "失敗したところ",
    brokenRetry:
      "上の「基盤をデプロイする」を押す。main の内容を、まとめて適用し直します。Azure や GitHub の一時的な失敗なら、これで終わります。",
    recovered: (action: string) => `この後の「${action}」が、残りを適用しました`,
    recoveredBody:
      "このデプロイは途中で失敗しましたが、その後の実行が、main の内容を最後まで適用して、成功しました。もう一度デプロイする必要はありません。",
    failed: (action: string) => `${action}が、途中で失敗しました`,
    failedLead:
      "できているものは、そのまま残っています。一時的な失敗なら、数分待つと、自動のやり直しが始まります（2 回まで）。始まらないときは、次の順に進めてください。",
    failedRetry: (action: string) =>
      `もう一度、${action}を実行する。Azure や GitHub の一時的な失敗なら、続きから進んで終わります。`,
    failedSettings:
      "同じところでまた失敗したら、失敗したところに出ている理由を読む（出ていなければ「ログ」を開く）。設定（アドレスの範囲、予算、通知先など）が原因なら、下の「基盤の設定」で直してから、もう一度実行する。",
    failedReport: (link: ReactNode) => (
      <>
        設定では直せないときや、理由が分からないときは、{link}{" "}
        に、失敗した理由の文を貼って知らせる。
      </>
    ),
    failedCost:
      "止まっている間も、できあがったリソースの料金はかかります。しばらく使わないなら、「基盤を削除する」で消せます。",
    failedDocs: (link: ReactNode) => <>くわしい手順は、{link} にあります。</>,
    issueLink: "ひな形のリポジトリの Issue",
    cancelled: (action: string) => `${action}は、中止されました`,
    cancelledBody:
      "GitHub で止められたか、後から始まった実行に順番を譲りました。できているものは、そのまま残っています。必要なら、もう一度実行してください。",
    stepsLink: "基盤のデプロイと削除の手順",
    setupLink: "初期設定の手順",
    history: "履歴",
    historyNote: "基盤のパイプラインの、最近の 10 回",
    when: "いつ",
    what: "何を",
    who: "だれが",
    result: "結果",
    starting: "始めています",
    deployTitle: "基盤をデプロイしますか",
    deployStart: "デプロイを始める",
    deployBody:
      "管理グループの階層、ログ基盤、共有ネットワーク、ポリシー、払い出しを、上から順に適用します。何もない状態からは、free で 1 時間半ほど、production ではさらに 1〜2 時間かかります。",
    deployAgain:
      "基盤は、すでにデプロイ済みです。もう一度デプロイすると、設定どおりの状態に戻します。",
    deployCanary:
      "先に、検証用の階層へ適用して、実環境テストに合格してから、本番へ進みます。どこかで失敗すると、その先は変わりません。",
    lockChecking: "取り消せない設定がないかを確かめています…",
    lockUnreadable:
      "基盤の設定を読めませんでした。「不変ストレージへのログ書き出し」を有効にしていると、デプロイで、書き出し先がロックされます。ロックは取り消せません。",
    lockTitle: (days: number) => `ログの書き出し先を、${days} 日のあいだ、消せなくします`,
    lockBody: (days: number) =>
      `監査のログを残すために、書き出し先のストレージをロックします。ロックは取り消せません。基盤を全部削除しても、書き出し先だけは、最後のログから ${days} 日が過ぎるまで残り、保管の料金がかかります。もうロックしてあるときは、何も変わりません。`,
    lockAvoid: (link: ReactNode) => (
      <>
        試すだけのときや、後で全部消すつもりのときは、デプロイの前に、{link}
        で「不変ストレージへのログ書き出し」を無効にしてください。
      </>
    ),
    lockLink: "「基盤の構成を変える」",
    destroyTitle: "基盤を削除しますか",
    destroyStart: "削除を始める",
    destroyBody:
      "基盤が作ったものを、下から順に削除します。管理グループの階層、ポリシー、共有ネットワーク、ログ基盤、払い出しで作った VNet や予算、AI・データ・Databricks の一式（中のデータごと）、カスタムの Private DNS ゾーン（中のレコードごと）が消えます。",
    destroyKeeps:
      "サブスクリプションそのものと、常設部分（このポータル、state、CI 用の ID）、ログの書き出し先、チームのグループとアプリの登録は残ります。利用者が作ったリソースも残りますが、払い出しのネットワークのリソースグループ（rg-<払い出しの名前>-network-<リージョン>）は、中に置かれたものごと消えます。払い出しの VNet を使っているもの（NIC やプライベートエンドポイントなど）が残っていると、削除は、払い出しのところで止まります。",
    placedChecking: "払い出しのネットワークのリソースグループを確かめています…",
    placedNone: "払い出しのネットワークのリソースグループに、利用者が置いたリソースはありません。",
    placedUnreadable:
      "払い出しのネットワークのリソースグループを読めませんでした。削除の前に、Azure Portal で中身を確かめてください。",
    placedTitle: (count: number) =>
      `払い出しのネットワークのリソースグループに、利用者のリソースが ${count} 個あります`,
    placedBody:
      "削除すると、VNet を使っていないものは、リソースグループごと消えます（使っているものがあると、削除は払い出しのところで止まります）。残したいものは、先に別のリソースグループへ移してください。",
    placedLabel: "削除で消える、利用者のリソース",
    everything: "ふだんは残すものも消す",
    everythingBody:
      "ログの書き出し先（書き出した監査のログごと）と、チームのグループ（メンバーごと）・アプリの登録も消します。基盤をやめるときに選んでください。書き出し先の保持の設定をロックしてあると、書き出し先だけは、保持の期間が過ぎるまでだれにも消せないので、残ります。",
    destroyList: (link: ReactNode) => <>消えるものと残るものの一覧は、{link} にあります。</>,
    destroyPortal: (link: ReactNode) => (
      <>
        このポータルと常設部分も消すときは、基盤の削除が終わった後に、{link}
        の「全部消す」を行ってください。
      </>
    ),
    destroyConfirm: (id: ReactNode) => (
      <>確かめのため、最上位の管理グループ ID（{id}）を入力してください</>
    ),
  },
  {
    actions: {
      deploy: "Deploy",
      destroy: "Destroy",
      plan: "Plan",
      change: "Apply changes",
      daily: "Daily run",
      manual: "Manual run",
    },
    states: {
      queued: "Queued",
      running: "Running",
      succeeded: "Succeeded",
      failed: "Failed",
      cancelled: "Cancelled",
      skipped: "Skipped",
    },
    phases: { plan: "Plan", apply: "Apply", spec: "Live specs" },
    destroyPhase: "Destroy",
    byMerge: "Merge to main",
    bySchedule: "Scheduled run",
    byGitHub: "From GitHub",
    title: "Platform",
    note: "Deploy and destroy. The GitHub pipeline changes Azure; the portal only starts it",
    notReady:
      "Once the initial setup (connecting to GitHub) is done, you can deploy the platform from here.",
    checking: "Checking the platform pipeline",
    state: "State",
    profile: "Profile",
    deploy: "Deploy the platform",
    destroy: "Destroy the platform",
    busy: "While it runs, another deploy or destroy cannot be started.",
    destroying: "Destroying",
    deploying: "Deploying",
    deployed: "Deployed",
    notDeployed: "Not deployed",
    current: (action: string) => `Current run: ${action}`,
    last: (action: string) => `Last run: ${action}`,
    onGitHub: "See on GitHub",
    dot: " · ",
    finished: "Finished stacks",
    finishedOf: (done: number, total: number) =>
      `${done} of ${total} ${total === 1 ? "stack" : "stacks"} finished`,
    log: "Log",
    reasons: (name: string) => `Why ${name} failed`,
    otherFailures: "Failures outside the stacks",
    waiting: (action: string) => `"${action}" is running first`,
    waitingBody: (action: string, by: string) =>
      `The platform pipeline runs one at a time. When the earlier run (${by}) finishes, this ${action.toLowerCase()} starts by itself. You only need to wait.`,
    waitingAt: (stack: string, phase: string) =>
      `The earlier run is now at "${stack}" (${phase.toLowerCase()}).`,
    approval: "Waiting for approval on GitHub",
    approvalBody:
      'The repository environments have required reviewers, so the run stops before applying. Open "See on GitHub" and approve it under "Review deployments" to continue.',
    broken: (action: string) => `“${action}” failed`,
    brokenLead:
      "Part of the settings on main may not be applied to Azure. Go through these steps in order.",
    brokenWhere: "What failed",
    brokenRetry:
      "Choose “Deploy the platform” above. It applies everything on main again. If the failure was temporary on the side of Azure or GitHub, this finishes it.",
    recovered: (action: string) => `A later “${action}” applied the rest`,
    recoveredBody:
      "This deploy failed partway through, but a later run applied everything on main and succeeded. You do not need to deploy again.",
    failed: (action: string) => `${action} failed partway through`,
    failedLead:
      "What was already made stays as it is. If the failure was temporary, an automatic retry starts within a few minutes (up to twice). If it does not start, go on in this order.",
    failedRetry: (action: string) =>
      `Run the ${action.toLowerCase()} again. If the failure was temporary on the Azure or GitHub side, it continues from where it stopped and finishes.`,
    failedSettings:
      'If it fails at the same place again, read the reason shown at the failed step (open "Log" if none is shown). If a setting is the cause (address range, budgets, contacts and so on), fix it under "Platform settings" below, then run it again.',
    failedReport: (link: ReactNode) => (
      <>
        If settings cannot fix it, or the reason is unclear, report it in {link} and paste the
        reason text.
      </>
    ),
    failedCost:
      'Resources that were already created keep costing money while the run is stopped. If you will not use them for a while, remove them with "Destroy the platform".',
    failedDocs: (link: ReactNode) => <>The detailed steps are in {link}.</>,
    issueLink: "an issue on the template repository",
    cancelled: (action: string) => `${action} was cancelled`,
    cancelledBody:
      "It was stopped on GitHub, or it gave way to a run that started later. What is already done stays as it is. Run it again if you need to.",
    stepsLink: "Deploying and destroying the landing zone",
    setupLink: "initial setup procedure",
    history: "History",
    historyNote: "The last 10 runs of the platform pipeline",
    when: "When",
    what: "What",
    who: "Who",
    result: "Result",
    starting: "Starting",
    deployTitle: "Deploy the platform?",
    deployStart: "Start deploying",
    deployBody:
      "Applies the management group hierarchy, the log platform, the shared network, policies and vending, from the top down. From nothing, it takes about an hour and a half with free, and one to two hours longer with production.",
    deployAgain:
      "The platform is already deployed. Deploying again brings it back to the state in the settings.",
    deployCanary:
      "It is applied to the canary hierarchy first, and goes on to production only after the live specs pass. If a step fails, nothing after it changes.",
    lockChecking: "Checking for settings that cannot be undone…",
    lockUnreadable:
      "The platform settings could not be read. If “Log export to immutable storage” is enabled, deploying locks the export destination. A lock cannot be undone.",
    lockTitle: (days: number) => `The log archive cannot be deleted for ${days} days`,
    lockBody: (days: number) =>
      `To keep the audit logs, deploying locks the storage they are exported to. A lock cannot be undone. Even if you destroy the whole platform, the archive stays until ${days} days after the last log, and you keep paying for the storage. If it is already locked, nothing changes.`,
    lockAvoid: (link: ReactNode) => (
      <>
        If you are only trying the platform out, or plan to delete everything later, disable “Log
        export to immutable storage” in {link} before you deploy.
      </>
    ),
    lockLink: "“Change platform configuration”",
    destroyTitle: "Destroy the platform?",
    destroyStart: "Start destroying",
    destroyBody:
      "Deletes what the platform created, from the bottom up. The management group hierarchy, policies, the shared network, the log platform, the VNets and budgets created by vending, the AI, data, and Databricks services (with the data in them), and the custom Private DNS zones (with their records) are removed.",
    destroyKeeps:
      "The subscriptions themselves, the always-on part (this portal, the state, the CI identities), the log archive, the team groups and the app registrations stay. Resources that users created stay too, but the network resource group of each vended subscription (rg-<landing zone>-network-<region>) is deleted with everything in it. If something still uses a vended VNet (a NIC, a private endpoint and so on), destroying stops at vending.",
    placedChecking: "Checking the network resource groups of the vended subscriptions…",
    placedNone: "No user resources are in the network resource groups of the vended subscriptions.",
    placedUnreadable:
      "The network resource groups of the vended subscriptions could not be read. Check what is in them in the Azure portal before destroying.",
    placedTitle: (count: number) =>
      count === 1
        ? "1 user resource is in the network resource groups of the vended subscriptions"
        : `${count} user resources are in the network resource groups of the vended subscriptions`,
    placedBody:
      "Destroying deletes the ones that do not use the VNet, together with the resource group (if any of them use it, destroying stops at vending). Move what you want to keep to another resource group first.",
    placedLabel: "User resources that destroying deletes",
    everything: "Also delete what normally stays",
    everythingBody:
      "Also deletes the log archive (with the audit logs in it), the team groups (with their members) and the app registrations. Choose this when you stop using the platform. If the retention of the archive is locked, only the archive stays, because no one can delete it until the retention period ends.",
    destroyList: (link: ReactNode) => <>The list of what is removed and what stays is in {link}.</>,
    destroyPortal: (link: ReactNode) => (
      <>
        To delete this portal and the always-on part too, follow “Delete everything” in the {link}{" "}
        after the platform is destroyed.
      </>
    ),
    destroyConfirm: (id: ReactNode) => (
      <>To confirm, enter the ID of the top-level management group ({id})</>
    ),
  },
);

const STATES: Record<
  RunState,
  { tone: "neutral" | "ok" | "warn" | "danger" | "info"; icon: LucideIcon }
> = {
  queued: { tone: "neutral", icon: Hourglass },
  running: { tone: "info", icon: CircleDashed },
  succeeded: { tone: "ok", icon: Check },
  failed: { tone: "danger", icon: X },
  cancelled: { tone: "warn", icon: Ban },
  skipped: { tone: "neutral", icon: Minus },
};

function StateBadge({ state }: { state: RunState }) {
  const text = useText(TEXT);
  const { tone, icon } = STATES[state];
  return (
    <Badge tone={tone} icon={icon}>
      {text.states[state]}
    </Badge>
  );
}

/** だれが起動したか。ポータルから起動したものだけ、名前が分かる。 */
function startedBy(run: Run, text: (typeof TEXT)["ja"]) {
  if (run.by) return run.by;
  if (run.action === "change") return text.byMerge;
  if (run.action === "daily") return text.bySchedule;
  return text.byGitHub;
}

export function PlatformSection({ platform }: { platform: Session["platform"] }) {
  const text = useText(TEXT);
  const ready = platform.github_app === "installed";
  return (
    <section className="entry" aria-labelledby="platform-title">
      <h2 className="entry__title" id="platform-title">
        {text.title}
      </h2>
      <p className="entry__note">{text.note}</p>
      <div className="entry__body">
        {ready ? <Operations platform={platform} /> : <p>{text.notReady}</p>}
      </div>
    </section>
  );
}

function Operations({ platform }: { platform: Session["platform"] }) {
  const text = useText(TEXT);
  const pipeline = usePipeline();
  const client = useQueryClient();
  const [asking, setAsking] = useState<"deploy" | "destroy" | null>(null);

  // 動いていたものが終わったら、基盤の状態（枠が持っている）と、サブスクリプションを読み直す。
  const active = isActive(pipeline.data?.shown?.state);
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !active) {
      client.invalidateQueries({ queryKey: ["session"] });
      client.invalidateQueries({ queryKey: ["subscriptions"] });
    }
    wasActive.current = active;
  }, [active, client]);

  if (pipeline.isPending) return <Loading label={text.checking} rows={2} />;
  if (pipeline.isLoadingError) {
    return <ErrorState error={pipeline.error} onRetry={() => pipeline.refetch()} />;
  }

  const { shown, runs, broken } = pipeline.data;
  const started = () => {
    setAsking(null);
    client.invalidateQueries({ queryKey: ["pipeline"] });
    client.invalidateQueries({ queryKey: ["session"] });
  };

  return (
    <>
      <Stale query={pipeline} />
      <dl className="kv">
        <dt>{text.state}</dt>
        <dd>
          <PlatformState platform={platform} running={active ? shown : null} />
        </dd>
        <dt>{text.profile}</dt>
        <dd className="mono">{platform.profile}</dd>
      </dl>
      <p className="steps__actions">
        <button
          type="button"
          className="button"
          disabled={active}
          onClick={() => setAsking("deploy")}
        >
          <Rocket size={15} aria-hidden="true" />
          {text.deploy}
        </button>
        <button
          type="button"
          className="button button--danger"
          disabled={active}
          onClick={() => setAsking("destroy")}
        >
          <Trash2 size={15} aria-hidden="true" />
          {text.destroy}
        </button>
      </p>
      {active && <p>{text.busy}</p>}

      {asking === "deploy" && (
        <DeployDialog
          deployed={platform.deployed}
          onClose={() => setAsking(null)}
          onStarted={started}
        />
      )}
      {asking === "destroy" && (
        <DestroyDialog
          rootId={platform.root_id}
          onClose={() => setAsking(null)}
          onStarted={started}
        />
      )}

      {broken && platform.deployed && !active && <Broken run={broken} />}
      {shown && <Progress run={shown} />}
      <History runs={runs} />
    </>
  );
}

function PlatformState({
  platform,
  running,
}: {
  platform: Session["platform"];
  running: Run | null;
}) {
  const text = useText(TEXT);
  if (running) {
    return (
      <Badge tone="info" icon={CircleDashed}>
        {running.action === "destroy" ? text.destroying : text.deploying}
      </Badge>
    );
  }
  return platform.deployed ? (
    <Badge tone="ok" icon={Check}>
      {text.deployed}
    </Badge>
  ) : (
    <Badge tone="warn" icon={CircleDashed}>
      {text.notDeployed}
    </Badge>
  );
}

// --- 進み具合 --------------------------------------------------------------

function Progress({ run }: { run: ShownRun }) {
  const text = useText(TEXT);
  const stacks: Record<string, string> = useText(STACK_NAMES);
  const action = text.actions[run.action];
  const steps = run.steps;
  const done = steps.filter((step) => step.state === "succeeded").length;
  const active = isActive(run.state);
  const stackName = (step: Step) => (isKnownStack(step.name) && stacks[step.name]) || step.name;
  const aheadAt = run.ahead?.steps.find((step) => step.state === "running");
  return (
    <section className="progress" aria-labelledby="progress-title">
      <h3 className="progress__title" id="progress-title">
        {active ? text.current(action) : text.last(action)}
        <StateBadge state={run.state} />
      </h3>
      <p className="progress__meta">
        {startedBy(run, text)}
        {text.dot}
        <time dateTime={run.started}>{timeName(run.started)}</time>
        {run.url && (
          <>
            {text.dot}
            <a href={run.url} target="_blank" rel="noreferrer">
              {text.onGitHub}
              <ArrowUpRight size={13} aria-hidden="true" />
            </a>
          </>
        )}
      </p>
      {run.ahead && (
        <Callout title={text.waiting(text.actions[run.ahead.action])}>
          <p>
            {text.waitingBody(action, startedBy(run.ahead, text))}
            {aheadAt?.phase && text.waitingAt(stackName(aheadAt), text.phases[aheadAt.phase])}
          </p>
          {run.ahead.url && (
            <p>
              <a href={run.ahead.url} target="_blank" rel="noreferrer">
                {text.onGitHub}
                <ArrowUpRight size={13} aria-hidden="true" />
              </a>
            </p>
          )}
        </Callout>
      )}
      {run.approval && (
        <Callout tone="warn" title={text.approval}>
          <p>{text.approvalBody}</p>
        </Callout>
      )}
      <div
        className="meter"
        role="progressbar"
        aria-label={text.finished}
        aria-valuemin={0}
        aria-valuemax={steps.length}
        aria-valuenow={done}
        aria-valuetext={text.finishedOf(done, steps.length)}
      >
        <span style={{ width: `${steps.length ? (done / steps.length) * 100 : 0}%` }} />
      </div>
      <ol className="progress__steps">
        {steps.map((step, index) => (
          <li key={step.name} data-state={step.state}>
            <span className="progress__number" aria-hidden="true">
              {index + 1}
            </span>
            <span className="progress__name">
              {stackName(step)}
              {isKnownStack(step.name) && step.name !== "verify" && (
                <span className="progress__id mono">{step.name}</span>
              )}
            </span>
            <span className="progress__state">
              <StateBadge state={step.state} />
              {step.phase && (
                <span className="progress__phase">
                  {run.action === "destroy" && step.phase === "apply"
                    ? text.destroyPhase
                    : text.phases[step.phase]}
                </span>
              )}
              {step.url && (
                <a href={step.url} target="_blank" rel="noreferrer">
                  {text.log}
                  <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              )}
            </span>
            <Reasons label={text.reasons(stackName(step))} reasons={step.reasons} />
          </li>
        ))}
      </ol>
      {run.failures.length > 0 && (
        <ul className="progress__steps" aria-label={text.otherFailures}>
          {run.failures.map((failure) => (
            <li key={failure.name} data-state="failed">
              <span className="progress__number" aria-hidden="true" />
              <span className="progress__name">{failure.name}</span>
              <span className="progress__state">
                <StateBadge state="failed" />
                {failure.url && (
                  <a href={failure.url} target="_blank" rel="noreferrer">
                    {text.log}
                    <ArrowUpRight size={13} aria-hidden="true" />
                  </a>
                )}
              </span>
              <Reasons label={text.reasons(failure.name)} reasons={failure.reasons} />
            </li>
          ))}
        </ul>
      )}
      {run.state === "failed" && run.recovered && (
        <Callout title={text.recovered(text.actions[run.recovered.action])}>
          <p>{text.recoveredBody}</p>
          <p>
            <time dateTime={run.recovered.started}>{timeName(run.recovered.started)}</time>
            {run.recovered.url && (
              <>
                {text.dot}
                <a href={run.recovered.url} target="_blank" rel="noreferrer">
                  {text.onGitHub}
                  <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              </>
            )}
          </p>
        </Callout>
      )}
      {run.state === "failed" && !run.recovered && (
        <Callout tone="danger" title={text.failed(action)}>
          <p>{text.failedLead}</p>
          <ol>
            <li>{text.failedRetry(action)}</li>
            <li>{text.failedSettings}</li>
            <li>
              {text.failedReport(
                <a
                  href={`https://github.com/${TEMPLATE}/issues/new/choose`}
                  target="_blank"
                  rel="noreferrer"
                >
                  {text.issueLink}
                </a>,
              )}
            </li>
          </ol>
          <p>{text.failedCost}</p>
          <p>{text.failedDocs(<Link to="/docs/OPS-002">{text.stepsLink}</Link>)}</p>
        </Callout>
      )}
      {run.state === "cancelled" && (
        <Callout tone="warn" title={text.cancelled(action)}>
          <p>{text.cancelledBody}</p>
        </Callout>
      )}
    </section>
  );
}

/** 失敗した理由。パイプラインが書いたとおりに出す（改行も残す）。 */
/** いちばん新しい「変更の反映」か「毎日の実行」が、失敗している。どこで、なぜ、次に何をするか。 */
function Broken({ run }: { run: BrokenRun }) {
  const text = useText(TEXT);
  const stacks: Record<string, string> = useText(STACK_NAMES);
  const failed = [
    ...run.steps
      .filter((step) => step.state === "failed")
      .map((step) => ({
        name: (isKnownStack(step.name) && stacks[step.name]) || step.name,
        url: step.url,
        reasons: step.reasons,
      })),
    ...run.failures,
  ];
  return (
    <Callout tone="danger" title={text.broken(text.actions[run.action])}>
      <p>
        <time dateTime={run.started}>{timeName(run.started)}</time>
        {run.url && (
          <>
            {text.dot}
            <a href={run.url} target="_blank" rel="noreferrer">
              {text.onGitHub}
              <ArrowUpRight size={13} aria-hidden="true" />
            </a>
          </>
        )}
      </p>
      {failed.length > 0 && (
        <ul className="progress__steps" aria-label={text.brokenWhere}>
          {failed.map((item) => (
            <li key={item.name} data-state="failed">
              <span className="progress__number" aria-hidden="true" />
              <span className="progress__name">{item.name}</span>
              <span className="progress__state">
                <StateBadge state="failed" />
                {item.url && (
                  <a href={item.url} target="_blank" rel="noreferrer">
                    {text.log}
                    <ArrowUpRight size={13} aria-hidden="true" />
                  </a>
                )}
              </span>
              <Reasons label={text.reasons(item.name)} reasons={item.reasons} />
            </li>
          ))}
        </ul>
      )}
      <p>{text.brokenLead}</p>
      <ol>
        <li>{text.brokenRetry}</li>
        <li>{text.failedSettings}</li>
        <li>
          {text.failedReport(
            <a
              href={`https://github.com/${TEMPLATE}/issues/new/choose`}
              target="_blank"
              rel="noreferrer"
            >
              {text.issueLink}
            </a>,
          )}
        </li>
      </ol>
    </Callout>
  );
}

function Reasons({ label, reasons }: { label: string; reasons: CheckReason[] }) {
  if (reasons.length === 0) return null;
  return (
    <ul className="progress__reasons" aria-label={label}>
      {reasons.map((reason) => (
        <li className="progress__reason" key={`${reason.title}\n${reason.message}`}>
          {reason.title && <strong>{reason.title}</strong>}
          <span>{reason.message}</span>
        </li>
      ))}
    </ul>
  );
}

function History({ runs }: { runs: Run[] }) {
  const text = useText(TEXT);
  if (runs.length === 0) return null;
  return (
    <section aria-labelledby="history-title">
      <h3 className="progress__title" id="history-title">
        {text.history}
      </h3>
      <p className="progress__meta">{text.historyNote}</p>
      <table className="plain stack">
        <thead>
          <tr>
            <th scope="col">{text.when}</th>
            <th scope="col">{text.what}</th>
            <th scope="col">{text.who}</th>
            <th scope="col">{text.result}</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id || run.started}>
              <th scope="row">
                <time dateTime={run.started}>{timeName(run.started)}</time>
              </th>
              <td data-label={text.what}>
                {run.url ? (
                  <a href={run.url} target="_blank" rel="noreferrer">
                    {text.actions[run.action]}
                  </a>
                ) : (
                  text.actions[run.action]
                )}
              </td>
              <td data-label={text.who}>{startedBy(run, text)}</td>
              <td data-label={text.result}>
                <StateBadge state={run.state} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

// --- 確かめてから、起動する ------------------------------------------------

type DialogProps = { onClose: () => void; onStarted: () => void };

/** パイプラインを起動する。起動できたら、呼んだ側が窓を閉じる。 */
async function start(path: string, body: Record<string, string | boolean>, onStarted: () => void) {
  await post<Run>(path, body);
  onStarted();
}

function DeployDialog({ deployed, onClose, onStarted }: DialogProps & { deployed: boolean }) {
  const text = useText(TEXT);
  return (
    <Confirm
      title={text.deployTitle}
      submit={text.deployStart}
      busyLabel={text.starting}
      onSubmit={() => start("/api/platform/deploy", {}, onStarted)}
      onClose={onClose}
    >
      <p>{text.deployBody}</p>
      {deployed && <p>{text.deployAgain}</p>}
      <p>{text.deployCanary}</p>
      <Lock />
    </Confirm>
  );
}

/** デプロイで、ログの書き出し先をロックする構成なら、押す前に知らせる。ロックは、だれにも取り消せない。 */
function Lock() {
  const text = useText(TEXT);
  const check = useDeployCheck();
  if (check.isPending) {
    return <p className="muted">{text.lockChecking}</p>;
  }
  if (!check.data?.readable) {
    return <Callout tone="warn" title={text.lockUnreadable} />;
  }
  const days = check.data.lock_days;
  if (days === null) {
    return null;
  }
  return (
    <Callout tone="danger" title={text.lockTitle(days)}>
      <p>{text.lockBody(days)}</p>
      <p>{text.lockAvoid(<Link to="/requests/new/toggles">{text.lockLink}</Link>)}</p>
    </Callout>
  );
}

/** 払い出しのネットワークのリソースグループに、利用者が置いたもの。基盤を消すと、一緒に消える。 */
function Placed() {
  const text = useText(TEXT);
  const check = useDestroyCheck();
  if (check.isPending) {
    return <p className="muted">{text.placedChecking}</p>;
  }
  const found: DestroyCheck = check.data ?? { readable: false, placed: [] };
  if (!found.readable) {
    return <Callout tone="warn" title={text.placedUnreadable} />;
  }
  if (found.placed.length === 0) {
    return <p>{text.placedNone}</p>;
  }
  return (
    <Callout tone="danger" title={text.placedTitle(found.placed.length)}>
      <p>{text.placedBody}</p>
      <ul className="placed" aria-label={text.placedLabel}>
        {found.placed.map((item) => (
          <li key={item.id}>
            <span className="mono">{item.name}</span>
            <span className="placed__where">
              {item.type} · {item.landing_zone} · {item.resource_group}
            </span>
          </li>
        ))}
      </ul>
    </Callout>
  );
}

function DestroyDialog({ rootId, onClose, onStarted }: DialogProps & { rootId: string }) {
  const text = useText(TEXT);
  const [typed, setTyped] = useState("");
  const [everything, setEverything] = useState(false);
  return (
    <Confirm
      title={text.destroyTitle}
      submit={text.destroyStart}
      busyLabel={text.starting}
      danger
      ready={typed === rootId}
      onSubmit={() => start("/api/platform/destroy", { confirm: typed, everything }, onStarted)}
      onClose={onClose}
    >
      <p>{text.destroyBody}</p>
      <p>{text.destroyKeeps}</p>
      <Placed />
      <p>{text.destroyList(<Link to="/docs/OPS-002">{text.stepsLink}</Link>)}</p>
      <div className="dialog__field">
        <label className="form__check">
          <input
            type="checkbox"
            checked={everything}
            aria-describedby="everything-help"
            onChange={(event) => setEverything(event.target.checked)}
          />
          {text.everything}
        </label>
        <p className="muted" id="everything-help">
          {text.everythingBody}
        </p>
        <p className="muted">
          {text.destroyPortal(<Link to="/docs/OPS-001">{text.setupLink}</Link>)}
        </p>
      </div>
      <label className="dialog__field">
        {text.destroyConfirm(<span className="mono">{rootId}</span>)}
        <span className="field">
          <input
            type="text"
            value={typed}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            onChange={(event) => setTyped(event.target.value.trim())}
          />
        </span>
      </label>
    </Confirm>
  );
}
