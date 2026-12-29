"""Terraform（modules/config）と Python（alzkit.config、alzkit.naming）が同じ値を出すことの確認。

設定の読み込みと命名規則は、両方に実装がある。片方だけ変えるとデプロイ内容と
テストの期待がずれるので、同じ入力から同じ結果になることを確認する。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from alzkit import config, dns, naming, roles, seed_resources
from alzkit.paths import RepoPaths

TERRAFORM = shutil.which("terraform")

PROFILES = ("free", "production")


def _run(arguments: list[str], work_dir: Path) -> str:
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "CHECKPOINT_DISABLE": "1"}
    result = subprocess.run(
        [TERRAFORM, *arguments], cwd=work_dir, env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, (
        f"terraform {arguments[0]} が失敗:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout


def _terraform_outputs(module_dir: Path, config_dir: Path, work_dir: Path) -> dict:
    source = Path(os.path.relpath(module_dir, work_dir)).as_posix()
    (work_dir / "main.tf").write_text(
        f'module "config" {{\n  source     = "{source}"\n'
        f'  config_dir = "{config_dir.as_posix()}"\n}}\n\n'
        'output "config" {\n  value = module.config\n}\n',
        encoding="utf-8",
    )
    _run(["init", "-backend=false", "-input=false"], work_dir)
    _run(["apply", "-auto-approve", "-input=false"], work_dir)
    return json.loads(_run(["output", "-json", "config"], work_dir))


@pytest.mark.req("NFR-TST-04")
@pytest.mark.parametrize("profile", PROFILES)
def test_terraform_and_python_resolve_the_same_values(
    profile: str, repo: RepoPaths, scratch_repo: RepoPaths, edit_platform, tmp_path: Path
) -> None:
    if TERRAFORM is None:
        if os.environ.get("CI"):
            pytest.fail("CI では terraform が必要です")
        pytest.skip("terraform が見つかりません")

    # アドレスの予約を入れるプールは、範囲から決まる。払い出し用、基盤用、どちらでもない残り。
    reservations = [
        {"name": "onprem-osaka", "prefix": "10.10.252.0/22", "description": "大阪の事業所"},
        {"name": "onprem-lab", "prefix": "10.10.8.0/24", "description": "検証室"},
        {"name": "onprem-dc", "prefix": "10.20.64.0/20", "description": "データセンター"},
    ]
    # プロファイルから変える項目は、そのプロファイルの値に重ねる。
    toggles = {
        "vm_backup": True,
        "firewall_sku": "Standard",
        "defender_plans": ["resource_manager"],
    }
    # 基盤管理者が足した、基盤全体の適用除外は、基盤の設計で決めたものの後ろに並ぶ。
    added = [
        {
            "name": "storage-shared-key",
            "category": "waiver",
            "reason": "共有キーで読むツールを、すべてのシステムで使っている。",
            "policies": ["8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54"],
            "management_groups": ["corp"],
        }
    ]
    edit_platform(
        lambda data: data.update(
            profile=profile, reservations=reservations, toggles=toggles, benchmark_exemptions=added
        )
    )

    # 取り消した払い出しは、どちらの実装でも、定義がないものとして扱う。
    (scratch_repo.config / "landing-zones" / "gone.yaml").write_text(
        "budget: 1\nremoved: true\n", encoding="utf-8"
    )
    # チームの定義は、どちらの実装でも、ファイル名をチームの名前にする。
    teams = scratch_repo.config / config.TEAMS_DIR
    teams.mkdir(exist_ok=True)
    (teams / "sales.yaml").write_text(
        "display_name: 営業\nadmins: [sato@contoso.example]\n", encoding="utf-8"
    )

    work_dir = tmp_path / "terraform"
    work_dir.mkdir()
    from_terraform = _terraform_outputs(
        repo.root / "modules" / "config", scratch_repo.config, work_dir
    )
    from_python = config.load(scratch_repo.config)

    assert from_terraform["toggles"] == dict(from_python.toggles)
    assert from_terraform["primary_region"] == from_python.primary_region.name
    assert from_terraform["regions"] == {
        name: {key: value for key, value in asdict(region).items() if key != "name"}
        for name, region in from_python.regions.items()
    }
    for key in ("root_id", "tenant_id", "subscriptions", "budgets", "contacts", "tags"):
        assert from_terraform[key] == getattr(from_python, key), key
    assert from_terraform["control_plane_budget"] == from_python.control_plane_budget
    assert from_terraform["firewall_rules"] == list(from_python.firewall_rules)
    assert from_terraform["dns_forwarding_rules"] == list(from_python.dns_forwarding_rules)
    assert from_terraform["ai_models"] == {
        "publishers": list(from_python.ai_models.publishers),
        "assets": list(from_python.ai_models.assets),
    }
    notifications = from_python.notifications
    assert from_terraform["notifications"] == {
        **asdict(notifications),
        "policies": list(notifications.policies),
        "schedule": notifications.schedule,
    }
    assert from_terraform["landing_zones"] == config.read_landing_zones(scratch_repo.config)
    assert "gone" not in from_terraform["landing_zones"]
    assert from_terraform["teams"] == config.read_teams(scratch_repo.config)
    assert set(from_terraform["teams"]) >= {"sales"}
    names = from_terraform["entra_names"]
    assert names["team_group_prefix"] + "x" == naming.team_group_name(from_python, "x")
    assert names["application_name_prefix"] + "x-y" == naming.application_unique_name(
        from_python, "x", "y"
    )

    # 命名規則も両方に実装がある。
    assert from_terraform["control_plane"] == asdict(naming.control_plane(from_python))
    assert from_terraform["portal"] == asdict(naming.portal(from_python))
    assert from_terraform["seed"] == config.load_seed(scratch_repo.config)
    assert from_terraform["oidc_subject_prefix"] == naming.oidc_subject_prefix(from_python)
    assert naming.oidc_main_only(from_python, "x") == (
        f"claims['sub'] eq '{from_terraform['oidc_subject_prefix']}x'"
        f" and {from_terraform['oidc_main_only']}"
    )
    assert naming.oidc_main_only(from_python, "x", naming.EVALUATION_WORKFLOW) == (
        f"claims['sub'] eq '{from_terraform['oidc_subject_prefix']}x'"
        f" and {from_terraform['oidc_evaluation_only']}"
    )
    assert from_terraform["state_container_prefix"] + "x" == naming.state_container("x")
    assert from_terraform["stacks"] == [
        {
            "name": stack.name,
            "identity": stack.identity,
            "layer": stack.layer,
            "resource_types": list(stack.resource_types),
            "resource_providers": list(stack.resource_providers),
        }
        for stack in config.load_stacks(scratch_repo.config)
    ]
    assert from_terraform["logging"] == asdict(config.load_logging(scratch_repo.config))
    assert from_terraform["agents"] == config.read_yaml(scratch_repo.config / config.AGENTS_FILE)
    assert from_terraform["arm_mcp"] == {
        "url": seed_resources.ARM_MCP_URL,
        "app_id": seed_resources.ARM_MCP_APP_ID,
        "audience": f"api://{seed_resources.ARM_MCP_APP_ID}",
        "connection": seed_resources.ARM_MCP_CONNECTION,
    }
    hierarchy = config.load_hierarchy(scratch_repo.config)
    assert from_terraform["hierarchies"] == naming.hierarchies(from_python, hierarchy)
    assert from_terraform["platform_resources"] == naming.platform_resources(from_python)
    assert from_terraform["excluded_policy_assignments"] == config.excluded_policy_assignments(
        from_python, scratch_repo.config
    )
    assert from_terraform["defender_plans"] == naming.DEFENDER_PLANS
    assert from_terraform["ai_network"] == {
        key: list(value) if isinstance(value, tuple) else value
        for key, value in naming.AI_NETWORK.items()
    }
    assert from_terraform["ai_gateway_exemption"] == {
        key: list(value) if isinstance(value, tuple) else value
        for key, value in naming.AI_GATEWAY_EXEMPTION.items()
    }
    assert from_terraform["benchmark_exemptions"] == config.benchmark_exemptions(
        from_python, scratch_repo.config
    )
    assert from_terraform["benchmark"] == {
        version: {"assignment": assignment, "initiative": initiative}
        for version, (assignment, initiative) in naming.BENCHMARK.items()
    }
    assert from_terraform["policy_role_ids"] == list(config.load_policy_roles(scratch_repo.config))
    assert from_terraform["custom_role_ids"] == naming.custom_role_ids(from_python)
    assert from_terraform["private_dns_zone_names"] == dns.shared_zone_names(
        scratch_repo.config, from_python.primary_region.name
    )


ROLE_ID = re.compile(
    r'^\s*(\w+)\s*=\s*"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"', re.MULTILINE
)


@pytest.mark.req("NFR-TST-04")
def test_built_in_role_ids_are_the_same_in_terraform_and_python(repo: RepoPaths) -> None:
    """組み込みロールの ID は、スタックの何か所かと Python（alzkit.roles）に書いてある。

    同じ名前のロールは、どこでも同じ ID であること（書き写しの誤りは、別のロールを割り当てる）。
    """
    known = {
        name.lower(): value
        for name, value in vars(roles).items()
        if name.isupper() and isinstance(value, str)
    }
    written: dict[str, str] = {}
    for directory in ("stacks", "modules"):
        for path in sorted((repo.root / directory).rglob("*.tf")):
            if ".terraform" in path.parts:
                continue
            for name, value in ROLE_ID.findall(path.read_text(encoding="utf-8")):
                if name in known:
                    written[f"{repo.relative(path)}: {name}"] = value

    assert len(written) > 20
    expected = {place: known[place.split(": ")[1]] for place in written}
    assert written == expected
