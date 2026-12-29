from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from alzkit import roles
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzportal import i18n
from alzportal.auth import Principal
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_github import DemoGitHub
from alzportal.demo_personas import BY_KEY
from alzportal.directory import Directory

pytestmark = pytest.mark.req("FR-PRT-07", "FR-PRT-18")

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"


def _person(key: str) -> Principal:
    return BY_KEY[key].principal


def _levels(directory: Directory, key: str) -> dict[str, str]:
    return {item.id: item.level for item in directory.visible_to(_person(key))}


def test_user_sees_only_subscriptions_with_a_role(directory: Directory) -> None:
    assert _levels(directory, "sato") == {SALES: "owner", DATA_LAB: "reader"}


def test_role_on_a_resource_group_does_not_count(directory: Directory) -> None:
    """鈴木さんは、営業ポータルのリソースグループにだけロールを持つ。"""
    assert _levels(directory, "suzuki") == {RECRUIT: "contributor"}


def test_person_without_roles_sees_nothing(directory: Directory) -> None:
    assert _levels(directory, "yamada") == {}


def test_admin_sees_everything(directory: Directory, platform: Platform) -> None:
    levels = _levels(directory, "tanaka")

    assert set(levels) == {SALES, DATA_LAB, RECRUIT, *platform.subscriptions.values()}
    assert set(levels.values()) == {"admin"}


def test_only_owner_and_contributor_can_request(directory: Directory) -> None:
    can = {item.id: item.can_request for item in directory.visible_to(_person("sato"))}

    assert can == {SALES: True, DATA_LAB: False}


def test_subscriptions_are_named_from_the_configuration(
    directory: Directory, platform: Platform
) -> None:
    by_id = {item.id: item for item in directory.all()}

    # 既存のサブスクリプションを使う払い出しは、定義の ID で見分ける。
    assert (by_id[SALES].kind, by_id[SALES].display_name) == ("landing-zone", "営業ポータル")
    assert by_id[SALES].landing_zone == "sales-portal"
    # 新しく作った払い出しは、名前の決まりで見分ける。
    assert (by_id[DATA_LAB].kind, by_id[DATA_LAB].display_name) == (
        "landing-zone",
        "データ分析基盤",
    )
    assert by_id[DATA_LAB].management_group == "Corp"
    management = by_id[platform.subscriptions["management"]]
    assert (management.kind, management.display_name) == ("platform", "管理用")


def test_find_returns_only_what_the_person_can_see(directory: Directory) -> None:
    sato = _person("sato")

    found = directory.find(sato, SALES.upper())

    assert found is not None and found.id == SALES
    assert directory.find(sato, RECRUIT) is None


@pytest.mark.req("FR-PRT-11")
def test_platform_is_deployed_when_the_hierarchy_exists(
    directory: Directory, azure: DemoAzure
) -> None:
    assert directory.deployed() is True

    azure.state = "none"
    directory.forget()

    assert directory.deployed() is False
    # 基盤がなくても、サブスクリプションは見える。
    assert _levels(directory, "sato") == {SALES: "owner", DATA_LAB: "reader"}


class _Counting:
    """Azure への問い合わせを数える。答えは `answers` が決める。"""

    def __init__(self, answers: dict[str, list[dict]]) -> None:
        self.answers = answers
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if request.url.path.endswith("/resources"):
            return httpx.Response(200, json={"data": self.answers["subscriptions"]})
        return httpx.Response(200, json={"value": self.answers["assignments"]})


def _directory(platform: Platform, handler: Callable[[httpx.Request], httpx.Response]) -> Directory:
    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handler))
    return Directory(platform, arm, dict)


def _assignment(scope: str, role: str) -> dict:
    return {"properties": {"scope": scope, "roleDefinitionId": roles.definition_id(role)}}


def test_strongest_role_wins_and_inherited_roles_count(platform: Platform) -> None:
    """管理グループからの継承と、グループへの割り当ても、Azure が答えに入れる。"""
    handler = _Counting(
        {
            "subscriptions": [{"id": SALES, "name": "sales", "state": "Enabled", "groups": []}],
            "assignments": [
                _assignment(f"/subscriptions/{SALES}", roles.READER),
                _assignment(
                    "/providers/Microsoft.Management/managementGroups/alz", roles.CONTRIBUTOR
                ),
                _assignment(f"/subscriptions/{SALES}/resourceGroups/rg-app", roles.OWNER),
            ],
        }
    )

    assert _levels(_directory(platform, handler), "sato") == {SALES: "contributor"}


def _one_refused(status: int) -> Callable[[httpx.Request], httpx.Response]:
    """サブスクリプションは 2 つ。DATA_LAB の割り当てを読むと、`status` で断られる。"""
    subscriptions = [
        {"id": SALES, "name": "sales", "state": "Enabled", "groups": []},
        {"id": DATA_LAB, "name": "data-lab", "state": "Enabled", "groups": []},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resources"):
            return httpx.Response(200, json={"data": subscriptions})
        if DATA_LAB in request.url.path:
            return httpx.Response(status, json={"error": {"code": "x", "message": "x"}})
        return httpx.Response(
            200, json={"value": [_assignment(f"/subscriptions/{SALES}", roles.READER)]}
        )

    return handler


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_subscription_whose_roles_cannot_be_read_is_not_shown(
    platform: Platform, status: int
) -> None:
    """作ったばかりのサブスクリプションは、ポータルの ID の権限が効くまで、読めないことがある。

    その 1 つを見えないものとして扱い、ほかは、いつもどおり見せる。失敗にすると、
    1 つ払い出すたびに、基盤管理者ではない全員の画面が、読めなくなる。
    """
    assert _levels(_directory(platform, _one_refused(status)), "sato") == {SALES: "reader"}


def test_other_failures_to_read_roles_are_not_hidden(platform: Platform) -> None:
    """断られた（権限がない、まだない）のとは違う失敗は、見えないことにしない。"""
    with pytest.raises(ArmError):
        _levels(_directory(platform, _one_refused(400)), "sato")


def test_a_renamed_subscription_is_still_found_by_its_tag(platform: Platform) -> None:
    """新しく作ったサブスクリプションの名前を所有者が変えても、払い出しのスタックが付けたタグで見分ける。"""
    handler = _Counting(
        {
            "subscriptions": [
                {
                    "id": DATA_LAB,
                    "name": "分析チームの環境",
                    "state": "Enabled",
                    "groups": [],
                    "landing_zone": "data-lab",
                }
            ],
            "assignments": [],
        }
    )
    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handler))
    directory = Directory(platform, arm, lambda: {"data-lab": {"display_name": "データ分析基盤"}})

    (found,) = directory.all()
    assert (found.kind, found.landing_zone, found.display_name) == (
        "landing-zone",
        "data-lab",
        "データ分析基盤",
    )


def test_answers_are_remembered(platform: Platform) -> None:
    handler = _Counting(
        {
            "subscriptions": [{"id": SALES, "name": "sales", "state": "Enabled", "groups": []}],
            "assignments": [_assignment(f"/subscriptions/{SALES}", roles.OWNER)],
        }
    )
    directory = _directory(platform, handler)

    _levels(directory, "sato")
    asked = len(handler.paths)
    _levels(directory, "sato")
    assert len(handler.paths) == asked

    directory.forget()
    _levels(directory, "sato")
    assert len(handler.paths) == asked * 2


def test_remembered_subscriptions_are_named_in_each_language(
    platform: Platform, arm: ArmClient, hub: DemoGitHub
) -> None:
    """覚えておくのは、Azure から読んだものだけ。呼び名は、見る人の言語で付ける。"""
    directory = Directory(platform, arm, hub.definitions, remember=60)
    management = platform.subscriptions["management"]

    def name() -> str:
        return next(item.display_name for item in directory.all() if item.id == management)

    assert name() == "管理用"
    with i18n.using("en"):
        assert name() == "Management"
    assert name() == "管理用"
