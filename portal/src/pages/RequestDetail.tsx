// 申請 1 件。進み具合、変わるところ、理由、検査。
// 基盤管理者は、ここで承認するか、差し戻す。申請した人は、決まる前なら、取り下げられる。
// アカウントの作成は、承認のあと、申請した人がここで受け取る（はじめのパスワードを 1 回だけ出す）。
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError, post, type Received, type RequestItem, type Session, useRequest } from "../api";
import { Callout } from "../components/Callout";
import { Empty, ErrorState, Loading, Stale } from "../components/States";
import { defineText, useText } from "../i18n";
import { Password } from "./RequestAccount";
import { Actions } from "./RequestActions";
import { Changes, Checks, Purchase, Question } from "./RequestContent";
import { DatabricksSetup, Guide, Preparation, Track } from "./RequestGuide";
import { nameOf, RequestBadge, when } from "./Requests";

const TEXT = defineText(
  {
    loading: "申請を読み込んでいます",
    notFound: "申請が見つかりません",
    notFoundNote: "番号が違うか、あなたの申請ではありません。",
    toList: "申請の一覧へ",
    requests: "申請",
    state: "状態",
    id: "番号",
    asker: "聞いた人",
    requester: "申請した人",
    you: "（あなた）",
    separator: " ・ ",
    target: "対象",
    joinTeam: "入るチーム",
    platformSettings: "基盤の設定",
    reason: "申請の理由",
    lockTitle: (days: number) =>
      `この構成は、ログの書き出し先を、${days} 日のあいだ、消せなくします`,
    lockBody: (days: number) =>
      `監査のログを残すために、適用のときに、書き出し先のストレージをロックします。ロックは取り消せません。構成を元に戻しても、基盤を全部削除しても、書き出し先だけは、最後のログから ${days} 日が過ぎるまで残ります。試すだけなら、この申請を取り下げて、「不変ストレージへのログ書き出し」を無効にして出し直してください。`,
  },
  {
    loading: "Loading the request",
    notFound: "Request not found",
    notFoundNote: "The ID is wrong, or the request is not yours.",
    toList: "Back to requests",
    requests: "Requests",
    state: "State",
    id: "ID",
    asker: "Asked by",
    requester: "Requested by",
    you: " (you)",
    separator: " · ",
    target: "Target",
    joinTeam: "Team to join",
    platformSettings: "Platform settings",
    reason: "Reason for the request",
    lockTitle: (days: number) =>
      `This configuration makes the log archive impossible to delete for ${days} days`,
    lockBody: (days: number) =>
      `To keep the audit logs, applying it locks the storage they are exported to. A lock cannot be undone. Even if you go back to the previous configuration or destroy the whole platform, the archive stays until ${days} days after the last log. If you are only trying it out, withdraw this request and submit it again with “Log export to immutable storage” disabled.`,
  },
);

export function RequestDetail({ session }: { session: Session }) {
  const text = useText(TEXT);
  const { id } = useParams();
  const request = useRequest(id);
  const client = useQueryClient();
  // 受け取ったアカウント。この画面にいる間だけ持つ（読み込み直すと、消える）。
  // どの申請のものかも持つ。画面の中のリンクで、ほかの申請に移っても、そちらには出さない。
  const [kept, setKept] = useState<{ id: string; upn: string; password: string } | null>(null);
  const received = kept && kept.id === id ? kept : null;

  // 適用が終わったら、サブスクリプションを読み直す（権限や、新しい払い出しが、変わっている）。
  const state = request.data?.state;
  const before = useRef(state);
  useEffect(() => {
    if (before.current && before.current !== state) {
      client.invalidateQueries({ queryKey: ["requests"], exact: true });
      if (state === "done") client.invalidateQueries({ queryKey: ["subscriptions"] });
    }
    before.current = state;
  }, [state, client]);

  if (request.isPending) return <Loading label={text.loading} />;
  if (request.isLoadingError) {
    if (request.error instanceof ApiError && request.error.status === 404) {
      return (
        <Empty title={text.notFound}>
          <p>{text.notFoundNote}</p>
          <p>
            <Link className="button" to="/requests">
              {text.toList}
            </Link>
          </p>
        </Empty>
      );
    }
    return <ErrorState error={request.error} onRetry={() => request.refetch()} />;
  }

  const item = request.data;
  const account = item.kind === "account";
  const changed = (next: RequestItem) => {
    client.setQueryData(["requests", next.id], next);
    client.invalidateQueries({ queryKey: ["requests"], exact: true });
  };
  const receive = async () => {
    // パスワードは、問い合わせの結果（キャッシュ）には入れない。
    const { upn, password, ...next } = await post<Received>(`/api/requests/${item.id}/account`, {});
    setKept({ id: item.id, upn, password });
    changed(next);
  };
  return (
    <>
      <p className="crumbs">
        <Link to="/requests">{text.requests}</Link> › <span className="mono">{item.id}</span>
      </p>
      <Stale query={request} />
      <article className="entry">
        <h1 className="entry__title">{nameOf(item)}</h1>
        <div className="entry__body">
          <dl className="kv">
            <dt>{text.state}</dt>
            <dd>
              <RequestBadge state={item.state} />
            </dd>
            <dt>{text.id}</dt>
            <dd className="mono">{item.id}</dd>
            <dt>{item.kind === "inquiry" ? text.asker : text.requester}</dt>
            <dd>
              {item.who}
              {item.mine && text.you}
              {text.separator}
              {when(item.at)}
            </dd>
            {item.landing_zone && (
              <>
                <dt>{text.target}</dt>
                <dd>
                  {item.display_name} <span className="mono">{item.landing_zone}</span>
                </dd>
              </>
            )}
            {item.team && (
              <>
                <dt>{account ? text.joinTeam : text.target}</dt>
                <dd>
                  <Link to={`/teams/${item.team}`}>
                    {account ? item.team : item.display_name || item.team}
                  </Link>{" "}
                  {!account && <span className="mono">{item.team}</span>}
                </dd>
              </>
            )}
            {item.platform && (
              <>
                <dt>{text.target}</dt>
                <dd>{text.platformSettings}</dd>
              </>
            )}
          </dl>
          {item.kind !== "inquiry" && <Track item={item} />}
          {received ? (
            <Password upn={received.upn} password={received.password} />
          ) : (
            <Guide
              item={item}
              admin={session.user.admin}
              repository={session.platform.repository}
              deployed={session.platform.deployed}
              onReceive={receive}
              onChanged={changed}
            />
          )}
          {item.prepare && <Preparation kind={item.kind} commands={item.prepare} />}
          {item.first_databricks && <DatabricksSetup item={item} />}
          {item.locks !== null && (item.state === "checking" || item.state === "waiting") && (
            <Callout tone="danger" title={text.lockTitle(item.locks)}>
              <p>{text.lockBody(item.locks)}</p>
            </Callout>
          )}
          <Actions item={item} admin={session.user.admin} onChanged={changed} />
        </div>
      </article>

      {item.kind === "inquiry" ? (
        <Question item={item} admin={session.user.admin} onChanged={changed} />
      ) : (
        <>
          <Changes item={item} />
          {item.kind === "purchase" && <Purchase item={item} />}
          <section className="entry" aria-labelledby="reason-title">
            <h2 className="entry__title" id="reason-title">
              {text.reason}
            </h2>
            <div className="entry__body">
              <p className="quote">{item.reason}</p>
            </div>
          </section>
          <Checks item={item} />
        </>
      )}
    </>
  );
}

// --- 進み具合 --------------------------------------------------------------
