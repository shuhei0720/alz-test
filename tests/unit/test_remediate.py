from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from alzkit import config, naming, remediate
from alzkit.arm import ArmWriter
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

SUBSCRIPTION = "11111111-1111-1111-1111-111111111111"
ASSIGNMENT = (
    "/providers/microsoft.management/managementgroups/alz"
    "/providers/microsoft.authorization/policyassignments/"
)


STALE = "2000-01-01T00:00:00.0000000Z"
FRESH = "2999-01-01T00:00:00.0000000Z"


DEFINITION = "/providers/Microsoft.Authorization/policyDefinitions/"


def _row(
    assignment: str, reference: str = "", timestamp: str = FRESH, definition: str = ""
) -> dict[str, str]:
    """準拠状況の記録 1 件（非準拠のリソース 1 つ）。定義を省くと、割り当てごとに別の定義。"""
    return {
        "policyAssignmentId": f"{ASSIGNMENT}{assignment}",
        "policyDefinitionId": DEFINITION + (definition or f"{assignment}-{reference}"),
        "policyDefinitionReferenceId": reference,
        "timestamp": timestamp,
    }


class FakePolicyInsights:
    """ポリシーの評価、準拠状況の検索、修復タスクだけを持つ、メモリ上の Azure。"""

    def __init__(
        self,
        non_compliant: list[dict[str, Any]],
        final_state: str = "Succeeded",
        groups: tuple[str, ...] = (),
    ) -> None:
        self.non_compliant = non_compliant
        self.final_state = final_state
        self.groups = {group.lower() for group in groups}
        """あるリソースグループの ID。"""
        self.evaluated: list[str] = []
        self.tasks: dict[str, dict[str, Any]] = {}
        self.resets = 0
        """評価のやり直しの要求のうち、この回数までは、接続がリセットされる。"""
        self.endings: list[tuple[str, int]] = []
        """作った順の、タスクの終わり方（状態、直せなかった数）。尽きたら `final_state` で 0 件。"""
        self.ended: dict[str, tuple[str, int]] = {}
        self.running: dict[str, str] = {}
        """動いているタスクと、その定義。"""
        self.overlaps: list[str] = []
        """同じ定義のタスクが動いている間に作られたタスク。"""

    def _definition(self, properties: dict[str, Any]) -> str:
        return next(
            row["policyDefinitionId"]
            for row in self.non_compliant
            if row["policyAssignmentId"] == properties["policyAssignmentId"]
            and row["policyDefinitionReferenceId"]
            == properties.get("policyDefinitionReferenceId", "")
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/descendants"):
            items = [
                {"name": "alz-platform", "type": "Microsoft.Management/managementGroups"},
                {"name": SUBSCRIPTION, "type": "/subscriptions"},
            ]
            return httpx.Response(200, json={"value": items})
        if path.endswith("/triggerEvaluation"):
            if self.resets > 0:
                self.resets -= 1
                raise httpx.ReadError("[Errno 104] Connection reset by peer", request=request)
            self.evaluated.append(path.split("/")[2])
            return httpx.Response(200)
        if path.endswith("/queryResults"):
            # 2 ページに分けて返す。次のページは、渡したリンクをそのまま POST して読む。
            if "$skiptoken" in request.url.params:
                return httpx.Response(200, json={"value": self.non_compliant[1:]})
            assert "deployifnotexists" in request.url.params["$filter"]
            next_link = f"{request.url.copy_with(query=None)}?api-version=x&$skiptoken=next"
            page = {"value": self.non_compliant[:1], "@odata.nextLink": next_link}
            return httpx.Response(200, json=page)
        if "/remediations/" in path and request.method == "PUT":
            self.tasks[path] = json.loads(request.content)
            definition = self._definition(self.tasks[path]["properties"])
            if definition in self.running.values():
                self.overlaps.append(path)
            self.running[path] = definition
            self.ended[path] = self.endings.pop(0) if self.endings else (self.final_state, 0)
            return httpx.Response(201, json={"properties": {"provisioningState": "Accepted"}})
        if "/remediations/" in path and request.method == "GET":
            self.running.pop(path, None)
            state, failed = self.ended[path]
            status = {"totalDeployments": 2, "failedDeployments": failed}
            properties = {"provisioningState": state, "deploymentStatus": status}
            return httpx.Response(200, json={"properties": properties})
        if "/resourceGroups/" in path and request.method == "GET":
            if path.lower() in self.groups:
                return httpx.Response(200, json={"id": path})
            return httpx.Response(404, json={"error": {"code": "ResourceGroupNotFound"}})
        return httpx.Response(405)


@pytest.fixture
def platform(repo: RepoPaths) -> config.Platform:
    return config.load(repo.config)


def _run(fake: FakePolicyInsights, platform: config.Platform, **options: Any) -> list:
    return _outcome(fake, platform, **options).results


def _outcome(fake: FakePolicyInsights, platform: config.Platform, **options: Any) -> Any:
    with ArmWriter(
        FakeCredential(), transport=httpx.MockTransport(fake.handler), sleep=lambda _: None
    ) as arm:
        return remediate.run(arm, platform, **options)


@pytest.mark.req("FR-GOV-07")
def test_the_evaluation_is_asked_for_again_when_the_connection_is_reset(
    platform: config.Platform,
) -> None:
    """評価が動いている間にもう一度頼んでも、新しい評価は始まらない。送り直してよい。"""
    fake = FakePolicyInsights([])
    fake.resets = 1

    assert _run(fake, platform) == []
    assert fake.evaluated == [SUBSCRIPTION]


@pytest.mark.req("FR-GOV-07")
def test_non_compliant_resources_get_a_remediation_task_per_policy(
    platform: config.Platform,
) -> None:
    fake = FakePolicyInsights(
        [
            _row("deploy-azactivity-log"),
            _row("deploy-mdfc-config-h224", "securityEmailContact"),
            _row("deploy-mdfc-config-h224", "securityEmailContact"),
            # 評価をやり直す前の記録。効果を無効に変えたポリシーのものが、1 日ほど残る。
            _row("deploy-mdfc-config-h224", "defenderForAI", timestamp=STALE),
        ]
    )

    results = _run(fake, platform)

    # 評価は、階層の下にあるサブスクリプションでだけやり直す（管理グループは数えない）。
    assert fake.evaluated == [SUBSCRIPTION]
    assert all(result.succeeded for result in results)
    assert all(path.startswith(f"/subscriptions/{SUBSCRIPTION}/") for path in fake.tasks)
    bodies = sorted(
        (task["properties"] for task in fake.tasks.values()),
        key=lambda item: item["policyAssignmentId"],
    )
    assert bodies == [
        {
            "policyAssignmentId": f"{ASSIGNMENT}deploy-azactivity-log",
            "resourceDiscoveryMode": "ExistingNonCompliant",
        },
        {
            "policyAssignmentId": f"{ASSIGNMENT}deploy-mdfc-config-h224",
            "policyDefinitionReferenceId": "securityEmailContact",
            "resourceDiscoveryMode": "ExistingNonCompliant",
        },
    ]


@pytest.mark.req("FR-GOV-07")
def test_nothing_is_created_when_everything_is_compliant(platform: config.Platform) -> None:
    fake = FakePolicyInsights([])

    assert _run(fake, platform) == []
    assert fake.tasks == {}


@pytest.mark.req("FR-GOV-07")
def test_a_failed_task_is_reported(platform: config.Platform) -> None:
    fake = FakePolicyInsights([_row("a", timestamp=STALE), _row("a")], final_state="Failed")

    results = _run(fake, platform, skip_evaluation=True)

    # 評価をやり直さないときは、いまある記録をすべて数える。
    assert fake.evaluated == []
    assert [(result.state, result.succeeded) for result in results] == [("Failed", False)]
    assert [result.target.resources for result in results] == [2]
    # 1 回だけやり直して、それでも失敗なら、失敗として返す。
    assert len(fake.tasks) == 2


@pytest.mark.req("FR-GOV-07")
def test_two_assignments_of_one_definition_are_remediated_one_after_the_other(
    platform: config.Platform,
) -> None:
    """同じ定義の修復を同時に動かすと、同じリソースを 2 本が同時に書いて、後の方が断られる。

    VNet を DDoS 保護プランに関連付ける定義は、2 つの割り当てが使っている。
    """
    ddos = "94de2ad3-e0c1-4caf-ad78-5d47bbc83d3d"
    fake = FakePolicyInsights(
        [
            _row("enable-ddos-vnet", definition=ddos),
            _row("enforce-gr-network0", "Modify-vNet-DDoS", definition=ddos),
            _row("deploy-diag-logs"),
        ]
    )

    results = _run(fake, platform)

    assert fake.overlaps == []
    assert all(result.succeeded for result in results)
    # 2 本目は、ほかの修復がすべて終わってから動く。
    assert [task["properties"]["policyAssignmentId"] for task in fake.tasks.values()] == [
        f"{ASSIGNMENT}deploy-diag-logs",
        f"{ASSIGNMENT}enable-ddos-vnet",
        f"{ASSIGNMENT}enforce-gr-network0",
    ]


@pytest.mark.req("FR-GOV-07")
@pytest.mark.parametrize("first", [("Failed", 1), ("Succeeded", 1)])
def test_what_could_not_be_fixed_is_remediated_once_more(
    platform: config.Platform, first: tuple[str, int]
) -> None:
    """修復タスクは、一部のリソースで失敗しても「成功」で終わる。それも、直せなかったものに数える。"""
    fake = FakePolicyInsights([_row("a"), _row("b")])
    fake.endings = [first]

    results = _run(fake, platform)

    assert [(result.state, result.failed, result.succeeded) for result in results] == [
        ("Succeeded", 0, True),
        ("Succeeded", 0, True),
    ]
    # やり直すのは、直せなかった 1 本だけ。名前は、1 回目と重ならない。
    again = [path for path in fake.tasks if path.endswith("-2")]
    assert len(fake.tasks) == 3
    assert [fake.tasks[path]["properties"]["policyAssignmentId"] for path in again] == [
        f"{ASSIGNMENT}a"
    ]


@pytest.mark.req("FR-GOV-07")
def test_a_task_that_still_leaves_resources_unfixed_is_a_failure(
    platform: config.Platform,
) -> None:
    fake = FakePolicyInsights([_row("a")])
    fake.endings = [("Succeeded", 1), ("Succeeded", 1)]

    results = _run(fake, platform)

    assert [(result.state, result.failed, result.succeeded) for result in results] == [
        ("Succeeded", 1, False)
    ]


@pytest.mark.req("FR-GOV-07")
def test_a_task_that_ends_as_complete_is_finished(platform: config.Platform) -> None:
    """Azure の文書は、終わりの状態に Succeeded のほか Complete も挙げている。"""
    results = _run(FakePolicyInsights([_row("a")], final_state="Complete"), platform)

    assert [result.succeeded for result in results] == [True]


@pytest.mark.req("FR-MGT-03")
def test_amba_waits_until_terraform_makes_its_resource_group(platform: config.Platform) -> None:
    """AMBA の修復は、Terraform が AMBA の置き場所を作ったサブスクリプションでだけ行うこと。

    まだない（AMBA を有効にした直後の、払い出したサブスクリプション）ときに修復すると、
    AMBA のポリシーが同じ名前で作ってしまい、あとで払い出しのスタックが「既にある」で失敗する。
    """
    rows = [_row("deploy-amba-networkchang", "alz_activitynsgdelete"), _row("deploy-diag-logs")]
    amba = ["Deploy-AMBA-NetworkChang"]

    outcome = _outcome(FakePolicyInsights(rows), platform, amba_assignments=amba)

    assert [result.target.assignment_id for result in outcome.results] == [
        f"{ASSIGNMENT}deploy-diag-logs"
    ]
    assert [target.reference_id for target in outcome.held_back] == ["alz_activitynsgdelete"]

    group = naming.subscription_settings(platform, SUBSCRIPTION)["amba_resource_group_id"]
    outcome = _outcome(FakePolicyInsights(rows, groups=(group,)), platform, amba_assignments=amba)

    assert len(outcome.results) == 2
    assert outcome.held_back == []


@pytest.mark.req("FR-GOV-07", "NFR-OPS-07")
def test_what_a_team_made_does_not_stop_the_platform(platform: config.Platform) -> None:
    """払い出したサブスクリプションで直せないものは、基盤の失敗と分けて返す。"""

    def result(subscription_id: str, state: str = "Failed") -> remediate.Result:
        target = remediate.Target(subscription_id, "/x/Deploy-VM-Monitoring", "vm", 1, "/d/vm")
        return remediate.Result(target, state, failed=0 if state == "Succeeded" else 1)

    own = next(iter(platform.subscriptions.values()))
    mine, theirs = result(own.upper()), result("99999999-9999-9999-9999-999999999999")
    outcome = remediate.Outcome([mine, theirs, result(own, "Succeeded")], [])

    assert outcome.failures(platform) == ([mine], [theirs])
