"""部品を外す前の切り離し（alzkit detach）。ADR-0047。"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

import httpx
import pytest

from alzkit import config, detach, naming
from alzkit.arm import ArmClient, ArmError, ArmWriter
from alzkit.config import Platform
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

SPOKE = "/subscriptions/77777777-7777-7777-7777-777777777777/resourceGroups/rg-app-network-jpe"


class FakeNetwork:
    """DDoS 保護プラン、VNet、割り当て、ルールのまとまり、転送ルールセットのリンクを持つ Azure。

    `modify` が True の間は、ポリシー（Modify）が、外した VNet にプランを付け直す。
    """

    def __init__(self, platform: Platform) -> None:
        self.platform = platform
        self.plan = detach.plan_id(platform)
        self.modify_rounds = 0
        """VNet の PUT のうち、この回数までは、プランを付け直す（変更が行き渡るまで）。"""
        self.denied_rounds = 0
        """VNet の PUT のうち、この回数までは、拒否のポリシーが断る（削除が行き渡るまで）。"""
        self.resources: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.puts: list[tuple[str, dict[str, Any]]] = []

    def add(self, resource_id: str, body: dict[str, Any]) -> None:
        self.resources[resource_id.lower()] = {"id": resource_id, **body}

    def network(self, network_id: str, *, protected: bool = True) -> None:
        properties: dict[str, Any] = {
            "addressSpace": {"addressPrefixes": ["10.10.0.0/24"]},
            "subnets": [{"name": "snet-app", "properties": {"addressPrefix": "10.10.0.0/26"}}],
            "enableDdosProtection": protected,
        }
        if protected:
            properties["ddosProtectionPlan"] = {"id": self.plan}
        self.add(
            network_id,
            {
                "name": network_id.rsplit("/", 1)[-1],
                "location": "japaneast",
                "properties": properties,
            },
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        key = path.lower()
        if path == "/providers/Microsoft.ResourceGraph/resources":
            return httpx.Response(200, json={"data": self._graph(json.loads(request.content))})
        if request.method == "GET":
            if key in self.resources:
                return httpx.Response(200, json=self._view(key))
            children = [
                value for name, value in self.resources.items() if name.startswith(key + "/")
            ]
            if key.endswith(("/rulecollectiongroups", "/virtualnetworklinks", "/roleassignments")):
                return httpx.Response(200, json={"value": children})
            return httpx.Response(404, json={"error": {"code": "NotFound"}})
        if request.method == "PUT":
            body = json.loads(request.content)
            self.puts.append((path, body))
            if "/virtualnetworks/" in key and self.denied_rounds > 0:
                self.denied_rounds -= 1
                return httpx.Response(403, json={"error": {"code": "RequestDisallowedByPolicy"}})
            if "/virtualnetworks/" in key and self.modify_rounds > 0:
                self.modify_rounds -= 1
                body["properties"]["enableDdosProtection"] = True
                body["properties"]["ddosProtectionPlan"] = {"id": self.plan}
            current = self.resources.get(key, {})
            self.resources[key] = {**current, **body, "id": current.get("id", path)}
            return httpx.Response(200, json=self.resources[key])
        if request.method == "DELETE":
            self.deleted.append(path)
            self.resources.pop(key, None)
            return httpx.Response(200)
        return httpx.Response(405)

    def _view(self, key: str) -> dict[str, Any]:
        found = dict(self.resources[key])
        if key == self.plan.lower():
            networks = [
                {"id": value["id"]}
                for value in self.resources.values()
                if (value.get("properties") or {}).get("ddosProtectionPlan", {}).get("id")
                == self.plan
            ]
            found["properties"] = {"virtualNetworks": networks}
        return found

    def _graph(self, body: dict[str, Any]) -> list[dict[str, str]]:
        query = body["query"]
        if query.startswith("policyresources"):
            listed = query.split("name in~ (", 1)[1].split(")", 1)[0]
            names = {name.lower() for name in re.findall(r"'([^']+)'", listed)}
            enforced_only = "DoNotEnforce" in query
            return [
                {"id": value["id"]}
                for value in self.resources.values()
                if "/policyassignments/" in value["id"].lower()
                and value["name"].lower() in names
                and not (
                    enforced_only and value["properties"].get("enforcementMode") == "DoNotEnforce"
                )
            ]
        return [
            {"id": value["id"]}
            for value in self.resources.values()
            if "/virtualnetworks/" in value["id"].lower()
            and (value.get("properties") or {}).get("ddosProtectionPlan", {}).get("id") == self.plan
        ]


def _free(repo: RepoPaths) -> Platform:
    """production から free に戻すときの切り替え項目。

    リポジトリの設定（`config/settings.yaml`）で選んだプロファイルと、変えた切り替え項目にはよらない。
    """
    return config.load(repo.config, profile="free")


def _production(repo: RepoPaths) -> Platform:
    """ネットワークの部品を全部置いたときの切り替え項目。ほかは free のまま。"""
    platform = _free(repo)
    toggles = {
        **platform.toggles,
        "ddos_protection": "network",
        "firewall": True,
        "dns_private_resolver": True,
        "expressroute_gateway": True,
        "vpn_gateway": True,
    }
    return dataclasses.replace(platform, toggles=toggles)


def _hub(platform: Platform) -> str:
    return naming.platform_resources(platform)["network_regions"][platform.primary_region.name][
        "hub_virtual_network_id"
    ]


def _region(platform: Platform) -> dict[str, Any]:
    return naming.platform_resources(platform)["network_regions"][platform.primary_region.name]


def _writer(fake: FakeNetwork) -> ArmWriter:
    return ArmWriter(FakeCredential(), transport=httpx.MockTransport(fake.handler))


def _assignments(fake: FakeNetwork) -> tuple[str, str]:
    group = "/providers/Microsoft.Management/managementGroups/alz-landingzones"
    enable = f"{group}/providers/Microsoft.Authorization/policyAssignments/Enable-DDoS-VNET"
    guardrail = f"{group}/providers/Microsoft.Authorization/policyAssignments/Enforce-GR-Network0"
    fake.add(
        enable,
        {
            "name": "Enable-DDoS-VNET",
            "location": "japaneast",
            "identity": {"type": "SystemAssigned"},
            "properties": {
                "enforcementMode": "Default",
                "parameters": {"effect": {"value": "Modify"}},
            },
        },
    )
    fake.add(
        guardrail,
        {
            "name": "Enforce-GR-Network0",
            "location": "japaneast",
            "identity": {"type": "SystemAssigned"},
            "properties": {
                "enforcementMode": "Default",
                "parameters": {
                    "ddosPlanResourceId": {"value": fake.plan},
                    "vnetModifyDdos": {"value": "Modify"},
                    "subnetUdr": {"value": "Deny"},
                },
            },
        },
    )
    return enable, guardrail


@pytest.mark.req("NFR-OPS-01")
def test_policy_stops_the_ddos_modify_with_the_values_the_policy_stack_writes(
    repo: RepoPaths,
) -> None:
    """プランを外すとき、VNet に付け直す効果を止める。

    ガードレールの値は、ポリシーのスタックが書く値と同じ。
    """
    platform = _free(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    enable, guardrail = _assignments(fake)
    role = f"{fake.plan}/providers/Microsoft.Authorization/roleAssignments/r1"
    fake.add(role, {"name": "r1"})

    with _writer(fake) as arm:
        steps = detach.policy_steps(arm, platform, [])
        assert len(steps) == 3
        for step in steps:
            step.run()
        assert detach.policy_steps(arm, platform, []) == []

    put = dict(fake.puts)
    assert put[enable]["properties"]["enforcementMode"] == "DoNotEnforce"
    assert put[enable]["identity"] == {"type": "SystemAssigned"}
    parameters = put[guardrail]["properties"]["parameters"]
    assert parameters["vnetModifyDdos"] == {"value": "Disabled"}
    assert parameters["ddosPlanResourceId"] == {"value": ""}
    assert parameters["subnetUdr"] == {"value": "Deny"}
    assert fake.deleted == [role]

    settings = (repo.root / "modules" / "policy" / "settings.tf").read_text(encoding="utf-8")
    assert 'local.ddos_plan_exists ? local.resources.ddos_protection_plan_id : ""' in settings
    assert 'local.ddos_plan_exists ? "Modify" : "Disabled"' in settings
    assert f'["{detach.ENABLE_DDOS}", "{detach.NETWORK_GUARDRAIL}"]' in settings


@pytest.mark.req("NFR-OPS-01")
def test_policy_stops_enforcing_the_assignments_a_toggle_removes(repo: RepoPaths) -> None:
    """切り替え項目で外す割り当て（AMBA など）は、ポリシーのスタックが消すまで、強制しない。

    外すまでの間に、ポリシーが、各スタックの片付けたものを作り直さないため。外さない割り当てには触れない。
    """
    platform = _free(repo)
    closed = config.closed_policy_assignments(platform, repo.config)
    assert "Deploy-AMBA-Connectivity" in closed
    fake = FakeNetwork(platform)
    group = "/providers/Microsoft.Management/managementGroups/alz-connectivity"
    amba = f"{group}/providers/Microsoft.Authorization/policyAssignments/Deploy-AMBA-Connectivity"
    kept = f"{group}/providers/Microsoft.Authorization/policyAssignments/Deploy-Private-DNS-Zones"
    for assignment_id in (amba, kept):
        fake.add(
            assignment_id,
            {
                "name": assignment_id.rsplit("/", 1)[-1],
                "location": "japaneast",
                "identity": {"type": "SystemAssigned"},
                "properties": {"enforcementMode": "Default", "parameters": {}},
            },
        )

    with _writer(fake) as arm:
        steps = detach.policy_steps(arm, platform, closed)
        assert [step.description for step in steps] == [f"外す割り当てを強制しない: {amba}"]
        steps[0].run()
        assert detach.policy_steps(arm, platform, closed) == []

    ((path, body),) = fake.puts
    assert path == amba
    assert body["properties"]["enforcementMode"] == "DoNotEnforce"
    assert body["identity"] == {"type": "SystemAssigned"}
    assert body["location"] == "japaneast"
    # 割り当てごと消すのは、ポリシーのスタック。
    assert set(closed) <= set(config.excluded_policy_assignments(platform, repo.config))


def test_nothing_is_detached_while_the_parts_stay(repo: RepoPaths) -> None:
    """部品を外さないとき（production のまま）は、何も手放さない。"""
    platform = _production(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    _assignments(fake)
    fake.network(f"{SPOKE}/providers/Microsoft.Network/virtualNetworks/vnet-app-jpe")
    fake.network(_hub(platform))

    with _writer(fake) as arm:
        assert detach.policy_steps(arm, platform, []) == []
        assert detach.landing_zone_steps(arm, platform) == []
        assert detach.connectivity_steps(arm, platform) == ([], [])


def test_nothing_is_detached_once_the_plan_is_gone(repo: RepoPaths) -> None:
    """プランがもうなければ（free のまま）、何も手放さない。何度実行しても同じ。"""
    platform = _free(repo)
    fake = FakeNetwork(platform)
    _assignments(fake)

    with _writer(fake) as arm:
        assert detach.policy_steps(arm, platform, []) == []
        assert detach.landing_zone_steps(arm, platform) == []
        assert detach.connectivity_steps(arm, platform) == ([], [])


@pytest.mark.req("NFR-OPS-01")
def test_landing_zones_release_what_they_made_on_the_hub(repo: RepoPaths) -> None:
    """払い出しが作った、ハブの部品を使うものを手放す。

    ルールのまとまり、ルールセットのリンク、VNet の関連付け。

    ハブのもの（共通のルール、ハブのリンク、ハブの VNet）には触れない。
    """
    platform = _free(repo)
    region = _region(platform)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    spoke = f"{SPOKE}/providers/Microsoft.Network/virtualNetworks/vnet-app-jpe"
    fake.network(spoke)
    fake.network(_hub(platform))
    policy = region["firewall_policy_id"]
    fake.add(policy, {"name": "afwp"})
    common = f"{policy}/ruleCollectionGroups/rcg-{platform.root_id}-common"
    rules = f"{policy}/ruleCollectionGroups/rcg-lz-app"
    fake.add(common, {"name": f"rcg-{platform.root_id}-common"})
    fake.add(rules, {"name": "rcg-lz-app"})
    ruleset = region["forwarding_ruleset_id"]
    fake.add(ruleset, {"name": "dnsfrs"})
    hub_link = f"{ruleset}/virtualNetworkLinks/hub"
    spoke_link = f"{ruleset}/virtualNetworkLinks/app-jpe"
    fake.add(hub_link, {"properties": {"virtualNetwork": {"id": _hub(platform)}}})
    fake.add(spoke_link, {"properties": {"virtualNetwork": {"id": spoke}}})

    with _writer(fake) as arm:
        steps = detach.landing_zone_steps(arm, platform)
        for step in steps:
            step.run()

    assert sorted(fake.deleted) == sorted([rules, spoke_link])
    assert [path for path, _ in fake.puts] == [spoke]
    body = fake.puts[0][1]
    assert body["properties"]["enableDdosProtection"] is False
    assert "ddosProtectionPlan" not in body["properties"]
    assert body["properties"]["subnets"] == fake.resources[spoke.lower()]["properties"]["subnets"]


@pytest.mark.req("NFR-OPS-01")
def test_networks_are_detached_again_until_the_policy_change_reaches_them(
    repo: RepoPaths,
) -> None:
    """効果を止めた直後は、ポリシーがプランを付け直す。外れるまで、間隔をあけてやり直す。"""
    platform = _free(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    hub = _hub(platform)
    fake.network(hub)
    fake.modify_rounds = 2
    waits: list[float] = []

    with _writer(fake) as arm:
        steps, others = detach.connectivity_steps(arm, platform, sleep=waits.append)
        assert others == []
        steps[0].run()

    assert len(fake.puts) == 3
    assert waits == [detach.RETRY_INTERVAL] * 2
    assert fake.resources[hub.lower()]["properties"]["enableDdosProtection"] is False


def test_detaching_gives_up_after_the_timeout(repo: RepoPaths) -> None:
    """いつまでも付け直されるなら（効果を止め忘れたなど）、待つのをやめて失敗する。"""
    platform = _free(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    fake.network(_hub(platform))
    fake.modify_rounds = 100

    with _writer(fake) as arm:
        steps, _ = detach.connectivity_steps(arm, platform, sleep=lambda _: None, timeout=120)
        with pytest.raises(TimeoutError):
            steps[0].run()


@pytest.mark.req("NFR-OPS-01")
def test_hubs_are_detached_on_destroy_and_other_networks_are_reported(repo: RepoPaths) -> None:
    """基盤の削除では、production のままでもハブを外す。ほかに残る VNet は、知らせるだけ。"""
    platform = _production(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    spoke = f"{SPOKE}/providers/Microsoft.Network/virtualNetworks/vnet-app-jpe"
    fake.network(spoke)
    fake.network(_hub(platform))

    with _writer(fake) as arm:
        steps, others = detach.connectivity_steps(arm, platform, destroy=True, sleep=lambda _: None)
        for step in steps:
            step.run()

    assert [path for path, _ in fake.puts] == [_hub(platform)]
    assert others == [spoke]


@pytest.mark.req("NFR-OPS-01")
def test_destroy_waits_while_a_deleted_deny_policy_still_refuses_the_hub(repo: RepoPaths) -> None:
    """削除では、割り当てとハブの適用除外を、少し前に消している。行き渡るまでは、断られても待つ。"""
    platform = _production(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    hub = _hub(platform)
    fake.network(hub)
    fake.denied_rounds = 2
    waits: list[float] = []

    with _writer(fake) as arm:
        steps, _ = detach.connectivity_steps(arm, platform, destroy=True, sleep=waits.append)
        steps[0].run()

    assert len(fake.puts) == 3
    assert waits == [detach.RETRY_INTERVAL] * 2
    assert fake.resources[hub.lower()]["properties"]["enableDdosProtection"] is False


def test_a_policy_refusal_is_an_error_while_the_platform_stays(repo: RepoPaths) -> None:
    """部品を外すだけのときは、ハブの適用除外がある。断られたら、待たずに失敗する。"""
    platform = _free(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    fake.network(_hub(platform))
    fake.denied_rounds = 1

    with _writer(fake) as arm:
        steps, _ = detach.connectivity_steps(arm, platform, sleep=lambda _: None)
        with pytest.raises(ArmError) as refused:
            steps[0].run()

    assert refused.value.code == "RequestDisallowedByPolicy"
    assert len(fake.puts) == 1


def test_dry_run_reads_only(repo: RepoPaths) -> None:
    """--dry-run（読み取りの ID）では、手放すものを数えるだけで、変えない。"""
    platform = _free(repo)
    fake = FakeNetwork(platform)
    fake.add(fake.plan, {"name": "ddos", "location": "japaneast"})
    fake.network(_hub(platform))

    with ArmClient(FakeCredential(), transport=httpx.MockTransport(fake.handler)) as arm:
        steps, _ = detach.connectivity_steps(arm, platform)
        assert len(steps) == 1
        with pytest.raises(TypeError):
            steps[0].run()
    assert fake.puts == []


def test_api_versions_and_names_match_the_stacks(repo: RepoPaths) -> None:
    """Terraform と同じ API バージョンと名前で扱う。"""
    stacks = repo.root / "stacks"
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [
            *(stacks / "landing-zones").glob("*.tf"),
            *(stacks / "connectivity").glob("*.tf"),
        ]
    )
    found = dict(re.findall(r'"Microsoft\.([\w/]+)@([\d-]+)"', text))
    assert found["Network/virtualNetworks"] == detach.NETWORK_API
    assert found["Network/ddosProtectionPlans"] == detach.NETWORK_API
    assert found["Network/firewallPolicies/ruleCollectionGroups"] == detach.NETWORK_API
    assert found["Network/dnsForwardingRulesets/virtualNetworkLinks"] == detach.FORWARDING_API
    assert 'name = "rcg-lz-${var.name}"' in text
    policy = (repo.root / "modules" / "policy").glob("*.tf")
    policy_text = "\n".join(path.read_text(encoding="utf-8") for path in policy)
    assert (
        f"Microsoft.Authorization/policyAssignments@{detach.POLICY_ASSIGNMENT_API}" in policy_text
    )
    assert f"Microsoft.Authorization/roleAssignments@{detach.ROLE_ASSIGNMENT_API}" in policy_text


class FakeManager(FakeNetwork):
    """接続構成と、その反映（commit と、反映の状態）も持つ。"""

    def __init__(self, platform: Platform) -> None:
        super().__init__(platform)
        self.commits: list[dict[str, Any]] = []
        self.status_reads = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/commit"):
            self.commits.append(json.loads(request.content))
            return httpx.Response(200, json={})
        if request.method == "POST" and path.endswith("/listDeploymentStatus"):
            self.status_reads += 1
            # 1 回目は反映の前（古い時刻）。2 回目は反映中、3 回目で終わる。
            time, state = {1: ("t0", "Deployed"), 2: ("t1", "Deploying")}.get(
                self.status_reads, ("t1", "Deployed")
            )
            regions = json.loads(request.content)["regions"]
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"region": region, "deploymentStatus": state, "commitTime": time}
                        for region in regions
                    ]
                },
            )
        return super().handler(request)


@pytest.mark.req("NFR-OPS-01")
def test_spokes_stop_using_the_hub_gateway_before_the_gateway_goes(repo: RepoPaths) -> None:
    """ゲートウェイを外すとき、ハブのゲートウェイを使わない接続を、先に反映して終わるまで待つ。

    接続のスタックが後で書く値（useHubGateway を False）と、反映の中身（全リージョンの構成）は同じ。
    """
    platform = _production(repo)
    toggles = {**platform.toggles, "expressroute_gateway": False, "vpn_gateway": False}
    platform = dataclasses.replace(platform, toggles=toggles)
    fake = FakeManager(platform)
    configs = detach.hub_and_spoke_ids(platform)
    for config_id in configs:
        fake.add(
            config_id,
            {
                "name": config_id.rsplit("/", 1)[-1],
                "properties": {
                    "connectivityTopology": "HubAndSpoke",
                    "provisioningState": "Succeeded",
                    "appliesToGroups": [{"networkGroupId": "ng", "useHubGateway": "True"}],
                },
            },
        )
    waits: list[float] = []

    with _writer(fake) as arm:
        steps, _ = detach.connectivity_steps(arm, platform, sleep=waits.append)
        assert len(steps) == 1
        steps[0].run()

    assert [path for path, _ in fake.puts] == configs
    for _, body in fake.puts:
        assert body["properties"]["appliesToGroups"] == [
            {"networkGroupId": "ng", "useHubGateway": "False"}
        ]
        assert "provisioningState" not in body["properties"]
    assert fake.commits == [
        {
            "commitType": "Connectivity",
            "configurationIds": configs,
            "targetLocations": sorted(platform.regions),
        }
    ]
    assert waits == [detach.DEPLOYMENT_POLL]

    text = (repo.root / "stacks" / "connectivity" / "network-manager.tf").read_text(
        encoding="utf-8"
    )
    assert (
        '"cc-${local.root_id}-hub-and-spoke-${module.config.regions[each.key].short_name}"' in text
    )
    # スポークからゲートウェイを使わせる条件は、設定のモジュールにある。
    assert 'useHubGateway = local.gateway ? "True" : "False"' in text
    hub = (repo.root / "stacks" / "connectivity" / "hub.tf").read_text(encoding="utf-8")
    assert "gateway = module.config.hub_gateway" in hub
    outputs = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")
    assert "local.toggles.expressroute_gateway || local.toggles.vpn_gateway" in outputs
    assert (
        "ids = [for name in sort(keys(local.regions)) : azapi_resource.hub_and_spoke[name].id]"
        in text
    )


def test_spokes_keep_the_hub_gateway_while_a_gateway_stays(repo: RepoPaths) -> None:
    """どちらかのゲートウェイが残るときと、もう使っていないときは、反映し直さない。"""
    platform = _production(repo)
    fake = FakeManager(platform)
    for config_id in detach.hub_and_spoke_ids(platform):
        fake.add(config_id, {"properties": {"appliesToGroups": [{"useHubGateway": "True"}]}})

    with _writer(fake) as arm:
        assert detach.connectivity_steps(arm, platform) == ([], [])
        toggles = {**platform.toggles, "expressroute_gateway": False, "vpn_gateway": False}
        for config_id in detach.hub_and_spoke_ids(platform):
            fake.add(config_id, {"properties": {"appliesToGroups": [{"useHubGateway": "False"}]}})
        released = dataclasses.replace(platform, toggles=toggles)
        assert detach.connectivity_steps(arm, released) == ([], [])
    assert fake.commits == []
