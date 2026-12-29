"""見本の Azure。Azure Resource Manager と Log Analytics への問い合わせに、見本のデータで答える。"""

from __future__ import annotations

import ipaddress
import json
import re
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from alzkit import exemptions, firewall, naming, roles, services
from alzkit.config import Hierarchy, Platform
from alzportal import demo_access
from alzportal.demo_addresses import Pools, reservations
from alzportal.demo_agents import DemoFoundry
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_http import json_response
from alzportal.demo_insights import Insights
from alzportal.demo_personas import BY_KEY
from alzportal.demo_purchases import DemoPrices
from alzportal.forms import PLATFORM_FILE
from alzportal.i18n import Language

_ROLES = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}

# サービスが、スポークに作った Private DNS ゾーン。
# (払い出し, リソースグループ, ゾーン, ハブへのリンクの数)
_SERVICE_ZONES = [
    ("data-lab", "rg-data-lab-db", "lab-db.private.postgres.database.azure.com", 2),
    ("recruit-site", "mc_rg-recruit-aks", "3f9a1c2e.privatelink.japaneast.azmk8s.io", 1),
]

# だれが、どのサブスクリプションで、どのロールを持つか。
# (人, サブスクリプション ID, ロール, 範囲の続き)
_ASSIGNMENTS = [
    ("sato", "aaaaaaaa-0000-4000-8000-000000000001", roles.OWNER, ""),
    ("sato", "aaaaaaaa-0000-4000-8000-000000000002", roles.READER, ""),
    ("suzuki", "aaaaaaaa-0000-4000-8000-000000000003", roles.CONTRIBUTOR, ""),
    # リソースグループだけへの割り当て。サブスクリプションを見られる根拠にはならない。
    (
        "suzuki",
        "aaaaaaaa-0000-4000-8000-000000000001",
        roles.CONTRIBUTOR,
        "/resourceGroups/rg-shared",
    ),
]

_MARK = re.compile(r"// alzportal:([a-z-]+)")

_COST_PATH = re.compile(r"/subscriptions/([0-9a-f-]+)/providers/Microsoft\.CostManagement/query")

_ASSIGNED_TO = re.compile(r"assignedTo\('([0-9a-f-]+)'\)")

_ASSIGNMENTS_PATH = re.compile(
    r"^/subscriptions/([0-9a-f-]+)/providers/Microsoft\.Authorization/roleAssignments$"
)

# アドレスのプールの一覧と、プール 1 つへの問い合わせ（使用量、結び付いたリソース）。
_POOLS_PATH = re.compile(r".*/networkManagers/[^/]+/ipamPools(?:/([^/]+)/([A-Za-z]+))?")

_VNET_PATH = re.compile(
    r"/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Network/virtualNetworks/[^/]+",
    re.IGNORECASE,
)

_GROUP_PATH = re.compile(r"/subscriptions/([^/]+)/resourceGroups/([^/]+)", re.IGNORECASE)

_RESOURCES_PATH = re.compile(
    r"/subscriptions/([^/]+)/resourceGroups/([^/]+)/resources", re.IGNORECASE
)

_RESOURCE_FILTER = re.compile(r"resourceType eq '([^']+)' and name eq '((?:[^']|'')*)'")

_POLICY_ASSIGNMENT_PATH = re.compile(
    r".*/providers/Microsoft\.Authorization/policyAssignments/[^/]+", re.IGNORECASE
)

_PLACED = re.compile(r"subscriptionId == '([0-9a-f-]+)'")


class DemoCredential:
    """Azure につながないので、トークンは使われない。"""

    def get_token(self, *scopes: str) -> Any:
        @dataclass
        class Token:
            token: str = "demo"
            expires_on: int = int(time.time()) + 3600

        return Token()


# 見本の、Entra ID のログ。テーブルから、直近 7 日の行の数と、最後に届いてからの時間。
# アプリのサインインは、シークレットや証明書を持つアプリがないので、ない。
ENTRA_LOGS = {
    "AuditLogs": (412, timedelta(hours=2)),
    "SigninLogs": (38, timedelta(hours=5)),
    "AADNonInteractiveUserSignInLogs": (1204, timedelta(minutes=40)),
    "AADManagedIdentitySignInLogs": (3870, timedelta(minutes=10)),
}


class DemoAzure:
    """Azure Resource Manager の代わりに答える。"""

    def __init__(
        self, platform: Platform, hierarchy: Hierarchy, shared_zones: Iterable[str] = ()
    ) -> None:
        self._platform = platform
        self._shared_zones = list(shared_zones)
        """基盤の共有の Private DNS ゾーンの名前（alzkit.dns の shared_zone_names）。"""
        self._groups = naming.hierarchies(platform, hierarchy)["root"]["groups"]
        self.state = "deployed"
        """いま答えている基盤の状態。`STATES` のどれか。"""
        self.applied: dict[str, dict[str, Any]] = {}
        """申請が適用された払い出し。名前から定義。権限と、新しいサブスクリプションが、これに従う。"""
        self.changed: Callable[[], dict[str, bool]] = dict
        """動いているデプロイか削除が、ここまでに作った（True）、消した（False）スタック。"""
        self._pools = Pools(platform)
        self.reservations = reservations(platform)
        """適用された、アドレスの予約。基盤の設定の申請が適用されると、変わる。"""
        self.mails: list[dict[str, str]] = []
        """送ったことにしたメール。宛先と件名。"""
        self.foundry: DemoFoundry | None = None
        """見本のエージェント。ログの検索と、モデルの一覧にも答える。"""
        self._prices = DemoPrices(platform)
        """予約のカタログと、小売価格。"""
        self.entra_logs = dict(ENTRA_LOGS)
        """運用ログのワークスペースに届いている、Entra ID のログ。"""
        self.policy_backups: list[dict[str, Any]] = []
        """ポリシーが作った Recovery Services コンテナーの数（サブスクリプションごと）。"""
        self.user_subnets: dict[str, list[dict[str, Any]]] = {}
        """利用者が作ったサブネット。VNet の ID（小文字）から、名前と範囲（addressPrefix）。"""
        self.subnet_uses: dict[str, dict[str, list[dict[str, str]]]] = {}
        """サブネットを使っているもの。<VNet の ID（小文字）>/<サブネット> から、
        Azure の項目（ipConfigurations など）。"""
        self.resource_groups: dict[str, set[str]] = {}
        """利用者のリソースグループ。サブスクリプションの ID から、名前（小文字）。"""
        self.resources: dict[str, set[str]] = {}
        """利用者のリソース。サブスクリプションの ID から、
        <リソースグループ>/<プロバイダー>/<種類>/<名前>（小文字）。"""
        self.unplaced: set[str] = set()
        """最上位の管理グループの下にない、サブスクリプション（既存のものを使う払い出しの準備の前）。"""
        self.unowned: set[str] = set()
        """払い出しの ID が所有者でない、サブスクリプション（同じく、準備の前）。"""
        self.team_members: Callable[[str], set[str]] = lambda team: set()
        """チームのグループのメンバー（オブジェクト ID）。見本の Graph が答える。"""
        self.team_groups: Callable[[], dict[str, str]] = dict
        """あるチームのグループ（チームの名前から、オブジェクト ID）。見本の Graph が答える。"""
        self.application_principals: Callable[[], dict[str, str]] = dict
        """あるチームのアプリのサービスプリンシパル（<チーム>/<アプリ> から、オブジェクト ID）。"""
        self._insights = Insights(
            platform.root_id,
            {
                **{
                    subscription_id: role
                    for role, subscription_id in platform.subscriptions.items()
                },
                platform.control_plane_subscription_id: "control-plane",
            },
        )

        self._user_resources()

    def _user_resources(self) -> None:
        """利用者のリソースグループとリソース。見本の準拠と推奨事項、払い出しの定義に出てくるもの。"""
        self.resources = {key: set(value) for key, value in self._insights.resources().items()}
        self.resource_groups = {
            key: {rest.split("/", 1)[0] for rest in value} for key, value in self.resources.items()
        }
        for definition in LANDING_ZONES.values():
            for item in definition.get("exemptions", []):
                if item.get("resource_group"):
                    self.resource_groups.setdefault(definition["subscription_id"], set()).add(
                        item["resource_group"].lower()
                    )
        self.unplaced = set()
        self.unowned = set()
        self.in_networks = _in_networks(self._platform)

    def _has(self, stack: str) -> bool:
        """このスタックが作るものが、いま Azure にあるか。"""
        return self.changed().get(stack, self.state == "deployed")

    def apply(self, path: str, definition: dict[str, Any]) -> None:
        """パイプラインが、申請を適用した。`path` は、変えたファイル。"""
        if path == PLATFORM_FILE:
            self.reservations = definition.get("reservations", [])
        else:
            name = path.rsplit("/", 1)[1].removesuffix(".yaml")
            # 書いていなければ、新しく作る。ID は、いつも同じになるように、名前から決める。
            created = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{name}.example.com"))
            self.applied[name] = {"subscription_id": created, **definition}

    def reset(self) -> None:
        """適用された申請を、なかったことにする。"""
        self.applied = {}
        self.reservations = reservations(self._platform)
        self.mails = []
        self._user_resources()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    # --- データ -------------------------------------------------------------

    def subscriptions(self) -> list[dict[str, Any]]:
        root = self._platform.root_id
        # 基盤用のサブスクリプションは、管理グループのスタックが置く。払い出したものは、
        # 払い出しのスタックが置く。置かれるまでは、最上位の管理グループの直下にある。
        platform = self._has("management-groups")
        vended = platform and self._has("landing-zones")
        # Azure での名前は、Azure にある値なので、訳さない。
        # 払い出したサブスクリプション。(ID, Azure での名前, 管理グループ, 払い出しの名前)
        # 払い出しの名前は、払い出しのスタックが付けるタグ（landing_zone）。
        landing_zones = [
            (
                "aaaaaaaa-0000-4000-8000-000000000001",
                "サブスクリプション 3",
                "corp",
                "sales-portal",
            ),
            ("aaaaaaaa-0000-4000-8000-000000000002", "{root}-data-lab", "corp", "data-lab"),
            (
                "aaaaaaaa-0000-4000-8000-000000000003",
                "{root}-recruit-site",
                "online",
                "recruit-site",
            ),
        ]
        rows = [
            {
                "id": subscription_id,
                "name": f"サブスクリプション（{role}）",
                "state": "Enabled",
                "groups": self._chain(role if platform else ""),
            }
            for role, subscription_id in self._platform.subscriptions.items()
        ]
        rows += [
            {
                "id": subscription_id,
                "name": name.format(root=root),
                "state": "Enabled",
                "groups": self._chain(group if vended else ""),
                "landing_zone": landing_zone if vended else "",
            }
            for subscription_id, name, group, landing_zone in landing_zones
        ]
        rows += [
            {
                "id": definition["subscription_id"],
                "name": f"{root}-{name}",
                "state": "Enabled",
                "groups": self._chain(definition["management_group"] if vended else ""),
                "landing_zone": name if vended else "",
            }
            for name, definition in self.applied.items()
            if name not in LANDING_ZONES
        ]
        return sorted(rows, key=lambda row: row["name"])

    def management_groups(self) -> list[dict[str, Any]]:
        platform = self._platform
        top = {"name": platform.root_id, "display_name": platform.root_display_name, "parent": ""}
        if not self._has("management-groups"):
            return [top]
        groups = (
            {
                "name": group["id"],
                "display_name": group["display_name"],
                "parent": group["parent_id"],
            }
            for group in self._groups.values()
        )
        return [top, *groups]

    def network(self) -> list[dict[str, Any]]:
        """VNet、ネットワークの管理、運用ログの保存先。"""
        names = naming.platform_resources(self._platform)
        regions = names["network_regions"]
        rows: list[dict[str, Any]] = []
        spokes: dict[str, list[str]] = {region: [] for region in regions}
        if self._has("landing-zones"):
            # はじめからある払い出しと、申請が適用された払い出し。
            for name, definition in sorted({**LANDING_ZONES, **self.applied}.items()):
                found = naming.landing_zone(
                    self._platform, name, definition, definition["subscription_id"]
                )
                for region, network in found["networks"].items():
                    connected = definition["management_group"] == naming.HUB_CONNECTED_GROUP
                    if connected:
                        spokes[region].append(network["virtual_network_id"])
                    # アドレスは、払い出し用のプールから、順に割り当てる。
                    pool = ipaddress.ip_network(network["pool"]["address_prefix"])
                    taken = sum(row["location"] == region for row in rows)
                    block = list(pool.subnets(new_prefix=24))[taken]
                    size = definition["networks"][region]["size"]
                    rows.append(
                        _vnet(
                            network["virtual_network_id"],
                            region,
                            str(next(block.subnets(new_prefix=size))),
                            [network["hub_virtual_network_id"]] if connected else [],
                            len(definition["networks"][region].get("subnets", [])),
                        )
                    )
        if self._has("connectivity"):
            for region, found in regions.items():
                pool = ipaddress.ip_network(found["ipam_pools"]["platform"]["address_prefix"])
                prefix = str(next(pool.subnets(new_prefix=22)))
                hub = found["hub_virtual_network_id"]
                rows.append(_vnet(hub, region, prefix, spokes[region], 0))
                rows += _hub_parts(self._platform, region, found)
            rows.append(_resource(names["network_manager_id"], self._platform.primary_region.name))
            if self._platform.toggles.get("ddos_protection") == "network":
                primary = self._platform.primary_region.name
                rows.append(_resource(names["ddos_protection_plan_id"], primary))
        if self._has("management"):
            rows.append(
                _resource(names["log_analytics_workspace_id"], self._platform.primary_region.name)
            )
        return rows

    def dns(self) -> list[dict[str, Any]]:
        if not self._has("connectivity"):
            return []
        names = naming.platform_resources(self._platform)
        return [{"scope": names["dns_resource_group_id"].lower(), "zones": 58}]

    def dns_zones(self) -> list[dict[str, Any]]:
        """Private DNS ゾーン（台帳）。共有、カスタム、サービスが作ったもの。"""
        return [
            {
                "id": zone_id,
                "name": zone_id.rsplit("/", 1)[-1],
                "subscription_id": zone_id.split("/")[2],
                "landing_zone": owner,
                "record_sets": records,
            }
            for zone_id, owner, records, _ in self._private_zones()
        ]

    def role_assignments_found(self) -> list[dict[str, Any]]:
        """ロールの割り当て（権限の台帳）。払い出しの定義の使う人のとおりと、そのほかの見本。"""
        return demo_access.role_assignments(
            self._platform,
            {**LANDING_ZONES, **self.applied},
            self.team_groups(),
            self.application_principals(),
            landing_zones=self._has("landing-zones"),
            policy=self._has("policy"),
        )

    def landing_zone_exemptions(self) -> list[dict[str, Any]]:
        """払い出しの適用除外（台帳）。払い出しの定義のうち、いま効かせるもの。"""
        if not self._has("landing-zones"):
            return []
        definitions = {**LANDING_ZONES, **self.applied}
        today = exemptions.today()
        return [
            {"name": name.lower(), "subscription_id": definition["subscription_id"]}
            for owner, definition in definitions.items()
            if definition.get("subscription_id")
            for item in exemptions.active(services.with_exemptions(owner, definition), today)
            for name in exemptions.names(item)
        ]

    def firewall_policies(self) -> list[dict[str, Any]]:
        """ファイアウォールのポリシーと、その中のルールのまとまり（ファイアウォールのある構成だけ）。"""
        if not (self._platform.toggles.get("firewall") and self._has("connectivity")):
            return []
        root = self._platform.root_id
        landing_zones = (
            firewall.rule_collection_groups({**LANDING_ZONES, **self.applied})
            if self._has("landing-zones")
            else {}
        )
        rows = []
        for region, found in naming.platform_resources(self._platform)["network_regions"].items():
            policy = found["firewall_policy_id"]
            names = [f"rcg-{root}-common"] if self._platform.firewall_rules else []
            names += [f"rcg-lz-{name}" for name in landing_zones.get(region, [])]
            rows.append(
                {
                    "id": policy.lower(),
                    "groups": [{"id": f"{policy}/ruleCollectionGroups/{name}"} for name in names],
                }
            )
        return rows

    def dns_links(self) -> list[dict[str, Any]]:
        """Private DNS ゾーンのリンク。"""
        return [
            {"zone": zone_id, "name": name, "network": network.lower()}
            for zone_id, _, _, links in self._private_zones()
            for name, network in links
        ]

    def _private_zones(self) -> list[tuple[str, str, int, list[tuple[str, str]]]]:
        """(ゾーンの ID, 払い出し, レコードセットの数, (リンクの名前, VNet の ID) の一覧)。"""
        resources = naming.platform_resources(self._platform)
        hubs = [found["hub_virtual_network_id"] for found in resources["network_regions"].values()]
        definitions = {**LANDING_ZONES, **self.applied}
        spokes = {
            name: naming.landing_zone(
                self._platform, name, definition, definition["subscription_id"]
            )
            for name, definition in definitions.items()
        }
        zones: list[tuple[str, str, int, list[tuple[str, str]]]] = []
        if self._has("connectivity"):
            # ファイアウォールのない基盤では、corp のスポークが、共有のゾーンに直接リンクする。
            corp = [
                (network["dns_link_name"], network["virtual_network_id"])
                for name, found in spokes.items()
                if definitions[name]["management_group"] == "corp" and self._has("landing-zones")
                for network in found["networks"].values()
            ]
            group = resources["dns_resource_group_id"]
            for zone in self._shared_zones:
                records = 3 if zone == "privatelink.blob.core.windows.net" else 1
                zones.append(
                    (
                        f"{group}/providers/microsoft.network/privatednszones/{zone}".lower(),
                        "",
                        records,
                        corp,
                    )
                )
        if not self._has("landing-zones"):
            return zones
        group = resources["custom_dns_resource_group_id"]
        for name, definition in sorted(definitions.items()):
            for zone in definition.get("private_dns_zones", []):
                links = [(f"hub-{hub.rsplit('-', 1)[-1]}", hub) for hub in hubs] + [
                    (network["dns_link_name"], network["virtual_network_id"])
                    for network in spokes[name]["networks"].values()
                ]
                zones.append(
                    (
                        f"{group}/providers/microsoft.network/privatednszones/{zone}".lower(),
                        name,
                        5,
                        links,
                    )
                )
        # サービスが作ったゾーン。ハブへのリンクは、ポリシーが足す（採用サイトは、まだ片方だけ）。
        for name, group_name, zone, linked in _SERVICE_ZONES:
            subscription = definitions[name]["subscription_id"]
            links = [(hub.rsplit("/", 1)[-1], hub) for hub in hubs[:linked]] + [
                (network["dns_link_name"], network["virtual_network_id"])
                for network in spokes[name]["networks"].values()
            ]
            group_id = f"/subscriptions/{subscription}/resourcegroups/{group_name}"
            zones.append((_zone_id(group_id, zone), "", 2, links))
        return zones

    def policy(self) -> list[dict[str, Any]]:
        if not self._has("policy"):
            return []
        root = self._platform.root_id
        counts = {root: 10, f"{root}-platform": 35, f"{root}-landingzones": 43, f"{root}-corp": 5}
        return [
            {"scope": naming.management_group_resource_id(name).lower(), "assignments": count}
            for name, count in counts.items()
        ]

    def role_assignments(self, subscription_id: str, object_id: str) -> list[dict[str, Any]]:
        scope = f"/subscriptions/{subscription_id}"
        if object_id == demo_access.VENDING:
            # 払い出しの ID は、払い出したサブスクリプションの所有者（作ったか、準備で割り当てた）。
            if subscription_id in self.unowned:
                return []
            owner = f"{scope}{roles.definition_id(roles.OWNER)}"
            return [
                {
                    "properties": {
                        "scope": scope,
                        "roleDefinitionId": owner,
                        "principalId": object_id,
                    }
                }
            ]
        granted = [
            (target, role, suffix)
            for persona, target, role, suffix in _ASSIGNMENTS
            if BY_KEY[persona].principal.object_id == object_id
        ]
        for definition in self.applied.values():
            # 申請が適用された払い出しでは、サブスクリプションへの権限は、定義のとおり。
            target = definition["subscription_id"]
            granted = [grant for grant in granted if grant[0] != target or grant[2]]
            granted += [
                (target, _ROLES[access["role"]], "")
                for access in definition["access"]
                if access.get("principal_id") == object_id
                or object_id in self.team_members(access.get("team", ""))
            ]
        return [
            {
                "properties": {
                    "scope": scope + suffix,
                    "roleDefinitionId": f"{scope}{roles.definition_id(role)}",
                    "principalId": object_id,
                }
            }
            for target, role, suffix in granted
            if target == subscription_id
        ]

    def _entra_logs(self) -> httpx.Response:
        if not self._has("management"):
            return json_response(
                {"error": {"code": "ResourceNotFound", "message": "Workspace not found."}}, 404
            )
        now = datetime.now(UTC)
        rows = [
            [table, count, (now - ago).isoformat().replace("+00:00", "Z")]
            for table, (count, ago) in self.entra_logs.items()
        ]
        columns = [
            {"name": "Source", "type": "string"},
            {"name": "Rows", "type": "long"},
            {"name": "Last", "type": "datetime"},
        ]
        return json_response(
            {"tables": [{"name": "PrimaryResult", "columns": columns, "rows": rows}]}
        )

    # --- 通信の代わり -------------------------------------------------------

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        workspace = naming.platform_resources(self._platform)["log_analytics_workspace_id"]
        if path == f"{workspace}/query" and "alzportal:entra-logs" in request.content.decode():
            return self._entra_logs()
        agents = self.foundry.arm(request) if self.foundry else None
        if agents is not None:
            return agents
        priced = self._prices.handle(request)
        if priced is not None:
            return priced
        if path == "/providers/Microsoft.ResourceGraph/resources":
            query = json.loads(request.content)["query"]
            if "alzportal:subscriptions" in query:
                return json_response({"data": self.subscriptions()})
            if "alzportal:management-groups" in query:
                return json_response({"data": self.management_groups()})
            if "alzportal:placed" in query:
                return json_response({"data": self._placed(query)})
            if "alzportal:network-group-resources" in query:
                return json_response({"data": self.network_group_resources(query)})
            if "alzportal:ai-resources" in query:
                return json_response({"data": self.ai_resources(query)})
            if "alzportal:data-capacities" in query:
                return json_response({"data": self.data_capacities(query)})
            if "alzportal:databricks-workspaces" in query:
                return json_response({"data": self.databricks_workspaces(query)})
            for mark, rows in (
                ("network", self.network),
                ("dns", self.dns),
                ("policy", self.policy),
                ("private-dns-zones", self.dns_zones),
                ("private-dns-links", self.dns_links),
                ("firewall-policies", self.firewall_policies),
                ("landing-zone-exemptions", self.landing_zone_exemptions),
                ("backup-vaults", lambda: self.policy_backups),
                ("role-assignments", self.role_assignments_found),
                ("role-definitions", lambda: demo_access.role_definitions(self._platform)),
            ):
                if f"alzportal:{mark}" in query:
                    return json_response({"data": rows()})
            # 費用、セキュリティ、準拠、推奨事項（demo_insights.py）。
            asked = json.loads(request.content)
            mark = _MARK.search(query)
            if mark and mark.group(1) == "benchmark-exemptions" and not self._has("policy"):
                # 基盤全体の適用除外は、ポリシーのスタックが作る。
                return json_response({"data": []})
            found = mark and self._insights.graph(mark.group(1), asked.get("subscriptions") or [])
            if found is not None:
                return json_response({"data": found})
        cost = _COST_PATH.fullmatch(path)
        if cost:
            return json_response(self._insights.cost(cost.group(1), json.loads(request.content)))
        if path == "/emails:send" and request.method == "POST":
            # 見本のメールは、送らずに覚えておく。
            sent = json.loads(request.content)
            self.mails.append(
                {
                    "to": sent["recipients"]["to"][0]["address"],
                    "subject": sent["content"]["subject"],
                }
            )
            return json_response({"id": request.headers["Operation-Id"], "status": "Running"}, 202)
        # 推奨事項とポリシーの定義の文は、本物と同じく、頼まれた言語で答える。
        if "/providers/microsoft.authorization/policydefinitions/" in path.lower():
            definition = self._insights.definition(path, _asked_language(request))
            if definition:
                return json_response(definition)
        if "/providers/microsoft.authorization/policysetdefinitions/" in path.lower():
            initiative = self._insights.initiative(path)
            if initiative:
                return json_response(initiative)
        if path.startswith("/providers/Microsoft.Security/assessmentMetadata/"):
            assessment = self._insights.assessment(
                path.rsplit("/", 1)[-1], _asked_language(request)
            )
            if assessment:
                return json_response(assessment)
        pools = _POOLS_PATH.fullmatch(path)
        if pools and self._has("connectivity"):
            name, action = pools.groups()
            vnets = [row for row in self.network() if row["prefixes"]]
            if action == "getPoolUsage":
                return json_response(self._pools.usage(name, vnets, self.reservations))
            if action == "listAssociatedResources":
                return json_response(
                    {"value": self._pools.associated(name, vnets, self.reservations)}
                )
            return json_response({"value": self._pools.list()})
        if request.method == "GET" and _VNET_PATH.fullmatch(path):
            network = self.virtual_network(path)
            if network:
                return json_response(network)
        assignments = _ASSIGNMENTS_PATH.match(path)
        if assignments:
            object_id = _ASSIGNED_TO.search(request.url.params.get("$filter", ""))
            if object_id:
                return json_response(
                    {"value": self.role_assignments(assignments.group(1), object_id.group(1))}
                )
        if request.method == "GET" and _POLICY_ASSIGNMENT_PATH.fullmatch(path):
            found = self._insights.policy_assignment(path) if self._has("policy") else None
            if found:
                return json_response(found)
        resources = _RESOURCES_PATH.fullmatch(path)
        if request.method == "GET" and resources:
            return json_response({"value": self._resources(resources[1], resources[2], request)})
        group = _GROUP_PATH.fullmatch(path)
        if (
            request.method == "GET"
            and group
            and group[2].lower() in self.resource_groups.get(group[1], set())
        ):
            return json_response({"id": path, "name": group[2]})
        return json_response(
            {"error": {"code": "NotInDemo", "message": f"Not in the demo: {path}"}}, 404
        )

    def network_group_resources(self, query: str) -> list[dict[str, Any]]:
        """払い出しのネットワークのリソースグループ（問い合わせに並べたもの）にあるリソース。
        払い出しのスタックが作ったものと、利用者が置いたもの（`in_networks`）。"""
        rows: list[dict[str, Any]] = []
        if self._has("landing-zones"):
            made = ["virtual_network_id", "security_group_id", "route_table_id"]
            for name, definition in sorted({**LANDING_ZONES, **self.applied}.items()):
                found = naming.landing_zone(
                    self._platform, name, definition, definition["subscription_id"]
                )
                for network in found["networks"].values():
                    rows += [_group_resource(network[key], {"landing_zone": name}) for key in made]
            rows += self.in_networks
        asked = query.lower()
        return [row for row in rows if f"'{row['group_id']}'" in asked]

    def data_capacities(self, query: str) -> list[dict[str, str]]:
        """データの一式のリソースグループ（問い合わせに並べたもの）にある、Fabric の容量。"""
        if not self._has("landing-zones"):
            return []
        return [
            {"name": "fabric0a1b2c3d", "state": "Active", "resource_group": group}
            for name, definition in sorted({**LANDING_ZONES, **self.applied}.items())
            if "data" in definition.get("services", {})
            and f"'{(group := naming.data_resource_group(name))}'" in query
        ]

    def databricks_workspaces(self, query: str) -> list[dict[str, str]]:
        """Databricks の一式のリソースグループ（問い合わせに並べたもの）にある、ワークスペース。"""
        if not self._has("landing-zones"):
            return []
        return [
            {"url": "adb-1234567890123456.7.azuredatabricks.net", "resource_group": group}
            for name, definition in sorted({**LANDING_ZONES, **self.applied}.items())
            if "databricks" in definition.get("services", {})
            and f"'{(group := naming.databricks_resource_group(name))}'" in query
        ]

    def ai_resources(self, query: str) -> list[dict[str, str]]:
        """AI の一式のリソースグループ（問い合わせに並べたもの）にある、つなぐ先。"""
        if not self._has("landing-zones"):
            return []
        rows = []
        for name, definition in sorted({**LANDING_ZONES, **self.applied}.items()):
            group = naming.ai_resource_group(name)
            ai = definition.get("services", {}).get("ai")
            if ai is None or f"'{group}'" not in query:
                continue
            made = {"microsoft.cognitiveservices/accounts": "aif-0a1b2c3d"}
            if ai.get("gateway", True):
                made["microsoft.apimanagement/service"] = "apim-ai-0a1b2c3d"
            if ai.get("registry", True):
                made["microsoft.containerregistry/registries"] = "crai0a1b2c3d"
            rows += [
                {"name": resource, "type": kind, "resource_group": group}
                for kind, resource in made.items()
            ]
        return rows

    def _placed(self, query: str) -> list[dict[str, str]]:
        """最上位の管理グループの下にある、そのサブスクリプション。見本では、準備の前のもの
        （`unplaced`）のほかは、どれも下にある。"""
        found = _PLACED.search(query)
        return [{"id": found[1]}] if found and found[1] not in self.unplaced else []

    def _resources(
        self, subscription_id: str, group: str, request: httpx.Request
    ) -> list[dict[str, str]]:
        """リソースグループの中の、その種類と名前のリソース。"""
        found = _RESOURCE_FILTER.search(request.url.params.get("$filter", ""))
        if not found:
            return []
        kind, name = found[1], found[2].replace("''", "'")
        wanted = f"{group}/{kind}/{name}".lower()
        if wanted not in self.resources.get(subscription_id, set()):
            return []
        return [{"name": name, "type": kind}]

    def virtual_network(self, path: str) -> dict[str, Any] | None:
        """払い出しの VNet（GET の応答）。基盤のサブネットは、VNet の範囲の頭から順に取る。"""
        wanted = path.lower()
        row = next((row for row in self.network() if row["id"] == wanted), None)
        if row is None:
            return None
        for name, definition in {**LANDING_ZONES, **self.applied}.items():
            found = naming.landing_zone(
                self._platform, name, definition, definition["subscription_id"]
            )["networks"]
            region = next(
                (
                    key
                    for key, item in found.items()
                    if item["virtual_network_id"].lower() == wanted
                ),
                None,
            )
            if region is not None:
                break
        else:
            return None
        free = [ipaddress.ip_network(row["prefixes"][0])]
        subnets = []
        for item in sorted(definition["networks"][region].get("subnets", []), key=_size_order):
            block = min(
                (block for block in free if block.prefixlen <= item["size"]),
                key=lambda block: (-block.prefixlen, int(block.network_address)),
            )
            taken = next(block.subnets(new_prefix=item["size"]))
            free.remove(block)
            free += list(block.address_exclude(taken))
            subnets.append({"name": item["name"], "addressPrefix": str(taken)})
        subnets += self.user_subnets.get(wanted, [])
        return {
            "id": path,
            "name": path.rsplit("/", 1)[-1],
            "location": region,
            "properties": {
                "addressSpace": {"addressPrefixes": row["prefixes"]},
                "subnets": [
                    {
                        "name": subnet["name"],
                        "properties": {
                            "addressPrefix": subnet["addressPrefix"],
                            **self.subnet_uses.get(f"{wanted}/{subnet['name']}", {}),
                        },
                    }
                    for subnet in subnets
                ],
            },
        }

    def _chain(self, group: str) -> list[dict[str, str]]:
        """サブスクリプションの上にある管理グループ。近いものから。空なら、最上位の直下。"""
        chain = []
        found = self._groups.get(group)
        while found:
            chain.append({"displayName": found["display_name"], "name": found["id"]})
            found = next(
                (other for other in self._groups.values() if other["id"] == found["parent_id"]),
                None,
            )
        top = {"displayName": self._platform.root_display_name, "name": self._platform.root_id}
        return [*chain, top]


def _size_order(subnet: Mapping[str, Any]) -> int:
    """大きいサブネット（プレフィックス長の小さいもの）から。"""
    return int(subnet["size"])


def _asked_language(request: httpx.Request) -> Language:
    """Azure に頼まれた文の言語（Accept-Language）。本物と同じく、日本語でなければ英語。"""
    asked = request.headers.get("Accept-Language", "")
    return "ja" if asked.strip().lower().startswith("ja") else "en"


def _zone_id(group_id: str, zone: str) -> str:
    return f"{group_id}/providers/microsoft.network/privatednszones/{zone}".lower()


def _resource(resource_id: str, location: str) -> dict[str, Any]:
    return {
        "id": resource_id.lower(),
        "name": resource_id.rsplit("/", 1)[-1],
        "location": location,
        "state": "Succeeded",
        "prefixes": None,
        "peerings": None,
        "subnets": None,
        "sku": None,
        "address": None,
    }


def _hub_parts(platform: Platform, region: str, found: Mapping[str, Any]) -> list[dict[str, Any]]:
    """ハブの部品（production だけ）。切り替え項目で有効なもの。名前は接続のスタックと同じ。"""
    toggles = platform.toggles
    root, short = platform.root_id, platform.regions[region].short_name
    group = f"{found['resource_group_id']}/providers/Microsoft.Network"
    # ファイアウォールのプライベート IP は、AzureFirewallSubnet（ハブの先頭）の 5 番目のアドレス。
    hub = ipaddress.ip_network(found["ipam_pools"]["platform"]["address_prefix"])
    parts = [
        ("firewall", found["firewall_id"], toggles.get("firewall_sku"), str(hub[4])),
        ("vpn_gateway", f"{group}/virtualNetworkGateways/vgw-{root}-vpn-{short}", "VpnGw2AZ", None),
        (
            "expressroute_gateway",
            f"{group}/virtualNetworkGateways/vgw-{root}-er-{short}",
            "ErGw1AZ",
            None,
        ),
        ("bastion", f"{group}/bastionHosts/bas-{root}-{short}", toggles.get("bastion_sku"), None),
        ("dns_private_resolver", f"{group}/dnsResolvers/dnspr-{root}-{short}", None, None),
    ]
    return [
        _resource(resource_id, region) | {"sku": sku, "address": address}
        for toggle, resource_id, sku, address in parts
        if toggles.get(toggle)
    ]


def _in_networks(platform: Platform) -> list[dict[str, Any]]:
    """利用者が、営業ポータルのネットワークのリソースグループに置いたもの。

    基盤を消すと、リソースグループごと消える（削除の確認の画面に出る）。
    """
    definition = LANDING_ZONES["sales-portal"]
    found = naming.landing_zone(platform, "sales-portal", definition, definition["subscription_id"])
    group = next(iter(found["networks"].values()))["resource_group_id"]
    return [
        _group_resource(f"{group}/providers/{rest}", {"owner": "sales-portal"})
        for rest in (
            "Microsoft.Storage/storageAccounts/stsalesportalexport",
            "Microsoft.Network/publicIPAddresses/pip-sales-portal-ops",
        )
    ]


def _group_resource(resource_id: str, tags: dict[str, str]) -> dict[str, Any]:
    """Resource Graph の行（spokes.py の `GROUP_RESOURCES_QUERY`）。"""
    group, _, rest = resource_id.partition("/providers/")
    return {
        "id": resource_id,
        "name": resource_id.rsplit("/", 1)[-1],
        # どれも、リソースグループの直下のもの（<プロバイダー>/<種類>/<名前>）。
        "type": "/".join(rest.split("/")[:2]).lower(),
        "group_id": group.lower(),
        "tags": tags,
    }


def _vnet(
    resource_id: str, location: str, prefix: str, peers: list[str], subnets: int
) -> dict[str, Any]:
    peerings = [
        {"properties": {"peeringState": "Connected", "remoteVirtualNetwork": {"id": peer}}}
        for peer in peers
    ]
    found = _resource(resource_id, location)
    return {**found, "prefixes": [prefix], "peerings": peerings, "subnets": subnets}
