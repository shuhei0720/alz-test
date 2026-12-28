"""会社の Databricks のアカウントを、使えるまで待つ処理（alzkit.databricks）。"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable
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


@pytest.mark.req("FR-VND-16")
def test_the_group_of_a_deleted_team_gives_way_to_the_new_one(
    scratch_repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """同じ名前で作り直したチームが、会社のアカウントに残った前のグループに、ぶつからない。"""
    root = config.load(scratch_repo.config).root_id
    accounts = {
        f"{root}-team-again": [{"id": "1", "externalId": "gone"}, {"id": "2", "externalId": "new"}],
        f"{root}-team-same": [{"id": "3", "externalId": "same"}],
        # だれかが Databricks の中で作った、同じ名前のグループ。
        f"{root}-team-byhand": [{"id": "4"}],
        f"{root}-team-first": [],
        # Databricks を使わないチームは、見ない。
        f"{root}-team-other": [{"id": "5", "externalId": "gone"}],
    }
    deleted: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "accounts.azuredatabricks.net"
        assert request.url.path.startswith(f"/api/2.0/accounts/{ACCOUNT}/scim/v2/Groups")
        if request.method == "DELETE":
            deleted.append(request.url.path.rsplit("/", 1)[1])
            return httpx.Response(204)
        found = re.fullmatch(r'displayName eq "(.+)"', request.url.params["filter"])
        assert found is not None
        groups = [group | {"displayName": found[1]} for group in accounts[found[1]]]
        return httpx.Response(200, json={"Resources": groups} if groups else {})

    class Graph:
        def __init__(self, credential: Credential) -> None: ...

        def __enter__(self) -> Graph:
            return self

        def __exit__(self, *exc: object) -> None: ...

        def get_or_none(self, path: str, **params: str) -> dict[str, str] | None:
            object_id = path.removeprefix("groups/")
            return None if object_id == "gone" else {"id": object_id}

    remove = databricks.remove_gone_groups
    monkeypatch.setattr(
        databricks,
        "remove_gone_groups",
        lambda *args: remove(*args, transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr("alzkit.credential.default_credential", lambda tenant: Credential())
    monkeypatch.setattr("alzkit.graph.GraphClient", Graph)
    monkeypatch.setattr(config, "read_landing_zones", lambda _: {"shop": WANTED})
    monkeypatch.setattr(
        config,
        "read_teams",
        lambda _: (
            {team: {"databricks": True} for team in ("again", "same", "byhand", "first")}
            | {"other": {}}
        ),
    )
    command = ["databricks", "remove-gone-groups", "shop", "--account", ACCOUNT]

    assert main(["--root", str(scratch_repo.root), *command]) == 0

    assert deleted == ["1"]
    assert f"{root}-team-again" in capsys.readouterr().out


def test_a_group_that_someone_else_removed_is_fine_and_a_refusal_is_not() -> None:
    def company(status: int) -> httpx.MockTransport:
        group = {"id": "1", "displayName": "alz-team-a", "externalId": "gone"}
        return httpx.MockTransport(
            lambda request: (
                httpx.Response(status, json={})
                if request.method == "DELETE"
                else httpx.Response(200, json={"Resources": [group]})
            )
        )

    def remove(status: int) -> list[str]:
        return databricks.remove_gone_groups(
            Credential(), ACCOUNT, ["alz-team-a"], lambda _: False, transport=company(status)
        )

    assert remove(404) == ["alz-team-a"]
    with pytest.raises(httpx.HTTPStatusError):
        remove(403)


def test_the_groups_wait_until_the_new_permission_reaches_everywhere() -> None:
    """許可を足した直後は、断られたり通ったりする（2026-12-28、実環境で確認）。止まらずに待つ。"""
    refusals = iter([True, True, False, True, False])
    group = {"id": "1", "displayName": "alz-team-a", "externalId": "gone"}

    def answer(request: httpx.Request) -> httpx.Response:
        if next(refusals):
            text = "Request does not meet the requirements of the account's ingress network policy."
            return httpx.Response(403, text=text)
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"Resources": [group]})

    waits: list[float] = []
    removed = databricks.remove_gone_groups(
        Credential(),
        ACCOUNT,
        ["alz-team-a"],
        lambda _: False,
        transport=httpx.MockTransport(answer),
        sleep=waits.append,
    )

    assert removed == ["alz-team-a"]
    assert waits == [databricks.POLL] * 3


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
