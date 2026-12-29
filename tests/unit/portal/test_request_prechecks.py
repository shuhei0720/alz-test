"""申請を、PR にする前に断るもの。検査や適用で落ちるもの、Azure のいまの様子と合わないもの。"""

from __future__ import annotations

import copy
import ipaddress
from typing import Any

import httpx
import pytest
import yaml

from alzkit import naming
from alzkit.arm import ArmError
from alzkit.config import Platform
from alzportal import spokes
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES
from alzportal.demo_github import DemoGitHub, DemoVault
from alzportal.demo_personas import BY_KEY
from alzportal.forms import Invalid
from alzportal.requests import Requests
from alzportal.vault import jwk

SATO = BY_KEY["sato"].principal
YAMADA = BY_KEY["yamada"].principal
REASON = "サブネットを整理して、使っていないものを片付けたい。"
SALES_FILE = "config/landing-zones/sales-portal.yaml"


@pytest.fixture(autouse=True)
def ready(hub: DemoGitHub, vault: DemoVault) -> None:
    """初期設定が済んでいる（App があり、インストールしてあり、鍵がある）。"""
    hub.exists = hub.installed = True
    tags = {"app_id": str(hub.APP_ID), "slug": hub.SLUG}
    vault.key = {"key": jwk(hub.key), "tags": tags}


def _sales() -> dict[str, Any]:
    return copy.deepcopy(LANDING_ZONES["sales-portal"]["networks"]["japaneast"])


def _vnet(platform: Platform) -> str:
    definition = LANDING_ZONES["sales-portal"]
    found = naming.landing_zone(platform, "sales-portal", definition, definition["subscription_id"])
    return str(found["networks"]["japaneast"]["virtual_network_id"]).lower()


def _refused(requests: Requests, value: dict[str, Any]) -> list[dict[str, str]]:
    with pytest.raises(Invalid) as caught:
        requests.submit(SATO, "network", "sales-portal", value, REASON)
    return caught.value.problems


def _broken(*_: Any) -> dict[str, Any]:
    asked = httpx.Request("GET", "https://management.azure.com/x/virtualNetworks/y")
    raise ArmError(httpx.Response(500, json={"error": {"code": "Busy"}}, request=asked))


# --- VNet とサブネット -------------------------------------------------------------


@pytest.mark.req("FR-VND-04")
def test_vended_vnet_cannot_be_removed_with_a_request(requests: Requests, hub: DemoGitHub) -> None:
    """VNet を外すと、中のリソースごと消える。申請では断り、基盤管理者に頼んでもらう。"""
    problems = _refused(requests, {"networks": {"japanwest": {"size": 24}}})

    assert problems == [
        {
            "location": "/networks",
            "message": (
                "払い出した VNet（japaneast）は、申請では外せません。"
                "中のリソースを片付けてから、基盤管理者に、VNet の返却を頼んでください"
            ),
        }
    ]
    assert hub.pulls == {}


@pytest.mark.req("FR-VND-04", "FR-PRT-03")
def test_vended_subnets_keep_their_names_and_sizes(requests: Requests, hub: DemoGitHub) -> None:
    """作った後のサブネットは、利用者に任せている。大きさを変えても、Azure は変わらない。"""
    form = requests.form("network", "sales-portal")
    regions = form["schema"]["properties"]["networks"]["properties"]
    # 払い出したサブネットは、名前と大きさを押せない（画面は、開いたときからある項目を固める）。
    assert regions["japaneast"]["properties"]["subnets"]["x-kept"] is True
    assert (
        "外せるのは、中が空のときだけ"
        in regions["japaneast"]["properties"]["subnets"]["description"]
    )
    # VNet のないリージョンは、固めない。
    assert "x-kept" not in regions["japanwest"]["properties"]["subnets"]

    sales = _sales()
    sales["subnets"][1]["size"] = 26
    problems = _refused(requests, {"networks": {"japaneast": sales}})

    assert problems == [
        {
            "location": "/networks/japaneast/subnets/1/size",
            "message": (
                "払い出したサブネットの大きさは、変えられません（いまは /27）。"
                "大きいサブネットが要るときは、サブネットを足してください"
            ),
        }
    ]
    assert hub.pulls == {}


@pytest.mark.req("FR-VND-04")
def test_subnet_is_removed_only_when_nothing_uses_it(
    requests: Requests, hub: DemoGitHub, azure: DemoAzure, platform: Platform
) -> None:
    """使われているサブネットは、Azure が消せない（適用が失敗する）。何が使っているかを知らせる。"""
    vnet = _vnet(platform)
    azure.subnet_uses[f"{vnet}/snet-data"] = {
        "ipConfigurations": [{"id": f"{vnet}/nic-1"}, {"id": f"{vnet}/nic-2"}],
        "privateEndpoints": [{"id": f"{vnet}/pe-1"}],
    }
    sales = _sales()
    kept = {**sales, "subnets": [sales["subnets"][0]]}

    problems = _refused(requests, {"networks": {"japaneast": kept}})

    assert problems == [
        {
            "location": "/networks/japaneast/subnets",
            "message": (
                "サブネット snet-data は、使われているので消せません"
                "（IP 構成（NIC など）2 個、プライベートエンドポイント 1 個）。"
                "中のリソースを消すか移してから、出し直してください"
            ),
        }
    ]
    assert hub.pulls == {}
    # 空になれば、消せる。
    azure.subnet_uses.clear()
    requests.submit(SATO, "network", "sales-portal", {"networks": {"japaneast": kept}}, REASON)
    (pull,) = hub.pulls.values()
    assert "snet-data" not in pull["changed"][SALES_FILE]


@pytest.mark.req("FR-VND-04")
def test_subnet_removal_waits_when_the_vnet_cannot_be_read(
    requests: Requests, hub: DemoGitHub
) -> None:
    """空かを確かめられないうちは、消す申請を受け付けない。足すだけなら、進める。"""
    requests._prechecks._networks = _broken
    sales = _sales()

    problems = _refused(
        requests, {"networks": {"japaneast": {**sales, "subnets": sales["subnets"][:1]}}}
    )

    assert [problem["location"] for problem in problems] == ["/networks/japaneast/subnets"]
    assert problems[0]["message"].startswith("いま、Azure の VNet を読めないので")
    assert hub.pulls == {}
    added = {**sales, "subnets": [*sales["subnets"], {"name": "snet-batch", "size": 28}]}
    assert requests.submit(
        SATO, "network", "sales-portal", {"networks": {"japaneast": added}}, REASON
    ).url


@pytest.mark.req("FR-VND-04")
def test_subnets_to_add_must_fit_what_is_free_in_the_vnet(
    requests: Requests, hub: DemoGitHub, azure: DemoAzure, platform: Platform
) -> None:
    """定義の上では入っても、利用者が作ったサブネットが空きを使っていると、Azure では入らない。"""
    vnet = _vnet(platform)
    found = azure.virtual_network(vnet)
    assert found is not None
    # 空いている範囲を、利用者が作ったサブネットで埋める（/27 だけ残す）。
    free = sorted(spokes.free_space(found), key=lambda block: block.prefixlen)
    left = free.pop()
    azure.user_subnets[vnet] = [
        {"name": f"snet-user-{index}", "addressPrefix": str(block)}
        for index, block in enumerate(free)
    ]
    assert left.prefixlen == 27
    sales = _sales()
    added = {**sales, "subnets": [*sales["subnets"], {"name": "snet-batch", "size": 26}]}

    problems = _refused(requests, {"networks": {"japaneast": added}})

    assert problems == [
        {
            "location": "/networks/japaneast/subnets",
            "message": (
                "足すサブネット（/26）が、VNet の空きに入りません（いちばん大きい空きは /27。"
                "利用者が作ったサブネットも、空きを使っています）。"
                "サブネットを小さくするか、VNet を広げてください"
            ),
        }
    ]
    assert hub.pulls == {}
    # 空きに入る大きさなら、通る。同じ申請で VNet を広げるときは、空きが増えるので確かめない。
    added["subnets"][-1]["size"] = 27
    assert requests.submit(
        SATO, "network", "sales-portal", {"networks": {"japaneast": added}}, REASON
    )


@pytest.mark.req("FR-VND-04")
def test_subnet_to_add_does_not_take_the_name_of_one_a_user_made(
    requests: Requests, hub: DemoGitHub, azure: DemoAzure, platform: Platform
) -> None:
    """同じ名前で足すと、適用が、利用者のサブネットを書き換えに行く。"""
    vnet = _vnet(platform)
    found = azure.virtual_network(vnet)
    assert found is not None
    block = next(spokes.free_space(found)[0].subnets(new_prefix=28))
    azure.user_subnets[vnet] = [{"name": "snet-Batch", "addressPrefix": str(block)}]
    sales = _sales()
    added = {**sales, "subnets": [*sales["subnets"], {"name": "snet-batch", "size": 28}]}

    # VNet を同じ申請で広げるときも、名前の重なりは変わらない。
    for network in (added, {**added, "size": sales["size"] - 1}):
        problems = _refused(requests, {"networks": {"japaneast": network}})

        assert problems == [
            {
                "location": "/networks/japaneast/subnets",
                "message": (
                    "サブネット snet-batch は、Azure の VNet に、もうあります"
                    "（利用者が作ったもの）。別の名前にしてください"
                ),
            }
        ]
    assert hub.pulls == {}


def test_free_space_leaves_out_every_subnet_and_packs_by_size() -> None:
    network = {
        "properties": {
            "addressSpace": {"addressPrefixes": ["10.0.0.0/24", "10.0.4.0/26"]},
            "subnets": [
                {"name": "a", "properties": {"addressPrefix": "10.0.0.0/26"}},
                {"name": "b", "properties": {"addressPrefixes": ["10.0.0.128/27"]}},
            ],
        }
    }

    free = spokes.free_space(network)

    assert sorted(str(block) for block in free) == [
        "10.0.0.160/27",
        "10.0.0.192/26",
        "10.0.0.64/26",
        "10.0.4.0/26",
    ]
    assert spokes.fits(free, [26, 26, 26, 27])
    assert not spokes.fits(free, [25])
    assert spokes.largest(free) == 26
    left = spokes.without(free, ipaddress.ip_network("10.0.0.192/27"))
    assert sorted(str(block) for block in left) == [
        "10.0.0.160/27",
        "10.0.0.224/27",
        "10.0.0.64/26",
        "10.0.4.0/26",
    ]


# --- 取り消しと廃止 ---------------------------------------------------------------


@pytest.mark.req("FR-PRT-02")
def test_cancelled_landing_zone_takes_no_request(requests: Requests, hub: DemoGitHub) -> None:
    definition = {**LANDING_ZONES["sales-portal"], "removed": True}
    hub.files[SALES_FILE] = yaml.safe_dump(definition, allow_unicode=True)

    with pytest.raises(Invalid) as caught:
        requests.submit(SATO, "budget", "sales-portal", {"budget": 90000}, REASON)

    assert caught.value.problems == [
        {
            "location": "",
            "message": (
                "この払い出しは、取り消してあるので、申請できません。"
                "使い直すときは、基盤管理者に問い合わせてください"
            ),
        }
    ]
    assert hub.pulls == {}


@pytest.mark.req("FR-PRT-02")
def test_decommissioned_landing_zone_takes_only_the_undo(
    requests: Requests, hub: DemoGitHub
) -> None:
    definition = {**LANDING_ZONES["sales-portal"], "decommissioned": True}
    hub.files[SALES_FILE] = yaml.safe_dump(definition, allow_unicode=True)

    with pytest.raises(Invalid) as caught:
        requests.submit(SATO, "budget", "sales-portal", {"budget": 90000}, REASON)

    assert caught.value.problems == [
        {
            "location": "",
            "message": (
                "この払い出しは、廃止してあるので、この申請はできません。使い直すときは、先に、"
                "「サブスクリプションの廃止」の申請で、廃止を戻してください"
            ),
        }
    ]
    assert hub.pulls == {}
    # 廃止を戻す申請は、受け付ける。
    assert requests.submit(SATO, "retire", "sales-portal", {}, REASON).url


# --- 進行中の申請との取り合い -------------------------------------------------------


def _new(name: str, size: int, subscription: str) -> dict[str, Any]:
    return {
        "name": name,
        "display_name": f"{name} の見本",
        "owner": "yamada@example.com",
        "management_group": "corp",
        "subscription_id": subscription,
        "budget": 20000,
        "access": [{"principal_id": YAMADA.object_id, "principal_type": "User", "role": "owner"}],
        "networks": {"japaneast": {"size": size}},
    }


@pytest.mark.req("FR-PRT-28")
def test_requests_in_progress_share_the_free_space(requests: Requests, hub: DemoGitHub) -> None:
    """承認を待っている申請は、まだ Azure の空きを使っていない。合わせて入るかを数える。"""
    room = {
        "japaneast": {
            "name": "east",
            "available": 512,
            "largest": 24,
            "free": ["10.10.200.0/24", "10.10.201.0/24"],
        }
    }
    requests._prechecks._room_of = lambda: room
    first = requests.submit(
        YAMADA,
        "subscription",
        "",
        _new("app-one", 24, "aaaaaaaa-0000-4000-8000-000000000011"),
        REASON,
    )
    second = requests.submit(
        YAMADA,
        "subscription",
        "",
        _new("app-two", 24, "aaaaaaaa-0000-4000-8000-000000000012"),
        REASON,
    )

    with pytest.raises(Invalid) as caught:
        requests.submit(
            YAMADA,
            "subscription",
            "",
            _new("app-three", 24, "aaaaaaaa-0000-4000-8000-000000000013"),
            REASON,
        )

    (problem,) = caught.value.problems
    assert problem["location"] == "/networks/japaneast/size"
    start, end = "ほかの進行中の申請（", "）と合わせると、japaneast の空きが足りません。"
    assert problem["message"].startswith(start)
    assert problem["message"].endswith(f"{end}先の申請が終わってから、出し直してください")
    # 同じ秒に出した申請は、番号の順に並ぶ（番号は毎回変わる）。並びではなく、中身を確かめる。
    listed = problem["message"].removeprefix(start).split(end)[0].split("、")
    assert sorted(listed) == sorted([first.id, second.id])
    assert len(hub.pulls) == 2
    # 先の申請を取り下げれば、空く。
    requests.withdraw(YAMADA, first.id)
    assert requests.submit(
        YAMADA,
        "subscription",
        "",
        _new("app-three", 24, "aaaaaaaa-0000-4000-8000-000000000013"),
        REASON,
    ).url


@pytest.mark.req("FR-VND-01")
def test_subscription_asked_for_by_a_request_in_progress_is_not_given_twice(
    requests: Requests, hub: DemoGitHub
) -> None:
    subscription = "aaaaaaaa-0000-4000-8000-000000000021"
    first = requests.submit(YAMADA, "subscription", "", _new("app-one", 26, subscription), REASON)

    with pytest.raises(Invalid) as caught:
        requests.submit(YAMADA, "subscription", "", _new("app-two", 26, subscription), REASON)

    assert caught.value.problems == [
        {
            "location": "/subscription_id",
            "message": (
                f"このサブスクリプションは、進行中の申請 {first.id}（app-one）が使います。"
                "別のサブスクリプションにしてください"
            ),
        }
    ]
    assert len(hub.pulls) == 1
