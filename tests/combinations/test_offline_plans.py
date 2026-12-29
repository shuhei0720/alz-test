"""選べる組み合わせを、Azure に接続せずに、全部 plan する。

基盤の設定で選べるもの（リージョンの組と数、プロファイル、部品の切り替え、アドレスの範囲の大きさ）
の組み合わせごとに、見本の設定を書き換え、設定の検査（`alzkit validate`）を通し、スタックごとに
`terraform test` で plan する。プロバイダーは偽物（`mock_provider`）にし、Azure と Entra から
読む値は、下の見本で答える。state は空なので、ゼロからデプロイするときの plan と同じ式を通る。

ここでは確かめられないもの（実物の plan と、実物の通しで確かめる。MAINTAINING.md）:

- ポリシーのスタック（alz プロバイダーが、Azure の組み込みの定義を読む）
- azapi がする本文の検査と、Azure が apply で断ること

実行: `uv run pytest tests/combinations`（1 つだけなら `-k` で選ぶ）
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

from alzkit import config, dns, services, terraform
from alzkit.paths import RepoPaths
from alzkit.validate import validate_config
from alzportal import demo_config
from alzportal.demo_config import LANDING_ZONES, SEED, SETTINGS
from alzportal.demo_teams import TEAMS

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO = RepoPaths(REPO_ROOT)
# Azure なしでは plan できないスタック（上の説明）。
ONLINE_ONLY = {"policy", "policy-canary"}
STACKS = [path.name for path in terraform.discover(REPO) if path.name not in ONLINE_ONLY]
# 見本の設定（alzportal.demo_config）のリージョンと、アドレスの範囲。主、副の順。
SAMPLE_REGIONS = list(SETTINGS["regions"])
SPACES = [region["address_space"] for region in SETTINGS["regions"].values()]
TEST_FILE = "offline.tftest.json"
OBJECT_ID = "00000000-0000-4000-8000-00000000000a"


@dataclass(frozen=True)
class Variant:
    """基盤の設定の、1 つの組み合わせ。"""

    name: str
    profile: str
    regions: dict[str, str]
    """リージョン => アドレスの範囲。最初が主リージョン。"""

    toggles: dict[str, Any] = field(default_factory=dict)
    """プロファイルから変える、部品の切り替え。"""

    selectable: bool = False
    """初期設定の画面でそのまま選べる組み合わせ。設定の検査が断ってはいけない。"""


def _flips(profile: str, profiles: dict[str, dict[str, Any]]) -> list[tuple[str, Any, str]]:
    """プロファイルの切り替え項目を、1 つだけ変えたもの。項目、値、名前に使う表記。"""
    schema = json.loads((REPO.schemas / config.TOGGLES_SCHEMA).read_text(encoding="utf-8"))
    found: list[tuple[str, Any, str]] = []
    for key, value in profiles[profile].items():
        if isinstance(value, bool):
            found.append((key, not value, str(not value).lower()))
        elif isinstance(value, list):
            # 一覧（Defender のプラン）は、空と、ほかのプロファイルの値にする。
            others = {"none": [], **{name: toggles[key] for name, toggles in profiles.items()}}
            found.extend((key, other, label) for label, other in others.items() if other != value)
        else:
            choices = schema["properties"][key]["enum"]
            found.extend((key, other, other) for other in choices if other != value)
    return found


def _regions(pair: tuple[str, str], count: int) -> dict[str, str]:
    """組の、先頭から `count` 個のリージョン => 見本のアドレスの範囲。"""
    return {name: SPACES[index] for index, name in enumerate(pair[:count])}


def variants() -> list[Variant]:
    pairs = list(config.VERIFIED_REGIONS.items())
    profiles = {
        path.stem: config.read_yaml(path)["toggles"]
        for path in sorted((REPO.config / "profiles").glob("*.yaml"))
    }
    # 選べるリージョンの組ごとに、プロファイルと、リージョンの数（1 つ、2 つ）。
    found = [
        Variant(
            f"{profile}/{'+'.join(pair[:count])}", profile, _regions(pair, count), selectable=True
        )
        for pair in pairs
        for profile in profiles
        for count in (1, 2)
    ]
    first = pairs[0]
    for profile in profiles:
        # 部品の切り替えを、1 つだけ変えたもの。
        found += [
            Variant(
                f"{profile}/{count}/{key}={label}", profile, _regions(first, count), {key: value}
            )
            for count in (1, 2)
            for key, value, label in _flips(profile, profiles)
        ]
        # アドレスの範囲の、いちばん小さいもの（/20）と、いちばん大きいもの（/8）。
        spaces = {
            "1/space=20": {first[0]: "10.10.0.0/20"},
            "1/space=8": {first[0]: "10.0.0.0/8"},
            "2/space=20": {first[0]: "10.10.0.0/20", first[1]: "10.10.16.0/20"},
        }
        found += [
            Variant(f"{profile}/{name}", profile, regions, selectable=True)
            for name, regions in spaces.items()
        ]
    return found


VARIANTS = variants()


def _write(path: Path, content: Any) -> None:
    path.write_text(yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8")


# 見本の払い出しに足す、基盤が作るサービス（AI、データ、Databricks の一式）を持つ払い出し。
# 見本の画面は free の構成で、共有の AI を置けないので、見本には入れず、ここで足す。
# ファイアウォールがある構成では共有、ない構成では専用で作る。
SERVICES_ZONE = "services"
AI_USE = {"monthly_limit_usd": 100, "callers": ["web"], "builders": ["web"]}


def _services(firewall: bool, region: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """払い出しの定義と、使うチーム（見本の先頭）の定義に足すもの。"""
    team = next(iter(TEAMS))
    ai = {
        "models": [{"name": "gpt-5.4-mini", "processing": "data-zone", "capacity": 50}],
        "tool_hosts": ["learn.microsoft.com"],
        **({"shared": True} if firewall else {"users": [_own_use(team)]}),
    }
    zone = {
        **copy.deepcopy(LANDING_ZONES["data-lab"]),
        "display_name": "社内の共有サービス",
        "subscription_id": "aaaaaaaa-0000-4000-8000-000000000099",
        "networks": {region: {"size": 21, "ai": True}},
        "services": {
            "ai": ai,
            "data": {"shared": True, "capacity": "F2", "hours": {"start": 9, "stop": 18}},
            "databricks": {
                "shared": True,
                "sql_size": "2X-Small",
                "hosts": ["pypi.org"],
                "client_ranges": ["20.18.0.0/24"],
            },
        },
    }
    return zone, {"data": True, "databricks": True, **({"ai": AI_USE} if firewall else {})}


def _own_use(team: str) -> dict[str, Any]:
    """専用の一式の使い方。アプリは、チームの名前を付けて書く。"""
    applications = {part: [f"{team}/{app}" for app in AI_USE[part]] for part in services.AI_PARTS}
    return {"team": team, "monthly_limit_usd": AI_USE["monthly_limit_usd"], **applications}


def write_config(folder: Path, variant: Variant) -> None:
    """見本の設定を、この組み合わせに書き換える。"""
    codes = dns.region_codes(folder)
    names = list(variant.regions)
    settings = copy.deepcopy(SETTINGS)
    settings["profile"] = variant.profile
    settings["regions"] = {
        name: {
            "role": "primary" if index == 0 else "secondary",
            "short_name": codes[name],
            "address_space": space,
        }
        for index, (name, space) in enumerate(variant.regions.items())
    }
    if variant.toggles:
        settings["toggles"] = variant.toggles
    # 見本の予約は、見本のアドレスの範囲の中にある。範囲を変えた組み合わせでは、外す。
    if list(variant.regions.values()) != SPACES[: len(names)]:
        del settings["reservations"]
    _write(folder / config.SETTINGS_FILE, settings)
    _write(
        folder / config.SEED_FILE,
        {**SEED, "region": names[0], "region_short_name": codes[names[0]]},
    )
    # 見本の払い出しの VNet を、主リージョンのものは主に、副のものは副（なければ主）に移す。
    moved = {SAMPLE_REGIONS[0]: names[0], SAMPLE_REGIONS[1]: names[-1]}
    for name, definition in LANDING_ZONES.items():
        zone = copy.deepcopy(definition)
        zone["networks"] = {moved[region]: item for region, item in zone["networks"].items()}
        _write(folder / "landing-zones" / f"{name}.yaml", zone)
    firewall = config.load(folder).toggles["firewall"]
    zone, use = _services(firewall, names[0])
    _write(folder / "landing-zones" / f"{SERVICES_ZONE}.yaml", zone)
    team = next(iter(TEAMS))
    _write(folder / "teams" / f"{team}.yaml", {**TEAMS[team], **use})


def _properties(**values: Any) -> dict[str, Any]:
    """リソースを読んだ答え（`output.properties`）。"""
    return {"output": {"properties": values}}


def _answers(stack: str, regions: list[str]) -> dict[str, dict[str, Any]]:
    """Azure と Entra から読む値の見本。プロバイダー => データソース => 値。

    答えを書いていないデータソースは、偽のプロバイダーが、空の値で答える。
    """
    identity = _properties(clientId=OBJECT_ID, principalId=OBJECT_ID)
    authorization = "/providers/Microsoft.Authorization"
    zones = {**LANDING_ZONES, SERVICES_ZONE: _services(False, regions[0])[0]}
    exemptions = [
        item
        for name, zone in zones.items()
        for item in services.with_exemptions(name, zone).get("exemptions", [])
    ]
    admins = sorted({upn for team in TEAMS.values() for upn in team["admins"]})
    # 可用性ゾーンは、主リージョンにあり、副リージョンにない。両方の式を通す。
    locations = [{"name": name} for name in regions]
    locations[0]["availabilityZoneMappings"] = [{"logicalZone": "1"}]
    by_stack: dict[str, dict[str, dict[str, Any]]] = {
        "bootstrap": {
            "azapi": {
                "data.azapi_resource.portal_identity": identity,
                "data.azapi_resource.seed_identity": identity,
            }
        },
        "connectivity": {
            "azapi": {
                "data.azapi_resource.vending_identity": identity,
                "data.azapi_resource_action.locations": {"output": {"value": locations}},
            }
        },
        "entra": {
            "azapi": {
                "data.azapi_resource.directory_identity": identity,
                "data.azapi_resource.portal_identity": identity,
            },
            "msgraph": {
                # チームの管理者は、全員がテナントにいる。
                "data.msgraph_resource.admins": {"output": {"names": admins}},
                "data.msgraph_resource.deleted_applications": {"output": {"items": []}},
            },
        },
        "landing-zones": {
            "azapi": {
                "data.azapi_resource.billing": {
                    "output": {"scope": "/providers/Microsoft.Billing/billingAccounts/0"}
                },
                "data.azapi_resource.purchasing_identity": identity,
                "data.azapi_resource.vending_identity": identity,
                # 枠は、足りている。
                "data.azapi_resource_action.ai_quota": {
                    "output": {
                        "quotas": [
                            {
                                "name": "OpenAI.DataZoneStandard.gpt-5.4-mini",
                                "limit": 100,
                                "used": 0,
                            }
                        ]
                    }
                },
                "data.azapi_resource_action.data_quota": {
                    "output": {"quotas": [{"name": "CapacityQuota", "limit": 16, "used": 0}]}
                },
                "data.azapi_resource_list.hub_peerings": {"output": {"peerings": []}},
                "data.azapi_resource.hub": _properties(
                    addressSpace={"addressPrefixes": ["10.10.0.0/20"]}
                ),
                # 見本の適用除外が書いているポリシー（MCSB と、イニシアティブの中）は、ある。
                "data.azapi_resource.benchmark": _properties(
                    policyDefinitions=[
                        {
                            "policyDefinitionId": f"{authorization}/policyDefinitions/{guid}",
                            "policyDefinitionReferenceId": guid,
                        }
                        for item in exemptions
                        for guid in item.get("mcsb", [])
                    ]
                ),
                "data.azapi_resource.exempted_assignment": _properties(
                    policyDefinitionId=f"{authorization}/policySetDefinitions/sample"
                ),
                "data.azapi_resource.exempted_initiative": _properties(
                    policyDefinitions=[
                        {"policyDefinitionReferenceId": name}
                        for item in exemptions
                        for name in item.get("policies", [])
                    ]
                ),
            },
            # 見本のチームと、アプリの登録は、ある。
            "msgraph": {
                "data.msgraph_resource.team": {"output": {"ids": [OBJECT_ID]}},
                "data.msgraph_resource.application": {"output": {"app_ids": [OBJECT_ID]}},
                "data.msgraph_resource.application_principal": {"output": {"ids": [OBJECT_ID]}},
            },
        },
        "purchases": {
            "azapi": {"data.azapi_resource_list.subscriptions": {"output": {"ids": [OBJECT_ID]}}}
        },
    }
    return by_stack.get(stack, {})


def mock_file(stack: str, regions: list[str]) -> dict[str, Any]:
    """スタックを、偽のプロバイダーで plan する、`terraform test` のファイル。"""
    answers = _answers(stack, regions)
    used = (REPO_ROOT / "stacks" / stack / "terraform.tf").read_text(encoding="utf-8")
    others = ("msgraph", "fabric", "databricks")
    providers = ["azapi", *(name for name in others if f'provider "{name}"' in used)]
    runs: dict[str, dict[str, Any]] = {"plan": {"command": "plan"}}
    if stack in ("landing-zones", "purchases"):
        # 払い出しごとに、1 回。
        runs = {
            name: {"command": "plan", "variables": {"name": name}}
            for name in [*LANDING_ZONES, SERVICES_ZONE]
        }
    if stack == "landing-zones":
        # PR の plan の ID は、Databricks の中を読めない。作る前の一式でも、plan できること。
        runs["unreadable"] = {
            "command": "plan",
            "variables": {"name": SERVICES_ZONE, "databricks_readable": False},
        }
    if stack == "portal":
        runs["plan"]["variables"] = {"release": "0" * 40}
    return {
        "mock_provider": {
            provider: {
                "override_data": [
                    {"target": target, "values": values}
                    for target, values in answers.get(provider, {}).items()
                ]
            }
            for provider in providers
        },
        "run": runs,
    }


@dataclass
class Outcome:
    refused: list[str] = field(default_factory=list)
    """設定の検査が断った理由。"""

    failed: dict[str, str] = field(default_factory=dict)
    """plan が失敗したスタック => Terraform の出力。"""


def _terraform(arguments: list[str], folder: Path) -> tuple[int, str]:
    finished = subprocess.run(
        ["terraform", *arguments, "-no-color"],
        cwd=folder,
        env=terraform.environment(),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    return finished.returncode, finished.stdout + finished.stderr


def _plan(tree: Path, variant: Variant) -> Outcome:
    write_config(tree / "config", variant)
    problems = validate_config(RepoPaths(REPO_ROOT, tree / "config"))
    refused = [f"{item.location}: {item.message}" for item in problems if item.level == "error"]
    if refused:
        return Outcome(refused=refused)
    outcome = Outcome()
    for stack in STACKS:
        folder = tree / "stacks" / stack
        content = mock_file(stack, list(variant.regions))
        (folder / TEST_FILE).write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        code, output = _terraform(["test"], folder)
        if code != 0:
            outcome.failed[stack] = output
    return outcome


@pytest.fixture(scope="session")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """元にする一式（スタック、部品、見本の設定）。プロバイダーの用意（init）は、ここで 1 回。"""
    if shutil.which("terraform") is None:
        if os.environ.get("CI"):
            pytest.fail("CI では terraform が必要です")
        pytest.skip("terraform が見つかりません")
    base = tmp_path_factory.mktemp("combinations") / "base"
    for name in ("stacks", "modules"):
        shutil.copytree(REPO_ROOT / name, base / name, ignore=shutil.ignore_patterns(".terraform"))
    demo_config.sample_repo(REPO, base)
    for stack in STACKS:
        code, output = _terraform(
            ["init", "-backend=false", "-input=false"], base / "stacks" / stack
        )
        assert code == 0, f"{stack} の init が失敗しました\n{output}"
    return base


@pytest.fixture(scope="session")
def outcomes(request: pytest.FixtureRequest, base: Path) -> dict[str, Outcome]:
    """選んだ組み合わせを、全部 plan した結果。同時に動かして、1 回だけ作る。"""
    chosen = [
        item.callspec.params["variant"]
        for item in request.session.items
        if "variant" in getattr(getattr(item, "callspec", None), "params", {})
    ]
    workers = min(os.cpu_count() or 2, len(chosen))

    def work(index: int) -> dict[str, Outcome]:
        tree = base.with_name(f"tree{index}")
        shutil.copytree(base, tree, symlinks=True)
        return {variant.name: _plan(tree, variant) for variant in chosen[index::workers]}

    with ThreadPoolExecutor(workers) as pool:
        found: dict[str, Outcome] = {}
        for part in pool.map(work, range(workers)):
            found |= part
    return found


@pytest.mark.parametrize("variant", VARIANTS, ids=[item.name for item in VARIANTS])
def test_plans_without_azure(variant: Variant, outcomes: dict[str, Outcome]) -> None:
    """選べる組み合わせは、どのスタックも plan できる。断る組み合わせは、設定の検査が理由を言う。"""
    outcome = outcomes[variant.name]
    if outcome.refused:
        reasons = "\n".join(outcome.refused)
        if variant.selectable:
            pytest.fail(
                f"画面で選べる組み合わせを、設定の検査が断りました\n{reasons}", pytrace=False
            )
        pytest.skip(f"設定の検査が断る（plan まで進めない組み合わせ）: {reasons}")
    if outcome.failed:
        report = "\n\n".join(f"== {stack}\n{output}" for stack, output in outcome.failed.items())
        pytest.fail(f"plan が失敗しました: {', '.join(outcome.failed)}\n{report}", pytrace=False)


# --- 新しく作るサブスクリプション ---------------------------------------------------

NEW_ZONE = "brand-new"
"""新しく作る払い出し（定義に subscription_id がない）の名前。見本の払い出しは、どれも既存。"""

BUDGET_WAIT = 'budget_wait  = "48h"'
"""予算を作れるようになるまで待つ時間（払い出しのスタック）。検査では、写しを 1 秒にする。"""

PAUSE = (
    'resource "terraform_data" "pause" {\n  provisioner "local-exec" { command = "sleep 2" }\n}\n'
)
"""2 秒待つだけのモジュール。時間がたった後の plan を作るために、適用する。"""


def _budgets(count: int, message: str) -> list[dict[str, str]]:
    condition = f"${{length(azapi_resource.budget) == {count}}}"
    return [{"condition": condition, "error_message": message}]


@pytest.mark.req("FR-VND-02", "FR-VND-03")
def test_new_subscription_gets_its_budget_once_azure_allows_it(base: Path) -> None:
    """新しく作るサブスクリプションは、最初の plan が通り、予算は、作れるようになってから作る。

    Azure は、新しいサブスクリプションに、最大 48 時間、予算を作らせない。最初の適用で作ると、
    払い出しが失敗する。そこで、作った時刻を控え、待つ時間がたった後の plan で作る。
    控えを忘れる（毎回、今の時刻になる）と、予算がいつまでも付かないので、時間を進めて確かめる。
    """
    variant = next(item for item in VARIANTS if item.selectable)
    tree = base.with_name("new-subscription")
    shutil.copytree(base, tree, symlinks=True)
    settings = tree / "config"
    write_config(settings, variant)
    # 新しく作れる基盤にして、見本の払い出しを 1 つ、新しく作るものに変えて足す。
    platform = config.read_yaml(settings / config.PLATFORM_FILE)
    _write(settings / config.PLATFORM_FILE, platform | {"new_subscriptions": True})
    zone = config.read_yaml(settings / "landing-zones" / "sales-portal.yaml")
    for key in (
        "subscription_id",
        "private_dns_zones",
    ):  # ゾーンの名前は、ほかの払い出しと重ねられない
        del zone[key]
    _write(settings / "landing-zones" / f"{NEW_ZONE}.yaml", zone)
    problems = validate_config(RepoPaths(REPO_ROOT, settings))
    assert not [item.message for item in problems if item.level == "error"]

    # 待つ時間を 1 秒にした写しで、最初の plan、控えの適用、2 秒後の plan を、続けて動かす。
    folder = tree / "stacks" / "landing-zones"
    source = folder / "main.tf"
    text = source.read_text(encoding="utf-8")
    assert BUDGET_WAIT in text
    source.write_text(text.replace(BUDGET_WAIT, BUDGET_WAIT.replace("48h", "1s")), encoding="utf-8")
    (folder / "pause").mkdir()
    (folder / "pause" / "main.tf").write_text(PAUSE, encoding="utf-8")

    new = {"command": "plan", "variables": {"name": NEW_ZONE}}
    existing = {"command": "plan", "variables": {"name": "recruit-site"}}
    content = mock_file("landing-zones", list(variant.regions))
    # 作ったサブスクリプションの ID は、見本で答える。
    content["mock_provider"]["azapi"]["override_resource"] = [
        {
            "target": "azapi_resource_action.subscription",
            "values": _properties(subscriptionId=OBJECT_ID),
        }
    ]
    content["run"] = {
        "first": {**new, "assert": _budgets(0, "作った直後は、予算を作らない")},
        "existing": {**existing, "assert": _budgets(1, "既存のものには、すぐ作る")},
        # 作った時刻の控えだけを適用する（偽のプロバイダーでは、ほかのリソースは適用できない）。
        "created": {
            **new,
            "command": "apply",
            "plan_options": {"target": ["terraform_data.created"]},
        },
        "pause": {"command": "apply", "module": {"source": "./pause"}},
        "later": {**new, "assert": _budgets(1, "待つ時間がたったら、作る")},
    }
    (folder / TEST_FILE).write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    # 足したモジュールを、Terraform に知らせる。
    code, output = _terraform(["init", "-backend=false", "-input=false"], folder)
    assert code == 0, output
    code, output = _terraform(["test"], folder)
    assert code == 0, output
