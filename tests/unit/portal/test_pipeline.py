"""基盤のパイプラインの起動と、進み具合。"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from typing import Any

import httpx
import pytest
import yaml

from alzkit import config
from alzkit.paths import RepoPaths
from alzportal import demo, pipeline
from alzportal.demo_azure import DemoCredential
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DRIFTED_STACK, DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.github import INSTALLED, AppStatus, GitHubApp
from alzportal.pipeline import (
    CANCELLED,
    CHANGE,
    DAILY,
    DEPLOY,
    DEPLOYING,
    DESTROY,
    DESTROYING,
    DRIFTED,
    FAILED,
    MANUAL,
    QUEUED,
    RUNNING,
    SKIPPED,
    SUCCEEDED,
    Busy,
    Pipeline,
    Run,
)
from alzportal.records import Records, RecordsError
from alzportal.vault import jwk

pytestmark = pytest.mark.req("FR-PRT-12")

TANAKA = BY_KEY["tanaka"].principal


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _names(repo: RepoPaths, layer: str | None = None) -> list[str]:
    stacks = [stack for stack in config.load_stacks(repo.config) if stack.layer != "portal"]
    return [stack.name for stack in stacks if layer is None or stack.layer == layer]


def _removable(repo: RepoPaths) -> list[str]:
    """基盤の削除で削除するスタック（取り消せないものを持つスタックは残す）。"""
    return [stack.name for stack in config.load_stacks(repo.config) if stack.removable]


def test_history_tells_what_ran_and_who_started_it(pipeline: Pipeline) -> None:
    daily, change, deploy = pipeline.runs()

    assert (daily.action, change.action, deploy.action) == (DAILY, CHANGE, DEPLOY)
    assert {run.state for run in (daily, change, deploy)} == {SUCCEEDED}
    # ポータルから起動したものだけ、だれが起動したかが分かる。
    assert (daily.by, change.by, deploy.by) == ("", "", "田中 恵")
    assert pipeline.current() is None
    assert pipeline.shown() == deploy


@pytest.mark.req("FR-PRT-08", "FR-PRT-13")
def test_start_records_the_person_and_sends_github_only_a_number(
    pipeline: Pipeline, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    sent: list[httpx.Request] = []
    answer = hub.transport().handler

    def watch(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answer(request)

    pipeline._github._http._transport = httpx.MockTransport(watch)

    run = pipeline.start(TANAKA, DEPLOY)

    dispatch = next(request for request in sent if request.url.path.endswith("/dispatches"))
    body = json.loads(dispatch.content)
    assert body["ref"] == "main"
    assert body["inputs"]["action"] == "deploy"
    assert re.fullmatch(r"[0-9a-f]{8}", body["inputs"]["request"])
    # GitHub には、人の名前も ID も送らない。
    assert all(TANAKA.name not in request.content.decode() for request in sent)
    assert all(TANAKA.object_id not in request.content.decode() for request in sent)
    # だれが起動したかは、ポータルの記録にある。
    written = table.rows[-1]
    assert (written["Who"], written["What"]) == ("田中 恵", "deploy")
    assert written["Target"] == body["inputs"]["request"] == run.operation
    assert pipeline.runs()[0].by == "田中 恵"


def test_progress_follows_the_stacks_in_order(
    pipeline: Pipeline, repo: RepoPaths, later: Any
) -> None:
    names = _names(repo)
    run = pipeline.start(TANAKA, DEPLOY)
    assert pipeline.current() is not None

    # はじめのジョブ（何をするかを決める）が終わり、1 つ目のスタックの plan が動いている。
    later(1.5)
    first, *rest = pipeline.steps(pipeline.shown() or run)
    assert (first.name, first.state, first.phase) == (names[0], RUNNING, "plan")
    assert [step.name for step in rest] == names[1:]
    assert {step.state for step in rest} == {QUEUED}

    # 1 つ目が終わり、2 つ目の apply が動いている。
    later(4)
    first, second, *rest = pipeline.steps(pipeline.shown() or run)
    assert (first.state, second.state, second.phase) == (SUCCEEDED, RUNNING, "apply")
    assert {step.state for step in rest} == {QUEUED}

    later(3 * len(names))
    shown = pipeline.shown()
    assert shown and shown.state == SUCCEEDED and shown.action == DEPLOY
    assert {step.state for step in pipeline.steps(shown)} == {SUCCEEDED}
    assert pipeline.current() is None


def test_destroy_goes_bottom_up_and_ends_with_the_check(
    pipeline: Pipeline, repo: RepoPaths, later: Any
) -> None:
    removable = _removable(repo)
    pipeline.start(TANAKA, DESTROY, "alz")

    later(1.5)
    running = pipeline.shown()
    assert running and running.action == DESTROY
    steps = pipeline.steps(running)
    # 常設部分は削除しない。最後に、残っているものがないことを確かめる。
    assert [step.name for step in steps] == [*reversed(removable), "verify"]
    assert (steps[0].state, steps[0].phase) == (RUNNING, "plan")

    later(2 * len(removable) + 2)
    finished = pipeline.shown()
    assert finished and finished.state == SUCCEEDED
    assert {step.state for step in pipeline.steps(finished)} == {SUCCEEDED}


@pytest.mark.req("FR-CICD-09")
def test_destroy_of_everything_shows_the_stacks_that_normally_stay(
    pipeline: Pipeline, repo: RepoPaths, later: Any
) -> None:
    """「残すものも消す」を選んだ削除では、ログの書き出し先とチームも、進み具合に並ぶこと。"""
    pipeline.start(TANAKA, DESTROY, "alz", everything=True)

    # 起動した直後（ポータルが覚えているもの）と、GitHub の題から読んだもので、同じ。
    for _ in range(2):
        shown = pipeline.shown()
        assert shown and shown.action == DESTROY and shown.everything and shown.operation
        names = [step.name for step in pipeline.steps(shown)]
        assert {"entra", "log-archive"} <= set(names)
        assert "purchases" not in names
        assert set(names) - {"entra", "log-archive"} == {*_removable(repo), "verify"}
        later(1.5)


def test_second_operation_waits_for_the_first(pipeline: Pipeline, later: Any) -> None:
    pipeline.start(TANAKA, DEPLOY)

    with pytest.raises(Busy):
        pipeline.start(TANAKA, DESTROY, "alz")
    later(1)
    with pytest.raises(Busy):
        pipeline.start(TANAKA, DEPLOY)


def test_deploy_started_during_another_run_tells_what_it_waits_for(
    pipeline: Pipeline, hub: DemoGitHub, repo: RepoPaths, later: Any
) -> None:
    """main へのマージで始まった実行が動いている間に起動したデプロイは、順番を待つ。

    画面は、待っている相手と、その進み具合を見せる。先の実行が終わると、動き出す。
    """
    later(0)
    hub.busy()
    later(2.5)
    run = pipeline.start(TANAKA, DEPLOY)

    shown = pipeline.shown()
    assert shown and (shown.id, shown.state) == (run.id, QUEUED)
    ahead = pipeline.ahead(shown)
    assert ahead and (ahead.action, ahead.state) == (CHANGE, RUNNING)
    assert [step.phase for step in pipeline.steps(ahead) if step.state == RUNNING] == ["apply"]
    assert {step.state for step in pipeline.steps(shown)} == {QUEUED}

    # 先の実行（スタックごとに 3 つのジョブ）が終わると、動き出す。
    later(3 * len(_names(repo)))
    shown = pipeline.shown()
    assert shown and (shown.id, shown.state) == (run.id, RUNNING)
    assert pipeline.ahead(shown) is None


def test_failed_deploy_tells_why_and_where(
    pipeline: Pipeline, hub: DemoGitHub, repo: RepoPaths, later: Any
) -> None:
    """失敗したスタックに、パイプラインが書いた理由を出す。後ろのスタックは、実行されない。"""
    hub.deploy_fails = True
    pipeline.start(TANAKA, DEPLOY)
    later(100)

    shown = pipeline.shown()
    assert shown and shown.state == FAILED
    steps = {step.name: step for step in pipeline.steps(shown)}
    names = _names(repo)
    failed = names.index("connectivity")
    assert [steps[name].state for name in names[:failed]] == [SUCCEEDED] * failed
    assert steps["connectivity"].state == FAILED
    assert [reason.title for reason in steps["connectivity"].reasons] == [
        "connectivity の適用: Failed to create/update resource"
    ]
    assert "AnotherOperationInProgress" in steps["connectivity"].reasons[0].message
    assert {steps[name].state for name in names[failed + 1 :]} == {SKIPPED}
    # スタックのところで失敗しているので、ほかに知らせるものはない。
    assert pipeline.failures(shown) == []
    # 失敗しても、次のデプロイは始められる。
    assert pipeline.current() is None


def test_destroy_waits_for_a_vending_run(
    pipeline: Pipeline, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    """払い出しの適用と、基盤の削除が重なると、消したものが作り直されて残る。"""
    hub.vending = True
    before = len(table.rows)

    with pytest.raises(Busy, match="払い出し"):
        pipeline.start(TANAKA, DESTROY, "alz")

    # 何も起動していないし、記録も残していない。デプロイは、重なってもよい。
    assert len(table.rows) == before
    assert pipeline.current() is None
    assert pipeline.start(TANAKA, DEPLOY).action == DEPLOY


def test_run_counts_as_running_before_github_lists_it(
    github: GitHubApp, records: Records, repo: RepoPaths, hub: DemoGitHub
) -> None:
    """起動した直後は、GitHub の一覧に、まだ出てこないことがある。その間も、次を起動させない。"""
    pipeline = Pipeline(github, records, config.load_stacks(repo.config), remember=0)
    run = pipeline.start(TANAKA, DEPLOY)
    del hub.runs[0]

    current = pipeline.current()

    assert current and current.operation == run.operation and current.state == QUEUED
    assert {step.state for step in pipeline.steps(current)} == {QUEUED}
    with pytest.raises(Busy):
        pipeline.start(TANAKA, DEPLOY)


@pytest.mark.req("FR-PRT-08")
def test_nothing_starts_when_the_record_cannot_be_written(
    github: GitHubApp, repo: RepoPaths, hub: DemoGitHub
) -> None:
    refuse = httpx.MockTransport(lambda request: httpx.Response(403))
    records = Records("https://t.example", "records", DemoCredential(), transport=refuse)
    pipeline = Pipeline(github, records, config.load_stacks(repo.config), remember=0)
    before = len(hub.runs)

    with pytest.raises(RecordsError):
        pipeline.start(TANAKA, DEPLOY)

    assert len(hub.runs) == before


def test_number_on_a_run_started_elsewhere_is_not_trusted(
    pipeline: Pipeline, hub: DemoGitHub
) -> None:
    """GitHub の画面から、ポータルの番号をまねて起動しても、ポータルの記録とは結び付けない。"""
    forged = {
        "id": 2000,
        "event": "workflow_dispatch",
        "title": f"destroy {hub.FIRST_DEPLOY}",
        "at": time.time() - 3600,
        "reported": True,
        "actor": "someone",
    }
    hub.runs.insert(0, forged)

    run = pipeline.runs()[0]

    assert (run.action, run.by, run.operation) == (DESTROY, "", "")


def test_history_survives_unreadable_records(
    github: GitHubApp, repo: RepoPaths, hub: DemoGitHub
) -> None:
    refuse = httpx.MockTransport(lambda request: httpx.Response(503))
    records = Records("https://t.example", "records", DemoCredential(), transport=refuse)
    pipeline = Pipeline(github, records, config.load_stacks(repo.config), remember=0)

    runs = pipeline.runs()

    assert [run.action for run in runs] == [DAILY, CHANGE, DEPLOY]
    assert {run.by for run in runs} == {""}


def test_finishing_tells_the_portal_to_read_the_platform_again(
    github: GitHubApp, records: Records, repo: RepoPaths, later: Any
) -> None:
    told: list[bool] = []
    stacks = config.load_stacks(repo.config)
    pipeline = Pipeline(github, records, stacks, on_finish=lambda: told.append(True), remember=0)

    pipeline.start(TANAKA, DEPLOY)
    pipeline.runs()
    assert told == []

    later(100)
    pipeline.runs()
    pipeline.runs()

    assert told == [True]


# --- GitHub の実際の答えの形 ------------------------------------------------


Job = tuple[str, str, str | None]


class Canned:
    """決まった答えを返す GitHub。実環境で見た、ジョブの並びを確かめるのに使う。

    `vending` は、払い出しのパイプラインの、いちばん新しい実行と、そのジョブ。
    `drifted` は、plan のジョブのうち、差分を見つけたもの。
    """

    def __init__(
        self,
        run: dict[str, Any],
        jobs: list[Job],
        *,
        vending: tuple[dict[str, Any], list[Job]] | None = None,
        drifted: Iterable[str] = (),
    ) -> None:
        self._runs = {pipeline.WORKFLOW: [run], pipeline.VENDING: [vending[0]] if vending else []}
        self._jobs = {
            found["id"]: listed for found, listed in [(run, jobs), *filter(None, [vending])]
        }
        self._drifted = set(drifted)
        self.asked: list[str] = []
        """聞かれたこと。"""
        self.annotations: dict[int, list[dict[str, str]]] = {}
        """ジョブ（一覧での順番）に、パイプラインが書いた注釈。"""

    def status(self) -> AppStatus:
        return AppStatus(INSTALLED, "portal")

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        self.asked.append(path)
        listed = re.fullmatch(r"/actions/workflows/(.+)/runs", path)
        if listed:
            return {"workflow_runs": self._runs[listed[1]]}
        annotations = re.fullmatch(r"/check-runs/(\d+)/annotations", path)
        if annotations:
            return [
                {"annotation_level": "failure", "message": "Process completed with exit code 1."},
                *self.annotations.get(int(annotations[1]), []),
            ]
        jobs = self._jobs[int(path.split("/")[3])]
        return {
            "jobs": [
                {
                    "id": index,
                    "name": name,
                    "status": status,
                    "conclusion": conclusion,
                    "html_url": f"log/{name}",
                    "steps": [
                        {"name": "Plan", "conclusion": "success"},
                        {
                            "name": pipeline.DRIFT_STEP,
                            "conclusion": "success" if name in self._drifted else "skipped",
                        },
                    ],
                }
                for index, (name, status, conclusion) in enumerate(jobs)
            ]
        }


def _a_run(run_id: int, title: str, status: str, conclusion: str | None, at: str) -> dict[str, Any]:
    return {
        "id": run_id,
        "event": "workflow_dispatch" if pipeline._TITLE.fullmatch(title) else "push",
        "display_title": title,
        "status": status,
        "conclusion": conclusion,
        "created_at": at,
        "html_url": f"run/{run_id}",
        "triggering_actor": {"login": "portal[bot]"},
    }


def _steps(
    repo: RepoPaths,
    records: Records,
    title: str,
    status: str,
    conclusion: str | None,
    jobs: list[Job],
) -> tuple[Run, dict[str, pipeline.Step]]:
    canned: Any = Canned(_a_run(7, title, status, conclusion, "2026-12-18T06:36:34Z"), jobs)
    made = Pipeline(canned, records, config.load_stacks(repo.config), remember=0)
    shown = made.shown()
    assert shown
    return shown, {step.name: step for step in made.steps(shown)}


DONE, OK, SKIP = "completed", "success", "skipped"


def test_failed_destroy_shows_where_it_stopped(repo: RepoPaths, records: Records) -> None:
    """削除は終わったが、最後の確認が失敗した実行（実環境で見た並び）。"""
    jobs: list[tuple[str, str, str | None]] = [
        ("Settings", DONE, OK),
        ("destroy landing-zones (sales-portal) / Plan", DONE, OK),
        # 削除の実行にも、デプロイのジョブが「飛ばした」として並ぶ。
        ("management-groups", DONE, SKIP),
        ("policy", DONE, SKIP),
        ("landing-zones (${{ matrix.name }})", DONE, SKIP),
        ("Report", DONE, SKIP),
        ("destroy landing-zones (sales-portal) / Apply", DONE, OK),
        ("destroy landing-zones (sales-portal) / Live spec", DONE, SKIP),
        ("destroy policy / Plan", DONE, OK),
        ("destroy policy / Apply", DONE, OK),
        ("destroy policy / Live spec", DONE, SKIP),
        ("Verify nothing is left", DONE, "failure"),
    ]

    run, steps = _steps(repo, records, "destroy 0a1b2c3d", DONE, "failure", jobs)

    assert (run.action, run.state) == (DESTROY, FAILED)
    assert steps["landing-zones"].state == SUCCEEDED
    assert steps["policy"].state == SUCCEEDED
    assert (steps["verify"].state, steps["verify"].url) == (FAILED, "log/Verify nothing is left")
    # 実行が終わっているのに、ジョブのないスタックは、実行されなかった。
    assert steps["connectivity"].state == SKIPPED
    assert "bootstrap" not in steps


def test_step_between_two_jobs_is_still_running(repo: RepoPaths, records: Records) -> None:
    """plan が終わって、apply がまだ一覧に出ていない間も、そのスタックは途中。"""
    jobs: list[tuple[str, str, str | None]] = [
        ("Settings", DONE, OK),
        ("bootstrap / Plan", DONE, OK),
        ("bootstrap / Apply", DONE, SKIP),
        ("bootstrap / Live spec", DONE, OK),
        ("management-groups-canary / Plan", DONE, OK),
        ("policy-canary", "queued", None),
    ]

    _, steps = _steps(repo, records, "deploy", "in_progress", None, jobs)

    assert steps["bootstrap"].state == SUCCEEDED
    assert steps["management-groups-canary"].state == RUNNING
    assert steps["policy-canary"].state == RUNNING
    assert steps["management-groups"].state == QUEUED


def test_cancelled_and_failed_steps_point_at_their_logs(repo: RepoPaths, records: Records) -> None:
    jobs: list[tuple[str, str, str | None]] = [
        ("bootstrap / Plan", DONE, OK),
        ("bootstrap / Apply", DONE, "failure"),
        ("bootstrap / Live spec", DONE, SKIP),
        ("management-groups-canary / Plan", DONE, "cancelled"),
        ("policy-canary", DONE, SKIP),
    ]

    run, steps = _steps(repo, records, "deploy", DONE, "failure", jobs)

    assert run.state == FAILED
    assert (steps["bootstrap"].state, steps["bootstrap"].url) == (FAILED, "log/bootstrap / Apply")
    assert steps["management-groups-canary"].state == CANCELLED
    assert steps["policy-canary"].state == SKIPPED


def test_failure_outside_the_stacks_is_shown_with_its_reason(
    repo: RepoPaths, records: Records
) -> None:
    """設定の検査で落ちると、スタックは 1 つも動かない。どこで、なぜ落ちたかを、別に出す。"""
    jobs: list[tuple[str, str, str | None]] = [
        ("Settings", DONE, "failure"),
        ("bootstrap", DONE, SKIP),
        ("policy", DONE, SKIP),
        ("Report", DONE, SKIP),
    ]
    canned: Any = Canned(_a_run(7, "deploy", DONE, "failure", "2026-12-18T06:36:34Z"), jobs)
    reason = {"annotation_level": "failure", "title": "config/settings.yaml", "message": "x"}
    canned.annotations[0] = [reason, {**reason, "annotation_level": "warning"}]
    made = Pipeline(canned, records, config.load_stacks(repo.config), remember=0)

    shown = made.shown()
    assert shown and shown.state == FAILED
    assert {step.state for step in made.steps(shown)} == {SKIPPED}
    (failure,) = made.failures(shown)
    assert (failure.name, failure.url) == ("Settings", "log/Settings")
    # GitHub が必ず付ける「exit code」と、警告は、理由にしない。
    assert [(item.title, item.message) for item in failure.reasons] == [
        ("config/settings.yaml", "x")
    ]


def test_reasons_of_a_finished_job_are_read_once(repo: RepoPaths, records: Records) -> None:
    jobs: list[tuple[str, str, str | None]] = [
        ("bootstrap / Plan", DONE, OK),
        ("bootstrap / Apply", DONE, "failure"),
    ]
    canned: Any = Canned(_a_run(7, "deploy", DONE, "failure", "2026-12-18T06:36:34Z"), jobs)
    canned.annotations[1] = [{"annotation_level": "failure", "title": "t", "message": "m"}]
    made = Pipeline(canned, records, config.load_stacks(repo.config), remember=0)

    shown = made.shown()
    assert shown
    for _ in range(3):
        (step,) = [step for step in made.steps(shown) if step.state == FAILED]
        assert [(item.title, item.message) for item in step.reasons] == [("t", "m")]
        assert made.failures(shown) == []
    assert canned.asked.count("/check-runs/1/annotations") == 1


def test_run_held_for_approval_says_so(repo: RepoPaths, records: Records) -> None:
    """リポジトリの環境に承認者がいると、適用の前に、GitHub での承認を待って止まる。"""
    jobs: list[tuple[str, str, str | None]] = [
        ("Settings", DONE, OK),
        ("bootstrap / Plan", DONE, OK),
        ("bootstrap / Apply", "waiting", None),
    ]

    run, steps = _steps(repo, records, "deploy", "waiting", None, jobs)

    assert (run.state, run.approval) == (QUEUED, True)
    assert steps["bootstrap"].state == RUNNING


def test_manual_run_without_a_known_title_is_just_manual(repo: RepoPaths, records: Records) -> None:
    """題を付ける前の実行や、題を読めない実行。デプロイか削除かを、決めつけない。"""
    run = {
        "id": 7,
        "event": "workflow_dispatch",
        "display_title": "Landing zone",
        "status": DONE,
        "conclusion": OK,
        "created_at": "2026-12-18T06:36:34Z",
        "html_url": "run/7",
        "triggering_actor": {"login": "someone"},
    }
    canned: Any = Canned(run, [])
    made = Pipeline(canned, records, config.load_stacks(repo.config), remember=0)

    assert [found.action for found in made.runs()] == [MANUAL]
    assert made.shown() is None


@pytest.mark.req("FR-CICD-06")
def test_workflow_titles_its_runs_the_way_the_portal_reads_them(repo: RepoPaths) -> None:
    """ワークフローの実行の題（run-name）と入力が、ポータルの読み方と合っていること。"""
    path = repo.root / ".github" / "workflows" / pipeline.WORKFLOW
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    # YAML は、キーの on を真偽値の True として読む。
    inputs = workflow[True]["workflow_dispatch"]["inputs"]

    assert {"action", "confirm", "everything", "request"} <= set(inputs)
    assert {DEPLOY, DESTROY} <= set(inputs["action"]["options"])
    assert workflow["run-name"] == (
        "${{ inputs.action }}${{ inputs.everything && ' everything' || '' }}"
        "${{ inputs.request && format(' {0}', inputs.request) || '' }}"
    )
    for title in ("deploy 0a1b2c3d", "destroy 0a1b2c3d", "destroy everything 0a1b2c3d", "plan"):
        assert pipeline._TITLE.fullmatch(title)


# --- スタックごとの、いまの状態（構成図が使う） -----------------------------

EARLIER, NOW = "2026-12-18T01:00:00Z", "2026-12-18T06:36:34Z"


def _states(found: dict[tuple[str, str], pipeline.Activity]) -> dict[tuple[str, str], str]:
    return {target: activity.state for target, activity in found.items()}


@pytest.mark.req("FR-PRT-21")
def test_activity_follows_a_deploy_stack_by_stack(
    pipeline: Pipeline, repo: RepoPaths, later: Any
) -> None:
    first, second = _names(repo)[:2]
    # 何も動いていない。毎日の確認が、1 つのスタックに差分を見つけている。
    found, active = pipeline.activity()
    assert (_states(found), active) == ({(DRIFTED_STACK, ""): DRIFTED}, False)

    run = pipeline.start(TANAKA, DEPLOY)
    # plan の間は、まだ何も変えていない。パイプラインは動いている。
    later(1.5)
    assert pipeline.activity() == ({}, True)

    later(1)
    found, active = pipeline.activity()
    assert (_states(found), active) == ({(first, ""): DEPLOYING}, True)
    assert found[first, ""].run.id == run.id

    # 1 つ目が終わり、2 つ目の apply が動いている。
    later(3)
    assert _states(pipeline.activity()[0]) == {(second, ""): DEPLOYING}

    # 終われば、差分もなくなっている。
    later(100)
    assert pipeline.activity() == ({}, False)


@pytest.mark.req("FR-PRT-21")
def test_activity_follows_a_destroy_from_the_bottom(
    pipeline: Pipeline, repo: RepoPaths, later: Any
) -> None:
    pipeline.start(TANAKA, DESTROY)

    # 削除は、plan の間も「削除中」。払い出しのスタックは、払い出しごと。
    later(1.5)
    assert _states(pipeline.activity()[0]) == {
        ("landing-zones", name): DESTROYING for name in LANDING_ZONES
    }

    # 削除が終わったスタックには、何も起きていない（もう、ない）。
    later(3)
    assert _states(pipeline.activity()[0]) == {(_removable(repo)[-2], ""): DESTROYING}


def _activity(canned: Canned, repo: RepoPaths, records: Records) -> dict[tuple[str, str], str]:
    fake: Any = canned
    made = Pipeline(fake, records, config.load_stacks(repo.config), remember=0, activity_remember=0)
    return _states(made.activity()[0])


@pytest.mark.req("FR-PRT-21")
def test_differences_show_until_they_are_applied(repo: RepoPaths, records: Records) -> None:
    """毎日の確認（plan だけ）が、差分を見つけた。apply のジョブは、飛ばされている。"""
    daily = _a_run(7, "Landing zone", DONE, OK, NOW) | {"event": "schedule"}
    jobs: list[Job] = [
        ("management / Plan", DONE, OK),
        ("management / Apply", DONE, SKIP),
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Apply", DONE, SKIP),
        ("landing-zones (sales-portal) / Plan", DONE, OK),
    ]
    drifted = ["management / Plan", "landing-zones (sales-portal) / Plan"]

    found = _activity(Canned(daily, jobs, drifted=drifted), repo, records)

    assert found == {("management", ""): DRIFTED, ("landing-zones", "sales-portal"): DRIFTED}

    # 差分を反映し終えた実行では、差分は残っていない。反映の途中は「デプロイ中」。
    change = _a_run(8, "feat: 保存期間を延ばす", "in_progress", None, NOW)
    jobs = [
        ("management / Plan", DONE, OK),
        ("management / Apply", DONE, OK),
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Apply", "in_progress", None),
    ]
    drifted = ["management / Plan", "connectivity / Plan"]

    found = _activity(Canned(change, jobs, drifted=drifted), repo, records)

    assert found == {("connectivity", ""): DEPLOYING}


@pytest.mark.req("FR-PRT-21")
def test_detaching_is_part_of_the_connectivity_apply(repo: RepoPaths, records: Records) -> None:
    """切り離し（ADR-0047）は、connectivity の apply の前に動く。途中も失敗も、apply として出す。"""
    change = _a_run(9, "fix: free に戻す", "in_progress", None, NOW)
    jobs: list[Job] = [
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Detach (policy)", DONE, OK),
        ("connectivity / Detach (landing-zones)", "in_progress", None),
    ]

    assert _activity(Canned(change, jobs), repo, records) == {("connectivity", ""): DEPLOYING}

    # 切り離しが失敗すると、apply は飛ばされる。失敗が、飛ばした apply で隠れない。
    change = _a_run(9, "fix: free に戻す", DONE, "failure", NOW)
    jobs = [
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Detach (policy)", DONE, OK),
        ("connectivity / Detach (landing-zones)", DONE, "failure"),
        ("connectivity / Apply", DONE, SKIP),
    ]

    assert _activity(Canned(change, jobs), repo, records) == {("connectivity", ""): FAILED}


@pytest.mark.req("FR-PRT-21")
def test_failure_stays_until_a_later_run_handles_the_stack(
    repo: RepoPaths, records: Records
) -> None:
    """払い出しの適用が失敗した。そのあとの基盤の実行が扱ったスタックは、新しいほうに従う。"""
    vending = _a_run(21, "申請 #12", DONE, "failure", EARLIER)
    vending_jobs: list[Job] = [
        ("sales-portal / Plan", DONE, OK),
        ("sales-portal / Apply", DONE, "failure"),
        ("data-lab / Plan", DONE, OK),
        ("data-lab / Apply", DONE, "failure"),
    ]
    daily = _a_run(7, "Landing zone", DONE, OK, NOW) | {"event": "schedule"}
    jobs: list[Job] = [
        ("management / Plan", DONE, OK),
        ("landing-zones (sales-portal) / Plan", DONE, OK),
    ]

    found = _activity(Canned(daily, jobs, vending=(vending, vending_jobs)), repo, records)

    # sales-portal は、あとの実行で差分がなかった。data-lab は、あとの実行が扱っていない。
    assert found == {("landing-zones", "data-lab"): FAILED}

    # 順序が逆なら、新しいほう（払い出し）に従う。
    daily, vending = daily | {"created_at": EARLIER}, vending | {"created_at": NOW}
    canned = Canned(daily, jobs, vending=(vending, vending_jobs), drifted=[jobs[1][0]])

    found = _activity(canned, repo, records)

    assert found[("landing-zones", "sales-portal")] == FAILED


def test_finished_runs_are_read_once(repo: RepoPaths, records: Records) -> None:
    """構成図は、開いている間、聞き続ける。終わった実行のジョブは、もう変わらない。"""
    canned = Canned(_a_run(7, "deploy", DONE, OK, NOW), [("management / Plan", DONE, OK)])
    fake: Any = canned
    made = Pipeline(fake, records, config.load_stacks(repo.config), remember=0, activity_remember=0)

    made.activity()
    made.activity()

    assert canned.asked.count("/actions/runs/7/jobs") == 1


@pytest.mark.req("FR-PRT-21")
def test_workflows_name_jobs_and_steps_the_way_the_portal_reads_them(repo: RepoPaths) -> None:
    """「差分あり」を読むステップと、払い出しのジョブの名前が、ワークフローと合っていること。"""
    workflows = repo.root / ".github" / "workflows"
    terraform = yaml.safe_load((workflows / "terraform.yaml").read_text(encoding="utf-8"))
    plan = terraform["jobs"]["plan"]
    step = next(step for step in plan["steps"] if step["name"] == pipeline.DRIFT_STEP)
    # デプロイ済みのスタックに、差分があったときだけ動く。
    assert step["if"] == (
        "steps.plan.outputs.changes == 'true' && steps.state.outputs.deployed == 'true'"
    )
    assert set(pipeline._PHASES) == {job["name"] for job in terraform["jobs"].values()}

    vending = yaml.safe_load((workflows / pipeline.VENDING).read_text(encoding="utf-8"))
    named = [job for job in vending["jobs"].values() if job.get("name") == "${{ matrix.name }}"]
    assert len(named) == 1 and named[0]["uses"].endswith("/terraform.yaml")


def _newest(repo: RepoPaths, records: Records, *runs: dict[str, Any]) -> Pipeline:
    """`runs` は、新しい順。ジョブは、いちばん新しい実行のもの。"""
    jobs: list[Job] = [
        ("Settings", DONE, OK),
        ("bootstrap / Plan", DONE, OK),
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Apply", DONE, "failure"),
        ("Report", DONE, "failure"),
    ]
    canned: Any = Canned(runs[0], jobs)
    canned._runs[pipeline.WORKFLOW] = list(runs)
    canned.annotations[3] = [{"annotation_level": "failure", "title": "", "message": "quota"}]
    return Pipeline(canned, records, config.load_stacks(repo.config), remember=0)


def test_failed_change_or_daily_run_is_shown_with_where_and_why(
    repo: RepoPaths, records: Records
) -> None:
    """main へのマージや毎日の実行が失敗したら、どこで、なぜ落ちたかを、管理の画面に出す。"""
    deploy = _a_run(6, "deploy", DONE, OK, "2026-12-18T05:00:00Z")
    for event in ("push", "schedule"):
        failed = {**_a_run(7, "feat: x", DONE, "failure", "2026-12-18T06:36:34Z"), "event": event}
        made = _newest(repo, records, failed, deploy)

        broken = made.broken()

        assert broken and broken.id == 7
        (step,) = [step for step in made.steps(broken) if step.state == FAILED]
        assert step.name == "connectivity"
        assert [reason.message for reason in step.reasons] == ["quota"]
        assert [failure.name for failure in made.failures(broken)] == ["Report"]
        # 進み具合を見せるのは、デプロイのまま。
        shown = made.shown()
        assert shown and shown.id == 6


def test_failure_followed_by_another_run_is_not_shown_as_broken(
    repo: RepoPaths, records: Records
) -> None:
    """あとの実行が、main の内容をまとめて適用する。動いている間も、成功した後も、出さない。"""
    failed = _a_run(7, "feat: x", DONE, "failure", "2026-12-18T06:36:34Z")
    for later in (
        _a_run(8, "deploy", "in_progress", None, "2026-12-18T07:00:00Z"),
        _a_run(8, "deploy", DONE, OK, "2026-12-18T07:00:00Z"),
        _a_run(8, "feat: y", DONE, OK, "2026-12-18T07:00:00Z"),
    ):
        assert _newest(repo, records, later, failed).broken() is None


def test_failed_deploy_is_not_shown_twice(repo: RepoPaths, records: Records) -> None:
    """デプロイと削除の失敗は、進み具合のところに出ている。"""
    failed = _a_run(7, "deploy", DONE, "failure", "2026-12-18T06:36:34Z")
    assert _newest(repo, records, failed).broken() is None


def test_failed_deploy_that_a_later_run_finished_is_told_as_recovered(
    repo: RepoPaths, records: Records
) -> None:
    """失敗したデプロイの後で、マージや毎日の実行が残りを適用して成功したら、そのことを出す。

    適用した実行かは、実環境テストのジョブで見分ける。plan だけの実行（基盤がデプロイ済みと
    見えないとき）と、失敗した実行では、直ったことにしない。
    """
    failed = _a_run(7, "deploy", DONE, "failure", "2026-12-18T06:36:34Z")
    later = {**_a_run(8, "", DONE, OK, "2026-12-18T18:37:00Z"), "event": "schedule"}
    applied: list[Job] = [
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Apply", DONE, OK),
        ("connectivity / Live spec", DONE, OK),
    ]
    # 常設部分は、plan だけの実行でも、いつも適用して、実環境テストまで動く。
    planned: list[Job] = [
        ("bootstrap / Plan", DONE, OK),
        ("bootstrap / Apply", DONE, OK),
        ("bootstrap / Live spec", DONE, OK),
        ("connectivity / Plan", DONE, OK),
        ("connectivity / Apply", DONE, SKIP),
        ("connectivity / Live spec", DONE, SKIP),
    ]

    def made(newer: dict[str, Any], jobs: list[Job]) -> Pipeline:
        found = _newest(repo, records, newer, failed)
        found._github._jobs[newer["id"]] = jobs  # type: ignore[attr-defined]
        return found

    recovered = made(later, applied)
    shown = recovered.shown()
    assert shown and shown.id == 7
    by = recovered.recovered(shown)
    assert by and (by.id, by.action) == (8, DAILY)

    only_planned = made(later, planned)
    assert only_planned.recovered(shown) is None
    still_failing = made({**later, "conclusion": "failure"}, applied)
    assert still_failing.recovered(shown) is None
    # 成功したデプロイには、関係がない。
    fine = Run(7, DEPLOY, SUCCEEDED, "2026-12-18T06:36:34Z", "run/7")
    assert recovered.recovered(fine) is None
