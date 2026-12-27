"""bootstrap スタックが作るカスタムロールと、CI 用の ID とポータルの ID に与えるロールの設計。

実機検査（tests/spec/test_bootstrap.py ほか）と、bootstrap の plan の検査
（tests/plan/test_bootstrap_roles.py）が、同じものを使う。実機検査は apply の後にしか動かないので、
stacks/bootstrap/roles.tf に操作や割り当てを足して、ここを直し忘れると、マージの後で落ちる。
plan の検査が同じ設計で確かめるので、PR の段階で落ちる。

スコープは小文字、ロールはロール定義の ID（GUID、小文字）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from alzkit import naming, roles
from alzkit.config import Platform, Stack

# Private DNS ゾーンのレコードの種類。使う人は、この種類のレコードだけを登録・変更・削除できる。
DNS_RECORD_TYPES = ("A", "AAAA", "CNAME", "MX", "PTR", "SRV", "TXT")

# 払い出した VNet を、共有のリソースに結び付ける操作だけのロール（vending_network）。
# アドレスのプール、ネットワークグループ、Private DNS ゾーンと DNS の転送ルールセットのリンク、
# ファイアウォールの払い出しごとのルール（ルールのまとまりと IP グループ）、GatewaySubnet の
# 経路表の経路のほかには、何も触れない。
_VENDING_NETWORK_PREFIXES = (
    "Microsoft.Network/networkManagers/ipamPools/",
    "Microsoft.Network/networkManagers/networkGroups/",
    "Microsoft.Network/privateDnsZones/virtualNetworkLinks/",
    "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/",
    "Microsoft.Network/firewallPolicies/ruleCollectionGroups/",
    "Microsoft.Network/ipGroups/",
    "Microsoft.Network/routeTables/routes/",
)
# ファイアウォール、そのポリシー、経路表、転送ルールセットそのものは、読むだけ。
# DDoS 保護プランは、ポリシーが VNet に付けるので、参加するだけ。
# Private DNS ゾーンは、プライベートエンドポイントの名前を登録するために、参加するだけ。
# ハブの VNet のピアリングは、広げた VNet のアドレス空間を同期するために、読み書きする。
_VENDING_NETWORK_ACTIONS = {
    "Microsoft.Network/virtualNetworks/read",
    "Microsoft.Network/firewallPolicies/read",
    "Microsoft.Network/routeTables/read",
    "Microsoft.Network/virtualNetworks/join/action",
    "Microsoft.Network/virtualNetworks/virtualNetworkPeerings/read",
    "Microsoft.Network/virtualNetworks/virtualNetworkPeerings/write",
    "Microsoft.Network/ddosProtectionPlans/join/action",
    "Microsoft.Network/privateDnsZones/join/action",
    "Microsoft.Network/dnsForwardingRulesets/read",
    "Microsoft.Network/locations/dnsResolverOperationResults/read",
    "Microsoft.Network/locations/dnsResolverOperationStatuses/read",
}
# カスタムの Private DNS ゾーンを作るロール（vending_dns）と、使う人に渡す、レコードの登録だけの
# ロール（dns_records）。どちらも Private DNS のほかには触れない。
_DNS_PREFIXES = (
    "Microsoft.Network/privateDns",
    "Microsoft.Resources/subscriptions/resourceGroups/",
)

# CI 用の ID が所有者になる、基盤用のサブスクリプション。Defender for Cloud の
# 「機密データの検出」は、有効にした ID がロールを割り当てられないと、無効のまま残る
# （docs/adr/ADR-0016）。
OWNED_SUBSCRIPTIONS = {
    "management": ("management", "security"),
    "connectivity": ("connectivity",),
}


def owned_subscription_scopes(platform: Platform) -> set[str]:
    """CI 用の ID を所有者にしてよい範囲（小文字）。"""
    return {
        f"/subscriptions/{platform.subscriptions[name]}".lower()
        for names in OWNED_SUBSCRIPTIONS.values()
        for name in names
    }


def _exact_actions(toggles: Mapping[str, Any]) -> dict[str, list[str]]:
    """操作を 1 つずつ決めたロール。並びも、この通り。"""
    analytics = [
        f"Microsoft.Insights/{kind}/{operation}"
        for kind in ("dataCollectionEndpoints", "dataCollectionRules")
        for operation in ("delete", "read", "write")
    ]
    return {
        # ネットワークの管理（AVNM）の範囲に、管理グループを指定するための操作だけ。
        "network_manager_scope": ["Microsoft.Network/virtualNetworks/write"],
        # 診断設定の送り先に、運用ログのワークスペースを指定するだけ。ログは読めない。
        "log_destination": [
            "Microsoft.OperationalInsights/workspaces/read",
            "Microsoft.OperationalInsights/workspaces/sharedKeys/action",
        ],
        # VNet のフローログの書き込み先に、ストレージを指定する（ADR-0041）。Traffic Analytics が
        # 有効なときだけ、データ収集ルールとエンドポイントを作れる。ストレージのデータには触れない。
        "flow_log_destination": [
            "Microsoft.Storage/storageAccounts/listAccountSas/action",
            "Microsoft.Storage/storageAccounts/listKeys/action",
            "Microsoft.Storage/storageAccounts/listServiceSas/action",
            "Microsoft.Storage/storageAccounts/read",
            *(analytics if toggles.get("traffic_analytics") else []),
        ],
        # ポリシーの割り当てを、適用除外の対象に指定する。割り当てそのものは変えられない。
        "policy_exemption": [
            "Microsoft.Authorization/policyAssignments/exempt/action",
            "Microsoft.Authorization/policyAssignments/read",
            "Microsoft.Authorization/policySetDefinitions/read",
        ],
        # アドレスのプールの使用量を読む。どちらも読むだけ。
        "portal_addresses": [
            "Microsoft.Network/networkManagers/ipamPools/getPoolUsage/action",
            "Microsoft.Network/networkManagers/ipamPools/listAssociatedResources/action",
        ],
    }


def custom_role_problems(key: str, actions: Sequence[str], toggles: Mapping[str, Any]) -> list[str]:
    """カスタムロール `key` の操作のうち、設計と違うもの。空なら設計どおり。"""
    exact = _exact_actions(toggles)
    if key in exact:
        return [] if list(actions) == exact[key] else [f"{key}: {list(actions)} != {exact[key]}"]
    problems = [f"{key}: ワイルドカード {action}" for action in actions if "*" in action]
    if not actions:
        problems.append(f"{key}: 操作がない")
    if key == "vending_network":
        problems += [
            f"{key}: 設計にない操作 {action}"
            for action in actions
            if not action.startswith(_VENDING_NETWORK_PREFIXES)
            and action not in _VENDING_NETWORK_ACTIONS
        ]
        problems += [
            f"{key}: 設計にある操作がない {action}"
            for action in sorted(_VENDING_NETWORK_ACTIONS - set(actions))
        ]
    elif key in ("vending_dns", "dns_records"):
        problems += [
            f"{key}: Private DNS ではない操作 {action}"
            for action in actions
            if not action.startswith(_DNS_PREFIXES)
        ]
        if key == "dns_records":
            # レコードだけ。ゾーン、SOA、リンクは変えられない。
            problems += [
                f"{key}: レコードではないものを変える操作 {action}"
                for action in actions
                if action.endswith(("/write", "/delete"))
                and action.split("/")[2] not in DNS_RECORD_TYPES
            ]
    else:
        problems.append(f"{key}: 設計にないロール")
    return problems


# AI の一式を作るときに、払い出しのスタックが、作ったストレージと Cosmos DB で自分に渡すロール
# （modules/ai-service の deployer）。所有者でも、中のデータの置き場所は、これがないと作れない。
AI_BUILDER_ROLES = {
    "microsoft.storage/storageaccounts": roles.STORAGE_BLOB_DATA_CONTRIBUTOR,
    "microsoft.documentdb/databaseaccounts": "230815da-be43-4aae-9cb4-875f7bd000aa",
}
_IN_AI_SERVICE = re.compile(
    r"(/subscriptions/[^/]+)/resourcegroups/rg-[^/]+-ai/providers/([^/]+/[^/]+)/[^/]+"
)


def unexpected_vending_roles(
    found: Collection[tuple[str, str]], reserved: Collection[str]
) -> list[tuple[str, str]]:
    """払い出しの ID が、払い出したサブスクリプションで持つはずのないロール割り当て。

    `found` は、基盤の側で渡すものを除いた割り当て。`reserved` は、基盤用と常設部分の
    サブスクリプションのスコープ（所有者を持たない）。
    持ってよいのは、払い出したサブスクリプションの所有者（作成者として得るか、人が割り当てる）と、
    その中の AI の一式を作るためのロールだけ。
    """
    owned = {
        scope
        for scope, role in found
        if role == roles.OWNER and re.fullmatch("/subscriptions/[^/]+", scope)
    } - set(reserved)

    def expected(scope: str, role: str) -> bool:
        inside = _IN_AI_SERVICE.fullmatch(scope)
        if inside:
            return inside[1] in owned and AI_BUILDER_ROLES.get(inside[2]) == role
        return scope in owned and role == roles.OWNER

    return sorted(item for item in found if not expected(*item))


def bootstrap_assignments(
    platform: Platform, stacks: Sequence[Stack]
) -> dict[str, set[tuple[str, str]]]:
    """bootstrap スタックが、ID ごとに与えるロール割り当て。

    キーは ID の名前（ポータルの ID は portal-app）。種まきが与えるもの、接続のスタックが
    vending に渡すもの、払い出しのスタックが付けるものは入らない。
    """
    control = naming.control_plane(platform)
    portal = naming.portal(platform)
    custom = naming.custom_role_ids(platform)
    group_ids = naming.management_group_ids(platform)
    root = naming.management_group_resource_id(group_ids["root"]).lower()
    anchors = [naming.management_group_resource_id(group).lower() for group in group_ids.values()]

    def subscription(name: str) -> str:
        return f"/subscriptions/{platform.subscriptions[name]}".lower()

    def basename(resource_id: str) -> str:
        return resource_id.rsplit("/", 1)[-1].lower()

    identity_of = {stack.name: stack.identity for stack in stacks}
    purchasing = identity_of["purchases"]
    directory = identity_of["entra"]
    log_destinations = {
        (subscription(name), custom["log_destination"]) for name in ("management", "security")
    }
    flow_log_destination = (subscription("management"), custom["flow_log_destination"])
    found: dict[str, set[tuple[str, str]]] = {
        "governance": {
            *((scope, roles.RESOURCE_POLICY_CONTRIBUTOR) for scope in anchors),
            *((scope, roles.RBAC_ADMINISTRATOR) for scope in anchors),
        },
        # 管理用とセキュリティ用の所有者。残りの基盤用サブスクリプションでは、予算だけ。
        # 本番の階層では、監視の設定（管理グループの操作ログを送る診断設定）だけ。
        "management": {
            (root, roles.MONITORING_CONTRIBUTOR),
            *(
                (
                    subscription(name),
                    roles.OWNER
                    if name in OWNED_SUBSCRIPTIONS["management"]
                    else roles.COST_MANAGEMENT_CONTRIBUTOR,
                )
                for name in platform.subscriptions
            ),
        },
        # 接続用の所有者。カスタムの Private DNS ゾーンの置き場所で、vending に権限を渡すために、
        # vending のオブジェクト ID を読む。
        "connectivity": {
            (subscription("connectivity"), roles.OWNER),
            (naming.cicd_identity_id(platform, "vending").lower(), roles.READER),
            (root, custom["network_manager_scope"]),
            *log_destinations,
            flow_log_destination,
        },
        # サブスクリプションを本番の階層の管理グループに置き、共有のリソースに結び付ける。
        # 払い出しごとのエージェントのプロジェクトを作る（モデルは呼べない）。state の
        # リソースグループのタグ（請求先）と、その中の、予約を買う ID を読む。
        "vending": {
            (root, roles.MANAGEMENT_GROUP_CONTRIBUTOR),
            (root, custom["policy_exemption"]),
            (subscription("connectivity"), custom["vending_network"]),
            *log_destinations,
            flow_log_destination,
            (portal.foundry_id.lower(), basename(portal.agent_projects_role_id)),
            (control.resource_group_id.lower(), roles.READER),
        },
        # ポータルをデプロイする ID: アプリと定期通知のジョブと送信の窓口を作り直し、配布物を置き、
        # アプリとジョブにポータルの ID を持たせる。エージェントのモデルを置き、配る前に評価する。
        "portal": {
            (portal.resource_group_id.lower(), roles.CONTAINER_APPS_CONTRIBUTOR),
            (portal.resource_group_id.lower(), roles.CONTAINER_APPS_JOBS_CONTRIBUTOR),
            (portal.resource_group_id.lower(), roles.COMMUNICATION_OWNER),
            (portal.identity_id.lower(), roles.MANAGED_IDENTITY_OPERATOR),
            (portal.releases_container_id.lower(), roles.STORAGE_BLOB_DATA_CONTRIBUTOR),
            (portal.foundry_id.lower(), basename(portal.agent_models_role_id)),
            (portal.foundry_id.lower(), roles.FOUNDRY_USER),
        },
        # ポータルの ID: Azure のリソースを変更するロールを持たない。基盤を読み、配布物を読み、
        # 自分の記録を読み書きし、GitHub App の秘密鍵を取り込んで署名する。定期通知のジョブを
        # 起動し、そのメールを送る。エージェントを呼び出す。常設部分用のサブスクリプションは、
        # 費用だけを読む。
        "portal-app": {
            (root, roles.READER),
            (subscription("connectivity"), custom["portal_addresses"]),
            (f"/subscriptions/{control.subscription_id}".lower(), roles.COST_MANAGEMENT_READER),
            (portal.releases_container_id.lower(), roles.STORAGE_BLOB_DATA_READER),
            (portal.records_table_id.lower(), roles.STORAGE_TABLE_DATA_CONTRIBUTOR),
            (portal.vault_id.lower(), basename(portal.signing_role_id)),
            (portal.resource_group_id.lower(), roles.CONTAINER_APPS_JOBS_OPERATOR),
            (portal.resource_group_id.lower(), basename(portal.mail_role_id)),
            (portal.foundry_id.lower(), roles.FOUNDRY_USER),
        },
        # チームとアプリの登録を作る ID: グループの所有者にする 2 つの ID を読むだけ。
        directory: {
            (naming.cicd_identity_id(platform, directory).lower(), roles.READER),
            (portal.identity_id.lower(), roles.READER),
        },
        purchasing: set(),
    }
    # 各 ID は、自分が apply するスタックの state だけを書ける。種まきが作った ID（bootstrap）は、
    # ストレージアカウント全体に同じロールを持つので、ここでは与えない。
    for stack in stacks:
        if stack.identity in found:
            container = (
                f"{control.state_storage_account_id}/blobServices/default/containers/"
                f"{naming.state_container(stack.name)}"
            ).lower()
            found[stack.identity].add((container, roles.STORAGE_BLOB_DATA_CONTRIBUTOR))
    return found
