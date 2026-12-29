"""ポータルの単体テストの共通部品。Azure の代わりに、見本のデータ（alzportal.demo）が答える。"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from alzkit import config, dns, naming, release
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzportal import demo, demo_config, demo_personas
from alzportal.access import Access, Principals
from alzportal.accounts import Accounts
from alzportal.addresses import Addresses
from alzportal.agents.conversations import Agents
from alzportal.agents.evaluation import LastEvaluation
from alzportal.agents.foundry import Foundry
from alzportal.agents.tools import Tools
from alzportal.api.common import Services
from alzportal.app import REQUEST_MARK, create_app
from alzportal.costs import Costs
from alzportal.demo_agents import DemoFoundry
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_config import MAIL_ENDPOINT, MAIL_SENDER, PROFILE
from alzportal.demo_github import GITHUB_WEB, PACE, DemoGitHub, DemoVault
from alzportal.demo_personas import PERSONA_COOKIE
from alzportal.demo_teams import DemoGraph
from alzportal.diagram import Diagram
from alzportal.directory import Directory
from alzportal.documents import Library
from alzportal.entra_logs import EntraLogs
from alzportal.followups import Followups
from alzportal.forms import Forms
from alzportal.github import GitHubApp
from alzportal.ledger import Ledger
from alzportal.mail import Mail
from alzportal.notices import Notices
from alzportal.pipeline import Pipeline
from alzportal.posture import Posture
from alzportal.prices import Prices
from alzportal.records import Records
from alzportal.requests import Requests
from alzportal.spokes import Spokes
from alzportal.targets import Targets
from alzportal.teams import Teams
from alzportal.vault import SigningKey

PORTAL_URL = "https://portal.example.com"
TODAY = date(2026, 12, 18)
"""費用のテストでの「今日」。見本の費用は、日付から決まる。"""


@pytest.fixture
def platform(repo: RepoPaths) -> Platform:
    """見本と同じプロファイル。基盤の設定で選んだプロファイルによらない。"""
    return config.load(repo.config, profile=PROFILE)


@pytest.fixture
def azure(platform: Platform, repo: RepoPaths) -> DemoAzure:
    return DemoAzure(
        platform,
        config.load_hierarchy(repo.config),
        dns.shared_zone_names(repo.config, platform.primary_region.name),
    )


@pytest.fixture
def hub(platform: Platform, repo: RepoPaths) -> DemoGitHub:
    """GitHub の代わり。"""
    settings = config.read_yaml(repo.config / config.SETTINGS_FILE)
    return DemoGitHub(platform, config.load_stacks(repo.config), settings)


@pytest.fixture
def arm(azure: DemoAzure) -> ArmClient:
    return ArmClient(DemoCredential(), transport=azure.transport())


@pytest.fixture
def directory(platform: Platform, arm: ArmClient, hub: DemoGitHub) -> Directory:
    # 覚えておく時間を 0 にする。テストが時間を進めたら、すぐに Azure（の代わり）に聞き直す。
    return Directory(platform, arm, hub.definitions, remember=0)


@pytest.fixture
def later(hub: DemoGitHub) -> Callable[[float], None]:
    """見本のパイプラインの時計を、ジョブ何個分か進める。"""
    now = [time.time()]
    hub.clock = lambda: now[0]

    def advance(jobs: float) -> None:
        now[0] += jobs * PACE

    return advance


@pytest.fixture
def vault() -> DemoVault:
    """キーコンテナーの代わり。"""
    return DemoVault()


@pytest.fixture
def signing_key(platform: Platform, vault: DemoVault) -> SigningKey:
    uri = naming.portal(platform).vault_uri
    return SigningKey(uri, DemoCredential(), transport=vault.transport())


@pytest.fixture
def github(platform: Platform, hub: DemoGitHub, signing_key: SigningKey) -> GitHubApp:
    return GitHubApp(
        platform.github,
        signing_key,
        root_id=platform.root_id,
        portal_url=PORTAL_URL,
        web_url=GITHUB_WEB,
        transport=hub.transport(),
    )


@pytest.fixture
def table() -> demo.DemoTable:
    """ストレージのテーブルの代わり。"""
    return demo.DemoTable()


@pytest.fixture
def records(table: demo.DemoTable) -> Records:
    return Records(table.URL, "records", DemoCredential(), transport=table.transport())


@pytest.fixture
def pipeline(
    repo: RepoPaths, github: GitHubApp, records: Records, directory: Directory
) -> Pipeline:
    # 覚えておく時間を 0 にする。テストが時間を進めたら、すぐに GitHub（の代わり）に聞き直す。
    stacks = config.load_stacks(repo.config)
    return Pipeline(
        github, records, stacks, on_finish=directory.forget, remember=0, activity_remember=0
    )


@pytest.fixture
def diagram(
    repo: RepoPaths,
    platform: Platform,
    arm: ArmClient,
    hub: DemoGitHub,
    directory: Directory,
    pipeline: Pipeline,
    github: GitHubApp,
) -> Diagram:
    return Diagram(
        platform,
        config.load_hierarchy(repo.config),
        config.load_stacks(repo.config),
        arm,
        directory,
        hub.definitions,
        pipeline,
        github,
        # 覚えておく時間を 0 にする。テストが時間を進めたら、すぐに読み直す。
        remember=0,
    )


@pytest.fixture
def costs(
    platform: Platform,
    arm: ArmClient,
    records: Records,
    directory: Directory,
    hub: DemoGitHub,
) -> Costs:
    # 読み直しは、裏に回さず、その場で行う。
    return Costs(
        platform,
        arm,
        records,
        directory,
        hub.definitions,
        run=lambda task: task(),
        today=lambda: TODAY,
    )


@pytest.fixture
def posture(platform: Platform, arm: ArmClient, hub: DemoGitHub) -> Posture:
    # 基盤の設計で決めた、基盤全体の適用除外。見本の Azure にあるのは、このうちの custom-roles。
    return Posture(platform, arm, hub.definitions, designed=["custom-roles"], remember=0)


@pytest.fixture
def addresses(platform: Platform, arm: ArmClient, directory: Directory) -> Addresses:
    return Addresses(platform, arm, directory, remember=0)


@pytest.fixture
def notices(
    repo: RepoPaths,
    platform: Platform,
    arm: ArmClient,
    azure: DemoAzure,
    directory: Directory,
    posture: Posture,
    records: Records,
    hub: DemoGitHub,
) -> Notices:
    """定期通知。見本と同じく、メールはオン。送ったメールは `azure.mails` に残る。"""
    mail = Mail(
        MAIL_ENDPOINT,
        MAIL_SENDER,
        DemoCredential(),
        transport=azure.transport(),
        interval=0,
    )
    shown = demo_config.demo_platform(platform)
    return Notices(
        shown,
        directory,
        posture,
        records,
        hub.definitions,
        portal_url=PORTAL_URL,
        mail=mail,
        followups=Followups(shown, arm),
    )


@pytest.fixture
def forms(repo: RepoPaths, platform: Platform, hub: DemoGitHub) -> Forms:
    # 作るアカウントのドメインは、見本の人と同じ（example.com）。
    return Forms(
        repo, demo_config.demo_platform(platform), teams=hub.teams, landing_zones=hub.definitions
    )


@pytest.fixture
def graph(platform: Platform, hub: DemoGitHub) -> DemoGraph:
    """Microsoft Graph の代わり。チームのグループ、人、アプリの登録。"""
    return DemoGraph(platform, hub.teams)


@pytest.fixture
def teams(platform: Platform, graph: DemoGraph, hub: DemoGitHub, records: Records) -> Teams:
    # 覚えておく時間を 0 にする。見本の Graph を変えたら、すぐに聞き直す。
    client = GraphClient(DemoCredential(), transport=graph.transport())
    return Teams(
        platform, client, hub.teams, hub.definitions, records, remember=0, sleep=lambda _: None
    )


@pytest.fixture
def prices(platform: Platform, arm: ArmClient, directory: Directory, azure: DemoAzure) -> Prices:
    return Prices(platform, arm, directory.all, transport=azure.transport())


@pytest.fixture
def entra_logs(repo: RepoPaths, platform: Platform, arm: ArmClient) -> EntraLogs:
    return EntraLogs(platform, arm, config.load_logging(repo.config).entra_id_logs, remember=0)


@pytest.fixture
def spokes(platform: Platform, arm: ArmClient, directory: Directory) -> Spokes:
    return Spokes(platform, arm, directory)


@pytest.fixture
def requests(
    github: GitHubApp,
    records: Records,
    forms: Forms,
    addresses: Addresses,
    directory: Directory,
    prices: Prices,
    teams: Teams,
    graph: DemoGraph,
    platform: Platform,
    arm: ArmClient,
    posture: Posture,
    spokes: Spokes,
) -> Requests:
    # 覚えておく時間を 0 にする。テストが時間を進めたら、すぐに GitHub（の代わり）に聞き直す。
    graph_client = GraphClient(DemoCredential(), transport=graph.transport())
    return Requests(
        github,
        records,
        forms,
        PORTAL_URL,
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
            Principals(graph_client, remember=0),
            posture.benchmark,
        ),
        remember=0,
    )


@pytest.fixture
def agent_settings(repo: RepoPaths) -> config.Agents:
    return config.load_agents(repo.config)


@pytest.fixture
def foundry(platform: Platform, agent_settings: config.Agents, azure: DemoAzure) -> DemoFoundry:
    """Foundry の代わり。ログの検索と、モデルの一覧にも答える（見本の Azure から呼ぶ）。"""
    fake = DemoFoundry(platform, agent_settings)
    azure.foundry = fake
    return fake


@pytest.fixture
def tools(
    repo: RepoPaths,
    platform: Platform,
    arm: ArmClient,
    library: Library,
    directory: Directory,
    requests: Requests,
    posture: Posture,
    costs: Costs,
    notices: Notices,
    addresses: Addresses,
    github: GitHubApp,
    pipeline: Pipeline,
    records: Records,
    ledger: Ledger,
    prices: Prices,
) -> Tools:
    return Tools(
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


@pytest.fixture
def ledger(
    platform: Platform,
    directory: Directory,
    addresses: Addresses,
    requests: Requests,
    posture: Posture,
    graph: DemoGraph,
) -> Ledger:
    people = Principals(GraphClient(DemoCredential(), transport=graph.transport()))
    return Ledger(
        platform,
        directory,
        addresses.allocations,
        requests.approved,
        directory.graph,
        posture.platform_exemptions,
        posture.policy_titles,
        access=Access(platform, directory, directory.graph, people.describe).ledger,
    )


@pytest.fixture
def agents(
    platform: Platform,
    agent_settings: config.Agents,
    directory: Directory,
    tools: Tools,
    foundry: DemoFoundry,
    azure: DemoAzure,
    records: Records,
    arm: ArmClient,
) -> Agents:
    endpoint = naming.portal(platform).foundry_endpoint
    return Agents(
        platform,
        agent_settings,
        directory=directory,
        tools=tools,
        foundry=Foundry(endpoint, DemoCredential(), transport=foundry.transport()),
        records=records,
        arm=arm,
        evaluation=LastEvaluation(
            release.evaluation_url(platform),
            DemoCredential(),
            transport=azure.transport(),
        ).get,
    )


@pytest.fixture(scope="session")
def library() -> Library:
    return Library(RepoPaths(Path(__file__).resolve().parents[3]))


@pytest.fixture
def screens(tmp_path: Path) -> Path:
    """ビルド済みの画面の代わり。"""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>画面</title>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log('画面')", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return tmp_path


@pytest.fixture
def services(
    platform: Platform,
    azure: DemoAzure,
    directory: Directory,
    library: Library,
    github: GitHubApp,
    pipeline: Pipeline,
    requests: Requests,
    diagram: Diagram,
    costs: Costs,
    posture: Posture,
    addresses: Addresses,
    notices: Notices,
    agents: Agents,
    prices: Prices,
    entra_logs: EntraLogs,
    teams: Teams,
    ledger: Ledger,
    spokes: Spokes,
    graph: DemoGraph,
    hub: DemoGitHub,
    vault: DemoVault,
    table: demo.DemoTable,
    screens: Path,
) -> Services:
    """見本のデータでの起動と同じ組み立て。"""

    def forget() -> None:
        directory.forget()
        diagram.forget()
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
        static_dir=screens,
        principal_header=demo_personas.principal_header,
        demo=demo.Demo(azure, hub, vault, table, forget, notices, graph=graph),
    )


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), headers={REQUEST_MARK: "1"})


def sign_in(client: TestClient, persona: str) -> TestClient:
    """見本の人に切り替える。"""
    client.cookies.set(PERSONA_COOKIE, persona)
    return client
