"""実環境テスト。デプロイ後の Azure が仕様を満たすかを、ARM を直接読んで確認する。

    uv run pytest tests/spec --live

- `--live` を付けないと全テストをスキップする（誤って実環境に接続しないため）。
- 認証は alzkit.credential（CI では GitHub Actions の OIDC、手元では az login）。
- 読み取りしか行わない。
- `@pytest.mark.after_destroy` を付けたテストは、基盤を削除した後の状態を確かめる。
  `--after-destroy` を付けたときだけ実行する。
- `--instance <名前>` を付けると、払い出しのテストは、その払い出しだけを見る。
- `@pytest.mark.preflight` を付けたテストは、デプロイの事前検証で、ポリシーによる拒否を確かめる。
  何も作らないが、デプロイできる権限が要るので、`--preflight` を付けたときだけ実行する。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import defender_checks
import pytest
from failure_notes import pytest_runtest_makereport, pytest_terminal_summary

from alzkit import config, naming, seed_resources
from alzkit.api_versions import ROLE_ASSIGNMENT_API
from alzkit.arm import ArmClient
from alzkit.credential import default_credential
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzkit.problems import has_errors
from alzkit.validate import validate_config

PATHS = RepoPaths(Path(__file__).resolve().parents[2])

# 落ちた理由を、ジョブの結果（注釈）に書く（failure_notes.py）。pytest が、名前で見つける。
__all__ = ["pytest_runtest_makereport", "pytest_terminal_summary"]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="実環境に接続してテストする")
    parser.addoption(
        "--after-destroy", action="store_true", help="基盤を削除した後の状態を確かめる"
    )
    parser.addoption(
        "--everything",
        action="store_true",
        help="--after-destroy と一緒に。ふだんは残すものも消した後の状態を確かめる",
    )
    parser.addoption(
        "--instance", default="", help="払い出しのテストを、この名前の払い出しだけにする"
    )
    parser.addoption(
        "--preflight",
        action="store_true",
        help="デプロイの事前検証で確かめるテストも実行する（デプロイできる権限が要る）",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not config.getoption("--live"):
        skip = pytest.mark.skip(reason="実環境テストは --live を付けたときだけ実行する")
        for item in items:
            item.add_marker(skip)
        return
    opt_in = {
        "after_destroy": (
            "--after-destroy",
            "基盤を削除した後のテストは --after-destroy で実行する",
        ),
        "preflight": ("--preflight", "デプロイの事前検証を使うテストは --preflight で実行する"),
    }
    for marker, (option, reason) in opt_in.items():
        if not config.getoption(option):
            for item in items:
                if item.get_closest_marker(marker):
                    item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def platform() -> config.Platform:
    problems = validate_config(PATHS, strict=True)
    if has_errors(problems):
        pytest.fail("設定に誤りがあります:\n" + "\n".join(str(problem) for problem in problems))
    return config.load(PATHS.config)


@pytest.fixture(scope="session")
def arm(platform: config.Platform) -> Iterator[ArmClient]:
    with ArmClient(default_credential(platform.tenant_id)) as client:
        yield client


@pytest.fixture(scope="session")
def graph(platform: config.Platform) -> Iterator[GraphClient]:
    """Microsoft Graph。plan 用の ID は、グループ、ユーザー、アプリの登録を読める（書けない）。"""
    with GraphClient(default_credential(platform.tenant_id)) as client:
        yield client


@pytest.fixture(scope="session")
def team_group_id(graph: GraphClient, platform: config.Platform) -> Callable[[str], str]:
    """チームのグループのオブジェクト ID。グループは、一意な名前で探す。"""

    def find(team: str) -> str:
        unique_name = naming.team_group_name(platform, team)
        return graph.get(f"/groups(uniqueName='{unique_name}')", **{"$select": "id"})["id"]

    return find


@pytest.fixture(scope="session")
def application_principal_id(graph: GraphClient, platform: config.Platform) -> Callable[[str], str]:
    """チームのアプリ（<チーム>/<アプリ>）の、サービスプリンシパルのオブジェクト ID。

    払い出しのスタックと同じく、アプリの登録を一意な名前で探し、そのアプリケーション ID で探す。
    """

    def find(application: str) -> str:
        team, name = application.split("/", 1)
        unique_name = naming.application_unique_name(platform, team, name)
        app_id = graph.get(f"/applications(uniqueName='{unique_name}')", **{"$select": "appId"})
        principal = graph.get(f"/servicePrincipals(appId='{app_id['appId']}')", **{"$select": "id"})
        return str(principal["id"])

    return find


@pytest.fixture(scope="session")
def access_principals(
    team_group_id: Callable[[str], str],
    application_principal_id: Callable[[str], str],
) -> Callable[[dict[str, Any]], list[tuple[str, str]]]:
    """払い出しの定義の access の、割り当て先のオブジェクト ID とロール。

    チームは、そのグループ。チームのアプリは、そのサービスプリンシパル。
    """

    def principal(item: dict[str, Any]) -> str:
        if "team" in item:
            return team_group_id(item["team"])
        if "application" in item:
            return application_principal_id(item["application"])
        return str(item["principal_id"])

    def find(definition: dict[str, Any]) -> list[tuple[str, str]]:
        return [(principal(item), item["role"]) for item in definition.get("access", [])]

    return find


@pytest.fixture(scope="session")
def hierarchies(platform: config.Platform) -> dict[str, dict[str, Any]]:
    """管理グループの階層（設定から決まる、あるべき姿）。root は本番、canary は検証用。"""
    return naming.hierarchies(platform, config.load_hierarchy(PATHS.config))


@pytest.fixture(scope="session")
def descendants(arm: ArmClient) -> Callable[[str], list[dict[str, Any]]]:
    """管理グループの下にあるもの（管理グループとサブスクリプション。孫以下も含む）。"""

    def find(group_id: str) -> list[dict[str, Any]]:
        return list(
            arm.list(f"{naming.management_group_resource_id(group_id)}/descendants", "2023-04-01")
        )

    return find


# 新しく作ったサブスクリプションが、このテストの ID の一覧に出るまで待つ秒数と、確かめ直す間隔。
NEW_SUBSCRIPTION_WAIT = 600
NEW_SUBSCRIPTION_INTERVAL = 30


def _landing_zone_subscriptions(arm: ArmClient, platform: config.Platform) -> dict[str, str]:
    found: dict[str, str] = {}
    live: list[dict[str, Any]] | None = None
    # 取り消した払い出しも入れる（作ったものが残っていないことを確かめるため）。
    for name, definition in config.read_landing_zone_files(PATHS.config).items():
        if "subscription_id" in definition:
            found[name] = definition["subscription_id"]
            continue
        if live is None:
            live = list(arm.list("/subscriptions", "2022-12-01"))
        wanted = naming.landing_zone_subscription_name(platform, name)
        ids = [
            item["subscriptionId"]
            for item in live
            if item["state"] == "Enabled"
            and (
                (item.get("tags") or {}).get("landing_zone") == name
                or item["displayName"] == wanted
            )
        ]
        assert len(ids) <= 1, f"名前が {wanted} のサブスクリプションが {len(ids)} 個あります"
        if ids:
            found[name] = ids[0]
    return found


@pytest.fixture(scope="session")
def landing_zone_subscriptions(
    request: pytest.FixtureRequest, arm: ArmClient, platform: config.Platform
) -> dict[str, str]:
    """払い出しの名前から、サブスクリプション ID。

    既存のものを使う払い出しは、定義にある。新しく作ったものは、払い出しのスタックが付けるタグ（landing_zone）で探す
    タグを付ける前に取り消したものは、作った時の名前で探す（まだなければ、入らない）。

    作った直後のサブスクリプションは、このテストの ID の一覧に、まだ出ないことがある。
    確かめる払い出し（--instance）が定義にあるのに見つからないときは、出るまで待つ。
    """
    only = request.config.getoption("--instance")
    expected = only in config.read_landing_zones(PATHS.config) and not request.config.getoption(
        "--after-destroy"
    )
    deadline = time.monotonic() + NEW_SUBSCRIPTION_WAIT
    while True:
        found = _landing_zone_subscriptions(arm, platform)
        if not expected or only in found or time.monotonic() >= deadline:
            return found
        time.sleep(NEW_SUBSCRIPTION_INTERVAL)


POLICY_EXEMPTION_API = "2026-01-01-preview"
POLICY_SET_DEFINITION_API = "2026-07-01"


def benchmark_members(arm: ArmClient, initiative_id: str) -> dict[str, list[str]]:
    """イニシアティブの、ポリシーの定義の名前（GUID、小文字）=> 参照 ID。"""
    found: dict[str, list[str]] = {}
    initiative = arm.get(initiative_id, POLICY_SET_DEFINITION_API)
    for policy in initiative["properties"]["policyDefinitions"]:
        guid = policy["policyDefinitionId"].rsplit("/", 1)[-1].lower()
        found.setdefault(guid, []).append(policy["policyDefinitionReferenceId"])
    return found


def exemptions_from_platform_policies(arm: ArmClient, subscription_id: str) -> list[dict[str, Any]]:
    """サブスクリプションの中（リソースグループ、リソースを含む）に置かれた、基盤のポリシーの適用除外。

    対象が、管理グループの割り当てであるもの。利用者が自分のサブスクリプションに置いた割り当ての
    適用除外は、利用者のものなので、入れない。
    """
    scope = f"/subscriptions/{subscription_id}"
    return [
        item
        for item in arm.list(
            f"{scope}/providers/Microsoft.Authorization/policyExemptions", POLICY_EXEMPTION_API
        )
        if item["id"].lower().startswith(f"{scope}/".lower())
        and item["properties"]["policyAssignmentId"]
        .lower()
        .startswith("/providers/microsoft.management/managementgroups/")
    ]


@pytest.fixture(scope="session")
def landing_zone_leftovers(
    arm: ArmClient, platform: config.Platform, landing_zone_subscriptions: dict[str, str]
) -> Callable[[str], list[str]]:
    """払い出しのために作ったもののうち、残っているもの。

    予算、ネットワークのリソースグループ、フローログ、エージェントのプロジェクト、
    カスタムの Private DNS ゾーン、ポリシーの適用除外、Defender for Cloud のプランと通知先。
    """
    files = config.read_landing_zone_files(PATHS.config)

    def find(name: str) -> list[str]:
        subscription_id = landing_zone_subscriptions[name]
        zone = naming.landing_zone(platform, name, files[name], subscription_id)
        project = naming.agent_project(name)
        custom_dns = naming.platform_resources(platform)["custom_dns_resource_group_id"]
        made = [
            (zone["budget_id"], "2023-11-01"),
            *(
                (network["resource_group_id"], "2021-04-01")
                for network in zone["networks"].values()
            ),
            # フローログは、Azure が作る Network Watcher の下にあり、
            # ネットワークのリソースグループと一緒には消えない。
            *(
                (naming.flow_log_id(network["virtual_network_id"], region), "2026-03-01")
                for region, network in zone["networks"].items()
            ),
            (
                f"{naming.portal(platform).foundry_id}/projects/{project}",
                seed_resources.COGNITIVE_SERVICES_API,
            ),
            *(
                (
                    f"{custom_dns}/providers/Microsoft.Network/privateDnsZones/{zone_name}",
                    "2024-06-01",
                )
                for zone_name in files[name].get("private_dns_zones", [])
            ),
        ]
        # 基盤が有効にしたプランは、無料の段階に戻っているはず。
        # 利用者が自分で足したプランは数えない。
        enabled = set(naming.defender_plans(platform, files[name]))
        return [
            *(
                resource_id
                for resource_id, api_version in made
                if arm.get_or_none(resource_id, api_version) is not None
            ),
            *(item["id"] for item in exemptions_from_platform_policies(arm, subscription_id)),
            *(
                f"Defender for Cloud のプラン {plan}"
                for plan in sorted(enabled & set(defender_checks.paid_plans(arm, subscription_id)))
            ),
            *(
                ["Defender for Cloud の通知先"]
                if defender_checks.contact_emails(arm, subscription_id)
                else []
            ),
        ]

    return find


@pytest.fixture(scope="session")
def stacks() -> list[config.Stack]:
    return config.load_stacks(PATHS.config)


@pytest.fixture(scope="session")
def policy_roles() -> dict[str, str]:
    return config.load_policy_roles(PATHS.config)


@dataclass(frozen=True)
class Granted:
    """実環境にあるロール割り当て。"""

    scope: str
    role: str
    condition: str | None

    @property
    def key(self) -> tuple[str, str]:
        return (self.scope.lower(), self.role)


@pytest.fixture(scope="session")
def granted(arm: ArmClient, platform: config.Platform) -> Callable[[str], list[Granted]]:
    """プリンシパルが持つロール割り当てを、テナント全体から探して返す。"""

    def find(principal_id: str) -> list[Granted]:
        rows = arm.graph(
            "authorizationresources"
            " | where type =~ 'microsoft.authorization/roleassignments'"
            f" | where properties.principalId =~ '{principal_id}'"
            " | project scope = tostring(properties.scope),"
            " role = tostring(properties.roleDefinitionId),"
            " condition = tostring(properties.condition)",
            management_groups=[platform.tenant_id],
        )
        found = [
            Granted(row["scope"], row["role"].rsplit("/", 1)[-1].lower(), row["condition"] or None)
            for row in rows
        ]
        # Entra ID の診断設定の範囲。管理グループの外にあるので、直接読む。
        scope = seed_resources.ENTRA_DIAGNOSTICS_SCOPE
        entra = [
            Granted(scope, item["properties"]["roleDefinitionId"].rsplit("/", 1)[-1].lower(), None)
            for item in arm.list(
                f"{scope}/providers/Microsoft.Authorization/roleAssignments", ROLE_ASSIGNMENT_API
            )
            if item["properties"]["principalId"] == principal_id
            and item["properties"]["scope"].lower() == scope.lower()
        ]
        return found + [item for item in entra if item not in found]

    return find


@pytest.fixture(scope="session")
def eventually() -> Callable[..., Any]:
    """条件が満たされるまで、間隔を空けて繰り返す。

    作った直後のリソースは、検索（Resource Graph）に出てくるまで時間がかかることがある。
    """

    def wait(check: Callable[[], Any], *, timeout: float = 300, interval: float = 15) -> Any:
        deadline = time.monotonic() + timeout
        while True:
            try:
                return check()
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(interval)

    return wait
