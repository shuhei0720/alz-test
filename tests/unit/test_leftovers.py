"""基盤を削除するときの、Terraform では消えないものの片付け。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from alzkit import config, credential, leftovers, naming
from alzkit.__main__ import main
from alzkit.arm import ArmClient, ArmWriter
from alzkit.detach import Step
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

SCANNER, SQL, STORAGE, PERSON = "scanner-id", "sql-id", "storage-id", "person-id"
READER = "/providers/Microsoft.Authorization/roleDefinitions/acdd72a7-3385-48ef-bd42-f606fba81ae7"
SHOP = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def platform(repo: RepoPaths) -> config.Platform:
    return config.load(repo.config)


class FakeAzure:
    """読むものを辞書で持ち、消した順と、変えた内容を覚える、メモリ上の Azure。"""

    def __init__(self, found: dict[str, Any]) -> None:
        self.found = {path.lower(): body for path, body in found.items()}
        self.deleted: list[tuple[str, str]] = []
        self.patched: list[tuple[str, dict[str, Any]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "DELETE":
            self.deleted.append((path, request.headers.get("If-Match", "")))
            return httpx.Response(204)
        if request.method == "PATCH":
            self.patched.append((path, json.loads(request.content)))
            return httpx.Response(200, json={})
        if path.lower() in self.found:
            return httpx.Response(200, json=self.found[path.lower()])
        return httpx.Response(404, json={"error": {"code": "ResourceNotFound", "message": "-"}})

    def client(self, kind: type[ArmClient] = ArmWriter) -> ArmClient:
        return kind(FakeCredential(), transport=httpx.MockTransport(self.handler))


def _defender(subscription_id: str, tier: str = "Free", by: str = "Security Center") -> dict:
    """有料のプランを使ったサブスクリプション。人が付けたロールの割り当ても 1 つある。"""
    scope = f"/subscriptions/{subscription_id}"
    security = f"{scope}/providers/Microsoft.Security"
    authorization = f"{scope}/providers/Microsoft.Authorization"

    def role(name: str, principal: str, at: str = scope, definition: str = READER) -> dict:
        return {
            "id": f"{at}/providers/Microsoft.Authorization/roleAssignments/{name}",
            "properties": {
                "principalId": principal,
                "scope": at,
                "roleDefinitionId": f"{scope}{definition}",
                "principalType": "ServicePrincipal",
            },
        }

    vm_scanner = f"/providers/Microsoft.Authorization/roleDefinitions/{leftovers.VM_SCANNER_ROLE}"
    return {
        f"{security}/pricings": {
            "value": [
                {"name": "FoundationalCspm", "properties": {"pricingTier": "Standard"}},
                {"name": "CloudPosture", "properties": {"pricingTier": tier}},
            ]
        },
        f"{security}/pricings/CloudPosture/securityOperators": {
            "value": [
                {
                    "id": f"{security}/pricings/CloudPosture/securityOperators/Cspm",
                    "identity": {"principalId": SCANNER},
                }
            ]
        },
        f"{security}/dataScanners": {
            "value": [
                {
                    "id": f"{security}/dataScanners/StorageDataScanner",
                    "identity": {"principalId": STORAGE},
                }
            ]
        },
        f"{authorization}/policyAssignments/{leftovers.SQL_PROTECTION}": {
            "id": f"{authorization}/policyAssignments/{leftovers.SQL_PROTECTION}",
            "identity": {"principalId": SQL},
            "properties": {"metadata": {"assignedBy": by}},
        },
        f"{authorization}/roleAssignments": {
            "value": [
                role("of-scanner", SCANNER),
                role("of-sql", SQL),
                role("of-storage", STORAGE),
                role("of-vm-scanner", "vm-scanner-id", definition=vm_scanner),
                # 利用者が、自分のスキャンの仕組みに付けたもの。
                role("own-scanner", PERSON, f"{scope}/resourceGroups/rg-own", vm_scanner),
                role("of-a-person", PERSON),
                # 管理グループの割り当ても、一覧に出る。この ID では消せないし、消すものでもない。
                role("inherited", SCANNER, at="/providers/Microsoft.Management/managementGroups/x"),
            ]
        },
    }


def _run(steps: list[Step]) -> None:
    for step in steps:
        step.run()


def _names(fake: FakeAzure) -> list[str]:
    return [path.rsplit("/", 1)[-1] for path, _ in fake.deleted]


@pytest.mark.req("FR-CICD-09", "FR-SEC-02")
def test_what_defender_made_for_itself_is_deleted_when_no_paid_plan_is_left() -> None:
    """Defender が置いたものと、その ID のロールの割り当てだけを、割り当てから先に消すこと。"""
    fake = FakeAzure(_defender(SHOP))

    with fake.client() as arm:
        _run(leftovers.defender(arm, SHOP))

    assert _names(fake) == [
        "of-scanner",
        "of-sql",
        "of-storage",
        "of-vm-scanner",
        "Cspm",
        "StorageDataScanner",
        leftovers.SQL_PROTECTION,
    ]


@pytest.mark.req("FR-SEC-02")
def test_defender_is_left_alone_while_a_paid_plan_is_on() -> None:
    """有料のプランが 1 つでも有効なら、使われているので消さないこと（利用者が足したものも）。"""
    fake = FakeAzure(_defender(SHOP, tier="Standard"))

    with fake.client() as arm:
        assert leftovers.defender(arm, SHOP) == []


@pytest.mark.req("FR-SEC-02")
def test_a_policy_assignment_a_person_made_is_left_alone() -> None:
    """同じ名前でも、人が置いたポリシーの割り当てと、その ID のロールは消さないこと。"""
    fake = FakeAzure(_defender(SHOP, by="somebody"))

    with fake.client() as arm:
        _run(leftovers.defender(arm, SHOP))

    assert leftovers.SQL_PROTECTION not in _names(fake)
    assert "of-sql" not in _names(fake)


@pytest.mark.req("FR-CICD-09")
def test_each_stack_cleans_the_subscriptions_its_identity_owns(platform: config.Platform) -> None:
    """管理のスタックは管理用とセキュリティ用、接続のスタックは接続用だけを片付けること。"""
    ids = platform.subscriptions
    with FakeAzure({}).client() as arm:

        def found(stack: str) -> list[str]:
            return leftovers.subscriptions(arm, platform, stack, "", {})

        assert found("management") == sorted({ids["management"], ids["security"]})
        assert found("connectivity") == [ids["connectivity"]]
        assert found("policy") == []


@pytest.mark.req("FR-CICD-09", "FR-VND-07")
def test_tag_of_the_landing_zone_is_removed_and_other_tags_stay(platform: config.Platform) -> None:
    """払い出しの名前のタグだけを消すこと。定義に ID がない（新しく作った）ものは、タグで探す。"""
    tags = f"/subscriptions/{SHOP}/providers/Microsoft.Resources/tags/default"
    fake = FakeAzure(
        {
            **_defender(SHOP),
            "/subscriptions": {
                "value": [
                    {"subscriptionId": SHOP, "state": "Enabled", "tags": {"landing_zone": "shop"}},
                    # 取り消した払い出し。変更できないので、触らない。
                    {"subscriptionId": "x", "state": "Disabled", "tags": {"landing_zone": "shop"}},
                    {"subscriptionId": "y", "state": "Enabled", "tags": {"landing_zone": "blog"}},
                ]
            },
            tags: {"properties": {"tags": {"landing_zone": "shop", "cost": "42"}}},
        }
    )

    with fake.client() as arm:
        steps = leftovers.after(arm, platform, "landing-zones", "shop", {"shop": {}})
        _run(steps)

    assert "landing_zone" in steps[-1].description, "探す手がかりなので、最後に消す"
    assert fake.patched == [
        (tags, {"operation": "Delete", "properties": {"tags": {"landing_zone": "shop"}}})
    ]


@pytest.mark.req("FR-VND-07")
def test_only_a_withdrawn_landing_zone_is_cleaned_while_the_platform_stays() -> None:
    """ふだんの適用で片付けるのは、取り消した払い出しと、定義を消した払い出しだけであること。"""
    definitions = {"shop": {"display_name": "店"}, "old": {"removed": True}}

    assert not leftovers.withdrawn("landing-zones", "shop", definitions)
    assert leftovers.withdrawn("landing-zones", "old", definitions)
    assert leftovers.withdrawn("landing-zones", "deleted", definitions)
    assert not leftovers.withdrawn("management", "", definitions)


@pytest.mark.req("FR-VND-07")
@pytest.mark.parametrize(
    ("removed", "args", "expected"),
    [(False, [], []), (True, [], ["shop"]), (False, ["--destroy"], ["shop"])],
)
def test_command_leaves_a_landing_zone_in_use_alone(
    repo: RepoPaths,
    monkeypatch: pytest.MonkeyPatch,
    removed: bool,
    args: list[str],
    expected: list[str],
) -> None:
    """命令は、使っている払い出しには、基盤の削除（--destroy）のときだけ触ること。"""
    asked: list[str] = []
    monkeypatch.setattr(config, "read_landing_zone_files", lambda _: {"shop": {"removed": removed}})
    monkeypatch.setattr(credential, "default_credential", lambda _: FakeCredential())
    monkeypatch.setattr(
        leftovers, "after", lambda _arm, _platform, _stack, name, _all: asked.append(name) or []
    )

    command = ["--root", str(repo.root), "leftovers", "after", "landing-zones"]
    assert main([*command, "--instance", "shop", *args]) == 0

    assert asked == expected


@pytest.mark.req("FR-CICD-09")
def test_tag_stays_while_reservations_are_kept(platform: config.Platform) -> None:
    """予約のスタックは残り、サブスクリプションをタグで探す。消すと、予約を消す変更が出る。"""
    bought = {"shop": {"purchases": [{"name": "vm"}]}}
    listed = {"subscriptionId": SHOP, "state": "Enabled", "tags": {"landing_zone": "shop"}}
    fake = FakeAzure({**_defender(SHOP), "/subscriptions": {"value": [listed]}})

    with fake.client() as arm:
        _run(leftovers.after(arm, platform, "landing-zones", "shop", bought))

    assert fake.deleted
    assert fake.patched == []


def _archive(platform: config.Platform, *states: str) -> dict[str, Any]:
    account = naming.platform_resources(platform)["log_archive_storage_account_id"]
    containers = f"{account}/blobServices/default/containers"
    found: dict[str, Any] = {
        account: {"id": account},
        containers: {"value": [{"id": f"{containers}/c{n}"} for n in range(len(states))]},
    }
    for n, state in enumerate(states):
        path = f"{containers}/c{n}/immutabilityPolicies/default"
        found[path] = {"id": path, "etag": f'"{n}"', "properties": {"state": state}}
    return found


@pytest.mark.req("FR-MGT-02", "FR-CICD-09")
def test_retention_is_released_before_the_log_archive_is_deleted(platform: config.Platform) -> None:
    """ロックしていない保持の設定を、読んだときの ETag を付けて消すこと。設定のないものは飛ばす。"""
    fake = FakeAzure(_archive(platform, "Unlocked", "Deleted", "Unlocked"))

    with fake.client() as arm:
        steps, locked = leftovers.before(arm, platform, "log-archive")
        _run(steps)

    assert not locked
    assert [etag for _, etag in fake.deleted] == ['"0"', '"2"']


@pytest.mark.req("FR-MGT-02", "FR-CICD-09")
def test_nothing_is_released_when_the_log_archive_is_locked(platform: config.Platform) -> None:
    """1 つでもロックしてあれば、書き出し先は消せないので、どの設定も外さないこと。"""
    with FakeAzure(_archive(platform, "Unlocked", "Locked")).client() as arm:
        assert leftovers.before(arm, platform, "log-archive") == ([], True)
        assert leftovers.archive_locked(arm, platform)


@pytest.mark.req("FR-CICD-09")
def test_log_archive_that_is_already_gone_needs_nothing(platform: config.Platform) -> None:
    with FakeAzure({}).client() as arm:
        assert leftovers.before(arm, platform, "log-archive") == ([], False)
        assert leftovers.before(arm, platform, "management") == ([], False)
        assert not leftovers.archive_locked(arm, platform)


def test_dry_run_only_reads() -> None:
    """読むだけのクライアント（--dry-run）でも、一覧を作れること。"""
    fake = FakeAzure(_defender(SHOP))
    with fake.client(ArmClient) as arm:
        assert len(leftovers.defender(arm, SHOP)) == 7
    assert fake.deleted == []
