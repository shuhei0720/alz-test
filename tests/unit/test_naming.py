from __future__ import annotations

import dataclasses
import json
import re

import pytest

from alzkit import config, naming, schema
from alzkit.paths import RepoPaths


def _platform(repo: RepoPaths) -> config.Platform:
    return config.load(repo.config)


def test_control_plane_names_follow_the_convention(repo: RepoPaths) -> None:
    platform = _platform(repo)
    control = naming.control_plane(platform)

    assert control.subscription_id == platform.control_plane_subscription_id
    assert control.location == "japaneast"
    assert control.resource_group_name == "rg-alz-control-jpe"
    assert control.resource_group_id.endswith("/resourceGroups/rg-alz-control-jpe")
    assert control.state_storage_account_id.endswith(
        f"/providers/Microsoft.Storage/storageAccounts/{control.state_storage_account_name}"
    )


def test_storage_account_name_is_valid_and_stable(repo: RepoPaths) -> None:
    """ストレージアカウント名は 3〜24 文字の英小文字と数字。同じ入力から同じ名前になる。"""
    platform = _platform(repo)
    name = naming.control_plane(platform).state_storage_account_name

    assert name == naming.control_plane(platform).state_storage_account_name
    assert name.startswith("stalztf")
    assert 3 <= len(name) <= 24
    assert name.isalnum() and name == name.lower()


def test_storage_account_name_fits_with_the_longest_root_id(repo: RepoPaths) -> None:
    from dataclasses import replace

    platform = replace(_platform(repo), root_id="a" * 10)
    assert len(naming.control_plane(platform).state_storage_account_name) <= 24


def test_cicd_identity_names_match_environment_names(repo: RepoPaths) -> None:
    platform = _platform(repo)

    assert naming.cicd_identity_name(platform, "plan") == "id-alz-cicd-plan"
    assert naming.cicd_identity_id(platform, "bootstrap").endswith(
        "/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-alz-cicd-bootstrap"
    )


def test_oidc_subject_contains_names_and_immutable_ids(repo: RepoPaths) -> None:
    platform = _platform(repo)
    github = platform.github

    assert naming.oidc_subject(platform, "bootstrap") == (
        f"repo:{github.owner}@{github.owner_id}/"
        f"{github.repository}@{github.repository_id}:environment:bootstrap"
    )


@pytest.mark.req("NFR-SEC-06")
def test_identities_that_change_azure_accept_only_the_apply_job_on_main(repo: RepoPaths) -> None:
    """変更用の ID の信頼は、環境名、リポジトリの ID、main の apply のワークフローがそろうこと。

    どれも、完全に一致するときだけ（前方一致や、任意の文字を使わない）。任意の文字を使うと、
    `x@refs/heads/main` のような名前のブランチで、すり抜けられる。
    """
    platform = _platform(repo)
    github = platform.github

    expression = naming.oidc_main_only(platform, "vending")

    assert expression.split(" and ") == [
        f"claims['sub'] eq '{naming.oidc_subject(platform, 'vending')}'",
        f"claims['repository_id'] eq '{github.repository_id}'",
        f"claims['job_workflow_ref'] eq '{github.owner}/{github.repository}"
        "/.github/workflows/terraform.yaml@refs/heads/main'",
    ]
    assert " matches " not in expression and "*" not in expression and "?" not in expression


def test_management_group_ids(repo: RepoPaths) -> None:
    assert naming.management_group_ids(_platform(repo)) == {"root": "alz", "canary": "alz-canary"}
    assert naming.management_group_resource_id("alz") == (
        "/providers/Microsoft.Management/managementGroups/alz"
    )
    assert naming.state_container("bootstrap") == "tfstate-bootstrap"


@pytest.mark.req("FR-GOV-01", "FR-GOV-03")
def test_both_hierarchies_have_the_same_shape(repo: RepoPaths) -> None:
    """検証用の階層が、本番の階層と同じ構成であること。"""
    platform = _platform(repo)
    hierarchies = naming.hierarchies(platform, config.load_hierarchy(repo.config))
    root, canary = hierarchies["root"], hierarchies["canary"]

    assert root["top_id"] == "alz" and canary["top_id"] == "alz-canary"
    assert root["architecture_name"] == "alz-hierarchy"
    assert canary["architecture_name"] == "alz-canary-hierarchy"
    assert list(root["groups"]) == list(canary["groups"])

    corp, canary_corp = root["groups"]["corp"], canary["groups"]["corp"]
    assert corp["id"] == "alz-corp" and corp["parent_id"] == "alz-landingzones"
    assert corp["resource_id"] == "/providers/Microsoft.Management/managementGroups/alz-corp"
    assert canary_corp["id"] == "alz-canary-corp"
    assert canary_corp["parent_id"] == "alz-canary-landingzones"
    assert canary_corp["display_name"] == corp["display_name"] + " (canary)"
    assert root["groups"]["platform"]["parent_id"] == "alz"
    assert {name: group["level"] for name, group in root["groups"].items()} == {
        name: group["level"] for name, group in canary["groups"].items()
    }


@pytest.mark.req("FR-GOV-03")
def test_subscriptions_are_placed_only_in_the_real_hierarchy(repo: RepoPaths) -> None:
    platform = _platform(repo)
    hierarchies = naming.hierarchies(platform, config.load_hierarchy(repo.config))

    placed = {
        key: subscription_id
        for group in hierarchies["root"]["groups"].values()
        for key, subscription_id in group["subscriptions"].items()
    }
    assert placed == dict(platform.subscriptions)
    assert all(not group["subscriptions"] for group in hierarchies["canary"]["groups"].values())


def test_management_group_ids_stay_within_the_azure_limit(repo: RepoPaths) -> None:
    """管理グループ ID は 90 文字まで。スキーマが許す最長の root_id と名前でも、収まること。"""

    def longest(pattern: str) -> int:
        # 「先頭の 1 文字 + {1,n} 文字」の形の決まり（^[a-z][a-z0-9]{1,n}$）。
        found = re.fullmatch(r"\^\[a-z\]\[a-z0-9\]\{1,(\d+)\}\$", pattern)
        assert found, f"長さを読めない形になった: {pattern}"
        return 1 + int(found[1])

    schemas = schema.load_schemas(repo.schemas)
    root_id = schemas["platform.schema.json"]["properties"]["root_id"]["pattern"]
    group = schemas["management-groups.schema.json"]["properties"]["management_groups"]
    name = group["items"]["properties"]["name"]["pattern"]

    platform = dataclasses.replace(config.load(repo.config), root_id="a" * longest(root_id))
    for top_id in naming.management_group_ids(platform).values():
        assert len(naming.child_management_group_id(top_id, "b" * longest(name))) <= 90


@pytest.mark.req("FR-SEC-01")
def test_platform_resources_are_named_by_convention(repo: RepoPaths) -> None:
    platform = _platform(repo)
    resources = naming.platform_resources(platform)
    management = f"/subscriptions/{platform.subscriptions['management']}"
    connectivity = f"/subscriptions/{platform.subscriptions['connectivity']}"

    assert resources["log_analytics_workspace_id"] == (
        f"{management}/resourceGroups/rg-alz-logs-jpe"
        "/providers/Microsoft.OperationalInsights/workspaces/law-alz-jpe"
    )
    # Sentinel のワークスペースは、セキュリティ用サブスクリプションに、運用ログとは別に置く。
    security = f"/subscriptions/{platform.subscriptions['security']}"
    assert resources["sentinel_workspace_id"] == (
        f"{security}/resourceGroups/rg-alz-security-jpe"
        "/providers/Microsoft.OperationalInsights/workspaces/law-alz-sentinel-jpe"
    )
    assert resources["monitor_agent_identity_name"] == "id-alz-ama-jpe"
    assert set(resources["data_collection_rule_ids"]) == {"vminsights", "changetracking"}
    assert resources["dns_resource_group_id"] == f"{connectivity}/resourceGroups/rg-alz-dns-jpe"
    assert resources["ddos_protection_plan_id"].endswith(
        "/resourceGroups/rg-alz-network-jpe/providers/Microsoft.Network"
        "/ddosProtectionPlans/ddos-alz-jpe"
    )


@pytest.mark.req("FR-NET-02")
def test_network_resources_are_named_by_convention(repo: RepoPaths) -> None:
    """ネットワークの管理、アドレスのプール、スポークのグループの名前と範囲。"""
    platform = _platform(repo)
    resources = naming.platform_resources(platform)
    manager = resources["network_manager_id"]

    assert manager.endswith(
        "/resourceGroups/rg-alz-network-jpe/providers/Microsoft.Network/networkManagers/avnm-alz"
    )
    assert resources["ipam_root_pool_id"] == f"{manager}/ipamPools/ipam-alz"
    assert set(resources["network_regions"]) == set(platform.regions)

    east = resources["network_regions"]["japaneast"]
    assert east["hub_virtual_network_id"].endswith(
        "/resourceGroups/rg-alz-network-jpe/providers/Microsoft.Network"
        "/virtualNetworks/vnet-alz-hub-jpe"
    )
    # リージョンの範囲の先頭の 16 分の 1 が基盤用、後ろ半分が払い出し用。
    assert east["ipam_pools"] == {
        "region": {"id": f"{manager}/ipamPools/ipam-alz-jpe", "address_prefix": "10.10.0.0/16"},
        "platform": {
            "id": f"{manager}/ipamPools/ipam-alz-jpe-platform",
            "address_prefix": "10.10.0.0/20",
        },
        "landingzones": {
            "id": f"{manager}/ipamPools/ipam-alz-jpe-landingzones",
            "address_prefix": "10.10.128.0/17",
        },
    }
    assert east["network_group_ids"] == {
        "corp": f"{manager}/networkGroups/ng-alz-corp-jpe",
        "online": f"{manager}/networkGroups/ng-alz-online-jpe",
    }
    # もう一方のリージョンのプールも、主リージョンにあるネットワークの管理の下に置く。
    west = resources["network_regions"]["japanwest"]
    assert west["resource_group_id"].endswith("/resourceGroups/rg-alz-network-jpw")
    assert west["ipam_pools"]["region"]["id"] == f"{manager}/ipamPools/ipam-alz-jpw"


@pytest.mark.req("FR-NET-12")
@pytest.mark.parametrize("sku", ["Standard", "Premium"])
def test_firewall_policy_name_carries_the_sku(repo: RepoPaths, sku: str) -> None:
    """ファイアウォールのポリシーの名前には SKU が入る。

    SKU を変えると別のポリシーになり、新しいポリシーを先に作ってから切り替える（ADR-0049）。
    """
    platform = _platform(repo)
    changed = dataclasses.replace(platform, toggles={**platform.toggles, "firewall_sku": sku})
    for region in naming.platform_resources(changed)["network_regions"].values():
        group = region["resource_group_id"]
        short = group.rsplit("-", 1)[-1]
        assert region["firewall_policy_id"] == (
            f"{group}/providers/Microsoft.Network/firewallPolicies/afwp-alz-{short}-{sku.lower()}"
        )


@pytest.mark.req("FR-NET-13")
def test_flow_logs_go_to_a_storage_account_per_region(repo: RepoPaths) -> None:
    """フローログの書き込み先は、運用ログのリソースグループに置く、リージョンごとのストレージ。

    名前は全世界で一意で、24 文字に収まる。フローログは、VNet と同じサブスクリプションの
    Network Watcher（Azure が自動で作るもの）の下に置く。
    """
    platform = _platform(repo)
    resources = naming.platform_resources(platform)
    logs = resources["logs_resource_group_id"]
    names = set()
    for region, network in resources["network_regions"].items():
        name = network["flow_log_storage_account_name"]
        short = platform.regions[region].short_name
        assert name.startswith(f"stalzfl{short}") and len(name) <= 24 and name.isalnum(), name
        assert network["flow_log_storage_account_id"] == (
            f"{logs}/providers/Microsoft.Storage/storageAccounts/{name}"
        )
        names.add(name)
    assert len(names) == len(resources["network_regions"])

    hub = resources["network_regions"]["japaneast"]["hub_virtual_network_id"]
    connectivity = platform.subscriptions["connectivity"]
    assert naming.flow_log_id(hub, "japaneast") == (
        f"/subscriptions/{connectivity}/resourceGroups/NetworkWatcherRG/providers/"
        "Microsoft.Network/networkWatchers/NetworkWatcher_japaneast/flowLogs/fl-vnet-alz-hub-jpe"
    )


@pytest.mark.req("FR-MGT-02")
def test_log_archive_has_its_own_group_in_the_management_subscription(repo: RepoPaths) -> None:
    """ログの書き出し先は、運用ログとは別のリソースグループに置く（基盤を削除しても残すため）。

    ストレージの名前は全世界で一意で、24 文字に収まる。
    """
    platform = _platform(repo)
    resources = naming.platform_resources(platform)
    management = platform.subscriptions["management"]
    group = resources["log_archive_resource_group_id"]
    name = resources["log_archive_storage_account_name"]

    assert group == f"/subscriptions/{management}/resourceGroups/rg-alz-archive-jpe"
    assert group != resources["logs_resource_group_id"]
    assert name.startswith("stalzlajpe") and len(name) <= 24 and name.isalnum(), name
    assert resources["log_archive_storage_account_id"] == (
        f"{group}/providers/Microsoft.Storage/storageAccounts/{name}"
    )
    flow_logs = {
        region["flow_log_storage_account_name"] for region in resources["network_regions"].values()
    }
    assert name not in flow_logs


@pytest.mark.req("FR-PRT-28")
def test_reservations_go_to_the_narrowest_pool_that_holds_them(repo: RepoPaths) -> None:
    """アドレスの予約は、範囲を含むプールのうち、いちばん狭いものの下に作る。"""
    reservations = [
        {"name": "onprem-osaka", "prefix": "10.10.252.0/22", "description": "大阪の事業所"},
        {"name": "onprem-lab", "prefix": "10.10.8.0/24", "description": "検証室"},
        {"name": "onprem-dc", "prefix": "10.20.64.0/20", "description": "データセンター"},
    ]
    platform = dataclasses.replace(_platform(repo), reservations=reservations)
    resources = naming.platform_resources(platform)
    manager = resources["network_manager_id"]

    assert resources["reservations"] == {
        "onprem-osaka": {
            "id": f"{manager}/ipamPools/ipam-alz-jpe-landingzones/staticCidrs/onprem-osaka",
            "pool_id": f"{manager}/ipamPools/ipam-alz-jpe-landingzones",
            "address_prefix": "10.10.252.0/22",
            "description": "大阪の事業所",
        },
        "onprem-lab": {
            "id": f"{manager}/ipamPools/ipam-alz-jpe-platform/staticCidrs/onprem-lab",
            "pool_id": f"{manager}/ipamPools/ipam-alz-jpe-platform",
            "address_prefix": "10.10.8.0/24",
            "description": "検証室",
        },
        # 基盤用でも払い出し用でもない残りは、リージョンのプールに置く。
        "onprem-dc": {
            "id": f"{manager}/ipamPools/ipam-alz-jpw/staticCidrs/onprem-dc",
            "pool_id": f"{manager}/ipamPools/ipam-alz-jpw",
            "address_prefix": "10.20.64.0/20",
            "description": "データセンター",
        },
    }
    assert naming.reservation_pool("192.168.0.0/24", {"japaneast": "10.10.0.0/16"}) is None


@pytest.mark.req("FR-VND-03", "FR-VND-04")
def test_landing_zone_names_follow_the_convention(repo: RepoPaths) -> None:
    platform = _platform(repo)
    subscription_id = "99999999-9999-9999-9999-999999999999"
    definition = {"management_group": "corp", "networks": {"japaneast": {"size": 24}}}

    zone = naming.landing_zone(platform, "sales-portal", definition, subscription_id)
    network = zone["networks"]["japaneast"]
    shared = naming.platform_resources(platform)["network_regions"]["japaneast"]

    assert zone["management_group_id"] == "alz-corp"
    assert zone["budget_id"] == (
        f"/subscriptions/{subscription_id}/providers/Microsoft.Consumption/budgets/"
        "budget-sales-portal"
    )
    assert network["resource_group_id"] == (
        f"/subscriptions/{subscription_id}/resourceGroups/rg-sales-portal-network-jpe"
    )
    assert network["virtual_network_id"].endswith("/virtualNetworks/vnet-sales-portal-jpe")
    assert network["security_group_id"].endswith("/networkSecurityGroups/nsg-sales-portal-jpe")
    assert network["route_table_id"].endswith("/routeTables/rt-sales-portal-jpe")
    assert network["pool"] == shared["ipam_pools"]["landingzones"]
    assert network["member_id"] == (
        f"{shared['network_group_ids']['corp']}/staticMembers/sales-portal-jpe"
    )
    assert naming.landing_zone_subscription_name(platform, "sales-portal") == "alz-sales-portal"


@pytest.mark.req("FR-GOV-04")
def test_exemptions_sit_where_the_definition_says(repo: RepoPaths) -> None:
    platform = _platform(repo)
    subscription = "/subscriptions/99999999-9999-9999-9999-999999999999"
    definition = {
        "management_group": "corp",
        "exemptions": [
            {"name": "whole", "assignment": "root/Deploy-ASC-Monitoring"},
            {
                "name": "group",
                "assignment": "landingzones/Enforce-GR-Storage0",
                "resource_group": "rg-web",
            },
            {
                "name": "one",
                "assignment": "corp/Deny-Public-Endpoints",
                "resource_group": "rg-web",
                "resource": "Microsoft.Storage/storageAccounts/stweb001",
            },
            # MCSB のポリシーを書いたものは、v1 と v2 の割り当てに 1 つずつ。
            {"name": "benchmark", "mcsb": ["a451c1ef-c6ca-483d-87ed-f49761e3ffb5"]},
        ],
    }

    found = naming.landing_zone(platform, "shop", definition, subscription.rsplit("/", 1)[-1])
    exemption = "providers/Microsoft.Authorization/policyExemptions"
    assignment = "providers/Microsoft.Authorization/policyAssignments"
    groups = "/providers/Microsoft.Management/managementGroups"

    assert found["exemptions"] == {
        "whole": {
            "id": f"{subscription}/{exemption}/whole",
            "assignment_id": f"{groups}/alz/{assignment}/Deploy-ASC-Monitoring",
        },
        "group": {
            "id": f"{subscription}/resourceGroups/rg-web/{exemption}/group",
            "assignment_id": f"{groups}/alz-landingzones/{assignment}/Enforce-GR-Storage0",
        },
        "one": {
            "id": (
                f"{subscription}/resourceGroups/rg-web/providers/Microsoft.Storage"
                f"/storageAccounts/stweb001/{exemption}/one"
            ),
            "assignment_id": f"{groups}/alz-corp/{assignment}/Deny-Public-Endpoints",
        },
        "benchmark-v1": {
            "id": f"{subscription}/{exemption}/benchmark-v1",
            "assignment_id": f"{groups}/alz/{assignment}/Deploy-ASC-Monitoring",
        },
        "benchmark-v2": {
            "id": f"{subscription}/{exemption}/benchmark-v2",
            "assignment_id": f"{groups}/alz/{assignment}/Deploy-MCSB2-Monitoring",
        },
    }


@pytest.mark.req("FR-VND-08")
def test_decommissioned_landing_zone_moves_and_nothing_else_changes(repo: RepoPaths) -> None:
    """廃止すると、置き場所だけが廃止用の管理グループに変わる。ネットワークの名前と所属は変わらない。"""
    platform = _platform(repo)
    subscription_id = "99999999-9999-9999-9999-999999999999"
    definition = {"management_group": "online", "networks": {"japaneast": {"size": 26}}}
    retired = {**definition, "decommissioned": True}

    before = naming.landing_zone(platform, "shop", definition, subscription_id)
    after = naming.landing_zone(platform, "shop", retired, subscription_id)

    assert before["management_group_id"] == "alz-online"
    assert after["management_group_id"] == "alz-decommissioned"
    assert after["networks"] == before["networks"]


def test_sandbox_landing_zone_joins_no_network_group(repo: RepoPaths) -> None:
    platform = _platform(repo)
    definition = {"management_group": "sandbox", "networks": {"japaneast": {"size": 26}}}

    zone = naming.landing_zone(platform, "lab", definition, "9" * 8 + "-9999-9999-9999-" + "9" * 12)

    assert zone["networks"]["japaneast"]["member_id"] is None


@pytest.mark.req("FR-SEC-02")
def test_defender_plans_default_to_the_profile_and_follow_the_definition(repo: RepoPaths) -> None:
    """払い出しのプランは、定義に書けばその内容、書かなければ全体の既定になること。"""
    platform = _platform(repo)
    default = naming.defender_plans(platform)

    assert set(default) == {
        naming.DEFENDER_PLANS[key]["name"] for key in platform.toggles["defender_plans"]
    }
    assert naming.defender_plans(platform, {"owner": "owner@contoso.co.jp"}) == default
    assert naming.defender_plans(platform, {"defender_plans": []}) == {}

    chosen = naming.defender_plans(platform, {"defender_plans": ["servers_p2", "storage"]})
    assert chosen["VirtualMachines"]["sub_plan"] == "P2"
    # アップロード時のマルウェアスキャンは、量に応じた費用がかかるので、有効にしない。
    assert chosen["StorageAccounts"]["extensions"]["OnUploadMalwareScanning"] is False

    # 通知は、基盤のセキュリティ担当に届く。払い出しでは、責任者にも届く。
    security = list(platform.contacts["security"])
    assert naming.defender_contacts(platform) == security
    assert naming.defender_contacts(platform, {"owner": "owner@contoso.co.jp"}) == [
        *security,
        "owner@contoso.co.jp",
    ]
    assert naming.defender_contacts(platform, {"owner": security[0]}) == security


@pytest.mark.req("FR-MGT-03", "FR-MGT-06")
def test_subscription_settings_are_named_by_convention(repo: RepoPaths) -> None:
    """どのサブスクリプションにも置く設定の名前と、サービス正常性の通知先。"""
    platform = _platform(repo)
    settings = naming.subscription_settings(platform, "00000000-0000-0000-0000-000000000001")
    subscription = "/subscriptions/00000000-0000-0000-0000-000000000001"
    group = f"{subscription}/resourceGroups/rg-alz-service-health-jpe"

    assert settings == {
        "activity_log_setting_id": (
            f"{subscription}/providers/Microsoft.Insights/diagnosticSettings/to-law-alz-jpe"
        ),
        "sentinel_setting_id": (
            f"{subscription}/providers/Microsoft.Insights/diagnosticSettings/"
            "to-law-alz-sentinel-jpe"
        ),
        "service_health_resource_group_id": group,
        "service_health_action_group_id": (
            f"{group}/providers/Microsoft.Insights/actionGroups/ag-alz-service-health"
        ),
        "service_health_alert_id": (
            f"{group}/providers/Microsoft.Insights/activityLogAlerts/alert-alz-service-health"
        ),
        # AMBA のアラートの置き場所と、その通知（名前は、どのサブスクリプションでも同じ）。
        "amba_resource_group_id": f"{subscription}/resourceGroups/rg-alz-amba-jpe",
        "amba_alert_processing_rule_id": (
            f"{subscription}/resourceGroups/rg-alz-amba-jpe/providers/"
            "Microsoft.AlertsManagement/actionRules/apr-alz-amba"
        ),
    }

    # 基盤用サブスクリプションの知らせは、基盤の担当に届く。
    # 払い出したサブスクリプションの知らせは、その責任者だけに届く。
    assert naming.service_health_contacts(platform) == list(platform.contacts["platform_alerts"])
    assert naming.service_health_contacts(platform, {"owner": "owner@contoso.co.jp"}) == [
        "owner@contoso.co.jp"
    ]


@pytest.mark.req("FR-SEC-02", "NFR-CST-01")
def test_defender_plans_of_each_profile(repo: RepoPaths) -> None:
    """設定に書けるプランと、プロファイルごとの既定。"""
    schema = json.loads((repo.schemas / "toggles.schema.json").read_text(encoding="utf-8"))
    assert set(schema["$defs"]["defender_plan"]["enum"]) == set(naming.DEFENDER_PLANS)

    def default(profile: str) -> set[str]:
        toggles = config.read_yaml(repo.config / "profiles" / f"{profile}.yaml")["toggles"]
        return {naming.DEFENDER_PLANS[key]["name"] for key in toggles["defender_plans"]}

    # free は、必要なものだけ（管理操作と Key Vault）。
    # 守るリソースの数で費用が膨らむプランは、既定にしない。
    assert default("free") == {"Arm", "KeyVaults"}
    # production は、すべて。
    assert default("production") == {plan["name"] for plan in naming.DEFENDER_PLANS.values()}
