"""見本のデータ。Azure にも GitHub にもつながずに、ポータルを動かす。

画面を通したテスト（tests/e2e）と、手元での確認に使う。`python -m alzportal --demo` で起動する。
本物と同じコードを通すため、差し替えるのは通信だけにする。
Azure への問い合わせに、ここのデータで答える。
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Concatenate

import httpx
import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa, utils
from fastapi import Request

from alzkit import config, exemptions, firewall, naming, roles, services
from alzkit.config import Hierarchy, Platform, Stack
from alzkit.paths import RepoPaths
from alzportal import demo_access
from alzportal.auth import Principal, encode_principal
from alzportal.demo_addresses import Pools, reservations
from alzportal.demo_agents import DemoFoundry
from alzportal.demo_insights import CUSTOM_RBAC, PREVIOUS_NOTICE, Insights, score_history
from alzportal.demo_purchases import DemoPrices
from alzportal.demo_teams import TEAMS, DemoGraph
from alzportal.forms import PLATFORM_FILE
from alzportal.i18n import Language, pick, t
from alzportal.notices import Notices
from alzportal.pipeline import DRIFT_STEP
from alzportal.vault import jwk

PERSONA_COOKIE = "demo_user"
STATES = ("deployed", "none", "setup")
"""見本の基盤の状態。画面の帯で切り替える。"""
# 見本の GitHub の画面の代わり。ポータル自身が答える。
GITHUB_WEB = "/api/demo/github"
# 見本のパイプラインの、ジョブ 1 つの長さ（秒）。画面を通したテストは、短くして起動する。
PACE = float(os.environ.get("ALZPORTAL_DEMO_PACE", "1.5"))


def state_labels() -> dict[str, str]:
    """画面の帯に出す、基盤の状態の名前。"""
    return pick(
        {
            "ja": {"deployed": "基盤がある", "none": "基盤がない", "setup": "初期設定がまだ"},
            "en": {
                "deployed": "Platform deployed",
                "none": "No platform",
                "setup": "Initial setup not done",
            },
        }
    )


@dataclass(frozen=True)
class Persona:
    key: str
    principal: Principal

    @property
    def label(self) -> str:
        """画面の帯に出す、役の名前。"""
        return _persona_labels()[self.key]


def _persona_labels() -> dict[str, str]:
    """見本の人の鍵から、画面の帯に出す役の名前。"""
    return pick(
        {
            "ja": {
                "sato": "利用者（営業ポータルの責任者）",
                "suzuki": "利用者（採用サイトの開発者）",
                "tanaka": "基盤管理者",
                "yamada": "サブスクリプションを持たない人",
            },
            "en": {
                "sato": "User (owner of the sales portal)",
                "suzuki": "User (developer of the recruiting site)",
                "tanaka": "Platform administrator",
                "yamada": "Person without a subscription",
            },
        }
    )


def _personas() -> list[Persona]:
    """見本の人。名前とメールアドレスは、見本のデータ（訳さない）。"""
    return [
        Persona(
            "sato",
            Principal(
                "11111111-1111-4111-8111-111111111111", "佐藤 花子", "sato@example.com", False
            ),
        ),
        Persona(
            "suzuki",
            Principal(
                "22222222-2222-4222-8222-222222222222", "鈴木 一郎", "suzuki@example.com", False
            ),
        ),
        Persona(
            "tanaka",
            Principal(
                "33333333-3333-4333-8333-333333333333", "田中 恵", "tanaka@example.com", True
            ),
        ),
        Persona(
            "yamada",
            Principal(
                "44444444-4444-4444-8444-444444444444", "山田 太郎", "yamada@example.com", False
            ),
        ),
    ]


PERSONAS = _personas()
BY_KEY = {persona.key: persona for persona in PERSONAS}


def _landing_zones() -> dict[str, dict[str, Any]]:
    """払い出しの定義（config/landing-zones/ に当たるもの）。

    見本の GitHub の `main` に、はじめからある。利用者の申請の中身なので、訳さない。
    """
    return {
        "sales-portal": {
            "display_name": "営業ポータル",
            "owner": "sato@example.com",
            "management_group": "corp",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000001",
            "budget": 30000,
            "access": [
                {
                    "principal_id": "11111111-1111-4111-8111-111111111111",
                    "principal_type": "User",
                    "role": "owner",
                },
                # チームのアプリ（GitHub Actions から動く）に、共同作成者のロールが付く。
                {"application": "sales-portal/web", "role": "contributor"},
                # チーム（demo_teams.TEAMS）のメンバーに、共同作成者のロールが付く。
                {"team": "sales-portal", "role": "contributor"},
            ],
            "private_dns_zones": ["sales-portal.internal"],
            # ファイアウォールの穴あけ。ファイアウォールのある構成（production）で効く。
            "firewall_rules": [
                {
                    "name": "payment-api",
                    "description": "決済サービスの API を呼ぶ",
                    "type": "application",
                    "fqdns": ["api.payment.example.com"],
                },
                {
                    "name": "partner-sftp",
                    "description": "取引先の SFTP サーバーへ、受注のデータを送る",
                    "type": "network",
                    "protocols": ["TCP"],
                    "addresses": ["203.0.113.10"],
                    "ports": ["22"],
                },
            ],
            "networks": {
                "japaneast": {
                    "size": 24,
                    "subnets": [
                        {"name": "snet-app", "size": 26},
                        {"name": "snet-data", "size": 27},
                    ],
                }
            },
            "exemptions": [
                {
                    "name": "disks-without-customer-key",
                    "assignment": "landingzones/Enforce-Encrypt-CMK0",
                    "policies": ["Deny-OsAndDataDisk-Cmk"],
                    "category": "waiver",
                    "reason": (
                        "検証用で、守るべきデータを置かない。Azure が管理する鍵で暗号化する。"
                    ),
                    # 期限は、いつ動かしても、半年先。
                    "expires": (exemptions.today() + timedelta(days=180)).isoformat(),
                },
                # 期限のないもの。外す申請をするまで効く。
                {
                    "name": "gateway-subnet-without-nsg",
                    "assignment": "landingzones/Deny-Subnet-Without-Nsg",
                    "resource_group": "rg-sales-network",
                    "category": "mitigated",
                    "reason": (
                        "ゲートウェイ用のサブネットには NSG を付けられない。"
                        "通信はファイアウォールで絞っている。"
                    ),
                },
                # MCSB のポリシー（セキュリティの画面から申請したもの）。
                # v1 と v2 の割り当てに、まとめて掛かる。
                {
                    "name": "custom-roles",
                    "mcsb": [CUSTOM_RBAC],
                    "category": "waiver",
                    "reason": (
                        "アプリの配布だけを許す、狭いカスタムロールを使う。中身は基盤管理者が確かめた。"
                    ),
                },
            ],
            # 買った予約。申請では、変えることも消すこともできない。
            "purchases": [
                {
                    "name": "web-vms",
                    "resource_type": "VirtualMachines",
                    "sku": "Standard_D2s_v5",
                    "location": "japaneast",
                    "quantity": 2,
                    "term": "P1Y",
                    "billing": "monthly",
                    "reason": (
                        "Web サーバー 2 台を、1 年は止めずに動かす。従量課金より 4 割ほど安い。"
                    ),
                }
            ],
        },
        "data-lab": {
            "display_name": "データ分析基盤",
            "owner": "sato@example.com",
            "management_group": "corp",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000002",
            "budget": 80000,
            "access": [
                {
                    "principal_id": "11111111-1111-4111-8111-111111111111",
                    "principal_type": "User",
                    "role": "reader",
                }
            ],
            "networks": {
                "japanwest": {"size": 24, "subnets": [{"name": "snet-batch", "size": 25}]}
            },
        },
        "recruit-site": {
            "display_name": "採用サイト",
            "owner": "suzuki@example.com",
            "management_group": "online",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000003",
            "budget": 15000,
            "access": [
                {
                    "principal_id": "22222222-2222-4222-8222-222222222222",
                    "principal_type": "User",
                    "role": "contributor",
                }
            ],
            # online のスポークは、ハブにつながない。
            "networks": {"japaneast": {"size": 26, "subnets": [{"name": "snet-web", "size": 27}]}},
            # 期限の近いもの（お知らせに出る）。期限は、いつ動かしても 20 日先。
            "exemptions": [
                {
                    "name": "campaign-site-without-cmk",
                    "assignment": "landingzones/Enforce-Encrypt-CMK0",
                    "category": "waiver",
                    "reason": "採用キャンペーンの間だけ置く、静的なサイト。期限で終える。",
                    "expires": (exemptions.today() + timedelta(days=20)).isoformat(),
                }
            ],
        },
    }


LANDING_ZONES = _landing_zones()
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
            return _json(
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
        return _json({"tables": [{"name": "PrimaryResult", "columns": columns, "rows": rows}]})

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
                return _json({"data": self.subscriptions()})
            if "alzportal:management-groups" in query:
                return _json({"data": self.management_groups()})
            if "alzportal:placed" in query:
                return _json({"data": self._placed(query)})
            if "alzportal:network-group-resources" in query:
                return _json({"data": self.network_group_resources(query)})
            if "alzportal:ai-resources" in query:
                return _json({"data": self.ai_resources(query)})
            if "alzportal:data-capacities" in query:
                return _json({"data": self.data_capacities(query)})
            if "alzportal:databricks-workspaces" in query:
                return _json({"data": self.databricks_workspaces(query)})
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
                    return _json({"data": rows()})
            # 費用、セキュリティ、準拠、推奨事項（demo_insights.py）。
            asked = json.loads(request.content)
            mark = _MARK.search(query)
            if mark and mark.group(1) == "benchmark-exemptions" and not self._has("policy"):
                # 基盤全体の適用除外は、ポリシーのスタックが作る。
                return _json({"data": []})
            found = mark and self._insights.graph(mark.group(1), asked.get("subscriptions") or [])
            if found is not None:
                return _json({"data": found})
        cost = _COST_PATH.fullmatch(path)
        if cost:
            return _json(self._insights.cost(cost.group(1), json.loads(request.content)))
        if path == "/emails:send" and request.method == "POST":
            # 見本のメールは、送らずに覚えておく。
            sent = json.loads(request.content)
            self.mails.append(
                {
                    "to": sent["recipients"]["to"][0]["address"],
                    "subject": sent["content"]["subject"],
                }
            )
            return _json({"id": request.headers["Operation-Id"], "status": "Running"}, 202)
        # 推奨事項とポリシーの定義の文は、本物と同じく、頼まれた言語で答える。
        if "/providers/microsoft.authorization/policydefinitions/" in path.lower():
            definition = self._insights.definition(path, _asked_language(request))
            if definition:
                return _json(definition)
        if "/providers/microsoft.authorization/policysetdefinitions/" in path.lower():
            initiative = self._insights.initiative(path)
            if initiative:
                return _json(initiative)
        if path.startswith("/providers/Microsoft.Security/assessmentMetadata/"):
            assessment = self._insights.assessment(
                path.rsplit("/", 1)[-1], _asked_language(request)
            )
            if assessment:
                return _json(assessment)
        pools = _POOLS_PATH.fullmatch(path)
        if pools and self._has("connectivity"):
            name, action = pools.groups()
            vnets = [row for row in self.network() if row["prefixes"]]
            if action == "getPoolUsage":
                return _json(self._pools.usage(name, vnets, self.reservations))
            if action == "listAssociatedResources":
                return _json({"value": self._pools.associated(name, vnets, self.reservations)})
            return _json({"value": self._pools.list()})
        if request.method == "GET" and _VNET_PATH.fullmatch(path):
            network = self.virtual_network(path)
            if network:
                return _json(network)
        assignments = _ASSIGNMENTS_PATH.match(path)
        if assignments:
            object_id = _ASSIGNED_TO.search(request.url.params.get("$filter", ""))
            if object_id:
                return _json(
                    {"value": self.role_assignments(assignments.group(1), object_id.group(1))}
                )
        if request.method == "GET" and _POLICY_ASSIGNMENT_PATH.fullmatch(path):
            found = self._insights.policy_assignment(path) if self._has("policy") else None
            if found:
                return _json(found)
        resources = _RESOURCES_PATH.fullmatch(path)
        if request.method == "GET" and resources:
            return _json({"value": self._resources(resources[1], resources[2], request)})
        group = _GROUP_PATH.fullmatch(path)
        if (
            request.method == "GET"
            and group
            and group[2].lower() in self.resource_groups.get(group[1], set())
        ):
            return _json({"id": path, "name": group[2]})
        return _json({"error": {"code": "NotInDemo", "message": f"Not in the demo: {path}"}}, 404)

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


def persona_of(request: Request) -> Persona:
    return BY_KEY.get(request.cookies.get(PERSONA_COOKIE, ""), PERSONAS[0])


def principal_header(request: Request) -> str:
    return encode_principal(persona_of(request).principal)


class DemoVault:
    """キーコンテナーの代わりに答える。取り込んだ鍵で、本物と同じ署名を返す。"""

    URL = "https://demo.vault.azure.net"

    def __init__(self) -> None:
        self._key: dict[str, Any] | None = None
        self.version = 0
        """いまの鍵の版。取り込むたびに、1 つ進む。"""

    @property
    def key(self) -> dict[str, Any] | None:
        """取り込まれた鍵（JSON Web Key）と札。なければ None。"""
        return self._key

    @key.setter
    def key(self, value: dict[str, Any] | None) -> None:
        self._key = value
        self.version += 1

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/keys/github-app" and request.method == "PUT":
            self.key = json.loads(request.content)
            return _json(self._bundle())
        if self.key is None:
            return _json({"error": {"code": "KeyNotFound"}}, 404)
        if path == "/keys/github-app" and request.method == "GET":
            return _json(self._bundle())
        # 署名は、本物と同じく、版を指定したものだけを受け付ける。
        if path == f"/keys/github-app/{self.version}/sign" and request.method == "POST":
            digest = _unbase64(json.loads(request.content)["value"])
            signature = _private_key(self.key["key"]).sign(
                digest, padding.PKCS1v15(), utils.Prehashed(hashes.SHA256())
            )
            return _json({"value": base64.urlsafe_b64encode(signature).rstrip(b"=").decode()})
        return _json({"error": {"code": "NotInDemo"}}, 404)

    def _bundle(self) -> dict[str, Any]:
        """鍵の公開の部分と札。秘密の部分は、本物と同じく、返さない。"""
        assert self.key is not None
        public = {name: self.key["key"][name] for name in ("kty", "n", "e")}
        kid = f"{self.URL}/keys/github-app/{self.version}"
        return {"key": {**public, "kid": kid}, "tags": self.key["tags"]}


def _one_at_a_time[**P, R](
    method: Callable[Concatenate[DemoGitHub, P], R],
) -> Callable[Concatenate[DemoGitHub, P], R]:
    """見本の GitHub を、1 つずつ呼ぶ。

    画面は、いくつもの問い合わせを同時に送り、サーバーは、それを別々のスレッドで受ける。
    状態の切り替え（reset_runs）と重なると、読んでいる途中の一覧が入れ替わる。
    """

    def call(self: DemoGitHub, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._lock:
            return method(self, *args, **kwargs)

    return call


class DemoGitHub:
    """GitHub の代わりに答える。App を作る、インストールする、その結果を問い合わせる。"""

    APP_ID = 4242
    SLUG = "alz-portal-demo"
    CODE = "demo-code"
    TOKEN = "demo-installation-token"
    FIRST_DEPLOY = "0a1b2c3d"
    """はじめからある履歴の、最初のデプロイに付いている番号。見本の記録（DemoTable）と対になる。"""

    def __init__(
        self,
        platform: Platform,
        stacks: Iterable[Stack] = (),
        settings: Mapping[str, Any] | None = None,
    ) -> None:
        # 同じスレッドから、重ねて入れる（答えの途中で、ほかの入口を呼ぶ）。
        self._lock = threading.RLock()
        self._repository = platform.github
        # `main` にある、基盤の設定（config/settings.yaml）。通知先は、見本の宛先にする。
        # プロファイルは、見本のもの（PROFILE）。変えた切り替え項目もない。
        self._settings = {
            **{key: value for key, value in (settings or {}).items() if key != "toggles"},
            "profile": PROFILE,
            "reservations": reservations(platform),
            "contacts": {
                "security": ["security@contoso.example"],
                "platform_alerts": ["platform@contoso.example"],
            },
        }
        self._stacks = [stack.name for stack in stacks if stack.layer != "portal"]
        self._removable = [stack.name for stack in stacks if stack.removable]
        self._on_request = {stack.name for stack in stacks if stack.removable_on_request}
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        """App の秘密鍵。GitHub が作り、App を作った人に 1 回だけ渡す。"""
        self.exists = False
        """GitHub に App があるか。"""
        self.installed = False
        """App を、このリポジトリにインストールしたか。"""
        self.protected = False
        """`main` に、PR と検査の合格を必須にするルールがあるか。"""
        self.on_finish: Callable[[str], None] = lambda action: None
        """基盤のデプロイか削除が終わったときに呼ぶ。見本の Azure の状態を、結果に合わせる。"""
        self.clock: Callable[[], float] = time.time
        """見本のパイプラインが見る時計。テストが、時間を進めるのに差し替える。"""
        self.runs: list[dict[str, Any]] = []
        """基盤のパイプラインの実行。新しい順。"""
        self._newest_run = 1003
        """いちばん新しい実行の番号。元に戻しても使い回さない（本物と同じ。覚えた結果と混ざらない）。"""
        self.vending = False
        """払い出しのパイプラインが、いま動いているか。"""
        self.on_applied: Callable[[str, dict[str, Any]], None] = lambda path, definition: None
        """パイプラインが、申請を適用し終えたときに呼ぶ。変えたファイルの場所と、その中身。"""
        self.files: dict[str, str] = {}
        """`main` にあるファイル。場所から中身。払い出しの定義と、基盤の設定だけを持つ。"""
        self.branches: dict[str, dict[str, str]] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        """PR。番号から。"""
        self.checks_fail = False
        """PR の検査を、失敗させる。"""
        self.apply_fails = False
        """払い出しの適用を、失敗させる。"""
        self.deploy_fails = False
        """これから起動する基盤のデプロイを、途中（接続の適用）で失敗させる。"""
        self.reset_runs()

    @_one_at_a_time
    def reset_runs(self) -> None:
        """基盤のパイプラインの履歴と、リポジトリの中身を、はじめの状態に戻す。"""
        self.vending = self.checks_fail = self.apply_fails = self.deploy_fails = False
        self.files = {
            f"{_LANDING_ZONES}{name}.yaml": yaml.safe_dump(definition, allow_unicode=True)
            for name, definition in LANDING_ZONES.items()
        }
        self.files.update(
            {
                f"{_TEAMS}{name}.yaml": yaml.safe_dump(
                    definition, allow_unicode=True, sort_keys=False
                )
                for name, definition in TEAMS.items()
            }
        )
        self.files[PLATFORM_FILE] = yaml.safe_dump(
            self._settings, allow_unicode=True, sort_keys=False
        )
        self.branches, self.pulls = {}, {}
        day = 24 * 3600
        now = self.clock()
        self.runs = [
            {"id": 1003, "event": "schedule", "title": "Landing zone", "at": now - day / 2},
            {"id": 1002, "event": "push", "title": "feat: 予算を見直す", "at": now - 2 * day},
            {
                "id": 1001,
                "event": "workflow_dispatch",
                "title": f"deploy {self.FIRST_DEPLOY}",
                "at": now - 3 * day,
            },
        ]
        for run in self.runs:
            run["reported"] = True

    @_one_at_a_time
    def changed(self) -> dict[str, bool]:
        """動いているデプロイか削除が、ここまでに作った（True）、消した（False）スタック。"""
        now = self.clock()
        for run in self.runs:
            action = run["title"].split(" ")[0]
            if run["event"] != "workflow_dispatch" or action not in ("deploy", "destroy"):
                continue
            if run["reported"]:
                # 終わっていて、結果は、基盤の状態に映っている。
                break
            applied = (
                re.fullmatch(r"(?:destroy )?([a-z-]+)(?: \(.*\))? / Apply", name)
                for name, _, end in self._timeline(run)
                if end <= now
            )
            return {found[1]: action == "deploy" for found in applied if found}
        return {}

    @_one_at_a_time
    def definitions(self) -> dict[str, dict[str, Any]]:
        """`main` にある、払い出しの定義。名前から。"""
        return {
            path.rsplit("/", 1)[1].removesuffix(".yaml"): config.parse_yaml(text)
            for path, text in self.files.items()
            if path.startswith(_LANDING_ZONES)
        }

    @_one_at_a_time
    def teams(self) -> dict[str, dict[str, Any]]:
        """`main` にある、チームの定義。名前から。"""
        return {
            path.rsplit("/", 1)[1].removesuffix(".yaml"): config.parse_yaml(text)
            for path, text in self.files.items()
            if path.startswith(_TEAMS)
        }

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    @_one_at_a_time
    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/app-manifests/{self.CODE}/conversions" and request.method == "POST":
            self.exists = True
            return _json(
                {
                    "id": self.APP_ID,
                    "slug": self.SLUG,
                    "owner": {"login": self._repository.owner, "id": self._repository.owner_id},
                    "pem": self.key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.TraditionalOpenSSL,
                        serialization.NoEncryption(),
                    ).decode(),
                },
                201,
            )
        repository = f"/repos/{self._repository.owner}/{self._repository.repository}"
        if path == f"{repository}/installation":
            if not self.exists or not self._signed_by_the_app(request):
                return _json({"message": "Bad credentials"}, 401)
            if not self.installed:
                return _json({"message": "Not Found"}, 404)
            return _json({"id": 1, "app_id": self.APP_ID, "app_slug": self.SLUG})
        if path == "/app/installations/1/access_tokens" and request.method == "POST":
            if not (self.installed and self._signed_by_the_app(request)):
                return _json({"message": "Bad credentials"}, 401)
            return _json({"token": self.TOKEN, "expires_at": "2099-01-01T00:00:00Z"}, 201)
        if path.startswith(f"{repository}/"):
            if request.headers.get("Authorization") != f"Bearer {self.TOKEN}":
                return _json({"message": "Bad credentials"}, 401)
            if path.startswith(f"{repository}/actions/"):
                return self._actions(request, path.removeprefix(f"{repository}/actions"))
            return self._repo(request, path.removeprefix(repository))
        return _json({"message": "Not Found"}, 404)

    # --- リポジトリ（申請の PR） ---------------------------------------------

    def _repo(self, request: httpx.Request, path: str) -> httpx.Response:
        method = request.method
        body = json.loads(request.content) if request.content else {}
        if path.startswith("/contents/"):
            return self._contents(method, path.removeprefix("/contents/"), body)
        if path == "/git/ref/heads/main":
            return _json({"object": {"sha": "main"}})
        if path == "/rules/branches/main":
            checks = {"required_status_checks": [{"context": "Static checks"}]}
            rules = [
                {"type": "pull_request", "parameters": {}},
                {"type": "required_status_checks", "parameters": checks},
            ]
            return _json(rules if self.protected else [])
        if path == "/git/refs" and method == "POST":
            self.branches[body["ref"].removeprefix("refs/heads/")] = dict(self.files)
            return _json({"ref": body["ref"]}, 201)
        if path.startswith("/git/refs/heads/") and method == "DELETE":
            self.branches.pop(path.removeprefix("/git/refs/heads/"), None)
            return httpx.Response(204)
        if path == "/pulls" and method == "POST":
            number = 101 + len(self.pulls)
            self.pulls[number] = {
                "number": number,
                "title": body["title"],
                "body": body["body"],
                # main と違うファイルだけが、この PR の変更。
                "changed": {
                    path: text
                    for path, text in self.branches[body["head"]].items()
                    if self.files.get(path) != text
                },
                "state": "open",
                "merged": False,
                "at": self.clock(),
                "applied": False,
            }
            return _json(self._pull(number), 201)
        found = re.fullmatch(r"/pulls/(\d+)(/merge)?", path)
        if found and int(found.group(1)) in self.pulls:
            number = int(found.group(1))
            pull = self.pulls[number]
            if found.group(2) and method == "PUT":
                if pull["state"] != "open" or body["sha"] != f"head{number}":
                    return _json({"message": "Head branch was modified"}, 409)
                self.files.update(pull["changed"])
                # マージするのは、ポータルの GitHub App。
                pull.update(state="closed", merged=True, at=self.clock(), by="alz-portal[bot]")
            elif method == "PATCH":
                pull["state"] = body["state"]
            return _json(self._pull(number))
        checks = re.fullmatch(r"/commits/head(\d+)/check-runs", path)
        if checks and int(checks.group(1)) in self.pulls:
            return _json({"check_runs": self._checks(self.pulls[int(checks.group(1))])})
        annotations = re.fullmatch(r"/check-runs/(\d+)/annotations", path)
        if annotations:
            return _json(self._annotations(int(annotations.group(1))))
        return _json({"message": "Not Found"}, 404)

    def _contents(self, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
        if method == "PUT":
            self.branches[body["branch"]][path] = base64.b64decode(body["content"]).decode()
            return _json({"content": {"path": path}}, 201)
        if path not in self.files:
            return _json({"message": "Not Found"}, 404)
        text = self.files[path].encode()
        return _json(
            {"content": base64.b64encode(text).decode(), "sha": hashlib.sha1(text).hexdigest()}
        )

    def _pull(self, number: int) -> dict[str, Any]:
        pull = self.pulls[number]
        return {
            "number": number,
            "title": pull["title"],
            "state": pull["state"],
            "merged": pull["merged"],
            "merge_commit_sha": f"merge{number}" if pull["merged"] else None,
            "merged_at": (
                datetime.fromtimestamp(pull["at"], UTC).isoformat(timespec="seconds")
                if pull["merged"]
                else None
            ),
            "merged_by": {"login": pull["by"]} if pull["merged"] else None,
            "head": {"sha": f"head{number}"},
            "html_url": f"https://github.com/{self._repository.owner}"
            f"/{self._repository.repository}/pull/{number}",
        }

    def _checks(self, pull: dict[str, Any]) -> list[dict[str, Any]]:
        """PR の検査。静的検査が先に終わり、続けて plan が終わる。"""
        elapsed = self.clock() - pull["at"]
        checks = []
        for index, (name, after) in enumerate((("Static checks", 2), ("Plan", 4))):
            done = elapsed >= after * PACE
            failed = done and self.checks_fail
            check_id = pull["number"] * 10 + index
            checks.append(
                {
                    "id": check_id,
                    "name": name,
                    "status": "completed" if done else "in_progress",
                    "conclusion": ("failure" if failed else "success") if done else None,
                    "html_url": self._page(),
                    "output": {
                        "annotations_count": len(self._annotations(check_id)) if failed else 0
                    },
                }
            )
        # PR では動かないジョブ。本物の GitHub は、飛ばされた検査として、すぐに返す。
        # 行列のジョブの名前は、展開の前の形のまま。
        for index, name in enumerate(("Apply", "purchases (${{ matrix.name }})"), len(checks)):
            checks.append(
                {
                    "id": pull["number"] * 10 + index,
                    "name": name,
                    "status": "completed",
                    "conclusion": "skipped",
                    "html_url": self._page(),
                    "output": {"annotations_count": 0},
                }
            )
        return checks

    def _annotations(self, check_id: int) -> list[dict[str, Any]]:
        """失敗した検査の注釈。GitHub が、失敗したステップに必ず付けるものと、パイプラインが
        書いた落ちた理由（alzkit.annotations）。静的検査には、理由を書いていない（ログを見る）。"""
        exit_code = {"annotation_level": "failure", "title": "", "message": _EXIT_CODE}
        if any(run["id"] == check_id // _JOBS_PER_RUN for run in self.runs):
            # 基盤のパイプラインのジョブ。失敗するのは、接続の適用だけ（FAILING_JOB）。
            reason = {
                "title": "connectivity の適用: Failed to create/update resource",
                "message": (
                    "creating/updating Resource: (ResourceId "
                    '"/subscriptions/bbbbbbbb-0000-4000-8000-000000000002/resourceGroups'
                    "/rg-alz-network-jpe"
                    '/providers/Microsoft.Network/virtualNetworks/vnet-alz-hub-jpe"): PUT ...\n'
                    "RESPONSE 409: 409 Conflict\nERROR CODE: AnotherOperationInProgress"
                ),
            }
            return [exit_code, {"annotation_level": "failure", **reason}]
        applied = self.pulls.get(check_id // _JOBS_PER_RUN - _VENDING_RUNS)
        if applied is not None:
            # 払い出しのパイプラインのジョブ。失敗するのは、適用だけ（`apply_fails`）。
            names = [job["name"] for job in self._vending_jobs(applied) if job["id"] == check_id]
            if not names:
                return [exit_code]
            name = names[0].split(" / ")[0]
            stack = "entra" if name == "entra" else f"landing-zones {name}"
            reason = {
                "title": f"{stack} の適用: Failed to create/update resource",
                "message": (
                    "creating/updating Resource: PUT https://management.azure.com/...\n"
                    "RESPONSE 429: 429 Too Many Requests\nERROR CODE: TooManyRequests"
                ),
            }
            return [exit_code, {"annotation_level": "failure", **reason}]
        pull = self.pulls.get(check_id // 10)
        if pull is None or check_id % 10 == 0:
            return [exit_code]
        path, text = next(iter(pull["changed"].items()))
        if path.startswith(_LANDING_ZONES):
            name = path.removeprefix(_LANDING_ZONES).removesuffix(".yaml")
            subscription = (yaml.safe_load(text) or {}).get("subscription_id", "")
            stack, url = (
                f"landing-zones {name}",
                f"/subscriptions/{subscription}/providers/Microsoft.Consumption/budgets/"
                f"budget-{name}",
            )
        else:
            stack, url = "connectivity", "/providers/Microsoft.Management/managementGroups/alz"
        reason = {
            "annotation_level": "failure",
            "title": f"{stack} の plan: Failed to retrieve resource",
            "message": (
                f"retrieving resource: GET https://management.azure.com{url}\n"
                "RESPONSE 503: 503 Service Unavailable\nERROR CODE: ServiceUnavailable"
            ),
        }
        return [reason, exit_code]

    def _applying_runs(self, sha: str, *, platform: bool = False) -> list[dict[str, Any]]:
        """マージしたコミットに対する、適用の実行。

        払い出しの定義を変えた PR は、払い出しのパイプラインが適用する。
        基盤の設定を変えた PR は、基盤のパイプライン（`platform`）が適用する。
        """
        found = re.fullmatch(r"merge(\d+)", sha)
        pull = self.pulls.get(int(found.group(1))) if found else None
        if not pull or not pull["merged"] or (PLATFORM_FILE in pull["changed"]) != platform:
            return []
        done = self.clock() - pull["at"] >= 4 * PACE
        fails = self._apply_fails(pull)
        if done and not fails and not pull["applied"]:
            pull["applied"] = True
            for path, text in pull["changed"].items():
                self.on_applied(path, config.parse_yaml(text))
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pull["at"]))
        return [
            {
                "id": _VENDING_RUNS + pull["number"],
                "event": "push",
                "display_title": pull["title"],
                "status": "completed" if done else "in_progress",
                "conclusion": ("failure" if fails else "success") if done else None,
                "run_started_at": started,
                "created_at": started,
                "html_url": self._page(),
            }
        ]

    def _apply_fails(self, pull: Mapping[str, Any]) -> bool:
        """この PR の適用が、失敗するか。やり直すと、成功する（一時的な失敗の見本）。"""
        return self.apply_fails and not pull.get("retried")

    def _vending_jobs(self, pull: dict[str, Any]) -> list[dict[str, Any]]:
        """払い出しの実行のジョブ。払い出しごとに、plan、apply、実環境テストの順に動く。"""
        elapsed = (self.clock() - pull["at"]) / PACE
        jobs: list[dict[str, Any]] = []
        for path in pull["changed"]:
            # チームの定義は、entra スタックが適用する。
            name = (
                "entra" if path.startswith(_TEAMS) else path.rsplit("/", 1)[1].removesuffix(".yaml")
            )
            for phase, start, end in (("Plan", 0, 1), ("Apply", 1, 4), ("Live spec", 4, 4)):
                if elapsed < start:
                    break
                done = elapsed >= end
                failed = self._apply_fails(pull) and phase == "Apply"
                jobs.append(
                    {
                        "id": (_VENDING_RUNS + pull["number"]) * _JOBS_PER_RUN + len(jobs),
                        "name": f"{name} / {phase}",
                        "status": "completed" if done else "in_progress",
                        "conclusion": ("failure" if failed else "success") if done else None,
                        "html_url": self._page(),
                    }
                )
                if done and failed:
                    break
        return jobs

    # --- 基盤のパイプライン -------------------------------------------------

    def _actions(self, request: httpx.Request, path: str) -> httpx.Response:
        if path == "/workflows/landing-zone.yaml/dispatches" and request.method == "POST":
            inputs = json.loads(request.content)["inputs"]
            self._newest_run += 1
            run = {
                "id": self._newest_run,
                "event": "workflow_dispatch",
                "title": " ".join(
                    [
                        inputs["action"],
                        *(["everything"] if inputs.get("everything") == "true" else []),
                        *([inputs["request"]] if inputs.get("request") else []),
                    ]
                ),
                "at": self.clock(),
                "reported": False,
                "fails": self.deploy_fails and inputs["action"] == "deploy",
            }
            self.runs.insert(0, run)
            return _json({"workflow_run_id": run["id"], "html_url": self._page()})
        sha = request.url.params.get("head_sha")
        if path == "/workflows/landing-zone.yaml/runs":
            if sha:
                # 基盤の設定の申請が、マージされたコミット。
                return _json({"workflow_runs": self._applying_runs(sha, platform=True)})
            return _json({"workflow_runs": [self._run(run) for run in self.runs[:10]]})
        if path == "/workflows/vending.yaml/runs":
            if sha:
                return _json({"workflow_runs": self._applying_runs(sha)})
            runs = [
                run
                for number in sorted(self.pulls, reverse=True)
                for run in self._applying_runs(f"merge{number}")
            ]
            if self.vending:
                # 申請によらない実行（だれかが、リポジトリで直接マージした）。
                now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
                other = {"id": _VENDING_RUNS, "event": "push", "status": "in_progress"}
                runs.insert(0, {**other, "created_at": now, "html_url": self._page()})
            return _json({"workflow_runs": runs})
        rerun = re.fullmatch(r"/runs/(\d+)/rerun-failed-jobs", path)
        if rerun and request.method == "POST":
            # 払い出しの適用の、やり直し。失敗して終わった実行だけ、受け付ける。
            pull = self.pulls.get(int(rerun.group(1)) - _VENDING_RUNS)
            run = self._applying_runs(f"merge{pull['number']}") if pull else []
            if not run or run[0]["conclusion"] != "failure":
                return _json({"message": "This workflow run cannot be retried"}, 403)
            assert pull is not None
            pull.update(retried=True, at=self.clock())
            return _json({}, 201)
        jobs = re.fullmatch(r"/runs/(\d+)/jobs", path)
        if jobs:
            run_id = int(jobs.group(1))
            found = [run for run in self.runs if run["id"] == run_id]
            if found:
                return _json({"jobs": self._jobs(found[0])})
            if run_id == _VENDING_RUNS:
                return _json({"jobs": []})
            if run_id - _VENDING_RUNS in self.pulls:
                return _json({"jobs": self._vending_jobs(self.pulls[run_id - _VENDING_RUNS])})
        return _json({"message": "Not Found"}, 404)

    def _page(self) -> str:
        """見本には、実行のページがない。本物のリポジトリの、Actions のページを指す。"""
        return f"https://github.com/{self._repository.owner}/{self._repository.repository}/actions"

    def _timeline(self, run: dict[str, Any]) -> list[tuple[str, float, float]]:
        """この実行のジョブ。(名前, 始まる時刻, 終わる時刻)。

        スタックは、上から順に 1 つずつ動く。払い出しのスタックでは、払い出しごとのジョブが、
        同時に動く。
        """
        action = run["title"].split(" ")[0]
        phases = ["Plan", "Apply", "Live spec"]
        if run["event"] == "workflow_dispatch" and action == "destroy":
            everything = " everything" in run["title"]
            stacks = [
                f"destroy {stack}"
                for stack in reversed(self._stacks)
                if stack in self._removable or (everything and stack in self._on_request)
            ]
        else:
            stacks = list(self._stacks)
            if run["event"] == "schedule":
                # 毎日の確認は、plan だけ。
                phases = ["Plan"]
        together = [["Settings"]]
        for stack in stacks:
            jobs = [stack]
            if stack.endswith("landing-zones"):
                jobs = [f"{stack} ({name})" for name in sorted(self.definitions())]
            # 払い出しが 1 つもなければ、払い出しのジョブはない。
            together += [[f"{job} / {phase}" for job in jobs] for phase in phases if jobs]
        if stacks[0].startswith("destroy "):
            together.append(["Verify nothing is left"])
        timeline, at = [], self._begins(run)
        for names in together:
            # 削除のあとに、実環境テストはない（飛ばす）。
            skipped = names[0].startswith("destroy ") and names[0].endswith("Live spec")
            length = 0.0 if skipped else PACE
            timeline += [(name, at, at + length) for name in names]
            at += length
            if run.get("fails") and names == [FAILING_JOB]:
                # 失敗したら、その先は動かない。
                break
        return timeline

    def _begins(self, run: dict[str, Any]) -> float:
        """この実行が、動き出す時刻。先に始まった実行が終わるまで、順番を待つ（本物と同じ）。"""
        older = [other for other in self.runs if other["at"] < run["at"]]
        if not older:
            return float(run["at"])
        return max(float(run["at"]), self._timeline(max(older, key=lambda item: item["at"]))[-1][2])

    @_one_at_a_time
    def busy(self, *, failed: bool = False) -> None:
        """main へのマージで始まった実行が、いま動いていることにする。

        `failed` なら、途中で失敗して、もう終わっていることにする。
        """
        self._newest_run += 1
        run = {"id": self._newest_run, "event": "push", "title": "feat: 通知先を足す"}
        started = self.clock() - (_LONG_AGO if failed else 0)
        self.runs.insert(0, {**run, "at": started, "reported": True, "fails": failed})

    def _run(self, run: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        finished = self._timeline(run)[-1][2] <= now
        failed = bool(run.get("fails"))
        if finished and not run["reported"]:
            run["reported"] = True
            if not failed:
                self.on_finish(run["title"].split(" ")[0])
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(run["at"]))
        waiting = now < self._begins(run)
        return {
            "id": run["id"],
            "event": run["event"],
            "display_title": run["title"],
            "status": "completed" if finished else "queued" if waiting else "in_progress",
            "conclusion": ("failure" if failed else "success") if finished else None,
            "run_started_at": started,
            "created_at": started,
            "html_url": self._page(),
            # 起動したのは、ポータルの App。テストは、ほかの人が起動した実行を足すことがある。
            "triggering_actor": {"login": run.get("actor", f"{self.SLUG}[bot]")},
        }

    def _jobs(self, run: dict[str, Any]) -> list[dict[str, Any]]:
        now = self.clock()
        jobs = []
        for index, (name, start, end) in enumerate(self._timeline(run)):
            if start > now:
                # 順番が来ていないジョブは、本物でも、まだ一覧に出てこない。
                break
            done = end <= now
            conclusion = ("skipped" if start == end else "success") if done else None
            if done and run.get("fails") and name == FAILING_JOB:
                conclusion = "failure"
            # 毎日の確認が、1 つのスタックに、設定との差分を見つけている。
            drifted = run["event"] == "schedule" and name == f"{DRIFTED_STACK} / Plan"
            jobs.append(
                {
                    "id": run["id"] * _JOBS_PER_RUN + index,
                    "name": name,
                    "status": "completed" if done else "in_progress",
                    "conclusion": conclusion,
                    "html_url": self._page(),
                    "steps": [{"name": DRIFT_STEP, "conclusion": "success"}] if drifted else [],
                }
            )
        return jobs

    def _signed_by_the_app(self, request: httpx.Request) -> bool:
        """App としてのトークン（JWT）が、この App の鍵で署名されていて、期限内か。"""
        try:
            token = request.headers["Authorization"].removeprefix("Bearer ")
            signing_input, _, signature = token.rpartition(".")
            claims = json.loads(_unbase64(signing_input.split(".")[1]))
            self.key.public_key().verify(
                _unbase64(signature),
                hashlib.sha256(signing_input.encode()).digest(),
                padding.PKCS1v15(),
                utils.Prehashed(hashes.SHA256()),
            )
        except (KeyError, IndexError, ValueError, InvalidSignature):
            return False
        return claims.get("iss") == str(self.APP_ID) and claims.get("exp", 0) > time.time()


PROFILE = "free"
"""見本のプロファイル。基盤の設定で選んだものによらず、見本は、いつもこの構成で動く。"""
MAIL_ENDPOINT = "https://demo.japan.communication.azure.com"
MAIL_SENDER = "DoNotReply@demo.azurecomm.net"
DEMO_POLICIES = ("landingzones/Enforce-GR-Storage0",)
"""見本で、定期通知が非準拠を知らせるポリシー（重要と定めたもの）。"""


def _platform_file() -> dict[str, Any]:
    """基盤の決まった値（config/platform.yaml に当たるもの）。どこのテナントでもない値。"""
    return {
        "root_id": "alz",
        "root_display_name": "Azure Landing Zones",
        "tenant_id": "bbbbbbbb-0000-4000-8000-000000000000",
        "user_domain": "example.com",
        "new_subscriptions": True,
        "subscriptions": {
            "management": "bbbbbbbb-0000-4000-8000-000000000001",
            "connectivity": "bbbbbbbb-0000-4000-8000-000000000002",
            "security": "bbbbbbbb-0000-4000-8000-000000000003",
        },
        "control_plane": {"subscription_id": "bbbbbbbb-0000-4000-8000-000000000004"},
        "github": {
            "owner": "contoso",
            "owner_id": 1000001,
            "repository": "alz-platform",
            "repository_id": 1000002,
        },
    }


SEED = {
    "plan_client_id": "bbbbbbbb-0000-4000-8000-000000000011",
    "portal_client_id": "bbbbbbbb-0000-4000-8000-000000000012",
    "portal_hostname": "ca-alz-portal.demo.japaneast.azurecontainerapps.io",
    "region": "japaneast",
    "region_short_name": "jpe",
}
"""種まきの結果（config/seed.yaml に当たるもの）。"""


def _settings() -> dict[str, Any]:
    """基盤の設定（config/settings.yaml に当たるもの）。

    見本は、リポジトリの設定を使わない。運用で設定を変えても、見本の画面は変わらない。
    基盤管理者が申請で書く中身なので、訳さない。
    """
    return {
        "regions": {
            "japaneast": {"role": "primary", "short_name": "jpe", "address_space": "10.10.0.0/16"},
            "japanwest": {
                "role": "secondary",
                "short_name": "jpw",
                "address_space": "10.20.0.0/16",
            },
        },
        "reservations": [
            {
                "name": "onprem-osaka",
                "prefix": "10.10.252.0/22",
                "description": "大阪の事業所で使っている範囲",
            }
        ],
        "custom_dns_suffixes": ["internal"],
        "budgets": {
            "management": 3000,
            "connectivity": 5000,
            "security": 1000,
            "control_plane": 5000,
        },
        # 設定の検証（CI と同じ、厳しい検証）は、仮のメールアドレス（.example など）を誤りにする。
        # 検証のもとに置くこのファイルには、検証を通る宛先を書く。画面と申請に出すのは、見本の
        # GitHub（DemoGitHub）が持つ、見本の宛先。
        "contacts": {
            "security": ["security@contoso.com"],
            "platform_alerts": ["platform@contoso.com"],
        },
        "notifications": {"frequency": "weekly", "email": True},
        "agents": {"window_hours": 5, "window_yen": 100, "weekly_yen": 500},
        "purchases": {"currency": "JPY", "limit": 300000},
        "ai_models": {"publishers": ["OpenAI", "Microsoft"]},
        "tags": {"deployed_by": "terraform"},
        "profile": PROFILE,
        "firewall_rules": [
            {
                "name": "azure-monitor",
                "description": "Azure Monitor エージェントが、ログと性能のデータを送る",
                "type": "network",
                "protocols": ["TCP"],
                "addresses": ["AzureMonitor"],
                "ports": ["443"],
            },
            {
                "name": "windows-update",
                "description": "Windows Update と、Microsoft Update からの更新の取得",
                "type": "application",
                "fqdn_tags": ["WindowsUpdate"],
                "protocols": ["Https", "Http"],
            },
            {
                "name": "windows-activation",
                "description": "Windows のライセンス認証（KMS）",
                "type": "network",
                "protocols": ["TCP"],
                "fqdns": ["azkms.core.windows.net", "kms.core.windows.net"],
                "ports": ["1688"],
            },
            {
                "name": "time",
                "description": "時刻の同期（NTP）",
                "type": "network",
                "protocols": ["UDP"],
                "fqdns": ["time.windows.com"],
                "ports": ["123"],
            },
        ],
    }


SETTINGS = _settings()


def sample_repo(repo: RepoPaths, into: Path) -> RepoPaths:
    """見本が使う設定のフォルダを `into` に作り、それを設定として読むリポジトリを返す。

    リポジトリごとに違うファイル（基盤の決まった値、種まきの結果、基盤の設定、払い出しの定義、
    チームの定義）と、ログの書き出し先のロックを、見本のものにする。写したリポジトリでも、
    運用で設定を変えても、見本の画面と、それを確かめるテストは変わらない。
    設計で決めたもの（ポリシー、階層、プロファイルなど）は、リポジトリのまま。
    """
    target = into / "config"
    shutil.copytree(repo.config, target)
    for folder, definitions in (("landing-zones", LANDING_ZONES), (config.TEAMS_DIR, TEAMS)):
        shutil.rmtree(target / folder, ignore_errors=True)
        (target / folder).mkdir()
        for name, definition in definitions.items():
            (target / folder / f"{name}.yaml").write_text(
                yaml.safe_dump(definition, allow_unicode=True, sort_keys=False), encoding="utf-8"
            )
    files = {
        config.PLATFORM_FILE: _platform_file(),
        config.SETTINGS_FILE: SETTINGS,
        config.SEED_FILE: SEED,
        "logging.yaml": {
            **config.read_yaml(target / "logging.yaml"),
            "immutable_export": {"retention_days": 365, "locked": True},
        },
    }
    for name, content in files.items():
        (target / name).write_text(
            yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
    return RepoPaths(repo.root, target)


def demo_platform(platform: Platform) -> Platform:
    """見本の設定。定期通知をメールでも送る（送らずに覚えておく）。"""
    settings = replace(platform.notifications, email=True, policies=list(DEMO_POLICIES))
    return replace(platform, notifications=settings)


_LANDING_ZONES = "config/landing-zones/"
_EXIT_CODE = "Process completed with exit code 1."
_TEAMS = f"config/{config.TEAMS_DIR}/"
_VENDING_RUNS = 2000
"""払い出しのパイプラインの実行の番号は、これに PR の番号を足したもの。"""
_JOBS_PER_RUN = 1000
"""基盤のパイプラインのジョブの番号は、実行の番号 × これ + 順番。検査（PR）の番号と重ならない。"""
_LONG_AGO = 600
"""終わっている実行を足すときに、さかのぼる秒数（どの実行も、これより短い）。"""
FAILING_JOB = "connectivity / Apply"
"""失敗させる基盤のデプロイ（`deploy_fails`）が、止まるジョブ。"""
DRIFTED_STACK = "management"
"""見本で、毎日の確認が差分を見つけているスタック。"""


class DemoTable:
    """ストレージのテーブルの代わりに答える。"""

    URL = "https://demo.table.core.windows.net"

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.reset()

    def reset(self) -> None:
        """はじめからある記録だけにする。最初のデプロイを、基盤管理者が起動した。

        これまでの定期通知が残した、スコアの推移と、前回のお知らせもある。
        """
        today = datetime.now(UTC).date()
        subscription_id, key = PREVIOUS_NOTICE
        before = {"kind": "security", "key": key, "title": "", "total": 1, "new": True}
        self.rows = [
            *(
                {"PartitionKey": f"score-{sub}", "RowKey": day, "Score": score}
                for sub, day, score in score_history(today)
            ),
            {
                "PartitionKey": "notice",
                "RowKey": subscription_id,
                "At": (today - timedelta(weeks=1)).isoformat() + "T23:17:00+00:00",
                "Items": json.dumps([before]),
                "Total": 1,
                "New": 1,
            },
            *_agent_usage(),
            {
                "PartitionKey": "event",
                "RowKey": "9",
                "At": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 24 * 3600)),
                "Who": BY_KEY["tanaka"].principal.name,
                "WhoId": BY_KEY["tanaka"].principal.object_id,
                "What": "deploy",
                "Target": DemoGitHub.FIRST_DEPLOY,
            },
        ]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/records" and method == "POST":
            new = json.loads(request.content)
            if self._find(new["PartitionKey"], new["RowKey"]):
                return _json({"odata.error": {"code": "EntityAlreadyExists"}}, 409)
            self.rows.append(new)
            return httpx.Response(204)
        if path == "/records()" and method == "GET":
            wanted = re.fullmatch(r"PartitionKey eq '([\w-]+)'", request.url.params["$filter"])
            assert wanted, "query not in the demo"
            rows = [row for row in self.rows if row["PartitionKey"] == wanted.group(1)]
            # 本物と同じく、行の名前の順に返す。
            rows.sort(key=lambda row: row["RowKey"])
            return _json({"value": rows[: int(request.url.params.get("$top", 1000))]})
        one = re.fullmatch(r"/records\(PartitionKey='([\w-]+)',RowKey='([\w-]+)'\)", path)
        row = self._find(one.group(1), one.group(2)) if one else None
        if one and method == "PUT":
            if row is not None:
                self.rows.remove(row)
            self.rows.append(json.loads(request.content))
            return httpx.Response(204)
        if row is not None and method == "GET":
            return _json(row)
        if row is not None and method == "MERGE":
            row.update(json.loads(request.content))
            return httpx.Response(204)
        return _json({"odata.error": {"code": "ResourceNotFound"}}, 404)

    def _find(self, partition: str, key: str) -> dict[str, Any] | None:
        for row in self.rows:
            if (row["PartitionKey"], row["RowKey"]) == (partition, key):
                return row
        return None


def _agent_usage() -> list[dict[str, Any]]:
    """エージェントを使った量（短い枠は 5 時間で 100 円、週の枠は 500 円の設定のとき）。

    佐藤さんは、短い枠の 8 割を超えている。鈴木さんは、短い枠を使い切っていて、2 時間後に戻る。
    """
    now = datetime.now(UTC).replace(microsecond=0)

    def row(persona: str, hours_ago: float, used: float, days_ago: float, week: float) -> dict:
        principal = BY_KEY[persona].principal
        return {
            "PartitionKey": "agent-usage",
            "RowKey": principal.object_id,
            "Who": principal.name,
            "Admin": principal.admin,
            "WindowStart": (now - timedelta(hours=hours_ago)).isoformat(),
            "WindowYen": used,
            "WeekStart": (now - timedelta(days=days_ago)).isoformat(),
            "WeekYen": week,
        }

    return [row("sato", 1, 86.0, 2, 120.0), row("suzuki", 3, 100.4, 1, 100.4)]


def _private_key(key: dict[str, Any]) -> rsa.RSAPrivateKey:
    """取り込まれた鍵（JSON Web Key）を、署名に使える形に戻す。"""
    n, e, d, p, q, dp, dq, qi = (
        int.from_bytes(_unbase64(key[name]), "big")
        for name in ("n", "e", "d", "p", "q", "dp", "dq", "qi")
    )
    return rsa.RSAPrivateNumbers(p, q, d, dp, dq, qi, rsa.RSAPublicNumbers(e, n)).private_key()


def _unbase64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Demo:
    """見本のデータでの起動を、画面から操作するための窓口。役と、基盤の状態を切り替える。"""

    def __init__(
        self,
        azure: DemoAzure,
        github: DemoGitHub,
        vault: DemoVault,
        table: DemoTable,
        forget: Callable[[], None],
        notices: Notices,
        *,
        graph: DemoGraph,
    ) -> None:
        self._azure = azure
        self._notices = notices
        self._graph = graph
        self.github = github
        self._vault = vault
        self._table = table
        self._forget = forget
        # デプロイが終われば基盤があり、削除が終われば基盤がない。途中は、終わったスタックの分だけ。
        github.on_finish = lambda action: self._show("deployed" if action == "deploy" else "none")
        azure.changed = github.changed
        azure.team_members = graph.team_members
        azure.team_groups = graph.team_groups
        azure.application_principals = graph.application_principals
        github.on_applied = self._applied
        # はじめは、初期設定が済んでいる。
        self.set_state(azure.state)

    def describe(self, request: Request) -> dict[str, Any]:
        return {
            "personas": [
                {"key": p.key, "label": p.label, "name": p.principal.name} for p in PERSONAS
            ],
            "persona": persona_of(request).key,
            "persona_cookie": PERSONA_COOKIE,
            "states": [{"key": key, "label": label} for key, label in state_labels().items()],
            "state": self._azure.state,
        }

    def set_state(self, state: str) -> None:
        """画面の帯から、状態を切り替える。パイプラインの履歴と記録も、はじめの状態に戻す。"""
        if state not in STATES:
            states = ", ".join(STATES)
            raise ValueError(
                t(f"状態は {states} のどれか: {state}", f"State must be one of {states}: {state}")
            )
        self.github.reset_runs()
        self._table.reset()
        self._azure.reset()
        self._graph.reset()
        self._show(state)
        # 今朝の定期通知が、もう動いたことにする（お知らせと、今日のスコアがある）。
        self._notices.run("schedule")

    def _applied(self, path: str, definition: dict[str, Any]) -> None:
        """申請が適用された。見本の Azure（権限、サブスクリプション、アドレスの予約）か、
        見本の Entra ID（チームのグループ）に映す。"""
        if path.startswith(_TEAMS):
            self._graph.applied(path.removeprefix(_TEAMS).removesuffix(".yaml"), definition)
        else:
            self._azure.apply(path, definition)
        self._forget()

    def _show(self, state: str) -> None:
        self._azure.state = state
        # 初期設定がまだなら、GitHub App も鍵もない。ほかの状態では、インストールまで済んでいる。
        ready = state != "setup"
        self.github.exists = self.github.installed = self.github.protected = ready
        tags = {"app_id": str(DemoGitHub.APP_ID), "slug": DemoGitHub.SLUG}
        self._vault.key = {"key": jwk(self.github.key), "tags": tags} if ready else None
        # 覚えている読み取り結果を捨てる。捨てないと、切り替えが 1 分ほど画面に出ない。
        self._forget()


def _json(body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)
