from __future__ import annotations

import json
import re

import pytest
import yaml

from alzkit import config, library
from alzkit.paths import RepoPaths

ARCHITECTURES = "lib/architecture_definitions"


def _architecture(repo: RepoPaths, key: str) -> dict:
    platform = config.load(repo.config)
    return library.architecture(platform, config.load_hierarchy(repo.config), key)


@pytest.mark.req("FR-GOV-01")
def test_architecture_lists_every_group_under_the_existing_top_group(repo: RepoPaths) -> None:
    definition = _architecture(repo, "root")
    groups = {group["id"]: group for group in definition["management_groups"]}

    assert definition["name"] == "alz-hierarchy"
    # 最上位は種まきが作るので、プロバイダーには「既にある」と伝える。
    assert groups["alz"]["exists"] is True and groups["alz"]["parent_id"] is None
    assert groups["alz"]["archetypes"] == ["root", "root_custom", "amba_root"]
    assert all(not group["exists"] for key, group in groups.items() if key != "alz")
    assert groups["alz-corp"]["parent_id"] == "alz-landingzones"
    assert groups["alz-corp"]["archetypes"] == ["corp"]
    assert len(groups) == 11


@pytest.mark.req("FR-GOV-03")
def test_both_hierarchies_apply_the_same_archetypes(repo: RepoPaths) -> None:
    """検証用の階層に、本番と同じポリシーのまとまりを適用すること。"""

    def archetypes(key: str, top_id: str) -> dict[str, list[str]]:
        return {
            group["id"].removeprefix(top_id): group["archetypes"]
            for group in _architecture(repo, key)["management_groups"]
        }

    assert archetypes("root", "alz") == archetypes("canary", "alz-canary")


def test_generate_writes_what_check_expects(scratch_repo: RepoPaths) -> None:
    directory = scratch_repo.root / ARCHITECTURES
    for path in directory.iterdir():
        path.unlink()
    (directory / "old.alz_architecture_definition.json").write_text("{}", encoding="utf-8")

    problems = library.check(scratch_repo)
    assert [problem.message[:10] for problem in problems] == [
        "ファイルがありません",
        "ファイルがありません",
        "設定にない階層の定義",
    ]

    changed = library.generate(scratch_repo)

    assert sorted(path.name for path in changed) == [
        "alz-canary-hierarchy.alz_architecture_definition.json",
        "alz-hierarchy.alz_architecture_definition.json",
        "old.alz_architecture_definition.json",
    ]
    assert library.check(scratch_repo) == []
    assert library.generate(scratch_repo) == []


def test_check_reports_definitions_that_no_longer_match_the_config(
    scratch_repo: RepoPaths,
) -> None:
    path = scratch_repo.config / "management-groups.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["management_groups"].append(
        {"name": "extra", "display_name": "Extra", "archetypes": ["sandbox"]}
    )
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    problems = library.check(scratch_repo)

    assert len(problems) == 2
    assert all("合っていません" in problem.message for problem in problems)


@pytest.mark.req("FR-GOV-02")
def test_alz_library_version_is_pinned(repo: RepoPaths) -> None:
    """ALZ ライブラリを、版を固定して参照していること。"""
    metadata = json.loads((repo.lib / "alz_library_metadata.json").read_text(encoding="utf-8"))

    assert metadata["dependencies"], "ALZ ライブラリへの参照がありません"
    for dependency in metadata["dependencies"]:
        assert re.fullmatch(r"\d{4}\.\d{2}\.\d+", dependency["ref"]), dependency


@pytest.mark.req("FR-GOV-06")
def test_platform_resources_without_the_common_tag_are_audited(repo: RepoPaths) -> None:
    """基盤のサブスクリプションで、deployed_by タグのないリソースを検出すること。"""
    archetype = json.loads(
        (
            repo.lib / "archetype_definitions" / "platform_custom.alz_archetype_definition.json"
        ).read_text(encoding="utf-8")
    )
    assert "platform_custom" in config.load_hierarchy(repo.config).group("platform").archetypes

    for name in archetype["policy_assignments"]:
        path = repo.lib / "policy_assignments" / f"{name}.alz_policy_assignment.json"
        assignment = json.loads(path.read_text(encoding="utf-8"))
        assert assignment["name"] == name and len(name) <= 24
        properties = assignment["properties"]
        assert properties["parameters"]["mandatoryTags"]["value"] == ["deployed_by"]
        assert properties["parameters"]["effect"]["value"] == "Audit"
    assert len(archetype["policy_assignments"]) == 2


def test_local_archetypes_list_what_lib_holds(repo: RepoPaths) -> None:
    """lib/ のアーキタイプと、lib/ の割り当て・定義に、過不足がないこと。"""
    listed: dict[str, set[str]] = {"policy_assignment": set(), "policy_definition": set()}
    for path in (repo.lib / "archetype_definitions").glob("*.alz_archetype_definition.json"):
        archetype = json.loads(path.read_text(encoding="utf-8"))
        assert path.name == f"{archetype['name']}.alz_archetype_definition.json"
        for kind in listed:
            listed[kind] |= set(archetype[f"{kind}s"])

    for kind, names in listed.items():
        suffix = f".alz_{kind}.json"
        files = (repo.lib / f"{kind}s").glob(f"*{suffix}")
        present = {path.name.removesuffix(suffix) for path in files}
        assert names == present, kind
        for name in names:
            content = json.loads((repo.lib / f"{kind}s" / f"{name}{suffix}").read_text("utf-8"))
            assert content["name"] == name


@pytest.mark.req("FR-GOV-01")
def test_assignment_names_fit_the_management_group_limit(repo: RepoPaths) -> None:
    """管理グループに置く割り当ての名前は 24 文字まで（Azure の制限。超えると計画で失敗する）。"""
    suffix = ".alz_policy_assignment.json"
    names = [
        path.name.removesuffix(suffix)
        for path in (repo.lib / "policy_assignments").glob(f"*{suffix}")
    ]
    assert names
    assert [name for name in names if len(name) > 24] == []


@pytest.mark.req("FR-NET-03")
def test_landing_zone_networks_must_take_addresses_from_the_pools(repo: RepoPaths) -> None:
    """利用者の VNet に、基盤の IPAM プール以外からアドレスを取らせないこと。

    定義は最上位に置き、landingzones（corp と online の親）に、拒否で割り当てる。
    """
    name = "Deny-VNet-Without-Ipam"
    lib = repo.lib
    hierarchy = config.load_hierarchy(repo.config)

    def archetype(key: str) -> dict:
        path = lib / "archetype_definitions" / f"{key}.alz_archetype_definition.json"
        return json.loads(path.read_text(encoding="utf-8"))

    assert name in archetype("root_custom")["policy_definitions"]
    assert "root_custom" in hierarchy.root_archetypes
    assert name in archetype("landing_zones_custom")["policy_assignments"]
    assert "landing_zones_custom" in hierarchy.group("landingzones").archetypes
    assert {hierarchy.group(group).parent for group in ("corp", "online")} == {"landingzones"}

    assignment = json.loads(
        (lib / "policy_assignments" / f"{name}.alz_policy_assignment.json").read_text("utf-8")
    )["properties"]
    assert assignment["policyDefinitionId"].endswith(f"/policyDefinitions/{name}")
    assert assignment["enforcementMode"] == "Default"
    assert assignment["parameters"]["effect"]["value"] == "Deny"


def _lib(repo: RepoPaths, kind: str, name: str) -> dict:
    return json.loads((repo.lib / f"{kind}s" / f"{name}.alz_{kind}.json").read_text("utf-8"))


def _like(value: str, pattern: str) -> bool:
    """Azure Policy の like。* は 1 つまで。大文字と小文字は区別しない。"""
    assert pattern.count("*") <= 1, pattern
    regex = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(regex, value, re.IGNORECASE) is not None


def _matches(condition: dict, name: str) -> bool:
    """ポリシーの条件を、リソースの名前だけで評価する（type は Private DNS ゾーンとする）。"""
    if "allOf" in condition:
        return all(_matches(item, name) for item in condition["allOf"])
    if "anyOf" in condition:
        return any(_matches(item, name) for item in condition["anyOf"])
    if "not" in condition:
        return not _matches(condition["not"], name)
    value = {"type": "Microsoft.Network/privateDnsZones", "name": name}[condition["field"]]
    if "equals" in condition:
        return value.lower() == condition["equals"].lower()
    if "like" in condition:
        return _like(value, condition["like"])
    if "notLike" in condition:
        return not _like(value, condition["notLike"])
    if "contains" in condition:
        return condition["contains"].lower() in value.lower()
    raise AssertionError(condition)


@pytest.mark.req("FR-NET-15")
def test_spoke_private_dns_zones_are_only_those_services_make(repo: RepoPaths) -> None:
    """利用者のサブスクリプションには、サービスがクラスターやサーバーごとに作るゾーンしか置けないこと。

    サービスの名前の前に、クラスターやサーバーの名前が付いたものだけを許す。ハブにリンクされるので、
    サービス全体の名前を持つゾーン（ほかの人のサーバーの名前まで引けてしまうもの）は許さない。
    """
    name = "Deny-Spoke-Private-DNS-Zones"
    hierarchy = config.load_hierarchy(repo.config)
    assert name in _lib(repo, "archetype_definition", "root_custom")["policy_definitions"]
    landing_zones = _lib(repo, "archetype_definition", "landing_zones_custom")
    assert "Deny-Spoke-Dns-Zones" in landing_zones["policy_assignments"]
    assert "landing_zones_custom" in hierarchy.group("landingzones").archetypes
    assignment = _lib(repo, "policy_assignment", "Deny-Spoke-Dns-Zones")["properties"]
    assert assignment["policyDefinitionId"].endswith(f"/policyDefinitions/{name}")
    assert assignment["enforcementMode"] == "Default"
    assert assignment["parameters"]["effect"]["value"] == "Deny"

    rule = _lib(repo, "policy_definition", name)["properties"]["policyRule"]
    denied = {
        zone: _matches(rule["if"], zone)
        for zone in [
            # サービスが作るもの
            "6c1f0d1e-9b8a-4f7e-8f53-2d7e1c0b9a11.privatelink.japaneast.azmk8s.io",
            "sales.private.japaneast.azmk8s.io",
            "sales-db.private.postgres.database.azure.com",
            "sales-db.private.mysql.database.azure.com",
            # それ以外
            "contoso.internal",
            "privatelink.blob.core.windows.net",
            "privatelink.japaneast.azmk8s.io",
            "private.japaneast.azmk8s.io",
            "hcp.japaneast.azmk8s.io",
            "private.postgres.database.azure.com",
            "sales-db.postgres.database.azure.com",
            "privatelink.postgres.database.azure.com",
        ]
    }
    allowed = [zone for zone, deny in denied.items() if not deny]
    assert allowed == [
        "6c1f0d1e-9b8a-4f7e-8f53-2d7e1c0b9a11.privatelink.japaneast.azmk8s.io",
        "sales.private.japaneast.azmk8s.io",
        "sales-db.private.postgres.database.azure.com",
        "sales-db.private.mysql.database.azure.com",
    ]
    # 大文字で書いても、すり抜けない。
    assert _matches(rule["if"], "PrivateLink.Japaneast.Azmk8s.io")


@pytest.mark.req("FR-NET-16")
def test_spoke_private_dns_zones_are_linked_to_every_hub(repo: RepoPaths) -> None:
    """利用者のサブスクリプションのゾーンを、ハブごとの割り当てで、すべてのハブにリンクすること。

    割り当ては、ハブの数が設定で変わるので、modules/policy（hub-links.tf）が作る。
    修復用の ID のロールは、ポリシーの ID に割り当ててよいもの（config/policy-roles.yaml）に
    入っていること。
    """
    name = "Deploy-Private-DNS-Zone-Hub-Link"
    assert name in _lib(repo, "archetype_definition", "root_custom")["policy_definitions"]
    properties = _lib(repo, "policy_definition", name)["properties"]
    details = properties["policyRule"]["then"]["details"]
    assert properties["parameters"]["effect"]["defaultValue"] == "DeployIfNotExists"
    assert details["type"] == "Microsoft.Network/privateDnsZones/virtualNetworkLinks"
    assert details["existenceCondition"] == {
        "field": "Microsoft.Network/privateDnsZones/virtualNetworkLinks/virtualNetwork.id",
        "equals": "[parameters('hubVirtualNetworkId')]",
    }
    allowed = set(config.load_policy_roles(repo.config))
    roles = {role.rsplit("/", 1)[-1] for role in details["roleDefinitionIds"]}
    assert roles <= allowed
    link = details["deployment"]["properties"]["template"]["resources"][0]
    assert link["properties"]["registrationEnabled"] is False
    # ゾーンにない名前は、インターネットの DNS に問い合わせる（ADR-0006）。
    assert link["properties"]["resolutionPolicy"] == "NxDomainRedirect"

    hub_links = (repo.root / "modules" / "policy" / "hub-links.tf").read_text(encoding="utf-8")
    assert f"policyDefinitions/{name}" in hub_links
    assert 'local.hierarchy.groups["landingzones"].id' in hub_links
    for role in roles:
        assert role in hub_links


def _count_scope_problems(condition: object, outer: str | None = None) -> list[str]:
    """`count.where` の中の `count` が、外側の配列の外を数えていないか。

    Azure は、数えている配列の中にない配列を、内側の `count` で数える定義を受け付けない
    （InvalidCountExpression）。割り当てるまで分からないので、ここで先に見つける。
    """
    problems: list[str] = []
    if isinstance(condition, list):
        for item in condition:
            problems += _count_scope_problems(item, outer)
    elif isinstance(condition, dict):
        count = condition.get("count")
        if isinstance(count, dict) and "field" in count:
            field = count["field"]
            if outer is not None and not field.lower().startswith(outer.lower()):
                problems.append(f"{field} は、{outer} の外の配列")
            problems += _count_scope_problems(count.get("where"), field)
        for key, value in condition.items():
            if key != "count":
                problems += _count_scope_problems(value, outer)
    return problems


@pytest.mark.req("FR-GOV-02")
def test_custom_definitions_count_only_inside_the_array_they_walk(repo: RepoPaths) -> None:
    files = sorted((repo.lib / "policy_definitions").glob("*.json"))
    assert files

    for path in files:
        rule = json.loads(path.read_text(encoding="utf-8"))["properties"]["policyRule"]
        assert _count_scope_problems(rule["if"]) == [], path.name


def test_count_scope_check_finds_the_mistake() -> None:
    """上の検査が、実際に Azure に断られた書き方を見つけること。"""
    prefixes = "Microsoft.Network/virtualNetworks/addressSpace.addressPrefixes[*]"
    allocated = (
        "Microsoft.Network/virtualnetworks/addressSpace"
        ".ipamPoolPrefixAllocations[*].allocatedAddressPrefixes[*]"
    )
    nested = "Microsoft.Network/virtualNetworks/subnets[*].ipConfigurations[*]"
    refused = {"count": {"field": prefixes, "where": {"count": {"field": allocated}, "equals": 0}}}
    accepted = {
        "anyOf": [
            {"count": {"field": prefixes, "where": {"field": prefixes, "notIn": "[field('x')]"}}},
            {
                "count": {
                    "field": "Microsoft.Network/virtualNetworks/subnets[*]",
                    "where": {"count": {"field": nested}, "greater": 0},
                }
            },
        ]
    }

    assert len(_count_scope_problems(refused)) == 1
    assert _count_scope_problems(accepted) == []
