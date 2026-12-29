// `main` を保護する画面。初期設定の終わりと、ポータルの「管理」から開く。
import { useQuery } from "@tanstack/react-query";
import { Callout } from "../../src/components/Callout";
import { defineText, useText } from "../../src/i18n";
import { Frame } from "./Frame";
import { begin, load, resume } from "./protection";
import { load as loadSetup } from "./saved";
import { ThrowawaySteps, UsedApp } from "./ThrowawaySteps";

const TEXT = defineText(
  {
    title: "main を保護する",
    sub: "検査に通らない変更を、main に入れない",
    lead: (repository: string) =>
      `${repository} の main に入れる前に、プル リクエストと、検査（Static checks）の合格を必須にします。`,
    why: "作るのは、この設定にだけ使う、使い捨ての GitHub App です。設定が終わると、自動でリポジトリから外し、鍵も捨てます。",
    working: "GitHub に設定しています",
    unknown: "保護するリポジトリが、分かりません",
    unknownBody: "ポータルの「管理」か、初期設定の画面から、開いてください。",
    done: "main を保護しました",
    doneBody: "ポータルの「管理」で「確かめ直す」を押すと、「済み」に変わります。",
    portal: "ポータルを開く",
  },
  {
    title: "Protect main",
    sub: "Keep changes that fail the checks out of main",
    lead: (repository: string) =>
      `Requires a pull request and passing checks (Static checks) before anything goes into main of ${repository}.`,
    why: "This creates a throwaway GitHub App that is used only for this setting. When it is done, the app is removed from the repository and its key is thrown away.",
    working: "Setting it up on GitHub",
    unknown: "The repository to protect is unknown",
    unknownBody: "Open this page from the Admin page of the portal, or from the setup page.",
    done: "main is protected",
    doneBody: "On the Admin page of the portal, choose Check again to see it as done.",
    portal: "Open the portal",
  },
);

export function ProtectApp() {
  const text = useText(TEXT);
  const found = useQuery({ queryKey: ["protection"], queryFn: resume });
  const { repository, app, done } = found.data ?? load();
  return (
    <Frame title={text.title} sub={text.sub}>
      {done ? (
        <Done repository={repository} used={done.used} />
      ) : !repository ? (
        <Callout tone="warn" title={text.unknown}>
          <p>{text.unknownBody}</p>
        </Callout>
      ) : found.isFetching ? (
        <p role="status">{text.working}</p>
      ) : (
        <ThrowawaySteps
          repository={repository}
          app={app}
          begin={begin}
          failure={found.error}
          onRetry={() => void found.refetch()}
          lead={<p>{text.lead(repository)}</p>}
        >
          <p>{text.why}</p>
        </ThrowawaySteps>
      )}
    </Frame>
  );
}

function Done({ repository, used }: { repository: string; used: string }) {
  const text = useText(TEXT);
  // この端末で初期設定をしたリポジトリなら、ポータルの場所を知っている。
  const setup = loadSetup();
  const portal = setup.repository?.name === repository && setup.portal;
  return (
    <>
      <Callout title={text.done}>
        <p>{text.doneBody}</p>
        {portal && (
          <p>
            <a className="button" href={portal}>
              {text.portal}
            </a>
          </p>
        )}
      </Callout>
      <UsedApp href={used} />
    </>
  );
}
