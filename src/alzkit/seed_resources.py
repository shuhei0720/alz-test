"""種まきが作るもの（あるべき姿）。何を、どんな値で作るかだけを持つ。

作る順と、作り方は `seed.py` にある。
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from alzkit import naming, roles
from alzkit.api_versions import (
    IDENTITY_API,
    MANAGEMENT_GROUP_API,
    POLICY_ASSIGNMENT_API,
    RESOURCE_GROUP_API,
    ROLE_ASSIGNMENT_API,
)
from alzkit.config import Platform

STORAGE_API = "2026-09-01"
# 柔軟なフェデレーション資格情報（claimsMatchingExpression）は、プレビュー版にしかない。
FEDERATED_CREDENTIAL_API = "2025-05-31-preview"
POLICY_DEFINITION_API = "2026-07-01"
CONTAINER_APPS_API = "2026-07-01"
KEY_VAULT_API = "2026-05-15"
ROLE_DEFINITION_API = "2022-04-01"
COGNITIVE_SERVICES_API = "2026-11-01"
# Entra ID の診断設定（監査ログとサインインログの送信）を変えられる範囲。テナントに 1 つ。
ENTRA_DIAGNOSTICS_SCOPE = "/providers/Microsoft.aadiam"
# Azure Resource Manager の MCP サーバー。エージェントが、プロジェクトの ID で Azure を読む。
# テナントにサービスプリンシパルがないと、ID がこの MCP サーバーあてのトークンを取れない。
ARM_MCP_APP_ID = "22bfbae3-f4e7-485f-be43-8cee15065084"
ARM_MCP_URL = "https://mcp.management.azure.com"
ARM_MCP_CONNECTION = "arm-mcp"
# サブスクリプションの請求先（請求セクションか、登録アカウントの ID）を控えるタグ。state の
# リソースグループに付ける。リポジトリは公開することがあるので、設定のファイルには書かない。
# 払い出しのスタックと、ポータルが読む。
BILLING_TAG = "billing_scope"
BILLING_SCOPE = re.compile(
    r"^/providers/Microsoft\.Billing/billingAccounts/[^/]+/"
    r"(billingProfiles/[^/]+/invoiceSections/[^/]+|enrollmentAccounts/[^/]+)$"
)
STATE_RETENTION_DAYS = 30
# ポータルの基盤管理者を表すアプリロール。ID は、アプリ登録の中で変わらないようにここで決める。
ADMIN_ROLE = "admin"
ADMIN_ROLE_ID = str(uuid.uuid5(uuid.UUID("6f2a6f0e-6b1c-4b7a-9a52-0d4c2a3f7b11"), "portal/admin"))


@dataclass(frozen=True)
class Resource:
    """あるべきリソース。`body` に書いた項目だけを、実際の値と比べる。"""

    title: str
    path: str
    api_version: str
    body: Mapping[str, Any]


@dataclass(frozen=True)
class RoleAssignment:
    identity: str
    scope: str
    role: str
    condition: str | None = None


# --- 共通と、state の置き場所 -------------------------------------------------


# 常設部分に付ける、目印のタグの値。
DEPLOYED_BY = "alzkit-seed"


def tags(platform: Platform) -> dict[str, str]:
    return {**platform.tags, "deployed_by": DEPLOYED_BY}


def resource_group(platform: Platform, billing_scope: str | None = None) -> Resource:
    """state と CI 用の ID のリソースグループ。請求先があれば、タグに控える。"""
    control = naming.control_plane(platform)
    billing = {BILLING_TAG: billing_scope} if billing_scope else {}
    return Resource(
        title=f"リソースグループ {control.resource_group_name}",
        path=control.resource_group_id,
        api_version=RESOURCE_GROUP_API,
        body={"location": control.location, "tags": {**tags(platform), **billing}},
    )


def _storage_account(platform: Platform, title: str, path: str, sku: str) -> Resource:
    return Resource(
        title=title,
        path=path,
        api_version=STORAGE_API,
        body={
            "location": naming.control_plane(platform).location,
            "kind": "StorageV2",
            "sku": {"name": sku},
            "tags": tags(platform),
            "properties": {
                "accessTier": "Hot",
                # アクセスキーと SAS を使えなくする。Entra ID の認証だけを通す。
                "allowSharedKeyAccess": False,
                "defaultToOAuthAuthentication": True,
                "allowBlobPublicAccess": False,
                "allowCrossTenantReplication": False,
                "minimumTlsVersion": "TLS1_2",
                "supportsHttpsTrafficOnly": True,
                # GitHub がホストするランナーから読み書きするので、公開の接続口を使う。
                "publicNetworkAccess": "Enabled",
                "networkAcls": {"defaultAction": "Allow", "bypass": "None"},
            },
        },
    )


def storage_account(platform: Platform) -> Resource:
    control = naming.control_plane(platform)
    return _storage_account(
        platform,
        f"state 用のストレージアカウント {control.state_storage_account_name}",
        control.state_storage_account_id,
        # ゾーン障害とリージョン障害の両方で state を失わないようにする。
        "Standard_GZRS",
    )


def blob_service(platform: Platform) -> Resource:
    control = naming.control_plane(platform)
    retention = {"enabled": True, "days": STATE_RETENTION_DAYS}
    return Resource(
        title="state の保護（バージョン管理、論理削除）",
        path=f"{control.state_storage_account_id}/blobServices/default",
        api_version=STORAGE_API,
        body={
            "properties": {
                "isVersioningEnabled": True,
                "deleteRetentionPolicy": retention,
                "containerDeleteRetentionPolicy": retention,
            }
        },
    )


def state_container(platform: Platform, stack: str) -> Resource:
    control = naming.control_plane(platform)
    name = naming.state_container(stack)
    return Resource(
        title=f"state 用のコンテナー {name}",
        path=f"{control.state_storage_account_id}/blobServices/default/containers/{name}",
        api_version=STORAGE_API,
        body={"properties": {"publicAccess": "None"}},
    )


def state_protection_definition(platform: Platform) -> Resource:
    """名前を指定したストレージアカウントの削除を拒否する、ポリシーの定義。

    削除ロック（CanNotDelete）は使わない。ロックは、ストレージアカウントの下にあるもの
    （コンテナー、コンテナーへのロール割り当て）の削除も止めるので、スタックや ID を減らす変更を
    パイプラインが apply できなくなる。ポリシーなら、止めるのはアカウントそのものの削除だけで済む。
    """
    return Resource(
        title="ポリシー定義: 指定したストレージアカウントを削除させない",
        path=naming.state_protection_definition_id(platform),
        api_version=POLICY_DEFINITION_API,
        body={
            "properties": {
                "displayName": "指定したストレージアカウントを削除させない",
                "description": (
                    "名前を指定したストレージアカウントの削除を拒否する。"
                    "アカウントを含むリソースグループの削除も拒否する。"
                    "アカウントの下のコンテナーやロール割り当ての削除は止めない。"
                ),
                "policyType": "Custom",
                # Indexed でないと、リソースグループごと消す操作を拒否できない。
                "mode": "Indexed",
                "metadata": {"category": "Storage"},
                "parameters": {
                    "storageAccountName": {
                        "type": "String",
                        "metadata": {"displayName": "ストレージアカウントの名前"},
                    }
                },
                "policyRule": {
                    "if": {
                        "allOf": [
                            {"field": "type", "equals": "Microsoft.Storage/storageAccounts"},
                            {"field": "name", "equals": "[parameters('storageAccountName')]"},
                        ]
                    },
                    "then": {
                        "effect": "denyAction",
                        "details": {
                            "actionNames": ["delete"],
                            "cascadeBehaviors": {"resourceGroup": "deny"},
                        },
                    },
                },
            }
        },
    )


def _protection_assignment(
    platform: Platform, title: str, path: str, account: str, display_name: str, description: str
) -> Resource:
    return Resource(
        title=title,
        path=path,
        api_version=POLICY_ASSIGNMENT_API,
        body={
            "properties": {
                # 削除を拒否したときのエラーに、この名前が出る。
                "displayName": display_name,
                "description": description,
                "policyDefinitionId": naming.state_protection_definition_id(platform),
                "enforcementMode": "Default",
                "parameters": {"storageAccountName": {"value": account}},
            }
        },
    )


def state_protection_assignment(platform: Platform) -> Resource:
    """state 用のストレージアカウントを、削除から守る。"""
    return _protection_assignment(
        platform,
        "state 用のストレージアカウントを削除させないポリシーの割り当て",
        naming.state_protection_assignment_id(platform),
        naming.control_plane(platform).state_storage_account_name,
        "Terraform の state を置くストレージアカウントは削除できない",
        "消すと、基盤を Terraform で管理できなくなる。",
    )


# --- ポータルの置き場所 -------------------------------------------------------


def portal_resource_group(platform: Platform) -> Resource:
    portal = naming.portal(platform)
    return Resource(
        title=f"リソースグループ {portal.resource_group_name}",
        path=portal.resource_group_id,
        api_version=RESOURCE_GROUP_API,
        body={"location": naming.control_plane(platform).location, "tags": tags(platform)},
    )


def portal_storage_account(platform: Platform) -> Resource:
    """申請の記録（テーブル）と、ポータルの配布物（Blob）を置く。"""
    portal = naming.portal(platform)
    return _storage_account(
        platform,
        f"ポータル用のストレージアカウント {portal.storage_account_name}",
        portal.storage_account_id,
        # ゾーン障害で申請の記録を失わないようにする。リージョン障害への備えは、費用に見合わない。
        "Standard_ZRS",
    )


def releases_container(platform: Platform) -> Resource:
    portal = naming.portal(platform)
    return Resource(
        title=f"ポータルの配布物を置くコンテナー {portal.releases_container_name}",
        path=portal.releases_container_id,
        api_version=STORAGE_API,
        body={"properties": {"publicAccess": "None"}},
    )


def records_table(platform: Platform) -> Resource:
    portal = naming.portal(platform)
    return Resource(
        title=f"ポータルの記録を置くテーブル {portal.records_table_name}",
        path=portal.records_table_id,
        api_version=STORAGE_API,
        body={},
    )


def portal_vault(platform: Platform) -> Resource:
    """GitHub App の秘密鍵を置くキーコンテナー。置くのは、取り出せない鍵 1 つだけ。"""
    portal = naming.portal(platform)
    return Resource(
        title=f"キーコンテナー {portal.vault_name}",
        path=portal.vault_id,
        api_version=KEY_VAULT_API,
        body={
            "location": naming.control_plane(platform).location,
            "tags": tags(platform),
            "properties": {
                "tenantId": platform.tenant_id,
                # 従量課金だけ。鍵を使った回数にだけ、費用がかかる。
                "sku": {"family": "A", "name": "standard"},
                # 権限は、Azure のロールで決める。キーコンテナーごとのアクセスポリシーは使わない。
                "enableRbacAuthorization": True,
                # 消しても、7 日は元に戻せる。その間は、だれも完全には消せない。
                "enableSoftDelete": True,
                "softDeleteRetentionInDays": 7,
                "enablePurgeProtection": True,
                # ポータル（Container Apps）は決まったアドレスを持たないので、公開の接続口を使う。
                # 通すのは、Entra ID の認証とロールだけ。
                "publicNetworkAccess": "Enabled",
                "networkAcls": {"defaultAction": "Allow", "bypass": "None"},
            },
        },
    )


# 消したアプリの登録が、30 日間残るところ（Microsoft Graph）。
DELETED_APPLICATIONS = "/directory/deletedItems/microsoft.graph.application"


def deleted_vault_path(platform: Platform) -> str:
    """消してから 7 日の間、削除済みとして残っているキーコンテナー。"""
    control, portal = naming.control_plane(platform), naming.portal(platform)
    return (
        f"/subscriptions/{control.subscription_id}/providers/Microsoft.KeyVault"
        f"/locations/{control.location}/deletedVaults/{portal.vault_name}"
    )


def deleted_foundry_path(platform: Platform) -> str:
    """消した後、しばらく削除済みとして残っている、エージェントの置き場所。"""
    control, portal = naming.control_plane(platform), naming.portal(platform)
    return (
        f"/subscriptions/{control.subscription_id}/providers/Microsoft.CognitiveServices"
        f"/locations/{control.location}/resourceGroups/{portal.resource_group_name}"
        f"/deletedAccounts/{portal.foundry_name}"
    )


# GitHub App の秘密鍵について、ポータルができること。鍵そのものは、だれも取り出せない。
SIGNING_ACTIONS = (
    "Microsoft.KeyVault/vaults/keys/import/action",
    "Microsoft.KeyVault/vaults/keys/read",
    "Microsoft.KeyVault/vaults/keys/sign/action",
)


def portal_signing_role(platform: Platform) -> Resource:
    """ポータルに与える、鍵の取り込みと署名だけができるロール。

    組み込みロールには、ちょうどよいものがない（署名できるロールは取り込めず、取り込めるロールは
    削除もできる）。割り当てられる範囲は、ポータルのリソースグループだけにする。
    """
    portal = naming.portal(platform)
    return Resource(
        title=f"ロール {portal.signing_role_name}",
        path=portal.signing_role_id,
        api_version=ROLE_DEFINITION_API,
        body={
            "properties": {
                "roleName": portal.signing_role_name,
                "description": "GitHub App の秘密鍵を取り込み、その鍵で署名する操作だけを持つ。",
                "type": "CustomRole",
                "assignableScopes": [portal.resource_group_id],
                "permissions": [
                    {
                        "actions": [],
                        "notActions": [],
                        "dataActions": list(SIGNING_ACTIONS),
                        "notDataActions": [],
                    }
                ],
            }
        },
    )


# 定期通知のメールについて、ポータルができること。Azure は、送信の権限を、送信の窓口
# （Communication Services）の書き込みで判定する。閲覧者では断られ、この 2 つで送れることを、
# 実環境で確かめた。
# 鍵の取り出し、窓口の削除、送信元のドメインの変更はできない。
MAIL_ACTIONS = (
    "Microsoft.Communication/CommunicationServices/Read",
    "Microsoft.Communication/CommunicationServices/Write",
)


def portal_mail_role(platform: Platform) -> Resource:
    """ポータルに与える、定期通知のメールを送るためのロール。

    組み込みロール（Communication and Email Service Owner）は、鍵の取り出しや削除もできて広すぎる。
    割り当てられる範囲は、ポータルのリソースグループだけにする。
    """
    portal = naming.portal(platform)
    return _portal_role(
        platform,
        portal.mail_role_name,
        portal.mail_role_id,
        "定期通知のメールを、Communication Services で送る操作だけを持つ。",
        MAIL_ACTIONS,
    )


def portal_protection_assignment(platform: Platform) -> Resource:
    """ポータル用のストレージアカウントを、削除から守る。"""
    return _protection_assignment(
        platform,
        "ポータル用のストレージアカウントを削除させないポリシーの割り当て",
        naming.portal_protection_assignment_id(platform),
        naming.portal(platform).storage_account_name,
        "ポータルの申請の記録を置くストレージアカウントは削除できない",
        "消すと、申請と承認の記録を失う。",
    )


def portal_environment(platform: Platform) -> Resource:
    """ポータルを動かす Container Apps の環境。

    ポータルのホスト名は、環境ごとに決まる。サインイン用のアプリ登録に、その URL を登録するので、
    環境は種まきで作る。
    """
    portal = naming.portal(platform)
    return Resource(
        title=f"Container Apps の環境 {portal.environment_name}",
        path=portal.environment_id,
        api_version=CONTAINER_APPS_API,
        body={
            "location": naming.control_plane(platform).location,
            "tags": tags(platform),
            "properties": {
                # 従量課金だけ。使っていない間は、費用がかからない。
                "workloadProfiles": [{"name": "Consumption", "workloadProfileType": "Consumption"}],
                # コンテナーの出力は保存しない。保存すると、取り込んだ量に応じて費用がかかる。
                "appLogsConfiguration": {"destination": None},
                "zoneRedundant": False,
            },
        },
    )


# --- エージェントの置き場所 ---------------------------------------------------


def foundry(platform: Platform) -> Resource:
    """エージェントの置き場所（Foundry のリソース）。

    使った分だけの課金で、置くだけなら費用はかからない。
    """
    portal = naming.portal(platform)
    return Resource(
        title=f"Foundry のリソース {portal.foundry_name}",
        path=portal.foundry_id,
        api_version=COGNITIVE_SERVICES_API,
        body={
            "location": naming.control_plane(platform).location,
            "tags": tags(platform),
            "kind": "AIServices",
            "sku": {"name": "S0"},
            "properties": {
                # 接続先のホスト名になる。Entra ID の認証に要る。
                "customSubDomainName": portal.foundry_name,
                "allowProjectManagement": True,
                # 鍵での認証は使わない。マネージド ID と Entra ID の認証だけ。
                "disableLocalAuth": True,
                # ポータル（Container Apps）は決まったアドレスを持たないので、公開の接続口を使う。
                "publicNetworkAccess": "Enabled",
            },
        },
    )


def agent_project(platform: Platform, name: str, description: str) -> Resource:
    """エージェントのプロジェクト。マネージド ID が、ARM MCP サーバーで Azure を読む。"""
    portal = naming.portal(platform)
    return Resource(
        title=f"エージェントのプロジェクト {name}",
        path=f"{portal.foundry_id}/projects/{name}",
        api_version=COGNITIVE_SERVICES_API,
        body={
            "location": naming.control_plane(platform).location,
            "tags": tags(platform),
            "identity": {"type": "SystemAssigned"},
            "properties": {"displayName": name, "description": description},
        },
    )


def arm_mcp_connection(project_path: str) -> Resource:
    """ARM MCP サーバーへの接続。プロジェクトのマネージド ID で認証する（鍵を持たない）。"""
    audience = f"api://{ARM_MCP_APP_ID}"
    return Resource(
        title=f"ARM MCP サーバーへの接続: {project_path.rsplit('/', 1)[-1]}",
        path=f"{project_path}/connections/{ARM_MCP_CONNECTION}",
        api_version=COGNITIVE_SERVICES_API,
        body={
            "properties": {
                "category": "RemoteTool",
                "target": ARM_MCP_URL,
                "authType": "ProjectManagedIdentity",
                "audience": audience,
                "metadata": {"type": "generic_mcp", "audience": audience},
            }
        },
    )


# 払い出しのスタックが、払い出しごとのプロジェクトと、その接続を作るための操作。
AGENT_PROJECT_ACTIONS = (
    "Microsoft.CognitiveServices/accounts/read",
    "Microsoft.CognitiveServices/accounts/projects/read",
    "Microsoft.CognitiveServices/accounts/projects/write",
    "Microsoft.CognitiveServices/accounts/projects/delete",
    "Microsoft.CognitiveServices/accounts/projects/connections/read",
    "Microsoft.CognitiveServices/accounts/projects/connections/write",
    "Microsoft.CognitiveServices/accounts/projects/connections/delete",
)


# ポータルのスタックが、モデルとコンテンツフィルターを置くための操作。
AGENT_MODEL_ACTIONS = (
    "Microsoft.CognitiveServices/accounts/read",
    "Microsoft.CognitiveServices/accounts/deployments/read",
    "Microsoft.CognitiveServices/accounts/deployments/write",
    "Microsoft.CognitiveServices/accounts/deployments/delete",
    "Microsoft.CognitiveServices/accounts/raiPolicies/read",
    "Microsoft.CognitiveServices/accounts/raiPolicies/write",
    "Microsoft.CognitiveServices/accounts/raiPolicies/delete",
)


def _portal_role(
    platform: Platform, name: str, role_id: str, description: str, actions: tuple[str, ...]
) -> Resource:
    """ポータルのリソースグループの中でだけ割り当てられる、操作を列挙したロール。"""
    return Resource(
        title=f"ロール {name}",
        path=role_id,
        api_version=ROLE_DEFINITION_API,
        body={
            "properties": {
                "roleName": name,
                "description": description,
                "type": "CustomRole",
                "assignableScopes": [naming.portal(platform).resource_group_id],
                "permissions": [
                    {
                        "actions": list(actions),
                        "notActions": [],
                        "dataActions": [],
                        "notDataActions": [],
                    }
                ],
            }
        },
    )


def agent_projects_role(platform: Platform) -> Resource:
    """払い出しのスタックに与える。組み込みロール（Foundry Project Manager）は、モデルの呼び出しや
    ロールの割り当てもできて広すぎる。"""
    portal = naming.portal(platform)
    return _portal_role(
        platform,
        portal.agent_projects_role_name,
        portal.agent_projects_role_id,
        "エージェントのプロジェクトと、その接続を作る・消す操作だけを持つ。",
        AGENT_PROJECT_ACTIONS,
    )


def agent_models_role(platform: Platform) -> Resource:
    """ポータルのスタックに与える。組み込みロール（Foundry Account Owner）は、リソースの設定の変更や
    ロールの割り当てもできて広すぎる。"""
    portal = naming.portal(platform)
    return _portal_role(
        platform,
        portal.agent_models_role_name,
        portal.agent_models_role_id,
        "エージェントのモデルとコンテンツフィルターを置く・消す操作だけを持つ。",
        AGENT_MODEL_ACTIONS,
    )


def portal_hostname(platform: Platform, environment: Mapping[str, Any]) -> str:
    """ポータルのホスト名。アプリの名前と、環境ごとに決まるドメインから決まる。"""
    return f"{naming.portal(platform).app_name}.{environment['properties']['defaultDomain']}"


def registration(platform: Platform, hostname: str) -> dict[str, Any]:
    """ポータルのサインイン用のアプリ登録の、あるべき内容。シークレットは持たない。"""
    return {
        "displayName": f"{platform.root_display_name} ポータル",
        # このテナントの人だけがサインインできる。
        "signInAudience": "AzureADMyOrg",
        "web": {
            "homePageUrl": f"https://{hostname}",
            "redirectUris": [f"https://{hostname}/.auth/login/aad/callback"],
            # サインインの結果を、ID トークンで受け取る。アクセストークンは受け取らない。
            "implicitGrantSettings": {
                "enableIdTokenIssuance": True,
                "enableAccessTokenIssuance": False,
            },
        },
        "api": {"requestedAccessTokenVersion": 2},
        "appRoles": [
            {
                "id": ADMIN_ROLE_ID,
                "value": ADMIN_ROLE,
                "displayName": "基盤管理者",
                "description": "申請の承認、基盤のデプロイと削除、基盤の設定の変更ができる。",
                # 人にだけ割り当てられる。アプリ（CI 用の ID など）は、基盤管理者になれない。
                "allowedMemberTypes": ["User"],
                "isEnabled": True,
            }
        ],
    }


def identity(platform: Platform, name: str) -> Resource:
    return Resource(
        title=f"CI 用の ID {naming.cicd_identity_name(platform, name)}",
        path=naming.cicd_identity_id(platform, name),
        api_version=IDENTITY_API,
        body={"location": naming.control_plane(platform).location, "tags": tags(platform)},
    )


def portal_identity(platform: Platform) -> Resource:
    """ポータル（Container App）が使う ID。GitHub Actions からは使えない（信頼を作らない）。"""
    portal = naming.portal(platform)
    return Resource(
        title=f"ポータルの ID {portal.identity_name}",
        path=portal.identity_id,
        api_version=IDENTITY_API,
        body={"location": naming.control_plane(platform).location, "tags": tags(platform)},
    )


def federated_credential(platform: Platform, name: str) -> Resource:
    """GitHub Actions への信頼。

    読み取りだけの ID は、このリポジトリの、同じ名前の環境で動くジョブを信頼する（PR からも使う）。
    変更用の ID は、さらに、`main` の内容で動く apply のジョブだけに絞る。
    """
    if name == naming.READ_ONLY_IDENTITY:
        trusted: dict[str, Any] = {"subject": naming.oidc_subject(platform, name)}
    else:
        expression = {"languageVersion": 1, "value": naming.oidc_main_only(platform, name)}
        trusted = {"claimsMatchingExpression": expression}
    return Resource(
        title=f"GitHub Actions の環境 {name} への信頼",
        path=f"{naming.cicd_identity_id(platform, name)}/federatedIdentityCredentials/github",
        api_version=FEDERATED_CREDENTIAL_API,
        body={
            "properties": {
                "issuer": naming.GITHUB_OIDC_ISSUER,
                "audiences": [naming.ENTRA_TOKEN_EXCHANGE_AUDIENCE],
                **trusted,
            }
        },
    )


def tenant_root_id(platform: Platform) -> str:
    return naming.management_group_resource_id(platform.tenant_id)


def management_groups(platform: Platform) -> list[Resource]:
    """最上位の管理グループ。基盤の置き場所で、中身（子の管理グループとポリシー）が基盤。"""
    ids = naming.management_group_ids(platform)
    display_names = {
        ids["root"]: platform.root_display_name,
        ids["canary"]: naming.management_group_display_name("canary", platform.root_display_name),
    }
    return [
        Resource(
            title=f"最上位の管理グループ {group_id}",
            path=naming.management_group_resource_id(group_id),
            api_version=MANAGEMENT_GROUP_API,
            body={
                "name": group_id,
                "properties": {
                    "displayName": display_name,
                    "details": {"parent": {"id": tenant_root_id(platform)}},
                },
            },
        )
        for group_id, display_name in display_names.items()
    ]


def hierarchy_settings(platform: Platform) -> Resource:
    """テナント全体の、管理グループの設定。

    - 管理グループを指定せずに作ったサブスクリプションは、基盤の最上位の管理グループに入る。
      階層の外（テナント直下）に、ポリシーの効かないサブスクリプションができないようにする。
    - 管理グループの作成に権限を求める。既定では、だれでも作れる。
    """
    root = naming.management_group_ids(platform)["root"]
    return Resource(
        title="管理グループの設定（新しいサブスクリプションの置き場所、作成の権限）",
        path=f"{tenant_root_id(platform)}/settings/default",
        api_version=MANAGEMENT_GROUP_API,
        body={
            "properties": {
                # 送るのは完全な ID（名前だけでは断られる。2026-12-24、実環境）。返るのは名前だけ。
                "defaultManagementGroup": naming.management_group_resource_id(root),
                "requireAuthorizationForGroupCreation": True,
            }
        },
    )


def role_assignments(platform: Platform) -> list[RoleAssignment]:
    """種まきが作る ID に与える権限。ここにないロールは与えない。"""
    control = naming.control_plane(platform)
    group_ids = naming.management_group_ids(platform)
    root = naming.management_group_resource_id(group_ids["root"])
    canary = naming.management_group_resource_id(group_ids["canary"])
    service_principals_only = roles.only_to_service_principals()
    return [
        # plan: 全体を読めるが、何も変更できない。
        RoleAssignment("plan", tenant_root_id(platform), roles.READER),
        RoleAssignment("plan", control.state_storage_account_id, roles.STORAGE_BLOB_DATA_READER),
        # Entra ID の診断設定（ログの送信）は、管理グループの外にある。management が変え、
        # plan が読む。書き込みには、監視共同作成者では足りない（実環境で確かめた）。
        # この範囲にあるのは、Entra ID の診断設定だけ。
        RoleAssignment("plan", ENTRA_DIAGNOSTICS_SCOPE, roles.READER),
        RoleAssignment("management", ENTRA_DIAGNOSTICS_SCOPE, roles.CONTRIBUTOR),
        # bootstrap: state コンテナーと CI 用の ID を作る。
        RoleAssignment(
            "bootstrap", control.state_storage_account_id, roles.STORAGE_BLOB_DATA_CONTRIBUTOR
        ),
        RoleAssignment("bootstrap", control.resource_group_id, roles.MANAGED_IDENTITY_CONTRIBUTOR),
        # bootstrap: 最上位の管理グループの下に階層を作り、サブスクリプションを配置する。
        RoleAssignment("bootstrap", root, roles.MANAGEMENT_GROUP_CONTRIBUTOR),
        RoleAssignment("bootstrap", canary, roles.MANAGEMENT_GROUP_CONTRIBUTOR),
        # サブスクリプションを管理グループの間で動かすには、そのサブスクリプションで、条件なしに
        # ロール割り当てを書ける権限が要る（条件つきの権限では Azure が拒否する）。
        # これを持つのは bootstrap だけにする。ほかの CI 用の ID には与えない。
        RoleAssignment("bootstrap", root, roles.USER_ACCESS_ADMINISTRATOR),
        # bootstrap: ほかの CI 用の ID にロールを割り当てる。割り当て先はサービスプリンシパルだけ。
        RoleAssignment("bootstrap", canary, roles.RBAC_ADMINISTRATOR, service_principals_only),
        RoleAssignment(
            "bootstrap",
            f"/subscriptions/{control.subscription_id}",
            roles.RBAC_ADMINISTRATOR,
            service_principals_only,
        ),
        # bootstrap: 常設部分のサブスクリプションの予算を作る（基盤を削除しても残す）。
        RoleAssignment(
            "bootstrap",
            f"/subscriptions/{control.subscription_id}",
            roles.COST_MANAGEMENT_CONTRIBUTOR,
        ),
    ]


def subscription_placement(platform: Platform, subscription_id: str) -> Resource:
    """基盤用サブスクリプションを、最上位の管理グループの直下に置く。"""
    root = naming.management_group_ids(platform)["root"]
    return Resource(
        title=f"サブスクリプション {subscription_id} を {root} の下へ移す",
        path=f"{naming.management_group_resource_id(root)}/subscriptions/{subscription_id}",
        api_version=MANAGEMENT_GROUP_API,
        body={},
    )


def role_assignment(assignment: RoleAssignment, principal_id: str) -> Resource:
    role_name = roles.NAMES[assignment.role]
    limited = "（条件つき）" if assignment.condition else ""
    return Resource(
        title=f"{assignment.identity} に {role_name}{limited}: {short_scope(assignment.scope)}",
        path=roles.assignment_id(assignment.scope, assignment.role, principal_id),
        api_version=ROLE_ASSIGNMENT_API,
        body={
            "properties": {
                "roleDefinitionId": roles.definition_id(assignment.role),
                "principalId": principal_id,
                "principalType": "ServicePrincipal",
                "condition": assignment.condition,
                "conditionVersion": roles.CONDITION_VERSION if assignment.condition else None,
            }
        },
    )


def last(resource_id: str) -> str:
    return resource_id.rsplit("/", 1)[-1].lower()


def short_scope(scope: str) -> str:
    parts = scope.strip("/").split("/")
    return "/".join(parts[-2:])
