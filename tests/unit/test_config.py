from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from alzkit import config
from alzkit.paths import RepoPaths

PROFILE = {"toggles": {"firewall": False, "firewall_sku": "Standard", "ddos_protection": "none"}}


def _platform(**overrides: object) -> dict:
    return {
        "root_id": "alz",
        "root_display_name": "ALZ",
        "tenant_id": "t",
        "profile": "free",
        "subscriptions": {"management": "m"},
        "control_plane": {"subscription_id": "c"},
        "github": {"owner": "o", "owner_id": 1, "repository": "r", "repository_id": 2},
        "regions": {
            "japaneast": {"role": "primary", "short_name": "jpe", "address_space": "10.10.0.0/16"},
            "japanwest": {
                "role": "secondary",
                "short_name": "jpw",
                "address_space": "10.20.0.0/16",
            },
        },
        "budgets": {"management": 1000},
        "contacts": {"security": ["a@b.jp"]},
        "notifications": {"frequency": "weekly", "policies": [], "email": False},
        "agents": {"window_hours": 5, "window_yen": 100, "weekly_yen": 500},
        "purchases": {"currency": "JPY", "limit": 300000},
        "tags": {"deployed_by": "terraform"},
        **overrides,
    }


def test_toggles_come_from_the_profile() -> None:
    resolved = config.resolve(_platform(), PROFILE)

    assert resolved.toggles == PROFILE["toggles"]
    assert resolved.primary_region.name == "japaneast"


@pytest.mark.req("FR-PRT-27")
def test_settings_replace_only_the_toggles_they_name() -> None:
    resolved = config.resolve(_platform(toggles={"firewall_sku": "Premium"}), PROFILE)

    assert resolved.toggles == {**PROFILE["toggles"], "firewall_sku": "Premium"}


@pytest.mark.req("FR-AGT-13")
def test_agent_usage_is_counted_in_yen_with_cached_input_cheaper() -> None:
    """入力のうちキャッシュから読んだ分と書いた分は、それぞれの単価で数える（入力の数は両方を含む）。"""
    price = config.Price(input=159.095, cached_input=7.9547, cache_write=198.8687, output=795.475)

    # 入力 2 万トークン（うち 1 万 6 千がキャッシュから）、出力 2 千トークン。
    assert price.yen(20_000, 16_000, 0, 2_000) == pytest.approx(2.354, abs=0.001)
    # 入力 2 万トークン（うち 1 万がキャッシュに書いた分）、出力 0。
    assert price.yen(20_000, 0, 10_000, 0) == pytest.approx(3.580, abs=0.001)
    assert price.yen(0, 0, 0, 0) == 0


@pytest.mark.req("FR-AGT-13")
def test_agent_limits_come_from_the_settings() -> None:
    resolved = config.resolve(_platform(), PROFILE)

    assert resolved.agent_limits == config.AgentLimits(
        window_hours=5, window_yen=100, weekly_yen=500
    )


@pytest.mark.req("FR-VND-10")
def test_purchase_limit_comes_from_the_settings() -> None:
    resolved = config.resolve(_platform(), PROFILE)

    assert resolved.purchase_limit == config.PurchaseLimit(currency="JPY", limit=300000)


@pytest.mark.req("FR-PRT-17")
@pytest.mark.parametrize(
    ("frequency", "schedule"), [("weekly", "17 23 * * 0"), ("daily", "17 23 * * *")]
)
def test_notification_schedule_is_morning_in_japan(frequency: str, schedule: str) -> None:
    """定期通知は、日本時間の朝 8 時すぎに動く（週 1 回なら月曜）。予定は UTC で書く。"""
    settings = {
        "frequency": frequency,
        "policies": ["landingzones/Deny-Subnet-Without-Nsg"],
        "email": True,
    }
    resolved = config.resolve(_platform(notifications=settings), PROFILE)

    assert resolved.notifications.schedule == schedule
    assert resolved.notifications.policies == ["landingzones/Deny-Subnet-Without-Nsg"]
    assert resolved.notifications.email is True


def test_repository_config_loads(repo: RepoPaths) -> None:
    platform = config.load(repo.config)

    assert platform.root_id == "alz"
    assert platform.primary_region.name == "japaneast"
    assert {"management", "connectivity", "security"} <= set(platform.subscriptions)
    assert platform.control_plane_subscription_id not in platform.subscriptions.values()
    assert set(platform.toggles) == set(config.read_toggle_definitions(repo.schemas))


@pytest.mark.req("NFR-CST-07")
def test_free_differs_from_production_only_where_it_costs_money(repo: RepoPaths) -> None:
    """free と production の差は、費用のかかる項目だけであること。

    ポリシーの強制のように、費用のかからない設定は、free でも production と同じにする。
    """
    definitions = config.read_toggle_definitions(repo.schemas)
    free, production = (
        config.read_yaml(repo.config / "profiles" / f"{name}.yaml")["toggles"]
        for name in ("free", "production")
    )

    different = {key for key in definitions if free[key] != production[key]}
    free_of_charge = {key for key in definitions if "x-cost" not in definitions[key]}

    assert different & free_of_charge == set()


def _hierarchy(*groups: dict) -> dict:
    return {"root": {"archetypes": ["root"]}, "management_groups": list(groups)}


def _group(name: str, parent: str | None = None, **extra: object) -> dict:
    item = {"name": name, "display_name": name.title(), "archetypes": [name], **extra}
    return item if parent is None else {**item, "parent": parent}


def test_hierarchy_depth_follows_parents() -> None:
    hierarchy = config.resolve_hierarchy(
        _hierarchy(
            _group("platform"),
            _group("management", "platform", subscriptions=["management"]),
            _group("deep", "management"),
            # 親が後ろにある（または、ない）ものは、深さを決められない。
            _group("orphan", "later"),
            _group("later"),
        )
    )

    assert {group.name: group.level for group in hierarchy.groups} == {
        "platform": 1,
        "management": 2,
        "deep": 3,
        "orphan": 0,
        "later": 1,
    }
    assert hierarchy.root_archetypes == ("root",)
    assert hierarchy.group("management").subscriptions == ("management",)
    assert hierarchy.group("platform").subscriptions == ()


@pytest.mark.req("FR-GOV-01", "FR-GOV-09")
def test_repository_hierarchy_follows_the_alz_architecture(repo: RepoPaths) -> None:
    """ALZ の現行アーキテクチャどおりの階層で、AI 専用の管理グループを持たないこと。"""
    hierarchy = config.load_hierarchy(repo.config)

    assert {group.name: group.parent for group in hierarchy.groups} == {
        "platform": None,
        "management": "platform",
        "connectivity": "platform",
        "identity": "platform",
        "security": "platform",
        "landingzones": None,
        "corp": "landingzones",
        "online": "landingzones",
        "sandbox": None,
        "decommissioned": None,
    }
    # 基盤用サブスクリプションは、同じ名前の管理グループに置く。
    assert {
        group.name: group.subscriptions for group in hierarchy.groups if group.subscriptions
    } == {name: (name,) for name in config.load(repo.config).subscriptions}


@pytest.mark.req("FR-SEC-08")
def test_benchmark_exemptions_follow_their_toggle(repo: RepoPaths) -> None:
    """MCSB から除外するポリシーのうち、切り替え項目を書いたものは、その値のときだけ
    除外すること。"""
    platform = config.load(repo.config)

    def names(**toggles: object) -> set[str]:
        changed = dataclasses.replace(platform, toggles={**platform.toggles, **toggles})
        return {item["name"] for item in config.benchmark_exemptions(changed, repo.config)}

    # DDoS ネットワーク保護プランがあれば、ALZ のガードレールが VNet にプランを付ける
    # （自動の除外になる）。
    assert "ddos-plan" in names(ddos_protection="none")
    assert "ddos-plan" not in names(ddos_protection="network")
    assert {"defender-plans", "retired-databases"} <= names(ddos_protection="network")
    # 管理グループを書かないものは、最上位（基盤全体）に掛ける。
    found = {item["name"]: item for item in config.benchmark_exemptions(platform, repo.config)}
    assert found["defender-plans"]["management_groups"] == ["root"]
    assert found["redis-tls"]["management_groups"] == ["landingzones"]


@pytest.mark.req("FR-SEC-08")
def test_benchmark_exemptions_added_by_administrators_follow_the_designed_ones(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """基盤管理者が申請で足した、基盤全体の適用除外（config/settings.yaml）も、除外すること。"""
    added = {
        "name": "storage-shared-key",
        "category": "waiver",
        "reason": "共有キーで読むツールを、すべてのシステムで使っている。",
        "policies": ["8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54"],
    }
    edit_platform(lambda data: data.update(benchmark_exemptions=[added]))
    platform = config.load(scratch_repo.config)

    found = config.benchmark_exemptions(platform, scratch_repo.config)

    assert found[-1] == {**added, "management_groups": ["root"]}
    assert "defender-plans" in {item["name"] for item in found[:-1]}


@pytest.mark.req("NFR-CST-01")
def test_costly_policies_are_assigned_only_when_their_toggle_is_on(repo: RepoPaths) -> None:
    """費用のかかる機能を自動で有効にするポリシーは、切り替え項目が有効なときだけ割り当てること。"""
    gates = config.load_policy_gates(repo.config)
    removed = config.load_removed_policy_assignments(repo.config)
    platform = config.load(repo.config)

    def excluded(**toggles: object) -> list[str]:
        """切り替え項目で外れるもの（この基盤では使わないものを除く）。"""
        changed = dataclasses.replace(platform, toggles={**platform.toggles, **toggles})
        names = config.excluded_policy_assignments(changed, repo.config)
        assert set(removed) <= set(names)
        return [name for name in names if name not in removed]

    everything = sorted(name for gate in gates for name in gate.assignments)
    off = {
        "ddos_protection": "none",
        "vm_insights": False,
        "change_tracking": False,
        "vm_backup": False,
        "resource_logs_all": False,
        "amba": False,
    }
    on = {**dict.fromkeys(off, True), "ddos_protection": "network"}
    # 監査の種類だけを集める割り当ては、すべての種類を集めないときの代わり。
    audit_only = "Deploy-Diag-LogsAudit"

    assert excluded(**off) == [name for name in everything if name != audit_only]
    assert excluded(**on) == [audit_only]
    # 選択式の項目は、指定した値のときだけ割り当てる。
    assert excluded(**{**on, "ddos_protection": "ip"}) == [audit_only, "Enable-DDoS-VNET"]
    assert "Deploy-VM-Backup" in excluded(**{**on, "vm_backup": False})


@pytest.mark.req("FR-MGT-02")
def test_repository_logging_keeps_only_audit_tables_longer(repo: RepoPaths) -> None:
    logging = config.load_logging(repo.config)

    # 取り込み料金に含まれる保持の範囲を超えない（費用を増やさない）。
    assert logging.retention_days == 30
    assert all(days > logging.retention_days for days in logging.long_term_retention.values())


@pytest.mark.req("NFR-CST-06")
def test_every_platform_subscription_has_a_budget(repo: RepoPaths) -> None:
    platform = config.load(repo.config)

    assert set(platform.budgets) == set(platform.subscriptions)


def test_stacks_register_only_the_resource_providers_they_declare(repo: RepoPaths) -> None:
    stacks = {stack.name: stack for stack in config.load_stacks(repo.config)}

    assert stacks["policy-canary"].resource_providers == ()
    assert stacks["policy"].resource_providers == ("Microsoft.PolicyInsights",)
    assert "Microsoft.OperationalInsights" in stacks["management"].resource_providers


@pytest.mark.req("FR-VND-01")
def test_landing_zones_are_read_one_file_each(repo: RepoPaths, tmp_path: Path) -> None:
    """払い出しの定義は、1 ファイルが 1 件。ファイル名が名前になる。"""
    assert config.read_landing_zones(tmp_path) == {}

    directory = tmp_path / "landing-zones"
    directory.mkdir()
    (directory / "shop.yaml").write_text("budget: 1\n", encoding="utf-8")
    (directory / "README.md").write_text("", encoding="utf-8")
    assert config.read_landing_zones(tmp_path) == {"shop": {"budget": 1}}

    for name, definition in config.read_landing_zones(repo.config).items():
        assert definition["management_group"] in ("corp", "online", "sandbox"), name


@pytest.mark.req("FR-VND-07")
def test_removed_landing_zone_counts_as_not_defined(tmp_path: Path) -> None:
    """取り消した払い出しは、定義がないものとして扱う。ファイルとしては読める。"""
    directory = tmp_path / "landing-zones"
    directory.mkdir()
    (directory / "shop.yaml").write_text("budget: 1\n", encoding="utf-8")
    (directory / "gone.yaml").write_text("budget: 1\nremoved: true\n", encoding="utf-8")
    (directory / "back.yaml").write_text("budget: 1\nremoved: false\n", encoding="utf-8")

    assert sorted(config.read_landing_zones(tmp_path)) == ["back", "shop"]
    assert sorted(config.read_landing_zone_files(tmp_path)) == ["back", "gone", "shop"]


@pytest.mark.req("FR-MGT-04")
def test_entra_id_logs_are_known_and_kept_as_long_as_other_audit_logs(repo: RepoPaths) -> None:
    logging = config.load_logging(repo.config)
    allowed = json.loads((repo.schemas / "logging.schema.json").read_text(encoding="utf-8"))[
        "properties"
    ]["entra_id_logs"]

    # スキーマで選べる種類と、テーブル名がわかる種類は、同じ。
    assert allowed["items"]["enum"] == list(config.ENTRA_ID_LOG_TABLES)
    # 監査ログもサインインログも、アクティビティログと同じだけ長期保管する。
    kept = logging.long_term_retention
    for category in logging.entra_id_logs:
        assert kept[config.ENTRA_ID_LOG_TABLES[category]] == kept["AzureActivity"], category
