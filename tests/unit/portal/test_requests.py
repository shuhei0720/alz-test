"""申請。記録、PR、進み具合、承認、差し戻し、取り下げ、問い合わせ。"""

from __future__ import annotations

import base64
import json
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import yaml

from alzkit import config, naming
from alzkit.arm import ArmError
from alzkit.databricks import SETUP_PENDING, SETUP_STEP
from alzportal import demo, i18n
from alzportal.addresses import Addresses
from alzportal.auth import OBJECT_ID
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import PACE, DemoGitHub, DemoVault
from alzportal.demo_insights import CUSTOM_RBAC, SHARED_KEY
from alzportal.demo_personas import BY_KEY
from alzportal.forms import Forms, Invalid
from alzportal.github import GitHubApp, GitHubError, Reason
from alzportal.records import REQUEST, Records
from alzportal.request_checks import fixed_networks, fixed_services
from alzportal.request_states import (
    ANSWERED,
    APPLY_FAILED,
    APPLYING,
    APPROVAL,
    APPROVED,
    CHECK_FAILED,
    CHECKING,
    DATABRICKS,
    DONE,
    LATE,
    NOT_SENT,
    OPEN,
    REJECTED,
    WAITING,
    WITHDRAWN,
    Check,
    Refused,
)
from alzportal.requests import Requests
from alzportal.vault import jwk

from .conftest import PORTAL_URL

SATO = BY_KEY["sato"].principal
SUZUKI = BY_KEY["suzuki"].principal
TANAKA = BY_KEY["tanaka"].principal
YAMADA = BY_KEY["yamada"].principal

REASON = "月末のバッチ処理のために、サブネットを 1 つ足したい。"
SALES_FILE = "config/landing-zones/sales-portal.yaml"
GROWN = {
    "networks": {
        "japaneast": {
            "size": 24,
            "subnets": [
                {"name": "snet-app", "size": 26},
                {"name": "snet-data", "size": 27},
                {"name": "snet-batch", "size": 27},
            ],
        }
    }
}
NEW = {
    "name": "press-site",
    "display_name": "広報サイト",
    "owner": "yamada@example.com",
    "management_group": "online",
    "subscription_id": "aaaaaaaa-0000-4000-8000-000000000009",
    "budget": 20000,
    "access": [{"principal_id": YAMADA.object_id, "principal_type": "User", "role": "owner"}],
}


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


@pytest.fixture
def later(hub: DemoGitHub) -> Any:
    """見本の GitHub の時計を、検査 1 つ分ずつ進める。"""
    now = [time.time()]
    hub.clock = lambda: now[0]

    def advance(steps: float) -> None:
        now[0] += steps * PACE

    return advance


def _grow(requests: Requests) -> str:
    return requests.submit(SATO, "network", "sales-portal", GROWN, REASON).id


def _row(table: demo.DemoTable, number: str) -> dict[str, Any]:
    """申請の記録（テーブルの行）。"""
    (row,) = [row for row in table.rows if row["RowKey"] == number]
    return row


@pytest.mark.req("FR-PRT-03")
def test_form_starts_from_the_definition_on_main(requests: Requests, hub: DemoGitHub) -> None:
    form = requests.form("network", "sales-portal")

    assert form["value"] == {"networks": LANDING_ZONES["sales-portal"]["networks"]}
    assert list(form["schema"]["properties"]) == ["networks"]
    # 新しい払い出しは、空から始める。
    assert requests.form("subscription")["value"] == {}
    with pytest.raises(Refused, match="見つかりません"):
        requests.form("network", "no-such-zone")
    with pytest.raises(Refused, match="種類"):
        requests.form("no-such-kind", "sales-portal")


@pytest.mark.req("FR-PRT-04", "FR-PRT-08", "FR-PRT-09")
def test_request_becomes_a_pull_request_that_names_nobody(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    table.rows.clear()

    found = requests.submit(SATO, "network", "sales-portal", GROWN, f"  {REASON}  ")

    # すぐに PR になっている。変わるのは、この払い出しの定義だけ。
    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == [SALES_FILE]
    assert config.parse_yaml(pull["changed"][SALES_FILE]) == {
        **LANDING_ZONES["sales-portal"],
        **GROWN,
    }
    assert pull["title"] == f"申請 {found.id}: VNet の払い出しと拡張（sales-portal）"
    # main は、承認まで変わらない。
    assert hub.definitions()["sales-portal"] == LANDING_ZONES["sales-portal"]
    # だれが、なぜ、は、ポータルの記録にだけある。
    (row,) = table.rows
    assert (row["PartitionKey"], row["RowKey"]) == (REQUEST, found.id)
    assert (row["Who"], row["WhoId"], row["Reason"]) == ("佐藤 花子", SATO.object_id, REASON)
    assert row["Pull"] == pull["number"]
    assert (found.who, found.reason, found.state) == ("佐藤 花子", REASON, CHECKING)
    assert found.display_name == "営業ポータル"
    assert [(change.label, change.after) for change in found.changes] == [
        ("ネットワーク › japaneast › サブネット", "名前: snet-batch、大きさ: 27")
    ]


@pytest.mark.req("FR-PRT-08")
def test_github_is_told_only_the_number_and_the_change(
    requests: Requests, github: GitHubApp, hub: DemoGitHub
) -> None:
    sent: list[httpx.Request] = []
    inner = hub.transport()

    def watch(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return inner.handle_request(request)

    github._http = httpx.Client(
        base_url=github._http.base_url, transport=httpx.MockTransport(watch)
    )

    found = requests.submit(SATO, "network", "sales-portal", GROWN, REASON)

    written = [request for request in sent if request.method in ("POST", "PUT", "PATCH")]
    assert len(written) >= 3
    everything = b" ".join(request.content for request in written).decode()
    (file,) = [request for request in written if request.method == "PUT"]
    everything += base64.b64decode(json.loads(file.content)["content"]).decode()
    # 定義には、責任者のメールアドレスが、はじめからある。申請者の名前と理由は、どこにも出ない。
    assert "佐藤" not in everything
    assert REASON not in everything
    assert found.id in everything
    assert f"{PORTAL_URL}/requests/{found.id}" in everything


@pytest.mark.req("FR-PRT-05", "FR-PRT-06")
def test_progress_follows_the_checks_the_approval_and_the_apply(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable, later: Any
) -> None:
    applied: list[str] = []
    hub.on_applied = lambda path, definition: applied.append(path)
    number = _grow(requests)

    checking = requests.get(SATO, number)
    assert checking is not None
    assert checking.state == CHECKING
    assert [(check.name, check.state) for check in checking.checks] == [
        ("Static checks", "running"),
        ("Plan", "running"),
    ]
    # 検査が終わるまでは、承認できない。
    with pytest.raises(Refused, match="検査に通った"):
        requests.approve(TANAKA, number)

    later(5)
    waiting = requests.get(SATO, number)
    assert waiting is not None
    assert waiting.state == WAITING
    assert {check.state for check in waiting.checks} == {"passed"}
    assert waiting.url.endswith("/pull/101")

    approved = requests.approve(TANAKA, number)
    assert (approved.state, approved.decided_by) == (APPLYING, "田中 恵")
    # 承認は、PR のマージ。main が変わり、ブランチは消える。
    assert hub.definitions()["sales-portal"]["networks"] == GROWN["networks"]
    assert hub.branches == {}
    assert applied == []

    later(5)
    done = requests.get(SATO, number)
    assert done is not None
    assert done.state == DONE
    assert applied == ["config/landing-zones/sales-portal.yaml"]
    # 終わったことは、記録に書く。次からは、GitHub に聞かない。
    assert table.rows[-1]["Result"] == DONE
    hub.installed = False
    again = requests.get(SATO, number)
    assert again is not None
    assert again.state == DONE


@pytest.mark.req("FR-PRT-05")
def test_failed_checks_cannot_be_approved(requests: Requests, hub: DemoGitHub, later: Any) -> None:
    hub.checks_fail = True
    number = _grow(requests)
    later(5)

    found = requests.get(TANAKA, number)

    assert found is not None
    assert found.state == CHECK_FAILED
    assert {check.state for check in found.checks} == {"failed"}
    with pytest.raises(Refused, match="検査に通った"):
        requests.approve(TANAKA, number)
    assert hub.definitions()["sales-portal"] == LANDING_ZONES["sales-portal"]
    # 差し戻しは、できる。
    assert requests.reject(TANAKA, number, "検査に通っていません。").state == REJECTED


@pytest.mark.req("FR-PRT-06")
def test_failed_checks_tell_why_they_failed(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """落ちた検査には、パイプラインが書いた理由を添える。

    GitHub が必ず付ける「exit code」は出さない。
    """
    hub.checks_fail = True
    number = _grow(requests)
    later(5)

    found = requests.get(SATO, number)

    assert found is not None
    checks = {check.name: check for check in found.checks}
    # 静的検査は、理由を書いていない（ログを見る）。
    assert checks["Static checks"].reasons == []
    [reason] = checks["Plan"].reasons
    assert reason.title == "landing-zones sales-portal の plan: Failed to retrieve resource"
    assert "RESPONSE 503" in reason.message


@pytest.mark.req("FR-PRT-06")
def test_failed_apply_is_shown_with_the_run(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    hub.apply_fails = True
    number = _grow(requests)
    later(5)
    requests.approve(TANAKA, number)
    later(5)

    found = requests.get(SATO, number)

    assert found is not None
    assert found.state == APPLY_FAILED
    # 開く先は、PR ではなく、失敗した実行。
    assert found.url.endswith("/actions")
    # 失敗したジョブと、パイプラインが書いた理由。
    [job] = found.checks
    assert (job.name, job.state) == ("sales-portal / Apply", "failed")
    [reason] = job.reasons
    assert reason.title == "landing-zones sales-portal の適用: Failed to create/update resource"
    assert "RESPONSE 429" in reason.message
    # GitHub でやり直しが通っても、完了になる（GitHub に聞き続けている）。
    hub.apply_fails = False
    again = requests.get(SATO, number)
    assert again is not None
    assert again.state == DONE


@pytest.mark.req("FR-PRT-06")
def test_failed_apply_can_be_retried_from_the_portal(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    number = _grow(requests)
    later(5)
    # 失敗していない申請は、やり直せない。
    with pytest.raises(Refused, match="適用が失敗した申請だけ"):
        requests.retry(TANAKA, number)
    hub.apply_fails = True
    requests.approve(TANAKA, number)
    later(5)
    found = requests.get(SATO, number)
    assert found is not None
    assert found.state == APPLY_FAILED

    retried = requests.retry(TANAKA, number)

    # 失敗したジョブのやり直しを、GitHub に頼んだ。すぐに、適用中に戻る。
    assert retried.state == APPLYING
    assert retried.checks == []
    # 続けて押しても、2 回は頼まない。
    requests.forget()
    with pytest.raises(Refused, match="適用が失敗した申請だけ"):
        requests.retry(TANAKA, number)
    later(5)
    requests.forget()
    done = requests.get(SATO, number)
    assert done is not None
    assert done.state == DONE
    assert done.checks == []


def test_failed_apply_is_done_once_the_platform_pipeline_applies_main(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """基盤のパイプライン（毎日の実行など）は、払い出しも、`main` の内容でまとめて適用する。"""
    hub.apply_fails = True
    number = _grow(requests)
    later(5)
    requests.approve(TANAKA, number)
    later(5)
    inner = hub._actions
    newer: list[dict[str, Any]] = []

    def applied_later(request: httpx.Request, path: str) -> httpx.Response:
        if path == "/workflows/landing-zone.yaml/runs" and "head_sha" not in request.url.params:
            return httpx.Response(200, json={"workflow_runs": newer})
        return inner(request, path)

    hub._actions = applied_later  # type: ignore[method-assign]

    def state() -> str:
        found = requests.get(SATO, number)
        assert found is not None
        return found.state

    assert state() == APPLY_FAILED
    run = {"id": 9, "event": "schedule", "created_at": "2099-01-01T00:00:00Z", "html_url": ""}
    newer.append({**run, "status": "in_progress", "conclusion": None})
    assert state() == APPLYING
    newer[0] = {**run, "status": "completed", "conclusion": "failure"}
    assert state() == APPLY_FAILED
    newer[0] = {**run, "status": "completed", "conclusion": "success"}
    assert state() == DONE


def test_retry_is_refused_when_github_does_not_accept_it(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    hub.apply_fails = True
    number = _grow(requests)
    later(5)
    requests.approve(TANAKA, number)
    later(5)
    inner = hub._actions

    def too_old(request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/rerun-failed-jobs"):
            return httpx.Response(403, json={"message": "This workflow run cannot be retried"})
        return inner(request, path)

    hub._actions = too_old  # type: ignore[method-assign]

    with pytest.raises(Refused, match="GitHub が、やり直しを受け付けませんでした"):
        requests.retry(TANAKA, number)

    # 失敗のまま。
    found = requests.get(SATO, number)
    assert found is not None
    assert found.state == APPLY_FAILED


def test_failed_platform_change_is_not_retried_from_the_request(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """基盤の設定は、基盤のパイプラインが、起動したコミットで適用する。古い実行をやり直すと、
    あとの変更を巻き戻しうるので、「管理」の画面から、デプロイし直す。"""
    hub.apply_fails = True
    form = requests.form("settings")["value"]
    wanted = {**form, "tags": {**form["tags"], "cost_center": "it-001"}}
    number = requests.submit(TANAKA, "settings", "", wanted, REASON).id
    later(5)
    requests.approve(TANAKA, number)
    later(5)
    found = requests.get(TANAKA, number)
    assert found is not None
    assert found.state == APPLY_FAILED

    with pytest.raises(Refused, match="適用が失敗した申請だけ"):
        requests.retry(TANAKA, number)


def _approved(requests: Requests, later: Any) -> str:
    """検査に通って、承認した、払い出しの申請の番号。"""
    number = requests.submit(SATO, "network", "sales-portal", GROWN, REASON).id
    later(5)
    requests.approve(TANAKA, number)
    return number


def _shown(requests: Requests, number: str) -> Any:
    requests.forget()
    found = requests.get(TANAKA, number)
    assert found is not None
    return found


@pytest.mark.req("FR-PRT-03")
def test_apply_held_for_approval_at_github_says_so(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """環境に承認者を設定してあると、適用の前で止まる。待っても進まないので、どこで承認するかを知らせる。"""
    number = _approved(requests, later)
    inner = hub._actions

    def held(request: httpx.Request, path: str) -> httpx.Response:
        found = inner(request, path)
        if path != "/workflows/vending.yaml/runs":
            return found
        (run,) = json.loads(found.content)["workflow_runs"]
        held_run = {**run, "status": "waiting", "conclusion": None, "html_url": "run/7"}
        return httpx.Response(200, json={"workflow_runs": [held_run]})

    hub._actions = held  # type: ignore[method-assign]

    found = _shown(requests, number)

    assert (found.state, found.stuck, found.url) == (APPLYING, APPROVAL, "run/7")
    hub._actions = inner  # type: ignore[method-assign]
    assert _shown(requests, number).stuck == ""


@pytest.mark.req("FR-VND-16", "FR-PRT-03")
def test_the_first_databricks_setup_is_shown_while_the_apply_waits_for_it(
    requests: Requests,
    hub: DemoGitHub,
    azure: DemoAzure,
    platform: Any,
    later: Any,
) -> None:
    """会社で初めての Databricks は、途中で 1 回だけ、人の設定が要る。待っているあいだと、
    待ちきれずに止まった後に、要る値を入れて、基盤管理者にだけ出すこと。"""
    wanted = {"services": {"databricks": {"shared": True, "sql_size": "2X-Small"}}}
    number = requests.submit(SATO, "databricks_service", "sales-portal", wanted, REASON).id
    later(5)
    # 承認の前から、設定が要ることを知らせる。
    found = _shown(requests, number)
    assert (found.first_databricks, found.stuck, found.databricks) == (True, "", None)
    assert not requests.get(SATO, number).first_databricks
    requests.approve(TANAKA, number)

    inner = hub._actions
    now = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
    requests._tracker._clock = now.timestamp
    step = {"name": SETUP_STEP, "status": "in_progress", "started_at": "2026-12-27T08:58:00Z"}
    run = {"status": "in_progress", "conclusion": None}

    def waiting(request: httpx.Request, path: str) -> httpx.Response:
        found = inner(request, path)
        if path == "/workflows/vending.yaml/runs":
            (made,) = json.loads(found.content)["workflow_runs"]
            return httpx.Response(200, json={"workflow_runs": [{**made, **run}]})
        if path.endswith("/jobs"):
            job = {"id": 1, "name": "sales-portal / Apply", "html_url": "job/1", "steps": [step]}
            return httpx.Response(200, json={"jobs": [{**job, **run}]})
        return found

    hub._actions = waiting  # type: ignore[method-assign]
    # ワークスペースを作っているあいだ（と、2 回目からの確かめ）は、出さない。
    assert _shown(requests, number).stuck == ""

    step["started_at"] = "2026-12-27T08:50:00Z"
    # 長くかかっていても、ワークスペースがまだなければ、値は出せない。
    found = _shown(requests, number)
    assert (found.stuck, found.databricks) == (DATABRICKS, None)
    azure.applied["sales-portal"] = wanted
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (APPLYING, DATABRICKS)
    assert found.databricks is not None
    assert found.databricks.url == "https://adb-1234567890123456.7.azuredatabricks.net"
    assert found.databricks.name == naming.cicd_identity_name(platform, "vending")
    assert OBJECT_ID.fullmatch(found.databricks.application_id)
    assert requests.get(SATO, number).databricks is None

    # 待ちきれずに止まった。理由の注釈で見分ける。
    run.update(status="completed", conclusion="failure")
    requests._tracker._failed_jobs = lambda _: [  # type: ignore[method-assign, assignment]
        Check("sales-portal / Apply", "failed", "job/1", [Reason("Databricks", SETUP_PENDING)])
    ]
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (APPLY_FAILED, DATABRICKS)
    assert found.databricks is not None
    # ほかの理由で止まったときは、出さない。
    requests._tracker._failed_jobs = lambda _: []  # type: ignore[method-assign, assignment]
    assert _shown(requests, number).stuck == ""


@pytest.mark.req("FR-PRT-03")
def test_apply_that_never_starts_is_told_and_finishes_with_the_next_platform_run(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """GitHub が、適用の実行を作らないことがある。待ち続けさせない。基盤のパイプラインの、
    あとの実行が、main の内容をまとめて適用すれば、完了になる。"""
    number = _approved(requests, later)
    inner = hub._actions
    newer: list[dict[str, Any]] = []

    def missing(request: httpx.Request, path: str) -> httpx.Response:
        if path == "/workflows/vending.yaml/runs":
            return httpx.Response(200, json={"workflow_runs": []})
        if path == "/workflows/landing-zone.yaml/runs":
            return httpx.Response(200, json={"workflow_runs": newer})
        return inner(request, path)

    hub._actions = missing  # type: ignore[method-assign]
    now = time.time()
    requests._tracker._clock = lambda: now

    # マージの直後は、まだ始まっていないだけ。
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (APPLYING, "")

    now += 16 * 60
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (APPLYING, LATE)

    run = {"id": 9, "event": "workflow_dispatch", "display_title": "deploy 1", "html_url": ""}
    run["created_at"] = "2099-01-01T00:00:00Z"
    newer.append({**run, "status": "in_progress", "conclusion": None})
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (APPLYING, "")
    newer[0] = {**run, "status": "completed", "conclusion": "success"}
    assert _shown(requests, number).state == DONE


@pytest.mark.req("FR-PRT-06")
def test_jobs_that_do_not_run_on_a_pull_request_are_not_shown_as_checks(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """PR では動かないジョブ（適用など）を、GitHub は、飛ばされた検査として返す。「合格」と
    出すと、承認の前に、適用が済んだように見える。"""
    number = _grow(requests)
    inner = hub._repo
    asked: list[dict[str, Any]] = []

    def listed(request: httpx.Request, path: str) -> httpx.Response:
        found = inner(request, path)
        if path.endswith("/check-runs"):
            asked.extend(json.loads(found.content)["check_runs"])
        return found

    hub._repo = listed  # type: ignore[method-assign]
    later(5)

    waiting = _shown(requests, number)

    assert {run["name"] for run in asked if run["conclusion"] == "skipped"} == {
        "Apply",
        "purchases (${{ matrix.name }})",
    }
    assert waiting.state == WAITING
    assert [check.name for check in waiting.checks] == ["Static checks", "Plan"]


def test_jobs_with_the_same_name_and_result_are_shown_once(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """別々のワークフローに、同じ名前のジョブがある（Settings）。同じ行を、2 つ並べない。
    失敗したものは、落ちた理由がそれぞれ違うので、どちらも出す。"""
    number = _grow(requests)
    inner = hub._repo
    twice: list[str] = ["Static checks"]

    def repeated(request: httpx.Request, path: str) -> httpx.Response:
        found = inner(request, path)
        if not path.endswith("/check-runs"):
            return found
        runs = json.loads(found.content)["check_runs"]
        again = [{**run, "id": run["id"] + 5} for run in runs if run["name"] in twice]
        return httpx.Response(200, json={"check_runs": runs + again})

    hub._repo = repeated  # type: ignore[method-assign]
    later(5)

    assert [check.name for check in _shown(requests, number).checks] == ["Static checks", "Plan"]

    hub.checks_fail = True
    failed = _shown(requests, number)
    assert failed.state == CHECK_FAILED
    assert [check.name for check in failed.checks] == ["Static checks", "Plan", "Static checks"]


def test_request_does_not_wait_for_approval_while_only_skipped_jobs_exist(
    requests: Requests, hub: DemoGitHub
) -> None:
    """飛ばされるジョブは、動くジョブより先に、結果が付く。それだけを見て、検査に通ったとしない。"""
    number = _grow(requests)
    inner = hub._repo

    def only_skipped(request: httpx.Request, path: str) -> httpx.Response:
        found = inner(request, path)
        if not path.endswith("/check-runs"):
            return found
        runs = json.loads(found.content)["check_runs"]
        skipped = [run for run in runs if run["conclusion"] == "skipped"]
        return httpx.Response(200, json={"check_runs": skipped})

    hub._repo = only_skipped  # type: ignore[method-assign]

    found = _shown(requests, number)

    assert (found.state, found.checks) == (CHECKING, [])
    with pytest.raises(Refused, match="検査に通った"):
        requests.approve(TANAKA, number)


@pytest.mark.req("FR-PRT-03")
def test_checks_that_never_start_are_told(requests: Requests, hub: DemoGitHub, later: Any) -> None:
    """Actions が止まっていると、検査は始まらない。検査中のまま、待ち続けさせない。"""
    number = requests.submit(SATO, "network", "sales-portal", GROWN, REASON).id
    inner = hub._repo

    def unchecked(request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/check-runs"):
            return httpx.Response(200, json={"check_runs": []})
        return inner(request, path)

    hub._repo = unchecked  # type: ignore[method-assign]
    now = time.time()
    requests._tracker._clock = lambda: now

    found = _shown(requests, number)
    assert (found.state, found.stuck) == (CHECKING, "")

    now += 16 * 60
    found = _shown(requests, number)
    assert (found.state, found.stuck) == (CHECKING, LATE)
    # 取り下げて、出し直せる。
    requests.withdraw(SATO, number)
    assert _shown(requests, number).state == WITHDRAWN


def test_platform_change_overtaken_by_a_later_merge_is_not_shown_as_failed(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """続けてマージすると、待っていた前の実行は、取り消される。あとの実行が、まとめて適用する。"""
    form = requests.form("settings")["value"]
    wanted = {**form, "tags": {**form["tags"], "cost_center": "it-001"}}
    number = requests.submit(TANAKA, "settings", "", wanted, REASON).id
    later(5)
    requests.approve(TANAKA, number)
    later(5)
    inner = hub._actions
    newer: list[dict[str, Any]] = []

    def overtaken(request: httpx.Request, path: str) -> httpx.Response:
        if path != "/workflows/landing-zone.yaml/runs":
            return inner(request, path)
        if request.url.params.get("head_sha"):
            (run,) = json.loads(inner(request, path).content)["workflow_runs"]
            return httpx.Response(200, json={"workflow_runs": [{**run, "conclusion": "cancelled"}]})
        return httpx.Response(200, json={"workflow_runs": newer})

    hub._actions = overtaken  # type: ignore[method-assign]

    def state() -> str:
        requests.forget()
        found = requests.get(TANAKA, number)
        assert found is not None
        return found.state

    # あとの実行がなければ、適用されていない。
    assert state() == APPLY_FAILED
    run = {"id": 9, "event": "push", "created_at": "2099-01-01T00:00:00Z", "html_url": ""}
    newer.append({**run, "status": "in_progress", "conclusion": None})
    assert state() == APPLYING
    newer[0] = {**run, "status": "completed", "conclusion": "failure"}
    assert state() == APPLY_FAILED
    # 失敗したあとに、基盤管理者が起動したデプロイが成功しても、適用されている。
    manual = {**run, "event": "workflow_dispatch", "status": "completed", "conclusion": "success"}
    for title in ("plan", "destroy", "destroy everything"):
        newer[0] = {**manual, "display_title": title}
        assert state() == APPLY_FAILED
    newer[0] = {**manual, "display_title": "deploy 0a1b2c3d", "status": "in_progress"}
    assert state() == APPLYING
    newer[0] = {**manual, "display_title": "deploy 0a1b2c3d"}
    assert state() == DONE


@pytest.mark.req("FR-PRT-05", "FR-PRT-06")
def test_rejection_keeps_the_reason_and_closes_the_pull_request(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    number = _grow(requests)
    later(5)

    with pytest.raises(Invalid):
        requests.reject(TANAKA, number, "  ")
    rejected = requests.reject(TANAKA, number, "サブネットの大きさを、見直してください。")

    assert rejected.state == REJECTED
    assert rejected.note == "サブネットの大きさを、見直してください。"
    assert rejected.decided_by == "田中 恵"
    assert hub.pulls[101]["state"] == "closed"
    assert hub.pulls[101]["merged"] is False
    assert hub.branches == {}
    assert hub.definitions()["sales-portal"] == LANDING_ZONES["sales-portal"]
    # 決まった申請は、もう動かせない。
    for decide in (
        lambda: requests.approve(TANAKA, number),
        lambda: requests.reject(TANAKA, number, "もう一度、差し戻す。"),
        lambda: requests.withdraw(SATO, number),
    ):
        with pytest.raises(Refused, match="すでに決まっています"):
            decide()


def test_only_the_requester_withdraws(requests: Requests, hub: DemoGitHub) -> None:
    number = _grow(requests)

    with pytest.raises(Refused, match="申請した人だけ"):
        requests.withdraw(TANAKA, number)
    withdrawn = requests.withdraw(SATO, number)

    assert withdrawn.state == WITHDRAWN
    assert hub.pulls[101]["state"] == "closed"
    # 取り下げたら、出し直せる。
    assert _grow(requests) != number


def test_one_request_at_a_time_for_a_landing_zone(requests: Requests, later: Any) -> None:
    number = _grow(requests)

    with pytest.raises(Refused, match="進行中の申請"):
        requests.submit(SATO, "budget", "sales-portal", {"budget": 50000}, REASON)
    # ほかの払い出しは、出せる。
    requests.submit(SUZUKI, "budget", "recruit-site", {"budget": 20000}, REASON)

    later(5)
    requests.approve(TANAKA, number)
    # 承認されたら、次を出せる（main のいまの定義から始まる）。
    following = requests.submit(SATO, "budget", "sales-portal", {"budget": 50000}, REASON)
    assert [change.label for change in following.changes] == ["月の予算"]


@pytest.mark.req("FR-PRT-07")
def test_requests_are_seen_by_their_requester_and_the_administrators(
    requests: Requests,
) -> None:
    number = _grow(requests)
    requests.submit(SUZUKI, "budget", "recruit-site", {"budget": 20000}, REASON)

    assert [found.id for found in requests.all(SATO)] == [number]
    assert len(requests.all(TANAKA)) == 2
    assert requests.all(YAMADA) == []
    assert requests.get(SUZUKI, number) is None
    assert requests.get(TANAKA, number) is not None
    assert requests.get(SATO, "../../etc") is None
    # 一覧には、変わるところと検査を入れない（開いたときに読む）。
    assert requests.all(SATO)[0].changes == []


def test_requests_are_listed_newest_first(
    github: GitHubApp, records: Records, forms: Forms
) -> None:
    now = [1_800_000_000.0]
    requests = Requests(github, records, forms, PORTAL_URL, remember=0, clock=lambda: now[0])
    first = requests.ask(SATO, "ひとつめ", "最初の問い合わせの本文です。")
    now[0] += 60
    second = requests.ask(SATO, "ふたつめ", "次の問い合わせの本文です。")

    assert [found.id for found in requests.all(SATO)] == [second.id, first.id]
    assert first.id.startswith("270115-")
    assert first.at == "2027-01-15T08:00:00+00:00"


@pytest.mark.req("FR-VND-01")
def test_new_subscription_is_a_new_file(requests: Requests, hub: DemoGitHub, later: Any) -> None:
    found = requests.submit(YAMADA, "subscription", "", NEW, REASON)

    assert (found.landing_zone, found.display_name) == ("press-site", "広報サイト")
    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == ["config/landing-zones/press-site.yaml"]
    assert "name" not in config.parse_yaml(pull["changed"]["config/landing-zones/press-site.yaml"])

    later(5)
    requests.approve(TANAKA, found.id)
    assert "press-site" in hub.definitions()
    # 同じ名前では、もう出せない。
    with pytest.raises(Invalid) as raised:
        requests.submit(YAMADA, "subscription", "", NEW, REASON)
    assert raised.value.problems == [
        {"location": "/name", "message": "同じ名前の払い出しが、すでにあります"}
    ]


@pytest.mark.req("FR-VND-01")
def test_request_without_a_subscription_creates_one(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    created = {key: value for key, value in NEW.items() if key != "subscription_id"}

    found = requests.submit(YAMADA, "subscription", "", created, REASON)

    (pull,) = hub.pulls.values()
    written = config.parse_yaml(pull["changed"]["config/landing-zones/press-site.yaml"])
    assert "subscription_id" not in written
    # 適用に長くかかることを、画面が知らせる。既存のサブスクリプションの準備は、要らない。
    assert found.creates
    later(5)
    seen = requests.get(TANAKA, found.id)
    assert seen is not None and seen.creates and seen.prepare == ""
    assert requests.approve(TANAKA, found.id).creates


def test_only_a_new_subscription_takes_long(requests: Requests) -> None:
    assert not requests.submit(YAMADA, "subscription", "", NEW, REASON).creates
    assert not requests.submit(SATO, "budget", "sales-portal", {"budget": 6000}, REASON).creates


def test_request_must_change_something_and_pass_the_checks(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    table.rows.clear()
    same = {"networks": LANDING_ZONES["sales-portal"]["networks"]}
    sales = LANDING_ZONES["sales-portal"]["networks"]["japaneast"]
    too_small = {
        "networks": {
            "japaneast": {**sales, "subnets": [*sales["subnets"], {"name": "snet-big", "size": 24}]}
        }
    }

    for value, reason, location in (
        (same, REASON, ""),
        (too_small, REASON, "/networks/japaneast/subnets"),
        (GROWN, "短い", "/reason"),
        ({"networks": {"japaneast": {"size": 99}}}, REASON, "/networks/japaneast/size"),
    ):
        with pytest.raises(Invalid) as raised:
            requests.submit(SATO, "network", "sales-portal", value, reason)
        assert [problem["location"] for problem in raised.value.problems] == [location]
    # フォームの分と、理由の分は、まとめて知らせる。
    with pytest.raises(Invalid) as raised:
        requests.submit(SATO, "budget", "sales-portal", {"budget": 0}, "")
    assert [problem["location"] for problem in raised.value.problems] == ["/budget", "/reason"]
    # 直すところがある申請は、記録にも GitHub にも残らない。
    assert table.rows == []
    assert hub.pulls == {}


@pytest.mark.req("FR-VND-04", "FR-VND-06")
def test_networks_given_out_can_grow_but_not_shrink_or_change_kind(
    requests: Requests, hub: DemoGitHub
) -> None:
    """払い出した VNet は、広げられるが、狭められない。AI ワークロード用かは、変えられない。"""
    sales = LANDING_ZONES["sales-portal"]["networks"]["japaneast"]
    for change, location, message in (
        ({"size": 25}, "/networks/japaneast/size", "払い出した VNet は、狭められません"),
        ({"size": 23, "ai": True}, "/networks/japaneast/ai", "AI ワークロード用"),
        ({"ai": True}, "/networks/japaneast/ai", "AI ワークロード用"),
    ):
        value = {"networks": {"japaneast": {**sales, **change}}}
        with pytest.raises(Invalid) as raised:
            requests.submit(SATO, "network", "sales-portal", value, REASON)
        assert [item["location"] for item in raised.value.problems] == [location]
        assert message in raised.value.problems[0]["message"]
    assert hub.pulls == {}
    # 広げるのと、新しいリージョンを AI ワークロード用にするのは、通る。
    found = requests.submit(
        SATO,
        "network",
        "sales-portal",
        {"networks": {"japaneast": {**sales, "size": 23}, "japanwest": {"size": 21, "ai": True}}},
        REASON,
    )
    (pull,) = hub.pulls.values()
    written = config.parse_yaml(pull["changed"]["config/landing-zones/sales-portal.yaml"])
    assert written["networks"]["japaneast"]["size"] == 23
    assert written["networks"]["japanwest"] == {"size": 21, "ai": True}
    assert found.landing_zone == "sales-portal"


@pytest.mark.req("FR-VND-04", "FR-PRT-28")
def test_growing_a_network_needs_room_for_what_is_added(
    requests: Requests, hub: DemoGitHub
) -> None:
    """広げる分は、Azure が同じ場所で広げるか、元の大きさにそろった範囲を足す（実環境で確認）。

    空きの合計が、足すアドレスの数より少ないか、元の大きさの空きが 1 つもなければ、PR の前に止める。
    """
    sales = LANDING_ZONES["sales-portal"]["networks"]["japaneast"]
    room = {"japaneast": {"name": "east", "available": 1024, "largest": 25}}
    requests._prechecks._room_of = lambda: room
    wanted = {"networks": {"japaneast": {**sales, "size": 23}}}

    with pytest.raises(Invalid) as caught:
        requests.submit(SATO, "network", "sales-portal", wanted, REASON)

    assert caught.value.problems == [
        {
            "location": "/networks/japaneast/size",
            "message": (
                "広げる分の空きが足りません。足すアドレスは 256 個で、/24 以上の空きが要ります。"
                "いま払い出せるのは、/25（アドレス 128 個）まで"
            ),
        }
    ]
    # /22 にすると、足すのは 768 個。空きの合計が足りない。
    room["japaneast"] = {"name": "east", "available": 512, "largest": 23}
    wanted["networks"]["japaneast"]["size"] = 22
    with pytest.raises(Invalid):
        requests.submit(SATO, "network", "sales-portal", wanted, REASON)
    assert hub.pulls == {}
    # 元の大きさ（/24）の空きがあって、合計も足りれば、通る。
    room["japaneast"] = {"name": "east", "available": 1024, "largest": 23}
    assert requests.submit(SATO, "network", "sales-portal", wanted, REASON).url


@pytest.mark.req("FR-PRT-02")
def test_retirement_is_requested_and_taken_back_with_one_switch(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """廃止は、定義に印を付ける申請。戻すときは、印を外す申請。"""
    found = requests.submit(SATO, "retire", "sales-portal", {"decommissioned": True}, REASON)

    (pull,) = hub.pulls.values()
    assert config.parse_yaml(pull["changed"][SALES_FILE]) == {
        **LANDING_ZONES["sales-portal"],
        "decommissioned": True,
    }
    assert [(change.label, change.after) for change in found.changes] == [("廃止", "する")]
    later(10)
    requests.approve(TANAKA, found.id)
    later(10)
    assert requests.get(SATO, found.id).state == DONE

    assert requests.form("retire", "sales-portal")["value"] == {"decommissioned": True}
    # 印を付けたままでは、変わるところがない。
    with pytest.raises(Invalid):
        requests.submit(SATO, "retire", "sales-portal", {"decommissioned": True}, REASON)
    back = requests.submit(SATO, "retire", "sales-portal", {}, REASON)
    assert [(change.label, change.before, change.after) for change in back.changes] == [
        ("廃止", "する", "")
    ]


def test_request_that_could_not_be_sent_is_kept_and_does_not_block(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    table.rows.clear()
    inner = hub._repo

    def broken(request: httpx.Request, path: str) -> httpx.Response:
        if path == "/pulls":
            return httpx.Response(500, json={"message": "Server Error"})
        return inner(request, path)

    hub._repo = broken  # type: ignore[method-assign]

    with pytest.raises(GitHubError):
        _grow(requests)

    (row,) = table.rows
    assert row["Decision"] == NOT_SENT
    (found,) = requests.all(SATO)
    assert found.state == NOT_SENT
    # 作りかけのブランチは、残さない。
    assert hub.branches == {}
    # 直ったら、出し直せる。
    hub._repo = inner  # type: ignore[method-assign]
    assert requests.get(SATO, _grow(requests)) is not None


def test_nothing_is_kept_when_github_cannot_be_read(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    table.rows.clear()
    hub.installed = False

    with pytest.raises(GitHubError):
        _grow(requests)

    assert table.rows == []


def test_approval_is_kept_when_only_the_answer_of_the_merge_was_lost(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable, later: Any
) -> None:
    """GitHub はマージしたのに、応答を受け取れなかった。承認を消すと、申請が宙に浮く。"""
    number = _grow(requests)
    later(5)
    inner = hub._repo

    def lost(request: httpx.Request, path: str) -> httpx.Response:
        response = inner(request, path)
        if path.endswith("/merge"):
            raise httpx.ReadTimeout("timed out", request=request)
        return response

    hub._repo = lost  # type: ignore[method-assign]

    found = requests.approve(TANAKA, number)

    assert (found.state, found.decided_by) == (APPLYING, TANAKA.name)
    assert hub.definitions()["sales-portal"]["networks"] == GROWN["networks"]


def test_approval_is_undone_when_github_did_not_merge(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    number = _grow(requests)
    later(5)
    inner = hub._repo

    def down(request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/merge"):
            raise httpx.ConnectError("refused", request=request)
        return inner(request, path)

    hub._repo = down  # type: ignore[method-assign]

    with pytest.raises(GitHubError):
        requests.approve(TANAKA, number)

    hub._repo = inner  # type: ignore[method-assign]
    found = requests.get(TANAKA, number)
    assert found is not None
    assert (found.state, found.decided_by) == (WAITING, "")
    # 直ったら、承認し直せる。
    assert requests.approve(TANAKA, number).state == APPLYING


def test_a_pull_request_merged_on_github_counts_as_approved(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable, later: Any
) -> None:
    """ポータルを通さずにマージされた申請。決定が空のままだと、次の申請を断り続ける。"""
    number = _grow(requests)
    later(5)
    (pull,) = hub.pulls.values()
    hub.files.update(pull["changed"])
    pull.update(state="closed", merged=True, at=hub.clock(), by="octocat")

    # マージ済みの申請は、差し戻せない。取り下げられない。
    with pytest.raises(Refused, match="すでに決まっています"):
        requests.reject(TANAKA, number, "ほかの変更と重なりました。")
    with pytest.raises(Refused, match="すでに決まっています"):
        requests.withdraw(SATO, number)

    found = requests.get(TANAKA, number)
    assert found is not None
    assert (found.state, found.decided_by) == (APPLYING, "octocat")
    row = _row(table, number)
    assert row["Decision"] == APPROVED and row["DecidedAt"].endswith("+00:00")
    # 台帳の履歴に出る。
    assert [item["id"] for item in requests.approved(TANAKA)["sales-portal"]] == [number]


def test_a_finished_request_without_a_decision_does_not_block_the_next_one(
    requests: Requests, table: demo.DemoTable
) -> None:
    """マージ済みなのに、決定が空で残った古い記録。適用まで済んでいれば、進行中ではない。"""
    number = _grow(requests)
    _row(table, number)["Result"] = DONE

    assert _grow(requests) != number


def test_approval_right_after_another_merge_waits_for_github(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """続けて承認すると、GitHub は、前のマージの直後だけ断る。出し直してもらわずに、待って通す。"""
    number = _grow(requests)
    later(5)
    inner = hub._repo
    refusals = [405, 405]
    waits: list[float] = []
    requests._pause = waits.append

    def busy(request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/merge") and refusals:
            return httpx.Response(refusals.pop(), json={"message": "Base branch was modified."})
        return inner(request, path)

    hub._repo = busy  # type: ignore[method-assign]

    assert requests.approve(TANAKA, number).state == APPLYING
    assert len(waits) == 2
    assert hub.definitions()["sales-portal"]["networks"] == GROWN["networks"]


@pytest.mark.parametrize("mergeable", [False, None])
def test_approval_that_cannot_merge_changes_nothing(
    requests: Requests, hub: DemoGitHub, later: Any, mergeable: bool | None
) -> None:
    number = _grow(requests)
    later(5)
    inner = hub._repo
    waits: list[float] = []
    requests._pause = waits.append

    def conflict(request: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/merge"):
            return httpx.Response(405, json={"message": "Pull Request is not mergeable"})
        response = inner(request, path)
        if re.fullmatch(r"/pulls/\d+", path):
            return httpx.Response(200, json={**response.json(), "mergeable": mergeable})
        return response

    hub._repo = conflict  # type: ignore[method-assign]

    with pytest.raises(Refused, match="マージできませんでした"):
        requests.approve(TANAKA, number)

    # 中身が重なっているなら、待たずに言う。
    assert bool(waits) == (mergeable is None)
    found = requests.get(TANAKA, number)
    assert found is not None
    assert (found.state, found.decided_by) == (WAITING, "")
    assert hub.definitions()["sales-portal"] == LANDING_ZONES["sales-portal"]
    # 差し戻して、出し直してもらえる。
    assert requests.reject(TANAKA, number, "ほかの変更と重なりました。").state == REJECTED


def test_pull_request_closed_on_github_counts_as_rejected(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    number = _grow(requests)
    hub.pulls[101]["state"] = "closed"

    found = requests.get(SATO, number)

    assert found is not None
    assert found.state == REJECTED
    assert "GitHub" in found.note
    assert table.rows[-1]["Decision"] == REJECTED
    # 次の申請を、止めない。
    assert _grow(requests) != number


@pytest.mark.req("FR-PRT-02", "FR-PRT-08")
def test_inquiry_is_kept_in_the_portal_and_answered_by_an_administrator(
    requests: Requests, hub: DemoGitHub
) -> None:
    with pytest.raises(Invalid) as raised:
        requests.ask(SATO, "あ", "短い")
    assert [problem["location"] for problem in raised.value.problems] == ["/subject", "/body"]

    asked = requests.ask(
        SATO, "ExpressRoute を使いたい", "オンプレミスとつなぐ方法を、教えてください。"
    )

    assert (asked.kind, asked.title, asked.state) == ("inquiry", "問い合わせ", OPEN)
    assert (asked.display_name, asked.landing_zone) == ("ExpressRoute を使いたい", "")
    assert asked.reason == "オンプレミスとつなぐ方法を、教えてください。"
    # GitHub には、何も出さない。
    assert hub.pulls == {} and hub.branches == {}
    # 問い合わせは、申請を止めない。承認や取り下げの相手でもない。
    _grow(requests)
    with pytest.raises(Refused):
        requests.approve(TANAKA, asked.id)
    with pytest.raises(Refused):
        requests.withdraw(SATO, asked.id)

    answered = requests.answer(TANAKA, asked.id, "接続用のサブスクリプションに、回線を用意します。")

    assert (answered.state, answered.decided_by) == (ANSWERED, "田中 恵")
    assert answered.note == "接続用のサブスクリプションに、回線を用意します。"
    seen = requests.get(SATO, asked.id)
    assert seen is not None
    assert seen.note == answered.note


@pytest.mark.req("FR-VND-06", "FR-PRT-03")
def test_network_form_does_not_let_the_kind_of_a_given_vnet_change(requests: Requests) -> None:
    """払い出した VNet の「AI ワークロード用」は、フォームで押せない。まだのリージョンは選べる。"""
    regions = requests.form("network", "sales-portal")["schema"]["properties"]["networks"]

    east = regions["properties"]["japaneast"]["properties"]["ai"]
    assert east["readOnly"] is True
    assert east["description"].endswith(
        "この VNet は、普通の VNet として払い出してあるので、ここでは変えられない。"
    )
    assert "readOnly" not in regions["properties"]["japanwest"]["properties"]["ai"]
    # 新しく払い出すフォームでは、どのリージョンも選べる。
    fresh = requests.form("subscription")["schema"]["properties"]["networks"]["properties"]
    assert all("readOnly" not in region["properties"]["ai"] for region in fresh.values())


@pytest.mark.req("FR-VND-06")
def test_changing_the_kind_of_a_given_vnet_tells_what_to_do_instead() -> None:
    """種別を変えようとしたら、チェックをどうするかと、AI 用の VNet の当てを伝える。"""
    plain = {"size": 23}
    ai = {"size": 21, "ai": True}

    (alone,) = fixed_networks({"networks": {"japaneast": plain}}, {"networks": {"japaneast": ai}})
    assert alone == {
        "location": "/networks/japaneast/ai",
        "message": "japaneast の VNet は、普通の VNet として払い出してあり、"
        "AI ワークロード用には変えられません。「AI ワークロード用」のチェックを外してください。"
        "AI ワークロード用の VNet が要るときは、まだ VNet のないリージョンに足すか、"
        "新しい払い出しを申請してください",
    }
    # ほかのリージョンに AI ワークロード用の VNet があれば、そちらを案内する。
    both = {"networks": {"japaneast": plain, "japanwest": ai}}
    (other,) = fixed_networks(both, {"networks": {"japaneast": ai, "japanwest": ai}})
    assert "この払い出しでは、japanwest の VNet が AI ワークロード用です。" in other["message"]
    # AI ワークロード用から戻すときは、チェックを入れたままにしてもらう。
    (back,) = fixed_networks(both, {"networks": {"japaneast": plain, "japanwest": {"size": 21}}})
    assert back["location"] == "/networks/japanwest/ai"
    assert back["message"].endswith("「AI ワークロード用」のチェックを入れたままにしてください")


# --- アドレスの空き ---------------------------------------------------------


@pytest.mark.req("FR-PRT-28")
def test_network_form_tells_how_large_a_network_can_be_given(requests: Requests) -> None:
    regions = requests.form("network", "sales-portal")["schema"]["properties"]["networks"]

    east = regions["properties"]["japaneast"]["properties"]["size"]["description"]
    west = regions["properties"]["japanwest"]["properties"]["size"]["description"]
    assert east.endswith("いま払い出せるのは、/19（アドレス 8,192 個）まで。")
    assert west.endswith("いま払い出せるのは、/18（アドレス 16,384 個）まで。")
    # ほかの種類のフォームは、空きを読まない。
    assert "networks" not in requests.form("budget", "sales-portal")["schema"]["properties"]


@pytest.mark.req("FR-PRT-28")
def test_network_larger_than_the_free_room_is_refused_before_the_pull_request(
    requests: Requests, hub: DemoGitHub, azure: DemoAzure
) -> None:
    # japanwest の払い出し用のプールを、小さい空きしか残らないようにする。
    room = {
        "japaneast": {"name": "east", "available": 8192, "largest": 19},
        "japanwest": {"name": "west", "available": 256, "largest": 24},
    }
    requests._prechecks._room_of = lambda: room
    wanted = {"networks": {**GROWN["networks"], "japanwest": {"size": 22}}}

    with pytest.raises(Invalid) as caught:
        requests.submit(SATO, "network", "sales-portal", wanted, REASON)

    assert caught.value.problems == [
        {
            "location": "/networks/japanwest/size",
            "message": "空きが足りません。いま払い出せるのは、/24（アドレス 256 個）まで",
        }
    ]
    assert hub.pulls == {}
    # 空きに入る大きさなら、通る。大きさを変えない、もうある VNet（japaneast）は、空きと比べない。
    room["japaneast"]["largest"] = 28
    wanted["networks"]["japanwest"]["size"] = 24
    assert requests.submit(SATO, "network", "sales-portal", wanted, REASON).url


@pytest.mark.req("FR-PRT-28")
def test_request_goes_on_when_the_free_room_cannot_be_read(requests: Requests) -> None:
    def broken() -> dict[str, Any]:
        asked = httpx.Request("POST", "https://management.azure.com/x/getPoolUsage")
        raise ArmError(httpx.Response(403, json={"error": {"code": "Denied"}}, request=asked))

    requests._prechecks._room_of = broken
    wanted = {"networks": {**GROWN["networks"], "japanwest": {"size": 24}}}

    form = requests.form("network", "sales-portal")
    found = requests.submit(SATO, "network", "sales-portal", wanted, REASON)

    size = form["schema"]["properties"]["networks"]["properties"]["japanwest"]["properties"]["size"]
    assert "いま払い出せるのは" not in size["description"]
    # 空きが足りるかは、パイプラインが確かめる。
    assert found.url


# --- 基盤の設定（アドレスの予約、基盤管理者が変える設定） ---------------------

SETTINGS_FILE = "config/settings.yaml"
NAGOYA = {
    "name": "onprem-nagoya",
    "prefix": "10.20.200.0/22",
    "description": "名古屋の事業所で使っている範囲",
}
RESERVE_REASON = "名古屋の事業所とつなぐ前に、使っている範囲を空けておきたい。"


def _reserve(requests: Requests, *more: dict[str, str]) -> Any:
    """いまの予約に足して、申請する。山田さんは、サブスクリプションを持っていない。"""
    current = requests.form("reservation")["value"]["reservations"]
    wanted = {"reservations": [*current, *more]}
    return requests.submit(YAMADA, "reservation", "", wanted, RESERVE_REASON)


@pytest.mark.req("FR-PRT-28")
def test_reservation_is_a_change_to_the_platform_settings(
    requests: Requests,
    hub: DemoGitHub,
    azure: DemoAzure,
    addresses: Addresses,
    later: Any,
) -> None:
    hub.on_applied = azure.apply
    before = config.parse_yaml(hub.files[SETTINGS_FILE])

    found = _reserve(requests, NAGOYA)

    # 変わるのは、基盤の設定の、予約のところだけ。払い出しの名前は、ない。
    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == [SETTINGS_FILE]
    after = config.parse_yaml(pull["changed"][SETTINGS_FILE])
    assert after == {**before, "reservations": [*before["reservations"], NAGOYA]}
    assert list(after) == list(before)
    assert pull["title"] == f"申請 {found.id}: アドレスの予約と解放"
    assert (found.landing_zone, found.display_name) == ("", "")
    assert [(change.label, change.before, change.after) for change in found.changes] == [
        (
            "アドレスの予約",
            "",
            "名前: onprem-nagoya、範囲: 10.20.200.0/22、使いみち: 名古屋の事業所で使っている範囲",
        )
    ]

    # 適用するのは、基盤のパイプライン。終わると、IPAM に予約がある。
    later(5)
    assert requests.approve(TANAKA, found.id).state == APPLYING
    assert [row["name"] for row in addresses.view(TANAKA)["reservations"]] == ["onprem-osaka"]
    later(5)
    done = requests.get(YAMADA, found.id)
    assert done is not None
    assert done.state == DONE
    reserved = {row["name"]: row for row in addresses.view(TANAKA)["reservations"]}
    assert reserved["onprem-nagoya"]["prefixes"] == ["10.20.200.0/22"]
    assert reserved["onprem-nagoya"]["pool"] == "ipam-alz-jpw-landingzones"

    # 外すのも、同じ申請。空にすると、項目ごと消える。
    released = requests.submit(TANAKA, "reservation", "", {"reservations": []}, RESERVE_REASON)
    (_, second) = hub.pulls.values()
    assert "reservations" not in config.parse_yaml(second["changed"][SETTINGS_FILE])
    assert {change.before.split("、")[0] for change in released.changes} == {
        "名前: onprem-osaka",
        "名前: onprem-nagoya",
    }


@pytest.mark.req("FR-PRT-28")
def test_reservation_must_be_free_and_inside_a_pool(requests: Requests, hub: DemoGitHub) -> None:
    def refused(prefix: str) -> list[dict[str, str]]:
        with pytest.raises(Invalid) as caught:
            _reserve(requests, {**NAGOYA, "prefix": prefix})
        return caught.value.problems

    # 営業ポータルの VNet が使っている範囲。IPAM に聞いて、PR にする前に断る。
    (taken,) = refused("10.10.128.0/23")
    assert taken["location"] == "/reservations/1/prefix"
    assert taken["message"].startswith("この範囲は、もう使われています。")
    # ほかの予約との重なりと、基盤が管理していない範囲は、CI と同じ検証が見つける。
    (overlap,) = refused("10.10.254.0/23")
    assert overlap == {
        "location": "/reservations/1/prefix",
        "message": "予約 'onprem-osaka' の範囲と重なっています",
    }
    assert (
        "どのリージョンのアドレス空間にも収まっていません"
        in refused("192.168.0.0/24")[0]["message"]
    )
    assert hub.pulls == {}

    # IPAM を読めないときは、進める（パイプラインが確かめる）。
    def broken() -> dict[str, list[str]]:
        asked = httpx.Request("POST", "https://management.azure.com/x/getPoolUsage")
        raise ArmError(httpx.Response(403, json={"error": {"code": "Denied"}}, request=asked))

    requests._prechecks._free_of = broken
    assert _reserve(requests, {**NAGOYA, "prefix": "10.10.128.0/23"}).url


@pytest.mark.req("FR-PRT-27")
def test_settings_change_only_what_the_form_offers(requests: Requests, hub: DemoGitHub) -> None:
    before = config.parse_yaml(hub.files[SETTINGS_FILE])
    form = requests.form("settings")
    offered = [
        "regions",
        "custom_dns_suffixes",
        "budgets",
        "contacts",
        "notifications",
        "agents",
        "purchases",
        "ai_models",
        "tags",
    ]
    assert list(form["value"]) == offered
    assert list(form["schema"]["properties"]) == offered
    wanted = {
        **form["value"],
        "budgets": {**before["budgets"], "management": 4000},
        "agents": {**before["agents"], "window_yen": 200},
        "purchases": {**before["purchases"], "limit": 500000},
        "tags": {**before["tags"], "cost_center": "it-001"},
    }

    found = requests.submit(TANAKA, "settings", "", wanted, "ログの量が増えたので、予算を見直す。")

    (pull,) = hub.pulls.values()
    after = config.parse_yaml(pull["changed"][SETTINGS_FILE])
    # 種まきで決めた項目は、別のファイル（config/platform.yaml）にある。
    assert list(pull["changed"]) == [SETTINGS_FILE]
    assert list(after) == [
        "regions",
        "reservations",
        "custom_dns_suffixes",
        "budgets",
        "contacts",
        "notifications",
        "agents",
        "purchases",
        "ai_models",
        "tags",
        "profile",
        "firewall_rules",
    ]
    assert after["reservations"] == before["reservations"]
    assert after["profile"] == before["profile"]
    assert [(change.label, change.before, change.after) for change in found.changes] == [
        ("月ごとの予算 › 管理用", "3000", "4000"),
        ("エージェントの利用の上限 › 短い枠で使える量（円）", "100", "200"),
        ("予約の購入の上限 › 上限（請求の通貨）", "300000", "500000"),
        ("共通タグ › cost_center", "", "it-001"),
    ]
    # 基盤の設定は、ファイルが 1 つ。進行中の申請がある間は、次を出せない。
    with pytest.raises(Refused, match="基盤の設定には、進行中の申請があります"):
        _reserve(requests, NAGOYA)


@pytest.mark.req("FR-PRT-27", "FR-MGT-03")
def test_settings_are_checked_as_strictly_as_ci(requests: Requests, hub: DemoGitHub) -> None:
    """CI は厳しく確かめる（仮のメールアドレスは誤り）。ポータルも同じに断り、PR を作らない。"""
    current = requests.form("settings")["value"]
    contacts = {**current["contacts"], "security": ["secops@corp.example"]}

    with pytest.raises(Invalid) as caught:
        requests.submit(
            TANAKA,
            "settings",
            "",
            {**current, "contacts": contacts},
            "セキュリティの連絡先を変える。",
        )

    assert {
        "location": "/contacts/security/0",
        "message": "仮のメールアドレスです: secops@corp.example",
    } in (caught.value.problems)
    assert hub.pulls == {}


@pytest.mark.req("FR-PRT-27", "FR-MGT-02")
@pytest.mark.parametrize(("before", "after"), [(False, True), (True, True), (False, False)])
def test_composition_that_locks_the_log_archive_says_so(
    requests: Requests, hub: DemoGitHub, before: bool, after: bool
) -> None:
    """ロックは取り消せない。新しくロックすることになる申請にだけ、日数を付ける。"""
    settings = yaml.safe_load(hub.files["config/settings.yaml"])
    settings["toggles"] = {"log_immutable_export": before}
    hub.files["config/settings.yaml"] = yaml.safe_dump(settings)
    current = requests.form("toggles")["value"]
    toggles = {**current["toggles"], "log_immutable_export": after, "vm_insights": True}

    found = requests.submit(TANAKA, "toggles", "", {**current, "toggles": toggles}, REASON)

    assert found.locks == (365 if after and not before else None)


@pytest.mark.req("FR-PRT-27")
def test_regions_in_use_keep_their_names_and_addresses(requests: Requests, hub: DemoGitHub) -> None:
    current = requests.form("settings")["value"]

    def changed(region: str, **fields: str) -> dict[str, Any]:
        regions = {**current["regions"], region: {**current["regions"][region], **fields}}
        return {**current, "regions": regions}

    def refused(value: dict[str, Any]) -> list[dict[str, str]]:
        with pytest.raises(Invalid) as caught:
            requests.submit(TANAKA, "settings", "", value, "リージョンの設定を見直す。")
        return caught.value.problems

    # 主リージョンと、その短縮名は、常設部分の名前に入っている。
    (seeded,) = refused(changed("japaneast", short_name="east"))
    assert seeded["location"] == "/regions"
    assert seeded["message"].startswith("主リージョン（japaneast）と、その短縮名（jpe）は、")
    # デプロイ済みのリージョンの、アドレス空間は、変えられない。
    (in_use,) = refused(changed("japanwest", address_space="10.30.0.0/16"))
    assert in_use["location"] == "/regions/japanwest"
    assert in_use["message"].startswith("デプロイ済みのリージョンの、短縮名とアドレス空間は、")
    # CI と同じ検証も通す（重なるアドレス空間）。
    assert refused(changed("japanwest", address_space="10.10.0.0/17"))
    # 払い出しが使っているリージョンは、外すと設定の検証が断る（払い出しのファイルの名前を添える）。
    west = {name: region for name, region in current["regions"].items() if name != "japanwest"}
    assert refused({**current, "regions": west})
    # 使っていなくても、デプロイ済みの基盤からは外せない（基盤の削除が要る）。
    spare = {"short_name": "krc", "address_space": "10.40.0.0/16"}
    three = {**current, "regions": {**current["regions"], "koreacentral": spare}}
    (removed,) = requests._prechecks._in_use(three, current)
    assert removed["location"] == "/regions"
    assert removed["message"].startswith(
        "デプロイ済みの基盤からは、リージョン koreacentral を外せません"
    )
    assert hub.pulls == {}

    # 基盤がない間は、変えられる。リージョンを足すのは、デプロイ済みでもできる。
    requests._prechecks._deployed = lambda: False
    assert requests.submit(
        TANAKA,
        "settings",
        "",
        changed("japanwest", address_space="10.30.0.0/16"),
        "デプロイの前に、アドレス空間を決め直す。",
    ).url


@pytest.mark.req("FR-PRT-27")
def test_composition_writes_only_what_differs_from_the_profile(
    requests: Requests, hub: DemoGitHub
) -> None:
    form = requests.form("toggles")
    assert list(form["value"]) == ["profile", "toggles"]
    # 画面には、プロファイルの値を、すべて入れておく。
    assert form["value"]["profile"] == "free"
    assert form["value"]["toggles"]["defender_plans"] == ["resource_manager", "key_vault"]
    assert form["value"]["toggles"]["firewall"] is False
    # プロファイルを選び直したときの値。
    production = form["schema"]["properties"]["profile"]["x-presets"]["production"]["toggles"]
    assert production["log_immutable_export"] is True
    assert production["sentinel"] is True
    assert production["firewall"] is True
    assert production["vm_insights"] is True

    # 有効にできない項目は、画面で選べない。その理由も出す。
    assert production["vm_backup"] is False
    fields = form["schema"]["properties"]["toggles"]["properties"]
    assert [key for key, field in fields.items() if "x-unavailable" in field] == ["vm_backup"]

    # 画面は、しないにした項目（change_tracking）を送らない。
    toggles = {key: item for key, item in production.items() if key != "change_tracking"}
    wanted = {"profile": "production", "toggles": toggles}
    found = requests.submit(
        TANAKA, "toggles", "", wanted, "本番に近い構成で、ログの集め方を確かめる。"
    )

    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == [SETTINGS_FILE]
    after = config.parse_yaml(pull["changed"][SETTINGS_FILE])
    assert after["profile"] == "production"
    # 書くのは、production の値から変えたものだけ。
    assert after["toggles"] == {"change_tracking": False}
    # 何が変わるかは、どの値になるかで出す。
    changes = [(change.label, change.before, change.after) for change in found.changes]
    assert ("プロファイル", "free", "production") in changes
    assert ("切り替え項目 › VM Insights", "しない", "する") in changes
    assert ("切り替え項目 › Azure Firewall", "しない", "する") in changes
    assert ("切り替え項目 › Microsoft Sentinel", "しない", "する") in changes
    assert ("切り替え項目 › Traffic Analytics", "しない", "する") in changes
    assert ("切り替え項目 › 不変ストレージへのログ書き出し", "しない", "する") in changes
    # 変わらないもの（ガードレールの強制は、どちらもする）は出さない。
    assert [label for label, _, _ in changes if label.endswith("ガードレールの強制")] == []


@pytest.mark.req("FR-PRT-27")
def test_composition_refuses_no_change_and_broken_rules(requests: Requests) -> None:
    form = requests.form("toggles")
    toggles = form["value"]["toggles"]

    with pytest.raises(Invalid) as raised:
        requests.submit(
            TANAKA, "toggles", "", {"profile": "free", "toggles": toggles}, "変えずに出してみる。"
        )
    assert raised.value.problems == [
        {"location": "", "message": "いまの内容と、変わるところがありません"}
    ]

    with pytest.raises(Invalid) as raised:
        requests.submit(
            TANAKA,
            "toggles",
            "",
            {
                "profile": "free",
                "toggles": {**toggles, "log_replication": True, "vm_insights": True},
            },
            "ログを別のリージョンにも残したい。",
        )
    assert raised.value.problems == [
        {
            "location": "/toggles/log_replication",
            "message": (
                "log_replication と vm_insights は併用できません"
                "（複製先のワークスペースが VM Insights に対応していない）"
            ),
        }
    ]


@pytest.mark.req("FR-SEC-08")
def test_platform_wide_exemption_is_added_to_the_settings(
    requests: Requests, hub: DemoGitHub
) -> None:
    form = requests.form("benchmark")
    # 管理者が足したものは、まだない。基盤の設計で決めたもの（config/policy.yaml）は、出さない。
    assert form["value"] == {}
    item = form["schema"]["properties"]["benchmark_exemptions"]["items"]
    assert item["required"] == ["name", "category", "reason", "policies"]
    assert "toggle" not in item["properties"]

    wanted = {
        "benchmark_exemptions": [
            {
                "name": "storage-shared-key",
                "category": "waiver",
                "reason": "共有キーで読むツールを、すべてのシステムで使っている。",
                "policies": [SHARED_KEY],
            }
        ]
    }
    found = requests.submit(TANAKA, "benchmark", "", wanted, "全社で使うツールが共有キーを使う。")

    (pull,) = hub.pulls.values()
    assert list(pull["changed"]) == [SETTINGS_FILE]
    after = config.parse_yaml(pull["changed"][SETTINGS_FILE])
    assert after["benchmark_exemptions"] == wanted["benchmark_exemptions"]
    ((label, before, added),) = [
        (change.label, change.before, change.after) for change in found.changes
    ]
    assert (label, before) == ("基盤全体の適用除外（MCSB）", "")
    assert added.startswith("名前: storage-shared-key、区分: waiver、")


@pytest.mark.req("FR-SEC-08")
def test_platform_wide_exemption_does_not_repeat_the_designed_ones(requests: Requests) -> None:
    def refused(**fields: Any) -> list[dict[str, str]]:
        item = {
            "name": "storage-shared-key",
            "category": "waiver",
            "reason": "共有キーで読むツールを、すべてのシステムで使っている。",
            "policies": [SHARED_KEY],
            **fields,
        }
        with pytest.raises(Invalid) as raised:
            requests.submit(
                TANAKA,
                "benchmark",
                "",
                {"benchmark_exemptions": [item]},
                "基盤の全体で、まとめて除外する。",
            )
        return raised.value.problems

    # 名前とポリシーは、基盤の設計で除外したもの（config/policy.yaml）と重ねない。
    assert refused(name="custom-roles") == [
        {"location": "/benchmark_exemptions", "message": "名前 'custom-roles' が重複しています"}
    ]
    assert refused(policies=[CUSTOM_RBAC]) == [
        {
            "location": "/benchmark_exemptions",
            "message": f"ポリシー {CUSTOM_RBAC} が重複しています",
        }
    ]
    # 置く管理グループは、階層にあるもの。
    assert refused(management_groups=["sandbox-x"]) == [
        {
            "location": "/benchmark_exemptions/0/management_groups",
            "message": "管理グループ 'sandbox-x' はありません",
        }
    ]


# --- 言語（ADR-0048） ----------------------------------------------------------


def test_screen_in_english_still_gets_a_japanese_pull_request(
    requests: Requests, hub: DemoGitHub, later: Any
) -> None:
    """画面への答えは英語。PR の題と本文、コミットメッセージは、リポジトリの言語（日本語）。"""
    with i18n.using("en"):
        found = requests.submit(SATO, "network", "sales-portal", GROWN, REASON)
        with pytest.raises(Refused, match="already a request in progress for this landing zone"):
            requests.submit(SATO, "network", "sales-portal", GROWN, REASON)
        with pytest.raises(Invalid) as raised:
            requests.submit(SATO, "budget", "data-lab", {"budget": 1}, "short")
        later(5)
        approved = requests.approve(TANAKA, found.id)

    (pull,) = hub.pulls.values()
    assert pull["title"] == f"申請 {found.id}: VNet の払い出しと拡張（sales-portal）"
    assert pull["body"].startswith(
        f"ポータルの申請 `{found.id}` です。\n\n- 種類: VNet の払い出しと拡張"
    )
    assert found.title == approved.title == "VNet vending and expansion"
    (change,) = found.changes
    # 値の並べ方も、英語の区切り。
    assert "snet-batch" in change.after and ", " in change.after
    assert raised.value.problems == [
        {"location": "/reason", "message": "Write 10 to 2000 characters"}
    ]


def test_notes_written_by_the_portal_are_shown_in_the_language_of_the_screen(
    requests: Requests, hub: DemoGitHub, table: demo.DemoTable
) -> None:
    """記録には日本語で書き、見せるときに、見る人の言語にする。人が書いた理由は、そのまま。"""
    number = _grow(requests)
    hub.pulls[101]["state"] = "closed"

    with i18n.using("en"):
        english = requests.get(SATO, number)
    japanese = requests.get(SATO, number)

    assert english is not None and japanese is not None
    assert english.note == "The pull request was closed on GitHub."
    assert japanese.note == table.rows[-1]["Note"] == "GitHub の側で、PR が閉じられました。"

    other = _grow(requests)
    requests.reject(TANAKA, other, "理由を書き直してください。")
    with i18n.using("en"):
        rejected = requests.get(SATO, other)
    assert rejected is not None and rejected.note == "理由を書き直してください。"


@pytest.mark.req("FR-VND-11", "FR-VND-12")
def test_ai_service_is_not_removed_or_switched_with_a_request() -> None:
    """AI の一式を外す申請と、共有と専用を入れ替える申請は、中身が消えるので断ること。"""
    models = [{"name": "gpt-6-luna"}]
    shared = {"services": {"ai": {"shared": True, "models": models}}}
    dedicated = {"services": {"ai": {"models": models}}}

    assert fixed_services(None, shared) == []
    assert fixed_services({}, dedicated) == []
    more = {"services": {"ai": {"shared": True, "models": [*models, {"name": "gpt-6"}]}}}
    assert fixed_services(shared, more) == []
    (gone,) = fixed_services(shared, {})
    assert gone["location"] == "/services/ai"
    assert "申請では外せません" in gone["message"]
    for before, after in ((shared, dedicated), (dedicated, shared)):
        (switched,) = fixed_services(before, after)
        assert switched["location"] == "/services/ai/shared"


@pytest.mark.req("FR-VND-14", "FR-VND-15")
def test_data_is_not_removed_with_a_request() -> None:
    """データの一式やチームの場所をなくす申請は断り、大きさと時間の変更は通すこと。"""

    def zone(*teams: str, **changes: Any) -> dict[str, Any]:
        users = [{"team": team} for team in teams]
        return {"services": {"data": {"capacity": "F2", "users": users, **changes}}}

    both = zone("sales", "factory")
    assert fixed_services(both, zone("sales", "factory", "lab", capacity="F4")) == []
    assert fixed_services(both, zone("sales", "factory", hours={"start": 9, "stop": 18})) == []
    (gone,) = fixed_services(both, zone("sales"))
    assert gone["location"] == "/services/data/users"
    (removed,) = fixed_services(both, {})
    assert removed["location"] == "/services/data"
    (switched,) = fixed_services(both, {"services": {"data": {"shared": True, "capacity": "F2"}}})
    assert switched["location"] == "/services/data/shared"

    # チームの定義。
    assert fixed_services({}, {"data": True}) == []
    for after in ({}, {"data": False}):
        (stopped,) = fixed_services({"data": True}, after)
        assert stopped["location"] == "/data"
    # Databricks も同じ。
    lab = {"databricks": {"sql_size": "Small", "users": [{"team": "lab"}]}}
    (removed,) = fixed_services({"services": lab}, {})
    assert removed["location"] == "/services/databricks"
    (stopped,) = fixed_services({"databricks": True}, {})
    assert stopped["location"] == "/databricks"
    # AI をやめるのは、できる。
    assert fixed_services({"ai": {"monthly_limit_usd": 5}}, {}) == []
