"""常設部分の片付け（alzkit seed remove）。"""

from __future__ import annotations

import httpx
import pytest

from alzkit import config, leftovers, naming, seed, seed_resources, unseed
from alzkit.arm import ArmWriter
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths
from alzkit.seed import DELETE, NONE

SECTION = "/providers/Microsoft.Billing/billingAccounts/a/billingProfiles/b/invoiceSections/c"


@pytest.fixture
def platform(repo: RepoPaths) -> config.Platform:
    return config.load(repo.config, profile="free")


def _control(platform: config.Platform) -> str:
    return naming.control_plane(platform).resource_group_id


@pytest.fixture
def seeded(platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm):
    """種まきが終わった、模擬の Azure。"""
    fake_arm.billing_scopes.add(SECTION.lower())
    seed.run(platform, arm_writer, graph, apply=True, billing_scope=SECTION, sleep=_no_wait)
    return fake_arm


def _no_wait(_: float) -> None: ...


@pytest.mark.req("FR-SET-05")
def test_plan_only_reads(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    before, sent = dict(seeded.resources), len(seeded.writes)

    result = unseed.run(platform, arm_writer, graph, apply=False)

    assert seeded.resources == before
    assert seeded.writes[sent:] == []
    assert fake_graph.applications
    assert any("リソースグループ" in change.title for change in result.pending)


@pytest.mark.req("FR-SET-05")
def test_nothing_of_the_seed_is_left(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    """種まきが作ったものが、サブスクリプションの置き場所を除いて、全部なくなること。"""
    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    tenant = f"{seed_resources.tenant_root_id(platform)}/subscriptions/".lower()
    assert all(key.startswith(tenant) for key in seeded.resources), sorted(seeded.resources)
    moved = {key.removeprefix(tenant) for key in seeded.resources}
    assert moved == {item.lower() for item in platform.subscriptions.values()}
    assert seeded.billing_assignments == []
    assert fake_graph.applications == {}
    assert fake_graph.deleted == set()

    again = unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)
    assert {change.action for change in again.changes} == {NONE}


@pytest.mark.req("FR-SET-05")
def test_control_group_is_deleted_last(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """途中で止まっても、残っている常設部分を目印に、続きから消せること。"""
    sent = len(seeded.writes)
    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    deleted = [item.url.path for item in seeded.writes[sent:] if item.method == "DELETE"]
    assert deleted[-1] == _control(platform)
    # 削除を拒否するポリシーは、ほかのどれよりも先に外す。
    assert deleted[0] == naming.state_protection_assignment_id(platform)
    assert deleted[1] == naming.portal_protection_assignment_id(platform)


@pytest.mark.req("FR-SET-05")
def test_refusals_of_a_policy_just_removed_are_waited_out(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """外したばかりのポリシーは、しばらく効いている。その間は、待ってやり直すこと。"""
    portal = naming.portal(platform).resource_group_id
    seeded.refusals = {portal.lower(): 3, _control(platform).lower(): 2}
    waited: list[float] = []

    unseed.run(platform, arm_writer, graph, apply=True, sleep=waited.append)

    assert not seeded.refusals[portal.lower()]
    assert not any("/resourcegroups/" in key for key in seeded.resources)
    assert len(waited) >= 5


@pytest.mark.req("FR-SET-05")
def test_a_deployed_platform_is_never_cut_off_from_its_pipeline(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """基盤が残っているうちは、断ること。常設部分を消すと、基盤を消す手段がなくなる。"""
    top = naming.management_group_resource_id(platform.root_id)
    child = naming.management_group_resource_id(f"{platform.root_id}-landingzones")
    seeded.resources[child.lower()] = {
        "id": child,
        "name": f"{platform.root_id}-landingzones",
        "properties": {"details": {"parent": {"id": top}}},
    }
    sent = len(seeded.writes)

    for apply in (False, True):
        with pytest.raises(unseed.StillDeployed):
            unseed.run(platform, arm_writer, graph, apply=apply, sleep=_no_wait)
    assert seeded.writes[sent:] == []


def test_only_assignments_of_our_identities_are_removed(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """人や、ほかのアプリの割り当てには、触らないこと。"""
    subscription = platform.subscriptions["management"]
    other = f"/subscriptions/{subscription}/providers/Microsoft.Authorization/roleAssignments/x"
    seeded.resources[other.lower()] = {"id": other, "properties": {"principalId": "someone"}}

    result = unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert other.lower() in seeded.resources
    assert not any(change.path == other for change in result.changes)


@pytest.mark.req("FR-SET-05")
def test_assignments_of_our_custom_roles_are_removed_whoever_holds_them(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """割り当てが残っていると、Azure は、ロールの定義を消すのを断る（鍵の取り込みで止まった後）。"""
    portal = naming.portal(platform)
    left = f"{portal.vault_id}/providers/Microsoft.Authorization/roleAssignments/x"
    properties = {"principalId": "setup-app", "roleDefinitionId": portal.signing_role_id}
    seeded.resources[left.lower()] = {"id": left, "properties": properties}
    sent = len(seeded.writes)

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    deleted = [item.url.path for item in seeded.writes[sent:] if item.method == "DELETE"]
    assert deleted.index(left) < deleted.index(portal.signing_role_id)


@pytest.mark.req("FR-SET-05")
def test_deleted_team_objects_are_purged_and_nothing_else(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    """基盤の削除が消したチームのグループとアプリの登録は、30 日間「削除済み」に残る。

    残ると、作り直した基盤が、同じ名前のアプリの登録を作れない。ほかの名前のものには、触らない。
    """
    fake_graph.left = {
        "app": {
            "kind": "application",
            "uniqueName": naming.application_unique_name(platform, "sales-portal", "web"),
        },
        "group": {"kind": "group", "uniqueName": naming.team_group_name(platform, "sales-portal")},
        "other": {"kind": "application", "uniqueName": "contoso-app"},
    }

    planned = unseed.run(platform, arm_writer, graph, apply=False)

    assert {"/directory/deletedItems/app", "/directory/deletedItems/group"} <= {
        change.path for change in planned.pending
    }
    assert set(fake_graph.left) == {"app", "group", "other"}

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert set(fake_graph.left) == {"other"}


@pytest.mark.req("FR-SET-05")
def test_app_registration_left_in_the_recycle_bin_is_purged(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    """消した直後に止まっても、やり直しで「削除済み」からも消す。残ると、30 日は作り直せない。"""
    (application,) = fake_graph.applications.values()
    fake_graph.applications.clear()
    fake_graph.deleted.add(application["id"])

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert fake_graph.deleted == set()


@pytest.mark.req("FR-SET-05")
def test_identities_of_the_agents_are_deleted_and_nothing_else(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    """Foundry が作った、エージェントの ID とブループリントが消えること。"""
    foundry = naming.portal(platform).foundry_name

    def add(path: str, name: str, kind: str) -> str:
        item = {"id": path.rsplit("/", 1)[-1], "displayName": name}
        fake_graph.agent_objects[path] = item | {"@odata.type": f"#microsoft.graph.{kind}"}
        return path

    blueprint = f"{foundry}-shared-inquiry-49bc0-AgentIdentityBlueprint"
    app = add("/applications/a1", blueprint, "agentIdentityBlueprint")
    identity = add(
        "/servicePrincipals/s1", f"{foundry}-shared-inquiry-AgentIdentity", "agentIdentity"
    )
    kept = {
        # ブループリントと一緒に、Entra ID が消す。
        add("/servicePrincipals/s2", blueprint, "agentIdentityBlueprintPrincipal"),
        add("/applications/a2", f"{foundry}-memo", "application"),
        add("/applications/a3", "other-inquiry-AgentIdentityBlueprint", "agentIdentityBlueprint"),
    }

    unseed.run(platform, arm_writer, graph, apply=False)
    assert set(fake_graph.agent_objects) == {app, identity} | kept

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert set(fake_graph.agent_objects) == kept
    deleted = [request.url.path.removeprefix("/v1.0") for request in fake_graph.writes]
    assert deleted.index(identity) < deleted.index(app)


@pytest.mark.req("FR-SET-05")
def test_identities_left_by_deleted_ai_services_are_deleted(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded, fake_graph
) -> None:
    """AI の一式で作ったエージェントの ID は、その Foundry がもうないものだけを消すこと。"""
    names = {
        "gone": "aif-0123abcd-sales-memo-AgentIdentity",
        "running": "aif-89abcdef-sales-memo-AgentIdentity",
        "other": "aif-marketing-sales-memo-AgentIdentity",
    }
    for key, name in names.items():
        fake_graph.agent_objects[f"/servicePrincipals/{key}"] = {
            "id": key,
            "displayName": name,
            "@odata.type": "#microsoft.graph.agentIdentity",
        }
    seeded.rows = [{"name": "aif-89ABCDEF"}]

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert set(fake_graph.agent_objects) == {
        "/servicePrincipals/running",
        "/servicePrincipals/other",
    }


@pytest.mark.req("FR-SET-05")
def test_management_group_settings_of_someone_else_stay(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    """新しいサブスクリプションの置き場所が、ほかの基盤を指していれば、触らないこと。"""
    path = f"{seed_resources.tenant_root_id(platform)}/settings/default".lower()
    seeded.resources[path]["properties"]["defaultManagementGroup"] = "other"

    unseed.run(platform, arm_writer, graph, apply=True, sleep=_no_wait)

    assert path in seeded.resources


def test_billing_roles_stay_when_the_person_cannot_read_them(
    platform: config.Platform, graph: GraphClient, seeded
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/billingRoleAssignments"):
            return httpx.Response(403, json={"error": {"code": "Forbidden"}})
        return seeded.handler(request)

    class Credential:
        def get_token(self, *_: str, **__: object):
            return type("Token", (), {"token": "t", "expires_on": 2**62})()

    arm = ArmWriter(Credential(), transport=httpx.MockTransport(handler), sleep=_no_wait)
    result = unseed.run(platform, arm, graph, apply=True, sleep=_no_wait)

    assert _control(platform).lower() not in seeded.resources
    assert [change.action for change in result.changes if "請求" in change.title] == [NONE]


def test_installed_platforms_are_found_by_their_names(arm_writer: ArmWriter, fake_arm) -> None:
    names = ("rg-alz-control-jpe", "rg-alz-portal-jpe", "rg-other-control-krc")
    fake_arm.rows = [{"name": name} for name in names]

    assert unseed.installed(arm_writer) == ["alz", "other"]


def test_remaining_groups_of_the_platform_are_named(
    platform: config.Platform, arm_writer: ArmWriter, fake_arm
) -> None:
    names = [f"rg-{platform.root_id}-{name}-jpe" for name in ("archive", "control", "portal")]
    fake_arm.rows = [{"name": name} for name in names]

    assert unseed.remaining(arm_writer, platform) == unseed.Remaining([names[0]], None)


@pytest.mark.req("FR-SET-05", "FR-MGT-02")
@pytest.mark.parametrize("state", ["Locked", "Unlocked"])
def test_locked_log_archive_does_not_stop_the_removal(
    platform: config.Platform, monkeypatch: pytest.MonkeyPatch, fake_arm, arm_writer, state: str
) -> None:
    """保持の設定をロックした書き出し先は、だれにも消せない。先に消すものとは数えない。"""
    monkeypatch.setattr(leftovers, "archive_locked", lambda *_: state == "Locked")
    archive, logs = (f"rg-{platform.root_id}-{name}-jpe" for name in ("archive", "logs"))
    fake_arm.rows = [{"name": archive}, {"name": logs}]

    left = unseed.remaining(arm_writer, platform)

    expected = ([logs], archive) if state == "Locked" else ([archive, logs], None)
    assert (left.groups, left.locked) == expected


def test_kept_archive_is_explained() -> None:
    told = unseed.kept("rg-alz-archive-jpe", "alz")

    assert "rg-alz-archive-jpe" in told
    assert "名前の先頭を alz から変えて" in told


def test_every_change_is_reported(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, seeded
) -> None:
    reported: list[seed.Change] = []
    result = unseed.run(
        platform, arm_writer, graph, apply=True, report=reported.append, sleep=_no_wait
    )
    assert reported == result.changes
    assert DELETE in {change.action for change in reported}
