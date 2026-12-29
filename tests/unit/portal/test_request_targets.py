"""申請に書いた相手と対象を、Azure と Entra ID で確かめる。

ないまま PR にすると、plan か適用で落ちる。
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any

import pytest

from alzkit import config, naming
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import PACE, DemoGitHub, DemoVault
from alzportal.demo_insights import CUSTOM_RBAC
from alzportal.demo_personas import BY_KEY
from alzportal.demo_teams import object_id
from alzportal.forms import Invalid
from alzportal.request_states import Refused
from alzportal.requests import Requests
from alzportal.vault import jwk

SATO = BY_KEY["sato"].principal
TANAKA = BY_KEY["tanaka"].principal
YAMADA = BY_KEY["yamada"].principal
REASON = "検証のため、申請の内容を変えたい。"
SETTINGS_FILE = "config/settings.yaml"
MISSING = "0f0f0f0f-0000-4000-8000-000000000000"
# 営業ポータルに、いまある適用除外の数。足したものは、この後ろに並ぶ。
HAVE = len(LANDING_ZONES["sales-portal"]["exemptions"])


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


@pytest.fixture
def later(hub: DemoGitHub) -> Any:
    """見本の GitHub の時計を、検査 1 つ分ずつ進める。"""
    now = [time.time()]
    hub.clock = lambda: now[0]

    def advance(steps: float) -> None:
        now[0] += steps * PACE

    return advance


def _refused(requests: Requests, who: Any, kind: str, target: str, value: Any) -> list[Any]:
    with pytest.raises(Invalid) as caught:
        requests.submit(who, kind, target, value, REASON)
    return caught.value.problems


def _locations(problems: list[dict[str, str]]) -> list[str]:
    return [problem["location"] for problem in problems]


def _access(name: str, *added: dict[str, str]) -> dict[str, Any]:
    return {"access": [*copy.deepcopy(LANDING_ZONES[name]["access"]), *added]}


def _exemptions(*added: dict[str, Any]) -> dict[str, Any]:
    current = copy.deepcopy(LANDING_ZONES["sales-portal"]["exemptions"])
    return {"exemptions": [*current, *added]}


def _exemption(**more: Any) -> dict[str, Any]:
    return {"name": "new-exemption", "category": "waiver", "reason": REASON, **more}


# --- 使う人 -------------------------------------------------------------------------


@pytest.mark.req("FR-VND-03")
def test_access_names_a_principal_that_is_in_entra_id(requests: Requests, hub: DemoGitHub) -> None:
    """ない相手や、種類の違う相手を書くと、ロールの割り当てが作れない。"""
    group = object_id("group", "sales-portal")
    problems = _refused(
        requests,
        SATO,
        "access",
        "sales-portal",
        _access(
            "sales-portal",
            {"principal_id": MISSING, "principal_type": "User", "role": "reader"},
            {"principal_id": group, "principal_type": "User", "role": "reader"},
        ),
    )

    assert problems == [
        {
            "location": "/access/3/principal_id",
            "message": (
                "このオブジェクト ID は、Entra ID にありません（消えた人やグループ、写し間違い）"
            ),
        },
        {
            "location": "/access/4/principal_type",
            "message": "このオブジェクト ID は、グループです",
        },
    ]
    assert hub.pulls == {}

    # 種類が合っていれば、出せる。
    requests.submit(
        SATO,
        "access",
        "sales-portal",
        _access(
            "sales-portal", {"principal_id": group, "principal_type": "Group", "role": "reader"}
        ),
        REASON,
    )
    assert len(hub.pulls) == 1


@pytest.mark.req("FR-VND-03")
def test_access_is_not_given_twice(requests: Requests, hub: DemoGitHub) -> None:
    """定義の外で同じロールが付いていると、Azure は割り当てを作れない（同じものは 2 つない）。"""
    takahashi = "55555555-5555-4555-8555-555555555555"
    problems = _refused(
        requests,
        YAMADA,
        "access",
        "data-lab",
        _access("data-lab", {"principal_id": takahashi, "principal_type": "User", "role": "owner"}),
    )

    assert problems == [
        {
            "location": "/access/1",
            "message": (
                "この相手には、このサブスクリプションで、同じロールがもう付いています"
                "（払い出しの定義の外で付けたもの）。先に、その割り当てを外してください"
                "（「権限の台帳」で確かめられます）"
            ),
        }
    ]
    # ほかのロールなら、付けられる。払い出しの定義が作った割り当ては、重なりに数えない。
    requests.submit(
        YAMADA,
        "access",
        "data-lab",
        _access(
            "data-lab", {"principal_id": takahashi, "principal_type": "User", "role": "reader"}
        ),
        REASON,
    )
    assert len(hub.pulls) == 1


# --- 既存のサブスクリプション（承認の前） --------------------------------------------


NEW = {
    "name": "press-site",
    "display_name": "広報サイト",
    "owner": "yamada@example.com",
    "management_group": "online",
    "subscription_id": "aaaaaaaa-0000-4000-8000-000000000009",
    "budget": 20000,
    "access": [{"principal_id": YAMADA.object_id, "principal_type": "User", "role": "owner"}],
}


@pytest.mark.req("FR-VND-02")
def test_existing_subscription_is_prepared_before_approval(
    requests: Requests,
    hub: DemoGitHub,
    azure: DemoAzure,
    platform: Any,
    later: Any,
) -> None:
    """準備（最上位の管理グループへ移す、払い出しの ID を所有者にする）は、申請の後に基盤管理者が
    する。済んでいないまま承認すると、払い出しの適用が落ちるので、承認を断る。"""
    subscription = NEW["subscription_id"]
    azure.unplaced.add(subscription)
    azure.unowned.add(subscription)
    # 申請は、準備の前でも出せる。
    found = requests.submit(YAMADA, "subscription", "", NEW, REASON)
    later(5)

    with pytest.raises(Refused) as refused:
        requests.approve(TANAKA, found.id)
    assert str(refused.value) == (
        "既存のサブスクリプションの準備が、済んでいません。サブスクリプションが、最上位の"
        f"管理グループ（{platform.root_id}）の下にありません。移してから、承認してください"
        "（移したばかりなら、数分たってから）。この画面の「承認の前に、サブスクリプションの"
        "準備をしてください」のコマンドを実行してから、もう一度、承認してください。"
    )

    azure.unplaced.clear()
    with pytest.raises(Refused) as refused:
        requests.approve(TANAKA, found.id)
    identity = naming.cicd_identity_name(platform, "vending")
    assert f"払い出しの ID（{identity}）が、このサブスクリプションの所有者ではありません" in str(
        refused.value
    )
    # 断ったときは、承認しない（PR はマージしない）。
    assert "press-site" not in hub.definitions()

    azure.unowned.clear()
    requests.approve(TANAKA, found.id)
    assert "press-site" in hub.definitions()


@pytest.mark.req("FR-VND-02")
def test_administrator_gets_the_commands_that_prepare_an_existing_subscription(
    requests: Requests, platform: Any, later: Any
) -> None:
    """準備のコマンドは、文書の手順では、値を自分で書き換える。申請の画面には、値を入れ終えた
    ものを出す。出すのは、準備をする基盤管理者にだけ、承認の前の間だけ。"""
    subscription = NEW["subscription_id"]
    found = requests.submit(YAMADA, "subscription", "", NEW, REASON)
    control = naming.control_plane(platform)
    identity = naming.cicd_identity_name(platform, "vending")
    commands = (
        f"az account management-group subscription add --name {platform.root_id}"
        f" --subscription {subscription}\n"
        f'az role assignment create --assignee-object-id "$(az identity show --name {identity}'
        f" --resource-group {control.resource_group_name}"
        f' --subscription {control.subscription_id} --query principalId --output tsv)"'
        " --assignee-principal-type ServicePrincipal --role Owner"
        f" --scope /subscriptions/{subscription}"
    )

    # 検査の間から、準備を始められる。
    assert requests.get(TANAKA, found.id).prepare == commands
    later(5)
    assert requests.get(TANAKA, found.id).prepare == commands
    # 申請した人には、出さない（準備をするのは、基盤管理者）。
    assert requests.get(YAMADA, found.id).prepare == ""

    requests.approve(TANAKA, found.id)
    assert requests.get(TANAKA, found.id).prepare == ""


@pytest.mark.req("FR-VND-14")
def test_fabric_is_opened_only_for_the_first_data_services(requests: Requests) -> None:
    """会社で初めてのデータの一式だけは、Fabric の設定が 1 回要る。止まった後も、出しておく。"""
    row = {"Kind": "data_service", "LandingZone": "sales-portal"}
    for state in ("checking", "waiting", "apply_failed"):
        assert "tenantsettings" in requests._preparation(row, state)
    assert requests._preparation(row, "applying") == ""

    other = {"services": {"data": {"capacity": "F2", "users": [{"team": "recruit"}]}}}
    requests._landing_zones = lambda: {"sales-portal": other}
    assert "tenantsettings" in requests._preparation(row, "waiting")
    requests._landing_zones = lambda: {"recruit-site": other}
    assert requests._preparation(row, "waiting") == ""


# --- ポリシーの適用除外 ---------------------------------------------------------------


@pytest.mark.req("FR-GOV-04")
def test_exemption_names_an_assignment_and_policies_that_exist(
    requests: Requests, hub: DemoGitHub
) -> None:
    """ない割り当てや、割り当てにないポリシーを書くと、plan が落ちる。"""
    problems = _refused(
        requests,
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(
            _exemption(name="no-assignment", assignment="landingzones/Not-There"),
            _exemption(
                name="no-policy",
                assignment="landingzones/Enforce-GR-Storage0",
                policies=["Deny-Storage-Public", "Not-A-Reference"],
            ),
            _exemption(
                name="single-policy",
                assignment="landingzones/Deny-Subnet-Without-Nsg",
                policies=["Deny-Subnet-Without-Nsg"],
            ),
        ),
    )

    assert problems == [
        {
            "location": f"/exemptions/{HAVE + 0}/assignment",
            "message": (
                "この割り当ては、基盤にありません。ポータルの準拠の画面に出る、"
                "割り当ての名前を写してください"
            ),
        },
        {
            "location": f"/exemptions/{HAVE + 1}/policies/1",
            "message": "この割り当てのイニシアティブに、この参照 ID のポリシーはありません",
        },
        {
            "location": f"/exemptions/{HAVE + 2}/policies",
            "message": (
                "この割り当ては、ポリシー 1 つだけです。対象のポリシーは書かないでください"
                "（割り当ての全体を除外します）"
            ),
        },
    ]
    assert hub.pulls == {}

    requests.submit(
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(
            _exemption(
                assignment="landingzones/Enforce-GR-Storage0", policies=["Deny-Storage-Public"]
            )
        ),
        REASON,
    )
    assert len(hub.pulls) == 1


@pytest.mark.req("FR-GOV-04")
def test_exemption_scope_exists_and_the_expiry_has_not_passed(
    requests: Requests, hub: DemoGitHub
) -> None:
    """範囲のリソースグループとリソースがないと、適用除外を作れない。過ぎた期限のものは、作られない。"""
    assignment = "landingzones/Enforce-GR-Storage0"
    problems = _refused(
        requests,
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(
            _exemption(name="no-group", assignment=assignment, resource_group="rg-nothing"),
            _exemption(
                name="no-resource",
                assignment=assignment,
                resource_group="rg-sales-data",
                resource="Microsoft.Storage/storageAccounts/stnothing",
            ),
            _exemption(name="expired", assignment=assignment, expires="2020-01-31"),
        ),
    )

    assert problems == [
        {
            "location": f"/exemptions/{HAVE + 2}/expires",
            "message": "過ぎた日付です。今日（協定世界時）より後の日付にするか、書かないでください",
        },
        {
            "location": f"/exemptions/{HAVE + 0}/resource_group",
            "message": "このリソースグループは、サブスクリプションにありません。先に作ってください",
        },
        {
            "location": f"/exemptions/{HAVE + 1}/resource",
            "message": "このリソースは、リソースグループにありません。先に作ってください",
        },
    ]

    requests.submit(
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(
            _exemption(
                assignment=assignment,
                resource_group="rg-sales-data",
                resource="Microsoft.Storage/storageAccounts/stsalesdoc",
            )
        ),
        REASON,
    )
    assert len(hub.pulls) == 1


@pytest.mark.req("FR-GOV-04")
def test_exemption_targets_wait_while_the_platform_is_destroyed(
    requests: Requests, hub: DemoGitHub, azure: DemoAzure
) -> None:
    """基盤がないあいだは、適用除外を作らない（デプロイのときに作る）。割り当てがないのは、当たり前。"""
    azure.state = "none"

    requests.submit(
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(_exemption(assignment="landingzones/Enforce-GR-Storage0")),
        REASON,
    )
    assert len(hub.pulls) == 1


@pytest.mark.req("FR-SEC-06")
def test_benchmark_exemption_names_policies_in_mcsb(requests: Requests, hub: DemoGitHub) -> None:
    """MCSB にないポリシーを書くと、plan が落ちる（払い出しごとのものも、基盤全体のものも）。"""
    problems = _refused(
        requests,
        SATO,
        "exemption",
        "sales-portal",
        _exemptions(_exemption(mcsb=[CUSTOM_RBAC, MISSING])),
    )
    message = (
        "MCSB（v1、v2）にないポリシーです。推奨事項の画面の、ポリシーの定義の名前を写してください"
    )
    assert problems == [{"location": f"/exemptions/{HAVE + 0}/mcsb/1", "message": message}]

    form = requests.form("benchmark")
    wanted = {
        "benchmark_exemptions": [
            *form["value"].get("benchmark_exemptions", []),
            {"name": "not-in-mcsb", "category": "waiver", "reason": REASON, "policies": [MISSING]},
        ]
    }
    problems = _refused(requests, TANAKA, "benchmark", "", wanted)
    index = len(wanted["benchmark_exemptions"]) - 1
    assert problems == [
        {"location": f"/benchmark_exemptions/{index}/policies/0", "message": message}
    ]
    assert hub.pulls == {}


# --- 基盤の設定 -------------------------------------------------------------------------


@pytest.mark.req("FR-PRT-17")
def test_notified_policies_are_assignments_of_the_platform(
    requests: Requests, hub: DemoGitHub
) -> None:
    """ない割り当てを書くと、定期通知は何も知らせない（誤りに気づけない）。"""
    value = requests.form("settings")["value"]
    notifications = value.setdefault("notifications", {"frequency": "weekly", "email": False})
    before = list(notifications.get("policies", []))
    notifications["policies"] = [*before, "landingzones/Not-There"]

    problems = _refused(requests, TANAKA, "settings", "", value)

    assert problems == [
        {
            "location": f"/notifications/policies/{len(before)}",
            "message": (
                "この割り当ては、基盤にありません。ポータルの準拠の画面に出る、"
                "割り当ての名前を写してください"
            ),
        }
    ]

    notifications["policies"] = [*before, "landingzones/Enforce-GR-Storage0"]
    requests.submit(TANAKA, "settings", "", value, REASON)
    assert len(hub.pulls) == 1


@pytest.mark.req("FR-NET-12")
def test_deployed_bastion_sku_is_not_lowered(
    requests: Requests, hub: DemoGitHub, repo: Any
) -> None:
    """Azure Bastion の SKU は、上げられるが、下げられない（Azure が受け付けず、適用が落ちる）。"""
    settings = config.read_yaml(repo.config / config.SETTINGS_FILE)
    settings["toggles"] = {"bastion": True, "bastion_sku": "Standard"}
    hub.files[SETTINGS_FILE] = json.dumps(settings)
    form = requests.form("toggles")
    assert form["value"]["toggles"]["bastion_sku"] == "Standard"

    lowered = copy.deepcopy(form["value"])
    lowered["toggles"]["bastion_sku"] = "Basic"
    problems = _refused(requests, TANAKA, "toggles", "", lowered)

    assert problems == [
        {
            "location": "/toggles/bastion_sku",
            "message": (
                "デプロイ済みの Azure Bastion の SKU は、下げられません（いまは Standard。"
                "Azure の制約）。下げるには、bastion を無効にして適用してから、有効にして"
                " SKU を選んでください"
            ),
        }
    ]
    assert hub.pulls == {}

    # 外すのと、上げるのは、できる。
    removed = copy.deepcopy(form["value"])
    removed["toggles"]["bastion"] = False
    requests.submit(TANAKA, "toggles", "", removed, REASON)
    assert len(hub.pulls) == 1
