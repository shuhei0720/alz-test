// 管理の画面の、Entra ID のログ（FR-MGT-04）。運用ログのワークスペースに届いているかを見せる。
// 送る設定は、基盤のデプロイが作る（stacks/management/entra-logs.tf）。

import type { ReactNode } from "react";
import { Link } from "react-router";
import { useEntraLogs } from "../api";
import { Callout } from "../components/Callout";
import { ErrorState, Loading } from "../components/States";
import { count, timeName } from "../format";
import { defineText, useText } from "../i18n";

const TEXT = defineText(
  {
    title: "Entra ID のログ",
    note: "監査ログとサインインログを、運用ログのワークスペースに 365 日保管します",
    notDeployed: "基盤がデプロイされると、ログが届いているかを、ここで確かめられます。",
    missing: "Entra ID のログが届いていません",
    arriving: "送る設定は、デプロイが作ります。届き始めるまで、15 分ほどかかります。",
    steps: (link: ReactNode) => (
      <>それより長く届かないときは、{link}の「Entra ID のログ」を見てください。</>
    ),
    stepsLink: "基盤のデプロイと削除の手順",
    table: "Entra ID のログの届き方",
    kind: "種類",
    recent: (days: number) => `直近 ${days} 日`,
    last: "最後に届いた",
    rows: (rows: number) => `${count(rows)} 件`,
    never: "なし",
    apps: "アプリのサインインは、シークレットか証明書でサインインするアプリがなければ、ありません。この基盤の ID は、どれもマネージド ID です。",
  },
  {
    title: "Entra ID logs",
    note: "Audit logs and sign-in logs are kept for 365 days in the operations log workspace",
    notDeployed: "Once the platform is deployed, you can check here whether the logs arrive.",
    missing: "Entra ID logs are not arriving",
    arriving:
      "The deployment creates the setting that sends them. They start arriving after about 15 minutes.",
    steps: (link: ReactNode) => <>If they take longer, see "Entra ID logs" in {link}.</>,
    stepsLink: "Deploying and destroying the landing zone",
    table: "Arrival of Entra ID logs",
    kind: "Type",
    recent: (days: number) => (days === 1 ? "Last day" : `Last ${days} days`),
    last: "Last arrived",
    rows: (rows: number) => `${count(rows)} ${rows === 1 ? "record" : "records"}`,
    never: "Never",
    apps: "App sign-ins appear only if there are apps that sign in with a secret or certificate. Every identity of this platform is a managed identity.",
  },
);

export function EntraLogsSection({ deployed }: { deployed: boolean }) {
  const text = useText(TEXT);
  return (
    <section className="entry" aria-labelledby="entra-logs-title">
      <h2 className="entry__title" id="entra-logs-title">
        {text.title}
      </h2>
      <p className="entry__note">{text.note}</p>
      <div className="entry__body">{deployed ? <EntraLogs /> : <p>{text.notDeployed}</p>}</div>
    </section>
  );
}

function EntraLogs() {
  const text = useText(TEXT);
  const logs = useEntraLogs();
  if (logs.isPending) return <Loading rows={2} />;
  if (logs.isLoadingError) return <ErrorState error={logs.error} onRetry={() => logs.refetch()} />;
  const { days, logs: items } = logs.data;
  return (
    <>
      {items.every((item) => item.rows === 0) && (
        <Callout tone="warn" title={text.missing}>
          <p>{text.arriving}</p>
          <p>{text.steps(<Link to="/docs/OPS-002">{text.stepsLink}</Link>)}</p>
        </Callout>
      )}
      <table className="plain" aria-label={text.table}>
        <thead>
          <tr>
            <th scope="col">{text.kind}</th>
            <th scope="col" className="num">
              {text.recent(days)}
            </th>
            <th scope="col">{text.last}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.category}>
              <td>
                {item.title}
                <br />
                <code>{item.table}</code>
              </td>
              <td className="num">{text.rows(item.rows)}</td>
              <td>{item.last ? timeName(item.last) : text.never}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="entry__note">{text.apps}</p>
    </>
  );
}
