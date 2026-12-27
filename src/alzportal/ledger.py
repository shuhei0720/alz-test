"""台帳: サブスクリプション（FR-PRT-30）、Private DNS ゾーン（FR-PRT-31）、適用除外（FR-PRT-32）、
権限（FR-PRT-33。中身は alzportal.access）、ファイアウォールのルール（FR-PRT-34）。

Azure にあるサブスクリプション（Resource Graph）に、払い出しの定義（`main` の
config/landing-zones/）、IPAM の割り当て、承認された申請を重ねて、1 行にまとめる。
ポータルは、台帳を別に持たない。Azure と定義が正で、台帳はそれを並べて見せるだけ。

- 見せるのは、その人が見られるサブスクリプションだけ（ホームと同じ）。基盤管理者には、すべてと、
  定義はあるが Azure にまだないもの（作成待ち）も見せる。
- 費用は、画面が、ホームと同じ要約（/api/insights）を重ねる。ここでは読まない。
- 置き場所は、定義の払い出し先（廃止なら廃止用）から決まる管理グループと、Azure での管理グループを
  比べる。違えば、印を付ける（払い出しのパイプラインがまだ動いていない、手で動かした、など）。

Private DNS ゾーンは、Azure にあるもの（Resource Graph）に、払い出しの定義の private_dns_zones を
重ねる。区分は 3 つ（docs/design/DES-005-network.md の 6 章）。

- 基盤の共有（Private Link 用）。だれでも見られる
- カスタム（申請で作るもの。接続用サブスクリプションの専用のリソースグループにある）
- サービスが作ったもの（スポークのサブスクリプションにある。ハブへのリンクは、ポリシーが作る）

カスタムとサービスが作ったものは、その払い出しを見られる人にだけ見せる。基盤管理者には、
どれにも当てはまらないもの（基盤用のサブスクリプションにあるものなど）も見せる。

適用除外は、払い出しの定義の exemptions（`main`）と、基盤全体の MCSB の適用除外（管理グループに
置いたもの。alzportal.posture）を並べる。払い出しのものは、Azure にあるか（Resource Graph）と、
期限から、状態を決める。基盤全体のものは、だれでも見られる（どの払い出しにも掛かる）。

ファイアウォールのルールは、基盤の共通ルール（config/settings.yaml の firewall_rules）と、
払い出しの定義の firewall_rules を並べる。共通ルールは、だれでも見られる（どのスポークにも効く）。
払い出しのルールは、その払い出しを見られる人にだけ見せる。ファイアウォールのポリシーに、ルールの
まとまりが入ったか（Resource Graph）から、状態を決める。ファイアウォールのない構成（free）では、
どれも「効いていない」。
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from alzkit import exemptions, firewall, naming, services
from alzkit.arm import ArmError
from alzkit.config import Platform
from alzportal.auth import Principal
from alzportal.directory import Directory, Subscription

# 状態。上にあるものほど強い（1 つの行に、1 つだけ付ける）。
PENDING = "pending"
"""定義はあるが、Azure にまだない。"""
REMOVING = "removing"
"""取り消し（`removed: true`）を書いた。払い出しで作ったものを消している。"""
DECOMMISSIONED = "decommissioned"
DISABLED = "disabled"
"""Azure で、有効でない（無効、期限切れなど）。"""
ACTIVE = "active"

# Private DNS ゾーンの区分。
SHARED = "shared"
CUSTOM = "custom"
SERVICE = "service"
OTHER = "other"
_ORDER = (CUSTOM, SERVICE, SHARED, OTHER)

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
ZONES_QUERY = """// alzportal:private-dns-zones
resources
| where type =~ 'microsoft.network/privatednszones'
| project id = tolower(id), name = tolower(name), subscription_id = tolower(subscriptionId),
          landing_zone = tostring(tags.landing_zone),
          record_sets = toint(properties.numberOfRecordSets)"""

LINKS_QUERY = """// alzportal:private-dns-links
resources
| where type =~ 'microsoft.network/privatednszones/virtualnetworklinks'
| extend found = tolower(id)
| project zone = substring(found, 0, indexof(found, '/virtualnetworklinks/')), name,
          network = tolower(tostring(properties.virtualNetwork.id))"""

# 払い出しのサブスクリプション（とその下）にある、適用除外。
EXEMPTIONS_QUERY = """// alzportal:landing-zone-exemptions
policyresources
| where type == 'microsoft.authorization/policyexemptions'
| where tolower(id) startswith '/subscriptions/'
| project name = tolower(name), subscription_id = tolower(subscriptionId)"""

# ファイアウォールのポリシーと、その中のルールのまとまり。
FIREWALL_POLICIES_QUERY = """// alzportal:firewall-policies
resources
| where type =~ 'microsoft.network/firewallpolicies'
| project id = tolower(id), groups = properties.ruleCollectionGroups"""

# ファイアウォールのルールの状態。
INACTIVE = "inactive"
"""ファイアウォールのない構成（free）。定義には残り、ファイアウォールを置くと効く。"""

# 適用除外の状態。
EXPIRING = "expiring"
"""期限まで、exemptions.WARN_DAYS 日以内。"""
EXPIRED = "expired"
"""期限を過ぎた。次の払い出しのパイプラインで消える（定義には残っている）。"""
STOPPED = "stopped"
"""廃止した払い出し。作らない（廃止用の管理グループには、元の割り当てが掛からない）。"""

Graph = Callable[[str], list[dict[str, Any]]]
"""Resource Graph の問い合わせの結果を返す関数（alzportal.directory の graph）。"""
Allocations = Callable[[], list[dict[str, Any]]]
"""IPAM の、VNet への割り当て（alzportal.addresses の allocations）を返す関数。"""
History = Callable[[Principal], Mapping[str, list[dict[str, Any]]]]
"""払い出しごとの、承認された申請を返す関数（alzportal.requests の approved）。"""
PlatformExemptions = Callable[[], list[dict[str, Any]]]
"""基盤全体の適用除外（alzportal.posture の platform_exemptions）を返す関数。"""
AccessLedger = Callable[[Principal], dict[str, Any]]
"""権限の台帳（alzportal.access の Access.ledger）を返す関数。"""
Titles = Callable[[set[str]], dict[str, str]]
"""ポリシーの定義の名前（GUID）から表示名（alzportal.posture の policy_titles）を返す関数。"""


class Ledger:
    def __init__(
        self,
        platform: Platform,
        directory: Directory,
        allocations: Allocations,
        history: History,
        graph: Graph,
        platform_exemptions: PlatformExemptions = list,
        titles: Titles = lambda guids: {guid: guid for guid in guids},
        today: Callable[[], datetime.date] = exemptions.today,
        access: AccessLedger | None = None,
    ) -> None:
        self._platform = platform
        self._directory = directory
        self._allocations = allocations
        self._history = history
        self._graph = graph
        self._platform_exemptions = platform_exemptions
        self._titles = titles
        self._today = today
        self._access = access

    def subscriptions(self, principal: Principal) -> list[dict[str, Any]]:
        """台帳の行。見られるサブスクリプションと、基盤管理者には作成待ちの定義。表示名の順。"""
        definitions = self._directory.definitions()
        networks = self._networks()
        history = self._history(principal)
        # 基盤がない間は、どれも最上位の管理グループの直下にある。置き場所の違いは知らせない。
        deployed = self._directory.deployed()
        rows = [
            self._row(item, definitions.get(item.landing_zone), networks, history, deployed)
            for item in self._directory.visible_to(principal)
        ]
        if principal.admin:
            found = {row["landing_zone"] for row in rows}
            for name, definition in definitions.items():
                if name not in found:
                    rows.append(self._waiting(name, definition, history))
        rows.sort(key=lambda row: (row["display_name"], row["landing_zone"], row["id"]))
        return rows

    def _row(
        self,
        item: Subscription,
        definition: Mapping[str, Any] | None,
        networks: Mapping[str, list[dict[str, Any]]],
        history: Mapping[str, list[dict[str, Any]]],
        deployed: bool,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "id": item.id,
            "name": item.name,
            "display_name": item.display_name,
            "kind": item.kind,
            "landing_zone": item.landing_zone,
            "management_group": item.management_group,
            "level": item.level,
            "can_request": item.can_request,
            "status": ACTIVE if item.state in ("", "Enabled") else DISABLED,
            "azure_state": item.state,
            "misplaced": False,
            **_described(definition),
            "vnets": networks.get(item.id, []),
            "requests": history.get(item.landing_zone, []) if item.landing_zone else [],
        }
        if definition is not None:
            expected = naming.landing_zone(self._platform, item.landing_zone, definition, item.id)
            wanted = expected["management_group_id"].lower()
            row["misplaced"] = deployed and item.group_id.lower() != wanted
            if definition.get("removed"):
                row["status"] = REMOVING
            elif definition.get("decommissioned"):
                row["status"] = DECOMMISSIONED
        return row

    def _waiting(
        self,
        name: str,
        definition: Mapping[str, Any],
        history: Mapping[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        """定義はあるが、Azure にまだないもの。新しく作るものは、作られるまで ID がない。"""
        return {
            "id": definition.get("subscription_id", ""),
            "name": "",
            "display_name": definition["display_name"],
            "kind": "landing-zone",
            "landing_zone": name,
            "management_group": "",
            "level": "admin",
            "can_request": False,
            "status": PENDING,
            "azure_state": "",
            "misplaced": False,
            **_described(definition),
            "vnets": [],
            "requests": history.get(name, []),
        }

    def dns(self, principal: Principal) -> dict[str, Any]:
        """Private DNS ゾーンの台帳。見られるゾーンと、カスタムのゾーンの名前の決まり。

        行は、区分（カスタム、サービスが作ったもの、共有、その他）、名前の順。
        """
        resources = naming.platform_resources(self._platform)
        shared_group = resources["dns_resource_group_id"].lower() + "/"
        custom_group = resources["custom_dns_resource_group_id"].lower() + "/"
        hubs = {
            region: found["hub_virtual_network_id"].lower()
            for region, found in resources["network_regions"].items()
        }
        definitions = self._directory.definitions()
        visible = self._directory.visible_to(principal)
        landing_zones = {item.id.lower(): item.landing_zone for item in self._directory.all()}
        mine = {item.landing_zone: item for item in visible if item.landing_zone}
        seen = {item.id.lower() for item in visible}
        links: dict[str, list[dict[str, str]]] = {}
        for link in self._graph(LINKS_QUERY):
            links.setdefault(link["zone"], []).append(link)

        rows = []
        made: set[tuple[str, str]] = set()
        for zone in self._graph(ZONES_QUERY):
            if zone["id"].startswith(shared_group):
                category, owner = SHARED, ""
            elif zone["id"].startswith(custom_group):
                category, owner = CUSTOM, zone.get("landing_zone") or ""
                made.add((owner, zone["name"]))
            elif landing_zones.get(zone["subscription_id"]):
                category, owner = SERVICE, landing_zones[zone["subscription_id"]]
            else:
                category, owner = OTHER, ""
            if not principal.admin and (
                category == OTHER
                or (category == CUSTOM and owner not in mine)
                or (category == SERVICE and zone["subscription_id"] not in seen)
            ):
                continue
            definition = definitions.get(owner) or {}
            status = ACTIVE
            if category == CUSTOM and (
                definition.get("removed") or zone["name"] not in _zones(definition)
            ):
                # 定義から外した（または取り消した）。次の apply で消える。
                status = REMOVING
            rows.append(
                {
                    **self._zone(category, owner, definition, mine),
                    "id": zone["id"],
                    "name": zone["name"],
                    "subscription_id": zone["subscription_id"],
                    "status": status,
                    # レコードの数は、ゾーンに必ずある SOA を数えない。
                    "records": max((zone.get("record_sets") or 1) - 1, 0),
                    **_linked(links.get(zone["id"], []), hubs, category, seen, principal.admin),
                }
            )
        # 定義にあるのに、Azure にまだないカスタムのゾーン（作成待ち）。
        for owner, definition in definitions.items():
            if definition.get("removed") or not (principal.admin or owner in mine):
                continue
            for name in _zones(definition):
                if (owner, name) in made:
                    continue
                rows.append(
                    {
                        **self._zone(CUSTOM, owner, definition, mine),
                        "id": "",
                        "name": name,
                        "subscription_id": self._platform.subscriptions["connectivity"],
                        "status": PENDING,
                        "records": None,
                        **_linked([], hubs, CUSTOM, seen, principal.admin),
                    }
                )
        rows.sort(key=lambda row: (_ORDER.index(row["category"]), row["name"], row["id"]))
        return {
            "zones": rows,
            "suffixes": list(self._platform.custom_dns_suffixes),
            "regions": list(hubs),
        }

    def access(self, principal: Principal) -> dict[str, Any]:
        """権限の台帳（FR-PRT-33。alzportal.access）。"""
        if self._access is None:
            return {"assignments": [], "available": False, "named": False}
        return self._access(principal)

    def exemptions(self, principal: Principal) -> dict[str, Any]:
        """適用除外の台帳。見られる払い出しのものと、基盤全体のもの。

        払い出しのものが先（表示名、名前の順）。基盤全体のものは、基盤管理者の申請、基盤の設計、
        ALZ と重なるものの順。
        """
        definitions = self._directory.definitions()
        mine = {
            item.landing_zone: item
            for item in self._directory.visible_to(principal)
            if item.landing_zone
        }
        subscriptions = {
            item.landing_zone: item.id.lower()
            for item in self._directory.all()
            if item.landing_zone
        }
        try:
            made: set[tuple[str, str]] | None = {
                (row["subscription_id"], row["name"]) for row in self._graph(EXEMPTIONS_QUERY)
            }
        except ArmError:
            # 読めないときは、作成待ちを付けない（ほかは、定義から決まる）。
            made = None
        guids = {
            guid.lower()
            for definition in definitions.values()
            for item in definition.get("exemptions", [])
            for guid in item.get("mcsb", [])
        }
        titles = self._titles(guids) if guids else {}
        today = self._today()

        rows = []
        for owner, definition in sorted(
            definitions.items(), key=lambda pair: (pair[1].get("display_name", ""), pair[0])
        ):
            if definition.get("removed") or not (principal.admin or owner in mine):
                continue
            found = mine.get(owner)
            subscription = subscriptions.get(owner, "")
            # 基盤が作るサービスのためのもの。申請では変えられない。
            added = services.exemptions(owner, definition)
            requested = sorted(definition.get("exemptions", []), key=lambda item: item["name"])
            for item in [*requested, *added]:
                last = exemptions.expires(item)
                days = (last - today).days if last else None
                if definition.get("decommissioned"):
                    status = STOPPED
                elif days is not None and days < 0:
                    status = EXPIRED
                elif made is not None and not any(
                    (subscription, name.lower()) in made for name in exemptions.names(item)
                ):
                    status = PENDING
                elif days is not None and days <= exemptions.WARN_DAYS:
                    status = EXPIRING
                else:
                    status = ACTIVE
                rows.append(
                    {
                        "kind": "landing_zone",
                        "name": item["name"],
                        "landing_zone": owner,
                        "display_name": definition.get("display_name", owner),
                        "subscription_id": subscription,
                        "resource_group": item.get("resource_group", ""),
                        "resource": item.get("resource", ""),
                        "assignment": item.get("assignment", ""),
                        "policies": [
                            {"id": guid, "title": titles.get(guid.lower(), guid)}
                            for guid in item.get("mcsb", [])
                        ]
                        or [{"id": name, "title": name} for name in item.get("policies", [])],
                        "mcsb": "mcsb" in item,
                        "category": item["category"],
                        "reason": item["reason"],
                        "expires": item.get("expires", ""),
                        "days_left": days,
                        "status": status,
                        "origin": "design" if item in added else "request",
                        # 変える申請は、その払い出しの、申請できる人だけ。
                        "can_request": bool(
                            item not in added
                            and found is not None
                            and found.can_request
                            and not definition.get("decommissioned")
                        ),
                    }
                )
        try:
            platform = self._platform_exemptions()
        except ArmError:
            platform = []
        for item in platform:
            if item["scope"] == "canary" or item["scope"].startswith("canary-"):
                # 検証用の階層のもの。本番の階層と同じ内容なので、出さない。
                continue
            rows.append(
                {
                    "kind": "platform",
                    "name": item["name"],
                    "landing_zone": "",
                    "display_name": "",
                    "subscription_id": "",
                    "scope": item["scope"],
                    "resource_group": "",
                    "resource": "",
                    "assignment": "",
                    "policies": item["policies"],
                    "mcsb": True,
                    "category": item["category"],
                    "reason": item["reason"],
                    "expires": "",
                    "days_left": None,
                    "status": ACTIVE,
                    "origin": item["origin"],
                    "can_request": False,
                }
            )
        return {"exemptions": rows, "warn_days": exemptions.WARN_DAYS}

    def firewall(self, principal: Principal) -> dict[str, Any]:
        """ファイアウォールのルールの台帳。共通ルールと、見られる払い出しのルール。

        行は、共通ルール（名前の順）、払い出しのルール（表示名、名前の順）。ルールを申請できる払い出し
        （corp で VNet のあるもの）も返す。画面が、申請への入口に使う。
        """
        resources = naming.platform_resources(self._platform)
        regions = resources["network_regions"]
        enabled = bool(self._platform.toggles.get("firewall"))
        root = self._platform.root_id
        made: set[str] | None = set()
        if enabled:
            try:
                made = {
                    group["id"].lower()
                    for policy in self._graph(FIREWALL_POLICIES_QUERY)
                    for group in policy.get("groups") or []
                }
            except ArmError:
                # 読めないときは、作成待ちを付けない（ほかは、定義から決まる）。
                made = None
        definitions = self._directory.definitions()
        mine = {
            item.landing_zone: item
            for item in self._directory.visible_to(principal)
            if item.landing_zone
        }
        subscriptions = {
            item.landing_zone: item.id.lower()
            for item in self._directory.all()
            if item.landing_zone
        }
        networks = self._networks()

        def status(group: str, places: Iterable[str]) -> str:
            if not enabled:
                return INACTIVE
            if made is None:
                return ACTIVE
            wanted = [
                f"{regions[region]['firewall_policy_id']}/ruleCollectionGroups/{group}".lower()
                for region in places
                if region in regions
            ]
            return ACTIVE if wanted and all(item in made for item in wanted) else PENDING

        rows = []
        everywhere = sorted(regions)
        common = status(f"rcg-{root}-common", everywhere)
        for rule in sorted(self._platform.firewall_rules, key=lambda rule: rule["name"]):
            rows.append(
                {
                    **_rule(rule),
                    "scope": "common",
                    "landing_zone": "",
                    "display_name": "",
                    "regions": everywhere,
                    # 送信元を書いていない共通ルールは、そのリージョンのすべてのスポークから。
                    "networks": [
                        regions[region]["ipam_pools"]["landingzones"]["address_prefix"]
                        for region in everywhere
                    ],
                    "status": common,
                    "can_request": principal.admin,
                }
            )

        landing_zones = []
        for owner, definition in sorted(
            definitions.items(), key=lambda pair: (pair[1].get("display_name", ""), pair[0])
        ):
            if not (principal.admin or owner in mine):
                continue
            places = sorted(definition.get("networks", {}))
            if definition.get("management_group") != "corp" or not places:
                # ルールを書けるのは、corp で VNet のある払い出しだけ（alzkit validate）。
                continue
            found = mine.get(owner)
            can_request = bool(
                found is not None
                and found.can_request
                and not definition.get("removed")
                and not definition.get("decommissioned")
            )
            rules = definition.get("firewall_rules", [])
            landing_zones.append(
                {
                    "landing_zone": owner,
                    "display_name": definition.get("display_name", owner),
                    "rules": len(rules),
                    "can_request": can_request,
                }
            )
            prefixes = [
                prefix
                for network in networks.get(subscriptions.get(owner, ""), [])
                for prefix in network["prefixes"]
            ]
            state = REMOVING if definition.get("removed") else status(f"rcg-lz-{owner}", places)
            # AI ワークロード用の VNet には、基盤がルールを足す（申請では変えない）。
            added = [
                (rule, [region], False)
                for region in places
                for rule in naming.landing_zone_firewall_rules(definition, region)
            ]
            for rule, where, requestable in [
                *((rule, places, can_request) for rule in sorted(rules, key=lambda r: r["name"])),
                *added,
            ]:
                rows.append(
                    {
                        **_rule(rule),
                        "scope": "landing_zone",
                        "landing_zone": owner,
                        "display_name": definition.get("display_name", owner),
                        "regions": where,
                        # 払い出しの VNet の範囲（IP グループの中身）。
                        # outbound の送信元、inbound の宛先。
                        "networks": prefixes,
                        "status": state,
                        "can_request": requestable,
                    }
                )
        used = firewall.rule_collection_groups(definitions)
        return {
            "firewall": enabled,
            "rules": rows,
            "landing_zones": landing_zones,
            "limit": firewall.RULE_COLLECTION_GROUP_LIMIT - 1,
            "used": {region: len(used.get(region, [])) for region in everywhere}
            if principal.admin
            else {},
        }

    @staticmethod
    def _zone(
        category: str,
        owner: str,
        definition: Mapping[str, Any],
        mine: Mapping[str, Subscription],
    ) -> dict[str, Any]:
        """ゾーンの持ち主（払い出し）。持ち主のないもの（共有、その他）は、空。"""
        found = mine.get(owner)
        return {
            "category": category,
            "landing_zone": owner,
            "display_name": definition.get("display_name", "") if owner else "",
            # ゾーンを足す申請は、カスタムのゾーンを作れる払い出しの、申請できる人だけ。
            "can_request": bool(
                owner
                and found is not None
                and found.can_request
                and definition.get("management_group") in ("corp", "online")
                and not definition.get("removed")
                and not definition.get("decommissioned")
            ),
        }

    def _networks(self) -> dict[str, list[dict[str, Any]]]:
        """サブスクリプションごとの、IPAM が割り当てた VNet。IPAM を読めなければ、空。"""
        try:
            allocations = self._allocations()
        except ArmError:
            return {}
        found: dict[str, list[dict[str, Any]]] = {}
        for item in allocations:
            found.setdefault(item["subscription_id"].lower(), []).append(
                {"name": item["name"], "prefixes": item["prefixes"]}
            )
        return found


def _described(definition: Mapping[str, Any] | None) -> dict[str, Any]:
    """定義の要点。定義のないもの（基盤用など）は、空。理由の文は出さない（申請に残っている）。"""
    found = definition or {}
    return {
        "placement": found.get("management_group", ""),
        "owner": found.get("owner", ""),
        "workload": found.get("workload", ""),
        "budget": found.get("budget"),
        "access": [
            {
                key: value
                for key, value in item.items()
                if key in ("team", "application", "principal_id", "role")
            }
            for item in found.get("access", [])
        ],
        "networks": [
            {"region": region, "size": network["size"], "subnets": len(network.get("subnets", []))}
            for region, network in sorted(found.get("networks", {}).items())
        ],
        # None は、全体の既定のまま（書いていない）。
        "defender_plans": found.get("defender_plans"),
        "exemptions": [
            {"name": item["name"], "expires": str(item.get("expires") or "")}
            for item in found.get("exemptions", [])
        ],
        "purchases": [
            {key: item[key] for key in ("name", "resource_type", "sku", "quantity", "term")}
            for item in found.get("purchases", [])
        ],
        "private_dns_zones": list(found.get("private_dns_zones", [])),
        "firewall_rules": [item["name"] for item in found.get("firewall_rules", [])],
    }


def _rule(rule: Mapping[str, Any]) -> dict[str, Any]:
    """ルールの中身。書いていない項目は、空にそろえる（既定の値は、画面が書く）。"""
    return {
        "name": rule["name"],
        "description": rule["description"],
        "type": rule["type"],
        "direction": rule.get("direction", "outbound"),
        **{
            key: list(rule.get(key, []))
            for key in ("sources", "fqdns", "fqdn_tags", "addresses", "protocols", "ports")
        },
    }


def _zones(definition: Mapping[str, Any]) -> list[str]:
    """定義のカスタムの Private DNS ゾーン。名前は、小文字にそろえる。"""
    return [str(name).lower() for name in definition.get("private_dns_zones", [])]


def _linked(
    links: Iterable[Mapping[str, str]],
    hubs: Mapping[str, str],
    category: str,
    seen: set[str],
    admin: bool,
) -> dict[str, Any]:
    """ゾーンのリンク。ハブへのリンクと、見られるサブスクリプションの VNet へのリンク。

    ほかの払い出しの VNet の名前は、利用者には見せない（数だけ）。ハブへのリンクを確かめるのは、
    カスタムと、サービスが作ったものだけ（共有のゾーンは、ハブではなくスポークにリンクする）。
    """
    regions = {network: region for region, network in hubs.items()}
    shown, others = [], 0
    for link in links:
        network = link["network"]
        subscription = network.split("/")[2] if network.startswith("/subscriptions/") else ""
        if admin or network in regions or subscription in seen:
            shown.append(
                {
                    "name": link["name"],
                    "network": network.rsplit("/", 1)[-1],
                    "hub": regions.get(network, ""),
                }
            )
        else:
            others += 1
    shown.sort(key=lambda item: (item["hub"] == "", item["network"], item["name"]))
    linked = {item["hub"] for item in shown if item["hub"]}
    return {
        "links": shown,
        "other_links": others,
        "missing_hubs": [region for region in hubs if region not in linked]
        if category in (CUSTOM, SERVICE)
        else [],
    }
