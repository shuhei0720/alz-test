"""基盤設定の読み込み。Terraform の modules/config と同じ値を返す。

基盤全体の入力は、2 つのファイルに分かれている。種まきで決めるもの（`platform.yaml`）と、
運用で変えるもの（`settings.yaml`。ポータルの申請が書き換える）。
切り替え項目の値は、`settings.yaml` の `profile` が指すプロファイルで決まる。
`settings.yaml` の `toggles` に書いた項目だけは、プロファイルの値に替わる（ADR-0035）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

TOGGLES_SCHEMA = "toggles.schema.json"
PLATFORM_FILE = "platform.yaml"
"""種まきで決める設定。テナント、サブスクリプション、リポジトリなど。"""
SETTINGS_FILE = "settings.yaml"
"""運用で変える設定。リージョン、予算、通知先、定期通知、共通タグ、アドレスの予約、基盤の構成。"""
SEED_FILE = "seed.yaml"
"""種まきの結果。種まきが書く。"""


class _Loader(yaml.SafeLoader):
    """日付を、書いたとおりの文字列で読む（既定では日付の型になり、スキーマの「文字列」に合わない）。"""


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def parse_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_Loader)


def read_yaml(path: Path) -> Any:
    return parse_yaml(path.read_text(encoding="utf-8"))


def read_toggle_definitions(schemas_dir: Path) -> dict[str, Any]:
    """切り替え項目の定義（キー、題名、説明、取れる値）。スキーマから読む。"""
    schema = json.loads((schemas_dir / TOGGLES_SCHEMA).read_text(encoding="utf-8"))
    return schema["properties"]


# 選べるリージョン（主リージョン → 2 つ目にできるリージョン）。
# ここに書くのは、初期設定、基盤のデプロイ、削除を、実物で通した組だけ。
# Azure が断る理由（提供していないサービス、ゾーンの制限）は、リージョンごとに違い、
# plan では分からない。
# 足すときは、その組で通してから（MAINTAINING.md）。
VERIFIED_REGIONS: Mapping[str, str] = {"japaneast": "japanwest"}


@dataclass(frozen=True)
class Region:
    name: str
    role: str
    short_name: str
    address_space: str
    """このリージョンの VNet に割り当てるアドレスの範囲（CIDR）。"""


@dataclass(frozen=True)
class GitHubRepository:
    owner: str
    owner_id: int
    repository: str
    repository_id: int
    owner_type: str = "User"
    """所有者の種類。User（個人）か Organization（組織）。"""


@dataclass(frozen=True)
class Notifications:
    """定期通知の設定（config/settings.yaml の notifications）。"""

    frequency: str
    """weekly（毎週月曜）か daily（毎日）。"""
    policies: Sequence[str]
    """非準拠を知らせるポリシーの割り当て。`<管理グループ>/<割り当ての名前>`。"""
    email: bool
    """お知らせと同じ内容を、メールでも送るか。"""

    @property
    def schedule(self) -> str:
        """ジョブを動かす時刻（協定世界時の cron）。日本時間の朝 8 時すぎ。週 1 回なら月曜。"""
        return "17 23 * * *" if self.frequency == "daily" else "17 23 * * 0"


@dataclass(frozen=True)
class AgentLimits:
    """基盤管理者ではない利用者ごとの、エージェントの利用の上限（config/settings.yaml の agents）。

    使った量は、トークン数をモデルの単価で円に換算して数える。短い枠と週の枠の 2 つがあり、
    それぞれ、枠の外で最初に質問したときから数え、決めた時間がたつと 0 に戻る。
    """

    window_hours: int
    window_yen: int
    weekly_yen: int


@dataclass(frozen=True)
class PurchaseLimit:
    """1 回の申請で新しく買う予約の、合計の上限（config/settings.yaml の purchases）。"""

    currency: str
    """請求の通貨（ISO 4217）。"""
    limit: int
    """総額（期間の全体）の合計の上限。単位は `currency`。"""


@dataclass(frozen=True)
class AiModels:
    """払い出したサブスクリプションで、Foundry に置いてよいモデル。

    config/settings.yaml の ai_models。両方とも空なら、制限しない。
    """

    publishers: Sequence[str] = ()
    """モデルの発行元の名前。"""
    assets: Sequence[str] = ()
    """モデルの ID（前方一致）。"""


@dataclass(frozen=True)
class Platform:
    root_id: str
    root_display_name: str
    tenant_id: str
    profile: str
    subscriptions: Mapping[str, str]
    control_plane_subscription_id: str
    github: GitHubRepository
    regions: Mapping[str, Region]
    toggles: Mapping[str, Any]
    reservations: Sequence[Mapping[str, str]]
    """アドレスの予約（Azure の外で使っている範囲）。`name`、`prefix`、`description`。"""
    budgets: Mapping[str, int]
    """基盤用サブスクリプションごとの、1 か月の予算（請求の通貨）。"""
    new_subscriptions: bool
    """払い出しで、サブスクリプションを新しく作れるか。請求先は、種まきが Azure に控える。"""
    user_domain: str | None
    """ポータルの申請で作るアカウントのドメイン（サインインの名前の @ のあと）。なければ None。"""
    contacts: Mapping[str, list[str]]
    notifications: Notifications
    agent_limits: AgentLimits
    purchase_limit: PurchaseLimit
    tags: Mapping[str, str]
    custom_dns_suffixes: Sequence[str]
    """カスタムの Private DNS ゾーンを作ってよい名前の末尾。

    なければ空（カスタムのゾーンは作れない）。
    """
    firewall_rules: Sequence[Mapping[str, Any]] = ()
    """ファイアウォールの共通ルール（schemas/firewall-rules.schema.json の形）。"""
    dns_forwarding_rules: Sequence[Mapping[str, Any]] = ()
    """DNS Private Resolver の転送ルール。`name`、`domain`、`servers`。"""
    ai_models: AiModels = AiModels()
    control_plane_budget: int | None = None
    """常設部分のサブスクリプションの、1 か月の予算（請求の通貨）。なければ None（作らない）。"""

    @property
    def primary_region(self) -> Region:
        primaries = [region for region in self.regions.values() if region.role == "primary"]
        if len(primaries) != 1:
            raise ValueError(f"primary のリージョンが {len(primaries)} 個あります")
        return primaries[0]


def resolve(platform: Mapping[str, Any], profile: Mapping[str, Any]) -> Platform:
    """検証済みの設定（2 つのファイルを合わせたもの）とプロファイルから `Platform` を作る。"""
    regions = {
        name: Region(
            name=name,
            role=region["role"],
            short_name=region["short_name"],
            address_space=region["address_space"],
        )
        for name, region in platform["regions"].items()
    }
    return Platform(
        root_id=platform["root_id"],
        root_display_name=platform["root_display_name"],
        tenant_id=platform["tenant_id"],
        profile=platform["profile"],
        subscriptions=dict(platform["subscriptions"]),
        control_plane_subscription_id=platform["control_plane"]["subscription_id"],
        github=GitHubRepository(**platform["github"]),
        regions=regions,
        toggles=effective_toggles(profile, platform),
        reservations=[dict(item) for item in platform.get("reservations", [])],
        budgets={
            name: amount for name, amount in platform["budgets"].items() if name != "control_plane"
        },
        new_subscriptions=platform.get("new_subscriptions", False),
        user_domain=platform.get("user_domain"),
        contacts={name: list(emails) for name, emails in platform["contacts"].items()},
        notifications=Notifications(
            frequency=platform["notifications"]["frequency"],
            policies=list(platform["notifications"].get("policies", [])),
            email=platform["notifications"]["email"],
        ),
        agent_limits=AgentLimits(**platform["agents"]),
        purchase_limit=PurchaseLimit(**platform["purchases"]),
        tags=dict(platform["tags"]),
        custom_dns_suffixes=list(platform.get("custom_dns_suffixes", [])),
        firewall_rules=[dict(item) for item in platform.get("firewall_rules", [])],
        dns_forwarding_rules=[dict(item) for item in platform.get("dns_forwarding_rules", [])],
        ai_models=AiModels(
            publishers=list(platform.get("ai_models", {}).get("publishers", [])),
            assets=list(platform.get("ai_models", {}).get("assets", [])),
        ),
        control_plane_budget=platform["budgets"].get("control_plane"),
    )


def effective_toggles(profile: Mapping[str, Any], settings: Mapping[str, Any]) -> dict[str, Any]:
    """切り替え項目の値。プロファイルの値に、基盤の設定（`toggles`）で変えた項目を重ねる。"""
    return {**profile["toggles"], **settings.get("toggles", {})}


def load(config_dir: Path, profile: str | None = None) -> Platform:
    """`config_dir` の設定を読む。検証は `alzkit.validate` が行う。

    `profile` を渡すと、基盤の設定で選んだプロファイルと、変えた切り替え項目によらず、
    そのプロファイルのままで読む（見本と、テストの前提をそろえるとき）。
    """
    platform = read_yaml(config_dir / PLATFORM_FILE) | read_yaml(config_dir / SETTINGS_FILE)
    if profile is not None:
        platform = {key: value for key, value in platform.items() if key != "toggles"}
        platform["profile"] = profile
    chosen = read_yaml(config_dir / "profiles" / f"{platform['profile']}.yaml")
    return resolve(platform, chosen)


LANDING_ZONE_NAME = r"^[a-z][a-z0-9-]{1,28}[a-z0-9]$"


def read_landing_zone_files(config_dir: Path) -> dict[str, dict[str, Any]]:
    """払い出しの定義のファイル（config/landing-zones/<名前>.yaml）。取り消したものも含む。"""
    directory = config_dir / "landing-zones"
    return {path.stem: read_yaml(path) for path in sorted(directory.glob("*.yaml"))}


def read_landing_zones(config_dir: Path) -> dict[str, dict[str, Any]]:
    """払い出しの定義。キーは払い出しの名前。取り消したもの（removed: true）は入らない。

    検証は `alzkit.validate` が行う。Terraform の modules/config の landing_zones と同じ値。
    """
    return {
        name: definition
        for name, definition in read_landing_zone_files(config_dir).items()
        if not definition.get("removed", False)
    }


TEAM_NAME = r"^[a-z][a-z0-9-]{1,18}[a-z0-9]$"
TEAMS_DIR = "teams"


def read_teams(config_dir: Path) -> dict[str, dict[str, Any]]:
    """チームの定義（config/teams/<名前>.yaml）。キーはチームの名前。

    検証は `alzkit.validate` が行う。Terraform の modules/config の teams と同じ値。
    """
    directory = config_dir / TEAMS_DIR
    return {path.stem: read_yaml(path) for path in sorted(directory.glob("*.yaml"))}


def load_policy_roles(config_dir: Path) -> dict[str, str]:
    """ポリシーのマネージド ID に割り当ててよいロール。ID から名前への対応。"""
    data = read_yaml(config_dir / "policy-roles.yaml")
    return {role["id"]: role["name"] for role in data["roles"]}


@dataclass(frozen=True)
class PolicyGate:
    """切り替え項目が有効なときだけ割り当てるポリシー。"""

    toggle: str
    equals: str | bool
    """項目がこの値のときに割り当てる。"""
    assignments: tuple[str, ...]

    def is_open(self, toggles: Mapping[str, Any]) -> bool:
        return toggles[self.toggle] == self.equals


def load_policy_gates(config_dir: Path) -> list[PolicyGate]:
    """`config/policy.yaml` の gated_assignments。"""
    data = read_yaml(config_dir / "policy.yaml")
    return [
        PolicyGate(
            toggle=gate["toggle"],
            equals=gate.get("equals", True),
            assignments=tuple(gate["assignments"]),
        )
        for gate in data["gated_assignments"]
    ]


def load_removed_policy_assignments(config_dir: Path) -> list[str]:
    """`config/policy.yaml` の removed_assignments。この基盤では使わないポリシー。"""
    data = read_yaml(config_dir / "policy.yaml")
    return [name for item in data["removed_assignments"] for name in item["assignments"]]


def closed_policy_assignments(platform: Platform, config_dir: Path) -> list[str]:
    """切り替え項目が無効なので、割り当てないポリシー。"""
    return sorted(
        {
            name
            for gate in load_policy_gates(config_dir)
            if not gate.is_open(platform.toggles)
            for name in gate.assignments
        }
    )


def excluded_policy_assignments(platform: Platform, config_dir: Path) -> list[str]:
    """割り当てないポリシー。この基盤では使わないものと、切り替え項目が無効のもの。

    Terraform の modules/config と同じ規則。割り当てるのは Terraform で、Python は使わない。
    両方の規則がずれていないことを、テスト（test_terraform_parity）が、この関数で確かめる。
    """
    closed = closed_policy_assignments(platform, config_dir)
    return sorted({*load_removed_policy_assignments(config_dir), *closed})


def benchmark_exemptions(platform: Platform, config_dir: Path) -> list[dict[str, Any]]:
    """MCSB から基盤全体で除外するポリシー。

    基盤の設計で決めたもの（`config/policy.yaml`）のうち、いまの切り替え項目で効くものと、
    運用で足したもの（`config/settings.yaml`。ポータルの「基盤全体の適用除外」）。
    toggle を書いたものは、項目が equals の値（省略時は true）のときだけ効く。
    management_groups を省略したものは、最上位の管理グループ（root）に掛ける。
    Terraform の modules/config と同じ規則。
    """
    designed = read_yaml(config_dir / "policy.yaml").get("benchmark_exemptions", [])
    added = read_yaml(config_dir / SETTINGS_FILE).get("benchmark_exemptions", [])
    return [
        {
            "name": item["name"],
            "category": item["category"],
            "reason": item["reason"],
            "policies": [guid.lower() for guid in item["policies"]],
            "management_groups": item.get("management_groups", ["root"]),
        }
        for item in (*designed, *added)
        if "toggle" not in item or platform.toggles[item["toggle"]] == item.get("equals", True)
    ]


def load_seed(config_dir: Path) -> dict[str, str]:
    """種まきの結果（config/seed.yaml）。種まきがまだなら、空。"""
    path = config_dir / SEED_FILE
    return read_yaml(path) if path.is_file() else {}


def load_plan_client_id(config_dir: Path) -> str | None:
    """plan 用の ID のクライアント ID。種まきがまだなら None。"""
    return load_seed(config_dir).get("plan_client_id")


@dataclass(frozen=True)
class Stack:
    name: str
    identity: str
    layer: str
    resource_types: tuple[str, ...]
    """このスタックが作成・変更・削除してよい ARM のリソースの種類。"""
    resource_providers: tuple[str, ...] = ()
    """このスタックが、デプロイ先のサブスクリプションに登録するリソースプロバイダー。"""
    destroy: str = "always"
    """基盤を削除するときの扱い（`always`、`on_request`、`never`）。"""

    @property
    def removable(self) -> bool:
        """基盤の削除で、いつも削除するスタックか。"""
        return self.layer == "landing-zone" and self.destroy == "always"

    @property
    def removable_on_request(self) -> bool:
        """ふだんは残し、「残すものも消す」を選んだときだけ削除するスタックか。"""
        return self.layer == "landing-zone" and self.destroy == "on_request"


def load_stacks(config_dir: Path) -> list[Stack]:
    """スタックの一覧。デプロイする順に並んでいる。"""
    return [
        Stack(
            name=stack["name"],
            identity=stack["identity"],
            layer=stack["layer"],
            resource_types=tuple(stack["resource_types"]),
            resource_providers=tuple(stack.get("resource_providers", ())),
            destroy=stack.get("destroy", "always"),
        )
        for stack in read_yaml(config_dir / "stacks.yaml")["stacks"]
    ]


# Entra ID のログの種類（診断設定のカテゴリ）と、ワークスペースで入るテーブル。
ENTRA_ID_LOG_TABLES = {
    "AuditLogs": "AuditLogs",
    "SignInLogs": "SigninLogs",
    "NonInteractiveUserSignInLogs": "AADNonInteractiveUserSignInLogs",
    "ServicePrincipalSignInLogs": "AADServicePrincipalSignInLogs",
    "ManagedIdentitySignInLogs": "AADManagedIdentitySignInLogs",
    "ProvisioningLogs": "AADProvisioningLogs",
    "MicrosoftGraphActivityLogs": "MicrosoftGraphActivityLogs",
    "RiskyUsers": "AADRiskyUsers",
    "UserRiskEvents": "AADUserRiskEvents",
    "RiskyServicePrincipals": "AADRiskyServicePrincipals",
    "ServicePrincipalRiskEvents": "AADServicePrincipalRiskEvents",
}


@dataclass(frozen=True)
class Logging:
    """運用ログ用のワークスペースの設定（config/logging.yaml）。"""

    retention_days: int
    entra_id_logs: Sequence[str]
    """Entra ID から送るログの種類（診断設定のカテゴリ）。"""
    long_term_retention: Mapping[str, int]
    """テーブル名から、合計の保持期間（日）への対応。"""
    immutable_export: ImmutableExport
    """不変ストレージへの書き出し（切り替え項目 log_immutable_export が有効なとき）。"""


@dataclass(frozen=True)
class ImmutableExport:
    """不変ストレージへの書き出しの設定（ADR-0042）。"""

    retention_days: int
    """書き出したログを、消すことも書き換えることもできない期間（日）。"""
    locked: bool
    """保持の設定をロックするか。ロックは取り消せない。"""


@dataclass(frozen=True)
class Price:
    """モデルの単価。100 万トークンあたりの円。"""

    input: float
    cached_input: float
    cache_write: float
    """キャッシュに書いた入力。"""
    output: float

    def yen(
        self, input_tokens: int, cached_tokens: int, cache_write_tokens: int, output_tokens: int
    ) -> float:
        """使った量（円）。

        `input_tokens` は、キャッシュから読んだ分（`cached_tokens`）と、キャッシュに書いた分
        （`cache_write_tokens`）を含む数。残りを、ふつうの入力の単価で数える。
        """
        fresh = max(input_tokens - cached_tokens - cache_write_tokens, 0)
        return (
            fresh * self.input
            + cached_tokens * self.cached_input
            + cache_write_tokens * self.cache_write
            + output_tokens * self.output
        ) / 1_000_000


@dataclass(frozen=True)
class AgentModel:
    name: str
    version: str
    capacity: int
    """1 分あたりに処理できるトークン数（千単位）。"""
    price: Price


@dataclass(frozen=True)
class Agents:
    """エージェントのモデルと上限（config/agents.yaml）。"""

    models: tuple[AgentModel, ...]
    agents: Mapping[str, str]
    """エージェントの種類（consult、inquiry、investigate）から、使うモデルの名前への対応。"""
    judge: str
    """評価の採点に使うモデルの名前。"""
    max_tool_calls: int
    max_output_tokens: int


AGENTS_FILE = "agents.yaml"


def load_agents(config_dir: Path) -> Agents:
    data = read_yaml(config_dir / AGENTS_FILE)
    return Agents(
        models=tuple(
            AgentModel(**(model | {"price": Price(**model["price"])})) for model in data["models"]
        ),
        agents=dict(data["agents"]),
        judge=data["judge"],
        max_tool_calls=data["limits"]["max_tool_calls"],
        max_output_tokens=data["limits"]["max_output_tokens"],
    )


def load_logging(config_dir: Path) -> Logging:
    data = read_yaml(config_dir / "logging.yaml")
    workspace = data["workspace"]
    return Logging(
        retention_days=workspace["retention_days"],
        entra_id_logs=list(data["entra_id_logs"]),
        long_term_retention=dict(data["long_term_retention"]),
        immutable_export=ImmutableExport(
            retention_days=data["immutable_export"]["retention_days"],
            locked=data["immutable_export"]["locked"],
        ),
    )


# 最上位の管理グループの下に作れる階層の深さ。Terraform は、深さごとにリソースを分けて順に作る。
MAX_MANAGEMENT_GROUP_DEPTH = 2


@dataclass(frozen=True)
class ManagementGroup:
    name: str
    display_name: str
    parent: str | None
    """親の名前。最上位の直下なら None。"""
    archetypes: tuple[str, ...]
    subscriptions: tuple[str, ...]
    level: int
    """最上位からの深さ。直下が 1。親をたどれないときは 0。"""


@dataclass(frozen=True)
class Hierarchy:
    root_archetypes: tuple[str, ...]
    groups: tuple[ManagementGroup, ...]

    def group(self, name: str) -> ManagementGroup:
        return next(group for group in self.groups if group.name == name)


def resolve_hierarchy(data: Mapping[str, Any]) -> Hierarchy:
    """検証済みの `config/management-groups.yaml` から、深さを決めた階層を作る。"""
    levels: dict[str, int] = {}
    groups = []
    for item in data["management_groups"]:
        parent = item.get("parent")
        # 親は先に書く決まり。先に出てきていない親は、深さを決められない。
        level = 1 if parent is None else levels[parent] + 1 if levels.get(parent) else 0
        levels[item["name"]] = level
        groups.append(
            ManagementGroup(
                name=item["name"],
                display_name=item["display_name"],
                parent=parent,
                archetypes=tuple(item["archetypes"]),
                subscriptions=tuple(item.get("subscriptions", ())),
                level=level,
            )
        )
    return Hierarchy(root_archetypes=tuple(data["root"]["archetypes"]), groups=tuple(groups))


def load_hierarchy(config_dir: Path) -> Hierarchy:
    """管理グループの階層。検証は `alzkit.validate` が行う。"""
    return resolve_hierarchy(read_yaml(config_dir / "management-groups.yaml"))


def group_parents(config_dir: Path) -> dict[str, str | None]:
    """管理グループの名前から、親の名前。ほかの規則が、置き場所を確かめるのに使う。

    階層の定義（config/management-groups.yaml）を確かめるのは `alzkit.validate`。
    ここは、定義がなくても、スキーマに合っていなくても、読めた分だけを返す
    （階層の誤りで、ほかの規則まで落ちないようにする）。
    """
    path = config_dir / "management-groups.yaml"
    data = read_yaml(path) if path.is_file() else None
    groups = data.get("management_groups") if isinstance(data, Mapping) else None
    return {
        group["name"]: group.get("parent")
        for group in (groups if isinstance(groups, list) else [])
        if isinstance(group, Mapping) and isinstance(group.get("name"), str)
    }
