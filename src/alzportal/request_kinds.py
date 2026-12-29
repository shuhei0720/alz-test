"""申請の種類。種類ごとに、変えられる項目、対象、出せる人、呼び名を決める。"""

from __future__ import annotations

from dataclasses import dataclass

from alzportal.i18n import t

SCHEMA = "landing-zone.schema.json"
PLATFORM_SCHEMA = "settings.schema.json"
TEAM_SCHEMA = "team.schema.json"
ACCOUNT = "account"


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
