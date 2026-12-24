"""ロール割り当てが、決めた範囲に収まっていること。"""

from __future__ import annotations

import pytest
import role_designs

from alzkit import config, plan, roles

from .conftest import REPO_ROOT

# CI 用の ID にロールを与えるスタック。接続のスタックは、カスタムの Private DNS ゾーンの置き場所で、
# vending に権限を渡す（stacks/connectivity/dns.tf）。
CICD_STACKS = {"bootstrap", "connectivity"}
# ポリシーのマネージド ID にロールを与えるスタック。
POLICY_STACKS = {"policy", "policy-canary"}


def _lines(found: list[plan.PlannedRoleAssignment]) -> str:
    return "\n".join(f"  {item.address} (role: {item.role})" for item in found)


@pytest.mark.req("FR-IAM-04")
def test_cicd_identities_own_only_their_platform_subscriptions(
    changes: list[plan.Change], stack: str | None
) -> None:
    """CI 用の ID を所有者にするのは、決めた基盤用サブスクリプションだけであること。

    どの ID を、どのサブスクリプションの所有者にするかは、test_bootstrap_roles.py が確かめる。
    ユーザーアクセス管理者は、どこでも与えない。接続のスタックは、所有者も与えない。
    """
    if stack not in CICD_STACKS:
        pytest.skip("CI 用の ID にロールを与えるスタックだけが対象")
    owned = (
        role_designs.owned_subscription_scopes(config.load(REPO_ROOT / "config"))
        if stack == "bootstrap"
        else set()
    )
    found = plan.owner_like(plan.role_assignments(changes), owned)

    assert not found, (
        "CI 用の ID に、決めた範囲の外で、所有者に相当するロールを与えようとしています:\n"
        + _lines(found)
    )


@pytest.mark.req("FR-IAM-04")
def test_role_delegation_is_always_conditional(
    changes: list[plan.Change], stack: str | None
) -> None:
    """ロールを割り当てる権限は、必ず条件（割り当て先とロールの制限）つきで与えること。"""
    if stack not in CICD_STACKS:
        pytest.skip("CI 用の ID にロールを与えるスタックだけが対象")
    found = plan.unconditional_delegations(plan.role_assignments(changes))

    assert not found, "条件のない、ロールを割り当てる権限があります:\n" + _lines(found)


@pytest.mark.req("FR-IAM-04")
def test_created_roles_list_their_actions_one_by_one(
    changes: list[plan.Change], stack: str | None
) -> None:
    """作るロールが、ワイルドカードと権限の管理を含まないこと。"""
    if stack != "bootstrap":
        pytest.skip("ロールを作るスタック（bootstrap）だけが対象")
    found = plan.broad_role_definitions(changes)

    assert not found, (
        "操作を 1 つずつ列挙していないロール、または権限の管理を含むロールを作ろうとしています:\n"
        + "\n".join(f"  {address}" for address in found)
    )


@pytest.mark.req("FR-IAM-04")
def test_policy_identities_get_only_allowed_roles(
    changes: list[plan.Change], stack: str | None, policy_roles: dict[str, str]
) -> None:
    """ポリシーのマネージド ID に割り当てるロールが、config/policy-roles.yaml にあること。"""
    if stack not in POLICY_STACKS:
        pytest.skip("ポリシーのスタックだけが対象")
    found = plan.outside_allowlist(plan.role_assignments(changes), set(policy_roles))

    assert not found, (
        "config/policy-roles.yaml にないロールが必要です。必要性を確かめて 1 行足す PR を先に出し、"
        "bootstrap を適用してください（governance の ID は、一覧にないロールを割り当てられない）:\n"
        + _lines(found)
    )


@pytest.mark.req("FR-IAM-04")
def test_policy_roles_go_only_to_service_principals(
    changes: list[plan.Change], stack: str | None
) -> None:
    """ポリシーのスタックのロール割り当てが、割り当て先の種類（ServicePrincipal）を明記していること。"""
    if stack not in POLICY_STACKS:
        pytest.skip("ポリシーのスタックだけが対象")
    found = plan.not_to_service_principals(plan.role_assignments(changes))

    assert not found, (
        "割り当て先の種類が ServicePrincipal と書かれていないロール割り当てがあります:\n"
        + _lines(found)
    )


@pytest.mark.req("FR-IAM-04", "FR-NET-17")
def test_connectivity_delegates_only_the_custom_dns_roles(
    changes: list[plan.Change], stack: str | None, custom_role_ids: dict[str, str]
) -> None:
    """接続のスタックが vending に渡すのは、カスタムのゾーンを作るロールと、
    条件つきのロールを割り当てる権限だけであること。"""
    if stack != "connectivity":
        pytest.skip("接続のスタックだけが対象")
    allowed = {custom_role_ids["vending_dns"], roles.RBAC_ADMINISTRATOR}
    found = plan.outside_allowlist(plan.role_assignments(changes), allowed)
    found += plan.not_to_service_principals(plan.role_assignments(changes))

    assert not found, "接続のスタックが、決めたもの以外のロールを渡そうとしています:\n" + _lines(
        found
    )


@pytest.mark.req("FR-IAM-04", "FR-NET-17")
def test_custom_dns_zones_grant_only_record_roles(
    changes: list[plan.Change], stack: str | None, custom_role_ids: dict[str, str]
) -> None:
    """カスタムの Private DNS ゾーンで、使う人に割り当てるのは、レコードの登録と閲覧者だけで
    あること。

    ゾーンそのものとリンクは、使う人には変えさせない（接続用サブスクリプションの共有のリソースのため）。
    """
    if stack != "landing-zones":
        pytest.skip("払い出しのスタックだけが対象")
    allowed = {custom_role_ids["dns_records"], roles.READER}
    found = plan.outside_allowlist(
        [
            item
            for item in plan.role_assignments(changes)
            if item.address.startswith("azapi_resource.custom_dns_access[")
        ],
        allowed,
    )

    assert not found, "カスタムのゾーンで、決めたもの以外のロールを割り当てようとしています:\n" + (
        _lines(found)
    )
