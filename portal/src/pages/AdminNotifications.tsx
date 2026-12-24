// 管理の画面の、定期通知（FR-PRT-17）。設定を確かめ、いますぐ実行し、試しのメールを送る。
// 設定を変えるのは、「基盤の設定」の申請（ほかの設定と同じ）。

import { useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleDashed, type LucideIcon, Mail, Play, X } from "lucide-react";
import { type FormEvent, type ReactNode, useState } from "react";
import { Link } from "react-router";
import { ApiError, type NotifyRun, notifyWaiting, post, useNotifications } from "../api";
import { Badge } from "../components/Badge";
import { Confirm } from "../components/Confirm";
import { ErrorState, Loading } from "../components/States";
import { timeName } from "../format";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    frequencies: {
      weekly: "毎週月曜の朝 8 時すぎ",
      daily: "毎日の朝 8 時すぎ",
    },
    states: {
      running: "実行中",
      done: "完了",
      failed: "失敗",
      stopped: "途中で止まった",
    },
    title: "定期通知",
    note: "リスクの高い項目を、サブスクリプションごとにまとめて、ホームの「お知らせ」に出します",
    loading: "定期通知の設定を読み込んでいます",
    frequency: "頻度",
    inJapan: (frequency: string) => `${frequency}（日本時間）`,
    what: "知らせるもの",
    recommendations: "Defender for Cloud の重大度「高」の推奨事項",
    policies: (list: ReactNode) => <>と、重要と定めたポリシーの非準拠（{list}）</>,
    separator: "、",
    to: "宛先",
    recipients:
      "払い出したサブスクリプションは所有者、基盤用のサブスクリプションはセキュリティの連絡先",
    mail: "メール",
    noMail: "送らない（お知らせだけ）",
    sender: (sender: string) => `送る（差出人 ${sender}）`,
    noSender: "送る設定です。送信の窓口は、次のポータルのデプロイで作られます",
    runNow: "いますぐ実行する",
    change: "設定を変える",
    notDeployed: "基盤がデプロイされると、実行できます。",
    started:
      "始めました。動き出すまで 1 分ほど、終わるまで数分かかります。結果は、下の「実行の記録」に出ます。",
    notStarted:
      "実行が、始まりませんでした。少し待って、もう一度試してください。続くときは、Azure ポータルで、定期通知のジョブを確かめてください。",
    confirm: "定期通知を、いますぐ実行しますか",
    run: "実行する",
    starting: "始めています",
    confirmBody:
      "リスクの高い項目を集め直して、お知らせを書き直します。いつもの時刻の実行は、そのまま残ります。",
    confirmMail: "項目のある宛先には、メールも届きます。",
    sent: "送りました。届くまで数分かかることがあります。迷惑メールのフォルダーも確かめてください。",
    notSent: "送れませんでした。",
    testMail: "試しのメール",
    testMailNote:
      "メールが届くかを確かめます。送れるのは、定期通知と合わせて 1 時間に 10 通までです",
    sending: "送っています",
    send: "送る",
    never: "まだ実行していません。",
    runs: "実行の記録",
    runsNote: "最近の 10 回",
    when: "いつ",
    trigger: "きっかけ",
    result: "結果",
    told: "知らせた内容",
    manual: (who: string) => `手動（${who}）`,
    schedule: "定期",
    noPlatform: "基盤がないので、確かめていません",
    notified: (subscriptions: number, notified: number, items: number) =>
      `${subscriptions} 個のうち ${notified} 個に、合わせて ${items} 件`,
    mails: (sent: number) => `メール ${sent} 通`,
    failed: (failed: string) => `送れなかった宛先: ${failed}`,
    failedRun: (error: string) =>
      `途中で失敗しました${error ? `（${error}）` : ""}。「いますぐ実行する」で、もう一度試せます。続くときは、ひな形のリポジトリの Issue に、かっこの中の名前を知らせてください`,
    stoppedRun: "終わらないまま、時間が過ぎました。「いますぐ実行する」で、もう一度試せます",
    join: "。",
  },
  {
    frequencies: {
      weekly: "Every Monday, shortly after 8 a.m.",
      daily: "Every day, shortly after 8 a.m.",
    },
    states: {
      running: "Running",
      done: "Done",
      failed: "Failed",
      stopped: "Stopped partway",
    },
    title: "Scheduled notifications",
    note: "High-risk items are collected per subscription and shown in the notices on the home page",
    loading: "Loading the settings of scheduled notifications",
    frequency: "Frequency",
    inJapan: (frequency: string) => `${frequency} (Japan time)`,
    what: "What is notified",
    recommendations: "Defender for Cloud recommendations with high severity",
    policies: (list: ReactNode) => (
      <>, and non-compliance with the policies marked as important ({list})</>
    ),
    separator: ", ",
    to: "Recipients",
    recipients: "Owners for vended subscriptions, security contacts for platform subscriptions",
    mail: "Email",
    noMail: "Not sent (notices only)",
    sender: (sender: string) => `Sent (from ${sender})`,
    noSender: "Set to send. The sending service is created at the next portal deployment",
    runNow: "Run now",
    change: "Change settings",
    notDeployed: "Can be run once the platform is deployed.",
    started:
      "Started. It takes about 1 minute to start and a few minutes to finish. The result appears in the run history below.",
    notStarted:
      "The run did not start. Wait a moment and try again. If it keeps happening, check the scheduled notification job in the Azure portal.",
    confirm: "Run scheduled notifications now?",
    run: "Run",
    starting: "Starting",
    confirmBody:
      "Collects the high-risk items again and rewrites the notices. The run at the usual time stays as it is.",
    confirmMail: "Recipients with items also get an email.",
    sent: "Sent. It can take a few minutes to arrive. Check the junk mail folder too.",
    notSent: "Could not send.",
    testMail: "Test email",
    testMailNote:
      "Checks that emails arrive. Up to 10 emails can be sent per hour, together with scheduled notifications",
    sending: "Sending",
    send: "Send",
    never: "Not run yet.",
    runs: "Run history",
    runsNote: "The last 10 runs",
    when: "When",
    trigger: "Trigger",
    result: "Result",
    told: "What was notified",
    manual: (who: string) => `Manual (${who})`,
    schedule: "Scheduled",
    noPlatform: "Not checked, because there is no platform",
    notified: (subscriptions: number, notified: number, items: number) =>
      `${items} ${items === 1 ? "item" : "items"} to ${notified} of ${subscriptions} ${subscriptions === 1 ? "subscription" : "subscriptions"}`,
    mails: (sent: number) => `${sent} ${sent === 1 ? "email" : "emails"}`,
    failed: (failed: string) => `Could not send to: ${failed}`,
    failedRun: (error: string) =>
      `It failed part-way${error ? ` (${error})` : ""}. You can try again with "Run now". If it keeps failing, report the name in brackets in an issue on the template repository`,
    stoppedRun: 'It did not finish in time. You can try again with "Run now"',
    join: ". ",
  },
);

type Words = (typeof TEXT)["ja"];

const STATES: Record<
  NotifyRun["state"],
  { tone: "ok" | "info" | "danger" | "warn"; icon: LucideIcon }
> = {
  running: { tone: "info", icon: CircleDashed },
  done: { tone: "ok", icon: Check },
  failed: { tone: "danger", icon: X },
  stopped: { tone: "warn", icon: Ban },
};

export function NotificationsSection({ deployed }: { deployed: boolean }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="notifications-title">
      <h2 className="entry__title" id="notifications-title">
        {text.title}
      </h2>
      <p className="entry__note">{text.note}</p>
      <div className="entry__body">
        <Notifications deployed={deployed} />
      </div>
    </section>
  );
}

function Notifications({ deployed }: { deployed: boolean }) {
  const text = useText(TEXT);
  // 画面から始めた時刻。ジョブが動き出すまで 1 分ほどかかるので、時計のずれも見込んで、少し前にする。
  const [since, setSince] = useState<string | null>(null);
  const settings = useNotifications(since);
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);

  if (settings.isPending) return <Loading label={text.loading} rows={2} />;
  if (settings.isLoadingError) {
    return <ErrorState error={settings.error} onRetry={() => settings.refetch()} />;
  }
  const { frequency, policies, email, sender, runs } = settings.data;
  const running = runs.some((run) => run.state === "running");
  // 頼んだ実行が、まだ記録に出ていない。上限を過ぎたら、待つのをやめる。
  const waiting = notifyWaiting(since, runs);

  const run = async () => {
    await post("/api/platform/notifications/run", {});
    setAsking(false);
    setSince(new Date(Date.now() - 60_000).toISOString().slice(0, 19));
    client.invalidateQueries({ queryKey: ["notifications"] });
    client.invalidateQueries({ queryKey: ["notices"] });
  };

  return (
    <>
      <dl className="kv">
        <dt>{text.frequency}</dt>
        <dd>{text.inJapan(text.frequencies[frequency])}</dd>
        <dt>{text.what}</dt>
        <dd>
          {text.recommendations}
          {policies.length > 0 &&
            text.policies(
              policies.map((policy, index) => (
                <span key={policy}>
                  {index > 0 && text.separator}
                  <span className="mono">{policy}</span>
                </span>
              )),
            )}
        </dd>
        <dt>{text.to}</dt>
        <dd>{text.recipients}</dd>
        <dt>{text.mail}</dt>
        <dd>{!email ? text.noMail : sender ? text.sender(sender) : text.noSender}</dd>
      </dl>
      <p className="steps__actions">
        <button
          type="button"
          className="button"
          disabled={!deployed || running}
          onClick={() => setAsking(true)}
        >
          <Play size={15} aria-hidden="true" />
          {text.runNow}
        </button>
        <Link className="button button--ghost" to="/requests/new/settings">
          {text.change}
        </Link>
      </p>
      {!deployed && <p>{text.notDeployed}</p>}
      {since && (running || waiting) && <p role="status">{text.started}</p>}
      {since && !running && !waiting && !runs.some((run) => run.at >= since) && (
        <p role="alert">{text.notStarted}</p>
      )}
      {asking && (
        <Confirm
          title={text.confirm}
          submit={text.run}
          busyLabel={text.starting}
          onSubmit={run}
          onClose={() => setAsking(false)}
        >
          <p>{text.confirmBody}</p>
          {email && sender && <p>{text.confirmMail}</p>}
        </Confirm>
      )}
      {email && sender && <TestMail />}
      <Runs runs={runs} />
    </>
  );
}

/** 試しのメール。届くかどうかを、基盤管理者が自分で確かめる。 */
function TestMail() {
  const text = useText(TEXT);
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const send = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setResult(null);
    try {
      await post("/api/platform/notifications/test-mail", { to });
      setResult({
        ok: true,
        text: text.sent,
      });
    } catch (failure) {
      setResult({
        ok: false,
        text: failure instanceof ApiError ? failure.message : text.notSent,
      });
    }
    setBusy(false);
  };

  return (
    <form className="test-mail" onSubmit={send} aria-labelledby="test-mail-title">
      <h3 className="progress__title" id="test-mail-title">
        {text.testMail}
      </h3>
      <p className="progress__meta">{text.testMailNote}</p>
      <label className="test-mail__field">
        {text.to}
        <span className="field">
          <input
            type="email"
            inputMode="email"
            autoComplete="email"
            required
            value={to}
            onChange={(event) => setTo(event.target.value.trim())}
          />
        </span>
      </label>
      <button type="submit" className="button button--ghost" disabled={busy || to === ""}>
        <Mail size={15} aria-hidden="true" />
        {busy ? text.sending : text.send}
      </button>
      {result && (
        <p role={result.ok ? "status" : "alert"} className={result.ok ? "" : "dialog__error"}>
          {result.text}
        </p>
      )}
    </form>
  );
}

function Runs({ runs }: { runs: NotifyRun[] }) {
  const text = useText(TEXT);
  if (runs.length === 0) return <p>{text.never}</p>;
  return (
    <section aria-labelledby="notify-runs-title">
      <h3 className="progress__title" id="notify-runs-title">
        {text.runs}
      </h3>
      <p className="progress__meta">{text.runsNote}</p>
      <table className="plain stack">
        <thead>
          <tr>
            <th scope="col">{text.when}</th>
            <th scope="col">{text.trigger}</th>
            <th scope="col">{text.result}</th>
            <th scope="col">{text.told}</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const { tone, icon } = STATES[run.state];
            return (
              <tr key={run.at + run.trigger}>
                <th scope="row">
                  <time dateTime={run.at}>{timeName(run.at)}</time>
                </th>
                <td data-label={text.trigger}>
                  {run.trigger === "manual" ? text.manual(run.who) : text.schedule}
                </td>
                <td data-label={text.result}>
                  <Badge tone={tone} icon={icon}>
                    {text.states[run.state]}
                  </Badge>
                </td>
                <td data-label={text.told}>{summary(run, text)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function summary(run: NotifyRun, text: Words) {
  if (run.state === "failed") return text.failedRun(run.error);
  if (run.state === "stopped") return text.stoppedRun;
  if (run.state !== "done" || run.subscriptions === null) return "";
  if (run.subscriptions === 0) return text.noPlatform;
  const parts = [text.notified(run.subscriptions, run.notified ?? 0, run.items ?? 0)];
  if (run.mail) parts.push(text.mails(run.sent ?? 0));
  if (run.failed) parts.push(text.failed(run.failed));
  return parts.join(text.join);
}
