// 申請 1 件。進み具合、変わるところ、理由、検査。
// 基盤管理者は、ここで承認するか、差し戻す。申請した人は、決まる前なら、取り下げられる。
// アカウントの作成は、承認のあと、申請した人がここで受け取る（はじめのパスワードを 1 回だけ出す）。
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight,
  Check,
  CircleDashed,
  Copy,
  KeyRound,
  RotateCw,
  Undo2,
  X,
} from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import {
  ApiError,
  type Check as CheckRun,
  post,
  type Received,
  type RequestItem,
  type RequestState,
  type Session,
  useRequest,
} from "../api";
import { Badge } from "../components/Badge";
import { Callout } from "../components/Callout";
import { Confirm } from "../components/Confirm";
import { Empty, ErrorState, Loading, Stale } from "../components/States";
import { defineText, useText } from "../i18n";
import { TEMPLATE } from "../template";
import { EstimateTable } from "./RequestPurchase";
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
    steps: {
      pull: ["提出", "検査", "承認", "適用", "完了"],
      account: ["提出", "承認", "受け取り", "完了"],
    },
    progress: "申請の進み具合",
    stepDone: "（済み）",
    stepCurrent: "（いま）",
    stepFailed: "（失敗）",
    viewOnGitHub: "GitHub で見る",
    heldTitle: "GitHub で、承認を待っています",
    heldAdmin:
      "リポジトリの環境（Environments）に承認者を設定してあるので、適用の前で止まっています。「GitHub で見る」を開き、「Review deployments」で承認すると、進みます。",
    heldUser:
      "適用の前に、GitHub での承認が要る設定になっています。基盤管理者が承認すると、進みます。",
    lateCheckTitle: "検査が、まだ始まっていません",
    lateCheck:
      "15 分たっても、GitHub で検査が始まっていません。GitHub の Actions が止まっているのかもしれません。この申請を取り下げて、出し直してください。",
    lateApplyTitle: "適用が、まだ始まっていません",
    lateApplyUser: "承認から 15 分たっても、適用が始まっていません。基盤管理者に知らせてください。",
    lateApplyAdmin: (link: ReactNode) => (
      <>
        承認から 15 分たっても、GitHub で適用の実行が始まっていません。{link}{" "}
        の画面で「基盤をデプロイする」を押すと、main
        の内容を、まとめて適用します。成功すると、この申請は完了になります。
      </>
    ),
    lateActions: (link: ReactNode) => (
      <>GitHub の Actions が止まっていないかは、{link} で確かめられます。</>
    ),
    actionsLink: "リポジトリの Actions",
    checkingTitle: "検査が動いています",
    checkingNote:
      "15 分ほどで終わります。検査に通ると、基盤管理者の承認を待ちます。この画面は、自動で変わります。",
    checkFailedTitle: "検査に通りませんでした",
    checkFailedAdmin:
      "下の「検査」から、原因を確かめられます。差し戻すと、申請した人が、直して出し直せます。",
    checkFailedUser:
      "このままでは、承認されません。取り下げて、内容を直してから、出し直してください。わからないときは、問い合わせてください。",
    waitingTitle: "承認を待っています",
    waitingAdmin:
      "検査に通りました。変わるところと理由を確かめて、承認するか、差し戻してください。承認すると、すぐに適用が始まります。",
    waitingUser: "検査に通りました。基盤管理者が承認すると、適用が始まります。",
    lockTitle: (days: number) =>
      `この構成は、ログの書き出し先を、${days} 日のあいだ、消せなくします`,
    lockBody: (days: number) =>
      `監査のログを残すために、適用のときに、書き出し先のストレージをロックします。ロックは取り消せません。構成を元に戻しても、基盤を全部削除しても、書き出し先だけは、最後のログから ${days} 日が過ぎるまで残ります。試すだけなら、この申請を取り下げて、「不変ストレージへのログ書き出し」を無効にして出し直してください。`,
    prepareTitle: "承認の前に、サブスクリプションの準備をしてください",
    prepareWhy:
      "この申請は、すでにあるサブスクリプションを使います。承認の前に、そのサブスクリプションの所有者が、下のコマンドを 1 回実行してください。値は、入れてあります。",
    prepareMove: "サブスクリプションを、基盤の最上位の管理グループの下に移す",
    prepareOwner:
      "払い出しの ID を、そのサブスクリプションの所有者にする（払い出しが、中にリソースを作るため）",
    prepareCommand: "準備のコマンド",
    prepareWhere: "実行する場所: ",
    prepareShell: "Azure Cloud Shell",
    prepareWhereEnd: "（Azure ポータルの上の「>_」と同じ）に、貼り付けます。",
    prepareAfter:
      "済んでいないまま「承認する」を押すと、済んでいないものを知らせて、承認を断ります。移した直後は、反映に数分かかります。もう済んでいれば、実行しなくて構いません。",
    fabricTitle: "承認の前に、Microsoft Fabric の設定を 1 回だけしてください",
    fabricWhy:
      "データの一式を、この会社で初めて作ります。基盤がチームの場所（ワークスペース）を作れるように、全体管理者か Fabric 管理者が、1 回だけ許します。次からは要りません。",
    fabricOpen:
      "職場のアカウントで Fabric を開き、サインインする（初めて使う会社では、これで使える状態になります）",
    fabricLink: "Microsoft Fabric を開く",
    fabricAllow: "基盤（サービス プリンシパル）が、ワークスペースを作れるようにする",
    fabricAfter:
      "済んでいないまま承認すると、ワークスペースを作るところで適用が止まります。そのときは、この設定をしてから「失敗したところをやり直す」を押すと、続きから進みます。もう済んでいれば、実行しなくて構いません。",
    databricksSoonTitle: "会社で初めての Databricks です。途中で 1 回だけ、人の設定が要ります",
    databricksSoon:
      "承認すると、10 分ほどで、この画面に手順が出ます（5 分ほどの作業。2 回目からは要りません）。Entra ID のグローバル管理者が、仕事用のアカウントで、すぐ作業できるときに承認してください。1 時間たっても済まなければ、適用はいったん止まりますが、後から続きをやり直せます。",
    databricksTitle: "Databricks の最初の設定を、いましてください（会社で 1 回だけ）",
    databricksWhy:
      "適用は、ここで待っています（最長 1 時間）。会社の Databricks の管理者を決められるのは、人（Entra ID のグローバル管理者）だけです。次の 3 つを上から順に終えると、数分で、自動で先へ進みます。",
    databricksFailed:
      "時間までに済まなかったので、適用は止まりました。次の 3 つを上から順に終えてから、下の「失敗したところをやり直す」を押すと、続きから進みます。",
    databricksOpen: (link: ReactNode) => (
      <>
        {link}
        を開き、グローバル管理者の、仕事用のアカウントでサインインします（個人用の Microsoft
        アカウントでは、2
        の画面に入れません）。会社の名前を聞かれたら、分かる名前を入れて進みます。「Unable to view
        page」（権限がない）と出たら、ここは済んでいます。同じブラウザーで、そのまま 2 へ進みます。
      </>
    ),
    databricksOpenLink: "できたワークスペース",
    databricksAdmin: (link: ReactNode) => (
      <>
        {link}
        を開き、基盤を管理者にします。左の「User management」→「Service
        principals」と進み、下のアプリケーション ID のものを開いて、「Roles」の「Account
        admin」をオンにします（基盤がつなぎに来ると、自動で一覧に載ります。名前にも、この ID
        が出ます）。一覧になければ、「Add service principal」で「Microsoft Entra ID
        managed」を選び、下の 2 つを入れて足してから、開きます。
      </>
    ),
    databricksAdminLink: "Databricks のアカウントの画面",
    databricksApplicationId: "アプリケーション ID",
    databricksName: "名前",
    databricksAllow: (name: string) => (
      <>
        同じ画面で、基盤からの接続を許します。左の「Security」→「Networking」→「Context-based
        ingress &amp; egress control」→「account-policy」と開き、「Public Network Access
        (Ingress)」の「＋ Add Allow Rules」を押します。「Identities」を「Selected
        identities」に変えて {name}（2 で開いたもの。名前の代わりに、アプリケーション ID
        が出ることがあります）を選び、ほかは変えずに「Confirm」、最後にページの下の「Save」を押します。
      </>
    ),
    databricksUnread:
      "設定に使う値を読めませんでした。数分たってから、この画面を開き直してください。",
    prepareCopy: "コマンドをコピー",
    prepareCopied: "コピーしました",
    prepareCopyFailed: "コピーできませんでした。上のコマンドを選んで、コピーしてください。",
    applyingEntra: "Entra ID に適用しています",
    applyingAzure: "Azure に適用しています",
    savingTitle: "設定を変えています",
    savingPlatform:
      "基盤はデプロイされていないので、Azure には何も作りません。パイプラインが、新しい設定で動くかだけを確かめています。10 分ほどかかります。",
    approved: (who: string) => `${who} が承認しました。`,
    applyingPlatform:
      "基盤のパイプラインが、適用しています。変わるところが多いと、30 分ほどかかります。",
    applyingTeam:
      "払い出しのパイプラインが、チームのグループとアプリの登録を作っています。数分かかります。",
    applyingLandingZone:
      "払い出しのパイプラインが、適用しています。数分から十数分、AI の一式を作るときは 1 時間ほどかかります。同じ対象の、先に承認した申請が適用中なら、それが終わるのを待ちます。待っていれば、自動で進みます。",
    applyingNew:
      "払い出しのパイプラインが、サブスクリプションを新しく作り、作ったものの権限が Azure で効くのを待ってから、残りを適用しています。ふつうは 15 分ほど、権限が効くのが遅いと 2 時間ほどかかります。待っていれば、自動で進みます。",
    doneTitle: "適用が終わりました",
    approvedAnd: (who: string) => `${who} が承認し、`,
    donePlatform: "基盤の設定が変わりました。Azure にも適用されています。",
    savedTitle: "設定を変えました（基盤はデプロイされていません）",
    savedPlatform: (link: ReactNode) => (
      <>
        基盤の設定が変わりました。基盤がないので、Azure にはまだ反映していません。{link}
        の画面で「基盤をデプロイする」を押すと、この設定で作られます。
      </>
    ),
    doneTeam: "Entra ID に適用されました。チームの画面で確かめられます。",
    doneLandingZone: "Azure に適用されました。",
    doneNew:
      "サブスクリプションができて、Azure に適用されました。予算とその通知は、作ってから 48 時間たった後の、毎日の実行で付きます（それまでは、Azure が受け付けません）。",
    applyFailedTitle: "適用の途中で、失敗しました",
    applyFailedLead:
      "できているものは、そのまま残っています。一時的な失敗なら、数分待つと、自動のやり直しが始まります（2 回まで）。始まらないときは、次の順に進めてください。",
    applyFailedRetry:
      "「失敗したところをやり直す」を押す。Azure や GitHub の一時的な失敗なら、続きから進んで終わり、この申請は完了になります。",
    applyFailedFix:
      "同じところでまた失敗したら、下の「失敗したところ」に出ている理由を読む（出ていなければ「ログ」を開く）。申請の内容（名前、アドレス、予算など）が原因なら、同じ対象に、内容を直した申請を出して承認する。その適用が終わってから、ここでもう一度やり直すと、この申請も完了になります。",
    applyFailedReport: (link: ReactNode) => (
      <>
        内容では直せないときや、理由が分からないときは、{link}{" "}
        に、失敗した理由の文を貼って知らせる。
      </>
    ),
    applyFailedDocs: (link: ReactNode) => <>くわしい手順は、{link} にあります。</>,
    applyFailedPlatform: (link: ReactNode) => (
      <>
        基盤の設定は、基盤のパイプラインが適用します。{link}{" "}
        の画面で「基盤をデプロイする」を押すと、main
        の内容を、まとめて適用し直します。成功すると、この申請は完了になります。失敗した理由は、このページの「失敗したところ」と、管理の画面に出ています。
      </>
    ),
    adminLink: "管理",
    issueLink: "ひな形のリポジトリの Issue",
    operationsLink: "日々の運用の手順",
    applyFailedUser:
      "基盤管理者が、原因を確かめて、やり直します。申請を出し直す必要は、ありません。",
    retry: "失敗したところをやり直す",
    retryTitle: "失敗したところを、やり直しますか",
    retryBody:
      "払い出しのパイプラインが、失敗したところだけを、main の最新の定義でやり直します。成功しているところは、やり直しません。",
    retrying: "やり直しを頼んでいます",
    rejectedTitle: "差し戻されました",
    requestAgain: { before: "内容を直して、", link: "もう一度、申請", after: "できます。" },
    withdrawnTitle: "取り下げました",
    notSentTitle: "GitHub に出せませんでした",
    notSentNote:
      "申請は、進んでいません。少し待って、同じ内容で、もう一度、申請してください。続くときは、基盤管理者に知らせてください。",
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
    steps: {
      pull: ["Submit", "Check", "Approve", "Apply", "Done"],
      account: ["Submit", "Approve", "Receive", "Done"],
    },
    progress: "Progress of the request",
    stepDone: " (done)",
    stepCurrent: " (current)",
    stepFailed: " (failed)",
    viewOnGitHub: "View on GitHub",
    heldTitle: "Waiting for approval on GitHub",
    heldAdmin:
      "The repository's environment has required reviewers, so the run stops before applying. Open “View on GitHub” and approve with “Review deployments” to continue.",
    heldUser:
      "Applying needs an approval on GitHub first. It continues when a platform administrator approves.",
    lateCheckTitle: "The checks have not started yet",
    lateCheck:
      "The checks have not started on GitHub after 15 minutes. GitHub Actions may be stopped. Withdraw this request and send it again.",
    lateApplyTitle: "Applying has not started yet",
    lateApplyUser:
      "Applying has not started 15 minutes after the approval. Tell a platform administrator.",
    lateApplyAdmin: (link: ReactNode) => (
      <>
        No run has started on GitHub 15 minutes after the approval. Choose “Deploy the platform” on
        the {link} page to apply everything on main. When it succeeds, this request becomes done.
      </>
    ),
    lateActions: (link: ReactNode) => (
      <>You can check whether GitHub Actions is stopped in {link}.</>
    ),
    actionsLink: "the repository's Actions",
    checkingTitle: "The checks are running",
    checkingNote:
      "They finish in about 15 minutes. When the checks pass, the request waits for approval by a platform administrator. This page updates by itself.",
    checkFailedTitle: "The checks did not pass",
    checkFailedAdmin:
      "See the cause under “Checks” below. If you reject the request, the requester can fix it and send it again.",
    checkFailedUser:
      "The request cannot be approved as it is. Withdraw it, fix the content, and send it again. If you are not sure what to do, ask a question.",
    waitingTitle: "Waiting for approval",
    waitingAdmin:
      "The checks passed. Check the changes and the reason, then approve or reject. When you approve, applying starts right away.",
    waitingUser: "The checks passed. Applying starts when a platform administrator approves.",
    lockTitle: (days: number) =>
      `This configuration makes the log archive impossible to delete for ${days} days`,
    lockBody: (days: number) =>
      `To keep the audit logs, applying it locks the storage they are exported to. A lock cannot be undone. Even if you go back to the previous configuration or destroy the whole platform, the archive stays until ${days} days after the last log. If you are only trying it out, withdraw this request and submit it again with “Log export to immutable storage” disabled.`,
    prepareTitle: "Prepare the subscription before you approve",
    prepareWhy:
      "This request uses a subscription that already exists. Before you approve, an owner of that subscription runs the commands below once. The values are already filled in.",
    prepareMove: "Move the subscription under the top-level management group of the platform",
    prepareOwner:
      "Make the vending identity an Owner of the subscription (vending creates resources in it)",
    prepareCommand: "Commands to prepare",
    prepareWhere: "Where to run them: paste them into ",
    prepareShell: "Azure Cloud Shell",
    prepareWhereEnd: " (the same as “>_” at the top of the Azure portal).",
    prepareAfter:
      "If you press “Approve” before this is done, the portal tells you what is missing and refuses. Right after a move, it takes a few minutes to show. If it is already done, you do not need to run them.",
    fabricTitle: "Set up Microsoft Fabric once before you approve",
    fabricWhy:
      "This is the first set of data services in the company. A Global Administrator or a Fabric Administrator allows the platform, only once, to create the places for the teams (workspaces). It is not needed the next time.",
    fabricOpen:
      "Open Fabric and sign in with a work account (in a company that uses it for the first time, this makes it ready to use)",
    fabricLink: "Open Microsoft Fabric",
    fabricAllow: "Allow the platform (a service principal) to create workspaces",
    fabricAfter:
      "If you approve before this is done, applying stops when it creates the workspaces. In that case, do this setup and press “Retry what failed”; it goes on from there. If it is already done, you do not need to run it.",
    databricksSoonTitle:
      "The first Databricks of the company. One setup by a person is needed on the way",
    databricksSoon:
      "About 10 minutes after you approve, this page shows the steps (about 5 minutes of work, not needed the next time). Approve when a Global Administrator of Entra ID can work on it right away with a work account. If it is not done within an hour, applying stops for now, and you can go on from there later.",
    databricksTitle: "Do the first setup of Databricks now (once per company)",
    databricksWhy:
      "Applying is waiting here (up to an hour). Only a person (a Global Administrator of Entra ID) can decide who administers Databricks of the company. When you finish the three steps below in order, it goes on by itself in a few minutes.",
    databricksFailed:
      "It was not done in time, so applying stopped. Finish the three steps below in order, then press “Retry what failed” below; it goes on from there.",
    databricksOpen: (link: ReactNode) => (
      <>
        Open {link} and sign in with the work account of a Global Administrator (a personal
        Microsoft account cannot open the screen in step 2). If you are asked for the name of the
        company, type a name you recognize and go on. If it says “Unable to view page” (no
        permission), this step is already done: go on to step 2 in the same browser.
      </>
    ),
    databricksOpenLink: "the new workspace",
    databricksAdmin: (link: ReactNode) => (
      <>
        Open {link} and make the platform an administrator. On the left, go to “User management” →
        “Service principals”, open the one with the application ID below, and turn on “Account
        admin” under “Roles” (it is listed by itself once the platform has tried to connect; its
        name is also the ID). If it is not in the list, press “Add service principal”, choose
        “Microsoft Entra ID managed”, add it with the two values below, and then open it.
      </>
    ),
    databricksAdminLink: "the Databricks account console",
    databricksApplicationId: "Application ID",
    databricksName: "Name",
    databricksAllow: (name: string) => (
      <>
        In the same screen, allow connections from the platform. On the left, open “Security” →
        “Networking” → “Context-based ingress &amp; egress control” → “account-policy”, and press
        “＋ Add Allow Rules” under “Public Network Access (Ingress)”. Change “Identities” to
        “Selected identities” and choose {name} (the one you opened in step 2; the application ID
        may be shown instead of the name). Leave the rest as it is, press “Confirm”, and finally
        press “Save” at the bottom of the page.
      </>
    ),
    databricksUnread:
      "The values for the setup could not be read. Open this page again in a few minutes.",
    prepareCopy: "Copy the commands",
    prepareCopied: "Copied",
    prepareCopyFailed: "Could not copy. Select the commands above and copy them.",
    applyingEntra: "Applying to Entra ID",
    applyingAzure: "Applying to Azure",
    savingTitle: "Changing the settings",
    savingPlatform:
      "The platform is not deployed, so nothing is created in Azure. The pipeline only checks that the new settings work. It takes about 10 minutes.",
    approved: (who: string) => `${who} approved it. `,
    applyingPlatform:
      "The platform pipeline is applying it. With many changes, it takes about 30 minutes.",
    applyingTeam:
      "The vending pipeline is creating the team's group and app registrations. It takes a few minutes.",
    applyingLandingZone:
      "The vending pipeline is applying it. It takes from a few minutes to about 15 minutes, or about an hour when it creates the AI services. If an earlier request for the same target is still being applied, it waits for that one to finish. It goes on by itself while you wait.",
    applyingNew:
      "The vending pipeline creates the new subscription, waits until its permissions take effect in Azure, and then applies the rest. It usually takes about 15 minutes, or about 2 hours if the permissions take effect slowly. It goes on by itself while you wait.",
    doneTitle: "Applying finished",
    approvedAnd: (who: string) => `${who} approved it, and `,
    donePlatform: "the platform settings were changed. The change is also applied to Azure. ",
    savedTitle: "Settings changed (the platform is not deployed)",
    savedPlatform: (link: ReactNode) => (
      <>
        the platform settings were changed. There is no platform, so nothing is changed in Azure
        yet. Choose “Deploy the platform” on the {link} page to create the platform with these
        settings.{" "}
      </>
    ),
    doneTeam: "it was applied to Entra ID. You can check it on the team page. ",
    doneLandingZone: "it was applied to Azure. ",
    doneNew:
      "the new subscription was created and applied to Azure. The budget and its notifications are added by the daily run once 48 hours have passed since the creation (Azure does not accept them before that). ",
    applyFailedTitle: "Failed while applying",
    applyFailedLead:
      "What was already made stays as it is. If the failure was temporary, an automatic retry starts within a few minutes (up to twice). If it does not start, go on in this order.",
    applyFailedRetry:
      'Press "Retry what failed". If it was a temporary failure of Azure or GitHub, it goes on from where it stopped, and this request becomes done.',
    applyFailedFix:
      'If it fails at the same place again, read the reason under "What failed" below (if there is none, open "Log"). If the content of the request (a name, an address, a budget and so on) is the cause, submit a corrected request for the same target and approve it. After that is applied, retry here once more and this request becomes done too.',
    applyFailedReport: (link: ReactNode) => (
      <>
        If the content cannot fix it, or you cannot tell the reason, report it at {link} with the
        text of the reason.
      </>
    ),
    applyFailedDocs: (link: ReactNode) => <>The detailed steps are in {link}.</>,
    applyFailedPlatform: (link: ReactNode) => (
      <>
        Platform settings are applied by the platform pipeline. Choose “Deploy the platform” on the{" "}
        {link} page to apply everything on main again. When it succeeds, this request becomes done.
        Why it failed is shown under “What failed” on this page and on the Admin page.
      </>
    ),
    adminLink: "Admin",
    issueLink: "an issue on the template repository",
    operationsLink: "daily operations",
    applyFailedUser:
      "A platform administrator will look into the cause and retry. You do not need to send the request again.",
    retry: "Retry what failed",
    retryTitle: "Retry what failed?",
    retryBody:
      "The vending pipeline retries only what failed, with the latest definitions on main. What succeeded is not run again.",
    retrying: "Asking for the retry",
    rejectedTitle: "Rejected",
    requestAgain: { before: "You can fix the content and ", link: "request again", after: "." },
    withdrawnTitle: "Withdrawn",
    notSentTitle: "Could not send to GitHub",
    notSentNote:
      "The request did not go ahead. Wait a moment and make the same request again. If it keeps happening, tell a platform administrator.",
  },
);

const ACCOUNT_TEXT = defineText(
  {
    teamPage: "チームの画面",
    receiveFailed: "受け取れませんでした。",
    waitingTitle: "承認を待っています",
    waitingAdmin: "作る人と理由を確かめて、承認するか、差し戻してください。",
    waitingUser: "基盤管理者が承認すると、この画面で、アカウントを受け取れます。",
    readyOtherTitle: "受け取りを待っています",
    readyOther: (who: string) =>
      `${who} が承認しました。申請した人が、この画面でアカウントを作り、はじめのパスワードを受け取ります。`,
    readyTitle: "アカウントを受け取れます",
    ready: (who: string) =>
      `${who} が承認しました。押すと、アカウントを作り、はじめのパスワードを 1 回だけ出します。あとから出し直すことはできないので、本人に渡せるときに押してください。`,
    creating: "作っています",
    receive: "アカウントを作って、パスワードを受け取る",
    doneTitle: "アカウントを作りました",
    doneNote:
      "パスワードは、受け取ったときに 1 回だけ出しました。忘れたときは、問い合わせてください。",
    joined: { before: "チームに入れました。", after: "で確かめられます。" },
    notJoined: {
      before: "チームには、まだ入っていません。",
      after: "から、メンバーに足してください。",
    },
    failedTitle: "アカウントを作れませんでした",
    passwordTitle: "はじめのパスワード（この画面を離れると、二度と出ません）",
    signInName: "サインインの名前",
    password: "パスワード",
    handOver:
      "本人に、直接か、別々の経路で渡してください（チャットやメールに、サインインの名前と一緒に残さない）。本人は、はじめのサインインで、パスワードを変えます。",
    copied: "コピーしました",
    copy: "パスワードをコピー",
    copyFailed: "コピーできませんでした。上のパスワードを選んで、コピーしてください。",
    leave: "この画面を離れると、パスワードは二度と出ません。離れますか？",
  },
  {
    teamPage: "the team page",
    receiveFailed: "Could not receive the account.",
    waitingTitle: "Waiting for approval",
    waitingAdmin: "Check the person to create and the reason, then approve or reject.",
    waitingUser:
      "When a platform administrator approves, you can receive the account on this page.",
    readyOtherTitle: "Waiting to be received",
    readyOther: (who: string) =>
      `${who} approved it. The requester creates the account on this page and receives the initial password.`,
    readyTitle: "You can receive the account",
    ready: (who: string) =>
      `${who} approved it. Pressing the button creates the account and shows the initial password only once. It cannot be shown again later, so press it when you can hand it over to the person.`,
    creating: "Creating",
    receive: "Create the account and receive the password",
    doneTitle: "The account was created",
    doneNote:
      "The password was shown only once, when it was received. If it is lost, ask a question.",
    joined: { before: "Added to the team. You can check it on ", after: "." },
    notJoined: { before: "Not in the team yet. Add the person as a member on ", after: "." },
    failedTitle: "Could not create the account",
    passwordTitle: "Initial password (it is never shown again once you leave this page)",
    signInName: "Sign-in name",
    password: "Password",
    handOver:
      "Give it to the person directly, or through a separate channel (do not leave it in chat or e-mail together with the sign-in name). The person changes the password at the first sign-in.",
    copied: "Copied",
    copy: "Copy the password",
    copyFailed: "Could not copy. Select the password above and copy it.",
    leave: "Once you leave this page, the password is never shown again. Leave?",
  },
);

const DECIDE_TEXT = defineText(
  {
    approve: "承認する",
    reject: "差し戻す",
    withdraw: "取り下げる",
    onlyChecked: "承認できるのは、検査に通った申請だけです。",
    approveTitle: "この申請を承認しますか",
    approving: "承認しています",
    approveAccount:
      "承認すると、申請した人が、アカウントを受け取れるようになります（はじめのパスワードは、申請した人だけに出ます）。承認した人として、あなたの名前が記録に残ります。",
    approveChange: {
      before: "承認すると、この変更が ",
      after: (platform: boolean) =>
        ` に入り、${platform ? "基盤" : "払い出し"}のパイプラインが、Azure に適用します。承認した人として、あなたの名前が記録に残ります。`,
    },
    purchaseStrong: "予約を買います。取り消せません。",
    purchaseRest: "買う直前に、Azure の見積もりが上限を超えていれば、買わずに止まります。",
    rejectTitle: "この申請を差し戻しますか",
    rejecting: "差し戻しています",
    rejectNote: "差し戻すと、この申請は終わります。申請した人は、直して、出し直せます。",
    rejectReason: "差し戻す理由（申請した人に見えます）",
    withdrawTitle: "この申請を取り下げますか",
    withdrawing: "取り下げています",
    withdrawNote: "取り下げると、この申請は終わります。あとから、同じ内容で出し直せます。",
  },
  {
    approve: "Approve",
    reject: "Reject",
    withdraw: "Withdraw",
    onlyChecked: "Only requests that passed the checks can be approved.",
    approveTitle: "Approve this request?",
    approving: "Approving",
    approveAccount:
      "When you approve, the requester can receive the account (the initial password is shown only to the requester). Your name is recorded as the approver.",
    approveChange: {
      before: "When you approve, this change goes into ",
      after: (platform: boolean) =>
        `, and the ${platform ? "platform" : "vending"} pipeline applies it to Azure. Your name is recorded as the approver.`,
    },
    purchaseStrong: "This buys reservations. It cannot be undone.",
    purchaseRest:
      " Just before buying, if the quote from Azure is over the limit, it stops without buying.",
    rejectTitle: "Reject this request?",
    rejecting: "Rejecting",
    rejectNote: "Rejecting ends this request. The requester can fix it and send it again.",
    rejectReason: "Reason for rejecting (the requester can see it)",
    withdrawTitle: "Withdraw this request?",
    withdrawing: "Withdrawing",
    withdrawNote: "Withdrawing ends this request. You can send the same request again later.",
  },
);

const CONTENT_TEXT = defineText(
  {
    separator: " ・ ",
    changes: "変わるところ",
    changesAccount: "作る人（名前は、ポータルの記録にだけ置き、リポジトリには出しません）",
    changesNote: "定義のうち、この申請で変わる項目",
    item: "項目",
    now: "いま",
    requested: "申請の内容",
    none: "（なし）",
    removed: "（外す）",
    estimate: "概算",
    estimateNote:
      "受け付けたときの、小売価格からの概算（期間の全体の総額）。買う直前に、Azure の見積もりで上限と比べ直します。",
    noEstimate:
      "受け付けたときには、概算を出せませんでした。承認の前の検査（plan）が、金額を確かめます。",
    checks: { running: "実行中", passed: "合格", failed: "失敗" },
    checksTitle: "検査",
    checksNote: "設定の検証と、Azure に何が起きるかの確認（plan）。",
    pullRequest: "GitHub の PR",
    failedTitle: "失敗したところ",
    failedNote: "適用のパイプラインで、失敗したジョブと、その理由。",
    failedRun: "GitHub の実行",
    log: "ログ",
    reasons: (name: string) => `${name} の落ちた理由`,
    sendFailed: "送れませんでした。",
    question: "内容",
    answerTitle: "基盤管理者の答え",
    answer: "答え",
    sending: "送っています",
    send: "答える",
    noAnswer: "まだ、答えていません。答えると、ここに出ます。",
  },
  {
    separator: " · ",
    changes: "Changes",
    changesAccount:
      "The person to create (the name is kept only in the portal's records, not in the repository)",
    changesNote: "Items of the definition that this request changes",
    item: "Item",
    now: "Now",
    requested: "Requested",
    none: "(none)",
    removed: "(removed)",
    estimate: "Estimate",
    estimateNote:
      "The estimate from retail prices when the request was received (the total for the whole term). Just before buying, it is checked again against the limit with a quote from Azure.",
    noEstimate:
      "No estimate could be made when the request was received. The check before approval (plan) checks the amount.",
    checks: { running: "Running", passed: "Passed", failed: "Failed" },
    checksTitle: "Checks",
    checksNote: "Validation of the settings, and what will happen in Azure (plan). ",
    pullRequest: "Pull request on GitHub",
    failedTitle: "What failed",
    failedNote: "The jobs that failed in the apply pipeline, and why. ",
    failedRun: "Run on GitHub",
    log: "Log",
    reasons: (name: string) => `Why ${name} failed`,
    sendFailed: "Could not send.",
    question: "Details",
    answerTitle: "Answer from the platform administrator",
    answer: "Answer",
    sending: "Sending",
    send: "Send the answer",
    noAnswer: "No answer yet. The answer will appear here.",
  },
);

/** まだ決まっていない（承認も、差し戻しも、取り下げも、されていない）状態。 */
const UNDECIDED: RequestState[] = ["checking", "check_failed", "waiting"];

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

/** 進み具合の段と、状態ごとの位置。`at` は、進んでいるところ（その前は、済んでいる）。 */
type Steps = {
  steps: keyof (typeof TEXT)["ja"]["steps"];
  at: Partial<Record<RequestState, { at: number; failed?: boolean }>>;
};

/** PR にする申請。 */
const PULL: Steps = {
  steps: "pull",
  at: {
    checking: { at: 1 },
    check_failed: { at: 1, failed: true },
    waiting: { at: 2 },
    applying: { at: 3 },
    apply_failed: { at: 3, failed: true },
    done: { at: 5 },
  },
};

const TRACKS: Record<string, Steps> = {
  // アカウントの作成は、PR にしない。承認のあと、申請した人が受け取る。
  account: {
    steps: "account",
    at: {
      waiting: { at: 1 },
      ready: { at: 2 },
      apply_failed: { at: 2, failed: true },
      done: { at: 4 },
    },
  },
};

function Track({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
  const track = TRACKS[item.kind] ?? PULL;
  const position = track.at[item.state];
  // 差し戻し、取り下げで終わったものには、出さない。
  if (!position) return null;
  return (
    <ol className="track" aria-label={text.progress}>
      {text.steps[track.steps].map((label, index) => {
        const step =
          index < position.at
            ? "done"
            : index > position.at
              ? "todo"
              : position.failed
                ? "failed"
                : "current";
        return (
          <li key={label} data-state={step} aria-current={step === "current" ? "step" : undefined}>
            <span className="track__mark" aria-hidden="true">
              {step === "done" ? (
                <Check size={13} />
              ) : step === "failed" ? (
                <X size={13} />
              ) : (
                index + 1
              )}
            </span>
            <span>
              {label}
              <span className="visually-hidden">
                {step === "done"
                  ? text.stepDone
                  : step === "current"
                    ? text.stepCurrent
                    : step === "failed"
                      ? text.stepFailed
                      : ""}
              </span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** いまの状態と、次に起きること。 */
function Guide({
  item,
  admin,
  repository,
  deployed,
  onReceive,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  /** GitHub のリポジトリ（owner/name）。 */
  repository: string;
  /** 基盤がデプロイされているか。されていなければ、設定の申請は、Azure を変えない。 */
  deployed: boolean;
  onReceive: () => Promise<void>;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(TEXT);
  if (item.kind === "account" && ACCOUNT_STATES.includes(item.state)) {
    return <AccountGuide item={item} admin={admin} onReceive={onReceive} />;
  }
  const github = item.url && (
    <a href={item.url} target="_blank" rel="noreferrer">
      {text.viewOnGitHub}
      <ArrowUpRight size={13} aria-hidden="true" />
    </a>
  );
  const actions = text.lateActions(
    <a href={`https://github.com/${repository}/actions`} target="_blank" rel="noreferrer">
      {text.actionsLink}
      <ArrowUpRight size={13} aria-hidden="true" />
    </a>,
  );
  if (item.stuck === "approval") {
    return (
      <Callout tone="warn" title={text.heldTitle}>
        <p>
          {admin ? text.heldAdmin : text.heldUser}
          {admin && github}
        </p>
      </Callout>
    );
  }
  if (item.stuck === "late" && item.state === "checking") {
    return (
      <Callout tone="warn" title={text.lateCheckTitle}>
        <p>{text.lateCheck}</p>
        {admin && <p>{actions}</p>}
      </Callout>
    );
  }
  if (item.stuck === "late") {
    return (
      <Callout tone="warn" title={text.lateApplyTitle}>
        <p>
          {admin
            ? text.lateApplyAdmin(<Link to="/admin">{text.adminLink}</Link>)
            : text.lateApplyUser}
        </p>
        {admin && <p>{actions}</p>}
      </Callout>
    );
  }
  switch (item.state) {
    case "checking":
      return (
        <Callout title={text.checkingTitle}>
          <p>{text.checkingNote}</p>
        </Callout>
      );
    case "check_failed":
      return (
        <Callout tone="danger" title={text.checkFailedTitle}>
          <p>{admin ? text.checkFailedAdmin : text.checkFailedUser}</p>
        </Callout>
      );
    case "waiting":
      return (
        <Callout tone={admin ? "warn" : "info"} title={text.waitingTitle}>
          <p>{admin ? text.waitingAdmin : text.waitingUser}</p>
        </Callout>
      );
    case "applying":
      if (item.platform && !deployed) {
        return (
          <Callout title={text.savingTitle}>
            <p>
              {text.approved(item.decided_by)}
              {text.savingPlatform}
            </p>
          </Callout>
        );
      }
      return (
        <Callout title={item.team ? text.applyingEntra : text.applyingAzure}>
          <p>
            {text.approved(item.decided_by)}
            {item.platform
              ? text.applyingPlatform
              : item.team
                ? text.applyingTeam
                : item.creates
                  ? text.applyingNew
                  : text.applyingLandingZone}
          </p>
        </Callout>
      );
    case "done":
      if (item.platform && !deployed) {
        return (
          <Callout title={text.savedTitle}>
            <p>
              {text.approvedAnd(item.decided_by)}
              {text.savedPlatform(<Link to="/admin">{text.adminLink}</Link>)}
              {admin && github}
            </p>
          </Callout>
        );
      }
      return (
        <Callout title={text.doneTitle}>
          <p>
            {text.approvedAnd(item.decided_by)}
            {item.platform
              ? text.donePlatform
              : item.team
                ? text.doneTeam
                : item.creates
                  ? text.doneNew
                  : text.doneLandingZone}
            {admin && github}
          </p>
        </Callout>
      );
    case "apply_failed":
      if (!admin) {
        return (
          <Callout tone="danger" title={text.applyFailedTitle}>
            <p>{text.applyFailedUser}</p>
          </Callout>
        );
      }
      if (item.platform) {
        return (
          <Callout tone="danger" title={text.applyFailedTitle}>
            <p>
              {text.applyFailedPlatform(<Link to="/admin">{text.adminLink}</Link>)}
              {github}
            </p>
          </Callout>
        );
      }
      return <ApplyFailed item={item} onChanged={onChanged} />;
    case "rejected":
      return (
        <Callout tone="warn" title={text.rejectedTitle}>
          <p className="quote">{item.note}</p>
          <p>
            {item.decided_by && (
              <>
                {item.decided_by}
                {text.separator}
              </>
            )}
            {item.decided_at && when(item.decided_at)}
          </p>
          {item.mine && (
            <p>
              {text.requestAgain.before}
              <Link to="/requests/new">{text.requestAgain.link}</Link>
              {text.requestAgain.after}
            </p>
          )}
        </Callout>
      );
    case "withdrawn":
      return <Callout title={text.withdrawnTitle} />;
    case "not_sent":
      return (
        <Callout tone="danger" title={text.notSentTitle}>
          <p>{text.notSentNote}</p>
        </Callout>
      );
    default:
      return null;
  }
}

/** アカウントの作成の申請で、書き分ける状態。差し戻し、取り下げは、ほかの申請と同じ。 */
/** 払い出しのパイプラインの適用が失敗した申請の、次にすること（基盤管理者に出す）。 */
/** 承認の前の準備（既存のサブスクリプションを使う払い出しと、初めてのデータの一式）。コマンドは、サーバーが値を入れて返す。 */
function Preparation({ kind, commands }: { kind: string; commands: string }) {
  const text = useText(TEXT);
  const [copied, setCopied] = useState<"" | "yes" | "failed">("");
  // 1 行が、コマンド 1 つ。
  const lines = commands.split("\n");
  const fabric = kind === "data_service";
  const steps = fabric ? [text.fabricAllow] : [text.prepareMove, text.prepareOwner];
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(commands);
      setCopied("yes");
    } catch {
      // ブラウザーが、クリップボードへの書き込みを断った。
      setCopied("failed");
    }
  };
  return (
    <Callout tone="warn" title={fabric ? text.fabricTitle : text.prepareTitle}>
      <p>{fabric ? text.fabricWhy : text.prepareWhy}</p>
      <ol className="commands" aria-label={text.prepareCommand}>
        {fabric && (
          <li className="commands__step">
            {text.fabricOpen}{" "}
            <a href="https://app.fabric.microsoft.com" target="_blank" rel="noreferrer">
              {text.fabricLink}
            </a>
          </li>
        )}
        {steps.map((step, index) => (
          <li key={step} className="commands__step">
            {step}
            <pre className="command">{lines[index]}</pre>
          </li>
        ))}
      </ol>
      <p>
        <button type="button" className="button button--ghost" onClick={copy}>
          <Copy size={15} aria-hidden="true" />
          {copied === "yes" ? text.prepareCopied : text.prepareCopy}
        </button>
      </p>
      {copied === "failed" && <p role="alert">{text.prepareCopyFailed}</p>}
      <p>
        {text.prepareWhere}
        <a href="https://shell.azure.com" target="_blank" rel="noreferrer">
          {text.prepareShell}
        </a>
        {text.prepareWhereEnd}
      </p>
      <p>{fabric ? text.fabricAfter : text.prepareAfter}</p>
    </Callout>
  );
}

/** 会社で初めて Databricks を使うときの、1 回だけの設定。承認の前は予告、適用が待っているあいだは手順を出す。 */
function DatabricksSetup({ item }: { item: RequestItem }) {
  const text = useText(TEXT);
  if (item.state === "checking" || item.state === "waiting") {
    return (
      <Callout tone="warn" title={text.databricksSoonTitle}>
        <p>{text.databricksSoon}</p>
      </Callout>
    );
  }
  if (item.stuck !== "databricks") return null;
  const setup = item.databricks;
  const link = (href: string, label: string) => (
    <a href={href} target="_blank" rel="noreferrer">
      {label}
      <ArrowUpRight size={13} aria-hidden="true" />
    </a>
  );
  return (
    <Callout tone="warn" title={text.databricksTitle}>
      <p>{item.state === "apply_failed" ? text.databricksFailed : text.databricksWhy}</p>
      {setup ? (
        <ol className="commands">
          <li className="commands__step">
            {text.databricksOpen(link(setup.url, text.databricksOpenLink))}
          </li>
          <li className="commands__step">
            {text.databricksAdmin(
              link("https://accounts.azuredatabricks.net", text.databricksAdminLink),
            )}
            <dl className="kv">
              <dt>{text.databricksApplicationId}</dt>
              <dd className="mono" style={{ overflowWrap: "anywhere" }}>
                {setup.application_id}
              </dd>
              <dt>{text.databricksName}</dt>
              <dd className="mono">{setup.name}</dd>
            </dl>
          </li>
          <li className="commands__step">{text.databricksAllow(setup.name)}</li>
        </ol>
      ) : (
        <p>{text.databricksUnread}</p>
      )}
    </Callout>
  );
}

function ApplyFailed({
  item,
  onChanged,
}: {
  item: RequestItem;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(TEXT);
  const [asking, setAsking] = useState(false);
  const retry = async () => {
    onChanged(await post<RequestItem>(`/api/requests/${item.id}/retry`, {}));
    setAsking(false);
  };
  return (
    <Callout tone="danger" title={text.applyFailedTitle}>
      <p>{text.applyFailedLead}</p>
      <ol>
        <li>{text.applyFailedRetry}</li>
        <li>{text.applyFailedFix}</li>
        <li>
          {text.applyFailedReport(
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
      <p className="steps__actions">
        <button type="button" className="button" onClick={() => setAsking(true)}>
          <RotateCw size={15} aria-hidden="true" />
          {text.retry}
        </button>
      </p>
      <p>{text.applyFailedDocs(<Link to="/docs/OPS-003">{text.operationsLink}</Link>)}</p>
      {asking && (
        <Confirm
          title={text.retryTitle}
          submit={text.retry}
          busyLabel={text.retrying}
          onSubmit={retry}
          onClose={() => setAsking(false)}
        >
          <p>{text.retryBody}</p>
        </Confirm>
      )}
    </Callout>
  );
}

const ACCOUNT_STATES: RequestState[] = ["waiting", "ready", "done", "apply_failed"];

/** アカウントの作成の、いまの状態と、次に起きること。 */
function AccountGuide({
  item,
  admin,
  onReceive,
}: {
  item: RequestItem;
  admin: boolean;
  onReceive: () => Promise<void>;
}) {
  const text = useText(ACCOUNT_TEXT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const team = <Link to={`/teams/${item.team}`}>{text.teamPage}</Link>;
  const receive = async () => {
    setBusy(true);
    setError("");
    try {
      await onReceive();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : text.receiveFailed);
      setBusy(false);
    }
  };
  switch (item.state) {
    case "waiting":
      return (
        <Callout tone={admin ? "warn" : "info"} title={text.waitingTitle}>
          <p>{admin ? text.waitingAdmin : text.waitingUser}</p>
        </Callout>
      );
    case "ready":
      if (!item.mine) {
        return (
          <Callout title={text.readyOtherTitle}>
            <p>{text.readyOther(item.decided_by)}</p>
          </Callout>
        );
      }
      return (
        <Callout tone="warn" title={text.readyTitle}>
          <p>{text.ready(item.decided_by)}</p>
          <p>
            <button type="button" className="button" disabled={busy} onClick={receive}>
              <KeyRound size={15} aria-hidden="true" />
              {busy ? text.creating : text.receive}
            </button>
          </p>
          {error && (
            <p role="alert" className="form__error">
              {error}
            </p>
          )}
        </Callout>
      );
    case "done":
      return (
        <Callout title={text.doneTitle}>
          <p>{text.doneNote}</p>
          <p>
            {item.joined ? (
              <>
                {text.joined.before}
                {team}
                {text.joined.after}
              </>
            ) : (
              <>
                {text.notJoined.before}
                {team}
                {text.notJoined.after}
              </>
            )}
          </p>
        </Callout>
      );
    case "apply_failed":
      return (
        <Callout tone="danger" title={text.failedTitle}>
          <p>{item.note}</p>
        </Callout>
      );
    default:
      return null;
  }
}

/** 受け取ったアカウント。この画面を離れると、パスワードは二度と出ない。 */
function Password({ upn, password }: { upn: string; password: string }) {
  const text = useText(ACCOUNT_TEXT);
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  useEffect(() => {
    // 閉じる、読み込み直す前に、確かめる。
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    // 画面の中のリンクで離れる前にも、確かめる（React が受け取る前に、止める）。
    const leave = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!link || link.getAttribute("target") === "_blank") return;
      if (!window.confirm(text.leave)) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", warn);
    document.addEventListener("click", leave, true);
    return () => {
      window.removeEventListener("beforeunload", warn);
      document.removeEventListener("click", leave, true);
    };
  }, [text.leave]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(password);
      setCopied("yes");
    } catch {
      // ブラウザーが、クリップボードへの書き込みを断った。
      setCopied("failed");
    }
  };
  return (
    <Callout tone="warn" title={text.passwordTitle}>
      <dl className="kv">
        <dt>{text.signInName}</dt>
        <dd className="mono">{upn}</dd>
        <dt>{text.password}</dt>
        <dd className="mono">{password}</dd>
      </dl>
      <p>{text.handOver}</p>
      <p>
        <button type="button" className="button button--ghost" onClick={copy}>
          <Copy size={15} aria-hidden="true" />
          {copied === "yes" ? text.copied : text.copy}
        </button>
      </p>
      {copied === "failed" && <p role="alert">{text.copyFailed}</p>}
    </Callout>
  );
}

// --- 決める ----------------------------------------------------------------

type Deciding = "approve" | "reject" | "withdraw" | null;

function Actions({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(DECIDE_TEXT);
  const [asking, setAsking] = useState<Deciding>(null);
  const [note, setNote] = useState("");
  if (!UNDECIDED.includes(item.state)) return null;

  const decide = async (action: Exclude<Deciding, null>, body: Record<string, string> = {}) => {
    onChanged(await post<RequestItem>(`/api/requests/${item.id}/${action}`, body));
    setAsking(null);
  };
  const close = () => setAsking(null);

  return (
    <>
      <p className="steps__actions">
        {admin && (
          <>
            <button
              type="button"
              className="button"
              disabled={item.state !== "waiting"}
              onClick={() => setAsking("approve")}
            >
              <Check size={15} aria-hidden="true" />
              {text.approve}
            </button>
            <button
              type="button"
              className="button button--danger"
              onClick={() => setAsking("reject")}
            >
              <Undo2 size={15} aria-hidden="true" />
              {text.reject}
            </button>
          </>
        )}
        {item.mine && (
          <button
            type="button"
            className="button button--ghost"
            onClick={() => setAsking("withdraw")}
          >
            {text.withdraw}
          </button>
        )}
      </p>
      {admin && item.state !== "waiting" && <p className="entry__note">{text.onlyChecked}</p>}

      {asking === "approve" && (
        <Confirm
          title={text.approveTitle}
          submit={text.approve}
          busyLabel={text.approving}
          onSubmit={() => decide("approve")}
          onClose={close}
        >
          {item.kind === "account" ? (
            <p>{text.approveAccount}</p>
          ) : (
            <p>
              {text.approveChange.before}
              <span className="mono">main</span>
              {text.approveChange.after(item.platform)}
            </p>
          )}
          {item.kind === "purchase" && (
            <p>
              <strong>{text.purchaseStrong}</strong>
              {text.purchaseRest}
            </p>
          )}
        </Confirm>
      )}
      {asking === "reject" && (
        <Confirm
          title={text.rejectTitle}
          submit={text.reject}
          busyLabel={text.rejecting}
          danger
          ready={note.trim().length >= 5}
          onSubmit={() => decide("reject", { note })}
          onClose={close}
        >
          <p>{text.rejectNote}</p>
          <label className="dialog__field">
            {text.rejectReason}
            <span className="form__input">
              <textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
            </span>
          </label>
        </Confirm>
      )}
      {asking === "withdraw" && (
        <Confirm
          title={text.withdrawTitle}
          submit={text.withdraw}
          busyLabel={text.withdrawing}
          danger
          onSubmit={() => decide("withdraw")}
          onClose={close}
        >
          <p>{text.withdrawNote}</p>
        </Confirm>
      )}
    </>
  );
}

// --- 中身 ------------------------------------------------------------------

function Changes({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  return (
    <section className="entry" aria-labelledby="changes-title">
      <h2 className="entry__title" id="changes-title">
        {text.changes}
      </h2>
      <p className="entry__note">
        {item.kind === "account" ? text.changesAccount : text.changesNote}
      </p>
      <div className="entry__body">
        <table className="plain stack" aria-label={text.changes}>
          <thead>
            <tr>
              <th scope="col">{text.item}</th>
              <th scope="col">{text.now}</th>
              <th scope="col">{text.requested}</th>
            </tr>
          </thead>
          <tbody>
            {item.changes.map((change) => (
              <tr key={`${change.label} ${change.before} ${change.after}`}>
                <th scope="row" className="plain__wrap">
                  {change.label}
                </th>
                <td data-label={text.now} className="diff">
                  {change.before || <span className="diff__none">{text.none}</span>}
                </td>
                <td data-label={text.requested} className="diff diff--after">
                  {change.after || <span className="diff__none">{text.removed}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** 予約の購入の申請の、受け付けたときの概算。 */
function Purchase({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  return (
    <section className="entry" aria-labelledby="estimate-title">
      <h2 className="entry__title" id="estimate-title">
        {text.estimate}
      </h2>
      <p className="entry__note">{text.estimateNote}</p>
      <div className="entry__body">
        {item.estimate ? <EstimateTable estimate={item.estimate} /> : <p>{text.noEstimate}</p>}
      </div>
    </section>
  );
}

const CHECKS = {
  running: { tone: "info", icon: CircleDashed },
  passed: { tone: "ok", icon: Check },
  failed: { tone: "danger", icon: X },
} as const;

function Checks({ item }: { item: RequestItem }) {
  const text = useText(CONTENT_TEXT);
  if (item.checks.length === 0) return null;
  // 適用が失敗した申請では、PR の検査ではなく、適用のパイプラインの、失敗したジョブが入っている。
  const applying = item.state === "apply_failed";
  return (
    <section className="entry" aria-labelledby="checks-title">
      <h2 className="entry__title" id="checks-title">
        {applying ? text.failedTitle : text.checksTitle}
      </h2>
      <p className="entry__note">
        {applying ? text.failedNote : text.checksNote}
        {item.url && (
          <a href={item.url} target="_blank" rel="noreferrer">
            {applying ? text.failedRun : text.pullRequest}
            <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        )}
      </p>
      <div className="entry__body">
        <ul className="checks">
          {item.checks.map((check) => (
            <CheckRow key={`${check.name}\n${check.url}`} check={check} />
          ))}
        </ul>
      </div>
    </section>
  );
}

function CheckRow({ check }: { check: CheckRun }) {
  const text = useText(CONTENT_TEXT);
  const { tone, icon } = CHECKS[check.state];
  return (
    <li>
      <Badge tone={tone} icon={icon}>
        {text.checks[check.state]}
      </Badge>
      <span className="checks__name">{check.name}</span>
      {check.url && (
        <a href={check.url} target="_blank" rel="noreferrer">
          {text.log}
          <ArrowUpRight size={13} aria-hidden="true" />
        </a>
      )}
      {check.reasons.length > 0 && (
        <ul className="checks__reasons" aria-label={text.reasons(check.name)}>
          {check.reasons.map((reason) => (
            <li key={`${reason.title}\n${reason.message}`}>
              {reason.title && <strong>{reason.title}</strong>}
              <span className="checks__reason">{reason.message}</span>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

// --- 問い合わせ ------------------------------------------------------------

function Question({
  item,
  admin,
  onChanged,
}: {
  item: RequestItem;
  admin: boolean;
  onChanged: (item: RequestItem) => void;
}) {
  const text = useText(CONTENT_TEXT);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const answer = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onChanged(await post<RequestItem>(`/api/requests/${item.id}/answer`, { note }));
    } catch (failure) {
      const problems = failure instanceof ApiError ? failure.problems : [];
      setError(
        problems.map((problem) => problem.message).join(" / ") ||
          (failure instanceof Error ? failure.message : text.sendFailed),
      );
    }
    setBusy(false);
  };

  return (
    <>
      <section className="entry" aria-labelledby="question-title">
        <h2 className="entry__title" id="question-title">
          {text.question}
        </h2>
        <div className="entry__body">
          <p className="quote">{item.reason}</p>
        </div>
      </section>
      <section className="entry" aria-labelledby="answer-title">
        <h2 className="entry__title" id="answer-title">
          {text.answerTitle}
        </h2>
        <div className="entry__body">
          {item.note ? (
            <>
              <p className="quote">{item.note}</p>
              <p className="entry__note">
                {item.decided_by}
                {text.separator}
                {item.decided_at && when(item.decided_at)}
              </p>
            </>
          ) : admin ? (
            <form className="form" onSubmit={answer} noValidate>
              <div className="form__field">
                <label className="form__label" htmlFor="answer">
                  {text.answer}
                </label>
                <span className="form__input">
                  <textarea
                    id="answer"
                    rows={4}
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </span>
                {error && (
                  <p role="alert" className="form__error">
                    {error}
                  </p>
                )}
              </div>
              <p className="steps__actions">
                <button type="submit" className="button" disabled={busy || note.trim().length < 5}>
                  {busy ? text.sending : text.send}
                </button>
              </p>
            </form>
          ) : (
            <p>{text.noAnswer}</p>
          )}
        </div>
      </section>
    </>
  );
}
