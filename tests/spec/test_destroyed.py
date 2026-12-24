"""基盤を削除した後の仕様。残っているものがないことを確かめる。

    uv run pytest tests/spec/test_destroyed.py --live --after-destroy [--everything]

`--everything` は、ふだんは残すもの（ログの書き出し先、チームのグループとアプリの登録）も消した後。
常設部分（state の置き場所、CI 用の ID、最上位の管理グループ）は残る。
それは test_bootstrap.py が確かめる。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import defender_checks
import pytest
import subscription_checks

from alzkit import amba, ci, config, leftovers, naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzkit.credential import default_credential
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths

PATHS = RepoPaths(Path(__file__).resolve().parents[2])

pytestmark = pytest.mark.after_destroy

AUTHORIZATION = "/providers/Microsoft.Authorization"
GROUP_TYPE = "microsoft.management/managementgroups"


@pytest.mark.req("FR-CICD-09")
@pytest.mark.parametrize("hierarchy_key", ["root", "canary"])
def test_no_management_group_is_left_under_the_top(
    hierarchy_key: str,
    hierarchies: dict[str, dict[str, Any]],
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    top_id = hierarchies[hierarchy_key]["top_id"]

    def check() -> None:
        left = [item["name"] for item in descendants(top_id) if item["type"].lower() == GROUP_TYPE]
        assert left == []

    eventually(check)


@pytest.mark.req("FR-CICD-09", "FR-GOV-05")
def test_platform_subscriptions_return_to_the_top_group(
    platform: Platform,
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    """基盤用サブスクリプションが、最上位の管理グループの直下に戻っていること（階層の外に出ない）。"""
    root = naming.management_group_ids(platform)["root"]
    expected = {value.lower(): root for value in platform.subscriptions.values()}

    def check() -> None:
        live = {
            item["name"].lower(): item["properties"]["parent"]["id"].rsplit("/", 1)[-1].lower()
            for item in descendants(root)
            if item["type"].lower() != GROUP_TYPE
        }
        assert {key: live.get(key) for key in expected} == expected

    eventually(check)


@pytest.mark.req("FR-CICD-09")
@pytest.mark.parametrize("hierarchy_key", ["root", "canary"])
@pytest.mark.parametrize(
    ("kind", "api_version"),
    [
        ("policyAssignments", "2024-04-01"),
        ("policySetDefinitions", "2023-04-01"),
        ("policyDefinitions", "2023-04-01"),
    ],
)
def test_no_policy_is_left_on_the_top_group(
    hierarchy_key: str,
    kind: str,
    api_version: str,
    arm: ArmClient,
    hierarchies: dict[str, dict[str, Any]],
) -> None:
    """最上位の管理グループに、基盤のポリシー（割り当て、独自の定義）が残っていないこと。"""
    top = hierarchies[hierarchy_key]["top_resource_id"]
    left = [
        item["name"]
        for item in arm.list(
            f"{top}{AUTHORIZATION}/{kind}", api_version, **{"$filter": "atExactScope()"}
        )
        # 組み込みの定義は、どのスコープの一覧にも出てくる。
        if item["id"].lower().startswith(top.lower() + "/")
    ]

    assert left == []


@pytest.mark.req("FR-CICD-09")
def test_no_platform_resource_group_is_left(
    arm: ArmClient, platform: Platform, eventually: Callable[..., Any]
) -> None:
    """基盤のリソースグループ（ログの保存先、ネットワーク、DNS）が残っていないこと。"""
    resources = naming.platform_resources(platform)
    groups = [
        resources["logs_resource_group_id"],
        resources["dns_resource_group_id"],
        *(region["resource_group_id"] for region in resources["network_regions"].values()),
    ]

    def check() -> None:
        left = [group for group in groups if arm.get_or_none(group, "2021-04-01") is not None]
        assert left == []

    eventually(check)


@pytest.fixture
def everything(request: pytest.FixtureRequest) -> bool:
    return bool(request.config.getoption("--everything"))


@pytest.mark.req("FR-CICD-09", "FR-MGT-02")
def test_log_archive_is_deleted_only_when_asked(
    arm: ArmClient, platform: Platform, everything: bool, eventually: Callable[..., Any]
) -> None:
    """ログの書き出し先は、ふだんの削除では残っていて、残すものも消したときは、なくなっていること。

    保持の設定をロックした後は、だれにも消せないので、残っていてよい（ADR-0042）。
    """
    group = naming.platform_resources(platform)["log_archive_resource_group_id"]
    if not everything:
        # 前に消していれば（state にもない）、残っていないのが正しい。
        kept = ci.deployed(platform, default_credential(platform.tenant_id), "log-archive")
        assert (arm.get_or_none(group, "2021-04-01") is not None) == kept
        return
    _, locked = leftovers.before(arm, platform, "log-archive")
    if locked:
        pytest.skip("ログの書き出し先は、保持の設定をロックしてあるので残る")

    def check() -> None:
        assert arm.get_or_none(group, "2021-04-01") is None

    eventually(check)


@pytest.mark.req("FR-CICD-09", "FR-IAM-07")
def test_no_team_is_left_when_everything_is_deleted(
    graph: GraphClient, platform: Platform, everything: bool, eventually: Callable[..., Any]
) -> None:
    """残すものも消したときは、チームのグループとアプリの登録が残っていないこと。"""
    if not everything:
        pytest.skip("ふだんの削除では、チームは残る")
    teams = config.read_teams(PATHS.config)
    groups = [naming.team_group_name(platform, team) for team in teams]
    applications = [
        naming.application_unique_name(platform, team, application["name"])
        for team, definition in teams.items()
        for application in definition.get("applications", [])
    ]

    def check() -> None:
        left = [
            name
            for kind, names in (("groups", groups), ("applications", applications))
            for name in names
            if graph.get_or_none(f"/{kind}(uniqueName='{name}')", **{"$select": "id"}) is not None
        ]
        assert left == []

    eventually(check)


@pytest.mark.req("FR-CICD-09", "FR-SEC-02", "FR-VND-07")
def test_nothing_is_left_that_terraform_does_not_delete(arm: ArmClient, platform: Platform) -> None:
    """Defender が自分で作ったものと、払い出しの名前のタグが、残っていないこと。"""
    definitions = config.read_landing_zone_files(PATHS.config)
    targets = [("management", ""), ("connectivity", "")]
    targets += [(ci.LANDING_ZONES_STACK, name) for name in definitions]
    left = [
        step.description
        for stack, name in targets
        for step in leftovers.after(arm, platform, stack, name, definitions)
    ]
    assert left == []


@pytest.mark.req("FR-CICD-09", "FR-NET-13")
def test_no_hub_flow_log_is_left(arm: ArmClient, platform: Platform) -> None:
    """ハブのフローログが残っていないこと。Network Watcher は Azure のものなので、残ってよい。"""
    resources = naming.platform_resources(platform)
    flow_logs = [
        naming.flow_log_id(region["hub_virtual_network_id"], name)
        for name, region in resources["network_regions"].items()
    ]
    assert [item for item in flow_logs if arm.get_or_none(item, "2026-03-01") is not None] == []


@pytest.mark.req("FR-CICD-09", "FR-MGT-03")
def test_no_amba_alert_rule_is_left(
    arm: ArmClient, platform: Platform, eventually: Callable[..., Any]
) -> None:
    """AMBA のポリシーが作ったアラートのルールが、どのサブスクリプションにも残っていないこと。

    利用者のリソースグループに置かれたものは、スタックを消しても残るので、パイプラインが消す（ADR-0044）。
    """

    def check() -> None:
        assert amba.rules(arm, platform) == []

    eventually(check)


@pytest.mark.req("FR-CICD-09")
def test_no_budget_is_left(arm: ArmClient, platform: Platform) -> None:
    """基盤用サブスクリプションに、基盤の予算が残っていないこと。"""
    resources = naming.platform_resources(platform)
    left = [
        budget_id
        for budget_id in resources["budget_ids"].values()
        if arm.get_or_none(budget_id, "2023-11-01") is not None
    ]

    assert left == []


@pytest.mark.req("FR-CICD-09", "FR-SEC-02")
def test_no_defender_setting_is_left(arm: ArmClient, platform: Platform) -> None:
    """基盤用サブスクリプションで、有料のプランが無料の段階に戻り、通知先の設定が消えていること。"""
    left = {
        name: [
            *sorted(defender_checks.paid_plans(arm, subscription_id)),
            *(["通知先"] if defender_checks.contact_emails(arm, subscription_id) else []),
        ]
        for name, subscription_id in platform.subscriptions.items()
    }
    assert {name: found for name, found in left.items() if found} == {}


@pytest.mark.req("FR-CICD-09", "FR-VND-07")
def test_no_subscription_setting_is_left(
    arm: ArmClient,
    platform: Platform,
    landing_zone_subscriptions: dict[str, str],
    eventually: Callable[..., Any],
) -> None:
    """アクティビティログを送る設定と、サービス正常性の通知が、どのサブスクリプションにも残っていないこと。

    基盤用と、払い出したものの両方を確かめる。
    """
    subscriptions = {**landing_zone_subscriptions, **platform.subscriptions}

    def check() -> None:
        left = {
            name: subscription_checks.leftovers(arm, platform, subscription_id)
            for name, subscription_id in subscriptions.items()
        }
        assert {name: found for name, found in left.items() if found} == {}

    eventually(check, timeout=subscription_checks.SETTLES_WITHIN, interval=60)


@pytest.mark.req("FR-CICD-09", "FR-VND-07")
def test_nothing_made_for_a_landing_zone_is_left(
    platform: Platform,
    landing_zone_subscriptions: dict[str, str],
    landing_zone_leftovers: Callable[[str], list[str]],
    descendants: Callable[[str], list[dict[str, Any]]],
    eventually: Callable[..., Any],
) -> None:
    """払い出しのために作ったもの（ネットワーク、予算、Defender の設定）が残っていないこと。

    サブスクリプションそのものは消さない。最上位の管理グループの直下に戻る。
    """
    root = naming.management_group_ids(platform)["root"]

    def check() -> None:
        parents = {
            item["name"].lower(): item["properties"]["parent"]["id"].rsplit("/", 1)[-1].lower()
            for item in descendants(root)
            if item["type"].lower() != GROUP_TYPE
        }
        for name, subscription_id in landing_zone_subscriptions.items():
            assert landing_zone_leftovers(name) == [], name
            assert parents.get(subscription_id.lower()) == root, name

    eventually(check)
