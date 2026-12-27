"""構成図。Azure の実際の構成を、設定と、パイプラインの実行状況に重ねる。

図は保存しない。開くたびに、次の 3 つから組み立てる
（docs/adr/ADR-0020-live-architecture-diagram.md）。

- 実際の構成: Azure Resource Graph
- あるべき構成: リポジトリの設定（config/）。名前と ID は、命名規則から決まる
- 実行状況: 基盤と払い出しのパイプライン（pipeline.py）

返すのは、要素（状態と情報を持つ）と、切り口ごとの並べ方（どの要素が、どの要素の下にあるか）。
画面は、これを木として描くだけで、Azure のことは知らない。
要素の呼び方、補足、情報の見出し、状態の理由は、画面の言語（ADR-0048）。Azure と設定にある名前は、
そのまま。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Hierarchy, Platform, Stack
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.directory import PLATFORM_LABELS, Directory, LandingZones, Subscription
from alzportal.github import INSTALLED, GitHubApp, GitHubError
from alzportal.i18n import pick, t
from alzportal.pipeline import DEPLOYING, DESTROYING, DRIFTED, FAILED, Activity, Pipeline

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
NETWORK_QUERY = """// alzportal:network
resources
| where type in~ ('microsoft.network/virtualnetworks', 'microsoft.network/networkmanagers',
                  'microsoft.operationalinsights/workspaces', 'microsoft.network/azurefirewalls',
                  'microsoft.network/virtualnetworkgateways', 'microsoft.network/bastionhosts',
                  'microsoft.network/dnsresolvers', 'microsoft.network/ddosprotectionplans')
| project id = tolower(id), name, location, state = tostring(properties.provisioningState),
          prefixes = properties.addressSpace.addressPrefixes,
          peerings = properties.virtualNetworkPeerings,
          subnets = array_length(properties.subnets),
          sku = coalesce(tostring(properties.sku.tier), tostring(sku.name)),
          address = tostring(properties.ipConfigurations[0].properties.privateIPAddress)"""

DNS_QUERY = """// alzportal:dns
resources
| where type =~ 'microsoft.network/privatednszones'
| summarize zones = count() by scope = tolower(strcat('/subscriptions/', subscriptionId,
                                                      '/resourceGroups/', resourceGroup))"""

POLICY_QUERY = """// alzportal:policy
policyresources
| where type =~ 'microsoft.authorization/policyassignments'
| summarize assignments = count() by scope = tolower(tostring(properties.scope))"""

# 要素の状態。パイプラインから決まるもの（削除中、デプロイ中、失敗、差分あり。pipeline.py）と、
# Azure にあるかどうかで決まるもの。複数に当てはまるときは、パイプラインから決まるものを先にする。
OK = "ok"
MISSING = "missing"
_ORDER = (DESTROYING, DEPLOYING, FAILED, DRIFTED)

# Azure が返すリソースの状態（provisioningState）のうち、作り終わっていないもの。
_UNFINISHED = {
    "Creating": DEPLOYING,
    "Updating": DEPLOYING,
    "Deleting": DESTROYING,
    "Failed": FAILED,
}


def _reasons() -> dict[str, str]:
    """状態ごとの、なぜその状態か。"""
    return pick(
        {
            "ja": {
                DESTROYING: "基盤の削除が、動いています。",
                DEPLOYING: "変更の反映が、動いています。",
                FAILED: "最後の実行が、失敗しました。",
                DRIFTED: "設定と実環境に、まだ反映されていない差分があります。",
                MISSING: "設定にありますが、Azure にありません。",
            },
            "en": {
                DESTROYING: "The platform is being destroyed.",
                DEPLOYING: "Changes are being applied.",
                FAILED: "The last run failed.",
                DRIFTED: (
                    "There are differences between the configuration and Azure that are not "
                    "applied yet."
                ),
                MISSING: "In the configuration, but not in Azure.",
            },
        }
    )


def _unfinished_reasons() -> dict[str, str]:
    """Azure で作り終わっていない要素の、なぜその状態か。"""
    return pick(
        {
            "ja": {
                DEPLOYING: "Azure で、作成か変更が進んでいます。",
                DESTROYING: "Azure で、削除が進んでいます。",
                FAILED: "Azure での作成か変更が、失敗したままになっています。",
            },
            "en": {
                DEPLOYING: "It is being created or changed in Azure.",
                DESTROYING: "It is being deleted in Azure.",
                FAILED: "Creating or changing it in Azure failed, and it is still failed.",
            },
        }
    )


# 要素の種類。画面が、絵と呼び方を決めるのに使う。
GROUP = "management-group"
SUBSCRIPTION = "subscription"
HUB = "hub"
SPOKE = "spoke"
NETWORK_MANAGER = "network-manager"
DNS = "dns"
WORKSPACE = "workspace"
POLICY = "policy"
REGION = "region"
SHARED = "shared"
FIREWALL = "firewall"
GATEWAY = "gateway"
BASTION = "bastion"
RESOLVER = "resolver"
DDOS = "ddos"
STACK = "stack"
LANDING_ZONE = "landing-zone"

# 親とのつなぎ方。
CONNECTED = "connected"
"""ハブとスポークが、つながっている。"""
PENDING = "pending"
"""つなぐ設定だが、まだつながっていない。"""

_LANDING_ZONES = "landing-zones"


def _region_roles() -> dict[str, str]:
    return pick(
        {
            "ja": {"primary": "主リージョン", "secondary": "副リージョン"},
            "en": {"primary": "Primary region", "secondary": "Secondary region"},
        }
    )


def _levels() -> dict[str, str]:
    """見ている人の、サブスクリプションでの権限。"""
    return pick(
        {
            "ja": {
                "owner": "所有者",
                "contributor": "共同作成者",
                "reader": "閲覧者",
                "admin": "基盤管理者",
            },
            "en": {
                "owner": "Owner",
                "contributor": "Contributor",
                "reader": "Reader",
                "admin": "Platform administrator",
            },
        }
    )


def _not_placed() -> str:
    return t(
        "まだ、この管理グループに置かれていません。", "Not placed in this management group yet."
    )


def _on_premises() -> str:
    return t(
        "オンプレミスとの接続。接続そのもの（回線や機器との接続）は、基盤管理者が作る",
        "Connects to on-premises. Platform administrators make the connection itself "
        "(to the circuit or the device)",
    )


def _count(number: int, word: str) -> str:
    """英語の数（1 zone、2 zones）。"""
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _ordinal(number: int) -> str:
    """英語の順番（1st、2nd、3rd、4th、11th）。"""
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{'th' if number % 100 in (11, 12, 13) else suffix}"


_IDLE_REFRESH = 60.0
"""動きがない間に、画面が読み直す間隔（秒）。"""


@dataclass(frozen=True)
class Element:
    id: str
    kind: str
    name: str
    detail: str = ""
    """名前の下に出す 1 行（アドレスの範囲、役割など）。"""
    stack: str = ""
    """これを作るスタック。スタックが作らないものは空。"""
    item: str = ""
    """払い出しの名前。払い出しのスタックが作るものだけ。"""
    state: str = ""
    """状態。まとめるだけの要素と、ポータルから確かめられない要素は空。"""
    reason: str = ""
    """なぜ、その状態か。"""
    since: str = ""
    """状態のもとになった実行が、始まった時刻（UTC）。"""
    url: str = ""
    """その実行の、GitHub のページ。基盤管理者にだけ出す。"""
    facts: tuple[tuple[str, str], ...] = ()
    """選んだときに出す情報。（見出し、値）。"""
    landing_zone: str = ""
    """見ている人が申請できる払い出しなら、その名前。"""


@dataclass
class _View:
    key: str
    title: str
    nodes: list[dict[str, str]] = field(default_factory=list)

    def add(self, element: Element, parent: Element | None = None, link: str = "") -> None:
        self.nodes.append({"id": element.id, "parent": parent.id if parent else "", "link": link})


class Diagram:
    def __init__(
        self,
        platform: Platform,
        hierarchy: Hierarchy,
        stacks: Iterable[Stack],
        arm: ArmClient,
        directory: Directory,
        landing_zones: LandingZones,
        pipeline: Pipeline,
        github: GitHubApp,
        *,
        remember: float = 15,
    ) -> None:
        self._platform = platform
        self._groups = naming.hierarchies(platform, hierarchy)["root"]
        # ポータルのスタックは、基盤のパイプラインが扱わない。
        self._stacks = [stack for stack in stacks if stack.layer != "portal"]
        self._arm = arm
        self._directory = directory
        self._landing_zones = landing_zones
        self._pipeline = pipeline
        self._github = github
        # 何人が見ていても、Azure に聞くのは 15 秒に 1 回。
        self._remember = remember
        self._remembered = TtlCache(remember)

    def forget(self) -> None:
        self._remembered.clear()

    def view(self, principal: Principal) -> dict[str, Any]:
        """この人に見せる構成図。基盤の共有部分と、この人が見られるサブスクリプション（FR-PRT-25）。

        覚えておくのは、Azure から読んだもの（言語によらない）だけ。呼び名や見出しは、
        表示のたびに、画面の言語で付ける（ADR-0048）。
        """
        activity, active, known = self._activity()
        build = _Build(
            self._platform,
            self._groups,
            self._stacks,
            self._landing_zones(),
            self._directory,
            principal,
            self._remembered.get("azure", self._azure),
            activity,
        )
        views = build.views()
        return {
            # パイプラインが動いているか。動いている間は、画面が短い間隔で読み直す（FR-PRT-23）。
            "active": active,
            "refresh": max(1.0, self._remember) if active else _IDLE_REFRESH,
            # 実行状況を読めたか。読めなければ、状態は、Azure にあるかどうかだけで決まる。
            "pipeline": known,
            "elements": [
                asdict(element) | ({} if principal.admin else {"url": ""})
                for element in build.elements.values()
            ],
            "views": [asdict(view) for view in views],
        }

    def _activity(self) -> tuple[dict[tuple[str, str], Activity], bool, bool]:
        """スタックごとの状態、パイプラインが動いているか、それを読めたか。"""
        if self._github.status().state != INSTALLED:
            return {}, False, False
        try:
            return *self._pipeline.activity(), True
        except GitHubError:
            # GitHub に聞けない間も、構成は見せる。
            return {}, False, False

    def _azure(self) -> dict[str, Any]:
        """Azure にある構成（Resource Graph の行と数）。文言を含まないので、どの言語でも使える。"""
        scope = [self._groups["top_id"]]

        def graph(query: str) -> list[dict[str, Any]]:
            return self._arm.graph(query, management_groups=scope)

        with ThreadPoolExecutor(max_workers=3) as pool:
            network, dns, policy = pool.map(graph, (NETWORK_QUERY, DNS_QUERY, POLICY_QUERY))
        return {
            "resources": {row["id"]: row for row in network},
            "zones": {row["scope"]: row["zones"] for row in dns},
            "assignments": {row["scope"]: row["assignments"] for row in policy},
        }


class _Build:
    """1 回の表示のための組み立て。"""

    def __init__(
        self,
        platform: Platform,
        groups: Mapping[str, Any],
        stacks: list[Stack],
        definitions: Mapping[str, Mapping[str, Any]],
        directory: Directory,
        principal: Principal,
        azure: Mapping[str, Any],
        activity: Mapping[tuple[str, str], Activity],
    ) -> None:
        self._platform = platform
        self._groups = groups
        self._root: str = groups["top_id"]
        self._stacks = stacks
        self._names = naming.platform_resources(platform)
        self._definitions = definitions
        self._resources: Mapping[str, Mapping[str, Any]] = azure["resources"]
        self._zones: Mapping[str, int] = azure["zones"]
        self._assignments: Mapping[str, int] = azure["assignments"]
        self._activity = activity
        self._actual_groups = {group["name"]: group for group in directory.groups()}
        self._subscriptions = {item.id: item for item in directory.all()}
        self._visible = {item.id: item for item in directory.visible_to(principal)}
        self._admin = principal.admin
        self.elements: dict[str, Element] = {}

    def views(self) -> list[_View]:
        hierarchy = _View("hierarchy", t("階層", "Hierarchy"))
        network = _View("network", t("ネットワーク", "Network"))
        self._hierarchy(hierarchy)
        self._network(network, hierarchy)
        # スタックの切り口は、ほかの切り口に出した要素を、作るスタックごとに並べ直したもの。
        return [hierarchy, network, self._by_stack()]

    # --- 階層: 管理グループと、サブスクリプション -------------------------------

    def _hierarchy(self, view: _View) -> None:
        root = self._root
        # 最上位の管理グループは、常設部分。基盤を削除しても残る。
        view.add(self._group(root, self._platform.root_display_name, stack=""))
        expected = {group["id"]: group for group in self._groups["groups"].values()}
        for group in sorted(expected.values(), key=lambda group: group["level"]):
            element = self._group(group["id"], group["display_name"], stack="management-groups")
            view.add(element, self._at(_group_id(group["parent_id"])))
        for name, actual in sorted(self._actual_groups.items()):
            if name != root and name not in expected:
                # 設定にない管理グループ。あるままに出す。
                element = self._group(name, actual.get("display_name") or name, stack="")
                view.add(element, self._at(_group_id(actual.get("parent") or root)))

        placed: set[str] = set()
        for group in expected.values():
            for role, subscription_id in group["subscriptions"].items():
                placed.add(subscription_id)
                actual_group = getattr(self._subscriptions.get(subscription_id), "group_id", "")
                element = self._put(
                    _subscription_id(subscription_id),
                    SUBSCRIPTION,
                    PLATFORM_LABELS.get(role, role),
                    t("基盤用", "Platform"),
                    stack="management-groups",
                    exists=actual_group == group["id"],
                    missing=_not_placed(),
                    facts=[
                        (
                            t("種類", "Type"),
                            t("基盤用のサブスクリプション", "Platform subscription"),
                        ),
                        *self._facts(subscription_id),
                    ],
                )
                view.add(element, self._at(_group_id(group["id"])))
        for name, definition in sorted(self._definitions.items()):
            subscription = self._subscription_of(name)
            if subscription is None and not self._admin:
                continue
            if subscription:
                placed.add(subscription.id)
            self._landing_zone(view, name, definition, subscription)
        for subscription in self._visible.values():
            if subscription.id not in placed:
                element = self._put(
                    _subscription_id(subscription.id),
                    SUBSCRIPTION,
                    subscription.display_name,
                    t("設定にない", "Not in the configuration"),
                    exists=True,
                    facts=[
                        (
                            t("種類", "Type"),
                            t(
                                "設定にないサブスクリプション",
                                "Subscription not in the configuration",
                            ),
                        ),
                        *self._facts(subscription.id),
                    ],
                )
                view.add(element, self._at(_group_id(subscription.group_id or root)))

    def _group(self, name: str, display_name: str, *, stack: str) -> Element:
        scope = _group_id(name)
        facts = [("ID", name)]
        if self._assignments.get(scope):
            count = self._assignments[scope]
            facts.append(
                (t("割り当てたポリシー", "Policy assignments"), t(f"{count} 件", str(count)))
            )
        if not stack and name != self._root:
            facts.append(
                (
                    t("設定", "Configuration"),
                    t("設定にない管理グループ", "Management group not in the configuration"),
                )
            )
        exists = name in self._actual_groups
        return self._put(scope, GROUP, display_name, name, stack=stack, exists=exists, facts=facts)

    def _landing_zone(
        self,
        view: _View,
        name: str,
        definition: Mapping[str, Any],
        subscription: Subscription | None,
    ) -> None:
        retired = bool(definition.get("decommissioned"))
        target = "decommissioned" if retired else definition["management_group"]
        group_id = naming.child_management_group_id(self._root, target)
        facts = [
            (t("種類", "Type"), t("払い出したサブスクリプション", "Landing zone subscription")),
            (t("払い出しの名前", "Landing zone"), name),
        ]
        if definition.get("owner"):
            facts.append((t("担当", "Owner"), definition["owner"]))
        if definition.get("budget"):
            facts.append((t("1 か月の予算", "Monthly budget"), f"{definition['budget']:,}"))
        element = self._put(
            _subscription_id(subscription.id) if subscription else f"subscription:{name}",
            SUBSCRIPTION,
            definition["display_name"],
            t("廃止の手続き中", "Being decommissioned")
            if retired
            else t("払い出し", "Landing zone"),
            stack=_LANDING_ZONES,
            item=name,
            exists=subscription is not None and subscription.group_id == group_id,
            missing=(
                _not_placed()
                if subscription
                else t("サブスクリプションが、まだありません。", "No subscription yet.")
            ),
            facts=facts + (self._facts(subscription.id) if subscription else []),
            landing_zone=name if subscription and subscription.can_request else "",
        )
        view.add(element, self._at(_group_id(group_id)))

    def _subscription_of(self, landing_zone: str) -> Subscription | None:
        """この払い出しのサブスクリプション。見ている人に見えるものだけ。"""
        for subscription in self._visible.values():
            if subscription.landing_zone == landing_zone:
                return subscription
        return None

    def _facts(self, subscription_id: str) -> list[tuple[str, str]]:
        """サブスクリプションの情報。見られる人にだけ出す。"""
        visible = self._visible.get(subscription_id)
        if visible is None:
            return []
        return [
            (t("Azure での名前", "Name in Azure"), visible.name),
            (t("サブスクリプション ID", "Subscription ID"), visible.id),
            (t("あなたの権限", "Your access"), _levels().get(visible.level, visible.level)),
        ]

    # --- ネットワーク: ハブとスポーク。主なリソースは、階層にも出す ------------

    def _network(self, view: _View, hierarchy: _View) -> None:
        names = self._names
        subscriptions = self._platform.subscriptions
        connectivity = self._at(_subscription_id(subscriptions["connectivity"]))

        role = t("役割", "Role")
        shared = self._put(
            "shared",
            SHARED,
            t("共有", "Shared"),
            t("ネットワークの管理と、名前の解決", "Network management and name resolution"),
        )
        view.add(shared)
        manager = self._resource(
            names["network_manager_id"],
            NETWORK_MANAGER,
            t("ネットワークの管理", "Network management"),
            "connectivity",
            facts=[
                (
                    role,
                    t(
                        "アドレスのプール、ハブとスポークの接続、組織共通の拒否ルール",
                        "Address pools, hub and spoke connections, organization-wide deny rules",
                    ),
                )
            ],
        )
        zones = self._zones.get(names["dns_resource_group_id"].lower(), 0)
        dns = self._put(
            names["dns_resource_group_id"].lower(),
            DNS,
            t("名前の解決", "Name resolution"),
            t(f"{zones} 個のゾーン", _count(zones, "zone")) if zones else "",
            stack="connectivity",
            exists=zones > 0,
            facts=[
                (
                    role,
                    t(
                        "Private Link でつないだサービスの名前を、VNet の中から引く",
                        "Resolves the names of services connected with Private Link, "
                        "from inside the VNets",
                    ),
                )
            ],
        )
        for element in (manager, dns):
            view.add(element, shared)
            hierarchy.add(element, connectivity)
        if self._platform.toggles.get("ddos_protection") == "network":
            ddos = self._resource(
                names["ddos_protection_plan_id"],
                DDOS,
                t("DDoS 保護", "DDoS protection"),
                "connectivity",
                facts=[
                    (
                        role,
                        t(
                            "ハブと払い出しの VNet にある、パブリック IP を守る",
                            "Protects the public IPs in the hub and landing zone VNets",
                        ),
                    )
                ],
            )
            view.add(ddos, shared)

        hubs: dict[str, Element] = {}
        for name, region in self._platform.regions.items():
            area = self._put(
                f"region:{name}",
                REGION,
                name,
                _region_roles().get(region.role, region.role),
                facts=[(t("アドレスの範囲", "Address range"), region.address_space)],
            )
            view.add(area)
            hub_id = names["network_regions"][name]["hub_virtual_network_id"]
            hubs[name] = self._resource(hub_id, HUB, hub_id.rsplit("/", 1)[-1], "connectivity")
            view.add(hubs[name], area)
            hierarchy.add(hubs[name], connectivity)
            for part in self._hub_parts(name):
                view.add(part, hubs[name])

        for name, definition in sorted(self._definitions.items()):
            subscription = self._subscription_of(name)
            if subscription is None:
                # 見られない払い出しと、サブスクリプションがまだない払い出し（VNet の ID が未定）。
                continue
            networks = naming.landing_zone(self._platform, name, definition, subscription.id)
            for region, network in networks["networks"].items():
                spoke = self._resource(
                    network["virtual_network_id"],
                    SPOKE,
                    definition["display_name"],
                    _LANDING_ZONES,
                    item=name,
                    landing_zone=name if subscription.can_request else "",
                )
                hierarchy.add(spoke, self._at(_subscription_id(subscription.id)))
                if definition["management_group"] != naming.HUB_CONNECTED_GROUP:
                    view.add(spoke, self._at(f"region:{region}"))
                    continue
                hub = hubs[region]
                connected = hub.id in _peers(self._resources.get(spoke.id))
                view.add(spoke, hub, CONNECTED if connected else PENDING)

        workspace = self._resource(
            names["log_analytics_workspace_id"],
            WORKSPACE,
            t("運用ログの保存先", "Operations log workspace"),
            "management",
            facts=[
                (
                    role,
                    t(
                        "アクティビティログと、基盤のリソースのログを集める",
                        "Collects the activity log and the logs of platform resources",
                    ),
                )
            ],
        )
        hierarchy.add(workspace, self._at(_subscription_id(subscriptions["management"])))

    def _hub_parts(self, region: str) -> list[Element]:
        """ハブに置く部品のうち、切り替え項目で有効なもの（production だけの部品）。"""
        toggles = self._platform.toggles
        root = self._platform.root_id
        short = self._platform.regions[region].short_name
        found = self._names["network_regions"][region]
        group = f"{found['resource_group_id']}/providers/Microsoft.Network"
        parts = [
            (
                "firewall",
                found["firewall_id"],
                FIREWALL,
                t("ファイアウォール", "Firewall"),
                t(
                    "スポーク同士、オンプレミス、インターネットとの通信を検査する",
                    "Inspects traffic between spokes, to on-premises and to the internet",
                ),
            ),
            (
                "vpn_gateway",
                f"{group}/virtualNetworkGateways/vgw-{root}-vpn-{short}",
                GATEWAY,
                t("VPN ゲートウェイ", "VPN gateway"),
                _on_premises(),
            ),
            (
                "expressroute_gateway",
                f"{group}/virtualNetworkGateways/vgw-{root}-er-{short}",
                GATEWAY,
                t("ExpressRoute ゲートウェイ", "ExpressRoute gateway"),
                _on_premises(),
            ),
            (
                "bastion",
                f"{group}/bastionHosts/bas-{root}-{short}",
                BASTION,
                "Bastion",
                t(
                    "仮想マシンに、パブリック IP なしで、ブラウザーから入る",
                    "Signs in to virtual machines from a browser, without public IPs",
                ),
            ),
            (
                "dns_private_resolver",
                f"{group}/dnsResolvers/dnspr-{root}-{short}",
                RESOLVER,
                "DNS Private Resolver",
                t(
                    "オンプレミスとの名前の解決（受け口と、転送のルール）",
                    "Name resolution with on-premises (inbound endpoint and forwarding rules)",
                ),
            ),
        ]
        role = t("役割", "Role")
        return [
            self._resource(resource_id, kind, name, "connectivity", facts=[(role, purpose)])
            for toggle, resource_id, kind, name, purpose in parts
            if toggles.get(toggle)
        ]

    def _resource(
        self,
        resource_id: str,
        kind: str,
        name: str,
        stack: str,
        *,
        item: str = "",
        landing_zone: str = "",
        facts: Iterable[tuple[str, str]] = (),
    ) -> Element:
        """Azure のリソース 1 つ。VNet には、アドレスの範囲と、つながっている相手を付ける。"""
        azure_name = resource_id.rsplit("/", 1)[-1]
        found = self._resources.get(resource_id.lower())
        facts = [*facts, (t("Azure での名前", "Name in Azure"), azure_name)]
        # ハブは、Azure での名前が、そのまま名前。
        detail = "" if name == azure_name else azure_name
        if found:
            facts.append((t("リージョン", "Region"), found["location"]))
        if found and found.get("sku"):
            facts.append(("SKU", found["sku"]))
        if found and kind == FIREWALL and found.get("address"):
            detail = found["address"]
            facts.append((t("プライベート IP", "Private IP"), found["address"]))
        if found and kind in (HUB, SPOKE):
            separator, none = t("、", ", "), t("なし", "None")
            prefixes = separator.join(found.get("prefixes") or [])
            detail = prefixes or detail
            peers = sorted(peer.rsplit("/", 1)[-1] for peer in _peers(found))
            subnets = found.get("subnets") or 0
            facts += [
                (t("アドレスの範囲", "Address range"), prefixes or none),
                (t("サブネット", "Subnets"), t(f"{subnets} 個", str(subnets))),
                (t("つながっている VNet", "Connected VNets"), separator.join(peers) or none),
            ]
        return self._put(
            resource_id.lower(),
            kind,
            name,
            detail,
            stack=stack,
            item=item,
            exists=found is not None,
            azure=_UNFINISHED.get((found or {}).get("state") or "", ""),
            facts=facts,
            landing_zone=landing_zone,
        )

    # --- スタック: 作るスタックごとに、並べ直す --------------------------------

    def _by_stack(self) -> _View:
        view = _View("stacks", t("スタック", "Stacks"))
        assignments = sum(n for scope, n in self._assignments.items() if scope.startswith(_GROUPS))
        self._put(
            "policy",
            POLICY,
            t("ポリシーの割り当て", "Policy assignments"),
            t(f"{assignments} 件", str(assignments)) if assignments else "",
            stack="policy",
            exists=assignments > 0,
            facts=[
                (
                    t("範囲", "Scope"),
                    t("管理グループに割り当てたもの", "Assigned to management groups"),
                )
            ],
        )
        made: dict[str, dict[str, list[Element]]] = {}
        for element in self.elements.values():
            if element.stack:
                made.setdefault(element.stack, {}).setdefault(element.item, []).append(element)
        for order, stack in enumerate(self._stacks, start=1):
            by_item = made.get(stack.name, {})
            everything = [element for elements in by_item.values() for element in elements]
            # 払い出しのスタックは、払い出しごとに動く。いちばん重いものを、スタックの状態にする。
            found = [found for (name, _), found in self._activity.items() if name == stack.name]
            worst = min(found, key=lambda found: _ORDER.index(found.state), default=None)
            node = self._put(
                f"stack:{stack.name}",
                STACK,
                stack.name,
                t(f"{order} 番目", _ordinal(order)),
                stack=stack.name,
                # 作るものをポータルから読めないスタック（検証用の階層、常設部分）は、
                # パイプラインで何か起きているときだけ、状態を出す。
                exists=(
                    any(element.state != MISSING for element in everything)
                    if everything
                    else (True if worst else None)
                ),
                activity=worst,
                facts=[(t("デプロイに使う ID", "Identity used to deploy"), stack.identity)],
            )
            view.add(node)
            for item, elements in sorted(by_item.items()):
                parent = node
                if item:
                    parent = self._put(
                        f"landing-zone:{item}",
                        LANDING_ZONE,
                        self._definitions.get(item, {}).get("display_name", item),
                        item,
                        stack=stack.name,
                        item=item,
                        exists=any(element.state != MISSING for element in elements),
                    )
                    view.add(parent, node)
                for element in elements:
                    view.add(element, parent)
        return view

    # --- 要素と、その状態 -------------------------------------------------------

    def _at(self, element_id: str) -> Element | None:
        return self.elements.get(element_id)

    def _put(
        self,
        element_id: str,
        kind: str,
        name: str,
        detail: str = "",
        *,
        stack: str = "",
        item: str = "",
        exists: bool | None = None,
        azure: str = "",
        missing: str = "",
        activity: Activity | None = None,
        facts: Iterable[tuple[str, str]] = (),
        landing_zone: str = "",
    ) -> Element:
        """要素を 1 つ足す。`exists` は、Azure にあるか。まとめるだけの要素には、渡さない。

        `azure` は、Azure で作り終わっていないときの状態。`missing` は、Azure にないときの理由。
        省くと、設定にあって Azure にない、とする。
        """
        state, reason, since, url = "", "", "", ""
        if exists is not None:
            state, reason = (OK, "") if exists else (MISSING, missing or _reasons()[MISSING])
            if azure:
                state, reason = azure, _unfinished_reasons()[azure]
            found = activity or self._activity.get((stack, item))
            # 削除中と差分ありは、Azure にあるものの話。もうないものは、未デプロイのまま。
            if found and (exists or found.state in (DEPLOYING, FAILED)):
                state, reason = found.state, _reasons()[found.state]
                since, url = found.run.started, found.run.url
        element = Element(
            element_id,
            kind,
            name,
            detail,
            stack=stack,
            item=item,
            state=state,
            reason=reason,
            since=since,
            url=url,
            facts=tuple(facts),
            landing_zone=landing_zone,
        )
        self.elements[element_id] = element
        return element


_GROUPS = naming.management_group_resource_id("").lower()


def _group_id(name: str) -> str:
    return naming.management_group_resource_id(name).lower()


def _subscription_id(subscription_id: str) -> str:
    return f"/subscriptions/{subscription_id}".lower()


def _peers(network: Mapping[str, Any] | None) -> set[str]:
    """この VNet と、つながっている VNet の ID。"""
    return {
        peering["properties"]["remoteVirtualNetwork"]["id"].lower()
        for peering in (network or {}).get("peerings") or []
        if peering["properties"].get("peeringState") == "Connected"
    }
