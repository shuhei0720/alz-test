"""基盤設定の検証。

スキーマで形を検証し、そのあとスキーマでは表せない規則を検証する。
`strict` のときは、仮の値（00000000-... の ID、example ドメインのメール）も誤りにする。
"""

from __future__ import annotations

import ipaddress
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from alzkit import config, dns, firewall, library, naming, schema
from alzkit.paths import RepoPaths
from alzkit.problems import Problem, has_errors, repeated
from alzkit.validate_landing_zones import (
    check_defender_plans,
    check_landing_zones,
    check_private_dns,
    check_teams,
)

PLACEHOLDER_GUID = "00000000-0000-0000-0000-000000000000"
PLACEHOLDER_EMAIL_SUFFIXES = (".invalid", ".example", ".test", ".localhost")
PLACEHOLDER_EMAIL_DOMAINS = ("example.com", "example.net", "example.org")


def is_placeholder_email(email: str) -> bool:
    domain = email.rsplit("@", 1)[-1].lower()
    return (
        domain.endswith(PLACEHOLDER_EMAIL_SUFFIXES)
        or domain in PLACEHOLDER_EMAIL_DOMAINS
        or domain.endswith(tuple(f".{d}" for d in PLACEHOLDER_EMAIL_DOMAINS))
    )


def validate_config(paths: RepoPaths, *, strict: bool = False) -> list[Problem]:
    platform_path = paths.config / config.PLATFORM_FILE
    settings_path = paths.config / config.SETTINGS_FILE
    platform_source = paths.relative(platform_path)
    settings_source = paths.relative(settings_path)
    missing = [
        Problem(paths.relative(path), "", "ファイルがありません", english="The file does not exist")
        for path in (platform_path, settings_path)
        if not path.is_file()
    ]
    if missing:
        return missing

    platform = config.read_yaml(platform_path)
    settings = config.read_yaml(settings_path)
    problems = schema.validate(platform, "platform.schema.json", paths.schemas, platform_source)
    problems += schema.validate(settings, "settings.schema.json", paths.schemas, settings_source)

    definitions = config.read_toggle_definitions(paths.schemas)
    profiles: dict[str, Any] = {}
    for profile_path in sorted((paths.config / "profiles").glob("*.yaml")):
        profile = config.read_yaml(profile_path)
        profiles[profile_path.stem] = profile
        source = paths.relative(profile_path)
        found = schema.validate(profile, "profile.schema.json", paths.schemas, source)
        problems += found or _check_profile(profile["toggles"], definitions, source)

    problems += _check_optional_files(paths)

    # 形が正しくないと以降の規則を評価できない。
    if has_errors(problems):
        return problems

    if settings["profile"] not in profiles:
        problems.append(
            Problem(
                settings_source,
                "/profile",
                f"config/profiles/{settings['profile']}.yaml がありません",
                english=f"config/profiles/{settings['profile']}.yaml does not exist",
            )
        )
        return problems
    problems += _check_toggles(
        profiles[settings["profile"]]["toggles"], settings, definitions, settings_source
    )

    region_problems = _check_regions(settings, settings_source)
    region_problems += _check_verified_regions(settings, settings_source)
    region_problems += _check_control_plane_region(paths, settings, settings_source)
    problems += region_problems
    if not region_problems:
        # 予約を入れるプールは、リージョンの範囲から決まる。範囲が読めないと、確かめられない。
        problems += _check_reservations(settings, settings_source)
    problems += _check_subscriptions(platform, platform_source)
    # 予算は、基盤用サブスクリプションのすべてに、過不足なく書く。常設部分（control_plane）は任意
    problems += [
        Problem(
            settings_source,
            f"/budgets/{key}",
            "subscriptions と budgets のキーをそろえてください",
            english="Use the same keys in subscriptions and budgets",
        )
        for key in sorted(
            set(platform["subscriptions"]) ^ (set(settings["budgets"]) - {"control_plane"})
        )
    ]
    if settings["agents"]["weekly_yen"] < settings["agents"]["window_yen"]:
        problems.append(
            Problem(
                settings_source,
                "/agents/weekly_yen",
                "週の枠で使える量は、短い枠で使える量より少なくはできません",
                english="The weekly limit cannot be less than the limit for the short window",
            )
        )
    problems += firewall.check_rules(
        settings.get("firewall_rules", []), settings_source, "/firewall_rules", landing_zone=False
    )
    problems += [
        Problem(
            settings_source,
            "/dns_forwarding_rules",
            f"転送ルールの名前 '{name}' が重なっています",
            english=f"The forwarding rule name '{name}' is used more than once",
        )
        for name, count in Counter(
            rule["name"] for rule in settings.get("dns_forwarding_rules", [])
        ).items()
        if count > 1
    ]
    problems += _check_forwarding_domains(settings, settings_source)
    problems += _check_tags(settings, settings_source)
    problems += _check_placeholders(platform, platform_source, strict=strict)
    problems += _check_placeholder_emails(settings, settings_source, strict=strict)
    policy_path = paths.config / "policy.yaml"
    problems += _check_benchmark_exemptions(
        settings_source,
        settings.get("benchmark_exemptions", []),
        {},
        paths,
        config.read_yaml(policy_path).get("benchmark_exemptions", [])
        if policy_path.is_file()
        else [],
    )
    # ここから先の規則は、2 つのファイルを合わせたものを見る。
    platform = platform | settings
    problems += _check_hierarchy(paths, platform)
    teams, team_problems = check_teams(paths)
    problems += team_problems
    toggles = config.effective_toggles(profiles[settings["profile"]], settings)
    problems += check_landing_zones(paths, platform, teams, firewall_on=toggles["firewall"])
    problems += check_private_dns(paths, platform, settings_source)
    return problems


def _check_optional_files(paths: RepoPaths) -> list[Problem]:
    """platform.yaml 以外の設定ファイル。あれば検証する。"""
    problems: list[Problem] = []

    roles_path = paths.config / "policy-roles.yaml"
    if roles_path.is_file():
        source = paths.relative(roles_path)
        data = config.read_yaml(roles_path)
        found = schema.validate(data, "policy-roles.schema.json", paths.schemas, source)
        if not found:
            found = [
                Problem(
                    source,
                    "/roles",
                    f"ロール {role_id} が重複しています",
                    english=f"The role {role_id} is duplicated",
                )
                for role_id in repeated(role["id"] for role in data["roles"])
            ]
        problems += found

    stacks_path = paths.config / "stacks.yaml"
    if stacks_path.is_file():
        source = paths.relative(stacks_path)
        data = config.read_yaml(stacks_path)
        found = schema.validate(data, "stacks.schema.json", paths.schemas, source)
        if not found:
            found = [
                Problem(
                    source,
                    "/stacks",
                    f"スタック {name} が重複しています",
                    english=f"The stack {name} is duplicated",
                )
                for name in repeated(stack["name"] for stack in data["stacks"])
            ]
            # plan は読み取り専用の ID。apply には使わない。
            found += [
                Problem(
                    source,
                    f"/stacks/{index}/identity",
                    "plan は apply 用の ID に使えません",
                    english="plan cannot be used as the identity for apply",
                )
                for index, stack in enumerate(data["stacks"])
                if stack["identity"] == "plan"
            ]
        problems += found

    zones_path = paths.config / dns.SHARED_ZONES_FILE
    if zones_path.is_file():
        source = paths.relative(zones_path)
        data = config.read_yaml(zones_path)
        problems += schema.validate(data, "private-dns-zones.schema.json", paths.schemas, source)
    else:
        problems.append(
            Problem(
                paths.relative(zones_path),
                "",
                "ファイルがありません",
                english="The file does not exist",
            )
        )

    policy_path = paths.config / "policy.yaml"
    if policy_path.is_file():
        source = paths.relative(policy_path)
        data = config.read_yaml(policy_path)
        found = schema.validate(data, "policy.schema.json", paths.schemas, source)
        if not found:
            keys = config.read_toggle_definitions(paths.schemas)
            found += [
                Problem(
                    source,
                    f"/gated_assignments/{index}/toggle",
                    f"切り替え項目 '{gate['toggle']}' はありません",
                    english=f"The toggle '{gate['toggle']}' does not exist",
                )
                for index, gate in enumerate(data["gated_assignments"])
                if gate["toggle"] not in keys
            ]
            names = Counter(
                name
                for item in (*data["removed_assignments"], *data["gated_assignments"])
                for name in item["assignments"]
            )
            found += [
                Problem(
                    source,
                    "",
                    f"割り当て {name} が重複しています",
                    english=f"The assignment {name} is duplicated",
                )
                for name, count in names.items()
                if count > 1
            ]
            found += _check_benchmark_exemptions(
                source, data.get("benchmark_exemptions", []), keys, paths
            )
        problems += found

    logging_path = paths.config / "logging.yaml"
    if logging_path.is_file():
        problems += schema.validate(
            config.read_yaml(logging_path),
            "logging.schema.json",
            paths.schemas,
            paths.relative(logging_path),
        )

    agents_path = paths.config / config.AGENTS_FILE
    if agents_path.is_file():
        source = paths.relative(agents_path)
        data = config.read_yaml(agents_path)
        found = schema.validate(data, "agents.schema.json", paths.schemas, source)
        if not found:
            found = _check_agent_models(data, source)
        problems += found

    seed_path = paths.config / config.SEED_FILE
    if seed_path.is_file():
        problems += schema.validate(
            config.read_yaml(seed_path),
            "seed.schema.json",
            paths.schemas,
            paths.relative(seed_path),
        )
    return problems


def _check_agent_models(data: Mapping[str, Any], source: str) -> list[Problem]:
    """エージェントと採点に使うモデルは、置くモデル（models）の中から選ぶ。"""
    problems = [
        Problem(
            source,
            "/models",
            f"モデル {name} が重複しています",
            english=f"The model {name} is duplicated",
        )
        for name in repeated(model["name"] for model in data["models"])
    ]
    names = {model["name"] for model in data["models"]}
    uses = {f"/agents/{kind}": name for kind, name in data["agents"].items()}
    uses["/judge"] = data["judge"]
    problems += [
        Problem(
            source,
            pointer,
            f"モデル {name} は models にありません",
            english=f"The model {name} is not in models",
        )
        for pointer, name in uses.items()
        if name not in names
    ]
    return problems


def _check_hierarchy(paths: RepoPaths, platform: Mapping[str, Any]) -> list[Problem]:
    """管理グループの階層（config/management-groups.yaml）と、そこから生成した lib/ の定義。"""
    path = paths.config / "management-groups.yaml"
    if not path.is_file():
        return []
    source = paths.relative(path)
    data = config.read_yaml(path)
    problems = schema.validate(data, "management-groups.schema.json", paths.schemas, source)
    if problems:
        return problems

    hierarchy = config.resolve_hierarchy(data)
    names = Counter(group.name for group in hierarchy.groups)
    for name, count in names.items():
        if count > 1:
            problems.append(
                Problem(
                    source,
                    "/management_groups",
                    f"名前 '{name}' が重複しています",
                    english=f"The name '{name}' is duplicated",
                )
            )
    for name in naming.FIXED_GROUPS:
        if name not in names:
            problems.append(
                Problem(
                    source,
                    "/management_groups",
                    f"管理グループ '{name}' がありません。基盤が、この名前で指します"
                    "（消すことも、名前を変えることもできない）",
                    english=(
                        f"The management group '{name}' is missing. The platform refers to it "
                        "by this name (it cannot be removed or renamed)"
                    ),
                )
            )
    for index, group in enumerate(hierarchy.groups):
        pointer = f"/management_groups/{index}"
        if group.level == 0:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/parent",
                    f"親 '{group.parent}' が、これより前にありません。親を先に書いてください",
                    english=(
                        f"The parent '{group.parent}' does not come before this one. "
                        "Write the parent first"
                    ),
                )
            )
        elif group.level > config.MAX_MANAGEMENT_GROUP_DEPTH:
            problems.append(
                Problem(
                    source,
                    pointer,
                    f"階層が深すぎます（最上位から {group.level} 段。"
                    f"{config.MAX_MANAGEMENT_GROUP_DEPTH} 段まで）",
                    english=(
                        f"The hierarchy is too deep ({group.level} levels below the top; "
                        f"up to {config.MAX_MANAGEMENT_GROUP_DEPTH})"
                    ),
                )
            )

    # 基盤用サブスクリプションは、どれも 1 か所に置く。
    # 置き忘れると、ポリシーが意図どおりに掛からない。
    placed = Counter(key for group in hierarchy.groups for key in group.subscriptions)
    for key in platform["subscriptions"]:
        if placed[key] != 1:
            problems.append(
                Problem(
                    source,
                    "/management_groups",
                    f"基盤用サブスクリプション '{key}' を置く管理グループは、"
                    f"ちょうど 1 つにしてください（現在 {placed[key]} 個）",
                    english=(
                        f"Place the platform subscription '{key}' in exactly one management group "
                        f"(now {placed[key]})"
                    ),
                )
            )
    for key in sorted(set(placed) - set(platform["subscriptions"])):
        problems.append(
            Problem(
                source,
                "/management_groups",
                f"基盤用サブスクリプション '{key}' が config/platform.yaml にありません",
                english=f"The platform subscription '{key}' is not in config/platform.yaml",
            )
        )

    if not has_errors(problems):
        problems += library.check(paths)
    return problems


def _check_benchmark_exemptions(
    source: str,
    items: Sequence[Mapping[str, Any]],
    toggles: Mapping[str, Any],
    paths: RepoPaths,
    taken: Sequence[Mapping[str, Any]] = (),
) -> list[Problem]:
    """MCSB から基盤全体で除外するポリシー（benchmark_exemptions）。

    `taken` は、ほかのファイルに書いてあるもの。運用で足したもの（config/settings.yaml）を
    確かめるときの、config/policy.yaml。
    """
    # root は、最上位の管理グループ。
    groups = {naming.ROOT_GROUP, *config.group_parents(paths.config)}
    problems = []
    names = Counter(item["name"] for item in (*taken, *items))
    for name in dict.fromkeys(item["name"] for item in items):
        if names[name] > 1:
            problems.append(
                Problem(
                    source,
                    "/benchmark_exemptions",
                    f"名前 '{name}' が重複しています",
                    english=f"The name '{name}' is duplicated",
                )
            )
    # 同じポリシーを、2 つの項目に書かない（どちらの理由で除外したのか、分からなくなる）。
    policies = Counter(guid.lower() for item in (*taken, *items) for guid in item["policies"])
    for guid in dict.fromkeys(guid.lower() for item in items for guid in item["policies"]):
        if policies[guid] > 1:
            problems.append(
                Problem(
                    source,
                    "/benchmark_exemptions",
                    f"ポリシー {guid} が重複しています",
                    english=f"The policy {guid} is duplicated",
                )
            )
    for index, item in enumerate(items):
        pointer = f"/benchmark_exemptions/{index}"
        if "toggle" in item and item["toggle"] not in toggles:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/toggle",
                    f"切り替え項目 '{item['toggle']}' はありません",
                    english=f"The toggle '{item['toggle']}' does not exist",
                )
            )
        problems += [
            Problem(
                source,
                f"{pointer}/management_groups",
                f"管理グループ '{group}' はありません",
                english=f"The management group '{group}' does not exist",
            )
            for group in item.get("management_groups", [])
            if group not in groups
        ]
    return problems


def _check_regions(platform: Mapping[str, Any], source: str) -> list[Problem]:
    problems: list[Problem] = []
    regions: Mapping[str, Any] = platform["regions"]

    primaries = [name for name, region in regions.items() if region["role"] == "primary"]
    if len(primaries) != 1:
        problems.append(
            Problem(
                source,
                "/regions",
                f"role: primary のリージョンはちょうど 1 つにしてください（現在 {len(primaries)} 個）",  # noqa: E501
                english=f"Exactly one region must have role: primary (now {len(primaries)})",
            )
        )

    short_names = Counter(region["short_name"] for region in regions.values())
    for short_name, count in short_names.items():
        if count > 1:
            problems.append(
                Problem(
                    source,
                    "/regions",
                    f"short_name '{short_name}' が重複しています",
                    english=f"The short_name '{short_name}' is duplicated",
                )
            )

    spaces: dict[str, ipaddress.IPv4Network] = {}
    for name, region in regions.items():
        pointer = f"/regions/{name}/address_space"
        try:
            space = ipaddress.IPv4Network(region["address_space"])
        except ValueError as error:
            problems.append(
                Problem(
                    source,
                    pointer,
                    f"CIDR として読めません: {error}",
                    english=f"Cannot be read as a CIDR: {error}",
                )
            )
            continue
        if not space.is_private or not 8 <= space.prefixlen <= 20:
            problems.append(
                Problem(
                    source,
                    pointer,
                    "プライベートアドレスの /8〜/20 にしてください",
                    english="Use a private address range from /8 to /20",
                )
            )
        for other, taken in spaces.items():
            if space.overlaps(taken):
                problems.append(
                    Problem(
                        source,
                        pointer,
                        f"{other} の範囲と重なっています",
                        english=f"Overlaps the range of {other}",
                    )
                )
        spaces[name] = space
    return problems


def _check_verified_regions(settings: Mapping[str, Any], source: str) -> list[Problem]:
    """リージョンが、実物で確かめた組か（config.VERIFIED_REGIONS）。

    主リージョンは、表にあるもの。2 つ目は、その組の相手だけ。
    主リージョンが 1 つでないときは、別の規則が知らせるので、確かめない。
    """
    regions = settings["regions"]
    primaries = [name for name, region in regions.items() if region.get("role") == "primary"]
    if len(primaries) != 1:
        return []
    primary = primaries[0]
    verified = config.VERIFIED_REGIONS
    if primary not in verified:
        names = "、".join(verified)
        return [
            Problem(
                source,
                f"/regions/{primary}",
                f"主リージョンに選べるのは、{names} です"
                "（デプロイと削除を、実物で確かめたリージョン）",
                english=(
                    f"The primary region must be one of: {', '.join(verified)} "
                    "(the regions where deployment and removal have been verified)"
                ),
            )
        ]
    pair = verified[primary]
    return [
        Problem(
            source,
            f"/regions/{name}",
            f"{primary} と一緒に使えるのは、{pair} だけです（デプロイと削除を、実物で確かめた組）",
            english=(
                f"Only {pair} can be used together with {primary} "
                "(the pair where deployment and removal have been verified)"
            ),
        )
        for name in regions
        if name not in (primary, pair)
    ]


def _check_control_plane_region(
    paths: RepoPaths, settings: Mapping[str, Any], source: str
) -> list[Problem]:
    """主リージョンと、その短縮名が、種まきのときのままか。

    常設部分（ポータル、state の置き場所）は、種まきのときの主リージョンにある。
    名前には、その短縮名が入っている。
    変えると、パイプラインが、いまある常設部分を作り直そうとする。
    種まきの結果に記録がなければ（種まきの前、古い種まき）、確かめない。
    """
    seed = config.load_seed(paths.config)
    region, short_name = seed.get("region"), seed.get("region_short_name")
    if not region:
        return []
    found = settings["regions"].get(region, {})
    if found.get("role") == "primary" and found.get("short_name") == short_name:
        return []
    message = (
        f"主リージョン（{region}）と、その短縮名（{short_name}）は、変えられません。"
        "常設部分（ポータル、state の置き場所）の場所と名前に入っているためです"
    )
    english = (
        f"The primary region ({region}) and its short name ({short_name}) cannot be changed, "
        "because they are part of the location and names of the always-on part (the portal "
        "and the state storage)"
    )
    return [Problem(source, "/regions", message, english=english)]


def _check_reservations(platform: Mapping[str, Any], source: str) -> list[Problem]:
    """アドレスの予約。どれか 1 つのプールに収まり、予約どうしで重ならないこと。"""
    problems: list[Problem] = []
    address_spaces = {name: region["address_space"] for name, region in platform["regions"].items()}
    names = Counter(item["name"] for item in platform.get("reservations", []))
    taken: dict[str, ipaddress.IPv4Network] = {}
    for index, item in enumerate(platform.get("reservations", [])):
        pointer = f"/reservations/{index}"
        if names[item["name"]] > 1:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/name",
                    "同じ名前の予約があります",
                    english="Another reservation has the same name",
                )
            )
        try:
            network = ipaddress.IPv4Network(item["prefix"])
        except ValueError as error:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/prefix",
                    f"CIDR として読めません: {error}",
                    english=f"Cannot be read as a CIDR: {error}",
                )
            )
            continue
        found = naming.reservation_pool(item["prefix"], address_spaces)
        if found is None:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/prefix",
                    "どのリージョンのアドレス空間にも収まっていません"
                    "（基盤が管理していない範囲は、予約しなくても、VNet に割り当てられません）",
                    english=(
                        "Does not fit in the address space of any region (ranges the platform "
                        "does not manage are never assigned to VNets, so they need no reservation)"
                    ),
                )
            )
            continue
        region, purpose = found
        pools = naming.pool_prefixes(address_spaces[region])
        if purpose == "region" and any(
            network.overlaps(pools[name]) for name in ("platform", "landingzones")
        ):
            # 基盤用か払い出し用のプールを、まるごと含む範囲。親のプールには、置けない。
            problems.append(
                Problem(
                    source,
                    f"{pointer}/prefix",
                    f"基盤用（{pools['platform']}）か払い出し用（{pools['landingzones']}）の"
                    "プールを含んでいます。どちらかの中に収まる範囲に分けてください",
                    english=(
                        f"Contains the platform pool ({pools['platform']}) or the landing zone "
                        f"pool ({pools['landingzones']}). Split it into ranges that each fit in "
                        "one of them"
                    ),
                )
            )
        for other, reserved in taken.items():
            if network.overlaps(reserved):
                problems.append(
                    Problem(
                        source,
                        f"{pointer}/prefix",
                        f"予約 '{other}' の範囲と重なっています",
                        english=f"Overlaps the range of the reservation '{other}'",
                    )
                )
        taken[item["name"]] = network
    return problems


def _check_subscriptions(platform: Mapping[str, Any], source: str) -> list[Problem]:
    values = [*platform["subscriptions"].values(), platform["control_plane"]["subscription_id"]]
    real_ids = Counter(value for value in values if value != PLACEHOLDER_GUID)
    return [
        Problem(
            source,
            "/subscriptions",
            f"サブスクリプション ID {value} が複数の用途に指定されています",
            english=f"The subscription ID {value} is used for more than one purpose",
        )
        for value, count in real_ids.items()
        if count > 1
    ]


def _unavailable(
    toggles: Mapping[str, Any], definitions: Mapping[str, Any], source: str
) -> list[Problem]:
    """いまは有効にできない項目（スキーマの x-unavailable）を、有効にしているもの。"""
    return [
        Problem(
            source,
            f"/toggles/{key}",
            f"いまは有効にできません。{item['x-unavailable']}",
            english=f"It cannot be enabled for now. {item['x-en']['x-unavailable']}",
        )
        for key, item in definitions.items()
        if "x-unavailable" in item and toggles.get(key)
    ]


def _check_profile(
    toggles: Mapping[str, Any], definitions: Mapping[str, Any], source: str
) -> list[Problem]:
    """プロファイルは、すべての切り替え項目に値を書く。"""
    problems = [
        Problem(
            source,
            "/toggles",
            f"切り替え項目 '{key}' の値がありません",
            english=f"The toggle '{key}' has no value",
        )
        for key in definitions
        if key not in toggles
    ]
    if toggles.get("log_replication") and toggles.get("vm_insights"):
        problems.append(
            Problem(
                source,
                "/toggles",
                "log_replication と vm_insights は併用できません"
                "（複製先のワークスペースが VM Insights に対応していない）",
                english=(
                    "log_replication and vm_insights cannot be used together "
                    "(the replica workspace does not support VM Insights)"
                ),
            )
        )
    problems += [
        Problem(source, "/toggles", ja, english=en) for _, ja, en in _bad_combinations(toggles)
    ]
    problems += check_defender_plans(toggles.get("defender_plans", []), source, "/toggles")
    return problems + _unavailable(toggles, definitions, source)


def _bad_combinations(toggles: Mapping[str, Any]) -> list[tuple[set[str], str, str]]:
    """一緒に使えない部品の組み合わせ。（かかわる切り替え項目、日本語、英語）の一覧。

    ゲートウェイと DNS Private Resolver は、ファイアウォールと一緒にだけ使う。
    - ゲートウェイ: 払い出しの VNet の経路表は、ゲートウェイが学んだ経路を伝えない
      （オンプレミスへの通信も、ファイアウォールを通すため）。ファイアウォールがないと、
      オンプレミスへの経路がどこからも来ない
    - DNS Private Resolver: ハブの VNet を Private DNS ゾーンにリンクするのは、
      ファイアウォールがあるとき（DNS プロキシのため）だけ。ファイアウォールがないと、
      オンプレミスから受信用のエンドポイントに問い合わせても、Private DNS ゾーンの名前を
      引けない。払い出しの VNet の DNS も Azure の既定のままで、転送ルール（オンプレミスの名前）を
      使えない
    """
    if toggles.get("firewall"):
        return []
    found = []
    gateways = {key for key in ("expressroute_gateway", "vpn_gateway") if toggles.get(key)}
    if gateways:
        found.append(
            (
                {"firewall", *gateways},
                "ExpressRoute と VPN のゲートウェイは、firewall と一緒に使います"
                "（ファイアウォールがないと、払い出しの VNet にオンプレミスへの経路が届かない）",
                "The ExpressRoute and VPN gateways are used together with firewall (without the "
                "firewall, no route to on-premises reaches the VNets of the landing zones)",
            )
        )
    if toggles.get("dns_private_resolver"):
        found.append(
            (
                {"firewall", "dns_private_resolver"},
                "dns_private_resolver は、firewall と一緒に使います（ファイアウォールがないと、"
                "オンプレミスから Private DNS ゾーンの名前を引けず、払い出しの VNet から"
                "オンプレミスの名前も引けない）",
                "dns_private_resolver is used together with firewall (without the firewall, "
                "on-premises cannot resolve the names in the Private DNS zones, and the VNets "
                "of the landing zones cannot resolve on-premises names)",
            )
        )
    return found


def _check_toggles(
    profile: Mapping[str, Any],
    settings: Mapping[str, Any],
    definitions: Mapping[str, Any],
    source: str,
) -> list[Problem]:
    """基盤の構成（プロファイルの値に、基盤の設定で変えた項目を重ねたもの）。

    プロファイルのファイルそのものは、`_check_profile` が確かめる。
    ここでは、選んだ組み合わせを見る。
    """
    changed = settings.get("toggles", {})
    toggles = {**profile, **changed}

    def where(key: str) -> str:
        return f"/toggles/{key}" if key in changed else "/profile"

    problems = []
    if {"log_replication", "vm_insights"} & changed.keys() and (
        toggles["log_replication"] and toggles["vm_insights"]
    ):
        problems.append(
            Problem(
                source,
                where("log_replication" if "log_replication" in changed else "vm_insights"),
                "log_replication と vm_insights は併用できません"
                "（複製先のワークスペースが VM Insights に対応していない）",
                english=(
                    "log_replication and vm_insights cannot be used together "
                    "(the replica workspace does not support VM Insights)"
                ),
            )
        )
    # 複製先は、セカンダリのリージョン。なければ、ワークスペースを作れない。
    if toggles.get("log_replication") and not any(
        region.get("role") == "secondary" for region in settings.get("regions", {}).values()
    ):
        problems.append(
            Problem(
                source,
                where("log_replication"),
                "log_replication は、セカンダリのリージョン（regions の role: secondary）が"
                "あるときに使います（複製先がない）",
                english=(
                    "log_replication needs a secondary region (role: secondary in regions); "
                    "there is nowhere to replicate to"
                ),
            )
        )
    for keys, ja, en in _bad_combinations(toggles):
        # プロファイルそのものの組み合わせは、`_check_profile` が確かめる。
        if keys & changed.keys():
            problems.append(
                Problem(source, where(sorted(keys & changed.keys())[0]), ja, english=en)
            )
    if "defender_plans" in changed:
        problems += check_defender_plans(changed["defender_plans"], source, "/toggles")
    return problems + _unavailable(changed, definitions, source)


# タグの名前。Azure は < > % & \ ? / を断る。Private DNS ゾーンは、空白と、数字で始まる名前も断る。
# 基盤は、すべてのリソースに同じタグを付けるので、いちばん厳しいものに合わせる。
_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}")


def _check_tags(settings: Mapping[str, Any], source: str) -> list[Problem]:
    """共通タグの名前。"""
    return [
        Problem(
            source,
            f"/tags/{name}",
            f"タグの名前 '{name}' は使えません。英字で始め、英数字と _ . - だけで、"
            "128 文字までにしてください（< > % & \\ ? / と空白は、Azure のリソースが断る）",
            english=f"The tag name '{name}' cannot be used. Start with a letter and use only "
            "letters, digits and _ . -, up to 128 characters (Azure resources reject "
            "< > % & \\ ? / and spaces)",
        )
        for name in settings.get("tags", {})
        if not _TAG_NAME.fullmatch(name)
    ]


def _check_forwarding_domains(settings: Mapping[str, Any], source: str) -> list[Problem]:
    """DNS の転送ルールのドメイン。1 つの転送ルールセットに、同じドメインのルールは置けない。"""
    domains = Counter(
        rule["domain"].lower().rstrip(".") for rule in settings.get("dns_forwarding_rules", [])
    )
    return [
        Problem(
            source,
            f"/dns_forwarding_rules/{index}/domain",
            f"ドメイン '{rule['domain']}' のルールが重なっています。1 つにまとめてください",
            english=f"There is more than one rule for the domain '{rule['domain']}'. "
            "Merge them into one",
        )
        for index, rule in enumerate(settings.get("dns_forwarding_rules", []))
        if domains[rule["domain"].lower().rstrip(".")] > 1
    ]


def _check_placeholders(platform: Mapping[str, Any], source: str, *, strict: bool) -> list[Problem]:
    level = "error" if strict else "warning"
    problems: list[Problem] = []

    if platform["tenant_id"] == PLACEHOLDER_GUID:
        problems.append(
            Problem(
                source,
                "/tenant_id",
                "仮の値のままです",
                level,
                english="This is still a placeholder value",
            )
        )
    for name, value in platform["subscriptions"].items():
        if value == PLACEHOLDER_GUID:
            problems.append(
                Problem(
                    source,
                    f"/subscriptions/{name}",
                    "仮の値のままです",
                    level,
                    english="This is still a placeholder value",
                )
            )
    if platform["control_plane"]["subscription_id"] == PLACEHOLDER_GUID:
        problems.append(
            Problem(
                source,
                "/control_plane/subscription_id",
                "仮の値のままです",
                level,
                english="This is still a placeholder value",
            )
        )
    return problems


def _check_placeholder_emails(
    settings: Mapping[str, Any], source: str, *, strict: bool
) -> list[Problem]:
    level = "error" if strict else "warning"
    return [
        Problem(
            source,
            f"/contacts/{name}/{index}",
            f"仮のメールアドレスです: {email}",
            level,
            english=f"This is a placeholder email address: {email}",
        )
        for name, emails in settings["contacts"].items()
        for index, email in enumerate(emails)
        if is_placeholder_email(email)
    ]
