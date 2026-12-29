from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from alzkit import config, naming, roles, schema, seed, seed_resources
from alzkit.arm import ArmError, ArmWriter
from alzkit.graph import GraphClient
from alzkit.paths import RepoPaths


@pytest.fixture
def platform(repo: RepoPaths) -> config.Platform:
    """free のプロファイル。基盤の設定で選んだプロファイルによらない。"""
    return config.load(repo.config, profile="free")


def _assignments(fake_arm, identity_suffix: str) -> list[dict]:
    principal_id = fake_arm.find(identity_suffix)["properties"]["principalId"]
    return [
        resource["properties"]
        | {"scope": key.split("/providers/microsoft.authorization/roleassignments/")[0]}
        for key, resource in fake_arm.resources.items()
        if "/roleassignments/" in key and resource["properties"]["principalId"] == principal_id
    ]


def _always(platform: config.Platform) -> int:
    """変更の一覧のうち、作るものに数えない項目（毎回実行する登録）の数。"""
    return len(seed.GROUP_PROVIDERS) + len(platform.subscriptions)


@pytest.mark.req("FR-IAM-06")
def test_plan_reads_only_and_lists_everything_to_create(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    result = seed.run(platform, arm_writer, graph, apply=False)

    assert fake_arm.writes == []
    assert fake_arm.resources == {}
    actions = {change.action for change in result.changes}
    # 自動で割り当てられた MCSB は、残っていないので、消すものがない。
    assert actions == {
        seed.CREATE,
        seed.UPDATE,
        seed.PENDING,
        seed.ALWAYS,
        seed.NONE,
    }
    assert len(result.pending) == len(result.changes) - _always(platform)
    # ID がまだないので、ロール割り当てと Graph の権限は中身を決められない。
    # Container Apps の環境がまだないので、サインインまわりの 4 つも決められない。
    # Foundry のリソースがまだないので、2 つのプロジェクトと、admin の ID のロールも決められない。
    pending = [change for change in result.changes if change.action == seed.PENDING]
    graph_permissions = len(seed.GRAPH_PERMISSIONS) + 1  # 1 はポータルの ID
    assert (
        len(pending) == len(seed_resources.role_assignments(platform)) + graph_permissions + 4 + 3
    )


@pytest.mark.req("FR-IAM-06")
def test_apply_is_idempotent(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm, fake_graph
) -> None:
    first = seed.run(platform, arm_writer, graph, apply=True)
    assert len(first.pending) == len(first.changes) - _always(platform)
    assert set(first.client_ids) == set(seed.IDENTITIES)

    writes_after_first = len(fake_arm.writes)
    graph_writes_after_first = len(fake_graph.writes)
    second = seed.run(platform, arm_writer, graph, apply=True)

    assert second.pending == []
    assert fake_graph.writes[graph_writes_after_first:] == []
    # 2 回目に送るのは、状態を読めない登録（管理グループへのリソースプロバイダーの登録）だけ。
    again = fake_arm.writes[writes_after_first:]
    assert [request.url.path for request in again] == [
        f"/providers/Microsoft.Management/managementGroups/{platform.root_id}"
        f"/providers/{namespace}/register"
        for namespace in seed.GROUP_PROVIDERS
    ]
    assert second.client_ids == first.client_ids
    assert second.portal_client_id == first.portal_client_id


def _failing(
    fake_arm: Any, credential: Any, suffix: str, answers: list[httpx.Response]
) -> ArmWriter:
    """`suffix` で終わるパスへの PUT に、先に `answers` を返す模擬の Azure。ものはできている。"""
    operation = "/operations/1"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == operation:
            failed = {
                "status": "Failed",
                "error": {
                    "code": "OK",
                    "message": "the operation could not be reconciled. "
                    "ErrorCode='MalformedRoleAssignmentRequest'",
                },
            }
            return httpx.Response(200, json=failed)
        response = fake_arm.handler(request)
        if request.method == "PUT" and request.url.path.endswith(suffix) and answers:
            return answers.pop(0)
        return response

    transport = httpx.MockTransport(handler)
    return ArmWriter(credential, transport=transport, sleep=lambda _: None)


@pytest.mark.req("FR-SET-02")
@pytest.mark.parametrize(
    ("suffix", "answer"),
    [
        # 2026-12-24、実環境。受け付けた後で失敗する。管理グループそのものは、できている。
        (
            "/managementGroups/{root}",
            httpx.Response(
                202, headers={"Azure-AsyncOperation": "https://management.azure.com/operations/1"}
            ),
        ),
        (
            "/settings/default",
            httpx.Response(404, json={"error": {"code": "ManagementGroupNotFound"}}),
        ),
    ],
)
def test_failures_right_after_a_group_is_created_are_waited_out(
    platform: config.Platform,
    graph: GraphClient,
    fake_arm,
    credential,
    suffix: str,
    answer: httpx.Response,
) -> None:
    waited: list[float] = []
    arm = _failing(fake_arm, credential, suffix.format(root=platform.root_id), [answer, answer])

    seed.run(platform, arm, graph, apply=True, sleep=waited.append)

    assert waited == [seed.GRAPH_WAIT_SECONDS] * 2
    assert seed.run(platform, arm, graph, apply=False).pending == []


def test_other_failures_are_not_repeated(
    platform: config.Platform, graph: GraphClient, fake_arm, credential
) -> None:
    answer = httpx.Response(400, json={"error": {"code": "InvalidName", "message": "bad"}})
    waited: list[float] = []

    with pytest.raises(ArmError, match="InvalidName"):
        arm = _failing(fake_arm, credential, f"/managementGroups/{platform.root_id}", [answer])
        seed.run(platform, arm, graph, apply=True, sleep=waited.append)

    assert waited == []


@pytest.mark.req("FR-SEC-08")
def test_default_benchmark_left_on_platform_subscriptions_is_removed(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    """Defender for Cloud が基盤用のサブスクリプションに自動で割り当てた MCSB を、種まきで消すこと。

    割り当てを消す権限は、CI 用の ID には与えない。
    """
    subscription_id = platform.subscriptions["connectivity"]
    path = (
        f"/subscriptions/{subscription_id}/providers/microsoft.authorization"
        f"/policyassignments/{seed.DEFAULT_BENCHMARK}".lower()
    )
    fake_arm.resources[path] = {"id": path, "name": seed.DEFAULT_BENCHMARK, "properties": {}}

    planned = seed.run(platform, arm_writer, graph, apply=False)
    removals = [change for change in planned.changes if change.action == seed.DELETE]
    assert [change.path.lower() for change in removals] == [path]
    assert path in fake_arm.resources

    seed.run(platform, arm_writer, graph, apply=True)
    assert path not in fake_arm.resources
    again = seed.run(platform, arm_writer, graph, apply=False)
    assert not [change for change in again.changes if change.action == seed.DELETE]


def test_apply_repairs_a_setting_changed_by_hand(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    account = fake_arm.find(naming.control_plane(platform).state_storage_account_name)
    account["properties"]["allowSharedKeyAccess"] = True

    planned = seed.run(platform, arm_writer, graph, apply=False)
    assert [change.action for change in planned.pending] == [seed.UPDATE]
    assert planned.pending[0].differences == ("properties.allowSharedKeyAccess: True → False",)
    assert account["properties"]["allowSharedKeyAccess"] is True

    seed.run(platform, arm_writer, graph, apply=True)
    account = fake_arm.find(naming.control_plane(platform).state_storage_account_name)
    assert account["properties"]["allowSharedKeyAccess"] is False


@pytest.mark.req("NFR-SEC-04", "NFR-OPS-05")
def test_state_storage_accepts_only_entra_id_and_keeps_history(platform: config.Platform) -> None:
    properties = seed_resources.storage_account(platform).body["properties"]
    assert properties["allowSharedKeyAccess"] is False
    assert properties["allowBlobPublicAccess"] is False
    assert properties["minimumTlsVersion"] == "TLS1_2"
    assert properties["supportsHttpsTrafficOnly"] is True

    protection = seed_resources.blob_service(platform).body["properties"]
    assert protection["isVersioningEnabled"] is True
    assert protection["deleteRetentionPolicy"] == {"enabled": True, "days": 30}
    assert protection["containerDeleteRetentionPolicy"] == {"enabled": True, "days": 30}


@pytest.mark.req("NFR-OPS-05")
def test_state_storage_is_protected_from_deletion_by_policy(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    control = naming.control_plane(platform)

    definition = fake_arm.find("/policyDefinitions/alz-deny-storage-delete")["properties"]
    rule = definition["policyRule"]
    assert definition["mode"] == "Indexed"
    assert {"field": "type", "equals": "Microsoft.Storage/storageAccounts"} in rule["if"]["allOf"]
    assert rule["then"] == {
        "effect": "denyAction",
        # リソースグループごと消す操作も拒否する。
        "details": {"actionNames": ["delete"], "cascadeBehaviors": {"resourceGroup": "deny"}},
    }

    assignment_id = naming.state_protection_assignment_id(platform)
    assert assignment_id.lower().startswith(f"{control.resource_group_id.lower()}/providers/")
    assignment = fake_arm.resources[assignment_id.lower()]["properties"]
    assert assignment["policyDefinitionId"] == naming.state_protection_definition_id(platform)
    assert assignment["enforcementMode"] == "Default"
    assert assignment["parameters"] == {
        "storageAccountName": {"value": control.state_storage_account_name}
    }


@pytest.mark.req("FR-IAM-01", "FR-IAM-05", "NFR-SEC-06")
def test_identities_trust_only_their_own_github_environment(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    """読み取りだけの ID は、環境を信頼する。変更用の ID は、main の apply のジョブだけ。"""
    seed.run(platform, arm_writer, graph, apply=True)

    plan = fake_arm.find("id-alz-cicd-plan/federatedIdentityCredentials/github")
    assert plan["properties"] == {
        "issuer": "https://token.actions.githubusercontent.com",
        "subject": naming.oidc_subject(platform, "plan"),
        "audiences": ["api://AzureADTokenExchange"],
    }
    bootstrap = fake_arm.find("id-alz-cicd-bootstrap/federatedIdentityCredentials/github")
    github = platform.github
    assert bootstrap["properties"] == {
        "issuer": "https://token.actions.githubusercontent.com",
        "audiences": ["api://AzureADTokenExchange"],
        "claimsMatchingExpression": {
            "languageVersion": 1,
            "value": (
                f"claims['sub'] eq '{naming.oidc_subject(platform, 'bootstrap')}'"
                f" and claims['repository_id'] eq '{github.repository_id}'"
                f" and claims['job_workflow_ref'] eq '{github.owner}/{github.repository}"
                "/.github/workflows/terraform.yaml@refs/heads/main'"
            ),
        },
    }


@pytest.mark.req("FR-IAM-02")
def test_plan_identity_can_only_read(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    control = naming.control_plane(platform)

    granted = {
        (assignment["scope"], assignment["roleDefinitionId"].rsplit("/", 1)[-1])
        for assignment in _assignments(fake_arm, "id-alz-cicd-plan")
    }
    assert granted == {
        (seed_resources.tenant_root_id(platform).lower(), roles.READER),
        (control.state_storage_account_id.lower(), roles.STORAGE_BLOB_DATA_READER),
        (seed_resources.ENTRA_DIAGNOSTICS_SCOPE.lower(), roles.READER),
    }


@pytest.mark.req("FR-IAM-04")
def test_bootstrap_identity_holds_only_the_documented_roles(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    control = naming.control_plane(platform)
    assignments = _assignments(fake_arm, "id-alz-cicd-bootstrap")
    root = "/providers/microsoft.management/managementgroups/alz"
    canary = "/providers/microsoft.management/managementgroups/alz-canary"

    granted = {
        (assignment["scope"], assignment["roleDefinitionId"].rsplit("/", 1)[-1])
        for assignment in assignments
    }
    # 所有者や共同作成者は持たない。条件なしでロールを割り当てられるのは、本番の階層の中だけ。
    assert granted == {
        (control.state_storage_account_id.lower(), roles.STORAGE_BLOB_DATA_CONTRIBUTOR),
        (control.resource_group_id.lower(), roles.MANAGED_IDENTITY_CONTRIBUTOR),
        (root, roles.MANAGEMENT_GROUP_CONTRIBUTOR),
        (canary, roles.MANAGEMENT_GROUP_CONTRIBUTOR),
        (root, roles.USER_ACCESS_ADMINISTRATOR),
        (canary, roles.RBAC_ADMINISTRATOR),
        (f"/subscriptions/{control.subscription_id}", roles.RBAC_ADMINISTRATOR),
        (f"/subscriptions/{control.subscription_id}", roles.COST_MANAGEMENT_CONTRIBUTOR),
    }
    for assignment in assignments:
        if assignment["roleDefinitionId"].endswith(roles.RBAC_ADMINISTRATOR):
            assert assignment["conditionVersion"] == "2.0"
            assert "ServicePrincipal" in assignment["condition"]
            assert "roleAssignments/write" in assignment["condition"]
            assert "roleAssignments/delete" in assignment["condition"]
    # テナント全体には、ロールを割り当てる権限を持たない。
    assert seed_resources.tenant_root_id(platform).lower() not in {a["scope"] for a in assignments}


@pytest.mark.req("FR-GOV-05")
def test_platform_subscriptions_outside_the_hierarchy_are_moved_under_the_root(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    root = "/providers/microsoft.management/managementgroups/alz"
    placed = {item["name"] for item in fake_arm.descendants(root)}
    assert placed == set(platform.subscriptions.values())
    # 常設部分のサブスクリプションは、階層の外に置いたままにする。
    assert platform.control_plane_subscription_id not in placed


def test_platform_subscriptions_already_inside_the_hierarchy_are_left_alone(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    management = platform.subscriptions["management"]
    root = "/providers/Microsoft.Management/managementGroups/alz"

    # パイプラインが配置した後は、子孫の管理グループの下に見える。種まきは動かさない。
    fake_arm.descendants = lambda group: [  # type: ignore[method-assign]
        {"name": value, "type": "Microsoft.Management/managementGroups/subscriptions"}
        for value in platform.subscriptions.values()
    ]
    del fake_arm.resources[f"{root}/subscriptions/{management}".lower()]
    writes = len(fake_arm.writes)

    result = seed.run(platform, arm_writer, graph, apply=True)

    assert result.pending == []
    # 送るのは、状態を読めない登録だけ。サブスクリプションは動かさない。
    assert all(request.url.path.endswith("/register") for request in fake_arm.writes[writes:])


GROUPS = "/providers/Microsoft.Management/managementGroups"


def _group(fake_arm, group_id: str, parent: str) -> str:
    """種まきの前からある管理グループ。"""
    path = f"{GROUPS}/{group_id}"
    properties = {"displayName": group_id, "details": {"parent": {"id": parent}}}
    fake_arm.resources[path.lower()] = {"id": path, "name": group_id, "properties": properties}
    return path


def _inside(fake_arm, path: str) -> None:
    fake_arm.resources[path.lower()] = {"id": path, "name": path.rsplit("/", 1)[-1]}


@pytest.mark.req("FR-GOV-01", "FR-SET-04")
@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("top", ["alz", "alz-canary"])
@pytest.mark.parametrize(
    ("content", "named"),
    [
        ("group", "管理グループ Producrion"),
        ("/subscriptions/99999999-9999-4999-8999-999999999999", "サブスクリプション 99999999-"),
        ("/providers/Microsoft.Authorization/policyAssignments/Allowed", "ポリシー Allowed"),
        ("/providers/Microsoft.Authorization/policySetDefinitions/Old", "ポリシー Old"),
        ("/providers/Microsoft.Authorization/policyDefinitions/Older", "ポリシー Older"),
    ],
)
def test_first_seeding_refuses_a_top_group_that_already_has_contents(
    platform: config.Platform,
    arm_writer: ArmWriter,
    graph: GraphClient,
    fake_arm,
    apply: bool,
    top: str,
    content: str,
    named: str,
) -> None:
    """前からある管理グループを最上位にすると、デプロイの検査が、知らない中身で止まる。

    知らないサブスクリプションには、基盤のポリシーが掛かる。何かを作る前に止めて、理由を言う。
    """
    path = _group(fake_arm, top, f"{GROUPS}/{platform.tenant_id}")
    if content == "group":
        _group(fake_arm, "Producrion", path)
    else:
        _inside(fake_arm, f"{path}{content}")

    with pytest.raises(seed.TopGroupInUse) as refused:
        seed.run(platform, arm_writer, graph, apply=apply)

    assert f"管理グループ {top} が" in refused.value.ja and named in refused.value.ja
    assert fake_arm.writes == []


@pytest.mark.req("FR-GOV-05")
def test_first_seeding_uses_a_top_group_that_holds_only_platform_subscriptions(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    """空の管理グループと、基盤用サブスクリプションだけが入った管理グループは、そのまま使う。"""
    path = _group(fake_arm, "alz", f"{GROUPS}/{platform.tenant_id}")
    _inside(fake_arm, f"{path}/subscriptions/{platform.subscriptions['management']}")

    seed.run(platform, arm_writer, graph, apply=True)

    assert seed.run(platform, arm_writer, graph, apply=False).pending == []


@pytest.mark.req("FR-GOV-01")
def test_later_seedings_do_not_question_what_the_platform_put_under_the_top(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    """常設部分ができた後の中身は、パイプラインが置いた基盤のもの。種まきをやり直しても、止めない。"""
    seed.run(platform, arm_writer, graph, apply=True)
    _group(fake_arm, "alz-platform", f"{GROUPS}/alz")
    _inside(fake_arm, f"{GROUPS}/alz/providers/Microsoft.Authorization/policyAssignments/Deny-X")

    assert seed.run(platform, arm_writer, graph, apply=True).pending == []


def test_reason_for_a_top_group_in_use_names_a_few_and_counts_the_rest() -> None:
    error = seed.TopGroupInUse([("alz", "group", f"Old {number}") for number in range(7)])

    assert "管理グループ Old 4、ほか 2 件" in error.ja and "Old 5" not in error.ja
    assert "management group Old 4, 2 more" in error.en
    assert "リソースの名前の先頭" in error.ja and "prefix of resource names" in error.en


def test_anchor_management_groups_sit_directly_under_the_tenant_root(
    platform: config.Platform,
) -> None:
    groups = {group.body["name"]: group for group in seed_resources.management_groups(platform)}

    assert set(groups) == {"alz", "alz-canary"}
    for group in groups.values():
        parent = group.body["properties"]["details"]["parent"]["id"]
        assert parent == f"/providers/Microsoft.Management/managementGroups/{platform.tenant_id}"


def test_role_assignment_names_are_stable_and_distinct(platform: config.Platform) -> None:
    assignments = seed_resources.role_assignments(platform)
    names = [roles.assignment_name(a.scope, a.role, "principal") for a in assignments]

    assert len(set(names)) == len(names)
    assert names == [roles.assignment_name(a.scope, a.role, "principal") for a in assignments]
    assert roles.assignment_name("/A", roles.READER, "p") == roles.assignment_name(
        "/a", roles.READER, "p"
    )


@pytest.mark.parametrize(
    ("desired", "actual", "expected"),
    [
        ({"a": 1}, {"a": 1, "extra": 2}, []),
        ({"a": {"b": True}}, {"a": {"b": False}}, ["a.b: False → True"]),
        ({"a": {"b": True}}, {}, ["a.b: None → True"]),
        ({"id": "/Providers/X/Y"}, {"id": "/providers/x/y"}, []),
        (
            {"roleDefinitionId": "/providers/Microsoft.Authorization/roleDefinitions/ABC"},
            {"roleDefinitionId": "/subscriptions/s/providers/x/roleDefinitions/abc"},
            [],
        ),
        ({"condition": "a  AND\n b"}, {"condition": "a AND b"}, []),
        ({"condition": None}, {}, []),
        ({"condition": None}, {"condition": "x"}, ["condition: 'x' → None"]),
        ({"audiences": ["a"]}, {"audiences": ["a", "b"]}, ["audiences: ['a', 'b'] → ['a']"]),
        ({"location": "japaneast"}, {"location": "Japan East"}, []),
        # 並びと数が同じなら、要素ごとに、書いた項目だけを比べる。
        ({"roles": [{"value": "a"}]}, {"roles": [{"value": "a", "origin": "x"}]}, []),
        ({"roles": [{"value": "a"}]}, {"roles": [{"value": "b"}]}, ["roles[0].value: 'b' → 'a'"]),
        ({"roles": [{"value": "a"}]}, {"roles": []}, ["roles: [] → [{'value': 'a'}]"]),
    ],
)
def test_differences(desired: dict, actual: dict, expected: list[str]) -> None:
    assert list(seed.differences(desired, actual)) == expected


def test_seed_file_is_written_only_when_it_changes(tmp_path: Path, repo: RepoPaths) -> None:
    result = seed.Result(
        client_ids={"plan": "11111111-1111-1111-1111-111111111111"},
        portal_client_id="22222222-2222-2222-2222-222222222222",
        portal_hostname="ca-alz-portal.fake-0a1b2c3d.japaneast.example.io",
    )

    platform = config.load(repo.config)

    assert seed.write_seed_file(tmp_path, platform, result) is True
    assert seed.write_seed_file(tmp_path, platform, result) is False

    text = (tmp_path / "seed.yaml").read_text(encoding="utf-8")
    written = config.read_yaml(tmp_path / "seed.yaml")
    assert written == {
        "plan_client_id": "11111111-1111-1111-1111-111111111111",
        "portal_client_id": "22222222-2222-2222-2222-222222222222",
        "portal_hostname": "ca-alz-portal.fake-0a1b2c3d.japaneast.example.io",
        "region": "japaneast",
        "region_short_name": "jpe",
    }
    assert text.startswith("#")
    assert schema.validate(written, "seed.schema.json", repo.schemas, "seed.yaml") == []


def test_seed_sends_the_documented_request_shape(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    puts = [request for request in fake_arm.writes if request.method == "PUT"]
    assert all("api-version" in request.url.params for request in puts)
    group = next(request for request in puts if request.url.path.endswith("/managementGroups/alz"))
    assert json.loads(group.content)["properties"]["displayName"] == platform.root_display_name


@pytest.mark.req("FR-GOV-05")
def test_new_subscriptions_default_into_the_hierarchy(platform: config.Platform) -> None:
    """送るのは完全な ID。名前だけでは、Azure が断る（2026-12-24、実環境）。"""
    settings = seed_resources.hierarchy_settings(platform)
    properties = settings.body["properties"]

    group = "/providers/Microsoft.Management/managementGroups/alz"
    assert properties["defaultManagementGroup"] == group
    assert properties["requireAuthorizationForGroupCreation"] is True
    # Azure は、名前だけを返す。やり直しても、差分にならないこと。
    returned = {"properties": {**properties, "defaultManagementGroup": "alz"}}
    assert list(seed.differences(settings.body, returned)) == []
    other = {"properties": {**properties, "defaultManagementGroup": "other"}}
    assert list(seed.differences(settings.body, other))


# --- ポータル ---------------------------------------------------------------


@pytest.mark.req("NFR-SEC-04", "NFR-CST-05")
def test_portal_storage_accepts_only_entra_id_and_is_protected_from_deletion(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    portal = naming.portal(platform)

    account = fake_arm.resources[portal.storage_account_id.lower()]
    assert account["sku"] == {"name": "Standard_ZRS"}
    assert account["properties"]["allowSharedKeyAccess"] is False
    assert account["properties"]["allowBlobPublicAccess"] is False
    container = fake_arm.resources[portal.releases_container_id.lower()]
    assert container["properties"] == {"publicAccess": "None"}

    assignment_id = naming.portal_protection_assignment_id(platform)
    assert assignment_id.lower().startswith(f"{portal.resource_group_id.lower()}/providers/")
    assignment = fake_arm.resources[assignment_id.lower()]["properties"]
    assert assignment["policyDefinitionId"] == naming.state_protection_definition_id(platform)
    assert assignment["parameters"] == {
        "storageAccountName": {"value": portal.storage_account_name}
    }


@pytest.mark.req("NFR-SEC-01", "NFR-CST-05")
def test_portal_vault_is_opened_by_roles_only_and_cannot_be_purged(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    portal = naming.portal(platform)

    vault = fake_arm.resources[portal.vault_id.lower()]["properties"]
    assert vault["tenantId"] == platform.tenant_id
    assert vault["enableRbacAuthorization"] is True
    assert vault["enablePurgeProtection"] is True
    assert vault["softDeleteRetentionInDays"] == 7
    # 従量課金だけ。固定費がない。
    assert vault["sku"] == {"family": "A", "name": "standard"}
    assert portal.records_table_id.lower() in fake_arm.resources


@pytest.mark.req("NFR-SEC-01")
def test_signing_role_imports_and_signs_but_cannot_take_the_key_out(
    platform: config.Platform,
) -> None:
    portal = naming.portal(platform)
    resource = seed_resources.portal_signing_role(platform)
    properties = resource.body["properties"]

    assert resource.path == portal.signing_role_id
    assert properties["assignableScopes"] == [portal.resource_group_id]
    (permission,) = properties["permissions"]
    assert permission["actions"] == []
    assert sorted(permission["dataActions"]) == [
        "Microsoft.KeyVault/vaults/keys/import/action",
        "Microsoft.KeyVault/vaults/keys/read",
        "Microsoft.KeyVault/vaults/keys/sign/action",
    ]


@pytest.mark.req("FR-PRT-17", "NFR-SEC-01")
def test_mail_role_sends_mail_but_cannot_read_keys_or_delete(platform: config.Platform) -> None:
    portal = naming.portal(platform)
    resource = seed_resources.portal_mail_role(platform)
    properties = resource.body["properties"]

    assert resource.path == portal.mail_role_id
    assert properties["roleName"] == f"{platform.root_id}-portal-mail"
    assert properties["assignableScopes"] == [portal.resource_group_id]
    (permission,) = properties["permissions"]
    # Azure は、送信の権限を、送信の窓口の書き込みで判定する（実環境で確かめた）。
    assert permission["actions"] == [
        "Microsoft.Communication/CommunicationServices/Read",
        "Microsoft.Communication/CommunicationServices/Write",
    ]
    assert permission["dataActions"] == []
    assert "Microsoft.Communication" in seed.PROVIDERS


@pytest.mark.req("NFR-CST-05")
def test_portal_environment_has_no_fixed_cost(platform: config.Platform) -> None:
    properties = seed_resources.portal_environment(platform).body["properties"]

    assert properties["workloadProfiles"] == [
        {"name": "Consumption", "workloadProfileType": "Consumption"}
    ]
    # コンテナーの出力を Log Analytics に送らない。
    assert properties["appLogsConfiguration"] == {"destination": None}


@pytest.mark.req("FR-PRT-01", "NFR-SEC-01")
def test_sign_in_registration_has_no_secret_and_trusts_only_the_portal_address(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_graph
) -> None:
    result = seed.run(platform, arm_writer, graph, apply=True)

    hostname = "ca-alz-portal.fake-0a1b2c3d.japaneast.example.io"
    assert result.portal_hostname == hostname
    application = fake_graph.applications["alz-portal"]
    assert result.portal_client_id == application["appId"]
    assert application["signInAudience"] == "AzureADMyOrg"
    assert application["web"]["redirectUris"] == [f"https://{hostname}/.auth/login/aad/callback"]
    assert application["web"]["implicitGrantSettings"] == {
        "enableIdTokenIssuance": True,
        "enableAccessTokenIssuance": False,
    }
    # シークレットも証明書も登録しない。
    assert "passwordCredentials" not in application
    assert "keyCredentials" not in application
    # 利用者が、最初のサインインで同意を求められないようにする。
    assert [(grant["consentType"], grant["scope"]) for grant in fake_graph.grants] == [
        ("AllPrincipals", "openid profile email")
    ]


@pytest.mark.req("FR-PRT-01", "FR-IAM-04")
def test_the_person_who_seeds_becomes_the_first_admin_and_no_app_can(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_graph
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    (role,) = fake_graph.applications["alz-portal"]["appRoles"]
    assert role["value"] == "admin"
    # CI 用の ID などのアプリには、割り当てられない。
    assert role["allowedMemberTypes"] == ["User"]
    principal = fake_graph.principals[fake_graph.applications["alz-portal"]["appId"]]
    assert fake_graph.role_assignments == [
        {"principalId": fake_graph.ME, "resourceId": principal["id"], "appRoleId": role["id"]}
    ]


def test_sign_in_registration_is_repaired_when_changed_by_hand(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_graph
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    application = fake_graph.applications["alz-portal"]
    application["web"]["redirectUris"] = ["https://elsewhere.example/.auth/login/aad/callback"]
    fake_graph.grants[0]["scope"] = "openid"

    planned = seed.run(platform, arm_writer, graph, apply=False)
    assert [change.action for change in planned.pending] == [seed.UPDATE, seed.UPDATE]
    assert "web.redirectUris" in planned.pending[0].differences[0]
    assert planned.pending[1].differences == ("scope: email profile を足す",)

    seed.run(platform, arm_writer, graph, apply=True)
    assert seed.run(platform, arm_writer, graph, apply=False).pending == []
    assert "elsewhere" not in str(fake_graph.applications["alz-portal"]["web"])


def _assignments_of(fake_arm, principal_id: str) -> list[dict]:
    return [
        resource["properties"]
        | {"scope": key.split("/providers/microsoft.authorization/roleassignments/")[0]}
        for key, resource in fake_arm.resources.items()
        if "/roleassignments/" in key and resource["properties"]["principalId"] == principal_id
    ]


@pytest.mark.req("FR-AGT-05", "NFR-SEC-01")
def test_agent_projects_read_azure_only_through_their_own_identity(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm, fake_graph
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)
    portal = naming.portal(platform)

    account = fake_arm.resources[portal.foundry_id.lower()]
    assert account["kind"] == "AIServices"
    # 鍵では認証できない。エンドポイントの名前は、ポータルが接続先にする名前。
    assert account["properties"]["disableLocalAuth"] is True
    assert account["properties"]["customSubDomainName"] == portal.foundry_name
    # ARM MCP サーバーのトークンを取るには、テナントにサービスプリンシパルが要る。
    assert seed_resources.ARM_MCP_APP_ID in fake_graph.principals

    root = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
    readable = {}
    for name in (naming.SHARED_PROJECT, naming.ADMIN_PROJECT):
        project = fake_arm.resources[f"{portal.foundry_id}/projects/{name}".lower()]
        assert project["identity"]["type"] == "SystemAssigned"
        connection = fake_arm.resources[
            f"{portal.foundry_id}/projects/{name}/connections/{seed_resources.ARM_MCP_CONNECTION}".lower()
        ]["properties"]
        # 鍵を持たない。プロジェクトのマネージド ID で、ARM MCP サーバーに入る。
        assert connection["authType"] == "ProjectManagedIdentity"
        assert connection["target"] == seed_resources.ARM_MCP_URL
        assert connection["audience"] == f"api://{seed_resources.ARM_MCP_APP_ID}"
        readable[name] = [
            (item["scope"], item["roleDefinitionId"].rsplit("/", 1)[-1])
            for item in _assignments_of(fake_arm, project["identity"]["principalId"])
        ]
    # 共通のプロジェクトは、Azure の資源を読めない。基盤管理者用は、本番の階層を読むだけ。
    assert readable == {
        naming.SHARED_PROJECT: [],
        naming.ADMIN_PROJECT: [(root.lower(), roles.READER)],
    }


@pytest.mark.req("NFR-SEC-01")
@pytest.mark.parametrize(
    "role", [seed_resources.agent_projects_role, seed_resources.agent_models_role]
)
def test_agent_roles_cannot_call_models_or_grant_access(platform: config.Platform, role) -> None:
    """払い出しのスタックとポータルのスタックに与えるロール。モデルを呼べず、権限も配れない。"""
    properties = role(platform).body["properties"]

    assert properties["assignableScopes"] == [naming.portal(platform).resource_group_id]
    (permission,) = properties["permissions"]
    assert permission["dataActions"] == []
    assert all(
        action.startswith("Microsoft.CognitiveServices/accounts/")
        and not action.startswith("Microsoft.CognitiveServices/accounts/write")
        for action in permission["actions"]
    )


INVOICE_SECTION = (
    "/providers/Microsoft.Billing/billingAccounts/example:account_2024-01-01"
    "/billingProfiles/PROFILE/invoiceSections/SECTION"
)
# 請求先の 2 つの形。Microsoft 顧客契約（MCA）の請求セクションと、企業契約（EA）の登録アカウント。
BILLING_SCOPES = (
    INVOICE_SECTION,
    "/providers/Microsoft.Billing/billingAccounts/1234567/enrollmentAccounts/7654321",
)


@pytest.mark.req("FR-MGT-04")
def test_only_the_management_identity_can_change_where_entra_id_logs_go(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    held = {
        name: role
        for name in seed.IDENTITIES
        for assignment in _assignments(fake_arm, f"id-alz-cicd-{name}")
        if assignment["scope"] == "/providers/microsoft.aadiam"
        for role in [assignment["roleDefinitionId"].rsplit("/", 1)[-1]]
    }
    assert held == {"plan": roles.READER, "management": roles.CONTRIBUTOR}


@pytest.mark.req("FR-VND-02")
@pytest.mark.parametrize("scope", BILLING_SCOPES)
def test_billing_scope_is_kept_in_azure_and_vending_can_only_create_subscriptions(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm, scope: str
) -> None:
    fake_arm.billing_scopes.add(scope.lower())
    assert seed.billing_scope_of(platform, arm_writer) is None

    first = seed.run(platform, arm_writer, graph, apply=True, billing_scope=scope)

    title = "vending に、サブスクリプションを作る請求のロール"
    assert title in [change.title for change in first.pending]
    assert seed.billing_scope_of(platform, arm_writer) == scope
    vending = _principal(fake_arm, naming.cicd_identity_id(platform, "vending"))
    assert [
        (item["principalId"], item["principalTenantId"], item["roleDefinitionId"])
        for item in fake_arm.billing_assignments
    ] == [(vending, platform.tenant_id, f"{scope}/billingRoleDefinitions/creator")]

    # 請求先を省略してやり直しても、控えた請求先も、ロールも変わらない。
    again = seed.run(platform, arm_writer, graph, apply=True)
    assert again.pending == []
    assert seed.billing_scope_of(platform, arm_writer) == scope
    assert len(fake_arm.billing_assignments) == 1


@pytest.mark.req("FR-VND-02")
@pytest.mark.parametrize("scope", BILLING_SCOPES)
def test_billing_role_waits_until_the_new_identity_is_visible(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm, scope: str
) -> None:
    fake_arm.billing_scopes.add(scope.lower())
    fake_arm.billing_refusals = 2
    sleeps: list[float] = []

    seed.run(
        platform,
        arm_writer,
        graph,
        apply=True,
        billing_scope=scope,
        sleep=sleeps.append,
    )

    assert sleeps == [seed.GRAPH_WAIT_SECONDS] * 2
    assert len(fake_arm.billing_assignments) == 1


@pytest.mark.req("FR-VND-02", "FR-SET-04")
def test_refused_billing_scope_is_not_remembered(
    platform: config.Platform, credential, graph: GraphClient, fake_arm
) -> None:
    """ロールを割り当てられない請求先を控えると、選び直しても、次の種まきが同じところで止まる。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/createBillingRoleAssignment"):
            return httpx.Response(403, json={"error": {"code": "Forbidden"}})
        return fake_arm.handler(request)

    fake_arm.billing_scopes.add(INVOICE_SECTION.lower())
    transport = httpx.MockTransport(handler)
    with ArmWriter(credential, transport=transport, sleep=lambda _: None) as arm:
        with pytest.raises(seed.BillingRoleRefused):
            seed.run(platform, arm, graph, apply=True, billing_scope=INVOICE_SECTION)
        assert seed.billing_scope_of(platform, arm) is None

        # 請求先なしで選び直せば、進む。
        seed.run(platform, arm, graph, apply=True)
        assert seed.billing_scope_of(platform, arm) is None


@pytest.mark.req("FR-SET-04")
def test_objects_not_yet_visible_in_graph_are_waited_for(
    platform: config.Platform, arm_writer: ArmWriter, credential, fake_graph
) -> None:
    """作った直後のものは、Graph の別の複製から、しばらく見えない。"""
    late = {"/servicePrincipals(appId=": 2, "/appRoleAssignedTo": 1, "/oauth2PermissionGrants": 2}

    def handler(request: httpx.Request) -> httpx.Response:
        for part, count in late.items():
            if count and part in request.url.path and request.method != "GET":
                late[part] -= 1
                code = {"error": {"code": "Request_ResourceNotFound"}}
                return httpx.Response(400, json=code)
        return fake_graph.handler(request)

    waited: list[float] = []
    transport = httpx.MockTransport(handler)
    with GraphClient(credential, transport=transport) as graph:
        seed.run(platform, arm_writer, graph, apply=True, sleep=waited.append)

    assert set(late.values()) == {0}
    assert waited == [seed.GRAPH_WAIT_SECONDS] * 5


def test_billing_is_left_alone_without_a_billing_scope(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    assert not [r for r in fake_arm.requests if "microsoft.billing" in r.url.path.lower()]


@pytest.mark.req("NFR-OPS-07")
def test_recently_deleted_vault_and_foundry_are_restored(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    """消した直後に作り直せる。名前を押さえている、削除済みのものを元に戻す。"""
    deleted = {
        seed_resources.deleted_vault_path(platform),
        seed_resources.deleted_foundry_path(platform),
    }
    for path in deleted:
        fake_arm.resources[path.lower()] = {"id": path}

    planned = seed.run(platform, arm_writer, graph, apply=False)
    assert deleted <= {change.path for change in planned.pending if change.action == seed.UPDATE}

    seed.run(platform, arm_writer, graph, apply=True)

    portal = naming.portal(platform)
    puts = {
        path: json.loads(request.content)["properties"]
        for request in reversed(fake_arm.writes)
        if request.method == "PUT"
        for path in [request.url.path]
        if path in (portal.vault_id, portal.foundry_id)
    }
    assert puts[portal.vault_id]["createMode"] == "recover"
    assert puts[portal.foundry_id]["restore"] is True
    # 戻した後の中身は、あるべき姿。
    assert seed.run(platform, arm_writer, graph, apply=False).pending == []


def test_every_change_is_reported_as_it_happens(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient
) -> None:
    seen: list[seed.Change] = []
    result = seed.run(platform, arm_writer, graph, apply=False, report=seen.append)
    assert seen == result.changes


def _principal(fake_arm, identity_id: str) -> str:
    return fake_arm.resources[identity_id.lower()]["properties"]["principalId"]


@pytest.mark.req("FR-IAM-09", "NFR-SEC-01")
def test_identities_get_exactly_the_documented_graph_permissions(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm, fake_graph
) -> None:
    seed.run(platform, arm_writer, graph, apply=True, sleep=lambda _: None)

    portal = _principal(fake_arm, naming.portal(platform).identity_id)
    expected = {portal: set(seed.PORTAL_GRAPH_PERMISSIONS)} | {
        _principal(fake_arm, naming.cicd_identity_id(platform, name)): set(permissions)
        for name, permissions in seed.GRAPH_PERMISSIONS.items()
    }
    assert {name: fake_graph.permissions(name) for name in expected} == expected

    # 手で足した権限は外す。
    plan = _principal(fake_arm, naming.cicd_identity_id(platform, "plan"))
    fake_graph.app_role_assignments[plan].append(
        {
            "id": "by-hand",
            "principalId": plan,
            "resourceId": fake_graph.MICROSOFT_GRAPH_ID,
            "appRoleId": fake_graph.graph_role_id("Directory.Read.All"),
        }
    )
    planned = seed.run(platform, arm_writer, graph, apply=False)
    changed = {change.title: change.differences for change in planned.pending}
    assert changed == {
        f"plan に Microsoft Graph の権限: {', '.join(seed.GRAPH_PERMISSIONS['plan'])}": (
            "外す: Directory.Read.All",
        ),
    }

    seed.run(platform, arm_writer, graph, apply=True)
    assert fake_graph.permissions(plan) == set(seed.GRAPH_PERMISSIONS["plan"])
    assert seed.run(platform, arm_writer, graph, apply=False).pending == []


@pytest.mark.req("FR-IAM-09")
def test_graph_permissions_wait_for_a_new_identity_to_appear(
    platform: config.Platform, arm_writer: ArmWriter, fake_graph, credential
) -> None:
    """作ったばかりの ID のサービスプリンシパルは、Graph からしばらく見えない（404）。"""
    hidden = {"count": 2}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/appRoleAssignments") and hidden["count"]:
            hidden["count"] -= 1
            return httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})
        return fake_graph.handler(request)

    sleeps: list[float] = []
    with GraphClient(credential, transport=httpx.MockTransport(handler)) as slow:
        seed.run(platform, arm_writer, slow, apply=True, sleep=sleeps.append)

    assert sleeps == [seed.GRAPH_WAIT_SECONDS] * 2
    assert all(fake_graph.permissions(p) for p in fake_graph.app_role_assignments)


@pytest.mark.req("FR-IAM-09")
def test_tenant_defaults_keep_users_from_creating_groups_apps_tenants_and_blueprints(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_graph
) -> None:
    planned = seed.run(platform, arm_writer, graph, apply=False)
    (change,) = [c for c in planned.changes if c.path == seed.AUTHORIZATION_POLICY_PATH]
    assert change.action == seed.UPDATE

    seed.run(platform, arm_writer, graph, apply=True)

    policy = fake_graph.authorization_policy
    assert policy["allowInvitesFrom"] == "adminsAndGuestInviters"
    assert policy["defaultUserRolePermissions"] == {
        "allowedToCreateAgentIdentityBlueprints": False,
        "allowedToCreateApps": False,
        "allowedToCreateSecurityGroups": False,
        "allowedToCreateTenants": False,
        # ほかの人を読めないと、ポータルでメンバーを探せない。変えない。
        "allowedToReadOtherUsers": True,
    }


@pytest.mark.req("FR-IAM-05")
def test_directory_identity_is_used_only_by_the_main_apply_job(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_arm
) -> None:
    seed.run(platform, arm_writer, graph, apply=True)

    trusted = fake_arm.find("id-alz-cicd-directory/federatedIdentityCredentials/github")
    expression = trusted["properties"]["claimsMatchingExpression"]["value"]
    assert expression == naming.oidc_main_only(platform, "directory")
    # Azure のロールは、種まきでは与えない（bootstrap スタックが、読むものと state だけを与える）。
    assert _assignments(fake_arm, "id-alz-cicd-directory") == []


@pytest.mark.req("FR-IAM-08")
def test_team_applications_left_in_the_deleted_items_are_purged(
    platform: config.Platform, arm_writer: ArmWriter, graph: GraphClient, fake_graph
) -> None:
    """作り直した基盤の ID は、前の基盤が消したアプリの登録を、消せない。種まきが消す。

    残ると、同じ名前のアプリの登録を作れず、entra の apply が 403 で止まる（実環境で確認）。
    チームのグループと、ほかの名前のものには、触らない。
    """
    seed.run(platform, arm_writer, graph, apply=True, sleep=lambda _: None)
    fake_graph.left = {
        "app": {
            "kind": "application",
            "uniqueName": naming.application_unique_name(platform, "sales-portal", "web"),
        },
        "group": {"kind": "group", "uniqueName": naming.team_group_name(platform, "sales-portal")},
        "other": {"kind": "application", "uniqueName": "contoso-app"},
    }

    planned = seed.run(platform, arm_writer, graph, apply=False)

    assert [change.path for change in planned.pending] == ["/directory/deletedItems/app"]
    assert set(fake_graph.left) == {"app", "group", "other"}

    seed.run(platform, arm_writer, graph, apply=True, sleep=lambda _: None)

    assert set(fake_graph.left) == {"group", "other"}
    assert seed.run(platform, arm_writer, graph, apply=False).pending == []
