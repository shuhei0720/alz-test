from __future__ import annotations

import argparse
import functools
import json
import os
import re
import subprocess
import tomllib
from fnmatch import fnmatchcase
from pathlib import Path

import httpx
import pytest
import yaml

from alzkit import __main__ as cli
from alzkit import arm, ci, config, databricks, naming
from alzkit.__main__ import main
from alzkit.arm import ArmClient
from alzkit.cli import arguments
from alzkit.paths import RepoPaths

from .conftest import FakeCredential


@pytest.fixture
def platform(repo: RepoPaths) -> config.Platform:
    return config.load(repo.config)


@pytest.mark.req("NFR-SEC-01", "FR-IAM-01")
def test_sign_in_environment_uses_oidc_and_carries_no_secret(platform: config.Platform) -> None:
    environment = ci.environment(platform, "11111111-1111-1111-1111-111111111111")

    assert environment["ARM_USE_OIDC"] == "true"
    assert environment["ARM_USE_AZUREAD"] == "true"
    assert environment["ARM_CLIENT_ID"] == environment["AZURE_CLIENT_ID"]
    assert environment["ARM_TENANT_ID"] == platform.tenant_id
    assert environment["ARM_SUBSCRIPTION_ID"] == platform.control_plane_subscription_id
    # データの一式（Microsoft Fabric）を作るプロバイダーも、同じ ID で、同じように入る。
    assert environment["FABRIC_USE_OIDC"] == "true"
    assert environment["DATABRICKS_AUTH_TYPE"] == "github-oidc-azure"
    assert environment["FABRIC_CLIENT_ID"] == environment["AZURE_CLIENT_ID"]
    assert environment["FABRIC_TENANT_ID"] == platform.tenant_id
    assert not [key for key in environment if "SECRET" in key or "PASSWORD" in key]


def test_backend_config_points_at_the_stack_container(platform: config.Platform) -> None:
    text = ci.backend_config(platform, "policy")

    assert 'container_name = "tfstate-policy"' in text
    assert 'key = "terraform.tfstate"' in text
    assert 'storage_account_name = "stalztf' in text
    # アクセスキーや SAS は渡さない。
    assert "access_key" not in text and "sas_token" not in text


def test_client_id_is_looked_up_by_the_naming_convention(platform: config.Platform) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"properties": {"clientId": "client"}})

    class Credential:
        def get_token(self, *scopes: str):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    with ArmClient(Credential(), transport=httpx.MockTransport(handler)) as arm:
        assert ci.lookup_client_id(platform, arm, "governance") == "client"
    assert seen[0].endswith("/userAssignedIdentities/id-alz-cicd-governance")


def test_env_command_fails_clearly_before_seeding(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    (scratch_repo.config / "seed.yaml").unlink(missing_ok=True)

    assert main(["--root", str(scratch_repo.root), "ci", "env"]) == 1
    assert "種まき" in capsys.readouterr().err


def test_env_command_prints_key_value_lines(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    Path(scratch_repo.config / "seed.yaml").write_text(
        'plan_client_id: "11111111-1111-1111-1111-111111111111"\n', encoding="utf-8"
    )

    assert main(["--root", str(scratch_repo.root), "ci", "env"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "ARM_CLIENT_ID=11111111-1111-1111-1111-111111111111" in lines
    assert all("=" in line for line in lines)


@pytest.mark.req("FR-CICD-13")
def test_copied_repository_is_not_ready_until_it_is_set_up(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """ひな形から作った直後は、元のリポジトリの設定が入っている。Azure につながない。"""
    own = str(config.load(scratch_repo.config).github.repository_id)
    seed = scratch_repo.config / "seed.yaml"
    seed.write_text('plan_client_id: "11111111-1111-1111-1111-111111111111"\n', encoding="utf-8")

    def ready(repository_id: str, event: str = "push") -> tuple[int, str]:
        monkeypatch.setenv("GITHUB_REPOSITORY_ID", repository_id)
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        code = main(["--root", str(scratch_repo.root), "ci", "ready"])
        return code, capsys.readouterr().out.strip()

    assert ready(own) == (0, "ready=true")
    assert ready("1") == (0, "ready=false")
    # 人が始めた実行は、何も起きない理由を伝えて失敗する。
    assert ready("1", "workflow_dispatch") == (1, "")
    seed.unlink()
    assert ready(own) == (0, "ready=false")


@pytest.mark.req("FR-CICD-13")
def test_every_sign_in_to_azure_waits_for_the_setup(repo: RepoPaths) -> None:
    """自動で始まるワークフローの、最初に Azure へサインインするジョブは、初期設定を確かめる。

    後ろのジョブは、最初のジョブの出力（mode、ready）が空なら動かない。
    """
    for name in ("landing-zone", "vending", "agents", "updates"):
        jobs = _workflow(repo, f"{name}.yaml")["jobs"]
        signs_in = [
            job["steps"]
            for job in jobs.values()
            if any("alzkit ci env >>" in step.get("run", "") for step in job.get("steps", []))
            and "settings" not in _needs(job)
        ]
        assert signs_in, name
        for steps in signs_in:
            at = next(i for i, step in enumerate(steps) if step.get("id") == "ready")
            assert "alzkit ci ready" in steps[at]["run"]
            alzkit = [step for step in steps[at + 1 :] if "uv run alzkit" in step.get("run", "")]
            assert alzkit
            assert {step["if"] for step in alzkit} == {"steps.ready.outputs.ready == 'true'"}

    landing_zone = _workflow(repo, "landing-zone.yaml")["jobs"]
    assert "needs.settings.outputs.mode != ''" in landing_zone["bootstrap"]["if"]
    vending = _workflow(repo, "vending.yaml")["jobs"]
    for name in ("landing-zones", "purchases"):
        assert "needs.settings.outputs.mode != ''" in vending[name]["if"]
    portal = _workflow(repo, "portal.yaml")["jobs"]
    for name in ("bootstrap", "portal"):
        assert "needs.settings.outputs.ready == 'true'" in portal[name]["if"]
    assert (
        "needs.identity.outputs.ready" in _workflow(repo, "agents.yaml")["jobs"]["evaluate"]["if"]
    )


@pytest.mark.parametrize(("status", "expected"), [(200, True), (404, False)])
def test_state_exists_asks_the_blob_endpoint_with_an_entra_token(
    platform: config.Platform, status: int, expected: bool
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status)

    class Credential:
        def get_token(self, *scopes: str):
            assert scopes == ("https://storage.azure.com/.default",)
            return type("Token", (), {"token": "storage-token", "expires_on": 2**62})()

    transport = httpx.MockTransport(handler)
    assert ci.state_exists(platform, Credential(), "policy", transport=transport) is expected

    request = seen[0]
    assert request.method == "HEAD"
    assert request.url.host.endswith(".blob.core.windows.net")
    assert request.url.path == "/tfstate-policy/terraform.tfstate"
    assert request.headers["Authorization"] == "Bearer storage-token"


@pytest.mark.req("FR-VND-07")
def test_each_landing_zone_keeps_its_own_state(platform: config.Platform) -> None:
    """払い出しのスタックの state は、払い出しごとに別のファイルにする。"""
    settings = ci.backend_config(platform, "landing-zones", "sales-portal")
    assert 'container_name = "tfstate-landing-zones"' in settings
    assert 'key = "sales-portal.tfstate"' in settings

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"resources": [{}]})

    transport = httpx.MockTransport(handler)
    assert ci.state_exists(
        platform, FakeCredential(), "landing-zones", "sales-portal", transport=transport
    )
    assert ci.deployed(
        platform, FakeCredential(), "landing-zones", "sales-portal", transport=transport
    )
    assert {request.url.path for request in seen} == {"/tfstate-landing-zones/sales-portal.tfstate"}


def _blob_store(states: dict[str, dict] | None) -> httpx.MockTransport:
    """払い出しの state を置くコンテナー。None なら、コンテナーがまだない。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if states is None:
            return httpx.Response(404)
        if request.url.params.get("comp") == "list":
            assert request.url.path == "/tfstate-landing-zones"
            names = "".join(f"<Blob><Name>{name}.tfstate</Name></Blob>" for name in states)
            return httpx.Response(200, text=f"<EnumerationResults>{names}</EnumerationResults>")
        name = request.url.path.rsplit("/", 1)[-1].removesuffix(".tfstate")
        return httpx.Response(200, json=states[name])

    return httpx.MockTransport(handler)


@pytest.mark.req("FR-VND-07")
def test_pipeline_handles_defined_landing_zones_and_leftovers(platform: config.Platform) -> None:
    """定義があるものに、定義は消えたが作ったものが残っているものを足す。空の state は数えない。"""
    states = {
        "sales-portal": {"resources": [{}]},
        "removed": {"resources": [{}]},
        "cleaned-up": {"resources": []},
    }
    found = ci.landing_zones(
        platform, FakeCredential(), ["sales-portal", "new-one"], transport=_blob_store(states)
    )

    assert found == ["new-one", "removed", "sales-portal"]


@pytest.mark.req("FR-VND-09")
def test_purchases_run_only_for_landing_zones_that_buy_something() -> None:
    """購入のスタックは、定義に購入があるものだけ。定義を消したものは、扱わない（買ったものは残る）。"""
    definitions = {
        "shop": {"purchases": [{"name": "web-vm"}]},
        "blog": {},
        "lab": {"purchases": [{"name": "db"}]},
    }

    assert ci.with_purchases(definitions, ["shop", "blog", "removed", "lab"]) == ["lab", "shop"]
    assert ci.with_purchases(definitions, ["blog"]) == []


@pytest.mark.req("FR-VND-10")
def test_stacks_that_hold_purchases_are_never_destroyed(repo: RepoPaths) -> None:
    """予約は取り消せないので、購入のスタックは基盤の削除で削除しない（state も残す）。"""
    stacks = {stack.name: stack for stack in config.load_stacks(repo.config)}

    purchases = stacks["purchases"]
    assert not purchases.removable and not purchases.removable_on_request
    assert stacks[ci.LANDING_ZONES_STACK].removable
    jobs = _workflow(repo, "landing-zone.yaml")["jobs"]
    destroying = [
        job for job in _terraform_calls(jobs).values() if job["with"]["mode"] == "destroy"
    ]
    assert "purchases" not in {job["with"]["stack"] for job in destroying}


def _git(directory: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    return subprocess.run(
        ["git", *identity, *arguments], cwd=directory, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.req("FR-CICD-10")
def test_request_pipeline_finds_the_definitions_a_change_touched(tmp_path: Path) -> None:
    """足した、変えた、消した定義の名前だけを拾う。定義でないファイルは数えない。"""
    definitions = tmp_path / "config" / "landing-zones"
    definitions.mkdir(parents=True)
    for name in ("kept", "edited", "removed"):
        (definitions / f"{name}.yaml").write_text("budget: 1\n", encoding="utf-8")
    (tmp_path / "config" / "platform.yaml").write_text("a: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "--quiet", "-m", "base")
    base = _git(tmp_path, "rev-parse", "HEAD")

    (definitions / "edited.yaml").write_text("budget: 2\n", encoding="utf-8")
    (definitions / "added.yaml").write_text("budget: 1\n", encoding="utf-8")
    (definitions / "removed.yaml").unlink()
    (definitions / "README.md").write_text("notes\n", encoding="utf-8")
    (tmp_path / "config" / "platform.yaml").write_text("a: 2\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "--quiet", "-m", "change")

    assert ci.changed_landing_zones(tmp_path, base) == {"edited", "added", "removed"}
    assert ci.changed_landing_zones(tmp_path, "HEAD") == set()
    assert ci.changed_teams(tmp_path, base) == set()


@pytest.mark.req("FR-CICD-10", "FR-IAM-07")
def test_request_pipeline_runs_the_team_stack_only_for_team_changes() -> None:
    assert ci.runs_teams(set(), {"sales"}) is True
    assert ci.runs_teams({"shop"}, {"sales"}) is True
    assert ci.runs_teams({"shop"}, set()) is False
    # どの定義も変わっていない実行（ワークフローだけの変更）は、すべてを確かめる。
    assert ci.runs_teams(set(), set()) is True


@pytest.mark.req("FR-CICD-10")
def test_request_pipeline_leaves_other_landing_zones_alone() -> None:
    known = ["a", "b", "leftover"]

    assert ci.select_landing_zones(known, {"b"}) == ["b"]
    # 消した定義は、作ったものが残っているときだけ対象になる（known に入っている）。
    assert ci.select_landing_zones(known, {"leftover", "never-applied"}) == ["leftover"]
    assert ci.select_landing_zones(known, {"never-applied"}) == []
    # 定義が 1 つも変わっていない実行（ワークフローだけの変更）は、すべてを確かめる。
    assert ci.select_landing_zones(known, set()) == known


def test_pipeline_lists_landing_zones_before_the_container_exists(
    platform: config.Platform,
) -> None:
    assert ci.landing_zones(platform, FakeCredential(), ["a"], transport=_blob_store(None)) == ["a"]
    assert ci.landing_zones(platform, FakeCredential(), [], transport=_blob_store(None)) == []


def test_state_exists_does_not_hide_other_failures(platform: config.Platform) -> None:
    class Credential:
        def get_token(self, *scopes: str):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    transport = httpx.MockTransport(lambda request: httpx.Response(403))
    with pytest.raises(httpx.HTTPStatusError):
        ci.state_exists(platform, Credential(), "policy", transport=transport)


def test_state_is_read_again_after_the_connection_drops(
    platform: config.Platform, monkeypatch: pytest.MonkeyPatch
) -> None:
    """plan のジョブは、どれも最初に state の有無を読む。1 回の切断で落とさない。"""

    class Credential:
        def get_token(self, *scopes: str):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadError("connection reset by peer", request=request)
        return httpx.Response(200)

    sleeps: list[float] = []
    monkeypatch.setattr(ci, "send", functools.partial(arm.send, sleep=sleeps.append))
    transport = httpx.MockTransport(handler)

    assert ci.state_exists(platform, Credential(), "policy", transport=transport) is True
    assert len(calls) == 2
    assert sleeps == [2.0]


MAIN = "refs/heads/main"


def _never() -> bool:
    raise AssertionError("基盤がデプロイ済みかは、マージと定期実行のときだけ問い合わせる")


@pytest.mark.req("FR-CICD-02", "FR-CICD-03", "FR-CICD-05", "FR-CICD-06")
@pytest.mark.parametrize(
    ("event", "ref", "action", "confirm", "deployed", "expected"),
    [
        ("pull_request", "refs/pull/1/merge", "", "", None, "plan"),
        # マージでは、基盤がデプロイ済みのときだけ変える。足したスタックも、そのとき入る。
        ("push", MAIN, "", "", True, "apply"),
        ("push", MAIN, "", "", False, "plan"),
        # 毎日の定期実行も同じ。手で変えたものを、設定どおりに戻す。
        ("schedule", MAIN, "", "", True, "apply"),
        ("schedule", MAIN, "", "", False, "plan"),
        ("workflow_dispatch", MAIN, "plan", "", None, "plan"),
        ("workflow_dispatch", MAIN, "deploy", "", None, "apply"),
        ("workflow_dispatch", MAIN, "destroy", "alz", None, "destroy"),
        ("workflow_dispatch", "refs/heads/feature", "plan", "", None, "plan"),
    ],
)
def test_landing_zone_mode(
    platform: config.Platform,
    event: str,
    ref: str,
    action: str,
    confirm: str,
    deployed: bool | None,
    expected: str,
) -> None:
    mode = ci.landing_zone_mode(
        platform,
        event=event,
        ref=ref,
        action=action,
        confirm=confirm,
        deployed=_never if deployed is None else lambda: deployed,
    )

    assert mode == expected


@pytest.mark.req("FR-CICD-03", "FR-CICD-11")
@pytest.mark.parametrize(
    ("event", "ref", "mode", "expected"),
    [
        ("pull_request", "refs/pull/1/merge", "plan", "plan"),
        # 基盤をデプロイしていなくても（基盤が plan でも）、常設部分は適用する。
        ("push", MAIN, "plan", "apply"),
        ("push", MAIN, "apply", "apply"),
        ("schedule", MAIN, "plan", "apply"),
        ("workflow_dispatch", MAIN, "plan", "plan"),
        ("workflow_dispatch", MAIN, "apply", "apply"),
        ("workflow_dispatch", "refs/heads/feature", "plan", "plan"),
    ],
)
def test_control_plane_is_applied_whether_or_not_the_platform_is_deployed(
    event: str, ref: str, mode: str, expected: str
) -> None:
    assert ci.control_plane_mode(event=event, ref=ref, mode=mode) == expected


@pytest.mark.req("FR-CICD-02", "FR-CICD-03", "FR-CICD-10")
@pytest.mark.parametrize(
    ("event", "ref", "deployed", "expected"),
    [
        ("pull_request", "refs/pull/1/merge", None, "plan"),
        ("push", MAIN, True, "apply"),
        # 基盤をデプロイしていない間の申請は、適用しない。
        ("push", MAIN, False, "plan"),
        ("push", "refs/heads/feature", None, "plan"),
    ],
)
def test_requests_are_applied_only_while_the_platform_is_deployed(
    event: str, ref: str, deployed: bool | None, expected: str
) -> None:
    mode = ci.vending_mode(
        event=event, ref=ref, deployed=_never if deployed is None else lambda: deployed
    )

    assert mode == expected


@pytest.mark.req("FR-CICD-03")
def test_platform_is_seen_as_deployed_by_a_stack_that_the_platform_destroy_removes(
    repo: RepoPaths,
) -> None:
    """基盤を削除しても残すスタック（チーム）では、基盤があるかを判断できない。"""
    stacks = config.load_stacks(repo.config)
    marker = ci.platform_marker(stacks)

    assert marker == "policy"
    names = [stack.name for stack in stacks]
    between = stacks[names.index(marker) + 1 : names.index(ci.LANDING_ZONES_STACK)]
    assert [stack.name for stack in between] == ["entra"]
    assert not any(stack.removable for stack in between)


@pytest.mark.req("FR-CICD-02", "FR-CICD-06")
def test_platform_destroy_removes_the_marker_stack_before_the_shared_resources(
    repo: RepoPaths,
) -> None:
    """削除が途中で止まった基盤を、マージや毎日の実行が作り直さないこと。

    基盤がデプロイ済みかは、目印のスタック（policy）で見る。削除で、目印より先に消えるのが、払い出しと、
    ふだんは残すスタックだけなら、共有のリソース（ネットワーク、ログ基盤、管理グループ）を消し始めた
    ときには、もう目印がない。
    """
    stacks = config.load_stacks(repo.config)
    marker = ci.platform_marker(stacks)
    jobs = _workflow(repo, "landing-zone.yaml")["jobs"]
    calls = _terraform_calls(jobs)
    destroy = {name for name, job in calls.items() if job["with"]["mode"] == "destroy"}
    order = [calls[name]["with"]["stack"] for name in _chain(jobs, destroy)]

    on_request = {stack.name for stack in stacks if stack.removable_on_request}
    assert set(order[: order.index(marker)]) <= {ci.LANDING_ZONES_STACK} | on_request


def test_merges_and_daily_runs_see_the_platform_by_the_marker_stack(
    repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """基盤のパイプラインも、払い出しと同じスタック（platform_deployed）で、デプロイ済みかを決めること。"""
    asked: list[list[str]] = []

    def platform_deployed(platform: object, credential: object, stacks: list) -> bool:
        asked.append([stack.name for stack in stacks])
        return False

    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant_id: object())
    monkeypatch.setattr(ci, "platform_deployed", platform_deployed)
    arguments = ["--root", str(repo.root), "ci", "landing-zone-mode", "--ref", MAIN]

    assert main([*arguments, "--event", "schedule"]) == 0
    assert capsys.readouterr().out.splitlines() == ["mode=plan", "control_plane_mode=apply"]
    assert len(asked) == 1


@pytest.mark.req("FR-CICD-03")
@pytest.mark.parametrize(
    ("status", "state", "expected"),
    [
        (200, {"resources": [{"type": "azapi_resource"}]}, True),
        # 削除の後は、空の state が残る。
        (200, {"resources": []}, False),
        (404, None, False),
    ],
)
def test_deployed_means_the_state_holds_resources(
    platform: config.Platform, status: int, state: dict | None, expected: bool
) -> None:
    class Credential:
        def get_token(self, *scopes: str):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=state)

    transport = httpx.MockTransport(handler)
    assert ci.deployed(platform, Credential(), "management-groups", transport=transport) is expected
    assert (seen[0].method, seen[0].url.path) == (
        "GET",
        "/tfstate-management-groups/terraform.tfstate",
    )


@pytest.mark.req("FR-CICD-03")
def test_platform_is_deployed_when_the_marker_stack_holds_resources(
    platform: config.Platform, repo: RepoPaths
) -> None:
    """基盤がデプロイ済みかは、払い出しの直前のスタック（policy）の state で見る。"""

    class Credential:
        def get_token(self, *scopes: str):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"resources": []})

    stacks = config.load_stacks(repo.config)
    transport = httpx.MockTransport(handler)
    assert ci.platform_deployed(platform, Credential(), stacks, transport=transport) is False
    assert seen == ["/tfstate-policy/terraform.tfstate"]


@pytest.mark.req("FR-CICD-03", "FR-VND-07")
def test_landing_zones_are_planned_without_the_platform_but_not_applied(repo: RepoPaths) -> None:
    """基盤を削除しているあいだも、払い出しのスタックの plan は通ること。

    plan の前に基盤があるかを読み、なければ基盤を読む部分を飛ばす（TF_VAR_platform_deployed）。
    その plan を適用すると適用除外とルールを消すので、apply のジョブは、
    払い出しの削除のほかは止める。
    """
    jobs = _workflow(repo, "terraform.yaml")["jobs"]
    for job in ("plan", "apply"):
        steps = jobs[job]["steps"]
        names = [step.get("name") for step in steps]
        step = steps[names.index("Platform deployed")]
        assert names.index("Init") < names.index("Platform deployed") < names.index("Plan"), job
        assert step["if"] == "inputs.stack == 'landing-zones'", job
        assert "TF_VAR_platform_deployed=" in step["run"], job

    # 読むのは plan のジョブだけ。apply のジョブの ID は、ほかのスタックの state を読めない。
    plan = {step.get("name"): step for step in jobs["plan"]["steps"]}
    assert 'deployed="$(uv run alzkit ci platform-deployed)"' in plan["Platform deployed"]["run"]
    output = "${{ steps.platform.outputs.deployed }}"
    assert plan["Platform deployed"]["id"] == "platform"
    assert jobs["plan"]["outputs"]["platform_deployed"] == output
    apply = {step.get("name"): step for step in jobs["apply"]["steps"]}
    refusal = apply["Platform deployed"]
    assert "alzkit ci platform-deployed" not in refusal["run"]
    assert refusal["env"]["PLATFORM_DEPLOYED"] == "${{ needs.plan.outputs.platform_deployed }}"
    assert 'if [ "$PLATFORM_DEPLOYED" = false ] && [ "$MODE" != destroy ]; then' in refusal["run"]
    assert "exit 1" in refusal["run"]

    variables = repo.root / "stacks" / "landing-zones" / "variables.tf"
    assert 'variable "platform_deployed"' in variables.read_text(encoding="utf-8")


@pytest.mark.req("FR-CICD-06", "FR-IAM-05")
@pytest.mark.parametrize(
    ("ref", "action", "confirm"),
    [
        # 削除は、確認の入力が最上位の管理グループ ID と合っているときだけ。
        (MAIN, "destroy", ""),
        (MAIN, "destroy", "yes"),
        (MAIN, "destroy", "alz-canary"),
        # デプロイと削除は main からだけ。
        ("refs/heads/feature", "deploy", ""),
        ("refs/heads/feature", "destroy", "alz"),
    ],
)
def test_landing_zone_mode_refuses_unsafe_requests(
    platform: config.Platform, ref: str, action: str, confirm: str
) -> None:
    with pytest.raises(ci.Refused):
        ci.landing_zone_mode(
            platform,
            event="workflow_dispatch",
            ref=ref,
            action=action,
            confirm=confirm,
            deployed=_never,
        )


def test_landing_zone_mode_command_reports_a_refusal(
    repo: RepoPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--root", str(repo.root), "ci", "landing-zone-mode", "--ref", MAIN]

    assert main([*arguments, "--event", "pull_request"]) == 0
    assert capsys.readouterr().out.splitlines() == ["mode=plan", "control_plane_mode=plan"]

    assert main([*arguments, "--event", "workflow_dispatch", "--action", "destroy"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "::error::" in captured.err


def _workflow(repo: RepoPaths, name: str) -> dict:
    return yaml.safe_load((repo.root / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def _chain(jobs: dict, names: set[str]) -> list[str]:
    """`needs` をたどって、ジョブを実行される順に並べる。枝分かれしていれば失敗する。"""
    order: list[str] = []
    remaining = set(names)
    while remaining:
        ready = [
            name for name in sorted(remaining) if not (set(_needs(jobs[name])) & names) - set(order)
        ]
        assert len(ready) == 1, f"順序が 1 通りに決まりません: {ready}"
        order.append(ready[0])
        remaining.remove(ready[0])
    return order


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def _terraform_calls(jobs: dict) -> dict[str, dict]:
    return {
        name: job
        for name, job in jobs.items()
        if str(job.get("uses", "")).endswith("/terraform.yaml")
    }


@pytest.mark.req("FR-CICD-06", "FR-CICD-11", "FR-GOV-03", "FR-IAM-03")
def test_landing_zone_workflow_follows_the_stack_list(repo: RepoPaths) -> None:
    """基盤のワークフローが、config/stacks.yaml の順にデプロイし、逆順に削除すること。

    デプロイは、常設部分、検証用の階層、本番、払い出しの順に 1 本でつながる。
    前が失敗すると、後ろは動かない。
    スタックごとの ID も、一覧と同じであること。ポータルのスタックは、ポータルのパイプラインが扱う。
    """
    stacks = [stack for stack in config.load_stacks(repo.config) if stack.layer != "portal"]
    jobs = _workflow(repo, "landing-zone.yaml")["jobs"]
    calls = _terraform_calls(jobs)
    deploy = {name for name, job in calls.items() if job["with"]["mode"] != "destroy"}
    destroy = set(calls) - deploy

    def described(order: list[str]) -> list[tuple[str, str]]:
        return [(calls[name]["with"]["stack"], calls[name]["with"]["identity"]) for name in order]

    expected = [(stack.name, stack.identity) for stack in stacks]
    removable = [stack for stack in stacks if stack.removable or stack.removable_on_request]
    assert described(_chain(jobs, deploy)) == expected
    assert described(_chain(jobs, destroy)) == [
        (stack.name, stack.identity) for stack in reversed(removable)
    ]

    for name in deploy:
        assert "!= 'destroy'" in jobs[name]["if"], name
        # 前のジョブが失敗しても進む条件（always など）を、デプロイの並びに書かない。
        assert "always()" not in jobs[name]["if"] and "failure()" not in jobs[name]["if"], name
    on_request = {stack.name for stack in stacks if stack.removable_on_request}
    for name in destroy:
        assert "== 'destroy'" in jobs[name]["if"], name
        # ふだんは残すスタックは、「残すものも消す」を選んだときだけ消す。
        assert ("&& inputs.everything" in jobs[name]["if"]) == (
            calls[name]["with"]["stack"] in on_request
        ), name
    # 削除の最後に、残っているものがないことを確かめる。
    last = _chain(jobs, destroy)[-1]
    assert last in _needs(jobs["verify-destroyed"])


@pytest.mark.req("FR-CICD-06", "FR-CICD-09", "FR-CICD-11")
def test_control_plane_is_applied_first_and_never_destroyed(repo: RepoPaths) -> None:
    """常設部分のスタックは、基盤とは別の動作（いつも適用）で先頭に置き、削除のジョブを持たないこと。"""
    control = {
        stack.name for stack in config.load_stacks(repo.config) if stack.layer == "control-plane"
    }
    calls = _terraform_calls(_workflow(repo, "landing-zone.yaml")["jobs"])
    modes = {
        job["with"]["stack"]: str(job["with"]["mode"])
        for job in calls.values()
        if job["with"]["stack"] in control
    }

    assert set(modes) == control
    assert all("control_plane_mode" in mode for mode in modes.values())


def _starts(workflow: dict, event: str, path: str) -> bool:
    """パスのフィルターが、そのファイルの変更でワークフローを起動するか。後ろの行が優先される。"""
    started = False
    # YAML は、キーの on を真偽値の True として読む。
    for pattern in workflow[True][event]["paths"]:
        if fnmatchcase(path, pattern.removeprefix("!")):
            started = not pattern.startswith("!")
    return started


@pytest.mark.req("FR-CICD-10")
@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_requests_and_platform_changes_start_different_pipelines(
    repo: RepoPaths, event: str
) -> None:
    """払い出しの定義の変更は払い出しのパイプラインだけを、ほかの変更は基盤のパイプラインだけを起動すること。"""
    platform_pipeline = _workflow(repo, "landing-zone.yaml")
    requests = _workflow(repo, "vending.yaml")

    definition = "config/landing-zones/sales-portal.yaml"
    assert _starts(requests, event, definition)
    assert not _starts(platform_pipeline, event, definition)

    for path in (
        "config/platform.yaml",
        "stacks/bootstrap/roles.tf",
        "stacks/policy/main.tf",
        "stacks/landing-zones/main.tf",
        "modules/config/main.tf",
        "lib/alz_library_metadata.json",
        "src/alzkit/ci.py",
        ".github/workflows/terraform.yaml",
    ):
        assert _starts(platform_pipeline, event, path), path
        assert not _starts(requests, event, path), path


@pytest.mark.req("FR-CICD-12")
@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_portal_changes_do_not_start_the_other_pipelines(repo: RepoPaths, event: str) -> None:
    """ポータルの画面と API の変更は、ポータルのパイプラインだけを起動すること。"""
    portal = _workflow(repo, "portal.yaml")
    others = [_workflow(repo, name) for name in ("landing-zone.yaml", "vending.yaml")]

    for path in ("portal/src/app.tsx", "src/alzportal/app.py", "tests/e2e/test_admin.py"):
        assert _starts(portal, event, path), path
        assert not any(_starts(other, event, path) for other in others), path

    # ポータルのスタックと、その実環境テストも、ポータルのパイプラインだけ。
    for path in ("stacks/portal/main.tf", "stacks/portal/start.py", "tests/spec/test_portal.py"):
        assert _starts(portal, event, path), path
        assert not any(_starts(other, event, path) for other in others), path

    # ポータルは alzkit を使い、文書と設定を入れて配る。それらが変わったら、画面のテストをやり直す。
    for path in ("src/alzkit/arm.py", "docs/guide/GUIDE-001-portal.md", "config/platform.yaml"):
        assert _starts(portal, event, path), path


@pytest.mark.req("FR-CICD-12", "FR-IAM-03")
def test_portal_workflow_deploys_what_the_screen_tests_checked(repo: RepoPaths) -> None:
    """ポータルのスタックを、画面のテストに通った配布物で、ポータル用の ID でデプロイすること。

    PR では plan だけ。main では、ID と権限（bootstrap）、ポータル、デプロイ後の画面のテストの順。
    """
    stacks = {stack.name: stack for stack in config.load_stacks(repo.config)}
    portal = [stack for stack in stacks.values() if stack.layer == "portal"]
    jobs = _workflow(repo, "portal.yaml")["jobs"]
    calls = _terraform_calls(jobs)

    assert [(job["with"]["stack"], job["with"]["identity"]) for job in calls.values()] == [
        ("bootstrap", stacks["bootstrap"].identity),
        *((stack.name, stack.identity) for stack in portal),
    ]
    # PR は、Azure を変更しない。
    assert "!= 'pull_request'" in jobs["bootstrap"]["if"]
    assert "refs/heads/main" in jobs["bootstrap"]["if"]
    deploy = jobs["portal"]
    assert (
        deploy["with"]["mode"] == "${{ needs.bootstrap.result == 'success' && 'apply' || 'plan' }}"
    )
    # 配布物は、同じ実行の画面のテストが作ったもの。名前は、コミット ID。
    # エージェントが変わったときは、評価に落ちたら配らない（変わっていなければ、評価は飛ばす）。
    assert set(_needs(deploy)) == {"screens", "settings", "bootstrap", "agents"}
    assert "needs.screens.result == 'success'" in deploy["if"]
    assert "needs.agents.result == 'success' || needs.agents.result == 'skipped'" in deploy["if"]
    assert "sha" in deploy["with"]["release"]
    steps = [step.get("name") for step in jobs["screens"]["steps"]]
    assert steps.index("Screen tests") < steps.index("Build the release")
    # デプロイしたポータルを、読み取り専用の ID で確かめる。main でデプロイしたときは、いつも。
    # 既定の条件は、飛ばした評価（agents）につられて飛ぶので、条件を明示する。
    assert set(_needs(jobs["deployed"])) == {"bootstrap", "portal"}
    assert jobs["deployed"]["environment"] == "plan"
    assert jobs["deployed"]["if"] == (
        "!cancelled() && needs.bootstrap.result == 'success' && needs.portal.result == 'success'"
    )


@pytest.mark.req("FR-PRT-35", "FR-SET-01")
def test_introduction_is_published_only_from_the_template(repo: RepoPaths) -> None:
    """紹介ページは、画面のテストに通ったものを、ひな形のリポジトリの main からだけ置くこと。

    ひな形から作ったリポジトリでは動かない。Azure の用意がなくても、置ける。
    """
    jobs = _workflow(repo, "portal.yaml")["jobs"]
    publish = jobs["site"]

    assert _needs(publish) == ["screens"]
    for condition in ("!= 'pull_request'", "== 'refs/heads/main'", "repository.is_template"):
        assert condition in publish["if"]
    assert publish["permissions"] == {"pages": "write", "id-token": "write"}
    assert publish["environment"]["name"] == "github-pages"
    names = [step.get("name") for step in jobs["screens"]["steps"]]
    keep = names.index("Keep the introduction for the publish job")
    assert names.index("Screen tests") < keep
    assert jobs["screens"]["steps"][keep]["with"]["path"] == "portal/dist"


@pytest.mark.req("FR-SET-03", "NFR-SEC-01")
def test_setup_runs_only_when_a_person_starts_it(repo: RepoPaths) -> None:
    """初期設定は、人が始めたときだけ動く。同時には 1 つだけで、途中のものを、勝手に止めない。"""
    workflow = _workflow(repo, "setup.yaml")

    assert set(workflow[True]) == {"workflow_dispatch"}
    assert workflow["concurrency"] == {"group": "setup", "cancel-in-progress": False}
    (job,) = workflow["jobs"].values()
    assert job["permissions"] == {"contents": "write"}
    # Azure へは、人がコードでサインインする。パイプラインの ID は使わない。
    assert "environment" not in job


@pytest.mark.req("FR-CICD-10", "FR-CICD-11")
def test_applies_to_one_state_wait_for_each_other(repo: RepoPaths) -> None:
    """同じ state の apply は、同時に 1 つだけ。続けて承認しても、待っているものを取り消さない。

    GitHub の既定では、待てるのは 1 つだけで、次が来ると、待っていたものが取り消される。
    取り消された申請は、適用が済んでいないように見える。
    """
    concurrency = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["concurrency"]

    assert concurrency["group"].startswith("state-${{ inputs.stack }}")
    assert concurrency["cancel-in-progress"] is False
    assert concurrency["queue"] == "max"


@pytest.mark.req("FR-CICD-10", "FR-CICD-11")
def test_requested_stacks_are_always_handled_at_the_newest_commit(repo: RepoPaths) -> None:
    """申請で変わるスタックは、PR のほかでは、ブランチの最新の内容で実行すること。

    基盤のパイプラインが動いている間にマージされた申請を、起動したときの古い定義で巻き戻さない。
    申請で変わるスタックは、払い出しのパイプラインが適用するもの（チーム、払い出し、予約の購入）。
    """
    workflow = _workflow(repo, "terraform.yaml")
    vending = _terraform_calls(_workflow(repo, "vending.yaml")["jobs"])
    requested = sorted(job["with"]["stack"] for job in vending.values())

    assert workflow["env"]["CHECKOUT_REF"] == (
        f"${{{{ contains(fromJSON('{json.dumps(requested)}'), inputs.stack)"
        " && github.event_name != 'pull_request' && github.ref || '' }}"
    )
    for name, job in workflow["jobs"].items():
        checkouts = [step for step in job["steps"] if "actions/checkout@" in step.get("uses", "")]
        assert [step["with"]["ref"] for step in checkouts] == ["${{ env.CHECKOUT_REF }}"], name


@pytest.mark.req("NFR-OPS-08")
def test_difference_of_one_landing_zone_is_not_hidden_by_another(repo: RepoPaths) -> None:
    """払い出しごとに呼ぶと、呼んだ側に見える出力は、値を入れた最後の 1 つだけ（GitHub の決まり）。

    差分がないときに false を入れると、差分のあった払い出しを、後から終わった払い出しが隠す。
    """
    outputs = _workflow(repo, "terraform.yaml")[True]["workflow_call"]["outputs"]

    assert outputs["changed"]["value"] == (
        "${{ jobs.plan.outputs.changes == 'true' && jobs.plan.outputs.deployed == 'true'"
        " && 'true' || '' }}"
    )


@pytest.mark.req("FR-CICD-12")
def test_release_is_put_in_storage_before_apply(repo: RepoPaths) -> None:
    """配布物をストレージに置くのは、plan の検査の後、apply の前。ポータルのスタックだけ。"""
    steps = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["steps"]
    names = [step.get("name") for step in steps]

    assert (
        names.index("Plan checks")
        < names.index("Download the release")
        < names.index("Put the release in storage")
        < names.index("Apply")
    )
    for name in ("Download the release", "Put the release in storage"):
        assert steps[names.index(name)]["if"] == "inputs.release != ''"


@pytest.mark.req("FR-VND-16")
def test_a_repeated_apply_goes_through_the_plan_checks_again(repo: RepoPaths) -> None:
    """続きからやり直すときも、作り直した plan を、削除の検査に通してから適用する。"""
    steps = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["steps"]
    run = {step.get("name"): step.get("run", "") for step in steps}

    assert "ci reapply --always -- terraform plan" in run["Plan"]
    apply = run["Apply"]
    assert 'ci reapply "${always[@]}" --again "bash -c again" -- ' in apply
    again = apply[: apply.index("export -f again")]
    assert again.index("terraform plan ") < again.index("pytest tests/plan")
    assert again.index("pytest tests/plan") < again.index("terraform apply ")
    # 削除のときは、作り直す plan も削除のもので、検査も削除のもの。
    assert "args+=(-destroy); checks+=(--destroy)" in again


@pytest.mark.req("FR-CICD-14")
def test_purchases_are_never_repeated_automatically(repo: RepoPaths) -> None:
    """予約の購入は、二重に買わないよう、人が確かめてからやり直す。"""
    steps = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["steps"]
    (apply,) = [step["run"] for step in steps if step.get("name") == "Apply"]

    assert 'always=(--always)\nif [ "$STACK" = purchases ]; then always=(); fi\n' in apply


@pytest.mark.req("FR-CICD-14")
def test_failed_pipelines_on_main_are_run_again(repo: RepoPaths) -> None:
    """Azure を変えるパイプラインが、全部、対象になっていること。PR の失敗は、やり直さない。"""
    workflow = _workflow(repo, "retry.yaml")
    applying = [
        _workflow(repo, path.name)["name"]
        for path in sorted((repo.root / ".github" / "workflows").glob("*.yaml"))
        if path.name != "terraform.yaml" and _terraform_calls(_workflow(repo, path.name)["jobs"])
    ]

    assert sorted(workflow[True]["workflow_run"]["workflows"]) == sorted(applying)
    job = workflow["jobs"]["retry"]
    assert "workflow_run.event != 'pull_request'" in job["if"]
    assert "workflow_run.run_attempt < 3" in job["if"]
    assert job["permissions"] == {"actions": "write"}
    assert not any("uses" in step for step in job["steps"])


@pytest.mark.req("FR-CICD-14")
@pytest.mark.parametrize(
    ("workflow", "failed_step", "status", "newest", "rerun"),
    [
        ("Landing zone", "Live spec", "completed 1", "7", True),
        # 適用の失敗は、適用のジョブの中で、もうやり直してある。予約の購入も、ここで止まる。
        ("Landing zone", "Apply", "completed 1", "7", False),
        # 断られた後に続けて頼むと、待たされる時間が延びる。作った後に待つ段は、動かし直す。
        ("Vending", "Create the subscription first", "completed 1", "7", False),
        ("Vending", "Wait for the new subscription", "completed 1", "7", True),
        # 待つ間に、人がやり直した。
        ("Landing zone", "Live spec", "in_progress 2", "7", False),
        # 後の実行がある。払い出しだけは、いつも最新の内容で適用するので、動かし直す。
        ("Landing zone", "Live spec", "completed 1", "8", False),
        ("Vending", "Live spec", "completed 1", "8", True),
    ],
)
def test_only_the_right_runs_are_run_again(
    repo: RepoPaths,
    tmp_path: Path,
    workflow: str,
    failed_step: str,
    status: str,
    newest: str,
    rerun: bool,
) -> None:
    (step,) = _workflow(repo, "retry.yaml")["jobs"]["retry"]["steps"]
    jobs = {"jobs": [{"steps": [{"name": failed_step, "conclusion": "failure"}]}, {}]}
    state = dict(zip(("status", "run_attempt"), status.split(), strict=True))
    runs = {"workflow_runs": [{"id": 9, "event": "pull_request"}, {"id": newest, "event": "push"}]}
    for name, answer in (("jobs", jobs), ("run", state), ("runs", runs)):
        (tmp_path / f"{name}.json").write_text(json.dumps(answer), encoding="utf-8")
    fake = tmp_path / "gh"
    fake.write_text(
        f"""#!/bin/bash
for argument in "$@"; do last=$argument; done
case "$*" in
  *POST*) echo "$last" > '{tmp_path}/posted' ;;
  */jobs*) jq -r "$last" '{tmp_path}/jobs.json' ;;
  */workflows/5/runs*) jq -r "$last" '{tmp_path}/runs.json' ;;
  *) jq -r "$last" '{tmp_path}/run.json' ;;
esac
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    (tmp_path / "sleep").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "sleep").chmod(0o755)

    subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step["run"]],
        check=True,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUNS": "repos/o/r/actions/runs",
            "RUN_ID": "7",
            "ATTEMPT": "1",
            "WORKFLOW": workflow,
            "WORKFLOW_ID": "5",
        },
    )

    posted = tmp_path / "posted"
    assert posted.exists() is rerun
    if rerun:
        assert posted.read_text().strip() == "repos/o/r/actions/runs/7/rerun-failed-jobs"


@pytest.mark.req("NFR-OPS-01")
def test_users_of_a_part_detach_it_before_the_connectivity_apply(repo: RepoPaths) -> None:
    """接続のスタックの apply の前に、使っている側が手放すこと（ADR-0047）。

    ポリシーの効果を止めてから払い出しが手放し、apply の直前にハブの VNet を外す。
    手放すジョブは、そのリソースを作ったスタックと同じ ID で動く。失敗したら apply しない。
    """
    stacks = {stack.name: stack.identity for stack in config.load_stacks(repo.config)}
    jobs = _workflow(repo, "terraform.yaml")["jobs"]

    assert jobs["detach-policy"]["environment"] == stacks["policy"]
    assert jobs["detach-landing-zones"]["environment"] == stacks["landing-zones"]
    assert _needs(jobs["detach-landing-zones"]) == ["plan", "detach-policy"]
    assert _needs(jobs["apply"]) == ["plan", "detach-policy", "detach-landing-zones"]
    # 実環境テストも、手放すのに失敗したら動かさない（apply を飛ばしたので、設定どおりではない）。
    for name in ("detach-landing-zones", "apply", "spec"):
        assert jobs[name]["if"].startswith("!cancelled() && !failure() &&"), name
    commands = {
        name: [step.get("run", "") for step in jobs[name]["steps"]]
        for name in ("plan", "detach-policy", "detach-landing-zones")
    }
    assert "uv run alzkit detach policy --dry-run --github-output" in commands["plan"]
    assert "uv run alzkit detach landing-zones --dry-run --github-output" in commands["plan"]
    assert "uv run alzkit detach policy" in commands["detach-policy"]
    assert "uv run alzkit detach landing-zones" in commands["detach-landing-zones"]

    steps = jobs["apply"]["steps"]
    names = [step.get("name") for step in steps]
    assert names.index("Plan checks") < names.index("Detach hub networks") < names.index("Apply")
    hub = steps[names.index("Detach hub networks")]
    assert hub["if"] == "inputs.stack == 'connectivity'"
    assert "uv run alzkit detach connectivity" in hub["run"]

    # ポリシーは、外す割り当てが作り直さないよう、management のスタックの前にも止める。
    # 払い出しが手放すのは、接続のスタックの前だけ。
    plan = {step.get("id"): step for step in jobs["plan"]["steps"]}
    assert plan["detach-policy"]["if"].startswith(
        "(inputs.stack == 'management' || inputs.stack == 'connectivity')"
    )
    assert plan["detach-landing-zones"]["if"].startswith("inputs.stack == 'connectivity'")


@pytest.mark.req("FR-MGT-03")
def test_amba_leftovers_are_cleaned_by_the_management_apply_job(repo: RepoPaths) -> None:
    """AMBA を無効にしたとき、残ったルールを、management の apply のジョブが毎回探して消すこと。

    plan のジョブが見つけたら、Terraform の差分がなくても、apply のジョブを動かす（ADR-0044）。
    基盤の削除では、すべて消す。
    """
    jobs = _workflow(repo, "terraform.yaml")["jobs"]
    plan = {step.get("id"): step for step in jobs["plan"]["steps"]}
    found = plan["amba-cleanup"]
    assert found["if"] == "inputs.stack == 'management' && inputs.mode != 'destroy'"
    assert found["run"] == "uv run alzkit amba cleanup --dry-run --github-output"
    assert jobs["plan"]["outputs"]["amba_cleanup"] == "${{ steps.amba-cleanup.outputs.needed }}"
    assert "needs.plan.outputs.amba_cleanup == 'true'" in jobs["apply"]["if"]

    steps = jobs["apply"]["steps"]
    names = [step.get("name") for step in steps]
    cleanup = steps[names.index("Clean up AMBA alert rules")]
    assert cleanup["if"] == "inputs.stack == 'management'"
    assert "args+=(--destroy)" in cleanup["run"]
    assert 'uv run alzkit amba cleanup "${args[@]}"' in cleanup["run"]
    assert names.index("Plan checks") < names.index("Clean up AMBA alert rules")


@pytest.mark.req("FR-CICD-09")
def test_destroy_jobs_clean_up_what_terraform_leaves_behind(repo: RepoPaths) -> None:
    """基盤の削除で、Terraform では消えないものを、スタックの ID で消すこと。

    ログの書き出し先は、保持の設定を先に外す。ロックしてあれば、書き出し先を残したまま進む。
    途中で止まった削除をやり直したとき、差分がなくても、残りがあれば apply のジョブを動かす。
    """
    jobs = _workflow(repo, "terraform.yaml")["jobs"]
    plan = {step.get("id"): step for step in jobs["plan"]["steps"]}
    assert plan["leftovers"]["if"] == "inputs.mode == 'destroy'"
    assert "--destroy --dry-run --github-output" in plan["leftovers"]["run"]
    assert jobs["plan"]["outputs"]["leftovers"] == "${{ steps.leftovers.outputs.needed }}"
    assert "needs.plan.outputs.leftovers == 'true'" in jobs["apply"]["if"]

    names = [step.get("name") for step in jobs["apply"]["steps"]]
    steps = dict(zip(names, jobs["apply"]["steps"], strict=True))
    assert (
        names.index("Release the log archive")
        < names.index("Apply")
        < names.index("Clean up what the destroy leaves behind")
    )
    release = steps["Release the log archive"]
    assert release["if"] == "inputs.stack == 'log-archive' && inputs.mode == 'destroy'"
    assert steps["Apply"]["if"] == f"steps.{release['id']}.outputs.locked != 'true'"
    # 払い出しは、取り消しでも片付ける。使っているものに触るのは、削除（--destroy）のときだけ。
    cleanup = steps["Clean up what the destroy leaves behind"]
    assert cleanup["if"] == "inputs.mode == 'destroy' || inputs.stack == 'landing-zones'"
    assert 'if [ "$MODE" = destroy ]; then args+=(--destroy); fi' in cleanup["run"]


def test_client_id_is_empty_until_bootstrap_creates_the_identity(
    platform: config.Platform,
) -> None:
    """スタックを足す PR では、そのスタックの ID がまだない。plan は進め、apply は止めること。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "ResourceNotFound"}})

    with ArmClient(FakeCredential(), transport=httpx.MockTransport(handler)) as arm:
        assert ci.lookup_client_id(platform, arm, "portal") == ""


def test_env_command_refuses_an_empty_client_id(
    repo: RepoPaths, capsys: pytest.CaptureFixture
) -> None:
    assert main(["--root", str(repo.root), "ci", "env", "--client-id", ""]) == 1
    assert "bootstrap" in capsys.readouterr().err


@pytest.mark.req("FR-CICD-10", "FR-IAM-03")
def test_request_pipeline_runs_only_the_landing_zone_stacks(repo: RepoPaths) -> None:
    """チーム、払い出し、予約の購入のスタックだけを、それぞれの ID で実行すること。

    削除の動作は持たない。

    払い出しは、チームのスタック（チームのグループを作る）の後に動く。
    予約の購入は、払い出しのスタック（購入用の ID にロールを付ける）の後に動く。
    """
    workflow = _workflow(repo, "vending.yaml")
    calls = _terraform_calls(workflow["jobs"])
    stacks = {stack.name: stack for stack in config.load_stacks(repo.config)}
    expected = [stacks["entra"], stacks[ci.LANDING_ZONES_STACK], stacks["purchases"]]

    assert [(job["with"]["stack"], job["with"]["identity"]) for job in calls.values()] == [
        (stack.name, stack.identity) for stack in expected
    ]
    assert "entra" in workflow["jobs"]["landing-zones"]["needs"]
    assert "landing-zones" in workflow["jobs"]["purchases"]["needs"]
    # チームの定義が変わらず、entra が動かなかった実行でも、後ろは進む。失敗したら止まる。
    for name in ("landing-zones", "purchases"):
        assert "!failure()" in workflow["jobs"][name]["if"], name
    assert all("destroy" not in str(job["with"]["mode"]) for job in calls.values())
    # 払い出しごと、購入ごとの実行は、1 件の失敗で、ほかを止めない。
    assert all(
        job["strategy"]["fail-fast"] is False for job in calls.values() if "matrix" in str(job)
    )
    # 申請で動く。定期実行と手動の起動は、基盤のパイプラインが持つ。
    assert set(workflow[True]) == {"pull_request", "push"}


@pytest.mark.req("FR-CICD-05", "NFR-OPS-08")
def test_scheduled_runs_report_every_stack(repo: RepoPaths) -> None:
    """毎日動き、デプロイのジョブすべての結果を、報告のジョブが受け取ること。"""
    workflow = _workflow(repo, "landing-zone.yaml")
    jobs = workflow["jobs"]
    deploy = {
        job_name
        for job_name, job in jobs.items()
        if "uses" in job and "destroy" not in str(job["with"]["mode"])
    }

    # YAML は、キーの on を真偽値の True として読む。
    assert "schedule" in workflow[True]
    # 最初のジョブ（何をするかを決める）と、適用除外の期限の確認の失敗も、報告する。
    assert set(_needs(jobs["report"])) == deploy | {"settings", "exemptions"}
    assert jobs["report"]["if"].startswith("always()")


@pytest.mark.req("NFR-OPS-08")
def test_failed_requests_are_reported(repo: RepoPaths) -> None:
    jobs = _workflow(repo, "vending.yaml")["jobs"]

    assert set(_needs(jobs["report"])) == set(_terraform_calls(jobs)) | {"settings"}
    assert jobs["report"]["if"].startswith("always()")


@pytest.mark.req("NFR-OPS-08")
def test_failed_portal_deploys_are_reported(repo: RepoPaths) -> None:
    """main へのポータルのデプロイが落ちたら、Issue で知らせること（PR は、検査の結果で分かる）。"""
    jobs = _workflow(repo, "portal.yaml")["jobs"]

    # エージェントの評価は、自分で Issue を開く（agents.yaml）。
    # 最初のジョブ（設定を読む）が落ちると、後のジョブは飛ばされる。これも見ないと、知らせが出ない。
    assert set(_needs(jobs["report"])) == set(jobs) - {"report", "agents"}
    assert jobs["report"]["if"] == "always() && github.event_name != 'pull_request'"
    assert jobs["report"]["permissions"]["issues"] == "write"


@pytest.mark.req("NFR-OPS-08")
def test_failed_update_checks_are_reported(repo: RepoPaths) -> None:
    """更新の確認そのものが落ちたら、Issue で知らせること（気づかないと、新しい版を見落とす）。"""
    jobs = _workflow(repo, "updates.yaml")["jobs"]

    assert set(_needs(jobs["report"])) == set(jobs) - {"report"}
    assert jobs["report"]["if"] == "always()"
    assert jobs["report"]["permissions"]["issues"] == "write"


@pytest.mark.req("NFR-OPS-08")
@pytest.mark.parametrize(
    ("results", "failure", "unsettled"),
    [
        # 失敗があれば、知らせる。
        ({"policy": "failure", "entra": "skipped"}, "失敗したジョブ: policy", False),
        ({"policy": "failure", "entra": "cancelled"}, "失敗したジョブ: policy", False),
        # 全部うまくいけば、開いている Issue を閉じる（知らせる中身がない）。
        ({"policy": "success", "entra": "skipped"}, None, False),
        # 取り消された実行は、最後まで確かめていない。開いている Issue を、そのままにする。
        ({"policy": "success", "entra": "cancelled"}, None, True),
    ],
)
def test_cancelled_run_does_not_close_the_failure_issue(
    repo: RepoPaths, tmp_path: Path, results: dict[str, str], failure: str | None, unsettled: bool
) -> None:
    action = yaml.safe_load(
        (repo.root / ".github/actions/report/action.yaml").read_text(encoding="utf-8")
    )
    summarise, report, _ = action["runs"]["steps"]
    output = tmp_path / "output"
    jobs = {name: {"result": result, "outputs": {}} for name, result in results.items()}
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", summarise["run"]],
        check=True,
        env={
            **os.environ,
            "JOBS": json.dumps(jobs),
            "RUN_URL": "https://example.com/run",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_OUTPUT": str(output),
        },
    )

    written = tmp_path / "failure.md"
    if failure is None:
        assert not written.exists()
    else:
        assert written.read_text(encoding="utf-8").startswith(failure)
    told = output.read_text(encoding="utf-8") if output.exists() else ""
    assert ("unsettled=true" in told) is unsettled
    assert (summarise["id"], report["if"]) == (
        "summary",
        "steps.summary.outputs.unsettled != 'true'",
    )


@pytest.mark.req("NFR-SEC-05")
@pytest.mark.parametrize(
    ("author", "actor", "triggering_actor", "change", "allowed"),
    [
        # 人の PR は、何を変えてもよい。
        ("alice", "alice", "alice", "code", True),
        # ポータルの PR は、払い出しとチームの定義と、運用で変える設定だけ。
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "definition", True),
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "team", True),
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "settings", True),
        # 種まきで決める設定（信頼するリポジトリなど）は、変えられない。
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "platform", False),
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "code", False),
        ("alz-portal[bot]", "alz-portal[bot]", "alz-portal[bot]", "moved", False),
        # 人の PR に、ポータルがコミットを足した。ポータルが、検査をやり直した。
        ("alice", "alz-portal[bot]", "alz-portal[bot]", "code", False),
        ("alice", "alice", "alz-portal[bot]", "code", False),
        # PR なしで、ブランチに対して検査を起動した。
        ("", "alz-portal[bot]", "alz-portal[bot]", "code", False),
        # Dependabot は、依存関係を更新する。
        ("dependabot[bot]", "dependabot[bot]", "dependabot[bot]", "code", True),
        ("dependabot[bot]", "alz-portal[bot]", "alz-portal[bot]", "code", False),
    ],
)
def test_portal_changes_are_limited_to_definitions_and_settings(
    repo: RepoPaths,
    tmp_path: Path,
    author: str,
    actor: str,
    triggering_actor: str,
    change: str,
    allowed: bool,
) -> None:
    """ポータル（GitHub App）が関わった変更は、決まった場所のほかを変えていると、失敗すること。

    変えてよいのは、払い出しの定義（config/landing-zones/）、チームの定義（config/teams/）、
    config/settings.yaml だけ。

    検査は、リポジトリのコードを動かす前に、ワークフローに直接書いてある（変更の側から書き換えられない）。
    """
    steps = _workflow(repo, "ci.yaml")["jobs"]["static"]["steps"]
    step = steps[1]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["fetch-depth"] == 0
    assert step["name"] == "Limit what the portal may change"
    assert step["if"] == "github.ref != 'refs/heads/main'"

    _git(tmp_path, "init", "--initial-branch", "main")
    (tmp_path / "config" / "landing-zones").mkdir(parents=True)
    (tmp_path / "config" / "teams").mkdir()
    (tmp_path / "src").mkdir()
    edited = {
        "code": "src/code.py",
        "team": "config/teams/sales.yaml",
        "settings": "config/settings.yaml",
        "platform": "config/platform.yaml",
    }
    for path in edited.values():
        (tmp_path / path).write_text("a: 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "main")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(tmp_path, "switch", "-c", "change")
    definition = tmp_path / "config" / "landing-zones" / "sales.yaml"
    if change == "moved":
        (tmp_path / "src" / "code.py").rename(definition)
    else:
        definition.write_text("name: sales\n", encoding="utf-8")
    if change in edited:
        (tmp_path / edited[change]).write_text("a: 2\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "change")

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "AUTHOR": author,
            "ACTOR": actor,
            "TRIGGERING_ACTOR": triggering_actor,
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode == 0) is allowed, result.stdout + result.stderr
    if not allowed:
        assert edited.get(change, "src/code.py") in result.stdout


def test_portal_change_check_fails_when_it_cannot_compare(repo: RepoPaths, tmp_path: Path) -> None:
    """main と比べられないときに、検査が通ってしまわないこと。"""
    step = _workflow(repo, "ci.yaml")["jobs"]["static"]["steps"][1]
    _git(tmp_path, "init", "--initial-branch", "change")
    (tmp_path / "file").write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "change")

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "AUTHOR": "", "ACTOR": "x[bot]", "TRIGGERING_ACTOR": ""},
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0


@pytest.mark.req("NFR-SEC-06")
def test_identities_that_change_azure_are_used_only_by_the_apply_job(repo: RepoPaths) -> None:
    """変更用の ID（環境 plan のほか）を使うジョブは、apply のワークフローにだけあること。

    変更用の ID は、main の、このワークフローのジョブだけを信頼する（naming.oidc_main_only）。
    ほかのワークフローに、変更用の ID を使うジョブを書いても、Azure にサインインできない。
    ポータルの ID だけは、エージェントの評価のワークフローも信頼する（ADR-0034）。
    サンプルのワークフローは、基盤の ID ではなく、チームのアプリ（払い出しの使う人）で動く
    （ADR-0019）。
    apply のワークフローの中では、apply のジョブのほか、接続のスタックの前に使っている側が
    手放すジョブ（ADR-0047）が、ポリシーと払い出しの ID を使う。
    """
    detach = {"detach-policy": "governance", "detach-landing-zones": "vending"}
    for path in sorted((repo.root / ".github" / "workflows").glob("*.yaml")):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            environment = job.get("environment")
            if environment is None or environment == naming.READ_ONLY_IDENTITY:
                continue
            if name == "site":
                # 紹介ページの置き場所（GitHub Pages）。ID を持たない。
                assert environment["name"] == "github-pages"
                continue
            if path.name == naming.EVALUATION_WORKFLOW:
                assert (name, environment) == ("evaluate", naming.EVALUATION_IDENTITY)
                continue
            if path.name == "samples.yaml":
                assert environment == f"sample-{name}", name
                continue
            assert path.name == naming.APPLY_WORKFLOW, f"{path.name}: {name}"
            if name in detach:
                assert environment == detach[name]
                continue
            assert environment == "${{ inputs.identity }}"
            assert name == "apply"


OWN_PULL_REQUEST = (
    "github.event_name != 'pull_request' || "
    "(github.event.pull_request.head.repo.full_name == github.repository && "
    "github.actor != 'dependabot[bot]')"
)
"""フォークと Dependabot の PR では、偽になる条件。"""


def _kept_from_other_pull_requests(jobs: dict, name: str) -> bool:
    """このジョブが、フォークと Dependabot の PR で動かないか。"""
    job = jobs[name]
    condition = " ".join(str(job.get("if", "")).split())
    if OWN_PULL_REQUEST in condition or "github.event_name != 'pull_request' &&" in condition:
        return True
    # 状態の関数（always() など）を書かない条件には、success() が付く。依存先が飛ぶと、飛ぶ。
    stated = any(word in condition for word in ("always()", "cancelled()", "failure()"))

    def ran(need: str) -> bool:
        """条件が、依存先が動いたことを求めているか（成功した、または、空でない出力を出した）。"""
        return f"needs.{need}.result == 'success'" in condition or bool(
            re.search(rf"needs\.{re.escape(need)}\.outputs\.\w+ == '[^']+'", condition)
        )

    return any(
        _kept_from_other_pull_requests(jobs, need) and (not stated or ran(need))
        for need in _needs(job)
    )


@pytest.mark.req("NFR-SEC-02")
def test_identities_are_not_lent_to_pull_requests_from_outside(repo: RepoPaths) -> None:
    """フォークと Dependabot の PR では、Azure にサインインするジョブが、1 つも動かないこと。

    PR の中身（更新された依存や、外の人の変更）が、基盤を読む ID を使えてしまう。
    条件を自分で決めているジョブ（`!cancelled()` など）は、守りのあるジョブが動いたことも
    条件にする。そうしないと、守りのあるジョブが飛ばされても動く。
    """
    for path in sorted((repo.root / ".github" / "workflows").glob("*.yaml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        # YAML は、`on` を真偽値（True）と読む。
        if "pull_request" not in (workflow.get("on") or workflow.get(True) or {}):
            continue
        jobs = workflow["jobs"]
        lent = [
            name
            for name, job in jobs.items()
            if (job.get("permissions") or {}).get("id-token") == "write"
            and not _kept_from_other_pull_requests(jobs, name)
        ]
        assert not lent, f"{path.name}: {lent}"


@pytest.mark.req("FR-CICD-12")
def test_jobs_after_a_job_that_may_be_skipped_state_their_condition(repo: RepoPaths) -> None:
    """依存の先（その先も含む）に、飛ばされうるジョブがあるジョブは、実行する条件を明示すること。

    既定の条件（success()）は、依存の先の先まで見る。途中のジョブが飛ばされると、後ろも飛ぶ。
    デプロイ後の画面のテストが、エージェントの評価を飛ばした実行で、ずっと飛ばされていた。
    """
    for path in sorted((repo.root / ".github" / "workflows").glob("*.yaml")):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]

        def ancestors(name: str, jobs: dict = jobs) -> set[str]:
            found: set[str] = set()
            pending = _needs(jobs[name])
            while pending:
                current = pending.pop()
                if current not in found:
                    found.add(current)
                    pending.extend(_needs(jobs[current]))
            return found

        unstated = [
            name
            for name, job in jobs.items()
            if "if" not in job and any("if" in jobs[other] for other in ancestors(name))
        ]
        assert unstated == [], path.name


@pytest.mark.req("NFR-TST-08", "NFR-CST-08")
def test_agents_are_evaluated_only_when_their_behaviour_may_change(tmp_path: Path) -> None:
    """指示文、ツール、モデル、評価の質問が変わったときだけ、配る前に評価すること。

    評価は本物のモデルに聞くので、費用がかかる。文書や画面だけの変更は、週 1 回の評価に任せる。
    """
    for name in ("src/alzportal/agents/tools.py", "config/agents.yaml", "docs/a.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("a\n", encoding="utf-8")
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "--quiet", "-m", "base")
    base = _git(tmp_path, "rev-parse", "HEAD")

    (tmp_path / "docs/a.md").write_text("b\n", encoding="utf-8")
    _git(tmp_path, "commit", "--quiet", "-am", "docs")
    assert ci.agents_changed(tmp_path, base) is False

    docs = _git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "config/agents.yaml").write_text("b\n", encoding="utf-8")
    _git(tmp_path, "commit", "--quiet", "-am", "model")
    assert ci.agents_changed(tmp_path, docs) is True
    assert ci.agents_changed(tmp_path, base) is True


def test_every_command_is_listed_at_the_top_of_the_module() -> None:
    """コマンドを足したら、`alzkit/__main__.py` の先頭の一覧にも足すこと（学習の文書が指す）。"""

    def leaves(parser: argparse.ArgumentParser, prefix: tuple[str, ...]) -> list[str]:
        nested = [
            action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
        ]
        if not nested:
            return [" ".join(prefix)]
        return [
            leaf
            for name, child in nested[0].choices.items()
            for leaf in leaves(child, (*prefix, name))
        ]

    listed = cli.__doc__
    missing = [command for command in leaves(arguments.parser(""), ()) if command not in listed]
    assert not missing, f"先頭の一覧にないコマンド: {missing}"


# --- ジョブの準備（.github/actions/setup）---------------------------------------
#
# 2026-12-25 に、基盤のデプロイの途中のジョブが、準備の `uv sync` で落ちた。Azure の失敗ではない。
# 既定の組に入っていた actionlint-py が、入れるときに actionlint の本体を GitHub から取り、
# それが HTTP 403 で断られた。途中で落ちると、基盤は半分だけできた状態で止まる。


def _installed_by_every_job(lock: dict) -> set[str]:
    """準備の `uv sync --locked`（既定の組）が入れるパッケージ。"""
    packages = {package["name"]: package for package in lock["package"]}
    (project,) = [package for package in lock["package"] if "editable" in package["source"]]
    extras = project.get("optional-dependencies", {})
    pending = [
        *project.get("dependencies", []),
        *(item for extra in extras.values() for item in extra),
        *project["dev-dependencies"]["dev"],
    ]
    found: set[str] = set()
    while pending:
        name = pending.pop()["name"]
        if name in found:
            continue
        found.add(name)
        pending += packages[name].get("dependencies", [])
        pending += [
            item
            for extra in packages[name].get("optional-dependencies", {}).values()
            for item in extra
        ]
    return found - {project["name"]}


def test_jobs_install_nothing_that_has_to_be_built(repo: RepoPaths) -> None:
    """どのジョブも入れるパッケージは、できあがった形（wheel）で取れるものだけにする。

    wheel のないパッケージは、入れるときにビルドが走る。そのビルドは、外から何かを取ることがある
    （actionlint-py は、actionlint の本体を GitHub から取る）。取れなければ、Azure を変える
    ジョブが、関係のない理由で落ちる。
    """
    lock = tomllib.loads((repo.root / "uv.lock").read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in lock["package"]}

    built = sorted(
        name for name in _installed_by_every_job(lock) if not packages[name].get("wheels")
    )

    assert built == []


def test_only_the_workflow_checks_install_the_workflow_linters(repo: RepoPaths) -> None:
    groups = tomllib.loads((repo.root / "pyproject.toml").read_text(encoding="utf-8"))[
        "dependency-groups"
    ]
    assert sorted(item.split(">=")[0] for item in groups["workflows"]) == [
        "actionlint-py",
        "zizmor",
    ]

    # 組を足して準備するジョブと、その道具を呼ぶステップは、CI の Static checks だけにある。
    users = {
        path.name
        for path in (repo.root / ".github").rglob("*.yaml")
        if re.search(r"group:? workflows", path.read_text(encoding="utf-8"))
    }
    assert users == {"ci.yaml"}
    steps = _workflow(repo, "ci.yaml")["jobs"]["static"]["steps"]
    (setup,) = [step for step in steps if step.get("uses", "").endswith("/.github/actions/setup")]
    assert setup["with"] == {"group": "workflows"}
    linters = [step["run"] for step in steps if step["name"].startswith("Workflow ")]
    assert len(linters) == 2
    assert all(run.startswith("uv run --locked --group workflows ") for run in linters)


@pytest.mark.parametrize(
    ("failures", "group", "calls", "code"),
    [
        # 1 回で入れば、やり直さない。
        (0, "", ["sync --locked"], 0),
        # 一時的な失敗は、待ってやり直す。
        (2, "", ["sync --locked"] * 3, 0),
        # 3 回とも失敗したら、ジョブを落とす。
        (3, "", ["sync --locked"] * 3, 1),
        # 組を足したジョブ（Static checks）も、同じようにやり直す。
        (1, "workflows", ["sync --locked --group workflows"] * 2, 0),
    ],
)
def test_setup_retries_the_dependency_install(
    repo: RepoPaths, tmp_path: Path, failures: int, group: str, calls: list[str], code: int
) -> None:
    action = yaml.safe_load(
        (repo.root / ".github/actions/setup/action.yaml").read_text(encoding="utf-8")
    )
    (install,) = [
        step for step in action["runs"]["steps"] if step["name"] == "Install dependencies"
    ]
    assert install["env"] == {"GROUP": "${{ inputs.group }}"}
    # 偽の uv は、呼ばれた引数を控えて、はじめの `failures` 回だけ失敗する。sleep は、待たない。
    tools = tmp_path / "bin"
    tools.mkdir()
    log = tmp_path / "calls"
    (tools / "uv").write_text(
        f'#!/bin/bash\necho "$*" >> "{log}"\n[ "$(wc -l < "{log}")" -gt {failures} ]\n',
        encoding="utf-8",
    )
    (tools / "sleep").write_text("#!/bin/bash\n", encoding="utf-8")
    for tool in tools.iterdir():
        tool.chmod(0o755)

    # 複合アクションの `shell: bash` と同じ起動のしかた。
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", install["run"]],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "GROUP": group},
    )

    assert result.returncode == code
    assert log.read_text(encoding="utf-8").splitlines() == calls
    assert result.stdout.count("::warning::") == min(failures, 2)


# --- 新しく作るサブスクリプション -----------------------------------------------

CREATED = "99999999-9999-9999-9999-999999999999"
OWNER = {"actions": ["*"], "notActions": [], "dataActions": [], "notDataActions": []}
CONTRIBUTOR = {**OWNER, "notActions": ["Microsoft.Authorization/*/Write"]}
READER = {**OWNER, "actions": ["*/read"]}
# 権限が効いたと見るまでの、続けての確かめの間の待ち。
CONFIRMED = [ci.READY_GAP] * (ci.READY_CHECKS - 1)


class NewSubscription:
    """作ったばかりのサブスクリプションのまわりの Azure。

    `readable` 回目の読み取りから、別名を読める。
    `appears` 回目の読み取りで、管理グループの階層に出る。
    `owner` 回目の読み取りから、作った ID の所有者の権限が効く（権限の一覧に出る）。
    `inside` 回目の読み取りから、所有者として、中を読める。
    """

    def __init__(
        self,
        platform: config.Platform,
        *,
        alias: int = 200,
        readable: int = 1,
        appears: int = 1,
        owner: int = 1,
        inside: int = 1,
        before: httpx.Response | None = None,
    ) -> None:
        self._alias = f"/providers/Microsoft.Subscription/aliases/{platform.root_id}-shop"
        top = naming.management_group_ids(platform)["root"]
        self._placed = f"{naming.management_group_resource_id(top)}/subscriptions/{CREATED}"
        self._status, self._appears, self._owner = alias, appears, owner
        self._readable, self._inside = readable, inside
        self._refused = httpx.Response(
            403, json={"error": {"code": "AuthorizationFailed", "message": "no"}}
        )
        self._before = before or self._refused
        self.paths: list[str] = []
        self.slept: list[float] = []
        self.connections = 0
        self.said: list[str] = []

    def connect(self) -> ArmClient:
        self.connections += 1
        return ArmClient(
            FakeCredential(), transport=httpx.MockTransport(self._answer), sleep=lambda _: None
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        if path == self._alias:
            status = 404 if self.paths.count(path) < self._readable else self._status
            if status != 200:
                return httpx.Response(status, json={"error": {"code": "x", "message": "x"}})
            return httpx.Response(200, json={"properties": {"subscriptionId": CREATED.upper()}})
        if path == self._placed:
            if self.paths.count(path) >= self._appears:
                return httpx.Response(200, json={"name": CREATED})
            # 実環境の応答（2026-12-25）。
            message = f"'/subscriptions/{CREATED}' not found"
            return httpx.Response(404, json={"error": {"code": "NotFound", "message": message}})
        if path == f"/subscriptions/{CREATED}/resourcegroups":
            if self.paths.count(path) < self._inside:
                return self._refused
            return httpx.Response(200, json={"value": []})
        assert path == f"/subscriptions/{CREATED}/providers/Microsoft.Authorization/permissions"
        if self.paths.count(path) < self._owner:
            return self._before
        return httpx.Response(200, json={"value": [READER, OWNER]})

    def wait(self, platform: config.Platform, *, settle: bool) -> str:
        return ci.wait_for_new_subscription(
            platform,
            self.connect,
            "shop",
            settle=settle,
            sleep=self.slept.append,
            report=self.said.append,
        )


@pytest.mark.req("FR-VND-02")
@pytest.mark.parametrize(
    ("definition", "alias", "step"),
    [
        (None, 404, "none"),
        ({"subscription_id": CREATED}, 404, "none"),
        ({}, 404, "create"),
        # ほかの ID が作った別名は、読めない。作る操作に、Azure の理由を言わせる。
        ({}, 401, "create"),
        ({}, 200, "created"),
    ],
)
def test_pipeline_knows_whether_the_subscription_is_still_to_be_created(
    platform: config.Platform, definition: dict | None, alias: int, step: str
) -> None:
    azure = NewSubscription(platform, alias=alias)
    definitions = {} if definition is None else {"shop": definition}

    with azure.connect() as client:
        assert ci.new_subscription_step(platform, definitions, client, "shop") == step
    # 新しく作らない払い出しでは、Azure に何も聞かない。
    assert bool(azure.paths) == (step != "none")


def test_an_alias_that_cannot_be_read_for_another_reason_is_a_failure(
    platform: config.Platform,
) -> None:
    azure = NewSubscription(platform, alias=500)

    with azure.connect() as client, pytest.raises(arm.ArmError):
        ci.new_subscription_step(platform, {"shop": {}}, client, "shop")


@pytest.mark.req("FR-VND-02")
def test_a_new_subscription_is_not_touched_until_it_is_in_the_hierarchy(
    platform: config.Platform,
) -> None:
    """階層に出るまでは、サブスクリプションの中を読まない。出た後も、少し置いてから読む。

    作った直後に中に触ると、断られ、その実行は 30 分やり直しても通らなかった（2026-12-25、実環境）。
    """
    azure = NewSubscription(platform, appears=3)

    assert azure.wait(platform, settle=True) == CREATED
    inside = next(i for i, path in enumerate(azure.paths) if path.startswith("/subscriptions/"))
    before = [path for path in azure.paths[:inside] if "/managementGroups/" in path]
    assert len(before) == 3
    assert azure.slept == [ci.HIERARCHY_POLL, ci.HIERARCHY_POLL, ci.SETTLE, *CONFIRMED]


def test_a_subscription_created_by_an_earlier_run_is_checked_at_once(
    platform: config.Platform,
) -> None:
    """前の実行で作ったもの（やり直し、毎日の実行、次の申請）は、待たずに確かめる。

    管理グループに置いた後は、最上位の直下にはない。階層は読まない。
    """
    azure = NewSubscription(platform, appears=1000)

    assert azure.wait(platform, settle=False) == CREATED
    assert azure.slept == CONFIRMED
    assert not [path for path in azure.paths if "/managementGroups/" in path]


@pytest.mark.req("FR-VND-02")
def test_owner_access_is_checked_with_a_new_sign_in_each_time(platform: config.Platform) -> None:
    """断られたサインインは使い回さない。間隔は、広げていく。"""
    azure = NewSubscription(platform, owner=4)

    assert azure.wait(platform, settle=True) == CREATED
    assert azure.slept == [ci.SETTLE, *ci.OWNER_WAITS[:3], *CONFIRMED]
    # 階層を読む 1 回と、断られた 3 回と、続けて通った 3 回。
    assert azure.connections == 1 + 3 + ci.READY_CHECKS


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_refused_read_of_the_permissions_means_not_yet(
    platform: config.Platform, status: int
) -> None:
    refused = httpx.Response(status, json={"error": {"code": "x", "message": "x"}})
    azure = NewSubscription(platform, owner=2, before=refused)

    assert azure.wait(platform, settle=False) == CREATED
    assert azure.slept == [ci.OWNER_WAITS[0], *CONFIRMED]


@pytest.mark.req("FR-VND-02")
def test_owner_in_the_list_is_not_enough_until_the_inside_can_be_read(
    platform: config.Platform,
) -> None:
    """権限の一覧は、作った瞬間から所有者と出る。それでも、中への操作は断られた（2026-12-25）。

    中を実際に読めるまで待つ。読めた後も、サインインし直して、続けて通ることを確かめる。
    """
    azure = NewSubscription(platform, inside=3)

    assert azure.wait(platform, settle=False) == CREATED
    assert azure.slept == [*ci.OWNER_WAITS[:2], *CONFIRMED]
    assert azure.paths[-1] == f"/subscriptions/{CREATED}/resourcegroups"


def test_an_alias_written_a_moment_ago_is_read_again(platform: config.Platform) -> None:
    """作った直後は、書いた別名が、まだ読めないことがある。この実行で作ったときは、読み直す。"""
    azure = NewSubscription(platform, readable=3)

    assert azure.wait(platform, settle=True) == CREATED
    assert azure.slept[:3] == [ci.HIERARCHY_POLL, ci.HIERARCHY_POLL, ci.SETTLE]


def test_less_than_owner_is_not_enough(platform: config.Platform) -> None:
    """共同作成者（ロールの割り当てを書けない）や閲覧者では、払い出しの適用は通らない。"""
    less = httpx.Response(200, json={"value": [READER, CONTRIBUTOR]})
    azure = NewSubscription(platform, owner=2, before=less)

    assert azure.wait(platform, settle=False) == CREATED
    assert azure.slept == [ci.OWNER_WAITS[0], *CONFIRMED]


@pytest.mark.parametrize(("settle", "waits"), [(True, ci.OWNER_WAITS), (False, ci.OWNER_WAITS[:3])])
def test_waiting_for_owner_access_gives_up_with_what_to_do(
    platform: config.Platform, settle: bool, waits: tuple[float, ...]
) -> None:
    """前の実行で作ったものは、長くは待たない。"""
    azure = NewSubscription(platform, owner=1000)

    with pytest.raises(ci.SubscriptionNotReady, match="やり直してください"):
        azure.wait(platform, settle=settle)
    assert azure.slept == [*([ci.SETTLE] if settle else []), *waits]


def test_the_longest_wait_leaves_time_for_the_rest_of_the_apply(repo: RepoPaths) -> None:
    """待ちを延ばすときは、適用のジョブの時間の上限に、残りの適用の分（60 分）を残す。"""
    apply = _workflow(repo, "terraform.yaml")["jobs"]["apply"]
    polls = ci.ALIAS_POLLS + ci.HIERARCHY_POLLS
    longest = polls * ci.HIERARCHY_POLL + ci.SETTLE + sum(ci.OWNER_WAITS)

    assert longest / 60 + 60 <= apply["timeout-minutes"]


def test_a_subscription_that_does_not_show_in_the_hierarchy_is_still_checked(
    platform: config.Platform,
) -> None:
    """階層に出なくても、止めない（出るまでの時間は、確かめられていない）。権限で決める。"""
    azure = NewSubscription(platform, appears=1000)

    assert azure.wait(platform, settle=True) == CREATED
    assert azure.slept == [*[ci.HIERARCHY_POLL] * ci.HIERARCHY_POLLS, ci.SETTLE, *CONFIRMED]
    assert azure.paths[-1].startswith("/subscriptions/")


def test_waiting_needs_the_alias(platform: config.Platform) -> None:
    azure = NewSubscription(platform, alias=404)

    with pytest.raises(ci.SubscriptionNotReady, match="別名"):
        azure.wait(platform, settle=False)


@pytest.mark.req("FR-VND-02")
def test_new_subscription_is_created_and_waited_for_before_the_rest_is_planned(
    repo: RepoPaths,
) -> None:
    """適用は、先にサブスクリプションだけを作り、権限が効くのを待ってから、残りを plan する。

    残りの plan と適用は、待った後に始まる Terraform（新しいサインイン）で動く。
    """
    steps = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["steps"]
    names = [step.get("name") for step in steps]
    at = names.index("Create the subscription first")
    assert names.index("Platform deployed") < at < names.index("Plan")
    step = steps[at]
    assert step["if"] == "inputs.stack == 'landing-zones' && inputs.mode == 'apply'"
    assert step["working-directory"] == "stacks/${{ inputs.stack }}"
    run = step["run"]
    # 先に適用するのは、作るところと、作った時刻の控えだけ。どちらも、払い出しのスタックにある。
    targets = re.findall(r"-target=(\S+)", run)
    assert targets == ["azapi_resource_action.subscription", "terraform_data.created"]
    stack = (repo.root / "stacks" / "landing-zones" / "main.tf").read_text(encoding="utf-8")
    for target in targets:
        kind, name = target.split(".")
        assert f'resource "{kind}" "{name}" {{' in stack
    # 作るのを断られ続けたら、長くは待たない（既定の 30 分だと、待つ間ずっと頼み直す）。
    assert 'timeouts {\n    create = "5m"\n  }' in stack
    # 待つ段は、作ったときと、もう作ってあるときだけ動く。作ったときだけ、階層に出るのを待つ。
    wait = steps[at + 1]
    assert wait["name"] == "Wait for the new subscription"
    output = f"steps.{step['id']}.outputs.step"
    assert wait["if"] == f"{output} == 'create' || {output} == 'created'"
    assert 'if [ "$STEP" = create ]; then args+=(--settle); fi' in wait["run"]
    assert 'new-subscription "$INSTANCE" "${args[@]}"' in wait["run"]


@pytest.mark.req("FR-VND-02")
@pytest.mark.parametrize(
    ("reason", "refused"),
    [
        # 2026-12-31 に、実環境で返ったもの。
        ("RESPONSE 403: 403 Forbidden\n│ ERROR CODE: PurchaseNeedsReview", True),
        ("context deadline exceeded", True),
        ("RESPONSE 403: 403 Forbidden\n│ ERROR CODE: AuthorizationFailed", False),
    ],
)
def test_refused_subscription_says_what_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str, refused: bool
) -> None:
    """作るのを断られたら、Azure の文面の前に、先に用意したものを使う道を出す。"""
    stderr = tmp_path / "create.err"
    stderr.write_text(
        "╷\n│ Error: Failed to perform action\n│\n"
        '│ performing action  of "Resource: (ResourceId\n'
        '│ \\"/providers/Microsoft.Subscription/aliases/alz-sales\\" / Api\n'
        f'│ Version \\"2021-10-01\\")": {reason}\n╵\n',
        encoding="utf-8",
    )

    assert main(["ci", "annotate-terraform", str(stderr), "--title", "sales"]) == 0

    first, *_ = capsys.readouterr().out.splitlines()
    assert ("先に用意したサブスクリプション" in first) is refused


@pytest.mark.req("FR-VND-16")
def test_databricks_account_is_waited_for_before_the_rest_is_planned(repo: RepoPaths) -> None:
    """Databricks の一式は、ワークスペースまでを先に作り、会社のアカウントを使えるのを待つ。"""
    steps = _workflow(repo, "terraform.yaml")["jobs"]["apply"]["steps"]
    names = [step.get("name") for step in steps]
    # ポータルが、この名前のステップが動いているのを見て、手順を出す。
    at = names.index(databricks.SETUP_STEP)
    assert names.index("Create the subscription first") < at < names.index("Plan")
    run = steps[at]["run"]
    order = [
        "first azapi_resource.workspace",
        "databricks wait-account",
        "alzkit databricks remove-gone-groups",
        "first databricks_workspace_network_option.this",
        "databricks wait-workspace",
    ]
    assert [run.index(part) for part in order] == sorted(run.index(part) for part in order)
    # 先に適用するものは、部品にある。
    module = (repo.root / "modules" / "databricks-service").glob("*.tf")
    text = "".join(path.read_text(encoding="utf-8") for path in module)
    for kind, name in (
        ("azapi_resource", "workspace"),
        ("databricks_workspace_network_option", "this"),
    ):
        assert f'resource "{kind}" "{name}" {{' in text
    # 削除では、待たない。通信の決まりは、最後に消す。一式だけを外した適用でも、消す。
    assert run.index('[ "$MODE" = destroy ] || [ "$step" = remove ]') < run.index(order[0])
    cleanup = steps[names.index("Clean up the network rules of Databricks")]
    assert names.index("Apply") < steps.index(cleanup)
    assert cleanup["if"] == "env.TF_VAR_databricks_account_id != ''"
    assert "alzkit databricks remove-policies" in cleanup["run"]


def test_new_subscription_command_prints_the_step(
    scratch_repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    platform = config.load(scratch_repo.config)
    azure = NewSubscription(platform, alias=404)
    monkeypatch.setattr("alzkit.arm.ArmClient", lambda credential: azure.connect())
    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant: FakeCredential())
    (scratch_repo.config / "landing-zones" / "shop.yaml").write_text(
        (scratch_repo.config / "landing-zones" / "sales-portal.yaml")
        .read_text(encoding="utf-8")
        .replace("subscription_id:", "# subscription_id:"),
        encoding="utf-8",
    )

    assert main(["--root", str(scratch_repo.root), "ci", "new-subscription", "shop"]) == 0
    assert capsys.readouterr().out.strip() == "create"
    assert main(["--root", str(scratch_repo.root), "ci", "new-subscription", "sales-portal"]) == 0
    assert capsys.readouterr().out.strip() == "none"

    assert main(["--root", str(scratch_repo.root), "ci", "new-subscription", "shop", "--wait"]) == 1
    assert "::error title=shop のサブスクリプション::" in capsys.readouterr().err
