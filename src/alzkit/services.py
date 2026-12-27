"""基盤が作るサービス（払い出しの定義の services。ADR-0053、ADR-0054、ADR-0055）の決まりと検査。

AI の一式（services.ai）、データの一式（services.data）、Databricks の一式（services.databricks）が
ある。どれにも、会社で共有するもの（shared。種類ごとに 1 つ）と、払い出しに専用のものがある。中身は
同じで、使うチームを書く場所だけが違う。共有のものは、チームの定義（config/teams/<名前>.yaml の、
同じ名前のキー）、専用のものは、払い出しの定義（services.<種類>.users）。
"""

import ipaddress
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any

from alzkit import naming
from alzkit.problems import Problem

AI_PARTS = ("callers", "builders")
"""チームの使い方のうち、アプリを書くもの。モデルを呼ぶアプリと、コンテナーを置くアプリ。"""


NAMES = {
    "ai": ("AI", "AI service"),
    "data": ("データの一式", "data service"),
    "databricks": ("Databricks の一式", "Databricks service"),
}
"""サービスの種類と、文に書くときの呼び名（日本語と英語）。"""

BUILT_IN_CATALOGS = ("hive_metastore", "samples", "system")
"""Databricks に初めからあるカタログ。同じ名前では作れない。"""


def shared_owners(definitions: Mapping[str, Mapping[str, Any]], service: str) -> list[str]:
    """会社で共有する一式がある払い出し（正しい設定なら 1 つまで）。`service` は NAMES のキー。"""
    return [
        name
        for name, definition in sorted(definitions.items())
        if not definition.get("removed")
        and definition.get("services", {}).get(service, {}).get("shared")
    ]


def shared(definitions: Mapping[str, Mapping[str, Any]], service: str) -> str | None:
    """会社で共有する一式がある払い出しの名前。なければ None。"""
    return next(iter(shared_owners(definitions, service)), None)


def ai_users(
    definition: Mapping[str, Any], teams: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """AI の一式を使うチームと、その使い方。アプリは <チーム>/<アプリ> か、オブジェクト ID。

    `teams` は、チームの定義。Terraform（stacks/landing-zones/services.tf）と同じ規則。
    """
    ai = definition.get("services", {}).get("ai")
    if ai is None:
        return {}
    if not ai.get("shared"):
        return {user["team"]: user for user in ai.get("users", [])}
    return {
        team: {
            **use,
            "team": team,
            **{
                part: [app if _is_object_id(app) else f"{team}/{app}" for app in use[part]]
                for part in AI_PARTS
                if part in use
            },
        }
        for team, found in sorted(teams.items())
        if (use := found.get("ai"))
    }


def team_users(
    service: str, definition: Mapping[str, Any], teams: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """データか Databricks の一式（`service`）を使うチーム。

    Terraform（stacks/landing-zones の data-service.tf と databricks.tf）と同じ規則。
    """
    found = definition.get("services", {}).get(service)
    if found is None:
        return []
    if not found.get("shared"):
        return [user["team"] for user in found.get("users", [])]
    return [team for team, written in sorted(teams.items()) if written.get(service)]


def _is_object_id(reference: str) -> bool:
    """アプリの名前（20 文字まで）ではなく、オブジェクト ID（GUID）か。"""
    return len(reference) == 36


def exemptions(name: str, definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """サービスのために基盤が作る適用除外。定義の exemptions の 1 件と同じ形。`name` は払い出し。

    Terraform（stacks/landing-zones/services.tf）と同じ規則。
    """
    ai = definition.get("services", {}).get("ai")
    if ai is None or not ai.get("gateway", True):
        return []
    exemption = naming.AI_GATEWAY_EXEMPTION
    return [
        {
            **exemption,
            "policies": list(exemption["policies"]),
            "resource_group": naming.ai_resource_group(name),
        }
    ]


def with_exemptions(name: str, definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """定義に、サービスのための適用除外を足したもの。Azure にあるはずのものと比べるときに使う。"""
    added = exemptions(name, definition)
    if not added:
        return definition
    return {**definition, "exemptions": [*definition.get("exemptions", []), *added]}


def check(
    name: str,
    definition: Mapping[str, Any],
    applications: Mapping[str, Collection[str]],
    source: str,
) -> Iterator[Problem]:
    """払い出しの services。`applications` は、チームの名前から、そのチームのアプリの名前。"""
    services = definition.get("services", {})
    for service, found in services.items():
        yield from _check_users(service, found, applications, source)
    if "ai" in services:
        yield from _check_ai(name, definition, applications, source)
    if (hours := services.get("data", {}).get("hours")) and hours["stop"] <= hours["start"]:
        yield Problem(
            source,
            "/services/data/hours/stop",
            "止める時刻は、動かし始める時刻より後にしてください",
            english="The stop hour must be after the start hour",
        )
    for index, written in enumerate(services.get("databricks", {}).get("client_ranges", [])):
        if not _is_public_range(written):
            yield Problem(
                source,
                f"/services/databricks/client_ranges/{index}",
                "グローバル IP アドレスの範囲を、/16 か、それより狭く書いてください",
                english="Write a range of public IP addresses, /16 or narrower",
            )


def _check_catalogs(
    definitions: Mapping[str, Mapping[str, Any]], teams: Mapping[str, Mapping[str, Any]]
) -> Iterator[Problem]:
    """Databricks のデータの場所（カタログ）の名前。会社の中で 1 つなので、重なると作れない。

    払い出し sales のチーム portal と、共有の一式を使うチーム sales-portal は、同じ名前になる。
    """
    taken = set(BUILT_IN_CATALOGS)
    owner = shared(definitions, "databricks")
    # 共有のものを先に見る。重なったときに、専用のほうを直してもらう。
    for name in sorted(definitions, key=lambda name: (name != owner, name)):
        if definitions[name].get("removed"):
            continue
        for index, team in enumerate(team_users("databricks", definitions[name], teams)):
            catalog = naming.databricks_catalog(name, team, shared=name == owner)
            if catalog in taken:
                file, pointer = (
                    (f"teams/{team}", "/databricks")
                    if name == owner
                    else (f"landing-zones/{name}", f"/services/databricks/users/{index}/team")
                )
                yield Problem(
                    f"config/{file}.yaml",
                    pointer,
                    f"チーム {team} のデータの場所の名前（{catalog}）は、Databricks で"
                    "もう使われています。別の名前のチームか、別の払い出しにしてください",
                    english=(
                        f"The name of the place for data of team {team} ({catalog}) is already "
                        "used in Databricks. Use a team or a landing zone with another name"
                    ),
                )
            taken.add(catalog)


def _check_workspaces(
    definitions: Mapping[str, Mapping[str, Any]], teams: Mapping[str, Mapping[str, Any]]
) -> Iterator[Problem]:
    """Fabric のワークスペースの名前。チームの表示名で作るので、同じ表示名では作れない。"""
    for name, definition in sorted(definitions.items()):
        if definition.get("removed"):
            continue
        taken: dict[str, str] = {}
        for team in team_users("data", definition, teams):
            written = str(teams.get(team, {}).get("display_name", team))
            other = taken.setdefault(naming.data_workspace(name, written).casefold(), team)
            if other != team:
                yield Problem(
                    f"config/teams/{team}.yaml",
                    "/display_name",
                    f"表示名「{written}」は、同じデータの一式を使うチーム {other} と同じです。"
                    "どちらかを変えてください（ワークスペースの名前になります）",
                    english=(
                        f"The display name '{written}' is the same as that of team {other}, which "
                        "uses the same data service. Change one (it becomes the workspace name)"
                    ),
                )


def _is_public_range(written: str) -> bool:
    """会社の出口にできる範囲か。社内のアドレスと、広すぎる範囲は断る。"""
    try:
        found = ipaddress.IPv4Network(written)
    except ValueError:
        return False
    return found.prefixlen >= 16 and found.is_global


def _check_users(
    service: str,
    found: Mapping[str, Any],
    applications: Mapping[str, Collection[str]],
    source: str,
) -> Iterator[Problem]:
    """使うチームの書き方。種類によらず同じ。"""
    japanese, english = NAMES[service]
    pointer = f"/services/{service}/users"
    users = found.get("users", [])
    if found.get("shared"):
        if users:
            yield Problem(
                source,
                pointer,
                f"会社で共有する{_joined(japanese)}を使うチームは、"
                f"チームの定義（config/teams/<名前>.yaml の {service}）に書きます",
                english=(
                    f"Teams that use the shared {english} are written in the team definition "
                    f"({service} in config/teams/<name>.yaml)"
                ),
            )
        return
    if not users:
        yield Problem(
            source,
            pointer,
            "使うチームを、1 つ以上、書いてください",
            english="Write at least one team that uses it",
        )
    for index, user in enumerate(users):
        team = user["team"]
        if team not in applications:
            yield Problem(
                source,
                f"{pointer}/{index}/team",
                f"チーム {team} の定義（config/teams/{team}.yaml）がありません",
                english=f"The definition of team {team} (config/teams/{team}.yaml) does not exist",
            )
        if team in [other["team"] for other in users[:index]]:
            yield Problem(
                source,
                f"{pointer}/{index}/team",
                f"チーム {team} が重複しています",
                english=f"Team {team} is duplicated",
            )


def _joined(name: str) -> str:
    """文の中に置く形。英字で始まるか終わる名前の、かなや漢字との間には、空白を入れる。"""
    before = " " if name[0].isascii() else ""
    after = " " if name[-1].isascii() else ""
    return f"{before}{name}{after}"


def _check_ai(
    name: str,
    definition: Mapping[str, Any],
    applications: Mapping[str, Collection[str]],
    source: str,
) -> Iterator[Problem]:
    ai = definition["services"]["ai"]
    pointer = "/services/ai"
    networks = definition.get("networks", {})
    if sum(1 for network in networks.values() if network.get("ai")) != 1:
        yield Problem(
            source,
            pointer,
            "AI ワークロード用の VNet（networks の ai: true）が、1 つ要ります",
            english="Exactly one VNet for AI workloads (ai: true in networks) is needed",
        )
    written = {item["name"] for item in definition.get("exemptions", [])}
    for item in exemptions(name, definition):
        if item["name"] in written:
            yield Problem(
                source,
                "/exemptions",
                f"適用除外 '{item['name']}' は、AI の入口のために基盤が足します",
                english=f"The platform adds the exemption '{item['name']}' for the AI gateway",
            )
    models = [model["name"] for model in ai["models"]]
    for index, model in enumerate(models):
        if model in models[:index]:
            yield Problem(
                source,
                f"{pointer}/models/{index}/name",
                f"モデル '{model}' が重複しています",
                english=f"The model '{model}' is duplicated",
            )
    if not ai.get("shared"):
        users = enumerate(ai.get("users", []))
        yield from _check_uses(
            ai,
            [(user["team"], user, source, f"{pointer}/users/{index}") for index, user in users],
            applications,
        )


def _check_uses(
    ai: Mapping[str, Any],
    uses: Sequence[tuple[str, Mapping[str, Any], str, str]],
    applications: Mapping[str, Collection[str]],
) -> Iterator[Problem]:
    """チームごとの使い方。`uses` は、チーム、使い方、書いてあるファイルと、その中の位置。"""
    # 1 つのアプリが 2 つのチームにあると、どのチームの分として数えるかが決まらない。
    owners: dict[str, str] = {}
    for team, use, source, pointer in uses:
        for part, needed, japanese, english in (
            ("callers", "gateway", "AI の入口", "the AI gateway"),
            ("builders", "registry", "コンテナーの置き場", "the container registry"),
        ):
            written = use.get(part, [])
            if written and not ai.get(needed, True):
                yield Problem(
                    source,
                    f"{pointer}/{part}",
                    f"{japanese}のない AI の一式なので、書けません",
                    english=f"This cannot be written because the AI service has no {english[4:]}",
                )
            for index, reference in enumerate(written):
                where = f"{pointer}/{part}/{index}"
                if not _is_object_id(reference):
                    owner, _, application = reference.rpartition("/")
                    if application not in applications.get(owner or team, ()):
                        yield _missing_application(owner or team, application, source, where)
                elif part == "callers" and owners.setdefault(reference, team) != team:
                    yield Problem(
                        source,
                        where,
                        f"同じ ID が、チーム {owners[reference]} にもあります",
                        english=f"The same ID is also in team {owners[reference]}",
                    )


def _missing_application(team: str, application: str, source: str, pointer: str) -> Problem:
    return Problem(
        source,
        pointer,
        f"チーム {team} の定義（config/teams/{team}.yaml）の applications に、"
        f"アプリ {application} がありません",
        english=(
            f"The application {application} is not in applications in the "
            f"definition of team {team} (config/teams/{team}.yaml)"
        ),
    )


def check_shared(
    definitions: Mapping[str, Mapping[str, Any]],
    teams: Mapping[str, Mapping[str, Any]],
    *,
    firewall: bool,
) -> Iterator[Problem]:
    """会社で共有するもの。払い出しをまたぐ決まりと、チームの使い方。

    `definitions` は払い出しの定義、`teams` はチームの定義。キーは、どちらも名前。
    `firewall` は、基盤にファイアウォールがあるか。
    """
    for service, (japanese, english) in NAMES.items():
        owners = shared_owners(definitions, service)
        for name in owners[1:]:
            yield Problem(
                f"config/landing-zones/{name}.yaml",
                f"/services/{service}/shared",
                f"会社で共有する{_joined(japanese)}は、もう払い出し {owners[0]} にあります"
                "（1 つだけ）",
                english=f"Landing zone {owners[0]} already has the shared {english} (only one)",
            )
        if owners:
            continue
        for team, found in sorted(teams.items()):
            if found.get(service):
                yield Problem(
                    f"config/teams/{team}.yaml",
                    f"/{service}",
                    f"会社で共有する{_joined(japanese)}が、まだありません"
                    f"（払い出しの定義の services.{service} の shared）",
                    english=(
                        f"There is no shared {english} yet "
                        f"(shared in services.{service} of a landing zone)"
                    ),
                )
    yield from _check_catalogs(definitions, teams)
    yield from _check_workspaces(definitions, teams)
    owner = shared(definitions, "ai")
    if owner is None:
        return
    if not firewall:
        # スポーク同士は、ファイアウォールを通ってつながる。ないと、ほかの払い出しから届かない。
        # データの一式（Fabric）と Databricks は SaaS なので、ファイアウォールがなくても共有できる。
        yield Problem(
            f"config/landing-zones/{owner}.yaml",
            "/services/ai/shared",
            "会社で共有する AI は、ファイアウォールのある構成（切り替え項目の firewall）でだけ"
            "使えます（ないと、ほかの払い出しから届かない）",
            english=(
                "The shared AI service can be used only in a configuration with a firewall "
                "(the firewall toggle); without it, other landing zones cannot reach it"
            ),
        )
    applications = {
        team: {application["name"] for application in found.get("applications", [])}
        for team, found in teams.items()
    }
    uses = [
        (team, found["ai"], f"config/teams/{team}.yaml", "/ai")
        for team, found in sorted(teams.items())
        if "ai" in found
    ]
    yield from _check_uses(definitions[owner]["services"]["ai"], uses, applications)
