"""基盤設定の検証。

スキーマで形を検証し、そのあとスキーマでは表せない規則を検証する。
`strict` のときは、仮の値（00000000-... の ID、example ドメインのメール）も誤りにする。
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from alzkit import config, dns, exemptions, firewall, library, naming, schema, services
from alzkit.paths import RepoPaths
from alzkit.problems import Problem, has_errors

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
    teams, team_problems = _check_teams(paths)
    problems += team_problems
    toggles = config.effective_toggles(profiles[settings["profile"]], settings)
    problems += _check_landing_zones(paths, platform, teams, firewall_on=toggles["firewall"])
    problems += _check_private_dns(paths, platform, settings_source)
    return problems


def _check_teams(paths: RepoPaths) -> tuple[dict[str, set[str]], list[Problem]]:
    """チームの定義（config/teams/<名前>.yaml）。正しく書けたチームと、問題を返す。

    チームは、名前から、そのチームのアプリの名前。
    """
    problems: list[Problem] = []
    teams: dict[str, set[str]] = {}
    for path in sorted((paths.config / config.TEAMS_DIR).glob("*")):
        source = paths.relative(path)
        if path.suffix != ".yaml" or not re.fullmatch(config.TEAM_NAME, path.stem):
            problems.append(
                Problem(
                    source,
                    "",
                    "ファイル名は <名前>.yaml。名前は、英小文字で始まる 3〜20 文字"
                    "（英小文字、数字、ハイフン）にしてください",
                    english=(
                        "Name the file <name>.yaml. The name must be 3 to 20 lowercase letters, "
                        "digits and hyphens, starting with a lowercase letter"
                    ),
                )
            )
            continue
        definition = config.read_yaml(path)
        found = schema.validate(definition, "team.schema.json", paths.schemas, source)
        if found:
            problems += found
            continue
        applications = definition.get("applications", [])
        teams[path.stem] = {application["name"] for application in applications}
        problems += [
            Problem(
                source,
                "/applications",
                f"アプリの名前 {name} が重複しています",
                english=f"The application name {name} is duplicated",
            )
            for name in _repeated(application["name"] for application in applications)
        ]
        for index, application in enumerate(applications):
            credentials = application.get("federated_credentials", [])
            pointer = f"/applications/{index}/federated_credentials"
            problems += [
                Problem(
                    source,
                    pointer,
                    f"資格情報の名前 {name} が重複しています",
                    english=f"The credential name {name} is duplicated",
                )
                for name in _repeated(credential["name"] for credential in credentials)
            ]
            # Entra ID は、同じ発行元と subject の資格情報を、1 つのアプリに 2 つ置けない。
            trusted = Counter(
                json.dumps(
                    credential.get("github") or credential.get("managed_identity"), sort_keys=True
                )
                for credential in credentials
            )
            problems += [
                Problem(
                    source,
                    pointer,
                    "同じ相手を信頼する資格情報が重複しています",
                    english="More than one credential trusts the same party",
                )
                for count in trusted.values()
                if count > 1
            ]
    return teams, problems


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
                for role_id in _repeated(role["id"] for role in data["roles"])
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
                for name in _repeated(stack["name"] for stack in data["stacks"])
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


def _repeated[T](values: Iterable[T]) -> list[T]:
    """2 回以上出てくる値。はじめて出てきた順。"""
    return [value for value, count in Counter(values).items() if count > 1]


def _check_agent_models(data: Mapping[str, Any], source: str) -> list[Problem]:
    """エージェントと採点に使うモデルは、置くモデル（models）の中から選ぶ。"""
    problems = [
        Problem(
            source,
            "/models",
            f"モデル {name} が重複しています",
            english=f"The model {name} is duplicated",
        )
        for name in _repeated(model["name"] for model in data["models"])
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


def _group_parents(paths: RepoPaths) -> dict[str, str | None]:
    """管理グループの名前から、親の名前。ほかの規則が、置き場所を確かめるのに使う。

    階層の定義（config/management-groups.yaml）を確かめるのは `_check_hierarchy`。
    ここは、定義がなくても、スキーマに合っていなくても、読めた分だけを返す
    （階層の誤りで、ほかの規則まで落ちないようにする）。
    """
    path = paths.config / "management-groups.yaml"
    data = config.read_yaml(path) if path.is_file() else None
    groups = data.get("management_groups") if isinstance(data, Mapping) else None
    return {
        group["name"]: group.get("parent")
        for group in (groups if isinstance(groups, list) else [])
        if isinstance(group, Mapping) and isinstance(group.get("name"), str)
    }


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


def fits(size: int, subnet_sizes: Iterable[int]) -> bool:
    """大きさ（プレフィックス長）`size` の VNet に、サブネットが収まるか。

    サブネットの範囲は、Azure が IPAM の割り当てとして VNet の中の空きから選ぶので、順番は関係ない。
    大きさはどれも 2 のべき乗なので、大きい順に境界にそろえて詰めればすき間はできない。
    収まるかは、合計で決まる。
    """
    return sum(2 ** (32 - subnet_size) for subnet_size in subnet_sizes) <= 2 ** (32 - size)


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
    groups = {naming.ROOT_GROUP, *_group_parents(paths)}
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


def _check_exemptions(
    definition: Mapping[str, Any],
    source: str,
    parents: Mapping[str, str | None],
) -> list[Problem]:
    """払い出しの定義にある、ポリシーの適用除外。"""
    problems: list[Problem] = []
    # 払い出し先の管理グループと、その上の管理グループ。掛かるのは、ここにある割り当てだけ。
    above = [naming.ROOT_GROUP]
    group: str | None = definition["management_group"]
    # 親をたどって元に戻る定義（階層の検査が断る）でも、止まるようにする。
    while group is not None and group not in above:
        above.append(group)
        group = parents.get(group)

    items = definition.get("exemptions", [])
    # Azure に作る名前で比べる（mcsb を書いたものは、<名前>-<版>）。
    names = Counter(name for item in items for name in exemptions.names(item))
    for name, count in names.items():
        if count > 1:
            problems.append(
                Problem(
                    source,
                    "/exemptions",
                    f"名前 '{name}' が重複しています",
                    english=f"The name '{name}' is duplicated",
                )
            )
    for index, item in enumerate(items):
        pointer = f"/exemptions/{index}"
        if ("assignment" in item) == ("mcsb" in item):
            problems.append(
                Problem(
                    source,
                    pointer,
                    "対象の割り当て（assignment）か、MCSB のポリシー（mcsb）の、"
                    "どちらか一方を書いてください",
                    english=(
                        "Write either the assignment (assignment) or the MCSB policy (mcsb), "
                        "not both"
                    ),
                )
            )
        if "assignment" in item and item["assignment"].split("/")[0] not in above:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/assignment",
                    "このサブスクリプションに掛からない管理グループです。"
                    f"書けるのは {'、'.join(sorted(above))}",
                    english=(
                        "This management group does not apply to this subscription. "
                        f"Choose from {', '.join(sorted(above))}"
                    ),
                )
            )
        # 期限は任意。書いたときは、ある日付にする。過ぎた日付は、誤りにしない
        # （もう効いていない。毎日の検査が知らせる）。
        try:
            exemptions.expires(item)
        except ValueError:
            problems.append(
                Problem(
                    source,
                    f"{pointer}/expires",
                    "存在しない日付です",
                    english="This date does not exist",
                )
            )
    return problems


def _check_purchases(
    definition: Mapping[str, Any], source: str, platform: Mapping[str, Any]
) -> list[Problem]:
    """払い出しの定義にある、予約の購入。金額の上限は、plan の検査が確かめる（tests/plan）。"""
    problems: list[Problem] = []
    items = definition.get("purchases", [])
    names = Counter(item["name"] for item in items)
    for name, count in names.items():
        if count > 1:
            problems.append(
                Problem(
                    source,
                    "/purchases",
                    f"名前 '{name}' が重複しています",
                    english=f"The name '{name}' is duplicated",
                )
            )
    for index, item in enumerate(items):
        if "location" in item and item["location"] not in platform["regions"]:
            problems.append(
                Problem(
                    source,
                    f"/purchases/{index}/location",
                    "config/settings.yaml の regions にないリージョンです",
                    english="This region is not in regions in config/settings.yaml",
                )
            )
    return problems


def _grantee(item: Mapping[str, Any]) -> tuple[str, str]:
    """使う人の相手（日本語と英語）。重複の検査と、問題の文に使う。"""
    if "team" in item:
        return f"チーム {item['team']}", f"team {item['team']}"
    if "application" in item:
        return f"アプリ {item['application']}", f"application {item['application']}"
    return str(item["principal_id"]), str(item["principal_id"])


def _check_landing_zones(
    paths: RepoPaths,
    platform: Mapping[str, Any],
    teams: Mapping[str, set[str]],
    *,
    firewall_on: bool,
) -> list[Problem]:
    """払い出しの定義（config/landing-zones/<名前>.yaml）。

    `teams` は、定義のあるチーム（名前から、そのチームのアプリの名前）。
    `firewall_on` は、基盤にファイアウォールがあるか。
    """
    problems: list[Problem] = []
    parents = _group_parents(paths)
    reserved = {*platform["subscriptions"].values(), platform["control_plane"]["subscription_id"]}
    owners: dict[str, str] = {}
    # ファイアウォールのルールを書いた払い出し。ポリシー 1 つに置ける数を、最後に確かめる。
    ruled: dict[str, Mapping[str, Any]] = {}
    sources: dict[str, str] = {}
    checked: dict[str, Mapping[str, Any]] = {}

    for path in sorted((paths.config / "landing-zones").glob("*")):
        source = paths.relative(path)
        if path.suffix != ".yaml" or not re.fullmatch(config.LANDING_ZONE_NAME, path.stem):
            problems.append(
                Problem(
                    source,
                    "",
                    "ファイル名は <名前>.yaml。名前は、英小文字で始まる 3〜30 文字"
                    "（英小文字、数字、ハイフン）にしてください",
                    english=(
                        "Name the file <name>.yaml. The name must be 3 to 30 lowercase letters, "
                        "digits and hyphens, starting with a lowercase letter"
                    ),
                )
            )
            continue
        definition = config.read_yaml(path)
        found = schema.validate(definition, "landing-zone.schema.json", paths.schemas, source)
        if found:
            problems += found
            continue
        # 取り消した払い出しは、何も作らない。サブスクリプションは、ほかの払い出しに回せる。
        if definition.get("removed", False):
            continue

        subscription_id = definition.get("subscription_id")
        if subscription_id is None:
            if not platform.get("new_subscriptions", False):
                problems.append(
                    Problem(
                        source,
                        "/subscription_id",
                        "この基盤では、サブスクリプションを新しく作れません"
                        "（config/platform.yaml の new_subscriptions）。"
                        "使うサブスクリプションの ID を書いてください",
                        english=(
                            "This platform cannot create new subscriptions (new_subscriptions in "
                            "config/platform.yaml). Write the ID of the subscription to use"
                        ),
                    )
                )
        elif subscription_id in reserved:
            problems.append(
                Problem(
                    source,
                    "/subscription_id",
                    "基盤が使っているサブスクリプションです",
                    english="This subscription is used by the platform",
                )
            )
        elif subscription_id in owners:
            problems.append(
                Problem(
                    source,
                    "/subscription_id",
                    f"{owners[subscription_id]} と同じサブスクリプションです",
                    english=f"This is the same subscription as {owners[subscription_id]}",
                )
            )
        else:
            owners[subscription_id] = source

        problems += _check_defender_plans(definition.get("defender_plans", []), source, "")
        problems += _check_exemptions(definition, source, parents)
        problems += _check_purchases(definition, source, platform)
        problems += services.check(path.stem, definition, teams, source)
        checked[path.stem] = definition

        grants = Counter((_grantee(item), item["role"]) for item in definition["access"])
        for ((principal, english), role), count in grants.items():
            if count > 1:
                problems.append(
                    Problem(
                        source,
                        "/access",
                        f"{principal} の {role} が重複しています",
                        english=f"The {role} role for {english} is duplicated",
                    )
                )
        for index, item in enumerate(definition["access"]):
            if "team" in item and item["team"] not in teams:
                problems.append(
                    Problem(
                        source,
                        f"/access/{index}/team",
                        f"チーム {item['team']} の定義"
                        f"（config/teams/{item['team']}.yaml）がありません",
                        english=(
                            f"The definition of team {item['team']} "
                            f"(config/teams/{item['team']}.yaml) does not exist"
                        ),
                    )
                )
            elif "team" not in item and "application" in item:
                team, application = item["application"].split("/", 1)
                if team not in teams:
                    problems.append(
                        Problem(
                            source,
                            f"/access/{index}/application",
                            f"チーム {team} の定義（config/teams/{team}.yaml）がありません",
                            english=(
                                f"The definition of team {team} "
                                f"(config/teams/{team}.yaml) does not exist"
                            ),
                        )
                    )
                elif application not in teams[team]:
                    problems.append(
                        Problem(
                            source,
                            f"/access/{index}/application",
                            f"チーム {team} の定義（config/teams/{team}.yaml）の applications に、"
                            f"アプリ {application} がありません",
                            english=(
                                f"The application {application} is not in applications in the "
                                f"definition of team {team} (config/teams/{team}.yaml)"
                            ),
                        )
                    )

        networks = definition.get("networks", {})
        if networks and definition["management_group"] == "sandbox":
            problems.append(
                Problem(
                    source,
                    "/networks",
                    "sandbox には VNet を払い出せません",
                    english="A VNet cannot be vended to sandbox",
                )
            )
        if rules := definition.get("firewall_rules", []):
            if definition["management_group"] != naming.HUB_CONNECTED_GROUP or not networks:
                problems.append(
                    Problem(
                        source,
                        "/firewall_rules",
                        "ファイアウォールを通るのは、VNet を払い出した corp だけです",
                        english=(
                            "Only corp landing zones with a vended VNet go through the firewall"
                        ),
                    )
                )
            problems += firewall.check_rules(rules, source, "/firewall_rules", landing_zone=True)
        ai = [region for region, network in networks.items() if network.get("ai")]
        if ai:
            # AI 用のルールは、払い出しのルールと同じまとまりに入る（名前が重なってはいけない）。
            fixed = {
                rule["name"]
                for region in ai
                for rule in naming.landing_zone_firewall_rules(definition, region)
            }
            problems += [
                Problem(
                    source,
                    f"/firewall_rules/{index}/name",
                    f"ルール '{rule['name']}' は、AI ワークロード用に基盤が足します",
                    english=f"The platform adds the rule '{rule['name']}' for AI workloads",
                )
                for index, rule in enumerate(rules)
                if rule.get("name") in fixed
            ]
        if rules or (ai and definition["management_group"] == naming.HUB_CONNECTED_GROUP):
            ruled[path.stem] = definition
            sources[path.stem] = source
        if definition.get("private_dns_zones") and definition["management_group"] == "sandbox":
            problems.append(
                Problem(
                    source,
                    "/private_dns_zones",
                    "sandbox には、カスタムの Private DNS ゾーンを作れません",
                    english="Custom Private DNS zones cannot be created in sandbox",
                )
            )
        for region, network in networks.items():
            pointer = f"/networks/{region}"
            if region not in platform["regions"]:
                problems.append(
                    Problem(
                        source,
                        pointer,
                        "config/settings.yaml の regions にないリージョンです",
                        english="This region is not in regions in config/settings.yaml",
                    )
                )
            subnets = network.get("subnets", [])
            sizes = [subnet["size"] for subnet in subnets]
            if network.get("ai"):
                problems += _check_ai_network(source, pointer, definition, network)
                # 基盤が作る AI 用のサブネットも、同じ VNet に入る。
                sizes = [subnet["size"] for subnet in naming.AI_NETWORK["subnets"]] + sizes
            names = Counter(subnet["name"] for subnet in subnets)
            for name, count in names.items():
                if count > 1:
                    problems.append(
                        Problem(
                            source,
                            f"{pointer}/subnets",
                            f"サブネット '{name}' が重複しています",
                            english=f"The subnet '{name}' is duplicated",
                        )
                    )
            if not fits(network["size"], sizes):
                problems.append(
                    Problem(
                        source,
                        f"{pointer}/subnets",
                        f"サブネットが /{network['size']} の VNet に収まりません",
                        english=f"The subnets do not fit in a /{network['size']} VNet",
                    )
                )
    problems += firewall.check_rule_collection_limit(ruled, sources)
    found_teams = config.read_teams(paths.config)
    problems += services.check_shared(
        checked, {name: found_teams[name] for name in teams}, firewall=firewall_on
    )
    return problems


def _check_ai_network(
    source: str, pointer: str, definition: Mapping[str, Any], network: Mapping[str, Any]
) -> list[Problem]:
    """AI ワークロード用の VNet（networks.<リージョン>.ai。docs/adr/ADR-0045）。

    サブネットの収まりは、基盤が作るサブネットを先に並べて、ほかの VNet と同じ検査で確かめる。
    """
    problems: list[Problem] = []
    if definition["management_group"] != naming.HUB_CONNECTED_GROUP:
        problems.append(
            Problem(
                source,
                f"{pointer}/ai",
                "AI ワークロード用の VNet は、corp にだけ払い出せます",
                english="A VNet for AI workloads can be vended only to corp",
            )
        )
    if network["size"] > naming.AI_NETWORK["max_size"]:
        problems.append(
            Problem(
                source,
                f"{pointer}/size",
                f"AI ワークロード用の VNet は、/{naming.AI_NETWORK['max_size']} 以上にしてください",
                english=(
                    f"Make a VNet for AI workloads /{naming.AI_NETWORK['max_size']} or larger"
                ),
            )
        )
    reserved = {subnet["name"] for subnet in naming.AI_NETWORK["subnets"]}
    problems += [
        Problem(
            source,
            f"{pointer}/subnets/{index}/name",
            f"サブネット '{subnet['name']}' は、AI ワークロード用に基盤が作ります",
            english=f"The platform creates the subnet '{subnet['name']}' for AI workloads",
        )
        for index, subnet in enumerate(network.get("subnets", []))
        if subnet["name"] in reserved
    ]
    return problems


def _check_private_dns(
    paths: RepoPaths, platform: Mapping[str, Any], settings_source: str
) -> list[Problem]:
    """Private DNS ゾーンの名前。基盤の共有のゾーンと、カスタムのゾーン（払い出しの定義）。

    カスタムのゾーンはすべてのハブにリンクするので、ほかのゾーンと重なる名前（同じ名前と、
    一方が他方の下にある名前）は作れない（`alzkit.dns`）。
    """
    problems: list[Problem] = []
    zones_path = paths.config / dns.SHARED_ZONES_FILE
    source = paths.relative(zones_path)
    codes = config.read_yaml(zones_path)["backup_region_codes"]
    problems += [
        Problem(
            source,
            "/backup_region_codes",
            f"リージョン {region} の略号がありません",
            english=f"There is no code for the region {region}",
        )
        for region in platform["regions"]
        if region not in codes
    ]
    if problems:
        return problems
    # 主リージョンがちょうど 1 つでないことは、リージョンの検証が報告する。
    primaries = [name for name, item in platform["regions"].items() if item["role"] == "primary"]
    if len(primaries) != 1:
        return problems
    shared = dns.shared_zone_names(paths.config, primaries[0])

    suffixes = platform.get("custom_dns_suffixes", [])
    for index, suffix in enumerate(suffixes):
        clash = next((zone for zone in shared if dns.overlaps(suffix, zone)), None)
        if clash:
            problems.append(
                Problem(
                    settings_source,
                    f"/custom_dns_suffixes/{index}",
                    f"基盤の共有のゾーン {clash} と重なります",
                    english=f"Overlaps the shared platform zone {clash}",
                )
            )

    # 取り消した払い出しのゾーンは、次の apply で消えるので、数えない。
    # 形の誤り（文字列の一覧でないもの）は、払い出しの定義の検証が報告する。
    owned = [
        (name, index, zone)
        for name, definition in config.read_landing_zones(paths.config).items()
        if isinstance(zones := definition.get("private_dns_zones", []), list)
        for index, zone in enumerate(zones)
        if isinstance(zone, str)
    ]
    for name, index, zone in owned:
        taken = {
            other: owner
            for owner, other_index, other in owned
            if (owner, other_index) != (name, index)
        }
        problem = dns.custom_zone_problem(zone, suffixes=suffixes, shared=shared, taken=taken)
        if problem:
            english = dns.custom_zone_problem(
                zone, suffixes=suffixes, shared=shared, taken=taken, language="en"
            )
            problems.append(
                Problem(
                    paths.relative(paths.config / "landing-zones" / f"{name}.yaml"),
                    f"/private_dns_zones/{index}",
                    problem,
                    english=english or "",
                )
            )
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
    problems += _check_defender_plans(toggles.get("defender_plans", []), source, "/toggles")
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
        problems += _check_defender_plans(changed["defender_plans"], source, "/toggles")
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


def _check_defender_plans(selected: Iterable[str], source: str, pointer: str) -> list[Problem]:
    """同じプランの段階（サーバーの P1 と P2 など）は、どちらか 1 つだけを選ぶ。"""
    chosen: dict[str, list[str]] = {}
    for key in selected:
        chosen.setdefault(naming.DEFENDER_PLANS[key]["name"], []).append(key)
    return [
        Problem(
            source,
            f"{pointer}/defender_plans",
            f"{' と '.join(keys)} は、どちらか 1 つにしてください（同じプランの段階）",
            english=f"Choose only one of {', '.join(keys)} (tiers of the same plan)",
        )
        for keys in chosen.values()
        if len(keys) > 1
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
