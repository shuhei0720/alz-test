"""会社の Databricks のアカウントを、使えるまで待つ処理（alzkit.databricks）。"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from alzkit import config, databricks
from alzkit.__main__ import main
from alzkit.databricks import Databricks, DatabricksNotReady, Workspace
from alzkit.paths import RepoPaths

HOST = "adb-1234567890123456.7.azuredatabricks.net"
ACCOUNT = "33333333-3333-3333-3333-333333333333"
WANTED = {"services": {"databricks": {"shared": True, "sql_size": "2X-Small"}}}


class Token:
    token = "token"
    expires_on = 9999999999


class Credential:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    def get_token(self, *scopes: str) -> Token:
        self.scopes += scopes
        return Token()


def _resource(kind: str, name: str, **attributes: Any) -> dict[str, Any]:
    return {
        "mode": "managed",
        "module": "module.databricks[0]",
        "type": kind,
        "name": name,
        "instances": [{"attributes": attributes}],
    }


def _state(*, attached: bool = False) -> dict[str, Any]:
    output = {"value": {"properties": {"workspaceId": "1", "workspaceUrl": HOST}}}
    found = [_resource("azapi_resource", "workspace", output=output)]
    if attached:
        found.append(_resource("databricks_workspace_network_option", "this", workspace_id=1))
    return {"resources": found}


class Company:
    """会社の Databricks。決めた回数だけ断ってから、通す。"""

    def __init__(self, *, account_refusals: int = 0, workspace_refusals: int = 0) -> None:
        self.refusals = {
            "accounts.azuredatabricks.net": account_refusals,
            HOST: workspace_refusals,
        }
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(f"{request.url.host}{request.url.path}")
        if request.url.path == "/.well-known/databricks-config":
            assert "Authorization" not in request.headers
            return httpx.Response(200, json={"account_id": ACCOUNT})
        assert request.headers["Authorization"] == "Bearer token"
        if self.refusals[request.url.host] > 0:
            self.refusals[request.url.host] -= 1
            return httpx.Response(403, json={"message": "denied by network policy"})
        return httpx.Response(200, json={})


def _client(company: Callable[[httpx.Request], httpx.Response], waits: list[float]) -> Databricks:
    return Databricks(
        Workspace(HOST),
        Credential(),
        transport=httpx.MockTransport(company),
        sleep=waits.append,
        report=lambda message: None,
    )


@pytest.mark.parametrize(
    ("definition", "state", "expected"),
    [
        ({}, {}, "none"),
        ({"services": {"data": {}}}, {}, "none"),
        (WANTED, {}, "first"),
        # ワークスペースを作ったところで止まった（人の手続きが、時間までに終わらなかった）。
        (WANTED, _state(), "first"),
        (WANTED, _state(attached=True), "ready"),
        # 外したときは、待たずに消す。最初の設定が済む前でも、同じ。
        ({}, _state(), "remove"),
        ({}, _state(attached=True), "remove"),
    ],
)
def test_step_tells_how_far_the_first_setup_went(
    definition: dict[str, Any], state: dict[str, Any], expected: str
) -> None:
    assert databricks.step(definition, state) == expected


def test_workspace_is_read_from_the_state_of_the_service_only() -> None:
    assert databricks.workspace(_state()) == Workspace(HOST)
    other = _state()
    other["resources"][0]["module"] = "module.data[0]"
    assert databricks.workspace(other) is None
    assert databricks.workspace({}) is None


@pytest.mark.req("FR-VND-02")
def test_waits_until_a_person_makes_the_pipeline_an_administrator() -> None:
    company, waits = Company(account_refusals=3), []

    assert _client(company, waits).wait_for_account() == ACCOUNT

    assert waits == [databricks.POLL] * 3
    assert company.asked[-1].endswith(f"/api/2.0/accounts/{ACCOUNT}/network-policies")


def test_goes_on_at_once_when_the_setup_is_done() -> None:
    company, waits = Company(), []
    client = _client(company, waits)

    client.wait_for_account()
    client.wait_for_workspace()

    assert waits == []


def test_gives_up_with_what_to_do() -> None:
    waits: list[float] = []
    client = _client(Company(account_refusals=10**6, workspace_refusals=10**6), waits)

    with pytest.raises(DatabricksNotReady, match=r"最初の設定.*失敗したところをやり直して"):
        client.wait_for_account()
    assert sum(waits) == 60 * 60
    with pytest.raises(DatabricksNotReady, match="失敗したところをやり直して"):
        client.wait_for_workspace()


def test_the_account_is_unknown_until_the_workspace_answers() -> None:
    client = _client(lambda request: httpx.Response(404), [])

    assert client.account_id() is None


def test_service_tag_is_written_for_every_primary_region(repo: RepoPaths) -> None:
    """ストレージの境界に書くサービスタグは、リージョンの書き方が違う。選べるリージョンの分がある。"""
    text = (repo.root / "modules" / "databricks-service" / "main.tf").read_text(encoding="utf-8")
    written = re.search(r"service_tag_regions = \{(.*?)\}", text, re.DOTALL)
    assert written is not None
    assert set(re.findall(r"(\w+)\s*=", written[1])) == set(config.VERIFIED_REGIONS)


def test_command_writes_only_the_variable_to_standard_output(
    scratch_repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """標準出力は、そのまま GITHUB_ENV に足す。進み具合は、標準エラーに書く。"""
    made: list[Databricks] = []
    company = Company(account_refusals=1)

    def connect(found: Workspace, credential: Any, *, report: Callable[[str], None]) -> Databricks:
        made.append(
            Databricks(
                found,
                credential,
                transport=httpx.MockTransport(company),
                sleep=lambda _: None,
                report=report,
            )
        )
        return made[-1]

    monkeypatch.setattr("alzkit.databricks.Databricks", connect)
    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant: Credential())
    root = ["--root", str(scratch_repo.root), "databricks"]

    def run(command: str, state: str) -> str:
        monkeypatch.setattr("sys.stdin", io.StringIO(state))
        assert main([*root, command, "sales-portal"]) == 0
        return capsys.readouterr().out

    assert run("step", "") == "none\n"
    assert run("account", "") == ""
    assert made == []
    state = json.dumps(_state())
    assert run("step", state) == "remove\n"
    assert run("account", state) == f"TF_VAR_databricks_account_id={ACCOUNT}\n"
    assert run("wait-account", state) == f"TF_VAR_databricks_account_id={ACCOUNT}\n"
    assert run("wait-workspace", state) == ""


def test_command_fails_with_the_reason_as_an_annotation(
    scratch_repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Never:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        def wait_for_account(self) -> str:
            raise DatabricksNotReady("最初の設定が、まだ終わっていません。")

    monkeypatch.setattr("alzkit.databricks.Databricks", Never)
    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant: Credential())
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_state())))

    code = main(["--root", str(scratch_repo.root), "databricks", "wait-account", "shop"])
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "::error title=shop の Databricks::最初の設定が、まだ終わっていません。" in captured.err


@pytest.mark.req("FR-VND-02")
def test_removes_only_the_network_policies_of_the_landing_zone() -> None:
    """消したワークスペースから離れるまでは、断られる。待ってやり直す。"""
    policies = ["default-policy", "shop-0a1b2c3d", "shop-extra-0a1b2c3d", "extra-shop-0a1b2c3d"]
    refusals = [400, 400, 200]
    deleted: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"network_policy_id": p} for p in policies]})
        deleted.append(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(refusals.pop(0), json={})

    waits: list[float] = []
    left = databricks.remove_policies(
        Credential(), ACCOUNT, "shop", transport=httpx.MockTransport(answer), sleep=waits.append
    )

    assert left == []
    assert deleted == ["shop-0a1b2c3d"] * 3
    assert waits == [databricks.POLL] * 2


def test_nothing_is_removed_before_the_pipeline_becomes_an_administrator() -> None:
    """会社で初めての設定の前に取り消しても、削除が失敗しない。"""
    transport = httpx.MockTransport(lambda _: httpx.Response(403, json={}))
    assert databricks.remove_policies(Credential(), ACCOUNT, "shop", transport=transport) == []


def test_a_policy_that_stays_is_reported(
    scratch_repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"network_policy_id": "shop-0a1b2c3d"}]})
        return httpx.Response(400, json={})

    waits: list[float] = []
    left = databricks.remove_policies(
        Credential(), ACCOUNT, "shop", transport=httpx.MockTransport(answer), sleep=waits.append
    )
    assert left == ["shop-0a1b2c3d"]
    assert len(waits) == databricks.REMOVAL_POLLS - 1

    monkeypatch.setattr("alzkit.databricks.remove_policies", lambda *_: left)
    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant: Credential())
    command = ["databricks", "remove-policies", "shop", "--account", ACCOUNT]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"resources": []})))
    assert main(["--root", str(scratch_repo.root), *command]) == 0
    assert "::warning::" in capsys.readouterr().out

    # 一式がまだあれば、触らない（ふつうの適用の最後にも、同じ手順が動く）。
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_state(attached=True))))
    assert main(["--root", str(scratch_repo.root), *command]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.req("FR-VND-16")
def test_what_was_only_refused_a_read_is_kept(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """作った直後の読み取りだけを断られたものは、作り直さない。削除ガードが止めるものがある。"""

    def made(kind: str, name: str, *instances: dict[str, Any]) -> dict[str, Any]:
        return _resource(kind, name) | {"instances": list(instances)}

    state = {
        "resources": [
            made(
                "databricks_catalog",
                "team",
                {"index_key": "sales", "status": "tainted"},
                {"index_key": "hr"},
            ),
            made("databricks_storage_credential", "this", {"status": "tainted"}),
            # Azure のものと、ほかのモジュールのものは、ふつうどおり作り直す。
            made("azapi_resource", "container", {"index_key": "sales", "status": "tainted"}),
            made("databricks_x", "y", {"status": "tainted"}) | {"module": "module.other"},
        ]
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(state)))

    assert main(["databricks", "tainted", "shop"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        'module.databricks[0].databricks_catalog.team["sales"]',
        "module.databricks[0].databricks_storage_credential.this",
    ]

    # ないときは、空の行も出さない（terraform untaint に、空の名前を渡さない）。
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_state(attached=True))))
    assert main(["databricks", "tainted", "shop"]) == 0
    assert capsys.readouterr().out == ""


REFUSAL = (
    "Error: cannot read sql endpoint: "
    "Request does not meet the requirements of the workspace's ingress network policy."
)


def _script(tmp_path: Path, name: str, *, refusals: int, code: int = 0, error: str = "") -> Path:
    """決めた回数だけ、通信の決まりに断られるコマンド。その後は `code` で終わる。"""
    calls = tmp_path / f"{name}.calls"
    path = tmp_path / name
    path.write_text(
        "#!/bin/sh\n"
        f"echo called >> '{calls}'\n"
        f"if [ $(wc -l < '{calls}') -le {refusals} ]; then echo \"{REFUSAL}\" >&2; exit 1; fi\n"
        f"if [ -n '{error}' ]; then echo '{error}' >&2; fi\n"
        f"exit {code}\n"
    )
    path.chmod(0o755)
    return calls


@pytest.mark.req("FR-VND-16")
def test_a_new_workspace_that_refuses_now_and_then_is_tried_again(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """一度通っても、決まりが行き渡るまでは断られることがある。続きからやり直す。"""
    first = _script(tmp_path, "apply", refusals=1)
    then = _script(tmp_path, "replan", refusals=2)
    waited: list[float] = []

    code = databricks.retry(
        [str(tmp_path / "apply")], again=[str(tmp_path / "replan")], sleep=waited.append
    )

    assert code == 0
    # 途中まで進んだ plan は使えないので、2 回目からは、作り直すほうのコマンドを動かす。
    assert first.read_text().count("called") == 1
    assert then.read_text().count("called") == 3
    assert waited == [databricks.RETRY_WAIT] * 3
    # やり直した回のエラーは、ジョブの失敗の理由（標準エラー出力）には残さない。
    out, err = capfd.readouterr()
    assert REFUSAL in out
    assert err == ""


@pytest.mark.req("FR-VND-16")
def test_any_other_failure_is_returned_at_once(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    calls = _script(tmp_path, "apply", refusals=0, code=3, error="Error: quota")

    assert main(["ci", "retry-databricks", "--", str(tmp_path / "apply"), "-out=x"]) == 3
    assert calls.read_text().count("called") == 1
    assert capfd.readouterr().err == "Error: quota\n"


@pytest.mark.req("FR-VND-16")
def test_trying_again_stops_after_an_hour(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    calls = _script(tmp_path, "apply", refusals=1000)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    assert databricks.retry([str(tmp_path / "apply")], sleep=sleep, clock=lambda: now[0]) == 1
    assert calls.read_text().count("called") == 61
    assert REFUSAL in capfd.readouterr().err
