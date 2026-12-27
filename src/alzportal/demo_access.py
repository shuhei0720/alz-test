"""見本のデータのうち、ロールの割り当て（権限の台帳）。

Resource Graph の authorizationresources の代わりに、払い出しの定義の使う人から作ったものと、
基盤の ID、Azure のサービス、手で付けたもの、相手が消えたものを、少しずつ並べる。
相手の名前は、見本の Graph が答える（demo_teams の人とグループと、ここのサービスプリンシパル）。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from alzkit import naming, roles
from alzkit.config import Platform
from alzportal.access import LANDING_ZONE_NAMESPACE

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"

LOG_ANALYTICS_CONTRIBUTOR = "92aaf0da-9dab-42b6-94a3-d43ce8d16293"
DEFENDER_VM_SCAN = "d24ecba3-c1f4-40fa-a7bb-4588a071e8fd"
MICROSOFT_TENANT = "f8cdef31-a31e-4b4a-93e4-5f571e91255a"

# 見本のサービスプリンシパルのオブジェクト ID。
VENDING = "c0000000-0000-4000-8000-000000000001"
PORTAL = "c0000000-0000-4000-8000-000000000002"
POLICY_IDENTITY = "c0000000-0000-4000-8000-000000000003"
SCANNER = "c0000000-0000-4000-8000-000000000004"
LANDING_ZONE_POLICY = "c0000000-0000-4000-8000-000000000005"
TAKAHASHI = "55555555-5555-4555-8555-555555555555"
SUZUKI = "22222222-2222-4222-8222-222222222222"
TANAKA = "33333333-3333-4333-8333-333333333333"
GONE = "99999999-9999-4999-8999-999999999999"
"""Entra ID から消した人。割り当てだけが残っている。"""


def service_principals(platform: Platform) -> list[dict[str, Any]]:
    """見本の Graph が答える、サービスプリンシパル。"""
    control = naming.control_plane(platform).resource_group_id
    portal = naming.portal(platform)
    return [
        _identity(
            VENDING,
            naming.cicd_identity_name(platform, "vending"),
            f"{control}/providers/"
            f"Microsoft.ManagedIdentity/userAssignedIdentities/"
            f"{naming.cicd_identity_name(platform, 'vending')}",
        ),
        _identity(PORTAL, portal.identity_name, portal.identity_id),
        _identity(
            POLICY_IDENTITY,
            "SqlVmAndArcSqlServersProtection",
            f"/subscriptions/{SALES}/providers/Microsoft.Authorization/policyAssignments/"
            "SqlVmAndArcSqlServersProtection",
        ),
        _identity(
            LANDING_ZONE_POLICY,
            "Deploy-MDFC-Config-H224",
            f"/providers/Microsoft.Management/managementGroups/{platform.root_id}-landingzones/"
            "providers/Microsoft.Authorization/policyAssignments/Deploy-MDFC-Config-H224",
        ),
        {
            "id": SCANNER,
            "displayName": "Microsoft Defender for Cloud Servers Scanner Resource Provider",
            "servicePrincipalType": "Application",
            "appOwnerOrganizationId": MICROSOFT_TENANT,
            "alternativeNames": [],
        },
    ]


def role_definitions(platform: Platform) -> list[dict[str, Any]]:
    """見本の、ロールの定義。組み込みのものと、基盤が作るもの。"""
    found = [
        {"name": role_id, "role_name": name, "custom": False}
        for role_id, name in roles.NAMES.items()
    ]
    found += [
        {
            "name": LOG_ANALYTICS_CONTRIBUTOR,
            "role_name": "Log Analytics Contributor",
            "custom": False,
        },
        {"name": DEFENDER_VM_SCAN, "role_name": "Defender Agentless VM Scan", "custom": False},
    ]
    found += [
        {
            "name": role_id,
            "role_name": f"{platform.root_id}-{key.replace('_', '-')}",
            "custom": True,
        }
        for key, role_id in naming.custom_role_ids(platform).items()
    ]
    return found


def role_assignments(
    platform: Platform,
    definitions: Mapping[str, Mapping[str, Any]],
    groups: Mapping[str, str],
    applications: Mapping[str, str],
    *,
    landing_zones: bool,
    policy: bool,
) -> list[dict[str, Any]]:
    """見本の、ロールの割り当て。

    `groups` は、あるチームのグループ（チームの名前から ID）。
    `applications` は、あるチームのアプリのサービスプリンシパル（<チーム>/<アプリ> から ID）。
    """
    rows: list[dict[str, Any]] = []
    if landing_zones:
        for name, definition in definitions.items():
            target = definition.get("subscription_id", "")
            if not target or definition.get("removed"):
                continue
            rows += _from_definition(platform, name, definition, groups, applications)
        rows += [
            # サブスクリプションを作った ID（払い出しのパイプライン）に、Azure が所有者を付ける。
            _row(
                "6a1f3c2e-8b4d-4e7a-9c1f-2d3e4f5a6b7c",
                f"/subscriptions/{SALES}",
                roles.OWNER,
                VENDING,
                "ServicePrincipal",
                "2026-11-02",
            ),
            # Defender for Cloud のプランが、自分の ID に付けたもの。
            _row(
                "0b7c6d5e-4f3a-4b2c-8d1e-9f0a1b2c3d4e",
                f"/subscriptions/{SALES}",
                LOG_ANALYTICS_CONTRIBUTOR,
                POLICY_IDENTITY,
                "ServicePrincipal",
                "2026-11-03",
            ),
            _row(
                "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f",
                f"/subscriptions/{SALES}",
                DEFENDER_VM_SCAN,
                SCANNER,
                "ServicePrincipal",
                "2026-11-03",
            ),
            # IaC の外で、手で付けたもの。
            _row(
                "2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f6a",
                f"/subscriptions/{SALES}/resourcegroups/rg-shared",
                roles.CONTRIBUTOR,
                SUZUKI,
                "User",
                "2026-11-20",
            ),
            _row(
                "3e4f5a6b-7c8d-4e9f-8a1b-2c3d4e5f6a7b",
                f"/subscriptions/{DATA_LAB}",
                roles.OWNER,
                TAKAHASHI,
                "User",
                "2026-12-01",
            ),
            # 相手が Entra ID から消えた。
            _row(
                "4f5a6b7c-8d9e-4f0a-9b2c-3d4e5f6a7b8c",
                f"/subscriptions/{RECRUIT}",
                roles.READER,
                GONE,
                "Unknown",
                "2026-10-15",
            ),
        ]
    root = naming.management_group_resource_id(platform.root_id).lower()
    canary = naming.management_group_resource_id(f"{platform.root_id}-canary").lower()
    rows += [
        # 基盤の IaC（bootstrap スタック）。
        _row(
            str(uuid.uuid5(LANDING_ZONE_NAMESPACE, "portal-reader")),
            root,
            roles.READER,
            PORTAL,
            "ServicePrincipal",
            "2026-10-01",
        ),
        # 手で付けたもの。
        _row(
            "5a6b7c8d-9e0f-4a1b-8c3d-4e5f6a7b8c9d",
            root,
            roles.USER_ACCESS_ADMINISTRATOR,
            TANAKA,
            "User",
            "2026-12-10",
        ),
        # 検証用の階層。台帳には出さない。
        _row(
            str(uuid.uuid5(LANDING_ZONE_NAMESPACE, "canary-reader")),
            canary,
            roles.READER,
            PORTAL,
            "ServicePrincipal",
            "2026-10-01",
        ),
    ]
    if policy:
        landing = naming.management_group_resource_id(f"{platform.root_id}-landingzones").lower()
        rows.append(
            _row(
                str(uuid.uuid5(LANDING_ZONE_NAMESPACE, "policy-contributor")),
                landing,
                roles.CONTRIBUTOR,
                LANDING_ZONE_POLICY,
                "ServicePrincipal",
                "2026-10-02",
            )
        )
    return rows


def _from_definition(
    platform: Platform,
    name: str,
    definition: Mapping[str, Any],
    groups: Mapping[str, str],
    applications: Mapping[str, str],
) -> list[dict[str, Any]]:
    """払い出しのスタックが、定義の使う人から作る割り当て（stacks/landing-zones）。"""
    rows = []
    target = f"/subscriptions/{definition['subscription_id']}"
    records = naming.custom_role_ids(platform)["dns_records"]
    dns_roles = {"owner": records, "contributor": records, "reader": roles.READER}
    group = naming.platform_resources(platform)["custom_dns_resource_group_id"].lower()
    role_ids = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}
    for item in definition.get("access", []):
        if "team" in item:
            if item["team"] not in groups:
                continue  # チームのグループがまだない。払い出しのパイプラインは飛ばす。
            who, principal, kind = f"team:{item['team']}", groups[item["team"]], "Group"
        elif "application" in item:
            if item["application"] not in applications:
                continue  # アプリの登録がまだない。払い出しのパイプラインは飛ばす。
            who = f"app:{item['application']}"
            principal, kind = applications[item["application"]], "ServicePrincipal"
        else:
            who, principal, kind = (
                item["principal_id"],
                item["principal_id"],
                item["principal_type"],
            )
        key = uuid.uuid5(LANDING_ZONE_NAMESPACE, f"{name}/{who}/{item['role']}")
        rows.append(_row(str(key), target, role_ids[item["role"]], principal, kind, "2026-11-02"))
        for zone in definition.get("private_dns_zones", []):
            grant = f"{zone}/{who}/{dns_roles[item['role']]}"
            key = uuid.uuid5(LANDING_ZONE_NAMESPACE, f"{name}/dns/{grant}")
            scope = f"{group}/providers/microsoft.network/privatednszones/{zone}"
            rows.append(
                _row(str(key), scope, dns_roles[item["role"]], principal, kind, "2026-12-18")
            )
    return rows


def _row(
    name: str, scope: str, role: str, principal: str, kind: str, created: str
) -> dict[str, Any]:
    scope = scope.lower()
    subscription = scope.split("/")[2] if scope.startswith("/subscriptions/") else ""
    return {
        "id": f"{scope}/providers/microsoft.authorization/roleassignments/{name}",
        "name": name,
        "scope": scope,
        "subscription_id": subscription,
        "role_id": role,
        "principal_id": principal,
        "principal_type": kind,
        "conditioned": False,
        "created": f"{created}T09:00:00Z",
    }


def _identity(object_id: str, name: str, resource: str) -> dict[str, Any]:
    return {
        "id": object_id,
        "appId": object_id.replace("c", "d", 1),
        "displayName": name,
        "servicePrincipalType": "ManagedIdentity",
        "appOwnerOrganizationId": None,
        "alternativeNames": ["isExplicit=True", resource],
    }
