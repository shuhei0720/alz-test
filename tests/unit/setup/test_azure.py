"""Azure の側の準備。強い権限は、作業の間だけ持つこと。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from alzkit.arm import ArmError, ArmWriter
from alzkit.graph import GraphClient
from alzsetup import azure
from alzsetup.azure import OWNER, USER_ACCESS_ADMINISTRATOR, NotAllowed, RootAccess

PERSON = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
ROOT = azure.ROOT_ASSIGNMENTS


class FakeRoot:
    """最上位の範囲のロールの割り当て。"""

    def __init__(self, *held: str, administrator: bool = True) -> None:
        self.held = {f"{ROOT}/{role}": role for role in held}
        self.descriptions: dict[str, str] = {}
        self.administrator = administrator
        self.writes: list[tuple[str, str]] = []
        self.late = 0
        """付けたロールが、一覧に出るまでの回数。"""

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method != "GET":
            self.writes.append((request.method, path.rsplit("/", 1)[-1]))
        if path.endswith("/elevateAccess"):
            if not self.administrator:
                return httpx.Response(403, json={"error": {"code": "AuthorizationFailed"}})
            self.held[f"{ROOT}/elevated"] = USER_ACCESS_ADMINISTRATOR
            return httpx.Response(200)
        if path == ROOT:
            if not self.held:
                return httpx.Response(403, json={"error": {"code": "AuthorizationFailed"}})
            shown = {} if self.late else self.held
            self.late = max(self.late - 1, 0)
            return httpx.Response(
                200, json={"value": [self._item(*pair) for pair in shown.items()]}
            )
        if request.method == "PUT":
            properties = json.loads(request.content)["properties"]
            self.held[path] = properties["roleDefinitionId"].rsplit("/", 1)[-1]
            self.descriptions[path] = properties["description"]
            return httpx.Response(201, json={})
        if request.method == "DELETE":
            self.held.pop(path)
            return httpx.Response(200)
        return httpx.Response(200, json={})

    def _item(self, path: str, role: str) -> dict[str, Any]:
        definition = f"/providers/Microsoft.Authorization/roleDefinitions/{role}"
        properties = {"roleDefinitionId": definition, "principalId": PERSON, "scope": "/"}
        properties["description"] = self.descriptions.get(path, "")
        return {"id": path, "properties": properties}


def _access(root: FakeRoot, credential: Any) -> RootAccess:
    def connect() -> ArmWriter:
        return ArmWriter(
            credential, transport=httpx.MockTransport(root.handler), sleep=lambda _: None
        )

    return RootAccess(connect, PERSON, sleep=lambda _: None)


@pytest.mark.req("FR-SET-03")
def test_administrator_gets_the_owner_role_only_for_the_work(credential: Any) -> None:
    root = FakeRoot()
    root.late = 1
    access = _access(root, credential)

    access.ensure()
    assert sorted(root.held.values()) == sorted([USER_ACCESS_ADMINISTRATOR, OWNER])

    access.restore()
    assert root.held == {}
    # 所有者を先に外す。ユーザー アクセス管理者を先に外すと、残りを外せない。
    assert root.writes[-1] == ("DELETE", "elevated")

    # 2 回目は、外すものがない。
    count = len(root.writes)
    access.restore()
    assert len(root.writes) == count


@pytest.mark.req("FR-SET-03")
@pytest.mark.parametrize("held", [(OWNER,), (USER_ACCESS_ADMINISTRATOR,)])
def test_roles_held_before_the_work_are_kept(credential: Any, held: tuple[str, ...]) -> None:
    root = FakeRoot(*held)
    before = dict(root.held)
    access = _access(root, credential)

    access.ensure()
    assert OWNER in root.held.values()
    access.restore()
    assert root.held == before


@pytest.mark.req("FR-SET-03")
@pytest.mark.parametrize("held", [(), (USER_ACCESS_ADMINISTRATOR,)])
def test_roles_are_removed_even_after_the_app_restarted(
    credential: Any, held: tuple[str, ...]
) -> None:
    """付けた後にアプリが再起動しても、前から持っていたものと取り違えずに、外す。"""
    root = FakeRoot(*held)
    before = dict(root.held)
    _access(root, credential).ensure()

    access = _access(root, credential)
    assert not access.held
    access.ensure()
    assert access.held
    access.restore()
    assert root.held == before
    assert not access.held


@pytest.mark.req("FR-SET-03")
def test_late_role_is_still_removed(credential: Any) -> None:
    """付けたロールが、待っても一覧に出なかったとき。やり直しの終わりに外す。"""
    root = FakeRoot()
    root.late = azure.WAIT_TRIES + 1
    access = _access(root, credential)
    with pytest.raises(NotAllowed):
        access.ensure()
    # まだ見えないので、外せない。残っていることを覚えておく。
    access.restore()
    assert access.held

    access.ensure()
    access.restore()
    assert root.held == {}
    assert not access.held


def test_only_verified_regions_can_be_chosen(credential: Any) -> None:
    """選べるのは、実物で確かめた組だけ。2 つ目にできるのは、その組の相手。"""

    def region(name: str, paired: list[str], zones: int) -> dict[str, Any]:
        return {
            "name": name,
            "displayName": name,
            "metadata": {
                "regionType": "Physical",
                "pairedRegion": [{"name": pair} for pair in paired],
            },
            "availabilityZoneMappings": [{"logicalZone": str(zone)} for zone in range(zones)],
        }

    listed = [
        region("japaneast", ["japanwest"], 3),
        region("japanwest", ["japaneast"], 3),
        region("westeurope", ["northeurope"], 3),
        region("unknown", ["x"], 3),
    ]
    answer = httpx.Response(200, json={"value": listed})
    known = {"japaneast", "japanwest", "westeurope"}
    with ArmWriter(credential, transport=httpx.MockTransport(lambda _: answer)) as arm:
        found = azure.regions(arm, "s", known)
    assert [(item["name"], item["primary"], item["paired"]) for item in found] == [
        ("japaneast", True, "japanwest"),
        ("japanwest", False, ""),
    ]


def test_primary_region_needs_zones_in_this_subscription(credential: Any) -> None:
    """確かめたリージョンでも、このサブスクリプションでゾーンを使えなければ、主リージョンにできない。"""
    listed = [
        {
            "name": name,
            "displayName": name,
            "metadata": {"regionType": "Physical", "pairedRegion": [{"name": pair}]},
        }
        for name, pair in (("japaneast", "japanwest"), ("japanwest", "japaneast"))
    ]
    answer = httpx.Response(200, json={"value": listed})
    with ArmWriter(credential, transport=httpx.MockTransport(lambda _: answer)) as arm:
        found = azure.regions(arm, "s", {"japaneast", "japanwest"})
    assert [item["primary"] for item in found] == [False, False]


def test_other_people_are_told_that_an_administrator_is_needed(credential: Any) -> None:
    access = _access(FakeRoot(administrator=False), credential)
    with pytest.raises(NotAllowed):
        access.ensure()


def test_new_permissions_are_waited_for(credential: Any) -> None:
    answers = [403, 401, 200]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(answers.pop(0), json={"error": {"code": "x"}})

    waited: list[float] = []
    with ArmWriter(credential, transport=httpx.MockTransport(handler)) as arm:
        azure.when_allowed(lambda: arm.get("/x", "1"), sleep=waited.append)
        assert len(waited) == 2

        # 権限のほかの理由で断られたら、待たずに止まる。
        answers = [409]
        with pytest.raises(ArmError):
            azure.when_allowed(lambda: arm.get("/x", "1"), sleep=waited.append)
        assert len(waited) == 2


def test_management_groups_are_started_in_a_tenant_that_never_used_them(credential: Any) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path.rsplit('/', 1)[-1]}")
        ready = len(calls) > 4
        return httpx.Response(200 if ready or request.method == "POST" else 403, json={})

    with ArmWriter(credential, transport=httpx.MockTransport(handler)) as arm:
        azure.prepare_management_groups(arm, "tenant", sleep=lambda _: None)
    assert calls == ["GET tenant", "POST startTenantBackfill", *["GET tenant"] * 3]


def _accounts(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    names = ("MicrosoftCustomerAgreement", "EnterpriseAgreement", "MicrosoftOnlineServicesProgram")
    if path.endswith("/billingAccounts"):
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": f"/{name}", "properties": {"agreementType": name, "displayName": name}}
                    for name in names
                ]
            },
        )
    if path.startswith("/MicrosoftCustomerAgreement"):
        section = {
            "invoiceSectionId": "/section",
            "billingProfileDisplayName": "Contoso",
            "invoiceSectionDisplayName": "IT",
        }
        return httpx.Response(200, json={"value": [section]})
    return httpx.Response(403, json={"error": {"code": "Forbidden"}})


def test_only_places_where_subscriptions_can_be_created_are_offered(credential: Any) -> None:
    with ArmWriter(credential, transport=httpx.MockTransport(_accounts)) as arm:
        assert azure.billing_scopes(arm) == [
            {"id": "/section", "name": "MicrosoftCustomerAgreement / Contoso / IT"}
        ]


def test_default_domain_comes_first(credential: Any) -> None:
    domains = [
        {"name": "contoso.example", "capabilities": "Email"},
        {"name": "contoso.onmicrosoft.com", "isDefault": True, "capabilities": "Email"},
        {"name": "sip.contoso.example", "capabilities": "OfficeCommunicationsOnline"},
    ]
    answer = httpx.Response(200, json={"value": [{"verifiedDomains": domains}]})
    with GraphClient(credential, transport=httpx.MockTransport(lambda _: answer)) as graph:
        assert azure.domains(graph) == ["contoso.onmicrosoft.com", "contoso.example"]
