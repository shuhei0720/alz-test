"""基盤のパイプライン（.github/workflows/landing-zone.yaml）の起動と、進み具合。

ポータルは、Azure を変更しない（FR-PRT-13）。基盤のデプロイと削除は、GitHub のワークフローを起動し、
その進み具合を読んで見せるだけ。進み具合は保存しない。表示のたびに、GitHub に聞く。

だれが起動したかは、ポータルの記録（records.py）に書く。GitHub へは、記録と結び付けるための、
意味のない番号だけを渡す（FR-PRT-08）。番号は、ワークフローの実行の題（run-name）に出る。
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

import httpx
from azure.core.exceptions import AzureError

from alzkit.config import Stack
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.github import (
    MAX_REASONS,
    GitHubApp,
    GitHubError,
    Reason,
    failure_reasons,
    run_jobs,
)
from alzportal.i18n import t
from alzportal.records import Records, RecordsError

log = logging.getLogger("alzportal")

WORKFLOW = "landing-zone.yaml"
VENDING = "vending.yaml"
"""払い出しのパイプライン。これが動いている間は、基盤の削除を始めさせない。"""

# 実行の種類。
DEPLOY = "deploy"
DESTROY = "destroy"
PLAN = "plan"
"""差分の表示だけ（手動）。"""
CHANGE = "change"
"""main へのマージで動いた、変更の反映。"""
DAILY = "daily"
"""毎日の実行（ずれの修正と、実環境テスト）。"""
MANUAL = "manual"
"""手動。何をしたかは、題から読み取れない。"""

# 実行と、その中のスタックの状態。
QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
SKIPPED = "skipped"
ACTIVE = (QUEUED, RUNNING)

# スタックで、いま起きていること（構成図が、要素の状態にする）。
DEPLOYING = "deploying"
DESTROYING = "destroying"
DRIFTED = "drifted"
"""設定と実環境に差分があり、まだ反映されていない。"""
DRIFT_STEP = "Differences found"
"""plan のジョブの中の、デプロイ済みのスタックに差分があったときだけ動くステップの名前
（.github/workflows/terraform.yaml。テストが、一致を確かめる）。"""

VERIFY = "verify"
"""削除の最後の、残っているものがないことの確認。スタックではないが、進み具合には並べる。"""
_VERIFY_JOB = "Verify nothing is left"

# 手動で起動した実行の題。ワークフローの run-name と同じ形（テストが、一致を確かめる）。
_TITLE = re.compile(
    r"(plan|deploy|destroy)(?P<everything> everything)?(?: (?P<operation>[0-9a-f]{8}))?"
)
# ジョブの名前。「<スタック> / <段階>」「destroy <スタック> / <段階>」。
# 払い出しは「landing-zones (<名前>) / <段階>」。
# 削除の実行にも、デプロイのジョブが「飛ばした」として並ぶ。削除のジョブかどうかで、見分ける。
_JOB = re.compile(
    r"(?P<destroy>destroy )?(?P<stack>[a-z0-9-]+)(?: \((?P<item>[^)]*)\))?(?: / (?P<phase>.+))?"
)
# 切り離し（ADR-0047）は、connectivity の apply の前に動く、apply の一部。
_PHASES = {
    "Plan": "plan",
    "Detach (policy)": "apply",
    "Detach (landing-zones)": "apply",
    "Apply": "apply",
    "Live spec": "spec",
}
_VENDING_STACK = "landing-zones"
_LAST_PHASE = "spec"


class Busy(Exception):
    """いまは始められない。理由（画面に出す文）を持つ。"""


@dataclass(frozen=True)
class Run:
    id: int
    action: str
    state: str
    started: str
    """いつ始めたか（UTC）。やり直すと、やり直した時刻になる。"""
    url: str
    """GitHub での、この実行のページ。"""
    by: str = ""
    """ポータルから起動した人。ポータルの外から起動したものは、空。"""
    operation: str = ""
    """ポータルの記録と結び付ける番号。"""
    everything: bool = False
    """削除で、ふだんは残すスタックも消すか。"""
    approval: bool = False
    """GitHub の環境の承認を待って、止まっているか（環境に、承認者を設定してあるとき）。"""


@dataclass(frozen=True)
class Step:
    name: str
    """スタックの名前。または `verify`。"""
    state: str
    phase: str = ""
    """実行中のとき、いまの段階（`plan`、`apply`、`spec`）。"""
    url: str = ""
    """GitHub での、ログのページ。"""
    reasons: list[Reason] = field(default_factory=list)
    """失敗した理由。パイプラインが理由を書いていない失敗（ログを見る）は、空。"""


@dataclass(frozen=True)
class Failure:
    """スタックのジョブでないところ（設定の検査など）での失敗。進み具合の一覧には、出てこない。"""

    name: str
    """ジョブの名前。"""
    url: str
    reasons: list[Reason] = field(default_factory=list)


@dataclass(frozen=True)
class Activity:
    """スタック（払い出しは 1 件ずつ）で、いま起きていること。なければ、最後の実行で起きたこと。"""

    state: str
    """`deploying`、`destroying`、`failed`、`drifted` のどれか。"""
    run: Run
    """どの実行の話か。"""


class Pipeline:
    def __init__(
        self,
        github: GitHubApp,
        records: Records,
        stacks: Iterable[Stack],
        *,
        on_finish: Callable[[], None] = lambda: None,
        remember: float = 3,
        activity_remember: float = 10,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._github = github
        self._records = records
        self._on_finish = on_finish
        """デプロイか削除が終わったのを見つけたときに呼ぶ。基盤の状態が変わっているので、読み直させる。"""
        self._was_active = False
        # ポータルのスタックは、ポータルのパイプラインが扱う。
        self._stacks = [stack for stack in stacks if stack.layer != "portal"]
        self._clock = clock
        # 画面は、3 秒おきに聞いてくる。何人が見ていても、GitHub に聞くのは 3 秒に 1 回。
        self._remembered = TtlCache(remember)
        # 構成図は、開いている間、聞き続ける。GitHub に聞くのは 10 秒に 1 回。
        self._activity_remembered = TtlCache(activity_remember)
        self._finished_jobs: dict[int, list[dict[str, Any]]] = {}
        """終わった実行のジョブ。もう変わらないので、聞き直さない。"""
        self._reasons_remembered = TtlCache(24 * 60 * 60)
        """失敗したジョブの理由。終わったジョブの注釈は、変わらない。"""
        self._starting = threading.Lock()
        self._started: tuple[float, Run] | None = None
        """起動した直後。GitHub の一覧に出てくるまでの数秒は、これで「動いている」と答える。"""

    def forget(self) -> None:
        self._remembered.clear()
        self._activity_remembered.clear()
        self._started = None

    # --- 読む ---------------------------------------------------------------

    def runs(self) -> list[Run]:
        """`main` での実行。新しい順に 10 件。"""
        runs: list[Run] = self._remembered.get("runs", self._runs)
        return runs

    def current(self) -> Run | None:
        """いま動いている、デプロイか削除。なければ None。"""
        shown = self.shown()
        return shown if shown and shown.state in ACTIVE else None

    def shown(self) -> Run | None:
        """進み具合を見せる実行。動いているデプロイか削除。なければ、最後に終わったもの。"""
        operations = [run for run in self.runs() if run.action in (DEPLOY, DESTROY)]
        active = [run for run in operations if run.state in ACTIVE]
        return next(iter(active or operations), None)

    def broken(self) -> Run | None:
        """いちばん新しい実行が、失敗した「変更の反映」か「毎日の実行」なら、それ。なければ None。

        デプロイと削除の失敗は、`shown` が見せる。失敗のあとに始まった実行があれば、None
        （基盤のパイプラインは、`main` の内容をまとめて適用するので、その実行が直す）。
        """
        newest = next(iter(self.runs()), None)
        if newest and newest.state == FAILED and newest.action in (CHANGE, DAILY):
            return newest
        return None

    def recovered(self, run: Run) -> Run | None:
        """失敗したデプロイ `run` の後で、`main` の内容を最後まで適用した実行。なければ None。

        デプロイが、基盤がデプロイ済みと見えるところまで進んでから失敗すると、次の「変更の反映」か
        「毎日の実行」が、残りを適用する。それが成功していれば、「もう一度デプロイする」という案内は、
        もう当たらない。適用した実行かは、基盤のスタックの実環境テストのジョブで見分ける
        （plan だけの実行では、動かない）。
        """
        if run.action != DEPLOY or run.state != FAILED:
            return None
        for other in self.runs():
            if other.id == run.id:
                break
            if (
                other.action in (CHANGE, DAILY)
                and other.state == SUCCEEDED
                and self._applied(other)
            ):
                return other
        return None

    def ahead(self, run: Run) -> Run | None:
        """`run` が、順番を待っている相手。なければ None。

        基盤のパイプラインの実行は、1 つずつ動く（ワークフローの concurrency）。
        デプロイを起動しても、main へのマージや、毎日の実行が先に動いていれば、
        それが終わるまで始まらない。
        """
        if run.state != QUEUED:
            return None
        return next(
            (other for other in self.runs() if other.id != run.id and other.state == RUNNING),
            None,
        )

    def steps(self, run: Run) -> list[Step]:
        """スタックごとの進み具合。実行する順に並べる。"""
        key = ("steps", run.id, run.started, run.state)
        steps: list[Step] = self._remembered.get(key, lambda: self._steps(run))
        return steps

    def failures(self, run: Run) -> list[Failure]:
        """スタックのジョブでないところ（設定の検査など）で失敗したもの。失敗した実行だけ。"""
        if run.state != FAILED:
            return []
        key = ("failures", run.id, run.started)
        failures: list[Failure] = self._remembered.get(key, lambda: self._failures(run))
        return failures

    def activity(self) -> tuple[dict[tuple[str, str], Activity], bool]:
        """スタックごとの、いまの状態と、パイプラインが、いま動いているか。

        キーは（スタック、払い出しの名前）。払い出しでなければ、名前は空。
        基盤のパイプラインと、払い出しのパイプラインの、いちばん新しい実行から決める。
        何も起きていないスタックは、入らない。
        """
        found: tuple[dict[tuple[str, str], Activity], bool] = self._activity_remembered.get(
            "activity", self._activity
        )
        return found

    # --- 起動する -----------------------------------------------------------

    def start(
        self, who: Principal, action: str, confirm: str = "", *, everything: bool = False
    ) -> Run:
        """基盤のデプロイか削除を起動する。先に、だれが起動したかを記録する。

        `everything` は、ふだんは残すもの（ログの書き出し先、チーム）も消す削除。
        """
        if action not in (DEPLOY, DESTROY):
            raise ValueError(action)
        with self._starting:
            self._remembered.clear()
            if self.current():
                raise Busy(
                    t(
                        "基盤のデプロイか削除が、いま動いています。終わってから、試してください。",
                        "A deploy or destroy of the platform is running. Try again after it "
                        "finishes.",
                    )
                )
            if action == DESTROY and self._vending():
                # 払い出しの適用と、基盤の削除が重なると、消したものが作り直されて残る。
                raise Busy(
                    t(
                        "払い出しの適用が、いま動いています。終わってから、削除を始めてください。",
                        "Vending is being applied. Start the destroy after it finishes.",
                    )
                )
            operation = secrets.token_hex(4)
            # 記録を残せないなら、起動しない。
            self._records.add_event(who, action, operation)
            inputs = {"action": action, "confirm": confirm, "request": operation}
            if everything:
                inputs["everything"] = "true"
            answer = self._github.request(
                "POST",
                f"/actions/workflows/{WORKFLOW}/dispatches",
                json={"ref": "main", "inputs": inputs},
            )
            now = self._clock()
            run = Run(
                id=int((answer or {}).get("workflow_run_id", 0)),
                action=action,
                state=QUEUED,
                started=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                url=str((answer or {}).get("html_url", "")),
                by=who.name,
                operation=operation,
                everything=everything,
            )
            self._started = (now + 60, run)
            self._remembered.clear()
            return run

    # --- GitHub に聞く ------------------------------------------------------

    def _runs(self) -> list[Run]:
        found = self._github.request(
            "GET",
            f"/actions/workflows/{WORKFLOW}/runs",
            params={"branch": "main", "per_page": "10"},
        )
        # ポータルが付けた番号は、ポータルの App が起動した実行のものだけを信じる。
        bot = f"{self._github.status().slug}[bot]"
        runs = [_run(item, bot) for item in found["workflow_runs"]]
        if any(run.operation for run in runs):
            try:
                people = {event.target: event.who for event in self._records.events()}
            except (httpx.HTTPError, RecordsError, AzureError) as error:
                # だれが起動したかを出せないだけ。進み具合は見せる。
                log.warning("操作の記録を読めない: %r", error)
                people = {}
            runs = [replace(run, by=people.get(run.operation, "")) for run in runs]
        if self._started:
            until, started = self._started
            listed = any(run.operation == started.operation for run in runs)
            if listed or until < self._clock():
                self._started = None
            else:
                runs.insert(0, started)
        active = any(run.action in (DEPLOY, DESTROY) and run.state in ACTIVE for run in runs)
        if self._was_active and not active:
            self._on_finish()
        self._was_active = active
        return runs

    def _vending(self) -> bool:
        """払い出しのパイプラインが、`main` で動いているか。"""
        found = self._github.request(
            "GET",
            f"/actions/workflows/{VENDING}/runs",
            params={"branch": "main", "event": "push", "per_page": "10"},
        )
        return any(_state(item) in ACTIVE for item in found["workflow_runs"])

    def _jobs(self, run: Run) -> list[dict[str, Any]]:
        if not run.id:
            return []
        if run.id in self._finished_jobs:
            return self._finished_jobs[run.id]
        try:
            jobs = run_jobs(self._github, run.id)
        except GitHubError as error:
            # 起動した直後は、GitHub が、まだその実行を知らないことがある。
            if error.status != 404:
                raise
            return []
        if run.state not in ACTIVE:
            # 覚えておくのは、最近のものだけ。
            for old in sorted(self._finished_jobs)[:-20]:
                del self._finished_jobs[old]
            self._finished_jobs[run.id] = jobs
        return jobs

    def _applied(self, run: Run) -> bool:
        """この実行で、基盤のスタックの実環境テストのジョブが成功したか（適用した実行だけで、動く）。

        常設部分のスタックは、数えない。plan だけの実行でも、いつも適用して、実環境テストまで動く。
        """
        platform = {stack.name for stack in self._stacks if stack.layer != "control-plane"}
        for job in self._jobs(run):
            parsed = _JOB.fullmatch(job["name"])
            if not parsed or parsed["destroy"] or parsed["stack"] not in platform:
                continue
            if _PHASES.get(parsed["phase"] or "") == _LAST_PHASE and _state(job) == SUCCEEDED:
                return True
        return False

    def _activity(self) -> tuple[dict[tuple[str, str], Activity], bool]:
        found = self._github.request(
            "GET",
            f"/actions/workflows/{VENDING}/runs",
            params={"branch": "main", "event": "push", "per_page": "1"},
        )
        # （実行、払い出しのパイプラインか）。それぞれの、いちばん新しい実行。
        latest = [(run, False) for run in self.runs()[:1]]
        latest += [(_run(item, ""), True) for item in found["workflow_runs"]]
        result: dict[tuple[str, str], Activity] = {}
        # 古いほうから見て、新しいほうで上書きする。
        for run, vending in sorted(latest, key=lambda pair: pair[0].started):
            destroying = run.action == DESTROY
            targets: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
            for job in self._jobs(run):
                parsed = _JOB.fullmatch(job["name"])
                phase = _PHASES.get((parsed["phase"] if parsed else "") or "", "")
                if not parsed or not phase or bool(parsed["destroy"]) != destroying:
                    continue
                # 払い出しのパイプラインでは、ジョブの名前が、払い出しの名前。
                target = (
                    (_VENDING_STACK, parsed["stack"])
                    if vending
                    else (parsed["stack"], parsed["item"] or "")
                )
                by_phase = targets.setdefault(target, {})
                # 同じ段階のジョブ（切り離しと apply）は、失敗と実行中を、後のジョブで隠さない。
                if phase not in by_phase or _state(by_phase[phase]) not in (FAILED, RUNNING):
                    by_phase[phase] = job
            for target, phases in targets.items():
                state = _activity_state(phases, destroying)
                if state:
                    result[target] = Activity(state, run)
                else:
                    result.pop(target, None)
        return result, any(run.state in ACTIVE for run, _ in latest)

    def _steps(self, run: Run) -> list[Step]:
        jobs = self._jobs(run)
        destroying = run.action == DESTROY
        by_stack: dict[str, list[dict[str, Any]]] = {}
        for job in jobs:
            if job["name"] == _VERIFY_JOB:
                by_stack.setdefault(VERIFY, []).append({**job, "item": "", "phase": _LAST_PHASE})
                continue
            parsed = _JOB.fullmatch(job["name"])
            if parsed and bool(parsed["destroy"]) == destroying:
                phase = _PHASES.get(parsed["phase"] or "", "")
                by_stack.setdefault(parsed["stack"], []).append(
                    {**job, "item": parsed["item"] or "", "phase": phase}
                )
        if destroying:
            # 常設部分は削除しない。下から順に削除し、最後に、残りがないことを確かめる。
            names = [
                stack.name
                for stack in reversed(self._stacks)
                if stack.removable or (run.everything and stack.removable_on_request)
            ] + [VERIFY]
        else:
            names = [stack.name for stack in self._stacks]
        active = run.state in ACTIVE
        steps = [_step(name, by_stack.get(name, []), active) for name in names]
        return [
            replace(step, reasons=self._reasons(by_stack[step.name]))
            if step.state == FAILED
            else step
            for step in steps
        ]

    def _failures(self, run: Run) -> list[Failure]:
        destroying = run.action == DESTROY
        listed = {step.name for step in self.steps(run)}
        found = []
        for job in self._jobs(run):
            if _state(job) != FAILED or job["name"] == _VERIFY_JOB:
                continue
            parsed = _JOB.fullmatch(job["name"])
            if parsed and bool(parsed["destroy"]) == destroying and parsed["stack"] in listed:
                # スタックのジョブ。進み具合の一覧に出ている。
                continue
            found.append(Failure(job["name"], job["html_url"], self._reasons([job])))
        return found

    def _reasons(self, jobs: Iterable[dict[str, Any]]) -> list[Reason]:
        """失敗したジョブに、パイプラインが書いた理由（.github/workflows/terraform.yaml と、
        alzkit validate）。読めないときは、出さない（ログへのリンクは、いつも出している）。
        """
        reasons: list[Reason] = []
        for job in jobs:
            if _state(job) != FAILED or "id" not in job:
                continue
            try:
                reasons += self._reasons_remembered.get(
                    job["id"], lambda job=job: failure_reasons(self._github, job["id"])
                )
            except GitHubError as error:
                log.warning("ジョブの注釈を読めませんでした: %s", error)
        return reasons[:MAX_REASONS]


def _run(item: dict[str, Any], bot: str) -> Run:
    action, operation = {"push": CHANGE, "schedule": DAILY}.get(item["event"], MANUAL), ""
    everything = False
    title = _TITLE.fullmatch(item.get("display_title") or "")
    if item["event"] == "workflow_dispatch" and title:
        action = title[1]
        everything = bool(title["everything"])
        if (item.get("triggering_actor") or {}).get("login") == bot:
            operation = title["operation"] or ""
    return Run(
        id=item["id"],
        action=action,
        state=_state(item),
        started=item.get("run_started_at") or item["created_at"],
        url=item["html_url"],
        operation=operation,
        everything=everything,
        approval=item["status"] == "waiting",
    )


def _state(item: dict[str, Any]) -> str:
    """GitHub の実行やジョブの状態を、ポータルの言葉にする。"""
    if item["status"] != "completed":
        return RUNNING if item["status"] == "in_progress" else QUEUED
    known = {"success": SUCCEEDED, "skipped": SKIPPED, "cancelled": CANCELLED}
    return known.get(item["conclusion"], FAILED)


def _activity_state(phases: dict[str, dict[str, Any]], destroying: bool) -> str:
    """1 つのスタックの、段階ごとのジョブから、いま起きていることを決める。"""
    states = {phase: _state(job) for phase, job in phases.items()}
    if FAILED in states.values():
        return FAILED
    if destroying:
        return DESTROYING if RUNNING in states.values() else ""
    if states.get("apply") == RUNNING:
        return DEPLOYING
    drifted = any(
        step["name"] == DRIFT_STEP and step.get("conclusion") == "success"
        for step in phases.get("plan", {}).get("steps", [])
    )
    # 差分は、apply が終われば、なくなる。
    return DRIFTED if drifted and states.get("apply") != SUCCEEDED else ""


def _step(name: str, jobs: list[dict[str, Any]], active: bool) -> Step:
    """1 つのスタックのジョブ（plan、apply、実環境テスト。払い出しは件数分）から、状態を決める。"""
    if not jobs:
        # まだ順番が来ていない。実行が終わっているなら、手前で止まって、実行されなかった。
        return Step(name, QUEUED if active else SKIPPED)
    states = [(_state(job), job) for job in jobs]
    for wanted in (FAILED, CANCELLED, RUNNING):
        for state, job in states:
            if state == wanted:
                return Step(
                    name, wanted, job["phase"] if wanted == RUNNING else "", job["html_url"]
                )
    url = jobs[-1]["html_url"]
    if all(state == SKIPPED for state, _ in states):
        return Step(name, SKIPPED, url=url)
    # ジョブは、順番が来たものから一覧に出てくる。最後の段階が終わるまでは、途中。
    items = {job["item"] for job in jobs}
    finished = {
        job["item"]
        for state, job in states
        if job["phase"] == _LAST_PHASE and state in (SUCCEEDED, SKIPPED)
    }
    if items <= finished or not active:
        return Step(name, SUCCEEDED, url=url)
    return Step(name, RUNNING, url=url)
