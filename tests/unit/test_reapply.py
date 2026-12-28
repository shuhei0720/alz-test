"""待てば通る Terraform の失敗だけを、続きからやり直すこと（src/alzkit/reapply.py）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from alzkit import reapply
from alzkit.__main__ import main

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

    code = reapply.run(
        [str(tmp_path / "apply")], again=[str(tmp_path / "replan")], sleep=waited.append
    )

    assert code == 0
    # 途中まで進んだ plan は使えないので、2 回目からは、作り直すほうのコマンドを動かす。
    assert first.read_text().count("called") == 1
    assert then.read_text().count("called") == 3
    assert waited == [reapply.WAIT] * 3
    # やり直した回のエラーは、ジョブの失敗の理由（標準エラー出力）には残さない。
    out, err = capfd.readouterr()
    assert REFUSAL in out
    assert err == ""


def test_any_other_failure_is_returned_at_once(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    calls = _script(tmp_path, "apply", refusals=0, code=3, error="Error: quota")

    assert main(["ci", "reapply", "--", str(tmp_path / "apply"), "-out=x"]) == 3
    assert calls.read_text().count("called") == 1
    assert capfd.readouterr().err == "Error: quota\n"


@pytest.mark.req("FR-CICD-14")
def test_any_failure_is_tried_twice_more_when_asked(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """適用のジョブでは、どの失敗でも、間隔をあけて 2 回までやり直す。"""
    first = _script(tmp_path, "apply", refusals=0, code=1, error="Error: busy")
    then = _script(tmp_path, "replan", refusals=0, code=1, error="Error: still busy")
    waited: list[float] = []

    code = reapply.run(
        [str(tmp_path / "apply")],
        again=[str(tmp_path / "replan")],
        always=True,
        sleep=waited.append,
    )

    assert code == 1
    assert first.read_text().count("called") == 1
    assert then.read_text().count("called") == 2
    assert waited == list(reapply.WAITS)
    out, err = capfd.readouterr()
    assert "Error: busy" in out
    assert out.count("::warning::") == 2
    # ジョブの失敗の理由にするのは、最後の回のものだけ。
    assert err == "Error: still busy\n"


@pytest.mark.req("FR-CICD-14")
def test_a_retry_that_passes_ends_the_job_without_a_failure(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    _script(tmp_path, "apply", refusals=0, code=1, error="Error: busy")
    then = _script(tmp_path, "replan", refusals=0)

    code = reapply.run(
        [str(tmp_path / "apply")],
        again=[str(tmp_path / "replan")],
        always=True,
        sleep=lambda _: None,
    )

    assert code == 0
    assert then.read_text().count("called") == 1
    assert capfd.readouterr().err == ""


@pytest.mark.req("FR-CICD-14")
def test_a_late_failure_is_not_tried_again(tmp_path: Path) -> None:
    """長く動いた後の失敗は、やり直さない。ジョブの時間の上限で、適用の途中に打ち切られるため。"""
    calls = _script(tmp_path, "apply", refusals=0, code=1, error="Error: busy")
    times = iter([0.0, reapply.LATEST])

    code = reapply.run([str(tmp_path / "apply")], always=True, clock=lambda: next(times))

    assert code == 1
    assert calls.read_text().count("called") == 1


@pytest.mark.req("FR-VND-16")
def test_trying_again_stops_after_an_hour(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    calls = _script(tmp_path, "apply", refusals=1000)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    assert reapply.run([str(tmp_path / "apply")], sleep=sleep, clock=lambda: now[0]) == 1
    assert calls.read_text().count("called") == 61
    assert REFUSAL in capfd.readouterr().err


# 作った直後の読み取りだけが断られたときの、azapi 2.14.0 のエラー（2026-12-27 の実物の形）。
DEFINITION = (
    "/providers/Microsoft.Management/managementGroups/alz-canary/providers/"
    "Microsoft.Authorization/policyDefinitions/Deploy_TM_EndpointHealth_Alert"
)
ADDRESS = 'module.policy.azapi_resource.definition["alz-canary/Deploy_TM_EndpointHealth_Alert"]'
CREATING = (
    f'creating/updating Resource: (ResourceId\n│ "{DEFINITION}"\n│ / Api Version "2026-07-01")'
)
LINE = "-" * 80


def _error(
    *,
    address: str = ADDRESS,
    summary: str = "Failed to create/update resource",
    doing: str = CREATING,
    method: str = "GET",
    status: str = "404: 404 Not Found",
) -> str:
    return f"""╷
│ Error: {summary}
│ 
│   with {address},
│   on ../../modules/policy/main.tf line 214, in resource "azapi_resource" "definition":
│  214: resource "azapi_resource" "definition" {{
│ 
│ {doing}: {method}
│ https://management.azure.com{DEFINITION}
│ {LINE}
│ RESPONSE {status}
│ ERROR CODE: PolicyDefinitionNotFound
│ {LINE}
│ {{
│   "error": {{
│     "code": "PolicyDefinitionNotFound",
│     "message": "The policy definition 'Deploy_TM_EndpointHealth_Alert' could not be found."
│   }}
│ }}
│ {LINE}
│ 
╵
"""


@pytest.mark.parametrize("status", ["404: 404 Not Found", "403: 403 Forbidden"])
def test_something_created_but_not_readable_yet_is_recognised(status: str) -> None:
    found = reapply.unread("noise\n" + _error(status=status))

    assert found == [reapply.Unread(ADDRESS, DEFINITION, "2026-07-01")]
    assert found[0].importable


@pytest.mark.parametrize(
    ("address", "doing"),
    [
        (
            "azapi_update_resource.tags",
            'updating "Resource: (ResourceId \\"/x\\" / Api Version \\"1\\")"',
        ),
        (
            'module.settings.azapi_resource_action.contact["on"]',
            'performing action  of "Resource: (ResourceId \\"/x\\" / Api Version \\"1\\")"',
        ),
    ],
)
def test_changes_and_actions_are_only_asked_for_again(address: str, doing: str) -> None:
    """設定の変更と操作は、state に取り込めない。同じことをもう一度頼むだけでよい。"""
    [item] = reapply.unread(_error(address=address, doing=doing))

    assert item.address == address
    assert not item.importable


@pytest.mark.parametrize(
    "text",
    [
        # 書き込みそのものが断られた。
        _error(method="PUT"),
        _error(method="PUT", status="403: 403 Forbidden"),
        # 読み取りは断られたが、反映待ちではない。
        _error(status="400: 400 Bad Request"),
        # もとからあるものの読み取り。待つと、手で消されたものを待ち続ける。
        _error(
            summary="Failed to retrieve resource",
            doing='reading Resource: (ResourceId "/x" / Api Version "1")',
        ),
        _error(
            summary="Failed to delete resource",
            doing='deleting Resource: (ResourceId "/x" / Api Version "1")',
        ),
        "Error: quota",
        "",
    ],
)
def test_real_failures_are_not_waited_for(text: str) -> None:
    assert reapply.unread(text) == []


def test_a_purchase_is_never_repeated_by_itself() -> None:
    """買い物は、人が確かめてからやり直す。"""
    doing = (
        'performing action  of "Resource: (ResourceId '
        '\\"/providers/Microsoft.BillingBenefits/reservationOrderAliases/alz-shop-vm\\" '
        '/ Api Version \\"2022-11-01\\")"'
    )
    error = _error(address='azapi_resource_action.reservation["vm"]', doing=doing)

    assert reapply.unread(error) == []
    assert reapply.unread(error + _error()) == [reapply.Unread(ADDRESS, DEFINITION, "2026-07-01")]


class Terraform:
    """`terraform` の代わり。渡された引数を控え、決めたとおりに答える。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._calls = tmp_path / "terraform.calls"
        self._error = tmp_path / "apply.err"
        self._stored = tmp_path / "stored"
        self._unreadable = tmp_path / "unreadable"
        self._error.write_text(_error())
        self._unreadable.write_text("0")
        script = tmp_path / "terraform"
        script.write_text(
            "#!/bin/sh\n"
            f"echo \"$*\" >> '{self._calls}'\n"
            'case "$1" in\n'
            # 1 回目の適用だけが、読み取りで断られる。
            f"  apply) if [ $(grep -c ^apply '{self._calls}') = 1 ]; then\n"
            f"           cat '{self._error}' >&2; exit 1; fi ;;\n"
            f"  state) cat '{self._stored}' 2>/dev/null || exit 1 ;;\n"
            f"  import) left=$(cat '{self._unreadable}')\n"
            f"          echo $((left - 1)) > '{self._unreadable}'\n"
            '          [ "$left" -le 0 ] || exit 1 ;;\n'
            "  untaint) echo 'not tainted' >&2; exit 1 ;;\n"
            "esac\n"
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", str(tmp_path), prepend=":")

    def fails_with(self, error: str) -> None:
        self._error.write_text(error)

    def already_stores(self, address: str) -> None:
        self._stored.write_text(address + "\n")

    def cannot_read_for(self, times: int) -> None:
        self._unreadable.write_text(str(times))

    @property
    def calls(self) -> list[str]:
        return self._calls.read_text().splitlines()


@pytest.fixture
def terraform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Terraform:
    return Terraform(tmp_path, monkeypatch)


IMPORT = f"import -input=false -lock-timeout=30m {ADDRESS} {DEFINITION}?api-version=2026-07-01"


def test_what_was_created_is_taken_in_before_going_on(
    terraform: Terraform, capfd: pytest.CaptureFixture[str]
) -> None:
    """できているのに state にないまま適用し直すと、「もうある」と断られる。"""
    waited: list[float] = []

    assert reapply.run(["terraform", "apply", "tfplan"], sleep=waited.append) == 0

    assert terraform.calls == [
        "apply tfplan",
        f"state list {ADDRESS}",
        IMPORT,
        "apply tfplan",
    ]
    assert waited == [reapply.WAIT]
    out, err = capfd.readouterr()
    assert "まだ読めない" in out
    assert err == ""


def test_what_is_already_in_the_state_is_not_made_again(terraform: Terraform) -> None:
    """失敗の直後に読めたものは、作りかけの印が付いて state にある。外さないと、消して作り直す。"""
    terraform.already_stores(ADDRESS)

    assert reapply.run(["terraform", "apply"], sleep=lambda _: None) == 0

    assert terraform.calls[1:] == [
        f"state list {ADDRESS}",
        f"untaint -lock-timeout=30m {ADDRESS}",
        "apply",
    ]


def test_it_waits_until_it_can_be_read(terraform: Terraform) -> None:
    terraform.cannot_read_for(2)
    waited: list[float] = []

    assert reapply.run(["terraform", "apply"], sleep=waited.append) == 0

    assert terraform.calls.count(IMPORT) == 3
    assert waited == [reapply.WAIT] * 3


def test_something_that_never_shows_up_fails_with_the_first_reason(
    terraform: Terraform, capfd: pytest.CaptureFixture[str]
) -> None:
    terraform.cannot_read_for(1000)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    assert reapply.run(["terraform", "apply"], sleep=sleep, clock=lambda: now[0]) == 1

    assert terraform.calls.count("apply") == 1
    assert now[0] == reapply.LIMIT
    assert capfd.readouterr().err == _error()


def test_an_action_is_repeated_without_taking_it_in(terraform: Terraform) -> None:
    terraform.fails_with(
        _error(
            address="azapi_resource_action.contact",
            doing='performing action  of "Resource: (ResourceId \\"/x\\" / Api Version \\"1\\")"',
        )
    )

    assert reapply.run(["terraform", "apply"], sleep=lambda _: None) == 0
    assert terraform.calls == ["apply", "apply"]
