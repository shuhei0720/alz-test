"""構成図。Azure の実際の構成に、設定と、パイプラインの実行状況を重ねる。"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit import config, naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.api.common import Services
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DRIFTED_STACK, DemoGitHub
from alzportal.demo_personas import BY_KEY
from alzportal.diagram import (
    CONNECTED,
    MISSING,
    OK,
    PENDING,
    Diagram,
    _levels,
    _reasons,
    _region_roles,
    _unfinished_reasons,
)
from alzportal.directory import Directory
from alzportal.pipeline import (
    DEPLOY,
    DEPLOYING,
    DESTROY,
    DESTROYING,
    DRIFTED,
    FAILED,
    Activity,
    Pipeline,
)
from tests.unit.portal.conftest import sign_in

pytestmark = pytest.mark.req("FR-PRT-20")

TANAKA = BY_KEY["tanaka"].principal
SATO = BY_KEY["sato"].principal
YAMADA = BY_KEY["yamada"].principal
SALES, DATA, RECRUIT = (
    LANDING_ZONES[name] for name in ("sales-portal", "data-lab", "recruit-site")
)


@pytest.fixture(autouse=True)
def ready(services: Services) -> None:
    """見本のデータでの起動と同じに、つないでおく。初期設定は済んでいて、基盤がある。"""


class Shown:
    """1 人に見せた構成図を、テストが読みやすい形にしたもの。"""

    def __init__(self, found: dict[str, Any]) -> None:
        self.found = found
        self.elements = {element["id"]: element for element in found["elements"]}
        self._views = {view["key"]: view["nodes"] for view in found["views"]}

    def names(self, view: str, under: str = "") -> list[str]:
        """この切り口で、`under`（要素の名前。空なら、いちばん上）のすぐ下にある要素の名前。"""
        parents = {"": ""} | {e["name"]: e["id"] for e in self.elements.values()}
        nodes = [node for node in self._views[view] if node["parent"] == parents[under]]
        return [self.elements[node["id"]]["name"] for node in nodes]

    def one(self, name: str, kind: str = "") -> dict[str, Any]:
        found = [e for e in self.elements.values() if e["name"] == name and kind in ("", e["kind"])]
        assert len(found) == 1, f"{name} が {len(found)} 個ある"
        return found[0]

    def link(self, view: str, name: str, kind: str = "") -> str:
        wanted = self.one(name, kind)["id"]
        return next(node["link"] for node in self._views[view] if node["id"] == wanted)

    def states(self, stack: str) -> set[str]:
        """このスタックが作る要素の状態。"""
        return {e["state"] for e in self.elements.values() if e["stack"] == stack}

    def facts(self, name: str, kind: str = "") -> dict[str, str]:
        return dict(self.one(name, kind)["facts"])


def see(diagram: Diagram, who: Any = TANAKA) -> Shown:
    return Shown(diagram.view(who))


# --- 3 つの切り口 -----------------------------------------------------------


def test_hierarchy_puts_subscriptions_and_main_resources_where_they_are(
    diagram: Diagram, platform: Platform
) -> None:
    shown = see(diagram)

    assert shown.names("hierarchy") == [platform.root_display_name]
    assert shown.names("hierarchy", platform.root_display_name) == [
        "Platform",
        "Landing zones",
        "Sandbox",
        "Decommissioned",
    ]
    assert shown.names("hierarchy", "Connectivity") == ["接続用"]
    assert set(shown.names("hierarchy", "Corp")) == {SALES["display_name"], DATA["display_name"]}
    assert shown.names("hierarchy", "Online") == [RECRUIT["display_name"]]
    # 主なリソースは、それがあるサブスクリプションの下。
    hubs = [
        f"vnet-{platform.root_id}-hub-{region.short_name}" for region in platform.regions.values()
    ]
    assert shown.names("hierarchy", "接続用") == ["ネットワークの管理", "名前の解決", *hubs]
    assert shown.names("hierarchy", "管理用") == ["運用ログの保存先"]
    assert shown.facts("Corp")["割り当てたポリシー"] == "5 件"


def test_network_shows_which_spokes_reach_which_hub(diagram: Diagram, platform: Platform) -> None:
    shown = see(diagram)
    east, west = (f"vnet-{platform.root_id}-hub-{short}" for short in ("jpe", "jpw"))

    assert shown.names("network") == ["共有", "japaneast", "japanwest"]
    assert shown.names("network", "共有") == ["ネットワークの管理", "名前の解決"]
    # corp のスポークは、同じリージョンのハブにつながる。online のスポークは、つながない。
    assert shown.names("network", "japaneast") == [east, RECRUIT["display_name"]]
    assert shown.names("network", east) == [SALES["display_name"]]
    assert shown.names("network", west) == [DATA["display_name"]]
    assert shown.link("network", SALES["display_name"], "spoke") == CONNECTED
    assert shown.link("network", RECRUIT["display_name"], "spoke") == ""

    spoke = shown.facts(SALES["display_name"], "spoke")
    assert spoke["つながっている VNet"] == east
    assert (spoke["サブネット"], spoke["リージョン"]) == ("2 個", "japaneast")
    # ハブのアドレスは、リージョンの範囲の先頭。
    space = ipaddress.ip_network(platform.regions["japaneast"].address_space)
    first = str(next(space.subnets(new_prefix=22)))
    assert shown.one(east)["detail"] == shown.facts(east)["アドレスの範囲"] == first
    assert shown.one("名前の解決")["detail"] == "58 個のゾーン"


def test_spoke_that_is_not_connected_yet_is_drawn_as_waiting(
    diagram: Diagram, azure: DemoAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [row | {"peerings": []} for row in azure.network()]
    monkeypatch.setattr(azure, "network", lambda: rows)

    shown = see(diagram)

    assert shown.link("network", SALES["display_name"], "spoke") == PENDING
    assert shown.facts(SALES["display_name"], "spoke")["つながっている VNet"] == "なし"


def test_stacks_list_what_each_one_builds_in_pipeline_order(
    diagram: Diagram, repo: RepoPaths
) -> None:
    shown = see(diagram)
    stacks = [stack.name for stack in config.load_stacks(repo.config) if stack.layer != "portal"]

    assert shown.names("stacks") == stacks
    assert shown.names("stacks", "management") == ["運用ログの保存先"]
    assert shown.names("stacks", "policy") == ["ポリシーの割り当て"]
    assert shown.one("ポリシーの割り当て")["detail"] == "93 件"
    # 払い出しのスタックは、払い出しごと。
    assert shown.names("stacks", "landing-zones") == [
        DATA["display_name"],
        RECRUIT["display_name"],
        SALES["display_name"],
    ]
    made = [shown.elements[node["id"]] for node in shown.found["views"][2]["nodes"]]
    assert {e["kind"] for e in made if e["item"] == "sales-portal"} == {
        "landing-zone",
        "subscription",
        "spoke",
    }
    # 検証用の階層は、ポータルから読めない。何も起きていなければ、状態を出さない。
    assert shown.one("management-groups-canary")["state"] == ""


# --- だれに、何を見せるか ---------------------------------------------------


@pytest.mark.req("FR-PRT-25")
def test_person_sees_the_shared_parts_and_their_own_subscriptions(diagram: Diagram) -> None:
    shown = see(diagram, SATO)

    assert set(shown.names("hierarchy", "Corp")) == {SALES["display_name"], DATA["display_name"]}
    assert shown.names("hierarchy", "Online") == []
    assert RECRUIT["display_name"] not in shown.names("network", "japaneast")
    # 基盤の共有部分は見える。ただし、基盤用のサブスクリプションの ID は、出さない。
    assert shown.one("vnet-alz-hub-jpe")["state"] == OK
    assert "サブスクリプション ID" not in shown.facts("接続用")
    assert shown.facts(SALES["display_name"], "subscription")["あなたの権限"] == "所有者"
    # 申請に進めるのは、申請できる権限を持つ払い出しだけ。
    assert shown.one(SALES["display_name"], "subscription")["landing_zone"] == "sales-portal"
    assert shown.one(DATA["display_name"], "subscription")["landing_zone"] == ""

    nobody = see(diagram, YAMADA)
    assert nobody.names("hierarchy", "Corp") == nobody.names("hierarchy", "Online") == []
    assert nobody.names("stacks", "landing-zones") == []
    assert nobody.one("landing-zones")["state"] == ""


@pytest.mark.req("FR-PRT-25")
def test_admin_sees_everything_with_the_details(diagram: Diagram, platform: Platform) -> None:
    shown = see(diagram)

    assert shown.facts("接続用")["サブスクリプション ID"] == platform.subscriptions["connectivity"]
    assert shown.facts(RECRUIT["display_name"], "subscription")["あなたの権限"] == "基盤管理者"


def test_things_outside_the_configuration_are_shown_as_they_are(
    diagram: Diagram,
    azure: DemoAzure,
    platform: Platform,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corp = naming.child_management_group_id(platform.root_id, "corp")
    groups = [*azure.management_groups(), {"name": "lab", "display_name": "Lab", "parent": corp}]
    extra = {
        "id": "aaaaaaaa-0000-4000-8000-00000000000f",
        "name": "だれかが作ったもの",
        "state": "Enabled",
        "groups": [{"name": "lab", "displayName": "Lab"}, *azure._chain("corp")],
    }
    subscriptions = [*azure.subscriptions(), extra]
    monkeypatch.setattr(azure, "management_groups", lambda: groups)
    monkeypatch.setattr(azure, "subscriptions", lambda: subscriptions)

    shown = see(diagram)

    assert "Lab" in shown.names("hierarchy", "Corp")
    assert shown.facts("Lab")["設定"] == "設定にない管理グループ"
    assert shown.names("hierarchy", "Lab") == ["だれかが作ったもの"]
    assert shown.one("だれかが作ったもの")["state"] == OK


# --- 状態 -------------------------------------------------------------------


@pytest.mark.req("FR-PRT-21")
def test_nothing_is_deployed_when_the_platform_is_not_built(
    diagram: Diagram, azure: DemoAzure, platform: Platform
) -> None:
    azure.state = "none"

    shown = see(diagram)

    for stack in ("management-groups", "management", "connectivity", "policy"):
        assert shown.states(stack) == {MISSING}, stack
    assert shown.one("Platform")["reason"] == "設定にありますが、Azure にありません。"
    # 最上位の管理グループは、常設部分。払い出したサブスクリプションは、その直下に戻っている。
    assert shown.one(platform.root_display_name)["state"] == OK
    subscription = shown.one(SALES["display_name"], "subscription")
    assert (subscription["state"], subscription["reason"]) == (
        MISSING,
        "まだ、この管理グループに置かれていません。",
    )
    assert (shown.found["active"], shown.found["refresh"]) == (False, 60)


@pytest.mark.req("FR-PRT-21", "FR-PRT-23")
def test_deploy_is_followed_stack_by_stack(
    diagram: Diagram,
    azure: DemoAzure,
    pipeline: Pipeline,
    repo: RepoPaths,
    later: Callable[[float], None],
) -> None:
    azure.state = "none"
    names = [stack.name for stack in config.load_stacks(repo.config) if stack.layer != "portal"]
    pipeline.start(TANAKA, DEPLOY)

    # 管理グループのスタックの apply が動いている。その手前のスタックは、もう終わっている。
    later(1 + 3 * names.index("management-groups") + 1.5)
    shown = see(diagram)
    assert shown.states("management-groups") == {DEPLOYING}
    assert shown.states("connectivity") == {MISSING}
    group = shown.one("Platform")
    started = pipeline.runs()[0].started
    assert (group["reason"], group["since"]) == ("変更の反映が、動いています。", started)
    # 動いている間は、短い間隔で読み直させる。
    assert shown.found["active"] is True and shown.found["refresh"] < 60
    # 実行のページは、基盤管理者にだけ出す。
    assert group["url"] and see(diagram, SATO).one("Platform")["url"] == ""

    # apply が終われば、できている。次のスタックは、まだ。
    later(1)
    shown = see(diagram)
    assert shown.states("management-groups") == {OK}
    assert shown.names("hierarchy", "Connectivity") == ["接続用"]
    assert shown.states("management") == {MISSING}

    later(100)
    shown = see(diagram)
    assert {e["state"] for e in shown.elements.values()} == {OK, ""}
    assert shown.found["active"] is False


@pytest.mark.req("FR-PRT-21")
def test_destroy_is_followed_from_the_bottom(
    diagram: Diagram, pipeline: Pipeline, later: Callable[[float], None]
) -> None:
    pipeline.start(TANAKA, DESTROY, "alz")

    later(1.5)
    shown = see(diagram)
    assert shown.states("landing-zones") == {DESTROYING}
    assert shown.one("landing-zones")["state"] == DESTROYING
    assert shown.states("connectivity") == {OK}

    # 消えたものは「未デプロイ」。次に消すスタックが「削除中」。
    later(3)
    shown = see(diagram)
    assert shown.states("landing-zones") == {MISSING}
    assert shown.states("policy") == {DESTROYING}


@pytest.mark.req("FR-PRT-21")
def test_difference_found_by_the_daily_check_is_marked(diagram: Diagram) -> None:
    shown = see(diagram)

    workspace = shown.one("運用ログの保存先")
    assert (workspace["state"], shown.one(DRIFTED_STACK)["state"]) == (DRIFTED, DRIFTED)
    assert workspace["reason"] == "設定と実環境に、まだ反映されていない差分があります。"
    assert shown.states("connectivity") == {OK}


@pytest.mark.req("FR-PRT-21")
def test_failure_is_marked_on_what_the_stack_builds(
    diagram: Diagram,
    pipeline: Pipeline,
    azure: DemoAzure,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = pipeline.runs()[0]
    failed = {
        ("connectivity", ""): Activity(FAILED, run),
        ("policy-canary", ""): Activity(FAILED, run),
    }
    monkeypatch.setattr(pipeline, "activity", lambda: (failed, False))

    shown = see(diagram)

    assert shown.states("connectivity") == {FAILED}
    assert shown.one("vnet-alz-hub-jpe")["reason"] == "最後の実行が、失敗しました。"
    # 作るものを読めないスタックも、失敗は出す。
    assert shown.one("policy-canary")["state"] == FAILED
    assert shown.states("management") == {OK}


@pytest.mark.req("FR-PRT-21")
@pytest.mark.parametrize(
    ("azure_state", "state", "reason"),
    [
        ("Creating", DEPLOYING, "Azure で、作成か変更が進んでいます。"),
        ("Updating", DEPLOYING, "Azure で、作成か変更が進んでいます。"),
        ("Deleting", DESTROYING, "Azure で、削除が進んでいます。"),
        ("Failed", FAILED, "Azure での作成か変更が、失敗したままになっています。"),
    ],
)
def test_what_azure_has_not_finished_is_not_shown_as_healthy(
    diagram: Diagram,
    pipeline: Pipeline,
    azure: DemoAzure,
    monkeypatch: pytest.MonkeyPatch,
    azure_state: str,
    state: str,
    reason: str,
) -> None:
    """パイプラインが何も報告していなくても（GitHub に聞けない間も）、作りかけは正常と出さない。"""
    monkeypatch.setattr(pipeline, "activity", lambda: ({}, False))
    rows = [
        row | {"state": azure_state} if "hub-jpw" in row["id"] else row for row in azure.network()
    ]
    monkeypatch.setattr(azure, "network", lambda: rows)

    shown = see(diagram)

    west = shown.one("vnet-alz-hub-jpw")
    assert (west["state"], west["reason"]) == (state, reason)
    assert shown.one("vnet-alz-hub-jpe")["state"] == OK


def test_diagram_is_drawn_without_github(diagram: Diagram, hub: DemoGitHub, github: Any) -> None:
    """GitHub App がまだなくても、Azure にあるものは見せる。状態は、Azure のものだけで決める。"""
    hub.installed = False
    github.forget()

    shown = see(diagram)

    assert shown.found["pipeline"] is False
    assert {e["state"] for e in shown.elements.values()} == {OK, ""}


def test_api_answers_for_the_person_who_asks(client: TestClient) -> None:
    found = sign_in(client, "suzuki").get("/api/diagram").json()

    shown = Shown(found)
    assert [view["key"] for view in found["views"]] == ["hierarchy", "network", "stacks"]
    assert shown.names("hierarchy", "Online") == [RECRUIT["display_name"]]
    assert shown.names("hierarchy", "Corp") == []
    assert all(element["url"] == "" for element in found["elements"])


# --- 英語（ADR-0048） ---------------------------------------------------------

JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def test_diagram_is_described_in_the_language_of_the_screen(client: TestClient) -> None:
    found = sign_in(client, "tanaka").get("/api/diagram", headers={"Accept-Language": "en"}).json()

    shown = Shown(found)
    assert [view["title"] for view in found["views"]] == ["Hierarchy", "Network", "Stacks"]
    # 情報の見出しは、すべて英語。値のうち、設定と Azure にある名前は、そのまま。
    labels = {label for element in found["elements"] for label, _ in element["facts"]}
    assert labels and not [label for label in labels if JAPANESE.search(label)]
    assert shown.names("network") == ["Shared", "japaneast", "japanwest"]
    assert shown.names("network", "Shared") == ["Network management", "Name resolution"]
    assert shown.one("Name resolution")["detail"] == "58 zones"
    assert shown.one("Policy assignments")["detail"] == "93"
    assert shown.facts("Corp")["Policy assignments"] == "5"
    assert shown.facts(SALES["display_name"], "spoke")["Subnets"] == "2"
    sales = shown.facts(SALES["display_name"], "subscription")
    assert (sales["Type"], sales["Landing zone"], sales["Your access"]) == (
        "Landing zone subscription",
        "sales-portal",
        "Platform administrator",
    )
    assert shown.one(SALES["display_name"], "subscription")["detail"] == "Landing zone"
    stacks = [element["detail"] for element in found["elements"] if element["kind"] == "stack"]
    assert stacks[:4] == ["1st", "2nd", "3rd", "4th"]


def test_reasons_follow_the_language_of_the_screen(diagram: Diagram, azure: DemoAzure) -> None:
    azure.state = "none"

    with i18n.using("en"):
        shown = see(diagram)

    assert shown.one("Platform")["reason"] == "In the configuration, but not in Azure."
    subscription = shown.one(SALES["display_name"], "subscription")
    assert subscription["reason"] == "Not placed in this management group yet."


def test_every_state_and_label_has_both_languages() -> None:
    for table in (_reasons, _unfinished_reasons, _region_roles, _levels):
        keys = []
        for language in i18n.LANGUAGES:
            with i18n.using(language):
                keys.append(set(table()))
        assert keys[0] == keys[1], table.__name__
    assert set(_reasons()) == {DESTROYING, DEPLOYING, FAILED, DRIFTED, MISSING}


def test_remembered_diagram_is_labelled_in_each_language(
    repo: RepoPaths,
    platform: Platform,
    azure: DemoAzure,
    directory: Directory,
    pipeline: Pipeline,
    github: Any,
    hub: DemoGitHub,
) -> None:
    """Azure から読んだものを覚えている間も、呼び名は、見る人の言語で付ける。"""
    reads: list[str] = []
    inner = azure.transport()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/providers/Microsoft.ResourceGraph/resources":
            reads.append(request.content.decode())
        return inner.handle_request(request)

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handle))
    remembered = Diagram(
        platform,
        config.load_hierarchy(repo.config),
        config.load_stacks(repo.config),
        arm,
        directory,
        hub.definitions,
        pipeline,
        github,
        remember=600,
    )
    connectivity = f"/subscriptions/{platform.subscriptions['connectivity']}".lower()

    japanese = see(remembered)
    read = len(reads)
    with i18n.using("en"):
        english = see(remembered)
    again = see(remembered)

    # 2 回目からは、覚えている Azure の構成を使う（読み直さない）。
    assert read > 0
    assert len(reads) == read
    assert japanese.elements[connectivity]["name"] == "接続用"
    assert english.elements[connectivity]["name"] == "Connectivity"
    assert again.elements[connectivity]["name"] == "接続用"
    assert japanese.elements[connectivity]["detail"] == "基盤用"
    assert english.elements[connectivity]["detail"] == "Platform"
    assert [view["title"] for view in english.found["views"]] == ["Hierarchy", "Network", "Stacks"]
    assert [view["title"] for view in again.found["views"]] == ["階層", "ネットワーク", "スタック"]
