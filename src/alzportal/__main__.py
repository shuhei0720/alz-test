"""ポータルを起動する。

    python -m alzportal                 デプロイ先での起動。マネージド ID で Azure を読む
    python -m alzportal --demo          見本のデータで起動する。Azure も GitHub も要らない
    python -m alzportal --as <ID>       手元で、az login のサインインで Azure を読む。
                                        <ID> の人（Entra ID のオブジェクト ID）として表示する
    python -m alzportal notify          定期通知を 1 回実行する（デプロイ先の定期ジョブが使う）
    python -m alzportal notify --test-mail <宛先>
                                        試しのメールを 1 通だけ送る（メールの設定を確かめる）

置き場所は環境変数で渡す。

    ALZPORTAL_REPO      config/、schemas/、docs/ を持つディレクトリ。省略すると、このリポジトリ
    ALZPORTAL_STATIC    ビルド済みの画面のディレクトリ。省略すると、パッケージの中の static/
    ALZPORTAL_IDENTITY  デプロイ先で使うマネージド ID（リソース ID）
    ALZPORTAL_MAIL_ENDPOINT, ALZPORTAL_MAIL_SENDER
                        定期通知のメールの送信の窓口と差出人。メールでも送る設定のときに、
                        ポータルのスタックが渡す
    ALZPORTAL_FOUNDRY_ENDPOINT
                        エージェントの置き場所（Foundry）の窓口。省略すると、命名規則から決める
    PORT                待ち受けるポート。省略すると 8000
"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import uvicorn

from alzkit import config, dns, naming, release
from alzkit.arm import ArmClient, ArmWriter
from alzkit.config import Agents as AgentSettings
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths, find_repo_root
from alzportal import demo, demo_azure, demo_config, demo_github, demo_personas
from alzportal.access import Access, Principals
from alzportal.accounts import Accounts
from alzportal.addresses import Addresses
from alzportal.agents.conversations import Agents
from alzportal.agents.evaluation import LastEvaluation
from alzportal.agents.foundry import Foundry
from alzportal.agents.tools import Tools
from alzportal.api.common import Services
from alzportal.app import create_app
from alzportal.auth import Principal, encode_principal
from alzportal.costs import Costs
from alzportal.demo_agents import DemoFoundry
from alzportal.demo_teams import DemoGraph
from alzportal.diagram import Diagram
from alzportal.directory import Directory
from alzportal.documents import Library
from alzportal.entra_logs import EntraLogs
from alzportal.followups import Followups
from alzportal.forms import Forms
from alzportal.github import GitHubApp
from alzportal.ledger import Ledger
from alzportal.mail import Mail, Message
from alzportal.notices import Notices
from alzportal.pipeline import Pipeline
from alzportal.posture import LANGUAGE, Posture
from alzportal.prices import Prices
from alzportal.records import Records
from alzportal.requests import Requests
from alzportal.spokes import Spokes
from alzportal.targets import Targets
from alzportal.teams import Teams
from alzportal.vault import SigningKey

JOB_API = "2026-07-01"


def build(
    args: argparse.Namespace,
    *,
    foundry: Foundry | None = None,
    agent_settings: AgentSettings | None = None,
) -> Services:
    """ポータルの部品を組み立てる。

    `foundry` と `agent_settings` は、見本のデータでの起動で、エージェントだけを本物にするとき
    （評価。tests/agents/）に渡す。
    """
    repo = repo_paths()
    if args.demo:
        # 見本は、ポータルの申請が書き換えるファイルを、見本のものにした設定で動く。
        scratch = tempfile.mkdtemp(prefix="alzportal-demo-")
        atexit.register(shutil.rmtree, scratch, ignore_errors=True)
        repo = demo_config.sample_repo(repo, Path(scratch))
    platform = config.load(repo.config)
    static = Path(os.environ.get("ALZPORTAL_STATIC", Path(__file__).parent / "static"))
    static_dir = static if (static / "index.html").is_file() else None
    library = Library(repo)

    portal = naming.portal(platform)
    agent_settings = agent_settings or config.load_agents(repo.config)
    entra_id_logs = config.load_logging(repo.config).entra_id_logs
    foundry_endpoint = os.environ.get("ALZPORTAL_FOUNDRY_ENDPOINT") or portal.foundry_endpoint
    # ポータルの URL。GitHub App が、基盤管理者をここへ戻す。
    portal_url = f"https://{config.load_seed(repo.config).get('portal_hostname', '')}"

    stacks = config.load_stacks(repo.config)
    hierarchy = config.load_hierarchy(repo.config)
    forms = Forms(repo, platform)
    # 基盤の設計で決めた、基盤全体の適用除外の名前。画面で、管理者が申請で足したものと分けて出す。
    designed = [
        item["name"]
        for item in config.read_yaml(repo.config / "policy.yaml").get("benchmark_exemptions", [])
    ]

    if args.demo:
        platform = demo_config.demo_platform(config.load(repo.config, profile=demo_config.PROFILE))
        credential = demo_azure.DemoCredential()
        azure = demo_azure.DemoAzure(
            platform, hierarchy, dns.shared_zone_names(repo.config, platform.primary_region.name)
        )
        hub = demo_github.DemoGitHub(
            platform, stacks, config.read_yaml(repo.config / config.SETTINGS_FILE)
        )
        vault, table = demo_github.DemoVault(), demo.DemoTable()
        # チームは、見本の GitHub の `main` にあるもの。グループとメンバーは、見本の Graph が
        # 答える。
        forms = Forms(repo, platform, teams=hub.teams, landing_zones=hub.definitions)
        graph = DemoGraph(platform, hub.teams)
        # 見本のパイプラインは、数秒で 1 段進む。読み取り結果を覚えておく時間を、それに合わせる。
        quick = demo_github.PACE / 2
        arm = ArmClient(credential, transport=azure.transport(), language=LANGUAGE)
        # 払い出しの定義は、見本の GitHub の `main` にあるもの。承認された申請が、すぐに映る。
        directory = Directory(platform, arm, hub.definitions, remember=quick)
        local_url = f"http://127.0.0.1:{port()}"
        github = GitHubApp(
            platform.github,
            SigningKey(portal.vault_uri, credential, transport=vault.transport()),
            root_id=platform.root_id,
            portal_url=local_url,
            web_url=demo_github.GITHUB_WEB,
            transport=hub.transport(),
        )
        records = Records(table.URL, "records", credential, transport=table.transport())
        pipeline = Pipeline(
            github, records, stacks, on_finish=lambda: forget_azure(), activity_remember=quick
        )
        addresses = Addresses(platform, arm, directory, remember=quick)
        # 小売価格の API も、見本の Azure が答える。
        prices = Prices(platform, arm, directory.all, transport=azure.transport())
        entra_logs = EntraLogs(platform, arm, entra_id_logs, remember=quick)
        graph_client = GraphClient(credential, transport=graph.transport())
        teams = Teams(platform, graph_client, hub.teams, hub.definitions, records, remember=quick)
        posture = Posture(platform, arm, hub.definitions, designed=designed, remember=quick)
        spokes = Spokes(platform, arm, directory)
        requests = Requests(
            github,
            records,
            forms,
            local_url,
            room=addresses.room,
            free=addresses.free,
            deployed=directory.deployed,
            estimate=prices.estimate,
            unknown=teams.unknown,
            sign_in_name=teams.sign_in_name,
            accounts=Accounts(graph_client),
            enroll=teams.enroll,
            landing_zones=directory.definitions,
            networks=spokes.virtual_network,
            targets=Targets(
                platform,
                arm,
                graph_client,
                directory,
                Principals(graph_client, remember=quick),
                posture.benchmark,
            ),
        )
        diagram = Diagram(
            platform,
            hierarchy,
            stacks,
            arm,
            directory,
            hub.definitions,
            pipeline,
            github,
            remember=quick,
        )

        # 見本のメールは、送らずに覚えておくだけ。間を空けずに「送る」。
        demo_mail = Mail(
            demo_config.MAIL_ENDPOINT,
            demo_config.MAIL_SENDER,
            credential,
            transport=azure.transport(),
            interval=0,
        )
        notices = Notices(
            platform,
            directory,
            posture,
            records,
            hub.definitions,
            portal_url=local_url,
            mail=demo_mail,
            followups=Followups(platform, arm),
        )

        # 見本のエージェントは、決まった筋書きで答える。待つ間の画面が見えるよう、少し待たせる。
        fake = DemoFoundry(platform, agent_settings, delay=demo_github.PACE / 4)
        azure.foundry = fake
        costs = Costs(platform, arm, records, directory, hub.definitions, run=lambda task: task())
        ledger = Ledger(
            platform,
            directory,
            addresses.allocations,
            requests.approved,
            directory.graph,
            posture.platform_exemptions,
            posture.policy_titles,
            access=Access(
                platform,
                directory,
                directory.graph,
                Principals(graph_client, remember=quick).describe,
            ).ledger,
        )
        tools = Tools(
            repo,
            platform,
            arm=arm,
            library=library,
            directory=directory,
            requests=requests,
            posture=posture,
            costs=costs,
            notices=notices,
            addresses=addresses,
            github=github,
            pipeline=pipeline,
            records=records,
            ledger=ledger,
            prices=prices,
        )
        agents = Agents(
            platform,
            agent_settings,
            directory=directory,
            tools=tools,
            foundry=foundry or Foundry(foundry_endpoint, credential, transport=fake.transport()),
            records=records,
            arm=arm,
            evaluation=LastEvaluation(
                release.evaluation_url(platform), credential, transport=azure.transport()
            ).get,
        )

        def forget_azure() -> None:
            directory.forget()
            diagram.forget()
            posture.forget()
            addresses.forget()
            entra_logs.forget()

        def forget() -> None:
            forget_azure()
            github.forget()
            pipeline.forget()
            requests.forget()
            teams.forget()

        return Services(
            platform=platform,
            directory=directory,
            library=library,
            github=github,
            pipeline=pipeline,
            requests=requests,
            diagram=diagram,
            # 見本の費用は、聞かれたその場で読む（本物は、裏で読んで、その間「集計中」と出す）。
            costs=costs,
            posture=posture,
            addresses=addresses,
            notices=notices,
            agents=agents,
            prices=prices,
            entra_logs=entra_logs,
            teams=teams,
            ledger=ledger,
            spokes=spokes,
            static_dir=static_dir,
            principal_header=demo_personas.principal_header,
            demo=demo.Demo(azure, hub, vault, table, forget, notices, graph=graph),
        )

    def landing_zones() -> dict[str, dict[str, Any]]:
        return config.read_landing_zones(repo.config)

    def services(credential: Any, **more: Any) -> Services:
        """Azure と GitHub に、本当につなぐ。`credential` は、Azure へのサインイン。"""
        # 画面は待てない。繰り返しは 3 回まで（既定の 5 回だと、応答がないとき、5 分を超えて待つ）。
        arm = ArmClient(credential, language=LANGUAGE, max_attempts=3)
        directory = Directory(platform, arm, landing_zones)
        github = GitHubApp(
            platform.github,
            SigningKey(portal.vault_uri, credential),
            root_id=platform.root_id,
            portal_url=portal_url,
        )
        records = Records(portal.tables_uri, portal.records_table_name, credential)
        pipeline = Pipeline(github, records, stacks, on_finish=lambda: forget_azure())
        diagram = Diagram(
            platform, hierarchy, stacks, arm, directory, landing_zones, pipeline, github
        )

        posture = Posture(platform, arm, landing_zones, designed=designed)
        addresses = Addresses(platform, arm, directory)
        notices = Notices(
            platform,
            directory,
            posture,
            records,
            landing_zones,
            portal_url=portal_url,
            mail=mail_sender(platform, credential),
            followups=Followups(platform, arm),
            # 基盤管理者が画面から始めた実行は、定期ジョブを起動して、そちらで動かす。
            start=lambda: ArmWriter(credential).begin(f"{portal.notify_job_id}/start", JOB_API),
        )

        prices = Prices(platform, arm, directory.all)
        entra_logs = EntraLogs(platform, arm, entra_id_logs)
        graph_client = GraphClient(credential)
        teams = Teams(
            platform, graph_client, lambda: config.read_teams(repo.config), landing_zones, records
        )
        spokes = Spokes(platform, arm, directory)
        requests = Requests(
            github,
            records,
            forms,
            portal_url,
            room=addresses.room,
            free=addresses.free,
            deployed=directory.deployed,
            estimate=prices.estimate,
            unknown=teams.unknown,
            sign_in_name=teams.sign_in_name,
            accounts=Accounts(graph_client),
            enroll=teams.enroll,
            landing_zones=directory.definitions,
            networks=spokes.virtual_network,
            targets=Targets(
                platform, arm, graph_client, directory, Principals(graph_client), posture.benchmark
            ),
        )
        costs = Costs(platform, arm, records, directory, landing_zones)
        ledger = Ledger(
            platform,
            directory,
            addresses.allocations,
            requests.approved,
            directory.graph,
            posture.platform_exemptions,
            posture.policy_titles,
            access=Access(
                platform,
                directory,
                directory.graph,
                Principals(graph_client).describe,
                tenant_graph=lambda query: arm.graph(query),
            ).ledger,
        )
        tools = Tools(
            repo,
            platform,
            arm=arm,
            library=library,
            directory=directory,
            requests=requests,
            posture=posture,
            costs=costs,
            notices=notices,
            addresses=addresses,
            github=github,
            pipeline=pipeline,
            records=records,
            ledger=ledger,
            prices=prices,
        )
        agents = Agents(
            platform,
            agent_settings,
            directory=directory,
            tools=tools,
            foundry=Foundry(foundry_endpoint, credential),
            records=records,
            arm=arm,
            evaluation=LastEvaluation(release.evaluation_url(platform), credential).get,
        )

        def forget_azure() -> None:
            directory.forget()
            diagram.forget()
            posture.forget()
            addresses.forget()
            entra_logs.forget()

        return Services(
            platform=platform,
            directory=directory,
            library=library,
            github=github,
            pipeline=pipeline,
            requests=requests,
            diagram=diagram,
            costs=costs,
            posture=posture,
            addresses=addresses,
            notices=notices,
            agents=agents,
            prices=prices,
            entra_logs=entra_logs,
            teams=teams,
            ledger=ledger,
            spokes=spokes,
            static_dir=static_dir,
            **more,
        )

    if args.as_user:
        from azure.identity import AzureCliCredential

        header = encode_principal(Principal(args.as_user, "手元での確認", "", args.admin))
        return services(
            AzureCliCredential(tenant_id=platform.tenant_id),
            principal_header=lambda request: header,
        )

    from azure.identity import ManagedIdentityCredential

    # ID は、リソース ID で指定する。命名規則から決まるので、Terraform は ID を読みに行かずに済む。
    identity = {"resource_id": os.environ["ALZPORTAL_IDENTITY"]}
    return services(ManagedIdentityCredential(identity_config=identity))


def mail_sender(platform: config.Platform, credential: Any) -> Mail | None:
    """定期通知のメールの送り手。設定でオフのとき、送信の窓口がまだないときは None。"""
    endpoint = os.environ.get("ALZPORTAL_MAIL_ENDPOINT")
    sender = os.environ.get("ALZPORTAL_MAIL_SENDER")
    if not (platform.notifications.email and endpoint and sender):
        return None
    return Mail(endpoint, sender, credential)


def repo_paths() -> RepoPaths:
    return RepoPaths(Path(os.environ.get("ALZPORTAL_REPO") or find_repo_root()))


def notify(args: argparse.Namespace) -> int:
    """定期通知を 1 回実行する。`--test-mail` なら、試しのメールを 1 通だけ送る。"""
    services = build(args)
    if args.test_mail:
        if services.notices.mail is None:
            print("メールの送信は、設定でオフか、送信の窓口がありません。", file=sys.stderr)
            return 1
        name = services.platform.root_display_name
        text = f"{name} のポータルからの、試しのメールです（定期通知のジョブから送りました）。\n"
        print(
            services.notices.mail.send(
                Message(args.test_mail, f"【{name}】試しのメール", text, text)
            )
        )
        return 0
    result = services.notices.run("schedule")
    print(result)
    return 0


def port() -> int:
    return int(os.environ.get("PORT", "8000"))


def main() -> None:
    parser = argparse.ArgumentParser(prog="alzportal", description="セルフサービスポータル")
    parser.add_argument(
        "command", nargs="?", choices=["notify"], help="notify: 定期通知を 1 回実行する"
    )
    parser.add_argument("--test-mail", metavar="宛先", help="notify で、試しのメールだけを送る")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="見本のデータで起動する")
    mode.add_argument("--as", dest="as_user", metavar="ID", help="手元で、この人として表示する")
    parser.add_argument("--admin", action="store_true", help="--as の人を、基盤管理者として扱う")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    # 送ったリクエストの URL は、記録に残さない。リソースの ID や、1 回だけ使える符号が入る。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.command == "notify":
        sys.exit(notify(args))
    host = "127.0.0.1" if args.demo or args.as_user else "0.0.0.0"
    uvicorn.run(
        create_app(build(args)),
        host=host,
        port=port(),
        # 接続してきた相手のアドレスを、そのまま見る（auth.py の from_sign_in が使う）。
        # 転送元を書いたヘッダーで置き換えない。
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
