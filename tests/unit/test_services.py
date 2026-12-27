"""基盤が作るサービス（alzkit.services）の決まりと検査。"""

from __future__ import annotations

from typing import Any

import pytest

from alzkit import config, naming, schema, services
from alzkit.paths import RepoPaths, find_repo_root
from alzkit.validate import validate_config

SCHEMAS = RepoPaths(find_repo_root()).schemas
IDENTITY = "11111111-2222-3333-4444-555555555555"
APPLICATIONS = {"sales": {"web", "deploy"}, "factory": set()}


def _zone(ai: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "display_name": "AI",
        "owner": "owner@contoso.example",
        "management_group": "corp",
        "networks": {"japaneast": {"size": 21, "ai": True}},
        "budget": 100000,
        "access": [{"team": "sales", "role": "owner"}],
        "services": {"ai": {"models": [{"name": "gpt-6-luna"}], **ai}},
        **changes,
    }


def _found(ai: dict[str, Any], **changes: Any) -> str:
    return "\n".join(
        str(problem)
        for problem in services.check("ai", _zone(ai, **changes), APPLICATIONS, "ai.yaml")
    )


def _user(team: str = "sales", **changes: Any) -> dict[str, Any]:
    return {"team": team, "monthly_limit_usd": 100, **changes}


@pytest.mark.req("FR-VND-11")
def test_the_ai_service_needs_exactly_one_ai_network() -> None:
    dedicated = {"users": [_user()]}
    assert _found(dedicated) == ""
    assert "1 つ要ります" in _found(dedicated, networks={"japaneast": {"size": 21}})
    both = {region: {"size": 21, "ai": True} for region in ("japaneast", "japanwest")}
    assert "1 つ要ります" in _found(dedicated, networks=both)
    assert services.check("ai", {"networks": {}}, APPLICATIONS, "ai.yaml") is not None


@pytest.mark.req("FR-VND-11")
def test_models_are_listed_once() -> None:
    twice = [{"name": "gpt-6-luna"}, {"name": "gpt-6-luna", "capacity": 10}]
    assert "/services/ai/models/1/name" in _found({"models": twice, "users": [_user()]})


@pytest.mark.req("FR-VND-12")
def test_teams_are_written_in_one_place() -> None:
    """専用のものは払い出しの定義、共有のものはチームの定義にだけ書けること。"""
    assert _found({"shared": True}) == ""
    assert "チームの定義" in _found({"shared": True, "users": [_user()]})
    assert "1 つ以上" in _found({})
    assert "factory2" in _found({"users": [_user("factory2")]})
    assert "重複" in _found({"users": [_user(), _user()]})


@pytest.mark.req("FR-VND-13")
def test_applications_exist_and_belong_to_one_team() -> None:
    known = {"callers": ["sales/web", IDENTITY], "builders": ["sales/deploy"]}
    assert _found({"users": [_user(**known)]}) == ""
    assert "アプリ none がありません" in _found({"users": [_user(callers=["sales/none"])]})
    # 入口や置き場を作らないなら、使うアプリも書けない。
    assert "/callers" in _found({"gateway": False, "users": [_user(**known)]})
    assert "/builders" in _found({"registry": False, "users": [_user(**known)]})
    # 同じ ID が 2 つのチームにあると、どちらの分として数えるかが決まらない。
    users = [_user(callers=[IDENTITY]), _user("factory", callers=[IDENTITY])]
    assert "チーム sales にもあります" in _found({"users": users})


@pytest.mark.req("FR-VND-12", "FR-VND-13")
def test_one_shared_service_and_the_teams_that_use_it() -> None:
    def found(definitions: dict[str, Any], **teams: Any) -> list[str]:
        return [
            str(problem) for problem in services.check_shared(definitions, teams, firewall=True)
        ]

    shared = _zone({"shared": True})
    using = {"ai": {"monthly_limit_usd": 50, "callers": ["web"]}, "applications": [{"name": "web"}]}
    assert found({"ai": shared}, sales=using, factory={}) == []
    assert services.shared({"ai": shared, "x": {}}, "ai") == "ai"
    assert services.shared({"ai": {**shared, "removed": True}}, "ai") is None
    # ファイアウォールがないと、ほかの払い出しから届かない。
    [problem] = services.check_shared({"ai": shared}, {}, firewall=False)
    assert "ファイアウォールのある構成" in str(problem)
    # 2 つは置けない。
    assert "払い出し ai にあります" in "".join(found({"ai": shared, "other": shared}))
    # 共有のものがないのに、使うとは書けない。
    assert "まだありません" in "".join(found({}, sales=using))
    # チームにないアプリ。
    assert "アプリ web がありません" in "".join(
        found({"ai": shared}, sales={"ai": using["ai"], "applications": []})
    )


@pytest.mark.req("FR-VND-12")
def test_users_are_read_from_the_place_they_are_written() -> None:
    teams = {
        "sales": {"ai": {"monthly_limit_usd": 50, "callers": ["web", IDENTITY]}},
        "factory": {},
    }
    assert services.ai_users(_zone({"shared": True}), teams) == {
        "sales": {
            "team": "sales",
            "monthly_limit_usd": 50,
            "callers": ["sales/web", IDENTITY],
        }
    }
    assert services.ai_users(_zone({"users": [_user("factory")]}), teams) == {
        "factory": _user("factory")
    }
    assert services.ai_users({}, teams) == {}


@pytest.mark.req("FR-VND-11", "FR-GOV-04")
def test_the_gateway_exemption_covers_two_policies_in_the_ai_resource_group() -> None:
    """AI の入口に要る適用除外は、AI のリソースグループの、2 本のポリシーだけであること。"""
    zone = _zone({"users": [_user()]}, exemptions=[{"name": "mine"}])
    [exemption] = services.exemptions("shop", zone)
    assert exemption["resource_group"] == naming.ai_resource_group("shop") == "rg-shop-ai"
    # 1 本は SKU の一覧にない。もう 1 本は、この SKU にない口を閉じる修復で、毎回失敗する。
    assert exemption["policies"] == ["Deny-Apim-Sku-Vnet", "Dine-Apim-Public-NetworkAccess"]
    assert [item["name"] for item in services.with_exemptions("shop", zone)["exemptions"]] == [
        "mine",
        exemption["name"],
    ]
    without = _zone({"gateway": False, "users": [_user()]})
    assert services.exemptions("shop", without) == []
    assert services.with_exemptions("shop", without) is without
    # 同じ名前を、利用者は使えない。
    same = [{"name": exemption["name"]}]
    assert "基盤が足します" in _found({"users": [_user()]}, exemptions=same)


@pytest.mark.req("FR-VND-11", "FR-VND-12")
def test_the_whole_repository_accepts_a_shared_service(scratch_repo: RepoPaths) -> None:
    """定義のファイルに書いて、CI と同じ検証に通ること。"""
    zone = _zone({"shared": True}, subscription_id="77777777-7777-7777-7777-777777777777")
    folder = scratch_repo.config / "landing-zones"
    schema_name = "landing-zone.schema.json"
    assert schema.validate(zone, schema_name, scratch_repo.schemas, "ai.yaml") == []
    team = next(iter(config.read_teams(scratch_repo.config)))
    path = scratch_repo.config / config.TEAMS_DIR / f"{team}.yaml"
    zone["access"] = [{"team": team, "role": "owner"}]
    text = config.yaml.safe_dump(zone, allow_unicode=True)
    settings = scratch_repo.config / config.SETTINGS_FILE
    changed = {**config.read_yaml(settings), "profile": "production"}
    changed.pop("toggles", None)
    settings.write_text(config.yaml.safe_dump(changed, allow_unicode=True), encoding="utf-8")
    before = {str(problem) for problem in validate_config(scratch_repo)}
    (folder / "ai-shared.yaml").write_text(text, encoding="utf-8")
    path.write_text(
        path.read_text(encoding="utf-8") + "ai: { monthly_limit_usd: 30 }\n", encoding="utf-8"
    )
    assert {str(problem) for problem in validate_config(scratch_repo)} - before == set()
    (folder / "ai-shared.yaml").unlink()
    assert any("まだありません" in str(problem) for problem in validate_config(scratch_repo))


def _data(**data: Any) -> dict[str, Any]:
    zone = _zone({})
    del zone["networks"]
    return {**zone, "services": {"data": {"capacity": "F2", **data}}}


@pytest.mark.req("FR-VND-14", "FR-VND-15")
def test_the_data_service_has_users_and_hours_that_make_sense() -> None:
    def found(**data: Any) -> str:
        zone = _data(**data)
        assert schema.validate(zone, "landing-zone.schema.json", SCHEMAS, "data.yaml") == []
        return "\n".join(
            str(problem) for problem in services.check("data", zone, APPLICATIONS, "data.yaml")
        )

    # VNet は要らない。使うチームは、AI の一式と同じ決まり。
    assert found(users=[{"team": "sales"}], hours={"start": 9, "stop": 18}) == ""
    assert "1 つ以上" in found()
    assert "factory2" in found(users=[{"team": "factory2"}])
    assert "重複" in found(users=[{"team": "sales"}, {"team": "sales"}])
    assert "チームの定義" in found(shared=True, users=[{"team": "sales"}])
    assert found(shared=True) == ""
    late = found(shared=True, hours={"start": 9, "stop": 9})
    assert "/services/data/hours/stop" in late and "動かし始める時刻より後" in late


@pytest.mark.req("FR-VND-14", "FR-VND-15")
def test_the_shared_data_service_works_without_a_firewall() -> None:
    def found(definitions: dict[str, Any], **teams: Any) -> str:
        return "".join(
            str(problem) for problem in services.check_shared(definitions, teams, firewall=False)
        )

    shared = _data(shared=True)
    using = {"data": True}
    assert found({"data": shared}, sales=using, factory={}) == ""
    assert "払い出し data にあります" in found({"data": shared, "other": shared})
    assert "まだありません" in found({}, sales=using)
    assert services.shared({"data": shared}, "data") == "data"
    assert services.shared({"data": shared}, "ai") is None

    teams = {"sales": using, "factory": {}, "lab": {"data": False}}
    assert services.team_users("data", shared, teams) == ["sales"]
    assert services.team_users("data", _data(users=[{"team": "factory"}]), teams) == ["factory"]
    assert services.team_users("data", {}, teams) == []
    assert naming.data_workspace("shop", "営業") == "営業 (shop)"


@pytest.mark.req("FR-VND-16")
def test_two_places_for_data_in_databricks_never_have_the_same_name() -> None:
    """カタログの名前は、会社の中で 1 つ。払い出しとチームの名前の組み合わせで重なる。"""

    def zone(**databricks: Any) -> dict[str, Any]:
        return {"services": {"databricks": databricks}}

    def found(definitions: dict[str, Any], **teams: Any) -> list[str]:
        written = {name.replace("_", "-"): team for name, team in teams.items()}
        return [
            str(problem) for problem in services.check_shared(definitions, written, firewall=False)
        ]

    using = {"databricks": True}
    dedicated = zone(users=[{"team": "portal"}])
    common = zone(shared=True)
    assert found({"lake": common, "shop": dedicated}, sales_portal=using, portal={}) == []

    [problem] = found({"lake": common, "sales": dedicated}, sales_portal=using, portal={})
    assert "config/landing-zones/sales.yaml" in problem and "sales_portal" in problem
    assert "/services/databricks/users/0/team" in problem
    # 取り消した払い出しの名前は、また使える。
    gone = {**dedicated, "removed": True}
    assert found({"lake": common, "sales": gone}, sales_portal=using, portal={}) == []

    # 初めからあるもの。
    [problem] = found({"lake": common}, system=using)
    assert "config/teams/system.yaml" in problem


@pytest.mark.req("FR-VND-15")
def test_teams_with_the_same_display_name_cannot_share_the_data_service() -> None:
    """Fabric のワークスペースの名前になる。同じ名前では作れない。"""
    teams = {
        "sales": {"display_name": "営業", "data": True},
        "sales-2": {"display_name": "営業", "data": True},
        "sales-3": {"display_name": "営業"},
    }
    definitions = {"lake": _data(shared=True), "shop": _data(users=[{"team": "sales-3"}])}
    [problem] = services.check_shared(definitions, teams, firewall=False)
    assert "config/teams/sales-2.yaml" in str(problem) and "/display_name" in str(problem)
    teams["sales-2"]["display_name"] = "営業 2"
    assert list(services.check_shared(definitions, teams, firewall=False)) == []
