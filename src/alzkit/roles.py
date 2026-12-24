"""組み込みロールの ID と、ロール割り当ての条件。

ロールは名前ではなく ID で扱う（名前は変わることがある）。
"""

from __future__ import annotations

import uuid

READER = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
CONTRIBUTOR = "b24988ac-6180-42a0-ab88-20f7382dd24c"
OWNER = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
USER_ACCESS_ADMINISTRATOR = "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9"
RBAC_ADMINISTRATOR = "f58310d9-a9f6-439a-9e8d-f62e7b41a168"
MANAGED_IDENTITY_CONTRIBUTOR = "e40ec5ca-96e0-45a2-b4ff-59039f2c2b59"
MANAGEMENT_GROUP_CONTRIBUTOR = "5d58bcaf-24a5-4b20-bdb6-eed9f69fbe4c"
RESOURCE_POLICY_CONTRIBUTOR = "36243c78-bf99-498c-9df9-86d9f8d28608"
COST_MANAGEMENT_CONTRIBUTOR = "434105ed-43f6-45c7-a02f-909b2ba83430"
COST_MANAGEMENT_READER = "72fafb9e-0641-4937-9268-a91bfd8191a3"
MONITORING_CONTRIBUTOR = "749f88d5-cbae-40b8-bcfc-e573ddc772fa"
STORAGE_BLOB_DATA_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
STORAGE_BLOB_DATA_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
STORAGE_TABLE_DATA_CONTRIBUTOR = "0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3"
CONTAINER_APPS_CONTRIBUTOR = "358470bc-b998-42bd-ab17-a7e34c199c0f"
MANAGED_IDENTITY_OPERATOR = "f1a07417-d97a-45cb-824c-7a7467783830"
CONTAINER_APPS_JOBS_CONTRIBUTOR = "4e3d2b60-56ae-4dc6-a233-09c8e5a82e68"
CONTAINER_APPS_JOBS_OPERATOR = "b9a307c4-5aa3-4b52-ba60-2b17c136cd7b"
COMMUNICATION_OWNER = "09976791-48a7-449e-bb21-39d1a415f350"
FOUNDRY_USER = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
RESERVATION_PURCHASER = "f7b75c60-3036-4b75-91c3-6b41c27c1689"

NAMES = {
    READER: "Reader",
    CONTRIBUTOR: "Contributor",
    OWNER: "Owner",
    USER_ACCESS_ADMINISTRATOR: "User Access Administrator",
    RBAC_ADMINISTRATOR: "Role Based Access Control Administrator",
    MANAGED_IDENTITY_CONTRIBUTOR: "Managed Identity Contributor",
    MANAGEMENT_GROUP_CONTRIBUTOR: "Management Group Contributor",
    RESOURCE_POLICY_CONTRIBUTOR: "Resource Policy Contributor",
    COST_MANAGEMENT_CONTRIBUTOR: "Cost Management Contributor",
    COST_MANAGEMENT_READER: "Cost Management Reader",
    MONITORING_CONTRIBUTOR: "Monitoring Contributor",
    STORAGE_BLOB_DATA_READER: "Storage Blob Data Reader",
    STORAGE_BLOB_DATA_CONTRIBUTOR: "Storage Blob Data Contributor",
    STORAGE_TABLE_DATA_CONTRIBUTOR: "Storage Table Data Contributor",
    CONTAINER_APPS_CONTRIBUTOR: "Container Apps Contributor",
    MANAGED_IDENTITY_OPERATOR: "Managed Identity Operator",
    CONTAINER_APPS_JOBS_CONTRIBUTOR: "Container Apps Jobs Contributor",
    CONTAINER_APPS_JOBS_OPERATOR: "Container Apps Jobs Operator",
    COMMUNICATION_OWNER: "Communication and Email Service Owner",
    FOUNDRY_USER: "Foundry User",
    RESERVATION_PURCHASER: "Reservation Purchaser",
}

CONDITION_VERSION = "2.0"

# ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
_ASSIGNMENT_NAMESPACE = uuid.UUID("6f2a6f0e-6b1c-4b7a-9a52-0d4c2a3f7b11")


def definition_id(role: str) -> str:
    """どのスコープでも使える形のロール定義 ID。"""
    return f"/providers/Microsoft.Authorization/roleDefinitions/{role}"


def assignment_name(scope: str, role: str, principal_id: str) -> str:
    """ロール割り当ての名前。スコープ、ロール、割り当て先から決まるので、何度作っても同じ。"""
    return str(uuid.uuid5(_ASSIGNMENT_NAMESPACE, f"{scope.lower()}|{role}|{principal_id}"))


def assignment_id(scope: str, role: str, principal_id: str) -> str:
    name = assignment_name(scope, role, principal_id)
    return f"{scope}/providers/Microsoft.Authorization/roleAssignments/{name}"


def only_to_service_principals() -> str:
    """ロールの割り当てと削除を、割り当て先がサービスプリンシパルのものに限る条件。

    人やグループには割り当てられない。マネージド ID はサービスプリンシパルに含まれる。
    """
    attribute = "Microsoft.Authorization/roleAssignments:PrincipalType"
    return (
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR "
        f"(@Request[{attribute}] ForAnyOfAnyValues:StringEqualsIgnoreCase {{'ServicePrincipal'}}))"
        " AND "
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR "
        f"(@Resource[{attribute}] ForAnyOfAnyValues:StringEqualsIgnoreCase {{'ServicePrincipal'}}))"
    )
