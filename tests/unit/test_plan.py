from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from alzkit import ci, config, plan
from alzkit.paths import RepoPaths

TODAY = datetime.date(2026, 12, 17)


def _change(
    address: str, actions: list[str], arm_type: str | None, terraform_type: str = "azapi_resource"
) -> dict:
    state = {"type": f"{arm_type}@2024-05-01", "name": "x"} if arm_type else {"triggers": {}}
    return {
        "address": address,
        "type": terraform_type,
        "change": {
            "actions": actions,
            "before": None if actions == ["create"] else state,
            "after": None if actions == ["delete"] else state,
        },
    }


PLAN = {
    "resource_changes": [
        _change("azapi_resource.vnet", ["delete", "create"], "Microsoft.Network/virtualNetworks"),
        _change("azapi_resource.law", ["delete"], "Microsoft.OperationalInsights/workspaces"),
        _change("azapi_resource.mg", ["update"], "Microsoft.Management/managementGroups"),
        _change("azapi_resource.new_vnet", ["create"], "Microsoft.Network/virtualNetworks"),
        _change(
            "azapi_resource.rule",
            ["delete"],
            "Microsoft.Network/firewallPolicies/ruleCollectionGroups",
        ),
        _change("terraform_data.x", ["delete"], None, "terraform_data"),
    ]
}


def _addresses(changes: list[plan.Change]) -> list[str]:
    return [change.address for change in changes]


def test_arm_type_is_read_without_api_version() -> None:
    changes = {change.address: change for change in plan.read_changes(PLAN)}

    assert changes["azapi_resource.vnet"].arm_type == "Microsoft.Network/virtualNetworks"
    assert changes["azapi_resource.new_vnet"].arm_type == "Microsoft.Network/virtualNetworks"
    assert changes["terraform_data.x"].arm_type is None


def test_only_protected_deletes_and_replacements_are_reported() -> None:
    found = plan.unexpected_destroys(plan.read_changes(PLAN), [], TODAY)
    assert _addresses(found) == ["azapi_resource.vnet", "azapi_resource.law"]


def test_allowance_is_honoured_until_its_date() -> None:
    changes = plan.read_changes(PLAN)
    valid = plan.Allowance("azapi_resource.vnet", TODAY, "作り直す")
    expired = plan.Allowance("azapi_resource.law", TODAY - datetime.timedelta(days=1), "期限切れ")

    found = plan.unexpected_destroys(changes, [valid, expired], TODAY)

    assert _addresses(found) == ["azapi_resource.law"]


@pytest.mark.req("FR-VND-07")
def test_landing_zone_allowance_applies_to_that_landing_zone_only() -> None:
    """払い出しのスタックは、どの払い出しも同じアドレスになる。許可は、名前を書いた払い出しにだけ効く。"""
    changes = plan.read_changes(
        {
            "resource_changes": [
                _change(
                    'azapi_resource.network["japaneast"]',
                    ["delete"],
                    "Microsoft.Network/virtualNetworks",
                )
            ]
        }
    )
    address = 'azapi_resource.network["japaneast"]'
    for_one = [plan.Allowance(address, TODAY, "取り消し", landing_zone="sales-portal")]
    for_stack = [plan.Allowance(address, TODAY, "名前がない")]

    assert plan.unexpected_destroys(changes, for_one, TODAY, "sales-portal") == []
    assert _addresses(plan.unexpected_destroys(changes, for_one, TODAY, "other")) == [address]
    assert _addresses(plan.unexpected_destroys(changes, for_one, TODAY)) == [address]
    assert _addresses(plan.unexpected_destroys(changes, for_stack, TODAY, "sales-portal")) == [
        address
    ]


@pytest.mark.req("FR-VND-07", "FR-VND-11")
def test_an_allowance_for_a_module_covers_everything_in_it() -> None:
    """AI の一式は、モジュールのアドレス 1 つで、やめることを許せること。"""
    inside = "module.ai[0].azapi_resource.cosmos"
    outside = "module.ai[0]_other.azapi_resource.cosmos"
    changes = plan.read_changes(
        {
            "resource_changes": [
                _change(address, ["delete"], "Microsoft.DocumentDB/databaseAccounts")
                for address in (inside, outside)
            ]
        }
    )
    allowed = [plan.Allowance("module.ai[0]", TODAY, "やめる", landing_zone="ai-shared")]

    assert _addresses(plan.unexpected_destroys(changes, [], TODAY, "ai-shared")) == [
        inside,
        outside,
    ]
    assert _addresses(plan.unexpected_destroys(changes, allowed, TODAY, "ai-shared")) == [outside]


@pytest.mark.req("NFR-OPS-03")
def test_turning_a_part_off_may_delete_it_but_not_recreate_it() -> None:
    """切り替え項目を無効にした部品は、消してよい。作り直しと、有効なままの削除は止める。"""
    firewall = "Microsoft.Network/azureFirewalls"
    changes = plan.read_changes(
        {
            "resource_changes": [
                _change('azapi_resource.firewall["japaneast"]', ["delete"], firewall),
                _change('azapi_resource.firewall["japanwest"]', ["delete", "create"], firewall),
            ]
        }
    )

    off = plan.unexpected_destroys(changes, [], TODAY, toggles={"firewall": False})
    on = plan.unexpected_destroys(changes, [], TODAY, toggles={"firewall": True})

    assert _addresses(off) == ['azapi_resource.firewall["japanwest"]']
    assert len(on) == 2


@pytest.mark.req("NFR-OPS-03")
def test_toggled_resources_exist_and_name_a_toggle(repo: RepoPaths) -> None:
    """切り替え項目で消してよいリソースが、スタックにあり、実在する切り替え項目を指すこと。"""
    toggles = config.read_toggle_definitions(repo.schemas)
    stacks = {
        stack.name: "\n".join(path.read_text(encoding="utf-8") for path in stack.glob("*.tf"))
        for stack in (repo.root / "stacks").iterdir()
    }

    for address, toggle in plan.TOGGLED_RESOURCES.items():
        kind, name = address.split(".")
        found = [text for text in stacks.values() if f'resource "{kind}" "{name}"' in text]
        assert len(found) == 1, address
        assert toggle in toggles and f"toggles.{toggle}" in found[0], address


def test_dropping_an_action_from_the_state_destroys_nothing() -> None:
    """操作だけのリソース（サブスクリプションの作成など）は、state から外れても何も消えない。"""
    changes = plan.read_changes(
        {
            "resource_changes": [
                _change(
                    "azapi_resource_action.subscription[0]",
                    ["delete"],
                    "Microsoft.Subscription/aliases",
                    "azapi_resource_action",
                ),
                _change("azapi_resource.alias", ["delete"], "Microsoft.Subscription/aliases"),
            ]
        }
    )

    assert _addresses(plan.unexpected_destroys(changes, [], TODAY)) == ["azapi_resource.alias"]


def test_allowlist_file(tmp_path: Path) -> None:
    assert plan.load_allowlist(tmp_path / "missing.yaml") == []

    empty = tmp_path / "empty.yaml"
    empty.write_text("allow: []\n", encoding="utf-8")
    assert plan.load_allowlist(empty) == []

    path = tmp_path / "allow.yaml"
    path.write_text(
        "allow:\n  - address: azapi_resource.vnet\n    until: 2027-01-31\n    reason: 作り直す\n",
        encoding="utf-8",
    )
    assert plan.load_allowlist(path) == [
        plan.Allowance("azapi_resource.vnet", datetime.date(2027, 1, 31), "作り直す")
    ]

    path.write_text(
        "allow:\n  - address: azapi_resource.vnet\n    landing_zone: sales-portal\n"
        "    until: 2027-01-31\n    reason: 取り消し\n",
        encoding="utf-8",
    )
    assert plan.load_allowlist(path)[0].landing_zone == "sales-portal"


def test_repository_allowlist_is_readable(repo) -> None:
    assert isinstance(plan.load_allowlist(repo.config / "destroy-allowlist.yaml"), list)


def test_load_changes_reads_terraform_show_json(tmp_path: Path) -> None:
    path = tmp_path / "tfplan.json"
    path.write_text(json.dumps(PLAN), encoding="utf-8")
    assert len(plan.load_changes(path)) == 6
    assert plan.read_changes({}) == []


def _assignment(address: str, body: object, unknown: object = None, actions=("create",)) -> dict:
    return {
        "address": address,
        "type": "azapi_resource",
        "change": {
            "actions": list(actions),
            "before": None,
            "after": {"type": "Microsoft.Authorization/roleAssignments@2022-04-01", "body": body},
            "after_unknown": {"body": unknown} if unknown is not None else {},
        },
    }


def _role(guid: str) -> str:
    return f"/providers/Microsoft.Authorization/roleDefinitions/{guid}"


@pytest.mark.req("FR-IAM-04")
def test_role_assignments_are_read_from_the_plan() -> None:
    from alzkit import roles

    changes = plan.read_changes(
        {
            "resource_changes": [
                _assignment("a", {"properties": {"roleDefinitionId": _role(roles.READER.upper())}}),
                _assignment(
                    "b",
                    {"properties": {"roleDefinitionId": _role(roles.RBAC_ADMINISTRATOR)}},
                    {"properties": {"condition": True}},
                ),
                _assignment("c", None, True),
                _assignment("gone", {"properties": {}}, actions=("delete",)),
                {
                    "address": "other",
                    "type": "azapi_resource",
                    "change": {
                        "actions": ["create"],
                        "before": None,
                        "after": {"type": "Microsoft.Storage/storageAccounts@2023-05-01"},
                    },
                },
            ]
        }
    )

    found = {item.address: item for item in plan.role_assignments(changes)}

    assert set(found) == {"a", "b", "c"}
    assert found["a"].role == roles.READER and found["a"].has_condition is False
    assert found["b"].has_condition is True
    assert found["c"].role is None and found["c"].has_condition is True


def _definition(address: str, body: object, actions: tuple[str, ...] = ("create",)) -> dict:
    return {
        "address": address,
        "type": "azapi_resource",
        "change": {
            "actions": list(actions),
            "before": None,
            "after": {"type": "Microsoft.Authorization/roleDefinitions@2022-04-01", "body": body},
        },
    }


def _permissions(*actions: str, data: tuple[str, ...] = ()) -> dict:
    return {"properties": {"permissions": [{"actions": list(actions), "dataActions": list(data)}]}}


@pytest.mark.req("FR-IAM-04")
def test_created_roles_must_list_their_actions_one_by_one() -> None:
    changes = plan.read_changes(
        {
            "resource_changes": [
                _definition("narrow", _permissions("Microsoft.Network/virtualNetworks/write")),
                # 適用除外を作るための 3 つだけは、権限の管理でも入れてよい。
                _definition(
                    "exempt",
                    _permissions(
                        "Microsoft.Authorization/policyAssignments/exempt/action",
                        "Microsoft.Authorization/policyAssignments/read",
                        "Microsoft.Authorization/policySetDefinitions/read",
                    ),
                ),
                _definition(
                    "assign", _permissions("Microsoft.Authorization/policyAssignments/write")
                ),
                _definition("wildcard", _permissions("Microsoft.Network/*")),
                _definition("everything", _permissions("*")),
                _definition(
                    "access", _permissions("Microsoft.Authorization/roleAssignments/write")
                ),
                _definition("data", _permissions("Microsoft.Network/x/read", data=("*",))),
                _definition("empty", _permissions()),
                _definition("undecided", None),
                _definition("gone", _permissions("*"), actions=("delete",)),
            ]
        }
    )

    assert plan.broad_role_definitions(changes) == [
        "assign",
        "wildcard",
        "everything",
        "access",
        "data",
        "empty",
        "undecided",
    ]


@pytest.mark.req("FR-IAM-04")
def test_role_assignment_rules() -> None:
    from alzkit import roles

    reader = plan.PlannedRoleAssignment("reader", roles.READER, False)
    owner = plan.PlannedRoleAssignment("owner", roles.OWNER, False)
    access_admin = plan.PlannedRoleAssignment("uaa", roles.USER_ACCESS_ADMINISTRATOR, True)
    undecided = plan.PlannedRoleAssignment("undecided", None, True)
    open_delegation = plan.PlannedRoleAssignment("open", roles.RBAC_ADMINISTRATOR, False)
    limited_delegation = plan.PlannedRoleAssignment("limited", roles.RBAC_ADMINISTRATOR, True)
    everything = [reader, owner, access_admin, undecided, open_delegation, limited_delegation]

    assert plan.owner_like(everything) == [owner, access_admin, undecided]
    assert plan.unconditional_delegations(everything) == [open_delegation]
    assert plan.outside_allowlist(everything, {roles.READER, roles.OWNER}) == [
        access_admin,
        undecided,
        open_delegation,
        limited_delegation,
    ]


@pytest.mark.req("FR-IAM-04")
def test_owner_is_allowed_only_in_the_decided_scopes() -> None:
    """決めたサブスクリプションの所有者だけを通す。その下の範囲と、ユーザーアクセス管理者は通さない。"""
    from alzkit import roles

    def assignment(scope: str | None, role: str) -> dict[str, object]:
        return {
            "address": f"{scope}/{role[:8]}",
            "mode": "managed",
            "type": "azapi_resource",
            "change": {
                "actions": ["create"],
                "after": {
                    "type": "Microsoft.Authorization/roleAssignments@2022-04-01",
                    **({"parent_id": scope} if scope else {}),
                    "body": {"properties": {"roleDefinitionId": f"/x/roleDefinitions/{role}"}},
                },
                "after_unknown": {} if scope else {"parent_id": True},
            },
        }

    changes = plan.read_changes(
        {
            "resource_changes": [
                assignment("/subscriptions/AAAA", roles.OWNER),
                assignment("/subscriptions/AAAA", roles.USER_ACCESS_ADMINISTRATOR),
                assignment("/subscriptions/AAAA/resourceGroups/rg", roles.OWNER),
                assignment("/subscriptions/bbbb", roles.OWNER),
                assignment(None, roles.OWNER),
            ]
        }
    )

    found = plan.owner_like(plan.role_assignments(changes), {"/subscriptions/aaaa"})

    assert [item.address for item in found] == [
        "/subscriptions/AAAA/18d7d88d",
        "/subscriptions/AAAA/resourceGroups/rg/8e3af657",
        "/subscriptions/bbbb/8e3af657",
        "None/8e3af657",
    ]


@pytest.mark.req("FR-IAM-04")
def test_principal_type_must_be_spelled_out() -> None:
    from alzkit import roles

    changes = plan.read_changes(
        {
            "resource_changes": [
                _assignment(
                    "typed",
                    {
                        "properties": {
                            "roleDefinitionId": _role(roles.READER),
                            "principalType": "ServicePrincipal",
                        }
                    },
                ),
                _assignment("untyped", {"properties": {"roleDefinitionId": _role(roles.READER)}}),
                _assignment(
                    "user",
                    {
                        "properties": {
                            "roleDefinitionId": _role(roles.READER),
                            "principalType": "User",
                        }
                    },
                ),
            ]
        }
    )

    found = plan.not_to_service_principals(plan.role_assignments(changes))

    assert [item.address for item in found] == ["untyped", "user"]


@pytest.mark.req("FR-IAM-04")
def test_changes_outside_the_declared_resource_types_are_reported() -> None:
    declared = {"microsoft.network/VirtualNetworks"}
    changes = plan.read_changes(
        {
            "resource_changes": [
                *PLAN["resource_changes"],
                _change("azapi_resource.kept", ["no-op"], "Microsoft.KeyVault/vaults"),
                _change("null_resource.y", ["create"], None, "null_resource"),
                {
                    **_change("data.azapi_resource.read", ["read"], "Microsoft.KeyVault/vaults"),
                    "mode": "data",
                },
            ]
        }
    )

    found = plan.outside_declared_types(changes, declared)

    # 種類の大文字と小文字は区別しない。azapi 以外のリソースも、宣言の外として扱う。
    # Terraform の中だけの値（terraform_data）は、何も作らないので通す。
    assert _addresses(found) == [
        "azapi_resource.law",
        "azapi_resource.mg",
        "azapi_resource.rule",
        "null_resource.y",
    ]


def _graph(address: str, url: str, terraform_type: str = "msgraph_resource") -> dict:
    key = "resource_url" if terraform_type == "msgraph_resource_action" else "url"
    return {
        "address": address,
        "type": terraform_type,
        "change": {"actions": ["create"], "before": None, "after": {key: url, "body": {}}},
    }


@pytest.mark.req("FR-IAM-04")
def test_graph_objects_are_typed_by_their_url() -> None:
    changes = plan.read_changes(
        {
            "resource_changes": [
                _graph("group", "groups"),
                _graph(
                    "properties",
                    "groups(uniqueName='alz-team-sales')",
                    "msgraph_update_resource",
                ),
                _graph(
                    "credential",
                    "applications(uniqueName='alz-app-sales-web')/federatedIdentityCredentials",
                ),
                _graph("by-id", "/groups/0f3b4e0c-63b4-4b0e-9d8e-3f2f3d5b7c21/?$select=id"),
                _graph(
                    "purge",
                    "directory/deletedItems/0f3b4e0c-63b4-4b0e-9d8e-3f2f3d5b7c21",
                    "msgraph_resource_action",
                ),
                _graph(
                    "list",
                    "directory/deletedItems/microsoft.graph.application",
                    "msgraph_resource_action",
                ),
                _graph("user", "users"),
            ]
        }
    )

    assert [change.arm_type for change in changes] == [
        "Microsoft.Graph/groups",
        "Microsoft.Graph/groups",
        "Microsoft.Graph/applications/federatedIdentityCredentials",
        "Microsoft.Graph/groups",
        "Microsoft.Graph/directory/deletedItems",
        "Microsoft.Graph/directory/deletedItems",
        "Microsoft.Graph/users",
    ]
    # 宣言していない種類（ユーザー）は、ほかのリソースと同じく、宣言の外として扱う。
    found = plan.outside_declared_types(
        changes,
        declared={
            "Microsoft.Graph/groups",
            "Microsoft.Graph/applications/federatedIdentityCredentials",
            "Microsoft.Graph/directory/deletedItems",
        },
    )
    assert _addresses(found) == ["user"]


@pytest.mark.req("FR-IAM-07", "NFR-OPS-03")
def test_removing_a_team_or_an_application_needs_an_allowance() -> None:
    """チームのグループ（メンバーが失われる）とアプリの登録（ID が変わる）の削除を止める。

    更新と操作だけのリソースは、state から外れても Entra では何も消えないので止めない。
    """

    def removed(address: str, url: str, terraform_type: str = "msgraph_resource") -> dict:
        change = _graph(address, url, terraform_type)
        key = "resource_url" if terraform_type == "msgraph_resource_action" else "url"
        change["change"] = {"actions": ["delete"], "before": {key: url, "body": {}}, "after": None}
        return change

    changes = plan.read_changes(
        {
            "resource_changes": [
                removed('msgraph_resource.team["sales"]', "groups"),
                removed(
                    'msgraph_update_resource.team_properties["sales"]',
                    "groups(uniqueName='alz-team-sales')",
                    "msgraph_update_resource",
                ),
                removed('msgraph_resource.application["sales/web"]', "applications"),
                removed('msgraph_resource.service_principal["sales/web"]', "servicePrincipals"),
                removed(
                    'msgraph_resource_action.purge_deleted_application["sales/web"]',
                    "directory/deletedItems/microsoft.graph.application",
                    "msgraph_resource_action",
                ),
            ]
        }
    )

    assert _addresses(plan.unexpected_destroys(changes, [], TODAY)) == [
        'msgraph_resource.team["sales"]',
        'msgraph_resource.application["sales/web"]',
    ]
    allowed = [plan.Allowance('msgraph_resource.team["sales"]', TODAY, "チームをやめる")]
    assert _addresses(plan.unexpected_destroys(changes, allowed, TODAY)) == [
        'msgraph_resource.application["sales/web"]'
    ]


def _action(address: str, arm_type: str, action: str, method: str = "POST") -> dict:
    return {
        "address": address,
        "type": "azapi_resource_action",
        "change": {
            "actions": ["create"],
            "before": None,
            "after": {"type": f"{arm_type}@2021-04-01", "action": action, "method": method},
        },
    }


@pytest.mark.req("FR-IAM-04")
def test_only_declared_resource_providers_can_be_registered() -> None:
    subscription = "Microsoft.Resources/subscriptions"
    changes = plan.read_changes(
        {
            "resource_changes": [
                _action("declared", subscription, "providers/Microsoft.Insights/register"),
                _action("undeclared", subscription, "providers/Microsoft.Compute/register"),
                # サブスクリプションへの操作は、種類を宣言していても登録しか通さない。
                _action("unregister", subscription, "providers/Microsoft.Insights/unregister"),
                _action("not-post", subscription, "providers/Microsoft.Insights/register", "PUT"),
                # ほかのリソースへの操作は、その種類を宣言していれば通す（構成の反映など）。
                _action("commit", "Microsoft.Network/networkManagers", "commit"),
                _action("restart", "Microsoft.Compute/virtualMachines", "restart"),
            ]
        }
    )

    found = plan.outside_declared_types(
        changes,
        declared={subscription, "Microsoft.Network/networkManagers"},
        resource_providers={"microsoft.insights"},
    )

    assert sorted(_addresses(found)) == ["not-post", "restart", "undeclared", "unregister"]
    assert plan.outside_declared_types(changes[:1], declared=set()) == changes[:1]

    # 登録の操作を定義から外す（サブスクリプションを基盤から外したとき）。
    # 登録は取り消さないので通す。
    removed = _action("removed", subscription, "providers/Microsoft.Insights/register")
    removed["change"].update(actions=["delete"], before=removed["change"]["after"], after=None)
    assert not plan.outside_declared_types(
        plan.read_changes({"resource_changes": [removed]}),
        declared=set(),
        resource_providers={"microsoft.insights"},
    )


def _policy_assignment(address: str, parameters: dict, actions=("create",)) -> dict:
    return {
        "address": address,
        "type": "azapi_resource",
        "change": {
            "actions": list(actions),
            "before": None,
            "after": {
                "type": "Microsoft.Authorization/policyAssignments@2024-04-01",
                "body": {"properties": {"displayName": "x", "parameters": parameters}},
            },
        },
    }


@pytest.mark.req("FR-GOV-02")
def test_placeholder_values_in_policy_assignments_are_reported() -> None:
    zero = "00000000-0000-0000-0000-000000000000"
    changes = plan.read_changes(
        {
            "resource_changes": [
                _policy_assignment("clean", {"workspace": {"value": "/subscriptions/1/x"}}),
                _policy_assignment(
                    "plan_id",
                    {"ddosPlan": {"value": f"/subscriptions/{zero}/resourceGroups/Placeholder/x"}},
                ),
                _policy_assignment("region", {"regions": {"value": ["japaneast", "changeme"]}}),
                _policy_assignment("deleted", {"x": {"value": "placeholder"}}, actions=("delete",)),
                _change("azapi_resource.other", ["create"], "Microsoft.Network/virtualNetworks"),
            ]
        }
    )

    found = plan.placeholder_values(changes)

    assert [(item.address, item.path) for item in found] == [
        ("plan_id", "body.properties.parameters.ddosPlan.value"),
        ("region", "body.properties.parameters.regions.value[1]"),
    ]


@pytest.mark.req("FR-GOV-02")
def test_wording_marker_left_in_a_message_is_reported() -> None:
    """違反のメッセージに、言い回しを入れる場所の印が残っていれば、見つける。"""
    marked = _policy_assignment("marked", {})
    marked["change"]["after"]["body"]["properties"]["nonComplianceMessages"] = [
        {"message": "Subnets {enforcementMode} have a Network Security Group."}
    ]
    worded = _policy_assignment("worded", {})
    worded["change"]["after"]["body"]["properties"]["nonComplianceMessages"] = [
        {"message": "Subnets must have a Network Security Group."}
    ]

    found = plan.placeholder_values(plan.read_changes({"resource_changes": [marked, worded]}))

    assert [(item.address, item.path) for item in found] == [
        ("marked", "body.properties.nonComplianceMessages[0].message")
    ]


# --- 基盤の削除の plan -----------------------------------------------------------

_CONFIG = Path(__file__).resolve().parents[2] / "config"


def _destroy_plan(stack: config.Stack) -> dict:
    """基盤の削除の plan の形。スタックが持てる種類のリソースが、すべて消える（後の姿がない）。"""
    return {
        "resource_changes": [
            _change(f"azapi_resource.resource_{index}", ["delete"], arm_type)
            for index, arm_type in enumerate(stack.resource_types)
        ]
    }


def _destroyed() -> list[tuple[config.Stack, str]]:
    """削除するスタックと、払い出しの名前の組。払い出しのスタックは、払い出しごとに削除する。

    払い出しの定義は、申請で増え、取り消しの後には消える。1 つもなければ、払い出しの組はない。
    """
    zones = sorted(config.read_landing_zone_files(_CONFIG))
    return [
        (stack, zone)
        for stack in config.load_stacks(_CONFIG)
        if stack.removable or stack.removable_on_request
        for zone in (zones if stack.name == ci.LANDING_ZONES_STACK else [""])
    ]


@pytest.mark.parametrize(
    ("stack", "instance"),
    _destroyed(),
    ids=lambda value: value.name if isinstance(value, config.Stack) else value,
)
def test_plan_checks_pass_when_the_platform_is_destroyed(
    stack: config.Stack, instance: str, tmp_path: Path, repo: RepoPaths
) -> None:
    """基盤の削除の plan で、plan の検査（tests/plan）が、削除するどのスタックでも落ちないこと。

    削除の plan では、すべてのリソースの「後の姿」が空になる。後の姿に何かがあることを求める検査は、
    削除のモード（--destroy）では確かめない。そうしないと、基盤の削除が、その検査で止まる
    （ハブのサブネットの適用除外の検査で、実際に止まった）。
    """
    path = tmp_path / "tfplan.json"
    path.write_text(json.dumps(_destroy_plan(stack)), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/plan",
            "--plan-json",
            str(path),
            "--stack",
            stack.name,
            "--instance",
            instance,
            "--destroy",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        cwd=repo.root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:]


# --- 作ってよい種類の一覧 -----------------------------------------------------

_RESOURCE = re.compile(r'^resource "(\w+)" "(\w+)" \{\n(.*?)^\}', re.MULTILINE | re.DOTALL)
_MODULE = re.compile(r'^module "\w+" \{\n(.*?)^\}', re.MULTILINE | re.DOTALL)
_ACTIONS = ("azapi_resource_action", "msgraph_resource_action", "terraform_data")


def _written_types(folder: Path) -> dict[str, str]:
    """フォルダーと、そこから使う部品に書いてあるリソースの種類 => 書いてある場所。"""
    found: dict[str, str] = {}
    for file in sorted(folder.glob("*.tf")):
        text = file.read_text(encoding="utf-8")
        for terraform_type, name, body in _RESOURCE.findall(text):
            if terraform_type in _ACTIONS:
                continue
            state = {}
            for key, value in re.findall(r"^  (type|url) += (.+)$", body, re.MULTILINE):
                if by_name := re.fullmatch(r"local\.(\w+)", value):
                    value = re.search(rf"^  {by_name[1]} += (.+)$", text, re.MULTILINE)[1]
                state[key] = value.strip('"')
            kind = plan.Change("", terraform_type, ("create",), None, state).arm_type
            found[kind or terraform_type] = f"{file.parent.name}/{file.name} の {name}"
        for body in _MODULE.findall(text):
            source = re.search(r'^  source += "(\.[^"]*)"', body, re.MULTILINE)
            if source:
                found |= _written_types((folder / source[1]).resolve())
    return found


@pytest.mark.req("FR-IAM-04", "NFR-SEC-04")
def test_every_resource_type_in_the_code_is_declared(repo: RepoPaths) -> None:
    """コードに書いた種類が、config/stacks.yaml にそろっていること。

    書き漏れは、実際の plan の検査でも落ちる。使う設定がリポジトリにないと、そこでは見つからない。
    """
    missing = []
    for stack in config.load_stacks(repo.config):
        declared = {kind.lower() for kind in stack.resource_types}
        for kind, place in _written_types(repo.root / "stacks" / stack.name).items():
            if kind.lower() not in declared:
                missing.append(f"{stack.name}: {kind}（{place}）")
    assert missing == []
