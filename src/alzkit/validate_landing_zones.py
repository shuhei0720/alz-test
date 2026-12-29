"""チームと払い出しの定義（config/teams、config/landing-zones）の検証。

申請で変わるのは、ほとんどがここ。ポータルも、申請を受け付ける前に、同じ検証をする。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from alzkit import config, dns, exemptions, firewall, naming, schema, services
from alzkit.paths import RepoPaths
from alzkit.problems import Problem, repeated


def check_teams(paths: RepoPaths) -> tuple[dict[str, set[str]], list[Problem]]:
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
            for name in repeated(application["name"] for application in applications)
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
                for name in repeated(credential["name"] for credential in credentials)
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


def check_landing_zones(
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
    parents = config.group_parents(paths.config)
    reserved = {*platform["subscriptions"].values(), platform["control_plane"]["subscription_id"]}
    owners: dict[str, str] = {}
    # ファイアウォールのルールを書いた払い出し。ポリシー 1 つに置ける数を、最後に確かめる。
    ruled: dict[str, Mapping[str, Any]] = {}
    sources: dict[str, str] = {}
    checked: dict[str, Mapping[str, Any]] = {}

    for path in sorted((paths.config / "landing-zones").glob("*")):
        source = paths.relative(path)
        definition, found = _read(paths, path, source)
        problems += found
        if definition is None:
            continue
        checked[path.stem] = definition
        sources[path.stem] = source
        problems += _check_subscription(definition, source, platform, reserved, owners)
        problems += check_defender_plans(definition.get("defender_plans", []), source, "")
        problems += _check_exemptions(definition, source, parents)
        problems += _check_purchases(definition, source, platform)
        problems += services.check(path.stem, definition, teams, source)
        problems += _check_access(definition, source, teams)
        problems += _check_firewall_rules(definition, source)
        problems += _check_networks(definition, source, platform)
        if _uses_firewall_policy(definition):
            ruled[path.stem] = definition
    problems += firewall.check_rule_collection_limit(ruled, sources)
    found_teams = config.read_teams(paths.config)
    problems += services.check_shared(
        checked, {name: found_teams[name] for name in teams}, firewall=firewall_on
    )
    return problems


def _read(
    paths: RepoPaths, path: Path, source: str
) -> tuple[Mapping[str, Any] | None, list[Problem]]:
    """定義を 1 つ読む。確かめるものがなければ（形が違う、取り消した）、None。"""
    if path.suffix != ".yaml" or not re.fullmatch(config.LANDING_ZONE_NAME, path.stem):
        name = Problem(
            source,
            "",
            "ファイル名は <名前>.yaml。名前は、英小文字で始まる 3〜30 文字"
            "（英小文字、数字、ハイフン）にしてください",
            english=(
                "Name the file <name>.yaml. The name must be 3 to 30 lowercase letters, "
                "digits and hyphens, starting with a lowercase letter"
            ),
        )
        return None, [name]
    definition = config.read_yaml(path)
    found = schema.validate(definition, "landing-zone.schema.json", paths.schemas, source)
    # 取り消した払い出しは、何も作らない。サブスクリプションは、ほかの払い出しに回せる。
    if found or definition.get("removed", False):
        return None, found
    return definition, []


def _check_subscription(
    definition: Mapping[str, Any],
    source: str,
    platform: Mapping[str, Any],
    reserved: set[str],
    owners: dict[str, str],
) -> list[Problem]:
    """使うサブスクリプション。`owners` に、ID を使っている定義を足していく。"""
    subscription_id = definition.get("subscription_id")
    if subscription_id is None:
        if platform.get("new_subscriptions", False):
            return []
        message = (
            "この基盤では、サブスクリプションを新しく作れません"
            "（config/platform.yaml の new_subscriptions）。"
            "使うサブスクリプションの ID を書いてください"
        )
        english = (
            "This platform cannot create new subscriptions (new_subscriptions in "
            "config/platform.yaml). Write the ID of the subscription to use"
        )
    elif subscription_id in reserved:
        message = "基盤が使っているサブスクリプションです"
        english = "This subscription is used by the platform"
    elif subscription_id in owners:
        message = f"{owners[subscription_id]} と同じサブスクリプションです"
        english = f"This is the same subscription as {owners[subscription_id]}"
    else:
        owners[subscription_id] = source
        return []
    return [Problem(source, "/subscription_id", message, english=english)]


def _check_access(
    definition: Mapping[str, Any], source: str, teams: Mapping[str, set[str]]
) -> list[Problem]:
    """使う人。同じ人に同じロールを 2 回付けていないか、チームとアプリの定義があるか。"""
    problems = [
        Problem(
            source,
            "/access",
            f"{principal} の {role} が重複しています",
            english=f"The {role} role for {english} is duplicated",
        )
        for (principal, english), role in repeated(
            (_grantee(item), item["role"]) for item in definition["access"]
        )
    ]
    for index, item in enumerate(definition["access"]):
        if "team" in item:
            field, (team, application) = "team", (item["team"], "")
        elif "application" in item:
            field, (team, application) = "application", item["application"].split("/", 1)
        else:
            continue
        if team not in teams:
            message = f"チーム {team} の定義（config/teams/{team}.yaml）がありません"
            english = f"The definition of team {team} (config/teams/{team}.yaml) does not exist"
        elif application and application not in teams[team]:
            message = (
                f"チーム {team} の定義（config/teams/{team}.yaml）の applications に、"
                f"アプリ {application} がありません"
            )
            english = (
                f"The application {application} is not in applications in the "
                f"definition of team {team} (config/teams/{team}.yaml)"
            )
        else:
            continue
        problems.append(Problem(source, f"/access/{index}/{field}", message, english=english))
    return problems


def _uses_firewall_policy(definition: Mapping[str, Any]) -> bool:
    """この払い出しのルールが、ハブのファイアウォールのポリシーに入るか。"""
    connected = definition["management_group"] == naming.HUB_CONNECTED_GROUP
    return bool(definition.get("firewall_rules")) or (connected and bool(_ai_regions(definition)))


def _ai_regions(definition: Mapping[str, Any]) -> list[str]:
    """AI ワークロード用の VNet があるリージョン。"""
    return [
        region for region, network in definition.get("networks", {}).items() if network.get("ai")
    ]


def _check_firewall_rules(definition: Mapping[str, Any], source: str) -> list[Problem]:
    rules = definition.get("firewall_rules", [])
    if not rules:
        return []
    problems: list[Problem] = []
    if definition["management_group"] != naming.HUB_CONNECTED_GROUP or not definition.get(
        "networks"
    ):
        problems.append(
            Problem(
                source,
                "/firewall_rules",
                "ファイアウォールを通るのは、VNet を払い出した corp だけです",
                english="Only corp landing zones with a vended VNet go through the firewall",
            )
        )
    problems += firewall.check_rules(rules, source, "/firewall_rules", landing_zone=True)
    # AI 用のルールは、払い出しのルールと同じまとまりに入る（名前が重なってはいけない）。
    fixed = {
        rule["name"]
        for region in _ai_regions(definition)
        for rule in naming.landing_zone_firewall_rules(definition, region)
    }
    return problems + [
        Problem(
            source,
            f"/firewall_rules/{index}/name",
            f"ルール '{rule['name']}' は、AI ワークロード用に基盤が足します",
            english=f"The platform adds the rule '{rule['name']}' for AI workloads",
        )
        for index, rule in enumerate(rules)
        if rule.get("name") in fixed
    ]


def _check_networks(
    definition: Mapping[str, Any], source: str, platform: Mapping[str, Any]
) -> list[Problem]:
    """払い出す VNet と、Private DNS ゾーンを、その置き場所とリージョンに作れるか。"""
    problems: list[Problem] = []
    networks = definition.get("networks", {})
    if definition["management_group"] == "sandbox":
        if networks:
            problems.append(
                Problem(
                    source,
                    "/networks",
                    "sandbox には VNet を払い出せません",
                    english="A VNet cannot be vended to sandbox",
                )
            )
        if definition.get("private_dns_zones"):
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
        problems += [
            Problem(
                source,
                f"{pointer}/subnets",
                f"サブネット '{name}' が重複しています",
                english=f"The subnet '{name}' is duplicated",
            )
            for name in repeated(subnet["name"] for subnet in subnets)
        ]
        if not fits(network["size"], sizes):
            problems.append(
                Problem(
                    source,
                    f"{pointer}/subnets",
                    f"サブネットが /{network['size']} の VNet に収まりません",
                    english=f"The subnets do not fit in a /{network['size']} VNet",
                )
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


def fits(size: int, subnet_sizes: Iterable[int]) -> bool:
    """大きさ（プレフィックス長）`size` の VNet に、サブネットが収まるか。

    サブネットの範囲は、Azure が IPAM の割り当てとして VNet の中の空きから選ぶので、順番は関係ない。
    大きさはどれも 2 のべき乗なので、大きい順に境界にそろえて詰めればすき間はできない。
    収まるかは、合計で決まる。
    """
    return sum(2 ** (32 - subnet_size) for subnet_size in subnet_sizes) <= 2 ** (32 - size)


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


def check_private_dns(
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


def check_defender_plans(selected: Iterable[str], source: str, pointer: str) -> list[Problem]:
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
