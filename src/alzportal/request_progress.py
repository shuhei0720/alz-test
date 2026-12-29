"""申請の進み具合。保存せず、読むたびに、PR、検査、適用するパイプラインの状態から決める。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any

from alzkit.databricks import SETUP_PENDING, SETUP_STEP
from alzportal.cache import TtlCache
from alzportal.github import GitHubApp, GitHubError, Reason, failure_reasons, run_jobs
from alzportal.records import REQUEST, Records
from alzportal.request_states import (
    ANSWERED,
    APPLY_FAILED,
    APPLYING,
    APPROVAL,
    APPROVED,
    BY_KEY,
    CHECK_FAILED,
    CHECKING,
    CLOSED,
    DATABRICKS,
    DONE,
    INQUIRY,
    LATE,
    NOT_SENT,
    OPEN,
    READY,
    REJECTED,
    WAITING,
    WITHDRAWN,
    Check,
    Progress,
    is_open,
    moment,
    with_databricks,
    written,
)

log = logging.getLogger("alzportal")

VENDING = "vending.yaml"
"""払い出しの定義の変更を、適用するパイプライン。"""
PLATFORM = "landing-zone.yaml"
"""基盤の設定の変更を、適用するパイプライン。"""
_PASSED = ("success", "skipped", "neutral")
_DATABRICKS_AFTER = 3 * 60
"""設定が済んでいれば、1 分もかからない。初めてのときは、先にワークスペースを作る（2 分ほど）。"""
_LATE_AFTER = 15 * 60
"""検査は数分、適用の実行は数秒で始まる。これだけ待って始まらなければ、待っても始まらない。"""


class Tracker:
    """申請の進み具合を、GitHub に聞いて決める。

    何人が見ていても、同じ申請を聞くのは `remember` 秒に 1 回。
    """

    def __init__(
        self, github: GitHubApp, records: Records, remember: float, clock: Callable[[], float]
    ) -> None:
        self._github = github
        self._records = records
        self._clock = clock
        self._remembered = TtlCache(remember)
        # 終わった検査の、落ちた理由（変わらないので、長く覚える）。
        self._annotations = TtlCache(24 * 60 * 60)

    def forget(self) -> None:
        self._remembered.clear()

    def restarted(self, number: str, url: str) -> None:
        """適用をやり直した。GitHub が、実行を「動いている」に変えるまでの間も、適用中と見せる。"""
        self._remembered.clear()
        self._remembered.get(number, lambda: Progress(APPLYING, [], url))

    def of(self, row: dict[str, Any]) -> Progress:
        """申請の進み具合。状態、検査、GitHub のページ、進んでいない理由。"""
        if row["Kind"] == INQUIRY:
            return Progress((ANSWERED if row.get("Note") else OPEN), [], "")
        decision = row.get("Decision", "")
        url = row.get("Url", "")
        if decision in (REJECTED, WITHDRAWN, NOT_SENT):
            return Progress(decision, [], url)
        if row.get("Result") == DONE:
            return Progress(DONE, [], url)
        if BY_KEY[row["Kind"]].account:
            if row.get("Result") == APPLY_FAILED:
                return Progress(APPLY_FAILED, [], "")
            return Progress((READY if decision == APPROVED else WAITING), [], "")
        if not row.get("Pull"):
            # 記録を書いてから、PR ができるまでの間。ポータルが途中で止まると、PR はできない。
            return Progress(CHECKING, [], "", self._late(row["At"]))
        found: Progress = self._remembered.get(row["RowKey"], lambda: self._ask_github(row))
        return found

    def _late(self, since: str | None) -> str:
        """`since`（ISO 8601）から、始まらないまま、長くたっていれば `LATE`。"""
        try:
            moment = datetime.fromisoformat(since or "")
        except ValueError:
            return ""
        return LATE if self._clock() - moment.timestamp() > _LATE_AFTER else ""

    def _ask_github(self, row: dict[str, Any]) -> Progress:
        number = row["RowKey"]
        pull = self._github.request("GET", f"/pulls/{row['Pull']}")
        url = pull["html_url"]
        if pull.get("merged"):
            if not row.get("Decision"):
                # ポータルを通さずにマージされたか、マージの応答を受け取れなかった。承認として
                # 記録する（空のままだと、台帳の履歴に出ず、この対象の次の申請を断り続ける）。
                fields = {
                    "Decision": APPROVED,
                    "DecidedBy": (pull.get("merged_by") or {}).get("login", ""),
                    "DecidedAt": moment(self._clock(), pull.get("merged_at")),
                }
                self._records.merge(REQUEST, number, fields)
                row.update(fields)
            run = self.applying_run(row, pull)
            if run is not None and run["status"] != "completed":
                if run["status"] == "waiting":
                    # 環境に承認者を設定してあると、適用の前で止まる。承認するのは、実行のページ。
                    return Progress(APPLYING, [], run["html_url"], APPROVAL)
                return Progress(APPLYING, [], url, self._waits_for_databricks(row, run))
            if run is None or run["conclusion"] != "success":
                # 実行がまだない（GitHub が作らないこともある）か、成功しなかった。
                # 基盤のパイプラインの、あとの実行が、この変更も適用する。
                merged = pull.get("merged_at") or row.get("DecidedAt") or ""
                since = run or ({"id": 0, "created_at": merged} if merged else None)
                carried = self._carried(since) if since else None
                if run is None and carried != DONE:
                    return Progress(APPLYING, [], url, "" if carried else self._late(merged))
                if run is not None and carried is None:
                    failed = self._failed_jobs(run)
                    pending = any(
                        SETUP_PENDING in reason.message for job in failed for reason in job.reasons
                    )
                    return Progress(
                        APPLY_FAILED, failed, run["html_url"], DATABRICKS if pending else ""
                    )
                if carried == APPLYING:
                    return Progress(APPLYING, [], url)
            # もう変わらない。次からは、GitHub に聞かない。
            self._records.merge(REQUEST, number, {"Result": DONE, "Url": url})
            return Progress(DONE, [], url)
        if pull["state"] == "closed":
            # GitHub の側で、閉じられた。差し戻しとして記録する（次からは、GitHub に聞かない）。
            fields = {"Decision": REJECTED, "Note": written(CLOSED)}
            self._records.merge(REQUEST, number, {**fields, "Url": url})
            row.update(fields)
            return Progress(REJECTED, [], url)
        runs = self._github.request(
            "GET", f"/commits/{pull['head']['sha']}/check-runs", params={"per_page": "100"}
        )["check_runs"]
        # 飛ばされたジョブ（PR では動かない、適用や実環境の検査）は、検査に数えない。出すと、承認の
        # 前から「適用: 合格」と見える。GitHub は、名前を展開の前の形（${{ matrix.name }}）で返す。
        checks = _distinct(self._check(run) for run in runs if run["conclusion"] != "skipped")
        if any(check.state == "failed" for check in checks):
            return Progress(CHECK_FAILED, checks, url)
        if not checks:
            # 検査が、まだ始まっていない（Actions が止まっていると、始まらない）。
            return Progress(CHECKING, checks, url, self._late(pull.get("created_at") or row["At"]))
        if any(check.state == "running" for check in checks):
            return Progress(CHECKING, checks, url)
        return Progress(WAITING, checks, url)

    def _waits_for_databricks(self, row: Mapping[str, Any], run: Mapping[str, Any]) -> str:
        """適用が、会社の Databricks の最初の設定を待っていれば `DATABRICKS`。"""
        if not with_databricks(row):
            return ""
        for job in run_jobs(self._github, run["id"]):
            for step in job.get("steps") or []:
                if step["name"] == SETUP_STEP and step["status"] == "in_progress":
                    started = datetime.fromisoformat(step["started_at"]).timestamp()
                    return DATABRICKS if self._clock() - started > _DATABRICKS_AFTER else ""
        return ""

    def applying_run(
        self, row: Mapping[str, Any], pull: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """マージした申請を、適用する実行。まだなければ None。"""
        workflow = PLATFORM if BY_KEY[row["Kind"]].platform else VENDING
        runs: list[dict[str, Any]] = self._github.request(
            "GET",
            f"/actions/workflows/{workflow}/runs",
            params={"head_sha": pull["merge_commit_sha"], "event": "push"},
        )["workflow_runs"]
        return runs[0] if runs else None

    def _failed_jobs(self, run: Mapping[str, Any]) -> list[Check]:
        """失敗した適用の、失敗したジョブと、パイプラインが書いた理由。

        読めないときは、出さない（失敗した実行へのリンクは、いつも出している）。
        """
        try:
            # 終わった実行のジョブは、やり直すまで変わらない。やり直しの回ごとに覚えておく。
            jobs = self._annotations.get(
                ("jobs", run["id"], run.get("run_attempt")),
                lambda: run_jobs(self._github, run["id"]),
            )
        except GitHubError as error:
            log.warning("失敗した適用のジョブを読めませんでした: %s", error)
            return []
        return [
            Check(job["name"], "failed", job["html_url"], self._annotated(job["id"]))
            for job in jobs
            if _check_state(job) == "failed"
        ]

    def _carried(self, run: Mapping[str, Any]) -> str | None:
        """成功しなかった適用の変更が、基盤のパイプラインの、あとの実行で適用されたか（DONE）、
        されるところか（APPLYING）。どちらでもなければ None。

        基盤のパイプラインは、`main` で 1 つずつ動き、`main` の内容を、払い出しとチームも含めて、
        まとめて適用する（`_applies_main`）。あとの実行が成功していれば、この変更も入っている。
        - 基盤の設定の申請: 続けてマージすると、待っていた前の実行を、GitHub が取り消す
        - 払い出しとチームの申請: 払い出しのパイプラインが失敗しても、次の毎日の実行が適用する
        払い出しのパイプラインの、あとの実行は、見ない（その申請の対象だけを適用する）。
        """
        found = self._github.request(
            "GET",
            f"/actions/workflows/{PLATFORM}/runs",
            params={"branch": "main", "created": f">{run['created_at']}", "per_page": "30"},
        )["workflow_runs"]
        later = [
            item
            for item in found
            if _applies_main(item)
            and item["id"] != run["id"]
            and item.get("created_at", "") > run["created_at"]
        ]
        if any(item["status"] == "completed" and item["conclusion"] == "success" for item in later):
            return DONE
        if any(item["status"] != "completed" for item in later):
            return APPLYING
        return None

    def _check(self, run: dict[str, Any]) -> Check:
        state = _check_state(run)
        reasons = self._reasons(run) if state == "failed" else []
        return Check(run["name"], state, run["html_url"], reasons)

    def _reasons(self, run: dict[str, Any]) -> list[Reason]:
        """失敗した検査の、落ちた理由。パイプラインが `::error::` で書いた注釈を読む
        （.github/workflows/terraform.yaml と、alzkit validate、plan の検査）。

        終わった検査の注釈は変わらないので、検査ごとに覚えておく。読めないときは、出さない
        （検査のログへのリンクは、いつも出している）。
        """
        if not (run.get("output") or {}).get("annotations_count"):
            return []
        return self._annotated(run["id"])

    def _annotated(self, check_run_id: int) -> list[Reason]:
        try:
            reasons: list[Reason] = self._annotations.get(
                check_run_id, lambda: failure_reasons(self._github, check_run_id)
            )
        except GitHubError as error:
            log.warning("検査の注釈を読めませんでした: %s", error)
            return []
        return reasons

    def unfinished(self, row: dict[str, Any]) -> bool:
        """申請が、まだ進んでいるか。承認されたものは、適用が終わったか（ポータルの記録か GitHub）
        で見分ける。分からなければ、進行中として数える。"""
        if not is_open(row):
            return False
        if row.get("Decision") == APPROVED and row.get("Pull"):
            try:
                return self.of(row).state not in (DONE, APPLY_FAILED, REJECTED)
            except GitHubError as error:
                log.warning("申請 %s の進み具合を読めませんでした: %s", row["RowKey"], error)
        return True


def _applies_main(run: Mapping[str, Any]) -> bool:
    """基盤のパイプラインの実行が、`main` の内容を、まとめて適用するものか。

    `main` へのマージ、毎日の実行、基盤管理者が起動したデプロイ（題は、ワークフローの run-name。
    `deploy` で始まる）。plan だけの実行と削除は、適用しない（alzkit.ci.landing_zone_mode）。
    """
    if run.get("event") in ("push", "schedule"):
        return True
    title = (run.get("display_title") or "").split(" ")
    return run.get("event") == "workflow_dispatch" and title[0] == "deploy"


def _distinct(checks: Iterable[Check]) -> list[Check]:
    """同じ名前で、同じ結果の検査は、1 つにまとめる（別々のワークフローに、同じ名前のジョブが
    ある）。失敗した検査は、落ちた理由がそれぞれ違うので、まとめない。"""
    seen: set[tuple[str, str]] = set()
    kept = []
    for check in checks:
        if check.state == "failed" or (check.name, check.state) not in seen:
            kept.append(check)
        seen.add((check.name, check.state))
    return kept


def _check_state(run: Mapping[str, Any]) -> str:
    if run["status"] != "completed":
        return "running"
    return "passed" if run["conclusion"] in _PASSED else "failed"
