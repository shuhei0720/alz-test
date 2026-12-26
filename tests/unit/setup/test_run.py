"""実行。途中で止まっても、強い権限を残さず、続きから進められること。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from alzkit import config, naming, seed, unseed
from alzkit.arm import ArmOperationFailed, ArmWriter
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzkit.seed import CREATE, DELETE, Change, Result
from alzsetup import run, settings
from alzsetup.repository import Commit, MemoryKey, Workflow
from alzsetup.run import DONE, FAILED, WAITING, Removal, Runner
from alzsetup.settings import Answers
from tests.setup_world import pem
from tests.unit.setup.conftest import NEW, TENANT

HOSTNAME = "ca-alz-portal.example.com"


class FakeAccess:
    def __init__(self) -> None:
        self.held = False
        self.stuck = False
        """外せないとき。"""
        self.log: list[str] = []

    def ensure(self) -> None:
        self.held = True
        self.log.append("ensure")

    def restore(self) -> None:
        if self.stuck:
            raise RuntimeError
        self.held = False
        self.log.append("restore")


class FakeHub:
    """リポジトリ。`answers` は、パイプラインを読むたびの答え。"""

    def __init__(self) -> None:
        self.key = MemoryKey()
        self.key.import_pem(pem(), {"app_id": "1"})
        self.committed: dict[str, str] = {}
        self.changed = True
        self.asked = ""
        self.answers: list[list[Workflow]] = []
        self.rerun_ids: list[int] = []
        self.reasons_found: list[str] = []

    def commit(
        self, files: dict[str, str], removed: list[str], _: str, ask: Callable[[str], None]
    ) -> Commit:
        self.committed = dict(files)
        if self.asked:
            ask(self.asked)
        return Commit("commit", changed=self.changed)

    def workflows(self, _: str) -> list[Workflow]:
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def rerun(self, run_id: int) -> None:
        self.rerun_ids.append(run_id)

    def reasons(self, run_id: int) -> list[str]:
        return self.reasons_found


def _workflow(name: str, *, done: bool = True, ok: bool = True) -> Workflow:
    return Workflow(name, len(name), "https://github.com/x", done=done, ok=ok)


GOOD = [_workflow("Landing zone"), _workflow("Portal")]


class Bench:
    """実行に要るもの一式。"""

    def __init__(self, source: RepoPaths, answers: Answers, directory: Path, credential: Any):
        self.access, self.hub = FakeAccess(), FakeHub()
        self.hub.answers = [GOOD]
        self.arm_calls: list[str] = []
        self.vault_answers: list[int] = []
        self.seed_error: Exception | None = None
        self.held_while_seeding = False
        edited = settings.edit(source, answers, tenant_id=TENANT, repository=NEW)
        self.runner = Runner(
            hub=self.hub,  # type: ignore[arg-type]
            source=source,
            directory=directory,
            edited=edited,
            answers=answers,
            access=self.access,  # type: ignore[arg-type]
            connect=lambda: ArmWriter(credential, transport=httpx.MockTransport(self._azure)),
            graph=GraphClient(credential, transport=httpx.MockTransport(self._azure)),
            credential=credential,
            person_id="person",
            vault_transport=httpx.MockTransport(self._vault),
            portal_transport=httpx.MockTransport(lambda _: httpx.Response(401)),
            seeding=self._seed,
            sleep=lambda _: None,
        )

    def _azure(self, request: httpx.Request) -> httpx.Response:
        self.arm_calls.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={})

    def _vault(self, _: httpx.Request) -> httpx.Response:
        return httpx.Response(self.vault_answers.pop(0) if self.vault_answers else 200, json={})

    def _seed(self, *_: Any, report: Callable[[Change], None], **__: Any) -> Result:
        self.held_while_seeding = self.access.held
        if self.seed_error:
            error, self.seed_error = self.seed_error, None
            raise error
        report(Change(CREATE, "リソースグループ", ""))
        return Result(
            client_ids={"plan": "plan-id"}, portal_client_id="app", portal_hostname=HOSTNAME
        )

    def states(self) -> dict[str, str]:
        return {step.name: step.state for step in self.runner.progress.steps}


@pytest.fixture
def bench(
    source: RepoPaths, answers: Callable[..., Answers], tmp_path: Path, credential: Any
) -> Bench:
    return Bench(source, answers(), tmp_path / "work", credential)


@pytest.mark.req("FR-SET-04")
def test_run_ends_with_a_working_portal(bench: Bench) -> None:
    bench.runner.work()

    assert bench.runner.progress.state == DONE
    assert bench.runner.progress.portal_url == f"https://{HOSTNAME}"
    assert set(bench.hub.committed) >= {settings.PLATFORM, settings.SETTINGS, settings.SEED}
    assert "plan-id" in bench.hub.committed[settings.SEED]


def test_person_is_asked_for_a_pull_request_only_while_waiting(bench: Bench) -> None:
    seen: list[str] = []
    bench.hub.asked = "https://github.com/x/y/compare/main...z"
    watch = bench.hub.workflows

    def workflows(sha: str) -> list[Workflow]:
        seen.extend(step["ask"] for step in run.describe(bench.runner.progress)["steps"])
        return watch(sha)

    commit = bench.hub.commit

    def committing(*args: Any) -> Commit:
        made = commit(*args)
        seen.extend(step["ask"] for step in run.describe(bench.runner.progress)["steps"])
        return made

    bench.hub.workflows = workflows  # type: ignore[method-assign]
    bench.hub.commit = committing  # type: ignore[method-assign]
    bench.runner.work()
    assert [url for url in seen if url] == [bench.hub.asked]


@pytest.mark.parametrize("runs", [[], GOOD[1:]])
def test_unchanged_settings_do_not_wait_for_new_pipelines(
    bench: Bench, runs: list[Workflow]
) -> None:
    """前と同じ設定でやり直すと、コミットがないので、パイプラインは新しく動かない。"""
    bench.hub.changed, bench.hub.answers = False, [runs]
    bench.runner.work()
    assert bench.runner.progress.state == DONE


def test_unremoved_permissions_are_shown(bench: Bench) -> None:
    bench.seed_error = RuntimeError("x")
    bench.access.stuck = True
    bench.runner.work()
    assert run.describe(bench.runner.progress)["held"] is True

    bench.access.stuck = False
    bench.runner.work()
    assert run.describe(bench.runner.progress)["state"] == DONE
    assert not bench.access.held


@pytest.mark.req("FR-SET-03")
def test_strong_permissions_end_before_the_long_wait(bench: Bench) -> None:
    """最上位の権限は、種まきと鍵の取り込みの間だけ。パイプラインを待つ間は、持たない。"""
    bench.runner.work()
    assert bench.held_while_seeding
    assert bench.access.log == ["ensure", "restore"]
    names = [step.name for step in bench.runner.progress.steps]
    assert names.index("restore") < names.index("commit")


@pytest.mark.req("FR-SET-03")
def test_stopping_halfway_does_not_leave_strong_permissions(bench: Bench) -> None:
    bench.seed_error = unseed.StillDeployed()
    bench.runner.work()

    assert bench.states()["seed"] == FAILED
    assert not bench.access.held
    # やり直すと、また付けるところから始まり、最後まで進む。
    assert bench.states()["access"] == WAITING
    bench.runner.start()
    assert bench.runner._thread
    bench.runner._thread.join(30)
    assert bench.runner.progress.state == DONE
    assert bench.access.log == ["ensure", "restore", "ensure", "restore"]


@pytest.mark.req("FR-SET-03")
def test_own_permission_on_the_vault_is_removed_after_the_import(bench: Bench) -> None:
    bench.vault_answers = [403, 403, 200]
    bench.runner.work()

    vault = naming.portal(config.load(bench.runner._paths.config)).vault_id
    calls = [call for call in bench.arm_calls if f"{vault}/providers/" in call]
    assert [call.split()[0] for call in calls if "GET" not in call] == ["PUT", "DELETE"]


@pytest.mark.req("FR-SET-03")
def test_own_permission_on_the_vault_is_removed_even_when_the_import_fails(bench: Bench) -> None:
    """残ると、全部消すときに、ロールの定義を消せない。"""
    bench.vault_answers = [403] * run.ROLE_TRIES
    bench.runner.work()
    assert bench.states()["key"] == FAILED
    assert bench.arm_calls[-1].startswith("DELETE ")


def test_failed_pipeline_is_rerun_on_retry(bench: Bench) -> None:
    failed = [_workflow("Landing zone"), _workflow("Portal", ok=False)]
    bench.hub.answers = [[_workflow("Portal", done=False)], failed]
    bench.runner.work()

    step = next(step for step in bench.runner.progress.steps if step.name == "pipelines")
    assert step.state == FAILED
    assert step.error and "Portal" in step.error[0] and "Portal" in step.error[1]
    # もう外した権限を、待ち直すだけのために付けない。
    assert bench.access.log == ["ensure", "restore"]

    bench.hub.answers = [GOOD]
    bench.runner.start()
    assert bench.runner._thread
    bench.runner._thread.join(30)
    assert bench.runner.progress.state == DONE
    assert bench.hub.rerun_ids == [len("Portal")]
    assert bench.access.log == ["ensure", "restore"]


def test_failed_pipeline_tells_what_failed_and_why(bench: Bench) -> None:
    """記録を開かなくても、失敗したところと理由が、画面で分かる。"""
    bench.hub.answers = [[_workflow("Landing zone"), _workflow("Portal", ok=False)]]
    bench.hub.reasons_found = ["portal / Apply: Error:   quota\n exceeded", "x" * 400]
    bench.runner.work()

    step = next(step for step in bench.runner.progress.steps if step.name == "pipelines")
    assert step.error
    ja, en = step.error
    assert "失敗したところ:\nportal / Apply: Error: quota exceeded\n" in ja
    assert "What failed:\nportal / Apply: Error: quota exceeded\n" in en
    assert "x" * 300 + "…" in ja and "x" * 301 not in ja
    assert "リンクから理由を確かめて" not in ja
    assert "「やり直す」" in ja


def test_failed_pipeline_without_a_written_reason_points_to_the_link(bench: Bench) -> None:
    bench.hub.answers = [[_workflow("Landing zone"), _workflow("Portal", ok=False)]]
    bench.runner.work()

    step = next(step for step in bench.runner.progress.steps if step.name == "pipelines")
    assert step.error and "リンクから理由を確かめてください" in step.error[0]
    assert "Open the link to see why" in step.error[1]


def test_pipelines_that_never_start_are_noticed(bench: Bench) -> None:
    bench.hub.answers = [[]]
    bench.runner.work()
    step = next(step for step in bench.runner.progress.steps if step.name == "pipelines")
    assert step.error and "Actions" in step.error[0]


def _removal(
    source: RepoPaths, credential: Any, access: FakeAccess, removing: Callable[..., Result]
) -> Removal:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    return Removal(
        config.load(source.config),
        access=access,  # type: ignore[arg-type]
        connect=lambda: ArmWriter(credential, transport=transport),
        graph=GraphClient(credential, transport=transport),
        removing=removing,
        sleep=lambda _: None,
    )


@pytest.mark.req("FR-SET-05")
def test_removal_reports_each_thing(source: RepoPaths, credential: Any) -> None:
    access = FakeAccess()

    def removing(*_: Any, apply: bool, report: Callable[[Change], None], **__: Any) -> Result:
        assert apply and access.held
        report(Change(DELETE, "a", ""))
        report(Change(DELETE, "b", ""))
        return Result()

    removal = _removal(source, credential, access, removing)
    removal.work()

    assert removal.progress.state == DONE
    assert [step.count for step in removal.progress.steps] == [0, 2, 0]
    assert not access.held


@pytest.mark.req("FR-SET-05")
@pytest.mark.parametrize("groups", [[], ["rg-alz-logs-jpe"]])
def test_removal_goes_on_when_only_the_locked_archive_stays(
    source: RepoPaths, credential: Any, monkeypatch: pytest.MonkeyPatch, groups: list[str]
) -> None:
    """だれにも消せない書き出し先だけなら、残して進む。ほかのものが残っていれば、止まる。"""
    left = unseed.Remaining(groups, "rg-alz-archive-jpe")
    monkeypatch.setattr(unseed, "remaining", lambda *_: left)

    removal = _removal(source, credential, FakeAccess(), lambda *_, **__: Result())
    removal.work()

    assert removal.progress.state == (FAILED if groups else DONE)
    assert removal.locked == "rg-alz-archive-jpe"
    reasons = [step.error[0] for step in removal.progress.steps if step.error]
    assert all("rg-alz-logs-jpe" in reason for reason in reasons)
    assert not any("rg-alz-archive-jpe" in reason for reason in reasons)


@pytest.mark.req("FR-SET-05")
def test_removal_explains_that_the_platform_comes_first(source: RepoPaths, credential: Any) -> None:
    access = FakeAccess()

    def removing(*_: Any, **__: Any) -> Result:
        raise unseed.StillDeployed

    removal = _removal(source, credential, access, removing)
    removal.work()

    assert removal.progress.state == FAILED
    (error,) = [step.error for step in removal.progress.steps if step.error]
    assert "ふだんは残すものも消す" in error[0]
    assert "Also delete what normally stays" in error[1]
    assert not access.held


@pytest.mark.req("FR-SET-05")
def test_cancelled_removal_does_not_keep_the_permission(source: RepoPaths, credential: Any) -> None:
    """GitHub の画面で実行を取り消されても、作業の間だけ持つ強い権限を残さない。"""
    access = FakeAccess()

    def removing(*_: Any, **__: Any) -> Result:
        assert access.held
        raise KeyboardInterrupt

    removal = _removal(source, credential, access, removing)
    with pytest.raises(KeyboardInterrupt):
        removal.work()

    assert not access.held


def test_refused_billing_scope_is_explained() -> None:
    ja, en = run.explain(seed.BillingRoleRefused("403"))
    assert "所有者" in ja and "設定を選び直す" in ja
    assert "owner" in en and "Change the settings" in en


def test_top_group_already_in_use_is_explained() -> None:
    ja, en = run.explain(seed.TopGroupInUse([("alz", "group", "Production")]))
    assert "管理グループ alz が" in ja and "管理グループ Production" in ja
    assert "management group alz already exists" in en and "management group Production" in en


def test_failure_after_azure_accepted_the_request_shows_the_reason_of_azure() -> None:
    body = {"status": "Failed", "error": {"code": "Conflict", "message": "still in use"}}
    ja, en = run.explain(ArmOperationFailed("https://management.azure.com/operations/1?t=s", body))
    assert ja == en == "Azure: Conflict still in use"


def test_unexpected_errors_do_not_show_their_contents() -> None:
    ja, en = run.explain(RuntimeError("secret"))
    assert "secret" not in ja + en
