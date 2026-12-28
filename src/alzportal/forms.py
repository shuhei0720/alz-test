"""申請のフォームと、設定ファイルの読み書き。

申請の多くは、設定ファイルのうち、種類ごとに決まった項目だけを変える。変えるファイルは 3 種類。
払い出しの定義（config/landing-zones/<名前>.yaml）、チームの定義（config/teams/<名前>.yaml）、
基盤の設定（config/settings.yaml）。種まきで決める設定（config/platform.yaml）は、申請では変えない。
CI も、ポータルが出した PR が、これらのほかを変えていたら、通さない。
アカウントの作成は、ファイルを変えない（名前を、リポジトリに出さない）。フォームは、ここで決める。

- フォームは、CI が検証に使うスキーマ（schemas/*.schema.json）から作る（FR-PRT-03、FR-PRT-27）
- 申請の値を、いまの内容に重ねて、CI と同じ検証をする（alzkit.validate）
- 何が変わるかを、人が読める形にする
"""

from __future__ import annotations

import copy
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from alzkit import config, schema, services, validate
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzkit.problems import Problem
from alzportal import i18n
from alzportal.i18n import Language, t

SCHEMA = "landing-zone.schema.json"
PLATFORM_SCHEMA = "settings.schema.json"
TEAM_SCHEMA = "team.schema.json"
ACCOUNT = "account"
ACCOUNT_NAME = r"^(?!.*\.\.)[a-z0-9](?:[a-z0-9._-]{0,38}[a-z0-9])?$"
"""アカウントのサインインの名前の、@ の前。"""
PLATFORM_FILE = f"config/{config.SETTINGS_FILE}"
_FOLDER = "config/landing-zones/"
_TEAM_FOLDER = f"config/{config.TEAMS_DIR}/"
LOCALIZED = ("title", "description", "x-cost", "x-unavailable")
"""スキーマの項目のうち、言語ごとに書くもの。英語は、同じ項目の `x-en` に書く（ADR-0048）。"""


def header(target: str) -> str:
    """設定ファイルの先頭のコメント。リポジトリに書くので、日本語のまま（リポジトリの言語）。"""
    if target == "platform":
        return (
            "# 基盤全体の入力のうち、運用で変えるもの。ポータルの申請（「基盤の設定」、\n"
            "# 「基盤の構成」、「アドレスの予約と解放」）が、このファイルを書き換える。\n"
            "# コメントは残らない。\n"
            "# 項目の意味と制約は schemas/settings.schema.json にある。\n"
            "# 手で変えるときは、PR にする。検証: uv run alzkit validate --strict\n"
            "#\n"
            "# リポジトリを公開しているなら、ここに書いたメールアドレスは誰でも読める。\n\n"
        )
    if target == "team":
        return "# チームの定義。ポータルの申請で書いた。書き方: docs/design/DES-008-teams.md\n"
    return "# 払い出しの定義。ポータルの申請で書いた。書き方: docs/design/DES-006-vending.md\n"


@dataclass(frozen=True)
class Kind:
    key: str
    fields: tuple[str, ...]
    """定義のうち、この申請で変えられる項目。アカウントの申請では、フォームの項目。"""
    new: bool = False
    """新しい払い出しを作る申請か。"""
    platform: bool = False
    """払い出しの定義ではなく、基盤の設定（config/settings.yaml）を変える申請か。"""
    team: bool = False
    """払い出しの定義ではなく、チームの定義（config/teams/<名前>.yaml）を変える申請か。"""
    admin: bool = False
    """基盤管理者だけが出せる申請か。"""
    append: bool = False
    """一覧に足すだけの申請か。いまある項目は、フォームに出さず、変えることも消すこともできない。"""
    account: bool = False
    """チームに入る人のアカウントを作る申請か。PR にせず、承認のあと、ポータルが作る。"""
    service: str = ""
    """基盤が作るサービスのうち、この申請が扱うもの（ai か data）。ほかの申請では、空。"""

    @property
    def title(self) -> str:
        """申請の種類の呼び名（いまの言語）。PR の題には、日本語のものを使う。"""
        return _kind_texts()[self.key][0]

    @property
    def summary(self) -> str:
        """申請の種類の説明（いまの言語）。"""
        return _kind_texts()[self.key][1]

    @property
    def schema(self) -> str:
        return PLATFORM_SCHEMA if self.platform else TEAM_SCHEMA if self.team else SCHEMA

    @property
    def target(self) -> str:
        """申請の対象の種類。`landing_zone`（払い出し）、`team`（チーム）、`platform`（基盤）。"""
        return "platform" if self.platform else "team" if self.team else "landing_zone"


def _kind_texts() -> dict[str, tuple[str, str]]:
    """申請の種類ごとの、呼び名と説明（いまの言語）。"""
    return {
        "subscription": (
            t("サブスクリプションの払い出し", "Subscription vending"),
            t(
                "新しいシステムのために、サブスクリプションを用意する。",
                "Prepare a subscription for a new system.",
            ),
        ),
        "network": (
            t("VNet の払い出しと拡張", "VNet vending and expansion"),
            t("VNet を払い出す。サブネットを足す。", "Vend a VNet. Add subnets."),
        ),
        "data_service": (
            t("データの一式", "Data services"),
            t(
                "Microsoft Fabric の容量と、チームごとの場所（ワークスペース）を作る。取り込み、"
                "加工、保存、データウェアハウス、レポートを、すぐ始められる。"
                "会社で共有する 1 つにも、専用にもできる。共有のものがもうあるときは、"
                "「データを使う」を申請する。",
                "Create a Microsoft Fabric capacity and a place (workspace) for each team. "
                "Ingestion, transformation, storage, data warehouse and reports are ready to use. "
                "It can be the one shared by the company, or dedicated. If the shared one already "
                'exists, request "Use data" instead.',
            ),
        ),
        "databricks_service": (
            t("Databricks の一式", "Databricks service"),
            t(
                "Databricks のワークスペースと、チームごとのデータの場所、SQL の計算を作る。"
                "大きなデータの加工、機械学習、SQL での分析を、ノートブックでできる。"
                "会社で共有する 1 つにも、専用にもできる。共有のものがもうあるときは、"
                "「Databricks を使う」を申請する。",
                "Create a Databricks workspace, and a place for data and SQL compute for each "
                "team. Large-scale data processing, machine learning and SQL analysis can be done "
                "in notebooks. It can be the one shared by the company, or dedicated. If the "
                'shared one already exists, request "Use Databricks" instead.',
            ),
        ),
        "service": (
            t("AI の一式", "AI services"),
            t(
                "Microsoft Foundry（モデルとエージェント）、会話とファイルの保存先、検索、"
                "AI の入口、コンテナーの置き場を、払い出しの中に、すぐ使える形で作る。"
                "会社で共有する 1 つにも、専用にもできる。共有のものがもうあるときは、"
                "「AI を使う」を申請する。",
                "Create Microsoft Foundry (models and agents), stores for conversations and files, "
                "search, an AI gateway and a container registry in a landing zone, ready to use. "
                "It can be the one shared by the company, or dedicated. If the shared one already "
                'exists, request "Use AI" instead.',
            ),
        ),
        "access": (
            t("権限の付与", "Access grant"),
            t(
                "使う人を足す、外す、ロールを変える。",
                "Add or remove users, or change their roles.",
            ),
        ),
        "budget": (
            t("予算の変更", "Budget change"),
            t("月の予算を変える。", "Change the monthly budget."),
        ),
        "details": (
            t("表示名と責任者の変更", "Display name and owner change"),
            t(
                "ポータルでの表示名と、責任者（予算、Defender for Cloud、サービス正常性の"
                "通知の宛先）を変える。",
                "Change the display name in the portal and the owner (who receives the budget, "
                "Defender for Cloud and Service Health notifications).",
            ),
        ),
        "exemption": (
            t("ポリシーの適用除外", "Policy exemption"),
            t(
                "基盤のポリシーのうち、掛けないものを申請する。期限は付けても付けなくてもよい。",
                "Request platform policies that should not apply. An expiry date is optional.",
            ),
        ),
        "defender": (
            t("Defender for Cloud のプランの変更", "Defender for Cloud plan change"),
            t("有料のプランを、足す、外す。", "Add or remove paid plans."),
        ),
        "purchase": (
            t("予約の購入", "Reservation purchase"),
            t(
                "仮想マシン、データベース、Fabric、AI モデルのスループットなどの予約を買う。"
                "承認されると、そのまま買う。買ったものは取り消せない。",
                "Buy reservations for virtual machines, databases, Fabric, AI model throughput "
                "and more. Once approved, they are bought right away. Purchases cannot be "
                "cancelled.",
            ),
        ),
        "dns": (
            t("Private DNS ゾーンの作成", "Private DNS zone creation"),
            t(
                "社内だけで使う名前（例: shop.internal）の Private DNS ゾーンを作る。ゾーンは基盤が"
                "持ち、すべてのハブと、この払い出しの VNet にリンクする。作られたあとは、レコードを"
                "自由に登録できる。ゾーンを消すときは、基盤管理者に相談する。",
                "Create a Private DNS zone for names used only inside the organization (for "
                "example, shop.internal). The platform owns the zone and links it to every hub "
                "and to the VNets of this landing zone. Once it is created, you can add records "
                "freely. To delete a zone, ask a platform administrator.",
            ),
        ),
        "firewall": (
            t("ファイアウォールの穴あけ", "Firewall rules"),
            t(
                "この払い出しの VNet から外への通信（または、外から VNet への通信）を、"
                "Azure Firewall で通す。書いたものだけを通し、ほかは通さない。どのスポークにも効く"
                "共通ルールは、台帳で確かめられる。corp の払い出しで、ファイアウォールのある構成"
                "（production）で効く。",
                "Allow traffic from the VNets of this landing zone to the outside (or from the "
                "outside to the VNets) through Azure Firewall. Only what you write is allowed; "
                "everything else is blocked. The common rules that apply to every spoke are in "
                "the ledger. Takes effect for corp landing zones in a configuration with a "
                "firewall (production).",
            ),
        ),
        "retire": (
            t("サブスクリプションの廃止", "Subscription decommissioning"),
            t(
                "使い終えたサブスクリプションを、廃止用の場所へ移す。リソースは消えない。",
                "Move a subscription you no longer use to the place for decommissioned "
                "subscriptions. Resources are not deleted.",
            ),
        ),
        "team": (
            t("チームの作成", "Team creation"),
            t(
                "チーム（Entra ID のセキュリティグループ）を作る。払い出しの権限をチームに"
                "付けると、メンバー全員に効く。メンバーは、チームの管理者が、申請なしで足し引きする。",
                "Create a team (an Entra ID security group). Access given to the team on a "
                "landing zone applies to all its members. Team administrators add and remove "
                "members without a request.",
            ),
        ),
        "team_change": (
            t("チームの変更", "Team change"),
            t(
                "チームの表示名、説明、チームの管理者を変える。",
                "Change the display name, description and team administrators of a team.",
            ),
        ),
        "application": (
            t("アプリの登録", "App registration"),
            t(
                "チームのアプリの登録（Entra ID）を足す、変える。シークレットは作らず、"
                "GitHub Actions かマネージド ID で、アプリとして動く。",
                "Add or change the app registrations (Entra ID) of a team. No secrets are "
                "created; the app runs from GitHub Actions or a managed identity.",
            ),
        ),
        "team_data": (
            t("データを使う", "Use data"),
            t(
                "会社で共有するデータの一式（Microsoft Fabric）を、チームで使い始める。"
                "チーム専用のワークスペースができ、メンバーが、データを取り込み、加工し、"
                "レポートを作れる。",
                "Start using the shared data service (Microsoft Fabric) of the company as a team. "
                "The team gets its own workspace where members can bring in and transform data "
                "and build reports.",
            ),
        ),
        "team_databricks": (
            t("Databricks を使う", "Use Databricks"),
            t(
                "会社で共有する Databricks を、チームで使い始める。チーム専用のデータの場所と、"
                "SQL の計算ができ、メンバーが、ノートブックでデータを加工し、分析し、"
                "機械学習のモデルを作れる。",
                "Start using the shared Databricks service of the company as a team. The team gets "
                "its own place for data and its own SQL compute, and members can process and "
                "analyze data and build machine learning models in notebooks.",
            ),
        ),
        "team_ai": (
            t("AI を使う", "Use AI"),
            t(
                "会社で共有する AI を、チームで使い始める。チーム専用の場所ができ、メンバーが、"
                "モデルを試し、エージェントを作れる。アプリからモデルを呼べる。月の費用の上限を決める。",
                "Start using the shared AI service of the company as a team. The team gets its own "
                "place where members can try models and build agents, and its apps can call the "
                "models. You set a monthly cost limit.",
            ),
        ),
        ACCOUNT: (
            t("アカウントの作成", "Account creation"),
            t(
                "チームに入る人の、テナントのアカウントを作る。承認されると、申請した人が、はじめの"
                "パスワードを 1 回だけ受け取り、本人に渡す。",
                "Create a tenant account for a person who joins the team. Once approved, the "
                "requester receives the initial password once and passes it to that person.",
            ),
        ),
        "reservation": (
            t("アドレスの予約と解放", "Address reservation and release"),
            t(
                "Azure の外（事業所など）で使っている範囲を、VNet に割り当てないように予約する。"
                "予約を外す。",
                "Reserve ranges used outside Azure (offices and so on) so that they are not "
                "assigned to VNets. Release reservations.",
            ),
        ),
        "settings": (
            t("基盤の設定", "Platform settings"),
            t(
                "リージョンとアドレス空間、カスタムの Private DNS ゾーンの名前の末尾、予算、"
                "通知先、定期通知、エージェントの利用の上限、予約の購入の上限、払い出しで使える "
                "AI のモデル、共通タグを変える。リポジトリを公開しているなら、ここに書いた内容は、"
                "だれでも読める。",
                "Change regions and address spaces, the name suffixes of custom Private DNS "
                "zones, budgets, contacts, scheduled notifications, agent usage limits, the "
                "reservation purchase limit, the AI models landing zones may use, and common "
                "tags. If the repository is public, anyone can read what you write here.",
            ),
        ),
        "benchmark": (
            t("基盤全体の適用除外", "Platform-wide exemptions"),
            t(
                "Defender for Cloud の推奨事項（MCSB のポリシー）を、基盤のすべての"
                "サブスクリプションで除外する。払い出しごとに除外するときは、「ポリシーの適用除外」を"
                "使う。",
                "Exempt Defender for Cloud recommendations (MCSB policies) in every subscription "
                'of the platform. To exempt one landing zone, use "Policy exemption".',
            ),
        ),
        "firewall_common": (
            t("ファイアウォールの共通ルール", "Common firewall rules"),
            t(
                "すべてのスポークから通す通信（共通ルール）と、DNS Private Resolver の"
                "転送ルールを、足す、変える、消す。払い出しごとのルールは、その払い出しの申請で変える。",
                "Add, change or delete the traffic allowed from every spoke (common rules) and "
                "the forwarding rules of DNS Private Resolver. The rules of one landing zone are "
                "changed with a request for that landing zone.",
            ),
        ),
        "toggles": (
            t("基盤の構成", "Platform configuration"),
            t(
                "プロファイル（free、production）を選ぶ。部品を置くか、どの SKU にするか、"
                "どの機能を使うかを、項目ごとに変える。費用のかかる項目には、何に費用がかかるかが出る。",
                "Choose a profile (free, production). Change, item by item, whether a part is "
                "deployed, which SKU it uses and which features are used. Items that cost money "
                "show what the cost is for.",
            ),
        ),
    }


KINDS = [
    Kind(
        "subscription",
        (
            "display_name",
            "owner",
            "management_group",
            "subscription_id",
            "workload",
            "budget",
            "access",
            "networks",
            "services",
        ),
        new=True,
    ),
    Kind("network", ("networks",)),
    Kind("service", ("networks", "services"), service="ai"),
    Kind("data_service", ("services",), service="data"),
    Kind("databricks_service", ("services",), service="databricks"),
    Kind("access", ("access",)),
    Kind("budget", ("budget",)),
    Kind("details", ("display_name", "owner")),
    Kind("exemption", ("exemptions",)),
    Kind("defender", ("defender_plans",)),
    Kind("purchase", ("purchases",), append=True),
    Kind("dns", ("private_dns_zones",), append=True),
    Kind("firewall", ("firewall_rules",)),
    Kind("retire", ("decommissioned",)),
    Kind(
        "team",
        ("display_name", "description", "admins", "applications"),
        new=True,
        team=True,
    ),
    Kind("team_change", ("display_name", "description", "admins"), team=True),
    Kind("application", ("applications",), team=True),
    Kind("team_ai", ("ai",), team=True, service="ai"),
    Kind("team_data", ("data",), team=True, service="data"),
    Kind("team_databricks", ("databricks",), team=True, service="databricks"),
    Kind(ACCOUNT, ("display_name", "name"), team=True, account=True),
    Kind("reservation", ("reservations",), platform=True),
    # 種まきで決める項目（config/platform.yaml。テナント、基盤のサブスクリプション、リポジトリ、
    # 請求先など）は、申請では変えない。
    Kind(
        "settings",
        (
            "regions",
            "custom_dns_suffixes",
            "budgets",
            "contacts",
            "notifications",
            "agents",
            "purchases",
            "ai_models",
            "tags",
        ),
        platform=True,
        admin=True,
    ),
    Kind("benchmark", ("benchmark_exemptions",), platform=True, admin=True),
    Kind(
        "firewall_common",
        ("firewall_rules", "dns_forwarding_rules"),
        platform=True,
        admin=True,
    ),
    Kind("toggles", ("profile", "toggles"), platform=True, admin=True),
]


class Invalid(Exception):
    """申請の内容に、直すところがある。"""

    def __init__(self, problems: list[dict[str, str]]) -> None:
        super().__init__(t("申請の内容に問題があります", "The request has problems"))
        self.problems = problems
        """`location` は、フォームの中の位置（`/networks/japaneast/size` の形）。"""


@dataclass(frozen=True)
class Change:
    label: str
    """何が変わるか（「ネットワーク › japaneast › サブネット」の形）。"""
    before: str
    after: str


Definitions = Callable[[], Mapping[str, Mapping[str, Any]]]
"""チームの定義（config/teams/）か、払い出しの定義（config/landing-zones/）を返す関数。キーは名前。"""


class Forms:
    def __init__(
        self,
        repo: RepoPaths,
        platform: Platform,
        teams: Definitions | None = None,
        landing_zones: Definitions | None = None,
    ) -> None:
        self._repo = repo
        self._platform = platform
        # チームと払い出しは、`main` にあるもの。本物では、配布物の設定と同じ
        # （設定が変わると、配り直す）。
        self._teams: Definitions = teams or (lambda: config.read_teams(repo.config))
        self._landing_zones: Definitions = landing_zones or (
            lambda: config.read_landing_zones(repo.config)
        )
        schemas = schema.load_schemas(repo.schemas)
        self._by_language = {language: _forms_in(schemas, language) for language in i18n.LANGUAGES}
        self._profiles = {
            path.stem: config.read_yaml(path)
            for path in sorted((repo.config / "profiles").glob("*.yaml"))
        }

    @property
    def _schemas(self) -> dict[str, dict[str, Any]]:
        """スキーマ（いまの言語）。`x-en` は入っていない。"""
        return self._by_language[i18n.current()]

    @property
    def domain(self) -> str | None:
        """申請で作るアカウントのドメイン（基盤の設定の user_domain）。"""
        return self._platform.user_domain

    def schema(self, kind: Kind) -> dict[str, Any]:
        """この種類の申請のフォーム。スキーマから、変えられる項目だけを取り出す。"""
        if kind.account:
            return self._account_form()
        whole = self._schemas[kind.schema]
        properties = {name: copy.deepcopy(whole["properties"][name]) for name in kind.fields}
        required = [name for name in whole["required"] if name in kind.fields]
        if "networks" in properties:
            # リージョンは、基盤にあるものだけ。項目として並べる。
            network = properties["networks"].pop("additionalProperties")
            properties["networks"]["properties"] = {
                region: {**copy.deepcopy(network), "title": region}
                for region in self._platform.regions
            }
            properties["networks"]["additionalProperties"] = False
        if "toggles" in properties:
            # 画面には、プロファイルの値に、変えた項目を重ねたものを、すべて出す（`initial`）。
            # 出すときに、プロファイルの値と同じ項目を落とす（`merged`）。
            toggles = properties["toggles"]
            toggles["title"] = t("切り替え項目", "Toggles")
            toggles["description"] = t(
                "プロファイルの値が入っている。変えた項目だけが、プロファイルの値に替わる。",
                "Filled in with the values of the profile. Only the items you change replace the "
                "values of the profile.",
            )
            toggles["required"] = list(toggles["properties"])
            required.append("toggles")
            # プロファイルを選び直すと、画面が、そのプロファイルの値を入れ直す。
            properties["profile"]["x-presets"] = {
                name: {"toggles": profile["toggles"]} for name, profile in self._profiles.items()
            }
        if "services" in properties:
            offered = properties["services"]["properties"]
            if kind.service:
                # 1 つの申請では、1 つの一式だけを変える。
                offered = properties["services"]["properties"] = {
                    kind.service: offered[kind.service]
                }
            for service, node in offered.items():
                fields = node["properties"]
                self._offer_teams(fields["users"]["items"]["properties"]["team"])
                if reason := self._no_new_shared(service):
                    fields["shared"]["x-unavailable"] = reason
        if kind.team and kind.service and not self._shared(kind.service):
            properties[kind.service]["x-unavailable"] = _no_shared_yet(kind.service)
        if "access" in properties and (teams := self._teams()):
            # チームとアプリは、定義のあるものだけ。表示名を添える。
            fields = properties["access"]["items"]["properties"]
            self._offer_teams(fields["team"])
            applications = {
                f"{name}/{application['name']}": t(
                    f"{definition.get('display_name', name)} の "
                    f"{application.get('display_name', application['name'])}"
                    f"（{name}/{application['name']}）",
                    f"{definition.get('display_name', name)}: "
                    f"{application.get('display_name', application['name'])}"
                    f" ({name}/{application['name']})",
                )
                for name, definition in sorted(teams.items())
                for application in definition.get("applications", [])
            }
            if applications:
                fields["application"]["enum"] = sorted(applications)
                fields["application"]["x-labels"] = dict(sorted(applications.items()))
        if "purchases" in properties and not kind.platform:
            # リージョンは、基盤にあるものだけ。
            item = properties["purchases"]["items"]["properties"]
            item["location"]["enum"] = list(self._platform.regions)
            properties["purchases"]["title"] = t("買う予約", "Reservations to buy")
            properties["purchases"]["description"] = t(
                "新しく買う予約。いままでに買ったものは、ここには出ず、変えられない。"
                "出す前に「概算を出す」で、金額を確かめられる。",
                "New reservations to buy. Reservations bought before are not shown here and "
                "cannot be changed. Before you submit, you can check the amount with an estimate.",
            )
        if "private_dns_zones" in properties and kind.append:
            zones = properties["private_dns_zones"]
            suffixes = self._platform.custom_dns_suffixes
            zones["title"] = t("作るゾーン", "Zones to create")
            zones["description"] = (
                t(
                    f"新しく作るゾーンの名前。名前は、{'、'.join(suffixes)} のどれかの下にする"
                    f"（例: shop.{suffixes[0]}）。",
                    f"Names of the new zones. Each name must be under one of "
                    f"{', '.join(suffixes)} (for example, shop.{suffixes[0]}). ",
                )
                if suffixes
                else t(
                    "この基盤では、カスタムのゾーンを作れません（名前の末尾が決まっていません）。",
                    "Custom zones cannot be created on this platform (no name suffixes are set). ",
                )
            ) + t(
                "ほかの払い出しのゾーンや、基盤の共有のゾーンと重なる名前（同じ名前と、"
                "一方が他方の下にある名前）は使えない。いまあるゾーンは、ここには出ず、"
                "変えられない。",
                "Names that overlap the zones of other landing zones or the shared zones of "
                "the platform (the same name, or one name under the other) cannot be used. "
                "Existing zones are not shown here and cannot be changed.",
            )
        if kind.new:
            name = (
                {
                    "title": t("名前", "Name"),
                    "description": t(
                        "チームの名前。英小文字で始まる 3〜20 文字（英小文字、数字、"
                        "ハイフン）。グループの名前に使うので、後から変えられない。",
                        "Name of the team: 3 to 20 lowercase letters, digits and hyphens, "
                        "starting with a letter. It is used in the name of the group, so it "
                        "cannot be changed later.",
                    ),
                    "type": "string",
                    "pattern": config.TEAM_NAME,
                }
                if kind.team
                else {
                    "title": t("名前", "Name"),
                    "description": t(
                        "払い出しの名前。英小文字で始まる 3〜30 文字（英小文字、数字、"
                        "ハイフン）。リソースの名前に使うので、後から変えられない。",
                        "Name of the landing zone: 3 to 30 lowercase letters, digits and "
                        "hyphens, starting with a letter. It is used in the names of resources, "
                        "so it cannot be changed later.",
                    ),
                    "type": "string",
                    "pattern": config.LANDING_ZONE_NAME,
                }
            )
            properties = {"name": name, **properties}
            required = ["name", *required]
            if not kind.team and not self._platform.new_subscriptions:
                # 請求先を決めていない基盤では、サブスクリプションを新しく作れない。
                properties["subscription_id"]["description"] = t(
                    "使うサブスクリプションの ID。この基盤では、サブスクリプションを"
                    "新しく作れないので、先に用意したものを書く（請求先が決まっていないため。"
                    "基盤管理者が、手順書 OPS-004 のとおりに請求先を決めると、作れるようになる）。",
                    "ID of the subscription to use. This platform cannot create new "
                    "subscriptions, so write one prepared in advance (no billing scope is "
                    "chosen; new ones can be created once a platform administrator chooses "
                    "one as described in the runbook OPS-004).",
                )
                required.append("subscription_id")
        return {
            "type": "object",
            "additionalProperties": False,
            "required": required,
            "properties": properties,
        }

    def _offer_teams(self, field: dict[str, Any]) -> None:
        """チームを書く欄を、定義のあるチームから選ぶ欄にする。表示名を添える。"""
        if teams := self._teams():
            field["enum"] = sorted(teams)
            field["x-labels"] = {
                name: t(
                    f"{definition.get('display_name', name)}（{name}）",
                    f"{definition.get('display_name', name)} ({name})",
                )
                for name, definition in sorted(teams.items())
            }

    def _shared(self, service: str) -> str | None:
        """会社で共有する一式のある払い出しの名前。なければ None。`service` は、一式の種類。"""
        return services.shared(self._landing_zones(), service)

    def _no_new_shared(self, service: str) -> str | None:
        """会社で共有する一式を、新しく作れない理由。作れるなら None。"""
        if owner := self._shared(service):
            return {
                "ai": t(
                    f"会社で共有する AI は、もう払い出し {owner} にあります。使うときは、申請"
                    "「AI を使う」を出してください。",
                    f"The landing zone {owner} already has the shared AI service. To use it, "
                    'submit the request "Use AI".',
                ),
                "data": t(
                    f"会社で共有するデータの一式は、もう払い出し {owner} にあります。使うときは、"
                    "申請「データを使う」を出してください。",
                    f"The landing zone {owner} already has the shared data service. To use it, "
                    'submit the request "Use data".',
                ),
                "databricks": t(
                    f"会社で共有する Databricks は、もう払い出し {owner} にあります。使うときは、"
                    "申請「Databricks を使う」を出してください。",
                    f"The landing zone {owner} already has the shared Databricks service. To use "
                    'it, submit the request "Use Databricks".',
                ),
            }[service]
        if service == "ai" and not self._platform.toggles["firewall"]:
            return t(
                "ファイアウォールのない構成では、ほかの払い出しから届かないので、共有にできません"
                "（専用のものは作れます）。",
                "Without a firewall, other landing zones cannot reach it, so it cannot be shared "
                "(a dedicated one can be created).",
            )
        return None

    def accepted(self, kind: Kind, value: Any) -> dict[str, Any]:
        """フォームから届いた値を、確かめて返す。直すところがあれば Invalid。"""
        form = self.schema(kind)
        value = _pruned(value) if isinstance(value, dict) else {}
        # 空の一覧は、「なし」に意味がある項目（有料のプラン）でだけ残す。
        # ほかは、書かなかったことにする。
        value = {
            name: item
            for name, item in value.items()
            if item != [] or not form["properties"].get(name, {}).get("minItems")
        }
        if "toggles" in kind.fields:
            # 切っておいた項目（しない、なし）は、送られてこない。
            sent = value.get("toggles", {})
            empty = {"boolean": False, "array": []}
            defined = form["properties"]["toggles"]["properties"]
            value["toggles"] = {
                key: sent[key] if key in sent else empty[node.get("type")]
                for key, node in defined.items()
                if key in sent or node.get("type") in empty
            }
        problems = _form_problems(form, value)
        if problems:
            raise Invalid(problems)
        return value

    def initial(self, kind: Kind, current: Mapping[str, Any]) -> dict[str, Any]:
        """フォームに、はじめに入れておく値。いまの内容の、この申請で変えられる項目。"""
        value = {name: current[name] for name in kind.fields if name in current and not kind.append}
        if "toggles" in kind.fields:
            value["toggles"] = self.effective(current)
        # サービスの申請は、はじめから、書く欄を開いておく。
        if kind.service and not kind.team:
            value["services"] = {kind.service: value.get("services", {}).get(kind.service, {})}
        elif kind.service and self._shared(kind.service):
            value.setdefault(kind.service, {} if kind.service == "ai" else True)
        return value

    def merged(self, kind: Kind, current: dict[str, Any], value: dict[str, Any]) -> dict[str, Any]:
        """いまの内容の、この申請で変えられる項目だけを、申請の値に置き換える。"""
        if "toggles" in value:
            # 書くのは、プロファイルの値から変えた項目だけ。
            preset = self._profiles[value["profile"]]["toggles"]
            changed = {key: item for key, item in value["toggles"].items() if preset[key] != item}
            value = {name: item for name, item in value.items() if name != "toggles"}
            if changed:
                value["toggles"] = changed
        definition = {name: item for name, item in current.items() if name not in kind.fields}
        if kind.service and not kind.team:
            # ほかの一式は、そのまま残す。
            kept = {
                service: item
                for service, item in current.get("services", {}).items()
                if service != kind.service
            }
            if chosen := {**kept, **value.get("services", {})}:
                value = {**value, "services": chosen}
        if kind.append:
            # いまある項目のあとに、足す。
            value = {
                name: items
                for name in kind.fields
                if (items := [*current.get(name, []), *value.get(name, [])])
            }
        definition.update({name: value[name] for name in kind.fields if name in value})
        if kind.platform:
            # 基盤の設定では、空の一覧（予約がない）は、書かないのと同じ。
            definition = {name: item for name, item in definition.items() if item != []}
        order = list(self._schemas[kind.schema]["properties"])
        return dict(sorted(definition.items(), key=lambda item: order.index(item[0])))

    def problems(
        self,
        kind: Kind,
        name: str,
        definition: dict[str, Any],
        current: Mapping[str, Any] | None = None,
    ) -> list[dict[str, str]]:
        """CI と同じ検証。配布物に入っている設定に、この内容を置いて、確かめる。

        足すだけの申請では、位置を、フォームの中の位置（足す分だけの並び）に直す。
        """
        source = path(kind, name)
        found = self._validated(kind, source, definition)
        if current:
            # いまの内容にもとからある誤り（見本の仮のメールアドレスなど）は、この内容が起こした
            # ものではない。本物の `main` は CI を厳しく通っているので、ここでは何も除かれない。
            before = {_key(problem) for problem in self._validated(kind, source, current)}
            found = [problem for problem in found if _key(problem) not in before]
        # ここで見つかる問題は、この内容が起こしたもの。
        # ほかのファイルで見つかった問題（サブスクリプションの重なり、なくしたリージョンを
        # 使っている払い出しなど）には、ファイルの名前を付ける。
        # 基盤の設定は、設定のどのファイルにも響く。払い出しの定義は、払い出しどうしだけ。
        # チームの定義は、払い出しの定義の `access` にも響く。
        scope = _FOLDER if kind.target == "landing_zone" else "config/"
        language = i18n.current()
        problems = [
            {"location": problem.location, "message": problem.message_in(language)}
            if problem.source == source
            else {"location": "", "message": f"{problem.source}: {problem.message_in(language)}"}
            for problem in found
            if problem.level == "error" and problem.source.startswith(scope)
        ]
        if kind.append:
            offsets = {field: len((current or {}).get(field, [])) for field in kind.fields}
            problems = [
                {**problem, "location": _shifted(problem["location"], offsets)}
                for problem in problems
            ]
        return problems

    def _validated(self, kind: Kind, source: str, definition: Mapping[str, Any]) -> list[Problem]:
        """配布物に入っている設定に、この内容を置いて、CI と同じく確かめる。"""
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            shutil.copytree(self._repo.config, root / "config")
            shutil.copytree(self._repo.schemas, root / "schemas")
            # チームと払い出しは、互いを指す。どちらも、`main` にあるもの。
            for target, definitions in (
                (_TEAM_FOLDER, self._teams()),
                (_FOLDER, self._landing_zones()),
            ):
                folder = root / target
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir()
                for name, found in definitions.items():
                    (folder / f"{name}.yaml").write_text(
                        yaml.safe_dump(dict(found), allow_unicode=True), encoding="utf-8"
                    )
            (root / source).write_text(self.render(kind, definition), encoding="utf-8")
            # CI と同じく、厳しく確かめる（仮のメールアドレスなども、誤りにする）。
            return validate.validate_config(RepoPaths(root), strict=True)

    def render(self, kind: Kind, definition: Mapping[str, Any]) -> str:
        """設定を、ファイルの中身にする。"""
        return header(kind.target) + yaml.safe_dump(
            dict(definition), allow_unicode=True, sort_keys=False, width=1000
        )

    def changes(
        self, kind: Kind, before: Mapping[str, Any] | None, after: Mapping[str, Any]
    ) -> list[Change]:
        """この申請で、何が変わるか。"""
        if kind.account:
            # 作る人。サインインの名前は、ドメインまで付けたもの。
            titles = {
                "display_name": t("表示名", "Display name"),
                "upn": t("サインインの名前", "Sign-in name"),
                "email": t("メールアドレス", "Email address"),
            }
            nodes = {name: {"title": title} for name, title in titles.items() if name in after}
            return _changes(nodes, dict.fromkeys(nodes), {name: after[name] for name in nodes})
        schemas = {name: self._schemas[kind.schema]["properties"][name] for name in kind.fields}
        if "toggles" in kind.fields:
            # 変えた項目の書き方（プロファイルとの差）ではなく、どの値になるかで比べる。
            schemas["toggles"] = {**schemas["toggles"], "title": t("切り替え項目", "Toggles")}
            before = before and {**before, "toggles": self.effective(before)}
            after = {**after, "toggles": self.effective(after)}
        return _changes(
            schemas,
            {name: (before or {}).get(name) for name in kind.fields},
            {name: after.get(name) for name in kind.fields},
        )

    def _account_form(self) -> dict[str, Any]:
        """アカウントの作成のフォーム。"""
        properties = {
            "display_name": {
                "title": t("表示名", "Display name"),
                "description": t(
                    "その人の名前（例: 山田 太郎）。",
                    "The name of the person (for example, Taro Yamada).",
                ),
                "type": "string",
                "minLength": 1,
                "maxLength": 64,
            },
            "name": {
                "title": t("サインインの名前", "Sign-in name"),
                "description": t(
                    "@ の前。英小文字と数字（間に、ピリオド、ハイフン、"
                    "アンダースコア）で 1〜40 文字。サインインの名前は "
                    f"<これ>@{self.domain or '（ドメイン）'} になり、後から変えられない。",
                    "The part before @: 1 to 40 lowercase letters and digits (with periods, "
                    "hyphens and underscores in between). The sign-in name becomes "
                    f"<this>@{self.domain or '(domain)'} and cannot be changed later.",
                ),
                "type": "string",
                "pattern": ACCOUNT_NAME,
            },
        }
        return {
            "type": "object",
            "additionalProperties": False,
            "required": list(properties),
            "properties": properties,
        }

    def effective(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        """この設定で決まる、切り替え項目の値。"""
        return config.effective_toggles(self._profiles[settings["profile"]], settings)

    def lock_days(self, settings: Mapping[str, Any]) -> int | None:
        """この設定でデプロイすると、ログの書き出し先が消せなくなる日数。ロックしないなら None。"""
        export = config.load_logging(self._repo.config).immutable_export
        locks = self.effective(settings)["log_immutable_export"] and export.locked
        return export.retention_days if locks else None


def _no_shared_yet(service: str) -> str:
    """会社で共有する一式がまだないので、使い始められない、という文。"""
    return {
        "ai": t(
            "会社で共有する AI が、まだありません。基盤管理者に相談してください"
            "（申請「AI の一式」で、「会社で共有する」を付けて作ります）。",
            "The company has no shared AI service yet. Ask a platform administrator (it is "
            'created with the request "AI services", with "Shared in the company" on).',
        ),
        "data": t(
            "会社で共有するデータの一式が、まだありません。基盤管理者に相談してください"
            "（申請「データの一式」で、「会社で共有する」を付けて作ります）。",
            "The company has no shared data service yet. Ask a platform administrator (it is "
            'created with the request "Data services", with "Shared in the company" on).',
        ),
        "databricks": t(
            "会社で共有する Databricks が、まだありません。基盤管理者に相談してください"
            "（申請「Databricks の一式」で、「会社で共有する」を付けて作ります）。",
            "The company has no shared Databricks service yet. Ask a platform administrator (it is "
            'created with the request "Databricks service", with "Shared in the company" on).',
        ),
    }[service]


def path(kind: Kind, name: str) -> str:
    """申請が変えるファイルの、リポジトリの中での場所。"""
    if kind.platform:
        return PLATFORM_FILE
    return f"{_TEAM_FOLDER if kind.team else _FOLDER}{name}.yaml"


def _shifted(location: str, offsets: Mapping[str, int]) -> str:
    """定義の中の位置を、足す分だけを並べたフォームの中の位置にする。前からある項目は、一覧の位置。"""
    found = re.fullmatch(r"/([a-z_]+)/(\d+)(/.*)?", location)
    if not found or found[1] not in offsets:
        return location
    index = int(found[2]) - offsets[found[1]]
    return f"/{found[1]}" if index < 0 else f"/{found[1]}/{index}{found[3] or ''}"


def _messages() -> dict[str, str]:
    """フォームの検査で見つけた問題の、画面に出す文。画面も同じことを先に確かめるので、ふつうは出ない。"""
    wrong = t("形が合っていません", "The format is not valid")
    return {
        "pattern": wrong,
        "type": wrong,
        "enum": t("選べない値です", "This value cannot be chosen"),
        "minimum": t("小さすぎます", "Too small"),
        "maximum": t("大きすぎます", "Too large"),
        "minLength": t("短すぎます", "Too short"),
        "maxLength": t("長すぎます", "Too long"),
        "exclusiveMinimum": t("小さすぎます", "Too small"),
        "exclusiveMaximum": t("大きすぎます", "Too large"),
        "minItems": t("1 つ以上、入れてください", "Enter at least one"),
        "maxItems": t("多すぎます", "Too many"),
        "minProperties": t("1 つ以上、入れてください", "Enter at least one"),
        "maxProperties": t("多すぎます", "Too many"),
        "propertyNames": t("名前の形が合っていません", "A name is not valid"),
        "const": t("選べない値です", "This value cannot be chosen"),
        "uniqueItems": t("同じものが重なっています", "Contains duplicates"),
        "additionalProperties": t(
            "ここに書けない項目があります", "Contains an item not allowed here"
        ),
    }


def _key(problem: Problem) -> tuple[str, str, str]:
    return (problem.source, problem.location, problem.message)


def _form_problems(form: Mapping[str, Any], value: Any) -> list[dict[str, str]]:
    problems = []
    for error in Draft202012Validator(form).iter_errors(value):
        location = "".join(f"/{part}" for part in error.absolute_path)
        if error.validator == "oneOf":
            # どれか 1 つだけを書く項目（チームかアプリか相手の ID か、GitHub かマネージド ID か）。
            titles = error.schema.get("properties", {})
            names = [
                [titles.get(name, {}).get("title", name) for name in choice["required"]]
                for choice in error.validator_value
            ]
            problems.append({"location": location, "message": _one_of(names)})
        elif error.validator == "not" and set(error.validator_value) == {"required"}:
            # 書いてはいけない項目（リージョンを書かない種類の、リージョン）。
            problems += [
                {
                    "location": f"{location}/{name}",
                    "message": t("この種類では、書けません", "Not allowed for this type"),
                }
                for name in error.validator_value["required"]
            ]
        elif error.validator in ("required", "dependentRequired"):
            # 抜けている項目ごとに、その項目の位置で知らせる。
            wanted = error.validator_value
            if isinstance(wanted, dict):
                wanted = [
                    name for key, names in wanted.items() if key in error.instance for name in names
                ]
            problems += [
                {"location": f"{location}/{name}", "message": t("入力が要ります", "Required")}
                for name in wanted
                if name not in error.instance
            ]
        else:
            # 知らない種類は、決まった文にする（検査の部品の文は英語で、入力の中身も入る）。
            message = _messages().get(str(error.validator), _messages()["type"])
            problems.append({"location": location, "message": message})
    # 抜けている項目が N 個あると、検査の部品は N 個の問題を返す。どれも同じ項目の一覧を持つ。
    return list({(found["location"], found["message"]): found for found in problems}.values())


def _one_of(choices: list[list[str]]) -> str:
    """どれか 1 つだけを書く項目の問題。`choices` は、選び方ごとの、書く項目の名前。"""
    english = [" and ".join(f'"{name}"' for name in names) for names in choices]
    if len(choices) == 2:
        return t(
            "か、".join("と".join(f"「{name}」" for name in names) for names in choices)
            + "の、どちらか一方を書いてください",
            f"Write either {english[0]} or {english[1]}, not both",
        )
    return t(
        "か、".join("と".join(f"「{name}」" for name in names) for names in choices)
        + "の、どれか 1 つを書いてください",
        f"Write only one of {', '.join(english[:-1])}, or {english[-1]}",
    )


def localized(node: Any, language: Language | None = None) -> Any:
    """画面に送るスキーマ（ADR-0048）。

    英語では、項目名と説明と費用（`LOCALIZED`）を、同じ項目の `x-en` のものに置き換える。
    `x-en` にないものは、日本語のまま。`x-en` は、どちらの言語でも取り除く（画面には送らない）。
    """
    language = language or i18n.current()
    if isinstance(node, list):
        return [localized(item, language) for item in node]
    if not isinstance(node, dict):
        return node
    found = {key: localized(value, language) for key, value in node.items() if key != "x-en"}
    english = node.get("x-en")
    if language == "en" and isinstance(english, dict):
        found.update(
            {
                key: english[key]
                for key in LOCALIZED
                if isinstance(english.get(key), str) and isinstance(node.get(key, ""), str)
            }
        )
    return found


def _forms_in(
    schemas: Mapping[str, Mapping[str, Any]], language: Language
) -> dict[str, dict[str, Any]]:
    """フォームのもとにするスキーマ（その言語）。

    英語（`x-en`）を置き換えてから、参照をたどる。参照の先と、参照する側（`$ref` の隣）で
    項目名を書き替えていても、それぞれの言語のものになる。
    """
    found = {file: localized(node, language) for file, node in schemas.items()}
    return {name: _resolved(found, name) for name in (SCHEMA, PLATFORM_SCHEMA, TEAM_SCHEMA)}


def _resolved(schemas: Mapping[str, Mapping[str, Any]], name: str) -> dict[str, Any]:
    """スキーマの、ほかの場所への参照（$ref）を、中身に置き換える。画面は、参照をたどらない。"""

    def resolve(node: Any, home: str) -> Any:
        if isinstance(node, list):
            return [resolve(item, home) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            file, _, pointer = node["$ref"].partition("#")
            target: Any = schemas[file or home]
            for part in filter(None, pointer.strip("/").split("/")):
                target = target[part]
            rest = {key: value for key, value in node.items() if key != "$ref"}
            return {**resolve(target, file or home), **resolve(rest, home)}
        return {key: resolve(value, home) for key, value in node.items() if key != "$defs"}

    found: dict[str, Any] = resolve(schemas[name], name)
    return found


def _pruned(value: Any) -> Any:
    """空のまま送られた欄（空文字、空白だけ、空の一覧、空のまとまり）を、書かなかったことにする。

    いちばん上の項目の、空の一覧は残す（残すかどうかは、項目ごとに、呼び出した側が決める）。
    """

    def prune(node: Any) -> Any:
        if isinstance(node, dict):
            items = {key: prune(item) for key, item in node.items()}
            return {key: item for key, item in items.items() if item not in (None, "", [], {})}
        if isinstance(node, list):
            return [prune(item) for item in node]
        # 前後の空白と改行は、落とす。スキーマのパターン（^…$）は、末尾の改行を通してしまう。
        return node.strip() if isinstance(node, str) else node

    # 「しない」（false）は、書かないのと同じ。
    return {
        key: item
        for key, item in ((key, prune(item)) for key, item in value.items())
        if item not in (None, "", {}) and item is not False
    }


def _changes(schemas: Mapping[str, Any], before: Any, after: Any, label: str = "") -> list[Change]:
    """変わるところを、人が読める形にする。`schemas` は、項目ごとのスキーマ。"""
    found: list[Change] = []
    for name in schemas:
        node = schemas[name]
        title = f"{label} › {node.get('title', name)}" if label else node.get("title", name)
        old, new = (before or {}).get(name), (after or {}).get(name)
        if old == new:
            continue
        nested = node.get("properties", {})
        each = node.get("additionalProperties")
        if nested or isinstance(each, dict):
            # 決まった項目と、名前から値への対応（リージョン、タグ）。対応は、名前ごとに比べる。
            names = dict.fromkeys([*(old or {}), *(new or {})]) if isinstance(each, dict) else {}
            named = {key: {**each, "title": key} for key in names if key not in nested}
            found += _changes({**nested, **named}, old, new, title)
        elif isinstance(old, list) or isinstance(new, list):
            removed = [item for item in old or [] if item not in (new or [])]
            added = [item for item in new or [] if item not in (old or [])]
            found += [Change(title, _text(item, node), "") for item in removed]
            found += [Change(title, "", _text(item, node)) for item in added]
            if not removed and not added:
                # 「書かない（既定に従う）」と「空（なし）」の違い。
                found.append(Change(title, _text(old, node), _text(new, node)))
        else:
            found.append(Change(title, _text(old, node), _text(new, node)))
    return found


def _text(value: Any, node: Mapping[str, Any]) -> str:
    """値を、1 行の文にする。まとまりは、「名前: 値」を並べる。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        properties = node.get("items", node).get("properties", {})
        return t("、", ", ").join(
            f"{properties.get(key, {}).get('title', key)}: {_text(item, properties.get(key, {}))}"
            for key, item in value.items()
        )
    if isinstance(value, list):
        return t("、", ", ").join(_text(item, node.get("items", {})) for item in value) or t(
            "なし", "None"
        )
    if isinstance(value, bool):
        return t("する", "Yes") if value else t("しない", "No")
    return str(value)
