"""申請のフォームと、払い出しの定義の読み書き。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzkit import config
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal import forms as forms_module
from alzportal import i18n
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_teams import TEAMS
from alzportal.forms import Change, Forms, Invalid, localized, path
from alzportal.request_kinds import KINDS
from alzportal.vault import jwk

from .conftest import sign_in

KIND = {kind.key: kind for kind in KINDS}
NETWORK = KIND["network"]
SALES = LANDING_ZONES["sales-portal"]


def _refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [key for key in node if key in ("$ref", "$defs")] + [
            found for item in node.values() for found in _refs(item)
        ]
    if isinstance(node, list):
        return [found for item in node for found in _refs(item)]
    return []


@pytest.mark.req("FR-PRT-03")
def test_form_is_the_part_of_the_schema_the_request_may_change(
    forms: Forms, repo: RepoPaths
) -> None:
    def read(name: str) -> dict[str, Any]:
        found: dict[str, Any] = json.loads((repo.schemas / name).read_text(encoding="utf-8"))
        return found

    whole = read("landing-zone.schema.json")
    schemas = {
        "landing_zone": whole,
        "platform": read("settings.schema.json"),
        "team": read("team.schema.json"),
    }

    for kind in KINDS:
        form = forms.schema(kind)
        if kind.account:
            # アカウントの申請は、ファイルを変えない。フォームは、ポータルが決める。
            assert set(form["properties"]) == set(form["required"]) == set(kind.fields)
            continue
        names = set(form["properties"]) - {"name"}
        assert names == set(kind.fields)
        assert names <= set(schemas[kind.target]["properties"])
        # 画面は、参照をたどらない。
        assert _refs(form) == []
    budget = forms.schema(KIND["budget"])
    assert budget["required"] == ["budget"]
    assert budget["properties"]["budget"]["title"] == whole["properties"]["budget"]["title"]


@pytest.mark.req("FR-PRT-03")
def test_networks_are_offered_for_the_regions_of_the_platform(
    forms: Forms, platform: Platform
) -> None:
    networks = forms.schema(KIND["network"])["properties"]["networks"]

    assert list(networks["properties"]) == list(platform.regions)
    assert networks["additionalProperties"] is False
    assert networks["properties"]["japaneast"]["required"] == ["size"]


@pytest.mark.req("FR-PRT-03", "FR-VND-01")
def test_new_subscription_asks_for_a_name_and_an_existing_subscription_without_billing(
    repo: RepoPaths, platform: Platform
) -> None:
    without = Forms(repo, replace(platform, new_subscriptions=False)).schema(KIND["subscription"])
    billed = Forms(repo, replace(platform, new_subscriptions=True)).schema(KIND["subscription"])

    assert next(iter(without["properties"])) == "name"
    assert without["properties"]["name"]["pattern"] == config.LANDING_ZONE_NAME
    assert "subscription_id" in without["required"]
    # 作れないわけと、作れるようにする方法を、その欄に出す。
    assert "OPS-004" in without["properties"]["subscription_id"]["description"]
    # 請求先を決めた基盤では、書かなければ、新しく作る。
    assert "subscription_id" not in billed["required"]
    assert "name" in billed["required"]


def test_blank_fields_count_as_not_written(forms: Forms) -> None:
    sent = {
        "networks": {
            "japaneast": {"size": 24, "subnets": []},
            "japanwest": {"size": None, "subnets": []},
        }
    }

    assert forms.accepted(KIND["network"], sent) == {"networks": {"japaneast": {"size": 24}}}
    # 「有料のプランなし」は、書かないのとは違う。
    assert forms.accepted(KIND["defender"], {"defender_plans": []}) == {"defender_plans": []}
    assert forms.accepted(KIND["defender"], {}) == {}
    # 適用除外は、1 つもなければ、書かない。
    assert forms.accepted(KIND["exemption"], {"exemptions": []}) == {}
    # 廃止は、「する」のときだけ書く。
    assert forms.accepted(KIND["retire"], {"decommissioned": True}) == {"decommissioned": True}
    assert forms.accepted(KIND["retire"], {"decommissioned": False}) == {}
    # 前後の空白と改行は、落とす（末尾の改行は、スキーマのパターンを通ってしまう）。
    zones = {"private_dns_zones": ["corp.example.com\n", " sales.example.com"]}
    assert forms.accepted(KIND["dns"], zones) == {
        "private_dns_zones": ["corp.example.com", "sales.example.com"]
    }


def test_problems_point_at_the_field(forms: Forms) -> None:
    sent = {
        "budget": 0,
        "access": [{"principal_id": "だれか", "principal_type": "User"}],
        "extra": "x",
    }

    with pytest.raises(Invalid) as raised:
        forms.accepted(KIND["subscription"], sent)

    found = {problem["location"]: problem["message"] for problem in raised.value.problems}
    assert found["/budget"] == "小さすぎます"
    assert found["/access/0/principal_id"] == "形が合っていません"
    assert found["/access/0/role"] == "入力が要ります"
    assert found["/name"] == "入力が要ります"
    assert found["/display_name"] == "入力が要ります"
    assert found[""] == "ここに書けない項目があります"


def test_each_missing_field_is_told_once(forms: Forms) -> None:
    """抜けている項目がいくつあっても、項目ごとに 1 回だけ知らせる。"""
    with pytest.raises(Invalid) as invalid:
        forms.accepted(KIND["subscription"], {})

    locations = [problem["location"] for problem in invalid.value.problems]
    assert len(locations) > 1
    assert len(locations) == len(set(locations))


def test_every_check_the_schemas_use_has_a_message_of_its_own(repo: RepoPaths) -> None:
    """スキーマが使う検査には、どれも画面に出す文がある（検査の部品の英語の文を、出さない）。"""
    simple = {
        "pattern", "type", "enum", "const", "format", "multipleOf", "uniqueItems",
        "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
        "minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties",
        "propertyNames", "additionalProperties",
    }  # fmt: skip
    used: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            used.update(simple & node.keys())
            for key, value in node.items():
                # 項目の名前（properties の下）は、検査の種類ではない。
                for child in value.values() if key == "properties" else [value]:
                    walk(child)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for file in sorted(repo.schemas.glob("*.json")):
        walk(json.loads(file.read_text(encoding="utf-8")))

    assert used and used <= forms_module._messages().keys()


def test_exemption_for_one_resource_needs_its_resource_group(forms: Forms) -> None:
    exemption = {
        "name": "one-disk",
        "assignment": "landingzones/Enforce-Encrypt-CMK0",
        "category": "waiver",
        "reason": "検証用のディスクで、守るデータを置かない。",
        "expires": "2099-01-01",
        "resource": "Microsoft.Compute/disks/disk-1",
    }

    with pytest.raises(Invalid) as raised:
        forms.accepted(KIND["exemption"], {"exemptions": [exemption]})

    assert raised.value.problems == [
        {"location": "/exemptions/0/resource_group", "message": "入力が要ります"}
    ]


def test_request_replaces_only_its_own_fields(forms: Forms) -> None:
    grown = {"japaneast": {"size": 24, "subnets": [{"name": "snet-app", "size": 26}]}}

    merged = forms.merged(KIND["network"], SALES, {"networks": grown})

    assert merged == {**SALES, "networks": grown}
    # スキーマの順に並べる。だれが書いても、同じファイルになる。
    assert list(merged) == [
        "display_name",
        "owner",
        "management_group",
        "subscription_id",
        "budget",
        "access",
        "networks",
        "private_dns_zones",
        "firewall_rules",
        "exemptions",
        "purchases",
    ]
    # 書かなかった項目は、定義から消える（VNet をやめる、既定に戻す）。
    assert "networks" not in forms.merged(KIND["network"], SALES, {})
    assert forms.merged(KIND["budget"], SALES, {"budget": 1})["access"] == SALES["access"]


@pytest.mark.req("FR-PRT-03", "FR-PRT-04")
def test_definition_passes_the_same_checks_as_ci(forms: Forms, repo: RepoPaths) -> None:
    assert forms.problems(NETWORK, "sales-portal", SALES) == []

    too_small = {"japaneast": {"size": 28, "subnets": [{"name": "snet-app", "size": 26}]}}
    # 適用除外（移した先に掛からない割り当てを指す）、カスタムの DNS ゾーンとファイアウォールの
    # ルール（sandbox には作れない）は、外しておく。
    left_out = ("exemptions", "private_dns_zones", "firewall_rules")
    sandbox = {key: value for key, value in SALES.items() if key not in left_out}
    sandbox["management_group"] = "sandbox"
    existing = config.read_yaml(repo.config / "landing-zones" / "sales-portal.yaml")
    taken = {
        **LANDING_ZONES["data-lab"],
        "subscription_id": existing["subscription_id"],
    }

    assert [
        problem["location"]
        for problem in forms.problems(NETWORK, "sales-portal", {**SALES, "networks": too_small})
    ] == ["/networks/japaneast/subnets"]
    assert forms.problems(NETWORK, "sales-portal", sandbox) == [
        {"location": "/networks", "message": "sandbox には VNet を払い出せません"}
    ]
    # ほかの払い出しとの重なりも、見つける（配布物に入っている定義と比べる）。
    assert forms.problems(NETWORK, "data-lab", LANDING_ZONES["data-lab"]) == []
    (overlap,) = forms.problems(NETWORK, "data-lab", taken)
    assert overlap["location"] == ""
    assert overlap["message"].startswith("config/landing-zones/sales-portal.yaml: ")
    assert overlap["message"].endswith("と同じサブスクリプションです")


def test_file_reads_back_as_the_same_definition(forms: Forms) -> None:
    text = forms.render(NETWORK, SALES)

    assert text.startswith("# 払い出しの定義。ポータルの申請で書いた。")
    assert config.parse_yaml(text) == SALES
    assert "営業ポータル" in text
    assert list(config.parse_yaml(text)) == list(SALES)
    assert path(NETWORK, "sales-portal") == "config/landing-zones/sales-portal.yaml"


@pytest.mark.req("FR-PRT-06")
def test_changes_are_told_in_the_words_of_the_form(forms: Forms) -> None:
    grown = {
        "japaneast": {
            "size": 24,
            "subnets": [{"name": "snet-app", "size": 26}, {"name": "snet-batch", "size": 27}],
        },
        "japanwest": {"size": 26},
    }

    assert forms.changes(KIND["network"], SALES, {**SALES, "networks": grown}) == [
        Change("ネットワーク › japaneast › サブネット", "名前: snet-data、大きさ: 27", ""),
        Change("ネットワーク › japaneast › サブネット", "", "名前: snet-batch、大きさ: 27"),
        Change("ネットワーク › japanwest › VNet の大きさ", "", "26"),
    ]
    assert forms.changes(KIND["budget"], SALES, {**SALES, "budget": 50000}) == [
        Change("月の予算", "30000", "50000")
    ]
    assert forms.changes(KIND["defender"], SALES, {**SALES, "defender_plans": []}) == [
        Change("Defender for Cloud のプラン", "", "なし")
    ]
    assert forms.changes(KIND["retire"], SALES, {**SALES, "decommissioned": True}) == [
        Change("廃止", "", "する")
    ]
    # 表示名と責任者は、2 つだけを変える。ほかの項目は、フォームに出ない。
    renamed = {**SALES, "display_name": "営業サイト", "owner": "suzuki@example.com"}
    assert forms.changes(KIND["details"], SALES, renamed) == [
        Change("表示名", "営業ポータル", "営業サイト"),
        Change("責任者", SALES["owner"], "suzuki@example.com"),
    ]
    assert forms.merged(KIND["details"], SALES, renamed)["budget"] == SALES["budget"]
    # 新しい払い出しでは、書いたものが、すべて「足す」になる。
    new = forms.changes(KIND["subscription"], None, LANDING_ZONES["recruit-site"])
    assert Change("表示名", "", "採用サイト") in new
    assert all(change.before == "" for change in new)


@pytest.mark.req("FR-PRT-27")
def test_settings_file_is_kept_in_the_form_the_portal_writes(
    forms: Forms, repository: RepoPaths
) -> None:
    """設定ファイルは、ポータルが書く形のまま置いてあること。

    申請の PR の差分に、申請と関係のない行（並び、空行、コメント）が出ない。
    """
    file = repository.config / config.SETTINGS_FILE

    assert forms.render(KIND["settings"], config.read_yaml(file)) == file.read_text(
        encoding="utf-8"
    )


@pytest.mark.req("FR-PRT-03")
def test_one_of_several_ways_is_asked_for_in_words(forms: Forms) -> None:
    """どれか 1 つだけを書く項目（チームかアプリか相手の ID か）の問題は、項目の名前で知らせる。

    2 つのうちの一方（GitHub かマネージド ID か）は、test_team_requests で確かめる。
    """
    neither = {"access": [{"role": "owner"}]}

    with pytest.raises(Invalid) as invalid:
        forms.accepted(KIND["access"], neither)

    assert invalid.value.problems == [
        {
            "location": "/access/0",
            "message": "「チーム」か、「アプリ」か、「オブジェクト ID」と「相手の種類」の、"
            "どれか 1 つを書いてください",
        }
    ]


@pytest.mark.req("FR-PRT-03", "FR-IAM-08")
def test_access_offers_the_defined_teams_and_their_applications(forms: Forms) -> None:
    """使う人のチームとアプリは、定義のあるものから選ぶ。チームとアプリの表示名を添える。"""
    item = forms.schema(KIND["access"])["properties"]["access"]["items"]["properties"]

    assert item["team"]["enum"] == ["recruit", "sales-portal"]
    assert item["application"]["enum"] == ["sales-portal/web"]
    assert item["application"]["x-labels"] == {
        "sales-portal/web": "営業ポータルの開発チーム の 営業ポータル（sales-portal/web）"
    }
    web = {"application": "sales-portal/web", "role": "contributor"}
    assert forms.accepted(KIND["access"], {"access": [web]}) == {"access": [web]}
    # 定義にないアプリは、選べない。
    with pytest.raises(Invalid) as invalid:
        forms.accepted(KIND["access"], {"access": [{**web, "application": "recruit/web"}]})
    assert [problem["location"] for problem in invalid.value.problems] == ["/access/0/application"]


# --- 言語（ADR-0048） ----------------------------------------------------------

ENGLISH = re.compile(r"^[\x00-\x7f]*$")


def test_schema_takes_the_english_next_to_each_japanese_text() -> None:
    """英語では、項目名と説明と費用を `x-en` のものにする。`x-en` は、どちらの言語でも送らない。"""
    node = {
        "title": "月の予算",
        "description": "1 か月の予算。",
        "x-en": {"title": "Monthly budget"},
        "type": "object",
        "properties": {
            "firewall": {
                "title": "Azure Firewall",
                "description": "ハブに置く。",
                "x-cost": "時間料金",
                "x-en": {"description": "Put in the hub.", "x-cost": "Hourly price"},
                "type": "boolean",
            },
            # 項目の名前が description でも、項目名や説明とは取り違えない。
            "description": {"title": "説明", "x-en": {"title": "Description"}, "type": "string"},
        },
        "oneOf": [{"title": "チーム", "x-en": {"title": "Team"}}],
    }

    assert localized(node, "ja") == {
        "title": "月の予算",
        "description": "1 か月の予算。",
        "type": "object",
        "properties": {
            "firewall": {
                "title": "Azure Firewall",
                "description": "ハブに置く。",
                "x-cost": "時間料金",
                "type": "boolean",
            },
            "description": {"title": "説明", "type": "string"},
        },
        "oneOf": [{"title": "チーム"}],
    }
    english = localized(node, "en")
    assert english == {
        "title": "Monthly budget",
        # 英語がなければ、日本語のまま。
        "description": "1 か月の予算。",
        "type": "object",
        "properties": {
            "firewall": {
                "title": "Azure Firewall",
                "description": "Put in the hub.",
                "x-cost": "Hourly price",
                "type": "boolean",
            },
            "description": {"title": "Description", "type": "string"},
        },
        "oneOf": [{"title": "Team"}],
    }
    # 言語を渡さなければ、いまの言語。元のスキーマは変えない。
    with i18n.using("en"):
        assert localized(node) == english
    assert node["x-en"] == {"title": "Monthly budget"}


def test_form_is_sent_in_the_language_of_the_screen(
    scratch_repo: RepoPaths, platform: Platform
) -> None:
    """参照（$ref）の先と、参照する側で書き替えた項目名は、それぞれの英語になる。"""
    file = scratch_repo.schemas / "settings.schema.json"
    settings = json.loads(file.read_text(encoding="utf-8"))
    settings["properties"]["toggles"]["x-en"] = {"title": "Items changed from the profile"}
    file.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    file = scratch_repo.schemas / "toggles.schema.json"
    toggles = json.loads(file.read_text(encoding="utf-8"))
    firewall = toggles["properties"]["firewall"]
    firewall["x-en"] = {"description": "Put Azure Firewall in the hub.", "x-cost": "Hourly price"}
    toggles["properties"]["expressroute_gateway"]["x-en"] = {"title": "ExpressRoute gateway"}
    file.write_text(json.dumps(toggles, ensure_ascii=False), encoding="utf-8")
    forms = Forms(scratch_repo, platform)
    current = config.read_yaml(scratch_repo.config / config.SETTINGS_FILE)
    flipped = not forms.initial(KIND["toggles"], current)["toggles"]["expressroute_gateway"]
    changed = {
        **current,
        "toggles": {**current.get("toggles", {}), "expressroute_gateway": flipped},
    }

    with i18n.using("en"):
        english = forms.schema(KIND["toggles"])
        changes = forms.changes(KIND["toggles"], current, changed)
    japanese = forms.schema(KIND["toggles"])

    assert "x-en" not in json.dumps(english) and "x-en" not in json.dumps(japanese)
    shown = english["properties"]["toggles"]
    # ポータルが付ける項目名は、ポータルの英語。
    assert shown["title"] == "Toggles"
    assert ENGLISH.match(shown["description"])
    assert shown["properties"]["firewall"]["description"] == "Put Azure Firewall in the hub."
    assert shown["properties"]["firewall"]["x-cost"] == "Hourly price"
    assert [change.label for change in changes] == ["Toggles › ExpressRoute gateway"]
    # 日本語は、元のまま。
    in_japanese = japanese["properties"]["toggles"]
    assert in_japanese["title"] == "切り替え項目"
    assert in_japanese["properties"]["firewall"]["x-cost"] == firewall["x-cost"]
    assert in_japanese["properties"]["expressroute_gateway"]["title"] == "ExpressRoute ゲートウェイ"


def test_fixed_texts_of_the_forms_are_in_english(forms: Forms) -> None:
    """種類の呼び名、ポータルが足す項目、検査の結果、変わるところの値。"""
    with i18n.using("en"):
        titles = [(kind.title, kind.summary) for kind in KINDS]
        new = forms.schema(KIND["subscription"])["properties"]["name"]
        account = forms.schema(KIND["account"])["properties"]
        zones = forms.schema(KIND["dns"])["properties"]["private_dns_zones"]
        with pytest.raises(Invalid) as raised:
            forms.accepted(KIND["subscription"], {"budget": 0, "extra": "x"})
        with pytest.raises(Invalid) as neither:
            forms.accepted(KIND["access"], {"access": [{"role": "owner"}]})
        retired = forms.changes(KIND["retire"], SALES, {**SALES, "decommissioned": True})
        no_plans = forms.changes(KIND["defender"], SALES, {**SALES, "defender_plans": []})
        grown = forms.changes(
            KIND["network"],
            SALES,
            {**SALES, "networks": {"japaneast": {**SALES["networks"]["japaneast"], "size": 23}}},
        )
        labels = forms.schema(KIND["access"])["properties"]["access"]["items"]["properties"]

    assert ("Budget change", "Change the monthly budget.") in titles
    assert all(ENGLISH.match(title + summary) for title, summary in titles)
    assert new["title"] == "Name"
    assert ENGLISH.match(new["description"])
    assert [account[name]["title"] for name in ("display_name", "name")] == [
        "Display name",
        "Sign-in name",
    ]
    assert zones["title"] == "Zones to create"
    assert ENGLISH.match(zones["description"])
    found = {problem["location"]: problem["message"] for problem in raised.value.problems}
    assert found["/budget"] == "Too small"
    assert found["/name"] == "Required"
    assert found[""] == "Contains an item not allowed here"
    (one_of,) = neither.value.problems
    assert one_of["message"].startswith("Write only one of ")
    assert [(change.before, change.after) for change in retired] == [("", "Yes")]
    assert [(change.before, change.after) for change in no_plans] == [("", "None")]
    assert [change.after for change in grown] == ["23"]
    assert labels["team"]["x-labels"]["sales-portal"].endswith(" (sales-portal)")
    assert labels["application"]["x-labels"]["sales-portal/web"] == (
        "営業ポータルの開発チーム: 営業ポータル (sales-portal/web)"
    )


def test_files_are_written_in_japanese_whatever_the_language(forms: Forms) -> None:
    """リポジトリに書くファイルは、リポジトリの言語（日本語）のまま（ADR-0048）。"""
    with i18n.using("en"):
        text = forms.render(NETWORK, SALES)

    assert text.startswith("# 払い出しの定義。ポータルの申請で書いた。")


def test_problems_of_the_checks_are_in_the_language_of_the_screen(
    forms: Forms, repo: RepoPaths
) -> None:
    """CI と同じ検証で見つけた問題も、画面の言語で返す。日本語は、これまでと同じ。"""
    left_out = ("exemptions", "private_dns_zones", "firewall_rules")
    sandbox = {key: value for key, value in SALES.items() if key not in left_out}
    sandbox["management_group"] = "sandbox"
    existing = config.read_yaml(repo.config / "landing-zones" / "sales-portal.yaml")
    taken = {
        **LANDING_ZONES["data-lab"],
        "subscription_id": existing["subscription_id"],
    }

    with i18n.using("en"):
        english = forms.problems(NETWORK, "sales-portal", sandbox)
        (overlap,) = forms.problems(NETWORK, "data-lab", taken)
    japanese = forms.problems(NETWORK, "sales-portal", sandbox)

    assert english == [{"location": "/networks", "message": "A VNet cannot be vended to sandbox"}]
    # ほかのファイルで見つかった問題には、ファイルの名前を付ける。
    assert overlap == {
        "location": "",
        "message": "config/landing-zones/sales-portal.yaml: "
        "This is the same subscription as config/landing-zones/data-lab.yaml",
    }
    assert japanese == [{"location": "/networks", "message": "sandbox には VNet を払い出せません"}]


def test_api_returns_the_problems_of_the_checks_in_the_language_of_the_screen(
    client: TestClient, hub: DemoGitHub, vault: DemoVault
) -> None:
    """`Accept-Language: en` なら英語。なければ、これまでと同じ日本語（ADR-0048）。"""
    hub.exists = hub.installed = True
    vault.key = {"key": jwk(hub.key), "tags": {"app_id": str(hub.APP_ID), "slug": hub.SLUG}}
    sign_in(client, "sato")
    # 宛先を、名前ではなくアドレスで書いた application のルール（形は、スキーマに合っている）。
    rule = {
        "name": "partner-files",
        "description": "取引先のファイル置き場へ、受注のデータを送る",
        "type": "application",
        "fqdns": ["files.partner.example.com"],
        "addresses": ["203.0.113.20"],
    }
    body = {
        "kind": "firewall",
        "landing_zone": "sales-portal",
        "value": {"firewall_rules": [*SALES["firewall_rules"], rule]},
        "reason": "取引先と、受注のデータをやり取りする。",
    }

    japanese = client.post("/api/requests", json=body)
    english = client.post("/api/requests", json=body, headers={"Accept-Language": "en"})

    assert (japanese.status_code, english.status_code) == (422, 422)
    assert japanese.json()["problems"] == [
        {
            "location": "/firewall_rules/2/addresses",
            "message": "application のルールの宛先は、名前（fqdns）で書きます",
        }
    ]
    assert english.json()["problems"] == [
        {
            "location": "/firewall_rules/2/addresses",
            "message": "Write the destinations of an application rule as names (fqdns)",
        }
    ]


def _shared(forms: Forms, monkeypatch: pytest.MonkeyPatch, *, firewall: bool, exists: bool) -> None:
    """ファイアウォールの有無と、会社で共有する AI の有無を決める。"""
    toggles = {**forms._platform.toggles, "firewall": firewall}
    monkeypatch.setattr(forms, "_platform", replace(forms._platform, toggles=toggles))
    zone = {"services": {"ai": {"shared": True, "models": [{"name": "gpt-6-luna"}]}}}
    monkeypatch.setattr(forms, "_landing_zones", lambda: {"ai-shared": zone} if exists else {})


@pytest.mark.req("FR-VND-12", "FR-PRT-03")
def test_shared_ai_is_offered_only_when_it_can_be_used(
    forms: Forms, monkeypatch: pytest.MonkeyPatch
) -> None:
    """共有の AI は、届く構成で、まだないときだけ選べて、だめなら理由が出ること。"""

    def reason() -> str | None:
        ai = forms.schema(KIND["service"])["properties"]["services"]["properties"]["ai"]
        found: str | None = ai["properties"]["shared"].get("x-unavailable")
        return found

    def using() -> str | None:
        found: str | None = forms.schema(KIND["team_ai"])["properties"]["ai"].get("x-unavailable")
        return found

    _shared(forms, monkeypatch, firewall=False, exists=False)
    assert "ファイアウォールのない構成" in (reason() or "")
    assert "まだありません" in (using() or "")
    assert forms.initial(KIND["team_ai"], {}) == {}

    _shared(forms, monkeypatch, firewall=True, exists=False)
    assert reason() is None

    _shared(forms, monkeypatch, firewall=True, exists=True)
    assert "払い出し ai-shared にあります" in (reason() or "")
    assert using() is None
    assert forms.initial(KIND["team_ai"], {}) == {"ai": {}}


@pytest.mark.req("FR-VND-14", "FR-VND-15", "FR-PRT-03")
def test_shared_data_is_offered_only_when_it_can_be_used(
    forms: Forms, monkeypatch: pytest.MonkeyPatch
) -> None:
    """データの一式は、ファイアウォールがなくても共有でき、まだないときだけ選べること。"""

    def reasons() -> tuple[str | None, str | None]:
        data = forms.schema(KIND["data_service"])["properties"]["services"]["properties"]
        assert list(data) == ["data"]
        using = forms.schema(KIND["team_data"])["properties"]["data"]
        return data["data"]["properties"]["shared"].get("x-unavailable"), using.get("x-unavailable")

    _shared(forms, monkeypatch, firewall=False, exists=False)
    new, use = reasons()
    assert new is None
    assert "まだありません" in (use or "")
    assert forms.initial(KIND["team_data"], {}) == {}

    zone = {"services": {"data": {"shared": True, "capacity": "F2"}}}
    monkeypatch.setattr(forms, "_landing_zones", lambda: {"data-shared": zone})
    new, use = reasons()
    assert "払い出し data-shared にあります" in (new or "")
    assert use is None
    assert forms.initial(KIND["team_data"], {}) == {"data": True}


@pytest.mark.req("FR-VND-16", "FR-PRT-03")
def test_shared_databricks_is_offered_only_when_it_can_be_used(
    forms: Forms, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Databricks も、ファイアウォールがなくても共有でき、まだないときだけ選べること。"""

    def reasons() -> tuple[str | None, str | None]:
        found = forms.schema(KIND["databricks_service"])["properties"]["services"]["properties"]
        assert list(found) == ["databricks"]
        using = forms.schema(KIND["team_databricks"])["properties"]["databricks"]
        shared = found["databricks"]["properties"]["shared"]
        return shared.get("x-unavailable"), using.get("x-unavailable")

    _shared(forms, monkeypatch, firewall=False, exists=False)
    new, use = reasons()
    assert new is None
    assert "まだありません" in (use or "")

    zone = {"services": {"databricks": {"shared": True, "sql_size": "2X-Small"}}}
    monkeypatch.setattr(forms, "_landing_zones", lambda: {"analytics": zone})
    new, use = reasons()
    assert "払い出し analytics にあります" in (new or "")
    assert use is None
    assert forms.initial(KIND["team_databricks"], {}) == {"databricks": True}


@pytest.mark.req("FR-VND-14", "FR-PRT-03")
def test_one_request_changes_one_service_and_keeps_the_other(forms: Forms) -> None:
    """データの一式の申請が、もうある AI の一式を消さないこと。"""
    kind = KIND["data_service"]
    ai = {"models": [{"name": "gpt-6-luna"}], "users": [{"team": "sales-portal"}]}
    current = {**SALES, "services": {"ai": ai}}
    assert forms.initial(kind, current)["services"] == {"data": {}}

    data = {"capacity": "F2", "users": [{"team": "sales-portal"}]}
    value = forms.accepted(kind, {"services": {"data": data}})
    assert forms.merged(kind, current, value)["services"] == {"ai": ai, "data": data}
    definition = forms.merged(kind, dict(SALES), value)
    assert forms.problems(kind, "sales-portal", definition, SALES) == []


@pytest.mark.req("FR-VND-11", "FR-PRT-03")
def test_ai_service_is_asked_with_the_network_it_needs(forms: Forms) -> None:
    """AI の一式と、それを置く VNet を、1 つの申請で書けること。使うチームは、あるものから選ぶ。"""
    kind = KIND["service"]
    form = forms.schema(kind)
    ai = form["properties"]["services"]["properties"]["ai"]
    team = ai["properties"]["users"]["items"]["properties"]["team"]
    assert team["enum"] == sorted(TEAMS)
    assert "11 万円" in ai["properties"]["gateway"]["x-cost"]
    assert forms.initial(kind, SALES)["services"] == {"ai": {}}

    value = forms.accepted(
        kind,
        {
            "networks": {**SALES["networks"], "japanwest": {"size": 21, "ai": True}},
            "services": {
                "ai": {
                    "models": [{"name": "gpt-6-luna"}],
                    "gateway": False,
                    "users": [{"team": "sales-portal", "monthly_limit_usd": 100}],
                }
            },
        },
    )
    # 「作らない」は、書かないのとは違う（書かなければ、作る）。
    assert value["services"]["ai"]["gateway"] is False
    definition = forms.merged(kind, dict(SALES), value)
    assert forms.problems(kind, "sales-portal", definition, SALES) == []
    labels = [change.label for change in forms.changes(kind, SALES, definition)]
    assert any("AI の一式" in label for label in labels)

    # VNet がなければ、何が要るかを知らせる。
    without = forms.merged(kind, dict(SALES), {**value, "networks": SALES["networks"]})
    [problem] = forms.problems(kind, "sales-portal", without, SALES)
    assert problem["location"] == "/services/ai"
    assert "AI ワークロード用の VNet" in problem["message"]
