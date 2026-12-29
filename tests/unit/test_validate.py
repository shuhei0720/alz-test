from __future__ import annotations

import datetime
import json
import re
from collections.abc import Callable

import pytest
import yaml

from alzkit import config, exemptions, naming
from alzkit.paths import RepoPaths
from alzkit.problems import has_errors
from alzkit.validate import is_placeholder_email, validate_config
from alzkit.validate_landing_zones import fits

REAL_IDS = {
    "management": "22222222-2222-2222-2222-222222222222",
    "connectivity": "33333333-3333-3333-3333-333333333333",
    "security": "55555555-5555-5555-5555-555555555555",
}
IDENTITY_ID = "44444444-4444-4444-4444-444444444444"
CONTROL_PLANE_ID = "66666666-6666-6666-6666-666666666666"


def _fill_real_values(data: dict) -> None:
    data["tenant_id"] = "11111111-1111-1111-1111-111111111111"
    data["subscriptions"] = dict(REAL_IDS)
    data["control_plane"] = {"subscription_id": CONTROL_PLANE_ID}
    data["contacts"] = {"security": ["sec@contoso.co.jp"], "platform_alerts": ["ops@contoso.co.jp"]}


def _fill_placeholders(data: dict) -> None:
    zero = "00000000-0000-0000-0000-000000000000"
    data["tenant_id"] = zero
    data["subscriptions"] = dict.fromkeys(REAL_IDS, zero)
    data["control_plane"] = {"subscription_id": zero}
    data["contacts"] = {
        "security": ["security@example.invalid"],
        "platform_alerts": ["platform@example.invalid"],
    }


def _messages(paths: RepoPaths, *, strict: bool = False) -> list[str]:
    return [str(problem) for problem in validate_config(paths, strict=strict)]


@pytest.mark.req("NFR-MNT-03")
def test_repository_config_passes_strict(repository: RepoPaths) -> None:
    """リポジトリの設定に、誤りも仮の値も残っていないこと。"""
    assert [str(problem) for problem in validate_config(repository, strict=True)] == []


@pytest.mark.req("FR-MGT-03")
def test_placeholders_are_warnings_by_default_and_errors_when_strict(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    edit_platform(_fill_placeholders)
    relaxed = validate_config(scratch_repo)
    strict = validate_config(scratch_repo, strict=True)

    assert relaxed and not has_errors(relaxed)
    assert has_errors(strict)
    assert {problem.location for problem in strict} == {
        "/tenant_id",
        "/subscriptions/management",
        "/subscriptions/connectivity",
        "/subscriptions/security",
        "/control_plane/subscription_id",
        "/contacts/security/0",
        "/contacts/platform_alerts/0",
    }


def test_real_values_pass_strict(scratch_repo: RepoPaths, edit_platform) -> None:
    edit_platform(_fill_real_values)
    assert validate_config(scratch_repo, strict=True) == []


@pytest.mark.req("FR-SET-02")
def test_regions_are_the_verified_pairs(scratch_repo: RepoPaths, edit_platform) -> None:
    """リージョンは、デプロイと削除を実物で確かめた組だけ。ポータルの申請で足すときも、同じ。"""

    def add(name: str, short_name: str) -> Callable[[dict], None]:
        def change(data: dict) -> None:
            data["regions"][name] = {
                "role": "secondary",
                "short_name": short_name,
                "address_space": "10.30.0.0/16",
            }

        return change

    edit_platform(add("koreacentral", "krc"))
    assert any(
        "japaneast と一緒に使えるのは、japanwest だけです" in message
        for message in _messages(scratch_repo)
    )


def test_exactly_one_primary_region(scratch_repo: RepoPaths, edit_platform) -> None:
    edit_platform(lambda data: data["regions"]["japanwest"].update(role="primary"))
    assert any("ちょうど 1 つ" in message for message in _messages(scratch_repo))

    edit_platform(
        lambda data: [region.update(role="secondary") for region in data["regions"].values()]
    )
    assert any("ちょうど 1 つ" in message for message in _messages(scratch_repo))


def test_region_short_names_are_unique(scratch_repo: RepoPaths, edit_platform) -> None:
    edit_platform(lambda data: data["regions"]["japanwest"].update(short_name="jpe"))
    assert any("short_name 'jpe' が重複" in message for message in _messages(scratch_repo))


@pytest.mark.req("FR-NET-02")
@pytest.mark.parametrize(
    ("address_space", "expected"),
    [
        ("10.10.128.0/17", "japaneast の範囲と重なっています"),
        ("20.0.0.0/16", "プライベートアドレスの /8〜/20"),
        ("10.20.0.0/24", "プライベートアドレスの /8〜/20"),
        ("10.20.0.1/16", "CIDR として読めません"),
    ],
)
def test_region_address_spaces_are_private_large_enough_and_distinct(
    scratch_repo: RepoPaths, edit_platform, address_space: str, expected: str
) -> None:
    edit_platform(lambda data: data["regions"]["japanwest"].update(address_space=address_space))
    assert any(expected in message for message in _messages(scratch_repo))


def _reserve(*items: tuple[str, str]) -> Callable[[dict], None]:
    def change(data: dict) -> None:
        data["reservations"] = [
            {"name": name, "prefix": prefix, "description": "事業所で使っている範囲"}
            for name, prefix in items
        ]

    return change


@pytest.mark.req("FR-PRT-28")
def test_reservations_inside_one_pool_pass(scratch_repo: RepoPaths, edit_platform) -> None:
    # 払い出し用、基盤用、どちらでもない残り。
    edit_platform(
        _reserve(
            ("onprem-a", "10.10.252.0/22"),
            ("onprem-b", "10.10.8.0/24"),
            ("onprem-c", "10.20.64.0/20"),
        )
    )
    assert not has_errors(validate_config(scratch_repo))


@pytest.mark.req("FR-PRT-28")
@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([("onprem", "192.168.0.0/24")], "どのリージョンのアドレス空間にも収まっていません"),
        ([("onprem", "10.10.0.0/16")], "プールを含んでいます"),
        ([("onprem", "10.10.0.0/19")], "プールを含んでいます"),
        ([("onprem", "10.10.252.1/22")], "CIDR として読めません"),
        (
            [("one", "10.10.252.0/22"), ("two", "10.10.254.0/24")],
            "予約 'one' の範囲と重なっています",
        ),
        ([("same", "10.10.252.0/22"), ("same", "10.20.252.0/22")], "同じ名前の予約があります"),
    ],
)
def test_reservations_that_cannot_be_placed_are_refused(
    scratch_repo: RepoPaths, edit_platform, items: list[tuple[str, str]], expected: str
) -> None:
    edit_platform(_reserve(*items))
    assert any(expected in message for message in _messages(scratch_repo))


def test_subscription_ids_are_distinct(scratch_repo: RepoPaths, edit_platform) -> None:
    def duplicate(data: dict) -> None:
        _fill_real_values(data)
        data["subscriptions"]["security"] = REAL_IDS["management"]

    edit_platform(duplicate)
    assert any("複数の用途" in message for message in _messages(scratch_repo))


def test_control_plane_subscription_is_not_a_platform_subscription(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """常設部分は基盤の外に置く。基盤のサブスクリプションと兼用しない。"""

    def reuse(data: dict) -> None:
        _fill_real_values(data)
        data["control_plane"]["subscription_id"] = REAL_IDS["management"]

    edit_platform(reuse)
    assert any("複数の用途" in message for message in _messages(scratch_repo))


def _edit_profile(repo: RepoPaths, change: Callable[[dict], None]) -> None:
    path = repo.config / "profiles" / "free.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data["toggles"])
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_profile_must_set_every_toggle(scratch_repo: RepoPaths) -> None:
    _edit_profile(scratch_repo, lambda toggles: toggles.pop("firewall"))
    assert any("'firewall' の値がありません" in message for message in _messages(scratch_repo))


@pytest.mark.req("FR-PRT-27")
def test_changed_toggles_follow_the_rules_of_profiles(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    edit_platform(lambda data: data.update(toggles={"log_replication": True, "vm_insights": True}))
    assert any(
        "/toggles/log_replication: log_replication と vm_insights は併用できません" in m
        for m in _messages(scratch_repo)
    )

    edit_platform(
        lambda data: data.update(toggles={"defender_plans": ["servers_p1", "servers_p2"]})
    )
    assert any(
        "/toggles/defender_plans: servers_p1 と servers_p2 は、どちらか 1 つ" in m
        for m in _messages(scratch_repo)
    )


def test_selected_profile_file_must_exist(scratch_repo: RepoPaths) -> None:
    selected = config.read_yaml(scratch_repo.config / config.SETTINGS_FILE)["profile"]
    (scratch_repo.config / "profiles" / f"{selected}.yaml").unlink()
    assert any(f"{selected}.yaml がありません" in message for message in _messages(scratch_repo))


def test_broken_profile_is_reported_even_if_not_selected(scratch_repo: RepoPaths) -> None:
    path = scratch_repo.config / "profiles" / "production.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("firewall: true", "firewall: maybe"),
        encoding="utf-8",
    )

    problems = validate_config(scratch_repo)

    assert has_errors(problems)
    assert problems[0].source == "config/profiles/production.yaml"


@pytest.mark.parametrize("name", ["platform.yaml", "settings.yaml"])
def test_missing_platform_file(scratch_repo: RepoPaths, name: str) -> None:
    (scratch_repo.config / name).unlink()

    problems = validate_config(scratch_repo)

    assert [(problem.source, problem.message) for problem in problems] == [
        (f"config/{name}", "ファイルがありません")
    ]


@pytest.mark.req("FR-PRT-27", "NFR-SEC-05")
def test_primary_region_stays_where_the_control_plane_was_seeded(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """主リージョンと、その短縮名は、種まきの後は変えられないこと。

    常設部分（ポータル、state の置き場所）の場所と名前に入っている。
    ポータルの申請（config/settings.yaml を変える PR）も、この検証を通る。
    """
    assert config.load_seed(scratch_repo.config)["region"] == "japaneast"

    expected = "主リージョン（japaneast）と、その短縮名（jpe）は、変えられません"

    def roles(primary: str, secondary: str) -> Callable[[dict], None]:
        def change(data: dict) -> None:
            data["regions"][primary]["role"] = "primary"
            data["regions"][secondary]["role"] = "secondary"

        return change

    edit_platform(roles("japanwest", "japaneast"))
    assert any(expected in message for message in _messages(scratch_repo))

    edit_platform(roles("japaneast", "japanwest"))
    edit_platform(lambda data: data["regions"]["japaneast"].update(short_name="jpx"))
    assert any(expected in message for message in _messages(scratch_repo))

    # アドレス空間と、ほかのリージョンは、変えられる。
    edit_platform(lambda data: data["regions"]["japaneast"].update(short_name="jpe"))
    edit_platform(lambda data: data["regions"]["japaneast"].update(address_space="10.30.0.0/16"))
    edit_platform(lambda data: data.pop("reservations", None))
    edit_platform(lambda data: data["regions"].pop("japanwest"))
    assert not any("主リージョン" in message for message in _messages(scratch_repo))

    # 種まきの前（記録がない）は、確かめない。
    (scratch_repo.config / "seed.yaml").unlink()
    edit_platform(lambda data: data["regions"]["japaneast"].update(short_name="jpx"))
    assert not any("主リージョン" in message for message in _messages(scratch_repo))


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("a@example.com", True),
        ("a@mail.example.org", True),
        ("a@example.invalid", True),
        ("a@corp.test", True),
        ("a@contoso.co.jp", False),
        ("a@examplecorp.com", False),
    ],
)
def test_placeholder_email(email: str, expected: bool) -> None:
    assert is_placeholder_email(email) is expected


def test_stacks_must_be_unique_and_never_apply_with_the_plan_identity(
    scratch_repo: RepoPaths,
) -> None:
    path = scratch_repo.config / "stacks.yaml"
    path.write_text(
        "stacks:\n"
        "  - name: policy\n    identity: governance\n    layer: landing-zone\n"
        "    resource_types: [Microsoft.X/y]\n"
        "  - name: policy\n    identity: plan\n    layer: landing-zone\n"
        "    resource_types: [Microsoft.X/y]\n",
        encoding="utf-8",
    )

    messages = [problem.message for problem in validate_config(scratch_repo)]

    assert any("重複" in message for message in messages)
    assert any("plan は apply 用の ID に使えません" in message for message in messages)


def test_policy_roles_must_be_unique(scratch_repo: RepoPaths) -> None:
    path = scratch_repo.config / "policy-roles.yaml"
    role = "  - {id: acdd72a7-3385-48ef-bd42-f606fba81ae7, name: Reader}\n"
    path.write_text(f"roles:\n{role}{role}", encoding="utf-8")

    assert any("重複" in problem.message for problem in validate_config(scratch_repo))


def test_seed_file_is_validated_when_present(scratch_repo: RepoPaths) -> None:
    (scratch_repo.config / "seed.yaml").write_text("plan_client_id: nope\n", encoding="utf-8")

    assert has_errors(validate_config(scratch_repo))


def _edit_hierarchy(paths: RepoPaths, change) -> None:
    path = paths.config / "management-groups.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data["management_groups"])
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def _extra(name: str, parent: str | None = None) -> dict:
    group = {"name": name, "display_name": name, "archetypes": ["sandbox"]}
    return group if parent is None else {**group, "parent": parent}


def test_management_group_names_are_unique(scratch_repo: RepoPaths) -> None:
    _edit_hierarchy(scratch_repo, lambda groups: groups.append(_extra("corp")))
    assert any("名前 'corp' が重複" in message for message in _messages(scratch_repo))


def test_management_group_parent_comes_first(scratch_repo: RepoPaths) -> None:
    _edit_hierarchy(scratch_repo, lambda groups: groups.insert(0, _extra("early", "platform")))
    assert any("親 'platform' が、これより前にありません" in m for m in _messages(scratch_repo))

    _edit_hierarchy(scratch_repo, lambda groups: groups.__setitem__(0, _extra("early", "nowhere")))
    assert any("親 'nowhere' が、これより前にありません" in m for m in _messages(scratch_repo))


def test_a_broken_hierarchy_is_reported_without_breaking_the_other_rules(
    scratch_repo: RepoPaths,
) -> None:
    """階層の定義が誤っていても、ほかの規則は落ちずに、階層の誤りを報告する。"""

    # 親をたどると元に戻る（landingzones の親を、その子の corp にする）。
    def loop(groups: list) -> None:
        next(group for group in groups if group["name"] == "landingzones")["parent"] = "corp"

    _edit_hierarchy(scratch_repo, loop)
    assert any("親 'corp' が、これより前にありません" in m for m in _messages(scratch_repo))

    # 必須の項目がない。
    _edit_hierarchy(scratch_repo, lambda groups: groups[0].pop("display_name"))
    assert any(
        "management-groups.yaml" in problem.source for problem in validate_config(scratch_repo)
    )

    # ファイルがない。
    (scratch_repo.config / "management-groups.yaml").unlink()
    validate_config(scratch_repo)


def test_management_groups_the_platform_refers_to_by_name_must_exist(
    repo: RepoPaths, scratch_repo: RepoPaths
) -> None:
    """基盤が名前で指す管理グループは、消すことも、名前を変えることもできない。"""

    def rename(groups: list) -> None:
        next(group for group in groups if group["name"] == "sandbox")["name"] = "playground"

    _edit_hierarchy(scratch_repo, rename)
    assert any("管理グループ 'sandbox' がありません" in m for m in _messages(scratch_repo))

    # Terraform が名前で指すものと、払い出し先に選べるものは、どれも、その一覧にある。
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for folder in ("stacks", "modules")
        for path in (repo.root / folder).rglob("*.tf")
    )
    referred = set(re.findall(r'groups\["([a-z]+)"\]', text))
    assert referred and referred <= set(naming.FIXED_GROUPS)
    landing_zone = json.loads(
        (repo.schemas / "landing-zone.schema.json").read_text(encoding="utf-8")
    )
    assert set(landing_zone["properties"]["management_group"]["enum"]) <= set(naming.FIXED_GROUPS)


def test_management_group_depth_is_limited(scratch_repo: RepoPaths) -> None:
    def deepen(groups: list) -> None:
        groups.append(_extra("teama", "corp"))

    _edit_hierarchy(scratch_repo, deepen)

    messages = _messages(scratch_repo)
    assert sum("階層が深すぎます" in message for message in messages) == 1


@pytest.mark.req("FR-GOV-01")
def test_every_platform_subscription_is_placed_exactly_once(scratch_repo: RepoPaths) -> None:
    def misplace(groups: list) -> None:
        for group in groups:
            if group["name"] == "security":
                group["subscriptions"] = []
            if group["name"] == "identity":
                group["subscriptions"] = ["identity", "management"]

    _edit_hierarchy(scratch_repo, misplace)

    messages = _messages(scratch_repo)
    assert any("'security'" in m and "現在 0 個" in m for m in messages)
    assert any("'management'" in m and "現在 2 個" in m for m in messages)
    # 設定にないサブスクリプションは置けない。
    assert any("'identity'" in m and "config/platform.yaml にありません" in m for m in messages)


@pytest.mark.req("FR-GOV-01", "NFR-CST-06")
def test_identity_subscription_is_optional_but_needs_a_place_and_a_budget(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """ID 用サブスクリプションは省略できる。使うなら、置く管理グループと予算を書く。"""
    assert not has_errors(validate_config(scratch_repo))

    edit_platform(lambda data: data["subscriptions"].update(identity=IDENTITY_ID))
    messages = _messages(scratch_repo)
    assert any("'identity'" in m and "現在 0 個" in m for m in messages)
    assert any("/budgets/identity" in m for m in messages)

    edit_platform(lambda data: data["budgets"].update(identity=1000))

    def place(groups: list) -> None:
        for group in groups:
            if group["name"] == "identity":
                group["subscriptions"] = ["identity"]

    _edit_hierarchy(scratch_repo, place)
    assert not has_errors(validate_config(scratch_repo))


def test_generated_library_must_match_the_hierarchy(scratch_repo: RepoPaths) -> None:
    """階層を変えたのに lib/ を作り直していなければ、検証が失敗すること。"""
    _edit_hierarchy(scratch_repo, lambda groups: groups.append(_extra("extra")))

    problems = validate_config(scratch_repo)

    assert has_errors(problems)
    assert all(problem.source.startswith("lib/architecture_definitions/") for problem in problems)


@pytest.mark.req("FR-PRT-27")
@pytest.mark.parametrize(
    ("toggles", "words"),
    [
        ({"expressroute_gateway": True}, "ゲートウェイは、firewall と一緒に使います"),
        ({"vpn_gateway": True}, "ゲートウェイは、firewall と一緒に使います"),
        ({"dns_private_resolver": True}, "dns_private_resolver は、firewall と一緒に使います"),
    ],
)
def test_gateways_and_the_resolver_need_the_firewall(
    scratch_repo: RepoPaths, edit_platform, toggles: dict, words: str
) -> None:
    """ゲートウェイと DNS Private Resolver は、ファイアウォールなしでは役に立たないので断る。"""
    # 基盤の設定で変えたとき（ポータルの「基盤の構成」の申請）。
    # リポジトリの設定によらず、ファイアウォールのない free から始める。
    edit_platform(lambda data: data.update(profile="free", toggles=toggles))
    assert any(words in message for message in _messages(scratch_repo))

    edit_platform(lambda data: data.update(toggles={**toggles, "firewall": True}))
    assert not any("firewall と一緒に使います" in m for m in _messages(scratch_repo))

    # プロファイルに書いたとき。
    edit_platform(lambda data: data.update(toggles={}))
    _edit_profile(scratch_repo, lambda found: found.update(toggles))
    assert any(words in message for message in _messages(scratch_repo))


@pytest.mark.req("FR-PRT-27")
@pytest.mark.parametrize("name", ["cost/center", "cost center", "1st", "a&b", "部署"])
def test_tag_names_that_azure_rejects_are_refused(
    scratch_repo: RepoPaths, edit_platform, name: str
) -> None:
    edit_platform(lambda data: data["tags"].update({name: "x"}))
    assert any(f"タグの名前 '{name}' は使えません" in m for m in _messages(scratch_repo))


@pytest.mark.req("FR-PRT-27")
def test_usual_tag_names_pass(scratch_repo: RepoPaths, edit_platform) -> None:
    edit_platform(lambda data: data["tags"].update({"cost-center": "x", "Owner.Team_1": "y"}))
    assert not any("タグの名前" in message for message in _messages(scratch_repo))


@pytest.mark.req("FR-NET-18")
def test_forwarding_rules_for_the_same_domain_are_refused(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    rule = {"name": "onprem", "domain": "corp.contoso.example", "servers": ["192.168.0.10"]}
    twin = {**rule, "name": "onprem-2"}
    edit_platform(lambda data: data.update(dns_forwarding_rules=[rule, twin]))
    messages = _messages(scratch_repo)
    assert any("/dns_forwarding_rules/1/domain" in m and "重なっています" in m for m in messages)


def test_log_replication_excludes_vm_insights(scratch_repo: RepoPaths, edit_platform) -> None:
    # リポジトリの設定によらず、変えた切り替え項目のない free から始める。
    edit_platform(lambda data: data.update(profile="free", toggles={}))
    _edit_profile(
        scratch_repo, lambda toggles: toggles.update(log_replication=True, vm_insights=True)
    )
    assert any("併用できません" in message for message in _messages(scratch_repo))

    _edit_profile(scratch_repo, lambda toggles: toggles.update(vm_insights=False))
    assert not any("併用できません" in message for message in _messages(scratch_repo))


def test_unavailable_toggles_cannot_be_enabled(scratch_repo: RepoPaths, edit_platform) -> None:
    """有効にできない項目（スキーマの x-unavailable）は、設定でも、プロファイルでも断る。"""
    source = "config/settings.yaml:/toggles/vm_backup: いまは有効にできません"
    edit_platform(lambda data: data.update(profile="production", toggles={}))
    assert not any("いまは有効にできません" in message for message in _messages(scratch_repo))

    edit_platform(lambda data: data.update(toggles={"vm_backup": True}))
    assert any(source in m and "ガードレール" in m for m in _messages(scratch_repo))

    edit_platform(lambda data: data.update(toggles={"vm_backup": False}))
    _edit_profile(scratch_repo, lambda toggles: toggles.update(vm_backup=True))
    assert any(
        "config/profiles/" in message and "/toggles/vm_backup: いまは有効にできません" in message
        for message in _messages(scratch_repo)
    )


def test_log_replication_needs_a_secondary_region(scratch_repo: RepoPaths, edit_platform) -> None:
    """複製先は、セカンダリのリージョン。ないのに有効にすると、ワークスペースを作れない。"""
    edit_platform(lambda data: data.update(toggles={"log_replication": True}))
    assert not any("複製先がない" in message for message in _messages(scratch_repo))

    def primary_only(data: dict) -> None:
        data["regions"] = {
            name: region for name, region in data["regions"].items() if region["role"] == "primary"
        }

    edit_platform(primary_only)
    found = [problem for problem in validate_config(scratch_repo) if "複製先がない" in str(problem)]
    assert [problem.location for problem in found] == ["/toggles/log_replication"]


def test_policy_gates_use_existing_toggles(scratch_repo: RepoPaths) -> None:
    path = scratch_repo.config / "policy.yaml"
    path.write_text(
        "removed_assignments:\n"
        "  - {reason: x, assignments: [B]}\n"
        "gated_assignments:\n"
        "  - {toggle: nothing, reason: x, assignments: [A]}\n"
        "  - {toggle: vm_backup, reason: x, assignments: [A, B]}\n",
        encoding="utf-8",
    )

    messages = _messages(scratch_repo)

    assert any("切り替え項目 'nothing' はありません" in message for message in messages)
    assert any("割り当て A が重複" in message for message in messages)
    # 使わないと決めた割り当てを、切り替え項目の側にも書くことはできない。
    assert any("割り当て B が重複" in message for message in messages)


@pytest.mark.req("FR-SEC-08")
def test_benchmark_exemptions_are_checked(scratch_repo: RepoPaths) -> None:
    path = scratch_repo.config / "policy.yaml"
    guid = "a451c1ef-c6ca-483d-87ed-f49761e3ffb5"
    item = {"category": "waiver", "reason": "基盤の設計で決めた理由。", "policies": [guid]}

    def messages(*items: dict) -> list[str]:
        data = config.read_yaml(path)
        data["benchmark_exemptions"] = list(items)
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return _messages(scratch_repo)

    assert messages({"name": "roles", **item}) == []
    assert messages({"name": "roles", "management_groups": ["root", "corp"], **item}) == []
    # 同じ名前、同じポリシーを、2 つの項目に書かない。
    assert any(
        "名前 'roles' が重複" in m
        for m in messages({"name": "roles", **item}, {"name": "roles", **item})
    )
    assert any(
        f"ポリシー {guid} が重複" in m
        for m in messages({"name": "first", **item}, {"name": "second", **item})
    )
    # 自動で除外するもの（alz-overlap）と、同じ名前にしない。
    assert messages({"name": "alz-overlap", **item})
    assert any(
        "管理グループ 'nowhere' はありません" in m
        for m in messages({"name": "roles", "management_groups": ["nowhere"], **item})
    )
    assert any(
        "切り替え項目 'nothing' はありません" in m
        for m in messages({"name": "roles", "toggle": "nothing", **item})
    )
    # ポリシーは、定義の名前（GUID）で書く。
    assert messages({"name": "roles", **item, "policies": ["useRbacRulesMonitoring"]})


@pytest.mark.req("FR-SEC-08")
def test_benchmark_exemptions_added_by_administrators_do_not_repeat_the_designed_ones(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """運用で足す除外（settings.yaml）は、基盤の設計で決めたもの（policy.yaml）と重ねないこと。"""
    designed = config.read_yaml(scratch_repo.config / "policy.yaml")["benchmark_exemptions"][0]
    item = {"category": "waiver", "reason": "基盤の全体で、まとめて除外する。"}

    def messages(*items: dict) -> list[str]:
        edit_platform(lambda data: data.update(benchmark_exemptions=list(items)))
        return _messages(scratch_repo)

    guid = "8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54"
    assert messages({"name": "storage-shared-key", "policies": [guid], **item}) == []
    assert any(
        f"名前 '{designed['name']}' が重複" in m
        for m in messages({"name": designed["name"], "policies": [guid], **item})
    )
    assert any(
        f"ポリシー {designed['policies'][0]} が重複" in m
        for m in messages({"name": "again", "policies": designed["policies"][:1], **item})
    )
    # 切り替え項目に合わせて効かせるのは、基盤の設計で決めるものだけ。
    assert messages(
        {"name": "storage-shared-key", "policies": [guid], "toggle": "vm_backup", **item}
    )


@pytest.mark.req("FR-SEC-02")
def test_defender_plan_tiers_are_exclusive(scratch_repo: RepoPaths, landing_zones) -> None:
    """同じプランの段階（サーバーの P1 と P2）は、どちらか 1 つだけ選べること。"""
    both = ["servers_p1", "servers_p2"]

    assert any(
        "どちらか 1 つ" in message
        for message in landing_zones(shop__yaml=_zone(defender_plans=both))
    )
    # 1 つも有効にしない、という指定はできる。
    assert landing_zones(shop__yaml=_zone(defender_plans=[])) == []
    assert landing_zones(shop__yaml=_zone(defender_plans=["servers_p2", "storage"])) == []
    # 一覧にない名前は書けない。
    assert landing_zones(shop__yaml=_zone(defender_plans=["everything"])) != []

    _edit_profile(scratch_repo, lambda toggles: toggles.update(defender_plans=both))
    assert any("servers_p1 と servers_p2" in message for message in _messages(scratch_repo))


# --- 払い出しの定義 -------------------------------------------------------------

LANDING_ZONE = {
    "display_name": "営業ポータル",
    "owner": "owner@contoso.co.jp",
    "management_group": "corp",
    "subscription_id": "77777777-7777-7777-7777-777777777777",
    "budget": 3000,
    "access": [
        {
            "principal_id": "88888888-8888-8888-8888-888888888888",
            "principal_type": "Group",
            "role": "owner",
        }
    ],
    "networks": {"japaneast": {"size": 24, "subnets": [{"name": "snet-app", "size": 26}]}},
}


@pytest.fixture
def landing_zones(scratch_repo: RepoPaths) -> Callable[..., list[str]]:
    """作業用リポジトリの払い出しの定義を、渡したものだけにして検査する。値が文字列なら、そのまま書く。"""

    def check(**files: dict | str) -> list[str]:
        directory = scratch_repo.config / "landing-zones"
        for path in directory.glob("*"):
            path.unlink()
        for name, content in files.items():
            text = content if isinstance(content, str) else yaml.safe_dump(content)
            (directory / name.replace("__", ".")).write_text(text, encoding="utf-8")
        return [message for message in _messages(scratch_repo) if "landing-zones/" in message]

    return check


def _zone(**changes: object) -> dict:
    return {key: value for key, value in {**LANDING_ZONE, **changes}.items() if value is not None}


@pytest.mark.req("FR-VND-01")
def test_landing_zone_definition_passes(landing_zones) -> None:
    assert landing_zones(**{"sales-portal__yaml": LANDING_ZONE}) == []
    assert landing_zones() == []


@pytest.mark.req("FR-VND-01")
@pytest.mark.parametrize(
    "name",
    ["Sales__yaml", "ab__yaml", "sales_portal__yaml", "sales-portal__yml", "a" * 31 + "__yaml"],
)
def test_landing_zone_file_name_is_the_name(landing_zones, name: str) -> None:
    """ファイル名が払い出しの名前になる。リソース名に使える形だけを受け付ける。"""
    assert any("ファイル名" in message for message in landing_zones(**{name: LANDING_ZONE}))


@pytest.mark.req("FR-VND-01")
def test_landing_zone_definition_follows_the_schema(landing_zones) -> None:
    assert landing_zones(**{"shop__yaml": _zone(management_group="platform")})
    assert landing_zones(**{"shop__yaml": _zone(owner=None)})
    assert landing_zones(**{"shop__yaml": _zone(unknown=1)})


@pytest.mark.req("FR-VND-02")
def test_new_subscription_needs_a_platform_that_can_create_one(
    landing_zones, edit_platform
) -> None:
    """サブスクリプションを新しく作れるのは、請求先を決めた基盤だけ。既存のものを使うなら要らない。"""
    new = _zone(subscription_id=None)

    edit_platform(lambda data: data.pop("new_subscriptions"))
    assert any("new_subscriptions" in message for message in landing_zones(**{"shop__yaml": new}))

    edit_platform(lambda data: data.update(new_subscriptions=True))
    assert landing_zones(**{"shop__yaml": new}) == []


@pytest.mark.req("FR-VND-02")
def test_landing_zone_does_not_take_a_subscription_in_use(landing_zones, repo: RepoPaths) -> None:
    """基盤が使っているサブスクリプションと、ほかの払い出しのサブスクリプションは使えない。"""
    platform = yaml.safe_load((repo.config / "platform.yaml").read_text(encoding="utf-8"))
    for subscription_id in (
        platform["subscriptions"]["management"],
        platform["control_plane"]["subscription_id"],
    ):
        found = landing_zones(**{"shop__yaml": _zone(subscription_id=subscription_id)})
        assert any("基盤が使っている" in message for message in found)

    found = landing_zones(**{"shop__yaml": LANDING_ZONE, "shop-two__yaml": LANDING_ZONE})
    assert any("同じサブスクリプション" in message for message in found)


@pytest.mark.req("FR-VND-07")
def test_removed_landing_zone_frees_its_subscription(landing_zones) -> None:
    """取り消した払い出しのサブスクリプションは、ほかの払い出しに回せる。定義の形は、同じように確かめる。"""
    removed = _zone(removed=True)

    assert landing_zones(**{"old__yaml": removed, "new__yaml": LANDING_ZONE}) == []
    assert landing_zones(**{"old__yaml": _zone(removed="yes")})


@pytest.mark.req("FR-VND-03")
def test_landing_zone_access_has_no_duplicates(landing_zones) -> None:
    twice = _zone(access=LANDING_ZONE["access"] * 2)
    assert any("重複" in message for message in landing_zones(**{"shop__yaml": twice}))


@pytest.mark.req("FR-VND-03", "FR-IAM-07")
def test_landing_zone_access_can_name_a_defined_team(
    landing_zones, scratch_repo: RepoPaths
) -> None:
    """チームは、チームのグループに割り当てる。定義のないチームと、重複は誤り。"""
    teams = scratch_repo.config / config.TEAMS_DIR
    teams.mkdir(exist_ok=True)
    (teams / "sales-portal.yaml").write_text(
        yaml.safe_dump(TEAM, allow_unicode=True), encoding="utf-8"
    )
    team = {"team": "sales-portal", "role": "contributor"}
    assert landing_zones(**{"shop__yaml": _zone(access=[team])}) == []

    found = landing_zones(**{"shop__yaml": _zone(access=[team | {"team": "nobody"}])})
    assert any("config/teams/nobody.yaml" in message for message in found)
    assert any("重複" in m for m in landing_zones(**{"shop__yaml": _zone(access=[team, team])}))
    # チームと、オブジェクト ID の両方は書けない。
    both = team | LANDING_ZONE["access"][0]
    assert landing_zones(**{"shop__yaml": _zone(access=[both])})


@pytest.mark.req("FR-VND-03", "FR-IAM-07", "FR-IAM-08")
def test_landing_zone_access_can_name_an_application_of_a_defined_team(
    landing_zones, scratch_repo: RepoPaths
) -> None:
    """チームのアプリは、<チーム>/<アプリ> で書き、そのサービスプリンシパルに割り当てる。

    定義のないチームと、チームの定義にないアプリ、重複は誤り。
    """
    teams = scratch_repo.config / config.TEAMS_DIR
    teams.mkdir(exist_ok=True)
    (teams / "sales-portal.yaml").write_text(
        yaml.safe_dump(TEAM, allow_unicode=True), encoding="utf-8"
    )
    application = {"application": "sales-portal/web", "role": "contributor"}
    team = {"team": "sales-portal", "role": "contributor"}
    # チームと、そのチームのアプリは、別の相手。
    assert landing_zones(**{"shop__yaml": _zone(access=[application, team])}) == []

    def found(*access: dict) -> list[str]:
        return landing_zones(**{"shop__yaml": _zone(access=list(access))})

    nobody = found(application | {"application": "nobody/web"})
    assert any("/access/0/application" in m and "teams/nobody.yaml" in m for m in nobody)
    missing = found(application | {"application": "sales-portal/api"})
    assert any("/access/0/application" in m and "アプリ api がありません" in m for m in missing)
    assert any(
        "アプリ sales-portal/web の contributor が重複" in m for m in found(*[application] * 2)
    )
    # 書き方は <チーム>/<アプリ>。チームやオブジェクト ID と一緒には書けない。
    for wrong in (
        application | {"application": "sales-portal"},
        application | {"application": "sales-portal/web/x"},
        application | team,
        application | LANDING_ZONE["access"][0],
    ):
        assert found(wrong), wrong


# --- チームの定義 -----------------------------------------------------------------

TEAM = {
    "display_name": "営業ポータルの開発チーム",
    "admins": ["sato@contoso.example"],
    "applications": [
        {
            "name": "web",
            "display_name": "営業ポータル",
            "web_redirect_uris": ["https://sales.contoso.example/.auth/login/aad/callback"],
            "federated_credentials": [
                {
                    "name": "github-production",
                    "github": {"repository": "contoso/sales", "environment": "production"},
                },
                {
                    "name": "app",
                    "managed_identity": "12345678-1234-1234-1234-123456789012",
                },
            ],
        }
    ],
}


@pytest.fixture
def teams(scratch_repo: RepoPaths) -> Callable[..., list[str]]:
    """作業用リポジトリのチームの定義を、渡したものだけにして検査する。"""

    def check(**files: dict) -> list[str]:
        directory = scratch_repo.config / config.TEAMS_DIR
        directory.mkdir(exist_ok=True)
        for path in directory.glob("*"):
            path.unlink()
        # 払い出しの定義は、チームを指定していないものだけにする。
        for path in (scratch_repo.config / "landing-zones").glob("*"):
            path.unlink()
        for name, content in files.items():
            (directory / name.replace("__", ".")).write_text(
                yaml.safe_dump(content, allow_unicode=True), encoding="utf-8"
            )
        return [message for message in _messages(scratch_repo) if "teams/" in message]

    return check


def _application(**changes: object) -> dict:
    return {**TEAM["applications"][0], **changes}


@pytest.mark.req("FR-IAM-07", "FR-IAM-08")
def test_team_definition_passes(teams) -> None:
    assert teams(**{"sales-portal__yaml": TEAM}) == []
    assert teams() == []


@pytest.mark.req("FR-IAM-07")
@pytest.mark.parametrize("name", ["Sales__yaml", "ab__yaml", "a_b__yaml", "a" * 21 + "__yaml"])
def test_team_file_name_is_the_name(teams, name: str) -> None:
    assert any("ファイル名" in message for message in teams(**{name: TEAM}))


@pytest.mark.req("FR-IAM-07")
def test_team_administrators_can_be_written_as_object_ids(teams) -> None:
    """公開のリポジトリに、人の名前を残したくないとき。"""
    admins = ["12345678-1234-1234-1234-123456789012"]
    assert teams(sales__yaml={**TEAM, "admins": admins}) == []


@pytest.mark.req("FR-IAM-07", "FR-IAM-08")
@pytest.mark.parametrize(
    "team",
    [
        {**TEAM, "admins": []},
        {**TEAM, "admins": ["not-an-address"]},
        {**TEAM, "members": ["someone@contoso.example"]},
        {**TEAM, "applications": [_application(web_redirect_uris=["http://insecure.example"])]},
        {**TEAM, "applications": [_application(federated_credentials=[{"name": "none"}])]},
        {
            **TEAM,
            "applications": [
                _application(
                    federated_credentials=[
                        {
                            "name": "both",
                            "github": {"repository": "a/b", "environment": "e"},
                            "managed_identity": "12345678-1234-1234-1234-123456789012",
                        }
                    ]
                )
            ],
        },
        # ID は、所有者とリポジトリの両方を書く。
        {
            **TEAM,
            "applications": [
                _application(
                    federated_credentials=[
                        {
                            "name": "half",
                            "github": {"repository": "a/b", "environment": "e", "owner_id": 1},
                        }
                    ]
                )
            ],
        },
    ],
)
def test_team_definition_follows_the_schema(teams, team: dict) -> None:
    """メンバーは定義に書かない（ポータルで足し引きする）。

    シークレットの代わりの資格情報は、1 つの相手だけを信頼する。
    """
    assert teams(**{"shop__yaml": team})


@pytest.mark.req("FR-IAM-08")
def test_team_application_and_credential_names_are_unique(teams) -> None:
    twice = {**TEAM, "applications": TEAM["applications"] * 2}
    assert any("アプリの名前 web" in m for m in teams(**{"shop__yaml": twice}))

    (github, _) = TEAM["applications"][0]["federated_credentials"]
    same_name = _application(
        federated_credentials=[
            github,
            {**github, "github": {"repository": "a/b", "environment": "e"}},
        ]
    )
    assert any(
        "資格情報の名前" in m
        for m in teams(**{"shop__yaml": {**TEAM, "applications": [same_name]}})
    )
    same_subject = _application(federated_credentials=[github, {**github, "name": "again"}])
    assert any(
        "同じ相手" in m for m in teams(**{"shop__yaml": {**TEAM, "applications": [same_subject]}})
    )


@pytest.mark.req("FR-VND-04")
def test_landing_zone_networks_are_checked(landing_zones) -> None:
    def found(**changes: object) -> str:
        return "\n".join(landing_zones(**{"shop__yaml": _zone(**changes)}))

    assert "sandbox" in found(management_group="sandbox")
    assert found(management_group="sandbox", networks=None) == ""
    assert "regions にない" in found(networks={"westus": {"size": 24}})
    subnet = {"name": "snet-app", "size": 26}
    assert "重複" in found(networks={"japaneast": {"size": 24, "subnets": [subnet, subnet]}})
    assert "収まりません" in found(
        networks={"japaneast": {"size": 26, "subnets": [subnet, {"name": "snet-b", "size": 27}]}}
    )


@pytest.mark.req("FR-VND-06")
def test_ai_networks_are_large_corp_networks_with_room_for_the_platform_subnets(
    landing_zones,
) -> None:
    """AI 用の VNet は /21 以上の corp だけ。基盤のサブネット名は使えず、それも含めて収まる。"""

    def found(network: dict, **changes: object) -> str:
        return "\n".join(
            landing_zones(**{"shop__yaml": _zone(networks={"japaneast": network}, **changes)})
        )

    assert found({"size": 21, "ai": True}) == ""
    assert found({"size": 20, "ai": True, "subnets": [{"name": "snet-app", "size": 22}]}) == ""
    assert "/21 以上" in found({"size": 22, "ai": True})
    assert "corp にだけ" in found({"size": 21, "ai": True}, management_group="online")
    assert "基盤が作ります" in found(
        {"size": 21, "ai": True, "subnets": [{"name": "snet-agents", "size": 26}]}
    )
    # 基盤が足すファイアウォールのルールと、同じ名前は使えない。
    rule = {"name": "ai-identity", "description": "重なる", "type": "application"}
    assert "基盤が足します" in found({"size": 21, "ai": True}, firewall_rules=[rule])
    # 基盤のサブネット（/24、/26 が 2 つ、/27）のあとに、/21 の残りより大きいものは入らない。
    assert "収まりません" in found(
        {"size": 21, "ai": True, "subnets": [{"name": "snet-app", "size": 21}]}
    )


@pytest.mark.req("FR-NET-17")
def test_custom_dns_zones_sit_under_the_suffixes_and_do_not_overlap(landing_zones) -> None:
    """カスタムの Private DNS ゾーンは、決めた末尾の下にだけ作れ、ほかのゾーンと重ならないこと。"""

    def found(**files: list[str]) -> list[str]:
        return landing_zones(
            **{
                f"{name}__yaml": _zone(
                    private_dns_zones=zones,
                    subscription_id=f"7777777{index}-7777-7777-7777-777777777777",
                )
                for index, (name, zones) in enumerate(files.items())
            }
        )

    # 既定の末尾は internal（config/settings.yaml）。
    assert found(shop=["shop.internal", "app.billing.internal"]) == []
    assert "internal" in "".join(found(shop=["shop.example.com"]))
    # 末尾そのものは作れない（スキーマが、ラベル 2 つ以上を求める）。
    assert found(shop=["internal"]) != []
    # Private Link の名前。
    assert "privatelink" in "".join(found(shop=["privatelink.shop.internal"]))
    # ほかの払い出しと、同じ名前と、上下の関係にある名前。両方に出る。
    same = found(shop=["shop.internal"], sales=["shop.internal"])
    assert len(same) == 2
    assert all("同じ名前" in message for message in same)
    nested = found(shop=["app.shop.internal"], sales=["shop.internal"])
    assert len(nested) == 2
    assert all("重なります" in message for message in nested)
    # 同じ払い出しの中でも、上下の関係にある名前は作れない。
    assert len(found(shop=["shop.internal", "app.shop.internal"])) == 2
    # 取り消した払い出しのゾーンは、数えない（次の apply で消える）。
    assert (
        landing_zones(
            shop__yaml=_zone(private_dns_zones=["shop.internal"]),
            sales__yaml=_zone(
                private_dns_zones=["shop.internal"],
                subscription_id="77777770-7777-7777-7777-777777777777",
                removed=True,
            ),
        )
        == []
    )
    # sandbox には作れない。
    assert "sandbox" in "".join(
        landing_zones(
            shop__yaml=_zone(
                management_group="sandbox", networks=None, private_dns_zones=["shop.internal"]
            )
        )
    )


@pytest.mark.req("FR-NET-17")
def test_custom_dns_suffixes_do_not_overlap_the_shared_zones(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    """カスタムのゾーンの末尾に、基盤の共有のゾーンと重なる名前（Azure の名前）を書けないこと。"""
    edit_platform(lambda data: data.update(custom_dns_suffixes=["internal", "windows.net"]))
    messages = _messages(scratch_repo)

    assert any(
        "custom_dns_suffixes/1" in message and "重なります" in message for message in messages
    )
    assert not any("custom_dns_suffixes/0" in message for message in messages)


@pytest.mark.req("FR-NET-17")
def test_custom_dns_zones_need_suffixes(
    scratch_repo: RepoPaths, edit_platform, landing_zones
) -> None:
    """末尾を決めていなければ、カスタムのゾーンは作れないこと。"""
    edit_platform(lambda data: data.pop("custom_dns_suffixes", None))

    assert "custom_dns_suffixes" in "".join(
        landing_zones(shop__yaml=_zone(private_dns_zones=["shop.internal"]))
    )


# --- ファイアウォールのルール --------------------------------------------------------

FIREWALL_RULE = {
    "name": "shop-api",
    "description": "決済の API",
    "type": "application",
    "fqdns": ["api.pay.example.com"],
}


@pytest.mark.req("FR-NET-18")
def test_landing_zone_firewall_rules_are_checked_and_only_for_corp_networks(
    landing_zones,
) -> None:
    assert landing_zones(shop__yaml=_zone(firewall_rules=[FIREWALL_RULE])) == []
    wrong = {**FIREWALL_RULE, "addresses": ["10.0.0.1"]}
    assert any(
        "/firewall_rules/0/addresses" in message
        for message in landing_zones(shop__yaml=_zone(firewall_rules=[wrong]))
    )
    # ファイアウォールを通るのは、ハブにつながる corp の VNet だけ。
    for changes in ({"management_group": "online"}, {"networks": None}):
        messages = landing_zones(shop__yaml=_zone(firewall_rules=[FIREWALL_RULE], **changes))
        assert any("corp だけ" in message for message in messages), changes


@pytest.mark.req("FR-NET-18")
def test_common_firewall_rules_and_forwarding_rules_are_checked(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    forwarding = {"name": "onprem", "domain": "corp.example.com", "servers": ["192.168.1.10"]}

    def edit(data: dict) -> None:
        data["firewall_rules"] = [
            *data["firewall_rules"],
            {**FIREWALL_RULE, "direction": "outbound"},
        ]
        data["dns_forwarding_rules"] = [forwarding, forwarding]

    edit_platform(edit)
    messages = _messages(scratch_repo)

    rule = len(config.read_yaml(scratch_repo.config / config.SETTINGS_FILE)["firewall_rules"]) - 1
    assert any(f"/firewall_rules/{rule}/direction" in message for message in messages)
    assert any("/dns_forwarding_rules" in message and "onprem" in message for message in messages)


@pytest.mark.req("FR-VND-04")
@pytest.mark.parametrize(
    ("size", "subnets", "expected"),
    [
        (24, [], True),
        (24, [26, 26, 26, 26], True),
        (24, [26, 26, 26, 26, 28], False),
        # 範囲は Azure が空きから選ぶので、並べる順番は関係ない。
        (24, [27, 25, 26, 27], True),
        (24, [27, 25, 26, 26], False),
        (26, [26], True),
        (26, [25], False),
    ],
)
def test_subnets_fit_by_their_total(size: int, subnets: list[int], expected: bool) -> None:
    assert fits(size, subnets) is expected


# --- ポリシーの適用除外 -----------------------------------------------------------

EXEMPTION = {
    "name": "disks-without-customer-key",
    "assignment": "landingzones/Enforce-Encrypt-CMK0",
    "policies": ["Deny-OsAndDataDisk-Cmk"],
    "category": "waiver",
    "reason": "検証用で、守るべきデータを置かない。",
    "expires": "2027-03-31",
}


def _exemption(**changes: object) -> dict:
    return {key: value for key, value in {**EXEMPTION, **changes}.items() if value is not None}


def _in(days: int) -> str:
    return (exemptions.today() + datetime.timedelta(days=days)).isoformat()


@pytest.mark.req("FR-GOV-04")
def test_exemption_needs_a_reason_but_not_an_expiry(landing_zones) -> None:
    def found(**changes: object) -> list[str]:
        item = _exemption(**{"expires": _in(90), **changes})
        return landing_zones(shop__yaml=_zone(exemptions=[item]))

    assert found() == []
    assert found(policies=None) == []
    # 期限は任意。書かなければ、外すまで効く。
    assert found(expires=None) == []
    for required in ("reason", "category", "assignment", "name"):
        assert found(**{required: None}), required
    assert found(category="forever")
    assert found(reason="なんとなく")
    assert found(assignment="Enforce-Encrypt-CMK0")
    assert found(policies=[])


@pytest.mark.req("FR-GOV-04")
def test_exemption_expiry_is_a_real_date(landing_zones) -> None:
    def found(expires: str) -> str:
        return "\n".join(landing_zones(shop__yaml=_zone(exemptions=[_exemption(expires=expires)])))

    # 先の日付に、上限はない。
    assert found(_in(3 * 365)) == ""
    # 期限を過ぎた項目は、誤りにしない（もう効いていない。毎日の検査が知らせる）。
    assert found(_in(-1)) == ""
    assert "存在しない日付" in found("2027-02-30")
    assert found("2027/03/31")
    assert found("2027-03-31T00:00:00Z")


@pytest.mark.req("FR-GOV-04")
def test_exemption_expiry_may_be_written_without_quotes(landing_zones) -> None:
    """YAML に日付を引用符なしで書いても、同じ日付として読むこと。"""
    text = yaml.safe_dump(_zone(exemptions=[_exemption(expires="EXPIRES")]), allow_unicode=True)
    assert "EXPIRES" in text

    assert landing_zones(shop__yaml=text.replace("EXPIRES", _in(90))) == []


@pytest.mark.req("FR-GOV-04")
def test_exemption_targets_an_assignment_that_applies_to_the_landing_zone(landing_zones) -> None:
    def found(group: str, **zone: object) -> str:
        item = _exemption(assignment=f"{group}/Some-Assignment", expires=_in(90))
        return "\n".join(landing_zones(shop__yaml=_zone(exemptions=[item], **zone)))

    # corp の払い出しに掛かるのは、corp、その上の landingzones、最上位の割り当て。
    for group in ("corp", "landingzones", "root"):
        assert found(group) == "", group
    for group in ("online", "platform", "sandbox", "elsewhere"):
        assert "掛からない管理グループ" in found(group), group
    assert found("sandbox", management_group="sandbox", networks=None) == ""
    assert "掛からない" in found("landingzones", management_group="sandbox", networks=None)


@pytest.mark.req("FR-GOV-04")
def test_exemption_names_are_unique_and_scopes_are_well_formed(landing_zones) -> None:
    def found(*items: dict) -> str:
        return "\n".join(landing_zones(shop__yaml=_zone(exemptions=list(items))))

    one = _exemption(expires=_in(90))
    assert "重複" in found(one, one)
    assert found(one, _exemption(name="another-one", expires=_in(90))) == ""
    assert found(_exemption(expires=_in(90), resource_group="rg-web")) == ""
    resource = "Microsoft.Storage/storageAccounts/stweb001"
    assert found(_exemption(expires=_in(90), resource_group="rg-web", resource=resource)) == ""
    # リソースだけでは、場所が決まらない。
    assert found(_exemption(expires=_in(90), resource=resource))
    assert found(_exemption(expires=_in(90), resource_group="rg-web", resource="stweb001"))


@pytest.mark.req("FR-GOV-04")
def test_benchmark_exemption_names_policies_instead_of_an_assignment(landing_zones) -> None:
    def found(*items: dict) -> str:
        return "\n".join(landing_zones(shop__yaml=_zone(exemptions=list(items))))

    guid = "a451c1ef-c6ca-483d-87ed-f49761e3ffb5"
    benchmark = _exemption(name="custom-roles", assignment=None, policies=None, mcsb=[guid])

    assert found(benchmark) == ""
    assert found({**benchmark, "resource_group": "rg-web"}) == ""
    # 割り当てか MCSB のポリシーの、どちらか一方。
    assert "どちらか一方" in found({**benchmark, "assignment": "root/Deploy-ASC-Monitoring"})
    assert "どちらか一方" in found(_exemption(assignment=None, policies=None))
    # ポリシーの参照 ID（policies）は、割り当てを書いたときだけ。
    assert found({**benchmark, "policies": ["useRbacRulesMonitoring"]})
    # ポリシーの定義の名前（GUID）で書く。
    assert found({**benchmark, "mcsb": ["useRbacRulesMonitoring"]})
    assert found({**benchmark, "mcsb": []})
    # Azure に作る名前（<名前>-<版>）が、ほかの適用除外と重ならないこと。
    assert "重複" in found(benchmark, _exemption(name="custom-roles-v2", expires=_in(90)))


@pytest.mark.req("FR-AGT-13")
def test_weekly_agent_limit_cannot_be_below_the_window(
    scratch_repo: RepoPaths, edit_platform
) -> None:
    edit_platform(lambda data: data["agents"].update(window_yen=600, weekly_yen=500))
    assert any("週の枠で使える量は" in message for message in _messages(scratch_repo))


@pytest.mark.req("NFR-CST-08")
def test_agents_use_only_listed_models_with_prices(scratch_repo: RepoPaths) -> None:
    path = scratch_repo.config / config.AGENTS_FILE
    data = config.read_yaml(path)
    data["agents"]["consult"] = "gpt-unknown"
    data["models"].append(dict(data["models"][0]))
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    messages = _messages(scratch_repo)
    assert any("モデル gpt-unknown は models にありません" in message for message in messages)
    assert any(f"モデル {data['models'][0]['name']} が重複しています" in m for m in messages)

    del data["models"][0]["price"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert any("price" in message for message in _messages(scratch_repo))


def _purchase(**changes: object) -> dict:
    item = {
        "name": "web-vm",
        "resource_type": "VirtualMachines",
        "sku": "Standard_D2s_v5",
        "location": "japaneast",
        "quantity": 2,
        "term": "P1Y",
        "billing": "monthly",
        "reason": "Web の VM を 1 年は動かし続けるため。",
    }
    return {key: value for key, value in {**item, **changes}.items() if value is not None}


@pytest.mark.req("FR-VND-09")
def test_purchases_are_checked(landing_zones) -> None:
    def found(*items: dict) -> str:
        return "\n".join(landing_zones(shop__yaml=_zone(purchases=list(items))))

    one = _purchase()
    assert found(one) == ""
    assert found(one, _purchase(name="web-vm-2", term="P3Y", billing="upfront")) == ""
    assert "重複" in found(one, one)
    # 基盤のリージョンでしか買わない。
    assert "regions にないリージョン" in found(_purchase(location="eastus"))
    # 種類、期間、支払い、数、理由は、決めた値だけ。
    for wrong in (
        _purchase(resource_type="SavingsPlan"),
        _purchase(term="P5Y"),
        _purchase(billing="yearly"),
        _purchase(quantity=0),
        _purchase(reason="安いので"),
        _purchase(reason=None),
        _purchase(name="Web_VM"),
    ):
        assert found(wrong), wrong
    # 空の一覧は書かない（購入がないなら、項目ごと書かない）。
    assert found()


@pytest.mark.req("FR-VND-09")
def test_purchases_without_a_region_are_the_global_kinds_only(landing_zones) -> None:
    """Cosmos DB や Defender for Cloud の事前購入など、リージョンのない予約がある。"""

    def found(*items: dict) -> str:
        return "\n".join(landing_zones(shop__yaml=_zone(purchases=list(items))))

    defender = _purchase(
        resource_type="MDC", sku="mdc_25000_mdc_commit_units", location=None, quantity=1
    )
    assert found({**defender, "billing": "upfront"}) == ""
    assert found({**defender, "location": "japaneast"})
    assert found(_purchase(location=None))
    # 1 か月の期間（プロビジョニング済みスループット）。
    # 選べるかは、承認の前の検査がカタログで確かめる。
    model = _purchase(resource_type="OpenAIPTU", sku="openai_provisioned_managed_global")
    assert found({**model, "quantity": 15, "term": "P1M", "billing": "upfront"}) == ""
