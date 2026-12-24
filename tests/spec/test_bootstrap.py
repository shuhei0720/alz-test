"""常設部分の土台（種まきと bootstrap スタック）の仕様。

state の置き場所、CI 用の ID、その権限が、設計どおりであることを確かめる。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
import role_designs

from alzkit import naming, roles, seed
from alzkit.arm import ArmClient
from alzkit.config import Platform, Stack

BUDGET_API = "2026-06-01"
STORAGE_API = "2026-09-01"
IDENTITY_API = "2024-11-30"
MANAGEMENT_GROUP_API = "2023-04-01"
LOCK_API = "2020-05-01"
POLICY_EXEMPTION_API = "2022-07-01-preview"
ROLE_DEFINITION_API = "2022-04-01"


def _identity(arm: ArmClient, platform: Platform, name: str) -> dict[str, Any]:
    return arm.get(naming.cicd_identity_id(platform, name), IDENTITY_API)


def _designed(platform: Platform, stacks: list[Stack]) -> dict[str, set[tuple[str, str]]]:
    """bootstrap スタックが ID ごとに与えるロール割り当て。

    設計は role_designs.py にあり、plan の検査も同じものを使う。
    """
    return role_designs.bootstrap_assignments(platform, stacks)


def _identity_names(stacks: list[Stack]) -> list[str]:
    return sorted({"plan", *(stack.identity for stack in stacks)})


# --- state の置き場所 ---------------------------------------------------------


@pytest.mark.req("NFR-SEC-04")
def test_state_storage_accepts_only_entra_id_over_tls(arm: ArmClient, platform: Platform) -> None:
    account = arm.get(naming.control_plane(platform).state_storage_account_id, STORAGE_API)
    properties = account["properties"]

    assert properties["allowSharedKeyAccess"] is False
    assert properties["allowBlobPublicAccess"] is False
    assert properties["minimumTlsVersion"] == "TLS1_2"
    assert properties["supportsHttpsTrafficOnly"] is True
    assert account["sku"]["name"] == "Standard_GZRS"


@pytest.mark.req("NFR-OPS-05")
def test_state_can_be_recovered_after_overwrite_or_deletion(
    arm: ArmClient, platform: Platform
) -> None:
    control = naming.control_plane(platform)
    service = arm.get(f"{control.state_storage_account_id}/blobServices/default", STORAGE_API)
    properties = service["properties"]

    assert properties["isVersioningEnabled"] is True
    assert properties["deleteRetentionPolicy"]["enabled"] is True
    assert properties["deleteRetentionPolicy"]["days"] >= 30
    assert properties["containerDeleteRetentionPolicy"]["enabled"] is True
    assert properties["containerDeleteRetentionPolicy"]["days"] >= 30


@pytest.mark.req("NFR-OPS-05")
def test_state_storage_cannot_be_deleted(arm: ArmClient, platform: Platform) -> None:
    control = naming.control_plane(platform)
    assignment = arm.get(
        naming.state_protection_assignment_id(platform), seed.POLICY_ASSIGNMENT_API
    )["properties"]
    assert assignment["enforcementMode"] == "Default"
    assert assignment["parameters"]["storageAccountName"]["value"] == (
        control.state_storage_account_name
    )

    definition = arm.get(assignment["policyDefinitionId"], seed.POLICY_DEFINITION_API)["properties"]
    assert definition["mode"] == "Indexed"
    conditions = definition["policyRule"]["if"]["allOf"]
    assert {"field": "type", "equals": "Microsoft.Storage/storageAccounts"} in conditions
    assert {"field": "name", "equals": "[parameters('storageAccountName')]"} in conditions
    then = definition["policyRule"]["then"]
    assert then["effect"].lower() == "denyaction"
    assert then["details"]["actionNames"] == ["delete"]
    # リソースグループごと消す操作も拒否する。
    assert then["details"]["cascadeBehaviors"] == {"resourceGroup": "deny"}

    # 免除で、守りを外されていない。
    exemptions = arm.list(
        f"{control.resource_group_id}/providers/Microsoft.Authorization/policyExemptions",
        POLICY_EXEMPTION_API,
    )
    protection = naming.state_protection_assignment_id(platform).lower()
    assert [
        exemption["id"]
        for exemption in exemptions
        if exemption["properties"]["policyAssignmentId"].lower() == protection
    ] == []


@pytest.mark.req("NFR-OPS-06")
def test_nothing_locks_the_state_storage(arm: ArmClient, platform: Platform) -> None:
    """ロックは、アカウントの下のコンテナーやロール割り当ての削除も止める。

    スタックや ID を減らす変更を、パイプラインが apply できなくなる。
    削除から守るのは、ポリシーで行う。
    """
    control = naming.control_plane(platform)
    subscription = f"/subscriptions/{control.subscription_id}"
    resource_group = control.resource_group_id.lower()

    def reaches_the_state_storage(lock_id: str) -> bool:
        scope = lock_id.lower().split("/providers/microsoft.authorization/locks/")[0]
        return scope in (subscription, resource_group) or scope.startswith(f"{resource_group}/")

    # サブスクリプションの中のロックが、どの階層のものもすべて返る。
    locks = arm.list(f"{subscription}/providers/Microsoft.Authorization/locks", LOCK_API)
    assert [lock["id"] for lock in locks if reaches_the_state_storage(lock["id"])] == []


@pytest.mark.req("NFR-OPS-06")
def test_every_stack_has_its_own_private_state_container(
    arm: ArmClient, platform: Platform, stacks: list[Stack]
) -> None:
    control = naming.control_plane(platform)
    for stack in stacks:
        container = arm.get(
            f"{control.state_storage_account_id}/blobServices/default/containers/"
            f"{naming.state_container(stack.name)}",
            STORAGE_API,
        )
        assert container["properties"]["publicAccess"] == "None", stack.name


# --- CI 用の ID ---------------------------------------------------------------


@pytest.mark.req("FR-IAM-01", "FR-IAM-05", "NFR-SEC-06")
def test_identities_trust_only_their_own_github_environment(
    arm: ArmClient, platform: Platform, stacks: list[Stack]
) -> None:
    """変更用の ID は、main の内容で動く apply のジョブだけを信頼すること。

    式で書いた信頼は、安定版の API では見えない。プレビュー版で、すべてを数える。
    """
    for name in _identity_names(stacks):
        credentials = list(
            arm.list(
                f"{naming.cicd_identity_id(platform, name)}/federatedIdentityCredentials",
                seed.FEDERATED_CREDENTIAL_API,
            )
        )
        # 信頼する相手は 1 つだけ。ほかのリポジトリ、環境からは使えない。
        # ポータルの ID だけは、main のエージェントの評価も信頼する（ADR-0034）。
        if name == naming.EVALUATION_IDENTITY:
            evaluation = next(item for item in credentials if item["name"] == "github-agents")
            assert evaluation["properties"]["claimsMatchingExpression"] == {
                "languageVersion": 1,
                "value": naming.oidc_main_only(platform, name, naming.EVALUATION_WORKFLOW),
            }
            credentials = [item for item in credentials if item is not evaluation]
        assert len(credentials) == 1, name
        properties = credentials[0]["properties"]
        assert properties["issuer"] == naming.GITHUB_OIDC_ISSUER
        assert properties["audiences"] == [naming.ENTRA_TOKEN_EXCHANGE_AUDIENCE]
        if name == naming.READ_ONLY_IDENTITY:
            # 読み取りだけの ID は、PR からも使う。
            assert properties["subject"] == naming.oidc_subject(platform, name)
            assert not properties.get("claimsMatchingExpression")
        else:
            # ブランチに置いたコードやワークフローからは、使えない。
            assert not properties.get("subject"), name
            assert properties["claimsMatchingExpression"] == {
                "languageVersion": 1,
                "value": naming.oidc_main_only(platform, name),
            }, name


def _created_group_ownership(hierarchies: dict[str, dict[str, Any]]) -> set[tuple[str, str]]:
    """bootstrap の ID が作る管理グループの、所有者ロール。

    管理グループを作った ID は、Azure の仕様でその管理グループの所有者になる。
    基盤がデプロイされている間だけ存在し、基盤を削除すると管理グループと一緒に消える。
    """
    return {
        (group["resource_id"].lower(), roles.OWNER)
        for hierarchy in hierarchies.values()
        for group in hierarchy["groups"].values()
    }


def _seeded(platform: Platform, name: str) -> set[tuple[str, str]]:
    """種まきが、ID に与えるロール割り当て。"""
    return {
        (assignment.scope.lower(), assignment.role)
        for assignment in seed.role_assignments(platform)
        if assignment.identity == name
    }


@pytest.mark.req("FR-IAM-04", "FR-IAM-06")
def test_seeded_identities_have_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    hierarchies: dict[str, dict[str, Any]],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    # bootstrap は、自分で作った管理グループの所有者にもなる。ほかは、種まきが与えたものだけ。
    # 残りの ID（directory、management、vending）は、bootstrap スタックなどからも受け取る。
    # 余分なものがないことは、下のそれぞれのテストが確かめる。
    tolerated = {"plan": set(), "bootstrap": _created_group_ownership(hierarchies)}
    for name in seed.IDENTITIES:
        principal_id = _identity(arm, platform, name)["properties"]["principalId"]

        def check(name: str = name, principal_id: str = principal_id) -> None:
            actual = {item.key for item in granted(principal_id)}
            expected = _seeded(platform, name)
            assert expected <= actual, name
            if name in tolerated:
                assert actual - expected <= tolerated[name], name

        eventually(check)


@pytest.mark.req("FR-IAM-03", "FR-IAM-09")
def test_directory_identity_has_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """directory（チームとアプリの登録）が Azure で持つロール。

    読むのは、グループの所有者にする 2 つの ID と、自分の state だけ。
    """
    principal_id = _identity(arm, platform, "directory")["properties"]["principalId"]
    expected = _designed(platform, stacks)["directory"]

    def check() -> None:
        assert {item.key for item in granted(principal_id)} == expected

    eventually(check)


@pytest.mark.req("FR-IAM-02")
def test_plan_identity_cannot_change_anything(
    arm: ArmClient, platform: Platform, granted: Callable[[str], list[Any]]
) -> None:
    principal_id = _identity(arm, platform, "plan")["properties"]["principalId"]

    assert {item.role for item in granted(principal_id)} <= {
        roles.READER,
        roles.STORAGE_BLOB_DATA_READER,
    }


@pytest.mark.req("FR-IAM-03", "NFR-OPS-06")
def test_governance_identity_has_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """ポリシーの定義と割り当て、その修復用の ID へのロール割り当て（条件つき）だけ。

    管理グループを作る権限と、サブスクリプションを動かす権限は持たない。
    """
    principal_id = _identity(arm, platform, "governance")["properties"]["principalId"]
    expected = _designed(platform, stacks)["governance"]

    def check() -> None:
        assert {item.key for item in granted(principal_id)} == expected

    eventually(check)


@pytest.mark.req("FR-IAM-03", "NFR-OPS-06")
def test_management_identity_has_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """管理用とセキュリティ用のサブスクリプションの所有者。

    残りの基盤用サブスクリプションでは、予算だけを扱える。本番の階層では、監視の設定
    （管理グループの操作ログを送る診断設定）だけを扱える。Entra ID の診断設定は、種まきが
    与えた権限で書く。
    """
    principal_id = _identity(arm, platform, "management")["properties"]["principalId"]
    expected = _designed(platform, stacks)["management"] | _seeded(platform, "management")

    def check() -> None:
        assert {item.key for item in granted(principal_id)} == expected

    eventually(check)


@pytest.mark.req("FR-IAM-03", "NFR-OPS-06")
def test_connectivity_identity_has_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """接続用サブスクリプションの所有者。

    管理用とセキュリティ用のサブスクリプションでは、ワークスペース（運用ログと Sentinel）を
    ログの送り先に指定できるだけ。
    管理用では、ハブのフローログの書き込み先も指定できる。
    """
    principal_id = _identity(arm, platform, "connectivity")["properties"]["principalId"]
    expected = _designed(platform, stacks)["connectivity"]

    def check() -> None:
        assert {item.key for item in granted(principal_id)} == expected

    eventually(check)


@pytest.mark.req("FR-IAM-03", "FR-IAM-04")
def test_custom_roles_have_exactly_the_designed_actions(arm: ArmClient, platform: Platform) -> None:
    """bootstrap スタックが作るロールは、本番の階層の最上位の管理グループにあり、操作が設計どおり。

    設計（role_designs.py）は、bootstrap の plan の検査も使う。
    """
    root = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
    for key, role_id in naming.custom_role_ids(platform).items():
        role = arm.get(
            f"{root}/providers/Microsoft.Authorization/roleDefinitions/{role_id}",
            ROLE_DEFINITION_API,
        )["properties"]
        assert role["roleName"] == f"{platform.root_id}-{key.replace('_', '-')}"
        assert role["assignableScopes"] == [root]
        (permissions,) = role["permissions"]
        assert permissions["notActions"] == permissions["dataActions"] == []
        assert permissions["notDataActions"] == []
        assert (
            role_designs.custom_role_problems(key, permissions["actions"], platform.toggles) == []
        )


@pytest.mark.req("FR-IAM-03", "FR-VND-02", "FR-GOV-04", "FR-VND-09")
def test_vending_identity_has_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """サブスクリプションを本番の階層の管理グループに置き、共有のリソースに結び付ける。

    共有のリソースには、払い出した VNet を結び付けるロールと、ワークスペースをログの送り先に、
    ストレージをフローログの書き込み先に指定するロールだけ。ほかに持つのは、カスタムの
    Private DNS ゾーンの置き場所で接続のスタックが渡すものと、払い出したサブスクリプションの
    所有者だけ。
    """
    principal_id = _identity(arm, platform, "vending")["properties"]["principalId"]
    custom_roles = naming.custom_role_ids(platform)
    expected = _designed(platform, stacks)["vending"]
    # カスタムの Private DNS ゾーンの置き場所で、ゾーンを作り、使う人にレコードの登録を渡す。
    # 与えるのは接続のスタックで、このテストの後に動くので、あってもなくてもよい
    # （あることは、接続のスタックの仕様 test_connectivity.py が確かめる）。
    custom_dns = naming.platform_resources(platform)["custom_dns_resource_group_id"].lower()
    delegated = {
        (custom_dns, custom_roles["vending_dns"]),
        (custom_dns, roles.RBAC_ADMINISTRATOR),
    }
    reserved = {
        f"/subscriptions/{subscription_id}".lower()
        for subscription_id in (
            *platform.subscriptions.values(),
            platform.control_plane_subscription_id,
        )
    }

    def check() -> None:
        found = {item.key for item in granted(principal_id)}
        assert expected <= found
        # ほかに持つのは、払い出したサブスクリプションの所有者だけ
        # （作成者として得るか、人が割り当てる）。
        # 基盤用と常設部分のサブスクリプションには、持たない。
        for scope, role in found - expected - delegated:
            assert role == roles.OWNER, (scope, role)
            assert scope.count("/") == 2 and scope.startswith("/subscriptions/"), scope
            assert scope not in reserved, scope

    eventually(check)


@pytest.mark.req("FR-IAM-03", "FR-PRT-13")
def test_portal_identities_have_exactly_the_designed_roles(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    granted: Callable[[str], list[Any]],
    eventually: Callable[..., Any],
) -> None:
    """ポータルをデプロイする ID と、ポータルが Azure を読むのに使う ID。"""
    portal = naming.portal(platform)
    designed = _designed(platform, stacks)
    deploy = _identity(arm, platform, "portal")["properties"]["principalId"]
    app = arm.get(portal.identity_id, IDENTITY_API)["properties"]["principalId"]

    def check() -> None:
        assert {item.key for item in granted(deploy)} == designed["portal"]
        assert {item.key for item in granted(app)} == designed["portal-app"]

    eventually(check)
    # ポータルの ID は、GitHub Actions からは使えない。
    credentials = f"{portal.identity_id}/federatedIdentityCredentials"
    assert not list(arm.list(credentials, seed.FEDERATED_CREDENTIAL_API))


@pytest.mark.req("FR-IAM-04")
def test_role_delegation_is_limited_by_condition(
    arm: ArmClient,
    platform: Platform,
    stacks: list[Stack],
    policy_roles: dict[str, str],
    hierarchies: dict[str, dict[str, Any]],
    granted: Callable[[str], list[Any]],
) -> None:
    """ロールを割り当てる権限を持つ ID は、割り当て先（とロール）を条件で絞ってあること。

    例外は 3 つ。bootstrap は、サブスクリプションを管理グループの間で動かすために、本番の階層で
    条件のない権限（ユーザーアクセス管理者）を持つ。自分で作った管理グループの所有者にもなる。
    vending は、払い出したサブスクリプションの所有者になる（使う人にロールを割り当てるため。
    どのサブスクリプションかは、vending のロールのテストが確かめる）。
    management と connectivity は、受け持つ基盤用サブスクリプションの所有者になる
    （role_designs.OWNED_SUBSCRIPTIONS）。
    """
    principal_ids = {
        name: _identity(arm, platform, name)["properties"]["principalId"]
        for name in _identity_names(stacks)
    }
    root = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
    bootstrap_only = {
        (root.lower(), roles.USER_ACCESS_ADMINISTRATOR),
        *_created_group_ownership(hierarchies),
    }
    custom_roles = naming.custom_role_ids(platform)
    custom_dns = naming.platform_resources(platform)["custom_dns_resource_group_id"].lower()

    for name, principal_id in principal_ids.items():
        for item in granted(principal_id):
            if item.role in {roles.OWNER, roles.USER_ACCESS_ADMINISTRATOR}:
                # 所有者に相当するロールは、決まった場所以外には与えない。
                if name == "vending":
                    assert item.role == roles.OWNER and item.scope.count("/") == 2, item.key
                elif name in role_designs.OWNED_SUBSCRIPTIONS:
                    assert item.key in {
                        (f"/subscriptions/{platform.subscriptions[owned]}".lower(), roles.OWNER)
                        for owned in role_designs.OWNED_SUBSCRIPTIONS[name]
                    }, (name, item.scope, item.role)
                else:
                    assert name == "bootstrap" and item.key in bootstrap_only, (name, item.scope)
                continue
            if item.role != roles.RBAC_ADMINISTRATOR:
                continue
            assert item.condition, f"{name}: {item.scope} の割り当てに条件がない"
            assert "'ServicePrincipal'" in item.condition
            if name == "vending":
                # カスタムのゾーンの置き場所で、使う人に、レコードの登録と閲覧者だけを渡せる。
                assert item.scope.lower() == custom_dns, item.scope
                assert custom_roles["dns_records"] in item.condition
                assert roles.READER in item.condition
                assert roles.OWNER not in item.condition
            if name == "governance":
                # ロールは一覧にあるものだけ。CI 用の ID には割り当てられない。
                for role_id in policy_roles:
                    assert role_id in item.condition, f"{policy_roles[role_id]} が条件にない"
                for other in principal_ids.values():
                    assert other in item.condition
                assert "GuidNotEquals" in item.condition


# --- 基盤の置き場所 -----------------------------------------------------------


@pytest.mark.req("FR-IAM-04")
def test_anchor_management_groups_sit_under_the_tenant_root(
    arm: ArmClient, platform: Platform
) -> None:
    for group_id in naming.management_group_ids(platform).values():
        group = arm.get(naming.management_group_resource_id(group_id), MANAGEMENT_GROUP_API)
        parent = group["properties"]["details"]["parent"]["id"]
        assert parent.lower() == seed.tenant_root_id(platform).lower(), group_id


@pytest.mark.req("FR-IAM-04")
def test_control_plane_subscription_stays_outside_the_hierarchy(
    platform: Platform, descendants: Callable[[str], list[dict[str, Any]]]
) -> None:
    """常設部分のサブスクリプションが、基盤の階層（本番、検証用）の外にあること。

    基盤のポリシーと、基盤を作る ID の権限が、常設部分に及ばないようにするため。
    """
    for group_id in naming.management_group_ids(platform).values():
        inside = {item["name"].lower() for item in descendants(group_id)}
        assert platform.control_plane_subscription_id.lower() not in inside, group_id


@pytest.mark.req("FR-GOV-05")
def test_platform_subscriptions_are_inside_the_hierarchy(
    platform: Platform, descendants: Callable[[str], list[dict[str, Any]]]
) -> None:
    """基盤用サブスクリプションが、基盤をデプロイしていない間も、最上位の管理グループの下にあること。"""
    root = naming.management_group_ids(platform)["root"]
    inside = {item["name"].lower() for item in descendants(root)}

    assert {value.lower() for value in platform.subscriptions.values()} <= inside


@pytest.mark.req("FR-GOV-05")
def test_new_subscriptions_land_inside_the_hierarchy(arm: ArmClient, platform: Platform) -> None:
    """管理グループを指定せずに作ったサブスクリプションが、階層の外（テナント直下）に置かれないこと。"""
    settings = arm.get(f"{seed.tenant_root_id(platform)}/settings/default", MANAGEMENT_GROUP_API)
    properties = settings["properties"]
    root = naming.management_group_ids(platform)["root"]

    assert properties["defaultManagementGroup"] == root
    # 権限のない人が、階層の外に管理グループを作れないこと。
    assert properties["requireAuthorizationForGroupCreation"] is True


@pytest.mark.req("NFR-CST-06")
def test_control_plane_subscription_has_a_budget_that_notifies(
    arm: ArmClient, platform: Platform
) -> None:
    """常設部分のサブスクリプションにも、基盤用と同じ通知の予算があること（基盤を削除しても残る）。"""
    budget_id = (
        f"/subscriptions/{platform.control_plane_subscription_id}/providers/"
        f"Microsoft.Consumption/budgets/budget-{platform.root_id}-control-plane"
    )
    found = arm.get_or_none(budget_id, BUDGET_API)
    if platform.control_plane_budget is None:
        assert found is None
        return
    assert found is not None
    budget = found["properties"]
    assert budget["amount"] == platform.control_plane_budget
    assert budget["timeGrain"] == "Monthly"
    notifications = [item for item in budget["notifications"].values() if item["enabled"]]
    contacts = sorted(platform.contacts["platform_alerts"])
    assert all(sorted(item["contactEmails"]) == contacts for item in notifications)
    kinds = {(item["thresholdType"], int(item["threshold"])) for item in notifications}
    assert {("Forecasted", 100), ("Actual", 100)} <= kinds
