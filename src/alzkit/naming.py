"""命名規則。スタック間の値の受け渡しは、ここで組み立てた名前と ID で行う。

Terraform の modules/config と同じ規則（tests/unit/test_terraform_parity.py が一致を確認する）。
"""

from __future__ import annotations

import hashlib
import ipaddress
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from alzkit.config import Hierarchy, Platform, Region

GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
ENTRA_TOKEN_EXCHANGE_AUDIENCE = "api://AzureADTokenExchange"
APPLY_WORKFLOW = "terraform.yaml"
"""apply のジョブがあるワークフロー。変更用の ID は、`main` の、このワークフローだけを信頼する。"""
READ_ONLY_IDENTITY = "plan"
"""読み取りだけの ID。PR からも使うので、信頼を `main` に絞らない。"""
EVALUATION_WORKFLOW = "agents.yaml"
"""エージェントの評価のワークフロー。

ポータルの ID だけは、`main` の、このワークフローも信頼する。
"""
EVALUATION_IDENTITY = "portal"
"""エージェントの評価が使う ID（評価のための配置を置いて消し、エージェントに聞き、結果を置く）。"""


@dataclass(frozen=True)
class ControlPlane:
    """常設部分（ポータル、state、CI 用の ID）の置き場所と、そこに置くリソースの名前。"""

    subscription_id: str
    location: str
    resource_group_name: str
    resource_group_id: str
    state_storage_account_name: str
    state_storage_account_id: str
    cicd_identity_id_prefix: str


def control_plane(platform: Platform) -> ControlPlane:
    subscription_id = platform.control_plane_subscription_id
    resource_group_name = f"rg-{platform.root_id}-control-{platform.primary_region.short_name}"
    resource_group_id = f"/subscriptions/{subscription_id}/resourceGroups/{resource_group_name}"
    # ストレージアカウント名は全世界で一意にする必要がある。サブスクリプション ID から決める。
    suffix = hashlib.sha256(subscription_id.encode()).hexdigest()[:8]
    state_storage_account_name = f"st{platform.root_id}tf{suffix}"
    return ControlPlane(
        subscription_id=subscription_id,
        location=platform.primary_region.name,
        resource_group_name=resource_group_name,
        resource_group_id=resource_group_id,
        state_storage_account_name=state_storage_account_name,
        state_storage_account_id=(
            f"{resource_group_id}/providers/Microsoft.Storage/storageAccounts/"
            f"{state_storage_account_name}"
        ),
        cicd_identity_id_prefix=(
            f"{resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/"
            f"id-{platform.root_id}-cicd-"
        ),
    )


@dataclass(frozen=True)
class Portal:
    """ポータルのリソースの置き場所と名前。常設部分のサブスクリプションに置く。"""

    resource_group_name: str
    resource_group_id: str
    storage_account_name: str
    storage_account_id: str
    releases_container_name: str
    releases_container_id: str
    environment_name: str
    environment_id: str
    app_name: str
    app_id: str
    identity_name: str
    identity_id: str
    registration_name: str
    records_table_name: str
    records_table_id: str
    tables_uri: str
    vault_name: str
    vault_id: str
    vault_uri: str
    signing_role_name: str
    signing_role_id: str
    mail_role_name: str
    mail_role_id: str
    notify_job_name: str
    notify_job_id: str
    email_service_name: str
    email_service_id: str
    communication_name: str
    communication_id: str
    foundry_name: str
    foundry_id: str
    foundry_endpoint: str
    agent_projects_role_name: str
    agent_projects_role_id: str
    agent_models_role_name: str
    agent_models_role_id: str
    agent_project_prefix: str
    """払い出しごとのプロジェクトの名前は、これに払い出しの名前を続けたもの。"""


# エージェントのプロジェクト。払い出しごとのものは、払い出しの名前の前に付ける（ADR-0036）。
SHARED_PROJECT = "shared"
ADMIN_PROJECT = "admin"
LANDING_ZONE_PROJECT_PREFIX = "lz-"


def agent_project(landing_zone: str | None) -> str:
    """エージェントのプロジェクトの名前。払い出しを選ばない相談は、共通のプロジェクト。"""
    return (
        SHARED_PROJECT if landing_zone is None else f"{LANDING_ZONE_PROJECT_PREFIX}{landing_zone}"
    )


def portal(platform: Platform) -> Portal:
    control = control_plane(platform)
    root = platform.root_id
    resource_group_name = f"rg-{root}-portal-{platform.primary_region.short_name}"
    resource_group_id = (
        f"/subscriptions/{control.subscription_id}/resourceGroups/{resource_group_name}"
    )
    # ストレージアカウント名は全世界で一意にする必要がある。state 用と同じ決め方にする。
    suffix = hashlib.sha256(control.subscription_id.encode()).hexdigest()[:8]
    storage_account_name = f"st{root}pt{suffix}"
    storage_account_id = (
        f"{resource_group_id}/providers/Microsoft.Storage/storageAccounts/{storage_account_name}"
    )
    releases = "releases"
    environment_name = f"cae-{root}-portal-{platform.primary_region.short_name}"
    app_name = f"ca-{root}-portal"
    identity_name = f"id-{root}-portal"
    records = "records"
    # キーコンテナーの名前も、全世界で一意にする必要がある。
    vault_name = f"kv{root}pt{suffix}"
    signing_role_name = f"{root}-portal-signing"
    mail_role_name = f"{root}-portal-mail"
    notify_job_name = f"caj-{root}-notify"
    communication = f"{resource_group_id}/providers/Microsoft.Communication"
    email_service_name = f"ecs-{root}-portal"
    communication_name = f"acs-{root}-portal-{suffix}"
    # エージェントの置き場所（Foundry のリソース）。名前は接続先のホスト名になるので、
    # 全世界で一意にする。
    foundry_name = f"aif-{root}-portal-{suffix}"
    agent_projects_role_name = f"{root}-agent-projects"
    agent_models_role_name = f"{root}-agent-models"

    def role_id(name: str) -> str:
        # ロール定義の ID。置き場所と名前から決まるので、種まきと Terraform が同じ ID を使える。
        guid = uuid.uuid5(uuid.NAMESPACE_URL, f"{resource_group_id}/{name}")
        return (
            f"/subscriptions/{control.subscription_id}/providers/Microsoft.Authorization/"
            f"roleDefinitions/{guid}"
        )

    return Portal(
        resource_group_name=resource_group_name,
        resource_group_id=resource_group_id,
        storage_account_name=storage_account_name,
        storage_account_id=storage_account_id,
        releases_container_name=releases,
        releases_container_id=f"{storage_account_id}/blobServices/default/containers/{releases}",
        environment_name=environment_name,
        environment_id=(
            f"{resource_group_id}/providers/Microsoft.App/managedEnvironments/{environment_name}"
        ),
        app_name=app_name,
        app_id=f"{resource_group_id}/providers/Microsoft.App/containerApps/{app_name}",
        # ポータルが Azure を読むのに使う ID。CI 用の ID と同じ場所に、bootstrap が作る。
        identity_name=identity_name,
        identity_id=(
            f"{control.resource_group_id}/providers/Microsoft.ManagedIdentity/"
            f"userAssignedIdentities/{identity_name}"
        ),
        # サインイン用のアプリ登録の、テナントの中で一意な名前。
        registration_name=f"{root}-portal",
        # ポータルの記録（操作、申請）を置くテーブル。
        records_table_name=records,
        records_table_id=f"{storage_account_id}/tableServices/default/tables/{records}",
        tables_uri=f"https://{storage_account_name}.table.core.windows.net",
        # GitHub App の秘密鍵を置くキーコンテナー。鍵は取り出せない。ポータルは、署名だけを頼む。
        vault_name=vault_name,
        vault_id=f"{resource_group_id}/providers/Microsoft.KeyVault/vaults/{vault_name}",
        vault_uri=f"https://{vault_name}.vault.azure.net",
        # 上の鍵の取り込みと署名だけができるロール。種まきが、常設部分のサブスクリプションに作る。
        signing_role_name=signing_role_name,
        signing_role_id=role_id(signing_role_name),
        # 定期通知のメールを送るだけのロール。種まきが、常設部分のサブスクリプションに作る。
        mail_role_name=mail_role_name,
        mail_role_id=role_id(mail_role_name),
        # 定期通知のジョブ（Container Apps のジョブ）。
        notify_job_name=notify_job_name,
        notify_job_id=f"{resource_group_id}/providers/Microsoft.App/jobs/{notify_job_name}",
        # 定期通知をメールでも送るときに作る、メールの送信元（Azure が管理するドメインを持つ）と、
        # 送信の窓口。窓口の名前は、接続先のホスト名になるので、全世界で一意にする必要がある。
        email_service_name=email_service_name,
        email_service_id=f"{communication}/emailServices/{email_service_name}",
        communication_name=communication_name,
        communication_id=f"{communication}/communicationServices/{communication_name}",
        # エージェント（ADR-0036）。種まきが作る。プロジェクトは、種まき（共通と管理者用）と
        # 払い出しのスタック（払い出しごと）が作る。
        foundry_name=foundry_name,
        foundry_id=f"{resource_group_id}/providers/Microsoft.CognitiveServices/accounts/{foundry_name}",
        foundry_endpoint=f"https://{foundry_name}.services.ai.azure.com",
        # 払い出しのスタックが、払い出しごとのプロジェクトを作るためのロール。種まきが作る。
        agent_projects_role_name=agent_projects_role_name,
        agent_projects_role_id=role_id(agent_projects_role_name),
        # ポータルのスタックが、モデルとコンテンツフィルターを置くためのロール。種まきが作る。
        agent_models_role_name=agent_models_role_name,
        agent_models_role_id=role_id(agent_models_role_name),
        agent_project_prefix=LANDING_ZONE_PROJECT_PREFIX,
    )


def state_protection_definition_id(platform: Platform) -> str:
    """ストレージアカウントの削除を拒否するポリシー定義。常設部分のサブスクリプションに置く。"""
    return (
        f"/subscriptions/{platform.control_plane_subscription_id}/providers/"
        f"Microsoft.Authorization/policyDefinitions/{platform.root_id}-deny-storage-delete"
    )


def state_protection_assignment_id(platform: Platform) -> str:
    """上の定義の割り当て。常設部分のリソースグループに割り当てる。"""
    return (
        f"{control_plane(platform).resource_group_id}/providers/"
        "Microsoft.Authorization/policyAssignments/deny-state-storage-delete"
    )


def portal_protection_assignment_id(platform: Platform) -> str:
    """同じ定義の割り当て。ポータルのリソースグループに割り当てる。"""
    return (
        f"{portal(platform).resource_group_id}/providers/"
        "Microsoft.Authorization/policyAssignments/deny-portal-storage-delete"
    )


def cicd_identity_name(platform: Platform, name: str) -> str:
    """CI 用の ID の名前。`name` は GitHub の環境名と同じ（plan、bootstrap など）。"""
    return f"id-{platform.root_id}-cicd-{name}"


def cicd_identity_id(platform: Platform, name: str) -> str:
    return f"{control_plane(platform).cicd_identity_id_prefix}{name}"


def state_container(stack: str) -> str:
    """スタックの state を置くコンテナーの名前。"""
    return f"tfstate-{stack}"


def oidc_subject_prefix(platform: Platform) -> str:
    """GitHub Actions の OIDC トークンの subject のうち、環境名の手前まで。

    2026-07-15 以降に作ったリポジトリは、所有者とリポジトリの ID を含む形式になる。
    名前を取り直した別人のリポジトリが、同じ subject を名乗れないようにするため。
    """
    github = platform.github
    return (
        f"repo:{github.owner}@{github.owner_id}/"
        f"{github.repository}@{github.repository_id}:environment:"
    )


def oidc_subject(platform: Platform, environment: str) -> str:
    return f"{oidc_subject_prefix(platform)}{environment}"


def apply_workflow_ref(platform: Platform, workflow: str = APPLY_WORKFLOW) -> str:
    """`main` のワークフロー。OIDC トークンの `job_workflow_ref` の値。

    既定は apply のワークフロー。
    """
    github = platform.github
    return f"{github.owner}/{github.repository}/.github/workflows/{workflow}@refs/heads/main"


def oidc_main_only(platform: Platform, environment: str, workflow: str = APPLY_WORKFLOW) -> str:
    """変更用の ID が受け付ける OIDC トークンの条件（柔軟なフェデレーション資格情報の式）。

    環境名に加えて、`main` の内容で動く、そのワークフロー（既定は apply）のジョブだけ、に絞る。
    ブランチに置いたコードやワークフローからは、ID を使えない。
    """
    return " and ".join(
        [
            f"claims['sub'] eq '{oidc_subject(platform, environment)}'",
            f"claims['repository_id'] eq '{platform.github.repository_id}'",
            f"claims['job_workflow_ref'] eq '{apply_workflow_ref(platform, workflow)}'",
        ]
    )


def management_group_ids(platform: Platform) -> dict[str, str]:
    """最上位の管理グループ ID。root は本番の階層、canary は検証用の階層。"""
    return {"root": platform.root_id, "canary": f"{platform.root_id}-canary"}


# bootstrap スタックが作るロール（stacks/bootstrap/roles.tf の custom_roles）。Terraform の
# modules/config の custom_role_ids と同じ規則で、ID を決める。
CUSTOM_ROLE_KEYS = (
    "dns_records",
    "flow_log_destination",
    "log_destination",
    "network_manager_scope",
    "policy_exemption",
    "portal_addresses",
    "vending_dns",
    "vending_network",
)
_CUSTOM_ROLE_NAMESPACE = uuid.UUID("0f3b4e0c-63b4-4b0e-9d8e-3f2f3d5b7c21")


def custom_role_ids(platform: Platform) -> dict[str, str]:
    """bootstrap スタックが作るロールの ID（GUID）。本番の階層の最上位の管理グループに定義する。"""
    top = management_group_resource_id(platform.root_id)
    return {
        key: str(uuid.uuid5(_CUSTOM_ROLE_NAMESPACE, f"{top}/{key.replace('_', '-')}"))
        for key in CUSTOM_ROLE_KEYS
    }


def management_group_resource_id(management_group_id: str) -> str:
    return f"/providers/Microsoft.Management/managementGroups/{management_group_id}"


CANARY_SUFFIX = " (canary)"


def child_management_group_id(top_id: str, name: str) -> str:
    """最上位の管理グループの下に作る管理グループの ID。"""
    return f"{top_id}-{name}"


def management_group_display_name(hierarchy_key: str, display_name: str) -> str:
    """表示名。検証用の階層は、本番と見分けられるよう末尾に印を付ける。"""
    return display_name if hierarchy_key == "root" else f"{display_name}{CANARY_SUFFIX}"


def architecture_name(top_id: str) -> str:
    """lib/ に置くアーキテクチャ定義の名前。ALZ ライブラリの定義（alz）と重ならない名前にする。"""
    return f"{top_id}-hierarchy"


def hierarchies(platform: Platform, hierarchy: Hierarchy) -> dict[str, dict[str, Any]]:
    """管理グループの階層。root は本番、canary は検証用。Terraform の modules/config と同じ形。"""
    result: dict[str, dict[str, Any]] = {}
    for key, top_id in management_group_ids(platform).items():
        result[key] = {
            "top_id": top_id,
            "top_resource_id": management_group_resource_id(top_id),
            "architecture_name": architecture_name(top_id),
            "groups": {
                group.name: {
                    "id": child_management_group_id(top_id, group.name),
                    "resource_id": management_group_resource_id(
                        child_management_group_id(top_id, group.name)
                    ),
                    "display_name": management_group_display_name(key, group.display_name),
                    "parent_id": (
                        top_id
                        if group.parent is None
                        else child_management_group_id(top_id, group.parent)
                    ),
                    "level": group.level,
                    # 基盤用サブスクリプションを置くのは、本番の階層だけ。
                    "subscriptions": (
                        {name: platform.subscriptions[name] for name in group.subscriptions}
                        if key == "root"
                        else {}
                    ),
                }
                for group in hierarchy.groups
            },
        }
    return result


# 基盤が、名前で指す管理グループ。階層の定義（config/management-groups.yaml）から、消すことも、
# 名前を変えることもできない。platform、management、landingzones は、ポリシーの設定と適用除外
# （modules/policy）が指す。残りは、払い出し先（schemas/landing-zone.schema.json）と、廃止の移し先。
FIXED_GROUPS = (
    "platform",
    "management",
    "landingzones",
    "corp",
    "online",
    "sandbox",
    "decommissioned",
)

# スポークの VNet を入れるネットワークグループ。払い出し先の管理グループごとに分ける。
# corp はハブにつなぐ。online はつながない。組織共通の拒否ルールは、どちらにも掛ける。
SPOKE_GROUPS = ("corp", "online")
HUB_CONNECTED_GROUP = "corp"
"""ハブにつなぐスポークの、払い出し先（stacks/connectivity/network-manager.tf）。"""

# AI ワークロード用の VNet（払い出しの定義の networks.<リージョン>.ai。docs/adr/ADR-0045）。
# 基盤が、利用者のサブネットより前に、この順で作る。Terraform の modules/config の
# ai_network と同じ内容（tests/unit/test_terraform_parity.py が一致を確かめる）。
AI_NETWORK: Mapping[str, Any] = {
    # VNet の大きさの上限（プレフィックス長）。/21 以上。
    "max_size": 21,
    "subnets": (
        # Foundry Agent Service のエージェント。/27 以上、本番の負荷なら /24 から（Microsoft）。
        {"name": "snet-agents", "size": 24, "delegation": "Microsoft.App/environments"},
        # MCP サーバー（Container Apps の環境。ワークロードプロファイルは /27 以上）。
        {"name": "snet-mcp", "size": 26, "delegation": "Microsoft.App/environments"},
        # AI の部品（Foundry、AI Search、Cosmos DB、ストレージなど）のプライベートエンドポイント。
        {"name": "snet-pe", "size": 26, "delegation": None},
        # AI の入口（API Management）から、閉域の Foundry への出口。/27 以上（Microsoft）。
        {"name": "snet-gateway", "size": 27, "delegation": "Microsoft.Web/serverFarms"},
    ),
    # ファイアウォールがあるとき、払い出しのルールに足すもの。エージェントのサブネットから
    # 通す必要のある宛先（Microsoft の文書）。{region} は、VNet のリージョンに置き換える。
    "firewall_rules": (
        {
            "name": "ai-entra-id",
            "description": "AI ワークロード: エージェントが Entra ID にサインインする",
            "type": "network",
            "protocols": ["TCP"],
            "addresses": ["AzureActiveDirectory"],
            "ports": ["443"],
        },
        {
            "name": "ai-identity",
            "description": "AI ワークロード: エージェントが ID のトークンを得る",
            "type": "application",
            "protocols": ["Https"],
            "fqdns": [
                "login.microsoftonline.com",
                "{region}.login.microsoft.com",
                "control-{region}.identity.azure.net",
            ],
        },
        {
            "name": "ai-code",
            "description": (
                "AI ワークロード: ソースコードからエージェントを作るときに、土台のコンテナーを取る"
            ),
            "type": "application",
            "protocols": ["Https"],
            "fqdns": [
                "mcr.microsoft.com",
                "*.data.mcr.microsoft.com",
                "*.login.microsoft.com",
            ],
        },
    ),
}


# AI の一式（定義の services.ai。docs/adr/ADR-0053）の、AI の入口（API Management）に要る適用除外。
# Standard v2 は、VNet への統合もプライベートエンドポイントも使えるが、組み込みポリシーが認める
# SKU の一覧（パラメーターでも足せない）にまだない。もう 1 本は、昔からある管理用の口を閉じる
# 自動修復で、Standard v2 にはその口がなく、修復が毎回失敗する。AI のリソースグループで、
# この 2 本だけを外す。
# Terraform の modules/config と同じ内容。
AI_GATEWAY_EXEMPTION: Mapping[str, Any] = {
    "name": "ai-gateway-standard-v2",
    "assignment": "landingzones/Enforce-GR-APIM0",
    "policies": ("Deny-Apim-Sku-Vnet", "Dine-Apim-Public-NetworkAccess"),
    "category": "mitigated",
    "reason": (
        "AI の入口に使う API Management の Standard v2 は、VNet への統合と"
        "プライベートエンドポイントを使えますが、"
        "ポリシーが認める SKU の一覧に、まだ入っていません。"
        "古い管理用の口を閉じる修復は、Standard v2 にその口がないので、外します。"
    ),
}


# AI の一式があるとき、払い出しのルールに足すもの。社内のどこからでも、AI の入口につなげる。
# 入口の名前の番号は、作るときに決まるので、* で書く。Terraform は、払い出しのスタックにある。
# エージェントが使う外のツールがあれば、そのルールも足す（下の ai_service_rules）。
AI_ENDPOINT_RULE: Mapping[str, Any] = {
    "name": "ai-endpoints",
    "description": "AI の一式: 社内から、AI の入口につなぐ",
    "type": "application",
    "protocols": ["Https"],
    "sources": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
    "fqdns": [
        "aif-*.services.ai.azure.com",
        "aif-*.cognitiveservices.azure.com",
        "aif-*.openai.azure.com",
        "apim-ai-*.azure-api.net",
        "crai*.azurecr.io",
    ],
}


def ai_service_rules(ai: Mapping[str, Any]) -> list[dict[str, Any]]:
    """AI の一式（定義の services.ai）のために足すルール。"""
    rules = [dict(AI_ENDPOINT_RULE)]
    if hosts := ai.get("tool_hosts"):
        rules.append(
            {
                "name": "ai-tools",
                "description": "AI の一式: エージェントが、外のツールにつなぐ",
                "type": "application",
                "protocols": ["Https"],
                "fqdns": list(hosts),
            }
        )
    return rules


def ai_resource_group(name: str) -> str:
    """AI の一式を置くリソースグループ。払い出しに 1 つ。"""
    return f"rg-{name}-ai"


def data_resource_group(name: str) -> str:
    """データの一式を置くリソースグループ。払い出しに 1 つ。"""
    return f"rg-{name}-data"


def data_workspace(name: str, team_display_name: str) -> str:
    """チームのワークスペースの名前。Terraform の modules/data-service と同じ。"""
    return f"{team_display_name} ({name})"


def databricks_resource_group(name: str) -> str:
    """Databricks の一式を置くリソースグループ。払い出しに 1 つ。"""
    return f"rg-{name}-databricks"


def databricks_catalog(name: str, team: str, *, shared: bool) -> str:
    """チームのデータの場所（カタログ）の名前。Terraform の modules/databricks-service と同じ。"""
    return (team if shared else f"{name}_{team}").replace("-", "_")


def ai_firewall_rules(region: str) -> list[dict[str, Any]]:
    """AI ワークロード用の VNet に足すファイアウォールのルール（リージョンの名前を入れたもの）。"""
    return [
        {
            **rule,
            **(
                {"fqdns": [fqdn.replace("{region}", region) for fqdn in rule["fqdns"]]}
                if "fqdns" in rule
                else {}
            ),
        }
        for rule in AI_NETWORK["firewall_rules"]
    ]


def landing_zone_firewall_rules(definition: Mapping[str, Any], region: str) -> list[dict[str, Any]]:
    """払い出しのルールに、基盤が足すもの（AI ワークロード用の VNet と、AI の一式）。"""
    if not definition.get("networks", {}).get(region, {}).get("ai"):
        return []
    ai = definition.get("services", {}).get("ai")
    return [*ai_firewall_rules(region), *(ai_service_rules(ai) if ai else [])]


def pool_prefixes(address_space: str) -> dict[str, ipaddress.IPv4Network]:
    """リージョンの範囲から決まる、プールの範囲。

    先頭の 16 分の 1 を基盤用（ハブなど）、後ろ半分を払い出し用にする。残りは、空けておく。
    """
    space = ipaddress.IPv4Network(address_space)
    return {
        "region": space,
        "platform": next(space.subnets(prefixlen_diff=4)),
        "landingzones": list(space.subnets(prefixlen_diff=1))[1],
    }


def reservation_pool(prefix: str, address_spaces: Mapping[str, str]) -> tuple[str, str] | None:
    """アドレスの予約を入れるプール。(リージョン, 用途)。どの範囲にも収まらなければ None。

    範囲を含むプールのうち、いちばん狭いものに入れる（払い出し用、基盤用、どちらでもなければ
    リージョン）。親のプールには、子のプールの範囲と重なる予約を置けない（Azure が断る）。
    """
    network = ipaddress.IPv4Network(prefix)
    for region, address_space in address_spaces.items():
        pools = pool_prefixes(address_space)
        for purpose in ("landingzones", "platform", "region"):
            if network.subnet_of(pools[purpose]):
                return region, purpose
    return None


# Azure が自動で作る Network Watcher の置き場所と名前（名前は、これにリージョンを続けたもの）。
NETWORK_WATCHER_GROUP = "NetworkWatcherRG"
NETWORK_WATCHER_PREFIX = "NetworkWatcher_"


def network_watcher_id(subscription_id: str, region: str) -> str:
    """サブスクリプションのリージョンの Network Watcher（Azure が自動で作るもの）の ID。"""
    return (
        f"/subscriptions/{subscription_id}/resourceGroups/{NETWORK_WATCHER_GROUP}/providers/"
        f"Microsoft.Network/networkWatchers/{NETWORK_WATCHER_PREFIX}{region}"
    )


def flow_log_id(virtual_network_id: str, region: str) -> str:
    """VNet のフローログの ID。VNet と同じサブスクリプションの Network Watcher の下に置く。"""
    subscription_id = virtual_network_id.split("/")[2]
    name = virtual_network_id.rsplit("/", 1)[-1]
    return f"{network_watcher_id(subscription_id, region)}/flowLogs/fl-{name}"


def _network_region(
    root: str,
    connectivity: str,
    network_manager_id: str,
    region: Region,
    flow_log_storage: tuple[str, str],
    firewall_sku: str,
) -> dict[str, Any]:
    """リージョンごとのネットワークのリソース。

    flow_log_storage は、フローログの書き込み先を置くリソースグループの ID と、名前の末尾の文字。
    firewall_sku は、切り替え項目 `firewall_sku` の値（Standard、Premium）。
    """
    short = region.short_name
    tier = firewall_sku.lower()
    group_id = f"{connectivity}/resourceGroups/rg-{root}-network-{short}"
    prefixes = pool_prefixes(region.address_space)
    storage_group_id, storage_suffix = flow_log_storage
    storage_name = f"st{root}fl{short}{storage_suffix}"
    return {
        "resource_group_id": group_id,
        "hub_virtual_network_id": (
            f"{group_id}/providers/Microsoft.Network/virtualNetworks/vnet-{root}-hub-{short}"
        ),
        # VNet フローログの書き込み先（ADR-0041）。運用ログのリソースグループに、
        # リージョンごとに置く
        "flow_log_storage_account_name": storage_name,
        "flow_log_storage_account_id": (
            f"{storage_group_id}/providers/Microsoft.Storage/storageAccounts/{storage_name}"
        ),
        # production だけの部品（firewall が有効なときだけ作る）
        "firewall_id": f"{group_id}/providers/Microsoft.Network/azureFirewalls/afw-{root}-{short}",
        # 名前に SKU が入る。SKU を変えると、その SKU のポリシーを作り直す（ADR-0049）。
        "firewall_policy_id": (
            f"{group_id}/providers/Microsoft.Network/firewallPolicies/afwp-{root}-{short}-{tier}"
        ),
        "gateway_route_table_id": (
            f"{group_id}/providers/Microsoft.Network/routeTables/rt-{root}-gateway-{short}"
        ),
        # DNS Private Resolver の転送ルールセット（dns_private_resolver が有効なときだけ作る）。
        # AI ワークロード用の VNet を、払い出しがリンクする
        "forwarding_ruleset_id": (
            f"{group_id}/providers/Microsoft.Network/dnsForwardingRulesets/dnsfrs-{root}-{short}"
        ),
        "ipam_pools": {
            purpose: {
                "id": (
                    f"{network_manager_id}/ipamPools/ipam-{root}-{short}"
                    + ("" if purpose == "region" else f"-{purpose}")
                ),
                "address_prefix": str(prefix),
            }
            for purpose, prefix in prefixes.items()
        },
        "network_group_ids": {
            name: f"{network_manager_id}/networkGroups/ng-{root}-{name}-{short}"
            for name in SPOKE_GROUPS
        },
    }


def _reservation(
    item: Mapping[str, str],
    network_regions: Mapping[str, Any],
    address_spaces: Mapping[str, str],
) -> dict[str, str]:
    """アドレスの予約 1 つ。プールの下の、静的な割り当て（staticCidrs）として作る。"""
    found = reservation_pool(item["prefix"], address_spaces)
    if found is None:
        # 設定の検証（alzkit.validate）が、先に見つける。
        raise ValueError(f"予約 {item['name']} が、どのリージョンの範囲にも入っていません")
    region, purpose = found
    pool_id = network_regions[region]["ipam_pools"][purpose]["id"]
    return {
        "id": f"{pool_id}/staticCidrs/{item['name']}",
        "pool_id": pool_id,
        "address_prefix": item["prefix"],
        "description": item["description"],
    }


# AMBA のアラートのルールの説明が含む文字列（どれか）。AMBA のルールの説明は「AMBA-ALZ: 」で始まる。
# 始まらないのは、Application Insights の削除のルールだけ（サービス正常性のルールは割り当てない）。
# modules/config の amba_alert_descriptions と同じ。
AMBA_ALERT_DESCRIPTIONS = ("AMBA-ALZ:", "Activity Log Application Insights Delete Alert")


def platform_resources(platform: Platform) -> dict[str, Any]:
    """基盤のリソースの名前と ID。作るスタックと、それを参照するスタックが、同じ値を使う。

    命名規則から決まるので、リソースがまだなくても参照できる。Terraform の modules/config と同じ形。
    """
    root = platform.root_id
    short = platform.primary_region.short_name
    management = f"/subscriptions/{platform.subscriptions['management']}"
    connectivity = f"/subscriptions/{platform.subscriptions['connectivity']}"
    logs_group = f"rg-{root}-logs-{short}"
    logs_group_id = f"{management}/resourceGroups/{logs_group}"
    dns_group = f"rg-{root}-dns-{short}"
    custom_dns_group = f"rg-{root}-dns-custom-{short}"
    network_group = f"rg-{root}-network-{short}"
    network_manager_id = (
        f"{connectivity}/resourceGroups/{network_group}/providers/"
        f"Microsoft.Network/networkManagers/avnm-{root}"
    )
    # ストレージアカウント名は全世界で一意にする必要がある。管理用サブスクリプションの ID から決める
    # （名前の上限の 24 文字に収まるよう、6 文字）。
    storage_suffix = hashlib.sha256(platform.subscriptions["management"].encode()).hexdigest()[:6]
    network_regions = {
        region.name: _network_region(
            root,
            connectivity,
            network_manager_id,
            region,
            (logs_group_id, storage_suffix),
            platform.toggles["firewall_sku"],
        )
        for region in platform.regions.values()
    }
    address_spaces = {region.name: region.address_space for region in platform.regions.values()}
    workspace = f"law-{root}-{short}"
    agent_identity = f"id-{root}-ama-{short}"
    amba_identity = f"id-{root}-amba-{short}"
    security_group = f"rg-{root}-security-{short}"
    security_group_id = (
        f"/subscriptions/{platform.subscriptions['security']}/resourceGroups/{security_group}"
    )
    sentinel = f"law-{root}-sentinel-{short}"
    archive_group = f"rg-{root}-archive-{short}"
    archive_group_id = f"{management}/resourceGroups/{archive_group}"
    archive_storage = f"st{root}la{short}{storage_suffix}"
    return {
        "logs_resource_group_name": logs_group,
        "logs_resource_group_id": logs_group_id,
        "log_analytics_workspace_name": workspace,
        "log_analytics_workspace_id": (
            f"{logs_group_id}/providers/Microsoft.OperationalInsights/workspaces/{workspace}"
        ),
        # 不変ストレージへのログの書き出し先（ADR-0042）。基盤を削除しても残す
        "log_archive_resource_group_name": archive_group,
        "log_archive_resource_group_id": archive_group_id,
        "log_archive_storage_account_name": archive_storage,
        "log_archive_storage_account_id": (
            f"{archive_group_id}/providers/Microsoft.Storage/storageAccounts/{archive_storage}"
        ),
        "security_resource_group_name": security_group,
        "security_resource_group_id": security_group_id,
        "sentinel_workspace_name": sentinel,
        "sentinel_workspace_id": (
            f"{security_group_id}/providers/Microsoft.OperationalInsights/workspaces/{sentinel}"
        ),
        "monitor_agent_identity_name": agent_identity,
        "monitor_agent_identity_id": (
            f"{logs_group_id}/providers/Microsoft.ManagedIdentity/"
            f"userAssignedIdentities/{agent_identity}"
        ),
        # AMBA のログ検索のアラートが、ワークスペースを読むのに使う ID（amba が有効なときだけ作る）
        "amba_identity_name": amba_identity,
        "amba_identity_id": (
            f"{logs_group_id}/providers/Microsoft.ManagedIdentity/"
            f"userAssignedIdentities/{amba_identity}"
        ),
        "data_collection_rule_ids": {
            name: (
                f"{logs_group_id}/providers/Microsoft.Insights/"
                f"dataCollectionRules/dcr-{root}-{name}-{short}"
            )
            for name in ("vminsights", "changetracking")
        },
        "budget_ids": {
            name: (
                f"/subscriptions/{subscription_id}/providers/Microsoft.Consumption/"
                f"budgets/budget-{root}-{name}"
            )
            for name, subscription_id in platform.subscriptions.items()
        },
        "dns_resource_group_name": dns_group,
        "dns_resource_group_id": f"{connectivity}/resourceGroups/{dns_group}",
        "custom_dns_resource_group_name": custom_dns_group,
        "custom_dns_resource_group_id": f"{connectivity}/resourceGroups/{custom_dns_group}",
        "network_manager_id": network_manager_id,
        "network_regions": network_regions,
        "reservations": {
            item["name"]: _reservation(item, network_regions, address_spaces)
            for item in platform.reservations
        },
        # Azure が、VNet のあるサブスクリプションのリージョンごとに自動で作る Network Watcher。
        # VNet フローログは、この下に置く
        "network_watcher": {
            "resource_group_name": NETWORK_WATCHER_GROUP,
            "name_prefix": NETWORK_WATCHER_PREFIX,
        },
        "ddos_protection_plan_id": (
            f"{connectivity}/resourceGroups/{network_group}/providers/Microsoft.Network/"
            f"ddosProtectionPlans/ddos-{root}-{short}"
        ),
        "subscription_settings": {
            "activity_log_setting_name": f"to-{workspace}",
            "sentinel_setting_name": f"to-{sentinel}",
            "service_health_resource_group_name": f"rg-{root}-service-health-{short}",
            "service_health_action_group_name": f"ag-{root}-service-health",
            "service_health_alert_name": f"alert-{root}-service-health",
            # AMBA のアラートの置き場所と、その通知（amba が有効なときだけ作る）
            "amba_resource_group_name": f"rg-{root}-amba-{short}",
            "amba_alert_processing_rule_name": f"apr-{root}-amba",
            # 通知が AMBA のアラートと見分ける、ルールの説明の文字列（どれかを含む）
            "amba_alert_descriptions": list(AMBA_ALERT_DESCRIPTIONS),
        },
    }


def landing_zone(
    platform: Platform, name: str, definition: Mapping[str, Any], subscription_id: str
) -> dict[str, Any]:
    """払い出しのリソースの名前と ID。stacks/landing-zones と同じ規則。"""
    shared = platform_resources(platform)["network_regions"]
    subscription = f"/subscriptions/{subscription_id}"
    target = definition["management_group"]
    group = "decommissioned" if definition.get("decommissioned") else target
    networks = {}
    for region in definition.get("networks", {}):
        short = platform.regions[region].short_name
        group_id = f"{subscription}/resourceGroups/rg-{name}-network-{short}"
        network = f"{group_id}/providers/Microsoft.Network"
        networks[region] = {
            "resource_group_id": group_id,
            "virtual_network_id": f"{network}/virtualNetworks/vnet-{name}-{short}",
            "security_group_id": f"{network}/networkSecurityGroups/nsg-{name}-{short}",
            # どの構成でも置く（stacks/landing-zones/network.tf）。
            "route_table_id": f"{network}/routeTables/rt-{name}-{short}",
            "pool": shared[region]["ipam_pools"]["landingzones"],
            "hub_virtual_network_id": shared[region]["hub_virtual_network_id"],
            # sandbox は、どのネットワークグループにも入れない。
            "member_id": (
                f"{shared[region]['network_group_ids'][target]}/staticMembers/{name}-{short}"
                if target in SPOKE_GROUPS
                else None
            ),
            "dns_link_name": f"{name}-{short}",
        }
    return {
        "management_group_id": child_management_group_id(platform.root_id, group),
        "budget_id": f"{subscription}/providers/Microsoft.Consumption/budgets/budget-{name}",
        "networks": networks,
        # 定義にあるものすべて。どれが効いているかは alzkit.exemptions.active が決める。
        # mcsb を書いたものは、MCSB の版ごと（<名前>-<版>）。
        # その版に作るかは、alzkit.exemptions.expanded が決める。
        "exemptions": {
            name: {
                "id": (
                    subscription
                    + (
                        f"/resourceGroups/{item['resource_group']}"
                        if "resource_group" in item
                        else ""
                    )
                    + (f"/providers/{item['resource']}" if "resource" in item else "")
                    + f"/providers/Microsoft.Authorization/policyExemptions/{name}"
                ),
                "assignment_id": policy_assignment_id(platform, assignment),
            }
            for item in definition.get("exemptions", [])
            for name, assignment in (
                [(item["name"], item["assignment"])]
                if "mcsb" not in item
                else [
                    (benchmark_exemption_name(item["name"], version), f"{ROOT_GROUP}/{benchmark}")
                    for version, (benchmark, _) in BENCHMARK.items()
                ]
            )
        },
    }


# 適用除外の対象に書く、最上位の管理グループの名前。
ROOT_GROUP = "root"

# Microsoft Cloud Security Benchmark（MCSB）の割り当て。最上位の管理グループに、ALZ のライブラリが
# 割り当てる（v1 は Defender for Cloud の既定、v2 は新しい版。
# v1 のポリシーは、すべて v2 にもある）。
# 版 => (割り当ての名前、イニシアティブの名前（GUID）)。Terraform の modules/config と同じ内容。
BENCHMARK: Mapping[str, tuple[str, str]] = {
    "v1": ("Deploy-ASC-Monitoring", "1f3afdf9-d0c9-4c3d-847f-89da613e70a8"),
    "v2": ("Deploy-MCSB2-Monitoring", "e3ec7e09-768c-4b64-882c-fcada3772047"),
}


def benchmark_exemption_name(name: str, version: str) -> str:
    """MCSB の適用除外（mcsb を書いたもの）の、Azure での名前。版ごとに 1 つ作る。

    Terraform（stacks/landing-zones/exemptions.tf と modules/policy）と同じ形。
    """
    return f"{name}-{version}"


def benchmark_initiative_id(version: str) -> str:
    """MCSB のイニシアティブの ID。"""
    return f"/providers/Microsoft.Authorization/policySetDefinitions/{BENCHMARK[version][1]}"


def policy_assignment_id(platform: Platform, reference: str) -> str:
    """`<管理グループ>/<割り当ての名前>` から、本番の階層の割り当ての ID。"""
    group, name = reference.split("/")
    group_id = (
        platform.root_id
        if group == ROOT_GROUP
        else child_management_group_id(platform.root_id, group)
    )
    return (
        f"{management_group_resource_id(group_id)}"
        f"/providers/Microsoft.Authorization/policyAssignments/{name}"
    )


# Defender for Cloud の有料プラン。設定に書く名前 => Azure 側のプランの名前と、その中身。
# sub_plan は、プランに段階があるときの段階。extensions は、プランの中で個別に入り切りする機能
# （書いていない機能は、Azure の既定のまま）。Terraform の modules/config と同じ内容。
def _plan(
    name: str, sub_plan: str | None = None, extensions: Mapping[str, bool] | None = None
) -> dict[str, Any]:
    return {"name": name, "sub_plan": sub_plan, "extensions": dict(extensions or {})}


DEFENDER_PLANS: Mapping[str, Mapping[str, Any]] = {
    "resource_manager": _plan("Arm", "PerSubscription"),
    "key_vault": _plan("KeyVaults", "PerKeyVault"),
    "servers_p1": _plan("VirtualMachines", "P1"),
    "servers_p2": _plan("VirtualMachines", "P2"),
    "app_service": _plan("AppServices"),
    "sql": _plan("SqlServers"),
    "sql_on_vm": _plan("SqlServerVirtualMachines"),
    "open_source_databases": _plan("OpenSourceRelationalDatabases"),
    "cosmos_db": _plan("CosmosDbs"),
    # すべての機能を書く。センサーは使わない（modules/config）。
    "containers": _plan(
        "Containers",
        None,
        {
            "AgentlessDiscoveryForKubernetes": False,
            "AgentlessVmScanning": False,
            "ContainerIntegrityContribution": False,
            "ContainerRegistriesVulnerabilityAssessments": True,
            "ContainerSensor": False,
        },
    ),
    # 機密データの検出は、CSPM と Storage のプランで連動する。両方に同じ値を書く（modules/config）。
    "cspm": _plan("CloudPosture", None, {"SensitiveDataDiscovery": True}),
    "ai": _plan("AI"),
    "storage": _plan(
        "StorageAccounts",
        "DefenderForStorageV2",
        {"OnUploadMalwareScanning": False, "SensitiveDataDiscovery": True},
    ),
}


def defender_plans(
    platform: Platform, definition: Mapping[str, Any] | None = None
) -> dict[str, Mapping[str, Any]]:
    """サブスクリプションで有効にするプラン。キーは Azure 側のプランの名前。

    払い出しの定義に defender_plans があれば、その内容。なければ、全体の既定（プロファイル）。
    """
    selected = (definition or {}).get("defender_plans", platform.toggles["defender_plans"])
    return {DEFENDER_PLANS[key]["name"]: DEFENDER_PLANS[key] for key in selected}


def defender_contacts(platform: Platform, definition: Mapping[str, Any] | None = None) -> list[str]:
    """Defender for Cloud の通知先。基盤のセキュリティ担当と、払い出しなら、その責任者。"""
    extra = [definition["owner"]] if definition else []
    return list(dict.fromkeys([*platform.contacts["security"], *extra]))


# サブスクリプションのアクティビティログの種類。すべて送る。
ACTIVITY_LOG_CATEGORIES = (
    "Administrative",
    "Security",
    "ServiceHealth",
    "Alert",
    "Recommendation",
    "Policy",
    "Autoscale",
    "ResourceHealth",
)


def subscription_settings(platform: Platform, subscription_id: str) -> dict[str, str]:
    """サブスクリプションごとに置く設定の ID。modules/subscription-settings と同じ規則。"""
    names = platform_resources(platform)["subscription_settings"]
    subscription = f"/subscriptions/{subscription_id}"
    group_id = f"{subscription}/resourceGroups/{names['service_health_resource_group_name']}"
    insights = f"{group_id}/providers/Microsoft.Insights"
    amba_group_id = f"{subscription}/resourceGroups/{names['amba_resource_group_name']}"
    return {
        "activity_log_setting_id": (
            f"{subscription}/providers/Microsoft.Insights/diagnosticSettings/"
            f"{names['activity_log_setting_name']}"
        ),
        "sentinel_setting_id": (
            f"{subscription}/providers/Microsoft.Insights/diagnosticSettings/"
            f"{names['sentinel_setting_name']}"
        ),
        "service_health_resource_group_id": group_id,
        "service_health_action_group_id": (
            f"{insights}/actionGroups/{names['service_health_action_group_name']}"
        ),
        "service_health_alert_id": (
            f"{insights}/activityLogAlerts/{names['service_health_alert_name']}"
        ),
        "amba_resource_group_id": amba_group_id,
        "amba_alert_processing_rule_id": (
            f"{amba_group_id}/providers/Microsoft.AlertsManagement/actionRules/"
            f"{names['amba_alert_processing_rule_name']}"
        ),
    }


def service_health_contacts(
    platform: Platform, definition: Mapping[str, Any] | None = None
) -> list[str]:
    """サービス正常性の通知先。基盤用サブスクリプションは基盤の担当、払い出しは、その責任者。"""
    return [definition["owner"]] if definition else list(platform.contacts["platform_alerts"])


def landing_zone_subscription_name(platform: Platform, name: str) -> str:
    """新しく作るサブスクリプションの名前。"""
    return f"{platform.root_id}-{name}"


def purchase_name(platform: Platform, landing_zone: str, name: str) -> str:
    """予約の購入の名前。Azure の予約の注文の別名（reservationOrderAliases）と、表示名になる。"""
    return f"{platform.root_id}-{landing_zone}-{name}"


def team_group_prefix(platform: Platform) -> str:
    """チームのグループの名前の頭（modules/config の team_group_prefix と同じ）。"""
    return f"{platform.root_id}-team-"


def team_group_name(platform: Platform, team: str) -> str:
    """チームの Entra ID のセキュリティグループの名前。

    表示名、メールの別名、一意の名前（uniqueName）に使う。
    """
    return f"{team_group_prefix(platform)}{team}"


def application_prefix(platform: Platform) -> str:
    """チームのアプリの登録の、一意の名前の頭（modules/config の application_name_prefix）。"""
    return f"{platform.root_id}-app-"


def application_unique_name(platform: Platform, team: str, name: str) -> str:
    """チームのアプリの登録の、一意の名前（uniqueName）。Entra ID で、アプリを指すのに使う。"""
    return f"{application_prefix(platform)}{team}-{name}"


def application_credential(platform: Platform, credential: Mapping[str, Any]) -> dict[str, str]:
    """チームのアプリの、フェデレーション資格情報の発行元と subject（stacks/entra と同じ決め方）。

    GitHub Actions は、環境で動くジョブに `repo:<所有者>/<リポジトリ>:environment:<環境>` の
    トークンを出す。2026-07-15 以降に作ったリポジトリは、所有者とリポジトリの ID を含む形になる
    （定義に ID を書く）。マネージド ID は、テナントの発行元と、ID のオブジェクト ID。
    """
    if "github" in credential:
        github = credential["github"]
        owner, repository = github["repository"].split("/", 1)
        if "owner_id" in github:
            owner = f"{owner}@{github['owner_id']}"
            repository = f"{repository}@{github['repository_id']}"
        return {
            "issuer": GITHUB_OIDC_ISSUER,
            "subject": f"repo:{owner}/{repository}:environment:{github['environment']}",
        }
    return {
        "issuer": f"https://login.microsoftonline.com/{platform.tenant_id}/v2.0",
        "subject": credential["managed_identity"],
    }
