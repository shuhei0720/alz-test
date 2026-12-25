"""費用と、基盤の費用の配賦。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal import costs as module
from alzportal import demo, i18n
from alzportal.costs import FAILED, PENDING, READY, Costs, allocate
from alzportal.directory import Directory, Subscription
from alzportal.records import Records

from .conftest import TODAY, sign_in

pytestmark = pytest.mark.req("FR-PRT-14", "FR-PRT-15")

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"
TANAKA = demo.BY_KEY["tanaka"].principal
SATO = demo.BY_KEY["sato"].principal


def _subscription(directory: Directory, subscription_id: str) -> Subscription:
    return next(item for item in directory.all() if item.id == subscription_id)


class Counted:
    """見本の Azure への問い合わせを数える。費用の問い合わせを、失敗させることもできる。"""

    def __init__(self, azure: demo.DemoAzure) -> None:
        self._inner = azure.transport()
        self.cost_requests = 0
        self.fail = False
        self.refused: dict[str, httpx.Response] = {}
        """サブスクリプションの ID から、費用の問い合わせに返す応答。"""

    def client(self) -> ArmClient:
        return ArmClient(
            demo.DemoCredential(),
            transport=httpx.MockTransport(self._handle),
            sleep=lambda seconds: None,
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if "Microsoft.CostManagement" in request.url.path:
            self.cost_requests += 1
            if self.fail:
                return httpx.Response(429, json={"error": {"code": "429"}})
            for subscription_id, response in self.refused.items():
                if f"/subscriptions/{subscription_id}/" in request.url.path:
                    return response
        return self._inner.handle_request(request)


# --- 配賦の式 ---------------------------------------------------------------


def test_platform_cost_is_split_in_proportion_to_each_cost() -> None:
    assert allocate(1000, {"a": 300, "b": 100}, 0) == {"a": 750, "b": 250}


def test_rounded_shares_still_add_up_to_the_total() -> None:
    shares = allocate(100, {"a": 1, "b": 1, "c": 1}, 0)

    # 33.33… ずつ。端数の 1 は、だれか 1 人に足して、合計を合わせる。
    assert sorted(shares.values()) == [33, 33, 34]
    assert sum(allocate(10.01, {"a": 1, "b": 2}, 2).values()) == pytest.approx(10.01)


def test_month_without_any_cost_is_split_evenly() -> None:
    assert allocate(900, {"a": 0, "b": 0, "c": 0}, 0) == {"a": 300, "b": 300, "c": 300}


def test_refund_does_not_earn_a_negative_share() -> None:
    assert allocate(1000, {"a": -50, "b": 200}, 0) == {"a": 0, "b": 1000}


def test_nothing_is_split_without_landing_zones() -> None:
    assert allocate(1000, {}, 0) == {}


# --- サブスクリプションの費用 -----------------------------------------------


def test_month_is_shown_against_last_month_the_budget_and_the_forecast(
    costs: Costs, directory: Directory
) -> None:
    view = costs.view(_subscription(directory, SALES))

    assert view["state"] == READY
    assert (view["month"], view["months"]) == ("2026-12", ["2026-12", "2026-11"])
    assert view["currency"] == "JPY"
    # 今月は、今日までの日が、1 日ずつ並ぶ。
    assert [day["date"] for day in view["days"]][::17] == ["2026-12-01", "2026-12-18"]
    assert view["total"] == pytest.approx(sum(day["cost"] for day in view["days"]))
    # 前月との比較は、同じ日までの分。前月の全体より小さい。
    assert 0 < view["compared"] < view["previous_total"]
    # 月末の見込みは、ここまでの 1 日あたりの平均が続くとしたもの。
    assert view["forecast"] == pytest.approx(view["total"] / 18 * 31)
    assert view["budget"] == 30000


def test_breakdowns_come_from_the_same_answer(costs: Costs, directory: Directory) -> None:
    view = costs.view(_subscription(directory, SALES))

    by = view["by"]
    assert [row["name"] for row in by["service"]] == [
        "Azure App Service",
        "SQL Database",
        "Storage",
        "Azure Monitor",
    ]
    assert {row["name"] for row in by["resource_group"]} == {
        "rg-sales-app",
        "rg-sales-data",
        "rg-sales-ops",
    }
    assert by["resource"][0]["name"].endswith("/databases/sales")
    for rows in by.values():
        assert sum(row["cost"] for row in rows) == pytest.approx(view["total"])


def test_tags_split_the_cost_by_their_values(costs: Costs, directory: Directory) -> None:
    view = costs.view(_subscription(directory, SALES), tag="env")

    assert view["tag_keys"] == ["env"]
    assert [row["name"] for row in view["by"]["tag"]] == [
        "prod",
        "staging",
        "（このタグがないもの）",
    ]
    assert sum(row["cost"] for row in view["by"]["tag"]) == pytest.approx(view["total"])


def test_last_month_is_shown_whole(costs: Costs, directory: Directory) -> None:
    view = costs.view(_subscription(directory, SALES), month="2026-11")

    assert view["month"] == "2026-11"
    assert len(view["days"]) == 30
    assert view["total"] == pytest.approx(view["previous_total"])
    # 終わった月に、見込みと、途中までの比較はない。
    assert (view["forecast"], view["compared"]) == (None, None)


def test_unknown_month_falls_back_to_this_month(costs: Costs, directory: Directory) -> None:
    assert costs.view(_subscription(directory, SALES), month="2020-01")["month"] == "2026-12"


def test_long_tail_of_resources_is_folded_by_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "KEPT", 2)
    rows = [
        ["2026-12", "/r/1", "Storage", 50.0],
        ["2026-12", "/r/2", "Storage", 40.0],
        ["2026-12", "/r/3", "Storage", 3.0],
        ["2026-12", "/r/4", "Storage", 2.0],
        ["2026-12", "/r/5", "Key Vault", 1.0],
    ]

    assert module._fold(rows) == [
        ["2026-12", "/r/1", "Storage", 50.0],
        ["2026-12", "/r/2", "Storage", 40.0],
        ["2026-12", "", "Key Vault", 1.0],
        ["2026-12", "", "Storage", 5.0],
    ]


def test_platform_subscription_has_a_budget_but_no_share(
    costs: Costs, directory: Directory, platform: Platform
) -> None:
    view = costs.view(_subscription(directory, platform.subscriptions["management"]))

    assert view["budget"] == platform.budgets["management"]
    assert view["allocation"] is None


# --- 配賦 -------------------------------------------------------------------


def test_platform_cost_is_allocated_to_the_landing_zones(costs: Costs) -> None:
    found = costs.allocation(TANAKA)

    assert (found["state"], found["month"], found["provisional"]) == (READY, "2026-12", True)
    platform = found["platform"]
    assert [row["name"] for row in platform["subscriptions"]] == [
        "管理用",
        "接続用",
        "セキュリティ用",
        "常設部分用",
    ]
    assert platform["total"] == pytest.approx(sum(r["cost"] for r in platform["subscriptions"]))
    assert platform["services"][0]["name"] == "Log Analytics"
    rows = {row["id"]: row for row in found["rows"]}
    assert set(rows) == {SALES, DATA_LAB, RECRUIT}
    assert found["rule"] == "proportional"
    assert sum(row["share"] for row in rows.values()) == pytest.approx(1)
    # 円は、1 円の単位に丸める。丸めた後の合計が、基盤の費用（の丸め）に合う。
    assert sum(row["allocated"] for row in rows.values()) == round(platform["total"])
    assert rows[DATA_LAB]["allocated"] > rows[SALES]["allocated"] > rows[RECRUIT]["allocated"]


def test_each_person_sees_only_their_own_rows(costs: Costs) -> None:
    """配賦の先は、その人が見られるサブスクリプションだけ（FR-PRT-18）。式と、基盤の費用は、同じ。"""
    mine, everything = costs.allocation(SATO), costs.allocation(TANAKA)

    assert {row["id"] for row in mine["rows"]} == {SALES, DATA_LAB}
    assert mine["platform"] == everything["platform"]
    assert mine["rows"] == [row for row in everything["rows"] if row["id"] != RECRUIT]
    # 見えている分の配賦額は、基盤の費用に、見えている割合を掛けた額（丸めの分だけ、ずれる）。
    # 本物のポータルの検査（tests/e2e/test_deployed.py）が、これに頼る。
    seen = sum(row["share"] for row in mine["rows"])
    assert seen < 1
    assert sum(row["allocated"] for row in mine["rows"]) == pytest.approx(
        mine["platform"]["total"] * seen, abs=len(mine["rows"])
    )


def test_subscription_view_carries_its_share(costs: Costs, directory: Directory) -> None:
    share = costs.view(_subscription(directory, SALES))["allocation"]
    row = next(row for row in costs.allocation(TANAKA)["rows"] if row["id"] == SALES)

    assert share == {
        "state": READY,
        "amount": row["allocated"],
        "share": row["share"],
        "platform_total": costs.allocation(TANAKA)["platform"]["total"],
    }


def test_last_month_is_final(costs: Costs) -> None:
    found = costs.allocation(TANAKA, "2026-11")

    assert (found["month"], found["provisional"]) == ("2026-11", False)


# --- 読み方 -----------------------------------------------------------------


def _costs(
    platform: Platform,
    counted: Counted,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
    **more: Any,
) -> Costs:
    options = {"run": lambda task: task(), "today": lambda: TODAY, **more}
    return Costs(platform, counted.client(), records, directory, hub.definitions, **options)


def test_cost_is_asked_twice_per_subscription_and_then_kept(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    counted = Counted(azure)
    first = _costs(platform, counted, records, directory, hub)
    sales = _subscription(directory, SALES)

    before = first.view(sales, tag="env")
    first.view(sales, month="2026-11")
    assert (
        counted.cost_requests == 2 * 7
    )  # 自分の分と、配賦のための 6 つ（基盤 4、ほかの払い出し 2）

    # ポータルが起き直しても、テーブルに置いたものを使う。Azure には聞かない。
    again = _costs(platform, counted, records, directory, hub)
    assert again.view(sales, tag="env") == before
    assert counted.cost_requests == 14


def test_stale_cost_is_read_again(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    counted, now = Counted(azure), [1_800_000_000.0]
    costs = _costs(platform, counted, records, directory, hub, clock=lambda: now[0])
    management = _subscription(directory, platform.subscriptions["management"])

    costs.view(management)
    now[0] += module.FRESH - 1
    costs.view(management)
    assert counted.cost_requests == 2

    now[0] += 2
    assert costs.view(management)["as_of"] == "2027-01-15T14:00:01+00:00"
    assert counted.cost_requests == 4


def test_kept_cost_of_an_earlier_month_is_not_used(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    counted = Counted(azure)
    management = _subscription(directory, platform.subscriptions["management"])
    _costs(platform, counted, records, directory, hub).view(management)

    january = _costs(platform, counted, records, directory, hub, today=lambda: date(2027, 1, 2))
    view = january.view(management)

    assert view["months"] == ["2027-01", "2026-12"]
    assert counted.cost_requests == 4


def test_cost_read_before_the_month_changed_is_not_used(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    counted, today = Counted(azure), [date(2026, 12, 31)]
    costs = _costs(platform, counted, records, directory, hub, today=lambda: today[0])
    management = _subscription(directory, platform.subscriptions["management"])
    costs.view(management)

    # ポータルが動いたまま、月が替わる。
    today[0] = date(2027, 1, 1)
    view = costs.view(management)

    assert (view["months"], len(view["days"])) == (["2027-01", "2026-12"], 1)
    assert counted.cost_requests == 4


def test_screen_is_not_kept_waiting_while_azure_is_read(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    """読み直しは、裏で行う。まだ 1 度も読めていない間は、「集計中」と答える。"""
    counted = Counted(azure)
    waiting: list[Callable[[], None]] = []
    costs = _costs(platform, counted, records, directory, hub, run=waiting.append)
    management = _subscription(directory, platform.subscriptions["management"])

    assert costs.view(management) == {"state": PENDING}
    assert costs.view(management) == {"state": PENDING}
    # 同じサブスクリプションを、二重に頼まない。
    assert len(waiting) == 1

    waiting.pop()()
    assert costs.view(management)["state"] == READY


def test_cost_that_cannot_be_read_is_tried_again_later(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    counted, now = Counted(azure), [1_800_000_000.0]
    counted.fail = True
    costs = _costs(platform, counted, records, directory, hub, clock=lambda: now[0])
    management = _subscription(directory, platform.subscriptions["management"])

    assert costs.view(management) == {"state": FAILED}
    asked = counted.cost_requests
    # 続けては、試さない（Azure の呼び出しの上限を、さらに使わない）。
    assert costs.view(management) == {"state": FAILED}
    assert counted.cost_requests == asked

    counted.fail = False
    now[0] += module.RETRY + 1
    assert costs.view(management)["state"] == READY


NOT_COUNTED_YET = (
    f"Given subscription {SALES} doesn't have valid WebDirect/AIRS offer type.",
    "GtmDimensionDataProvider.GetAzureSubscriptionsById returns null or empty list "
    f"for id: {SALES}",
)
"""作ったばかりのサブスクリプションに、Cost Management が 404 で返す文（実環境のもの）。

作って 1 時間後は 1 つ目、3 時間後は 2 つ目だった。"""


@pytest.mark.parametrize("message", NOT_COUNTED_YET)
def test_new_subscription_shows_no_cost_until_azure_counts_it(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
    message: str,
) -> None:
    """作ったばかりのサブスクリプションは、費用の集計にまだ出ない。失敗にしないで、費用なしで出す。

    失敗にすると、基盤の費用と配賦が、1〜2 日のあいだ、全員に出なくなる
    （2026-12-25、実環境で起きた）。断る文は時間とともに変わるので、文では見分けない。
    """
    counted, now = Counted(azure), [1_800_000_000.0]
    counted.refused[SALES] = httpx.Response(
        404, json={"error": {"code": "NotFound", "message": message}}
    )
    costs = _costs(platform, counted, records, directory, hub, clock=lambda: now[0])
    sales = _subscription(directory, SALES)
    management = _subscription(directory, platform.subscriptions["management"])

    view = costs.view(sales)
    assert (view["state"], view["counted"], view["total"]) == (READY, False, 0.0)
    assert view["currency"] == costs.view(management)["currency"]
    assert costs.view(management)["counted"] is True
    # 基盤の費用と配賦は、出る。まだ費用のない分には、費用に比例する配賦は 0。
    allocation = costs.allocation(TANAKA)
    assert allocation["state"] == READY
    assert next(row for row in allocation["rows"] if row["id"] == SALES)["allocated"] == 0

    # 集計に出たら、いつもの間隔の読み直しで、額が出る。
    del counted.refused[SALES]
    now[0] += module.FRESH + 1
    view = costs.view(sales)
    assert view["counted"] is True
    assert view["total"] > 0


def test_platform_made_today_shows_its_cost_as_zero(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    """基盤用のサブスクリプションも、作ったばかりなら、まだ集計に出ない。全部がそうでも、失敗にしない。"""
    counted = Counted(azure)
    for subscription in directory.all():
        counted.refused[subscription.id] = httpx.Response(
            404, json={"error": {"code": "NotFound", "message": NOT_COUNTED_YET[1]}}
        )
    counted.refused[platform.control_plane_subscription_id] = counted.refused[SALES]
    costs = _costs(platform, counted, records, directory, hub)

    allocation = costs.allocation(TANAKA)

    assert allocation["state"] == READY
    assert allocation["platform"]["total"] == 0
    assert allocation["currency"] == "JPY"
    view = costs.view(_subscription(directory, platform.subscriptions["management"]))
    assert (view["state"], view["counted"], view["total"]) == (READY, False, 0.0)


REFUSALS = {
    "403": httpx.Response(403, json={"error": {"code": "AuthorizationFailed", "message": "no"}}),
    "400": httpx.Response(400, json={"error": {"code": "BadRequest", "message": "Invalid query"}}),
    "500": httpx.Response(500, json={"error": {"code": "InternalServerError", "message": "x"}}),
}
"""費用なしにしない断り。権限がない、問い合わせがおかしい、Azure の側の失敗。"""


@pytest.mark.parametrize("response", REFUSALS.values(), ids=REFUSALS)
def test_landing_zone_that_cannot_be_read_does_not_stop_the_allocation(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
    response: httpx.Response,
) -> None:
    """払い出したものの費用が読めなくても、全員の配賦は出す。その分は 0 として計算し、件数を返す。

    作ったばかりのサブスクリプションは、権限が効くまで読めない。そこで全体を失敗にすると、
    1 つ払い出すたびに、全員の配賦が出なくなる。そのサブスクリプションの費用の画面は、
    読めなかったと出す。
    """
    counted, now = Counted(azure), [1_800_000_000.0]
    counted.refused[SALES] = response
    costs = _costs(platform, counted, records, directory, hub, clock=lambda: now[0])

    assert costs.view(_subscription(directory, SALES)) == {"state": FAILED}
    allocation = costs.allocation(TANAKA)
    assert (allocation["state"], allocation["unread"]) == (READY, 1)
    sales = next(row for row in allocation["rows"] if row["id"] == SALES)
    assert (sales["cost"], sales["allocated"]) == (0, 0)
    # 負担額は、通貨の最小の単位に丸めてある。足すと、基盤の費用になる。
    shared = sum(row["allocated"] for row in allocation["rows"])
    assert shared == pytest.approx(allocation["platform"]["total"], abs=1)

    # 読めるようになったら、読み直しで、額が入る。
    del counted.refused[SALES]
    now[0] += module.RETRY + 1
    allocation = costs.allocation(TANAKA)
    assert (allocation["state"], allocation["unread"]) == (READY, 0)
    assert next(row for row in allocation["rows"] if row["id"] == SALES)["cost"] > 0


@pytest.mark.parametrize("response", REFUSALS.values(), ids=REFUSALS)
def test_platform_cost_that_cannot_be_read_is_still_a_failure(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
    response: httpx.Response,
) -> None:
    """基盤の費用が読めないときは、配賦を出さない（分ける額が、分からない）。"""
    counted = Counted(azure)
    management = platform.subscriptions["management"]
    counted.refused[management] = response
    costs = _costs(platform, counted, records, directory, hub)

    assert costs.view(_subscription(directory, management)) == {"state": FAILED}
    assert costs.allocation(TANAKA) == {"state": FAILED}


def test_cost_that_was_read_is_shown_even_when_it_cannot_be_kept(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """読めた費用は、保存に失敗しても、捨てない。"""

    def broken(*args: object) -> None:
        raise RuntimeError("down")

    monkeypatch.setattr(records, "put", broken)
    costs = _costs(platform, Counted(azure), records, directory, hub)
    management = _subscription(directory, platform.subscriptions["management"])

    assert costs.view(management)["state"] == READY


def test_landing_zone_vended_after_the_allocation_waits_for_the_next_one(
    costs: Costs, directory: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配賦を計算したあとに払い出されたものは、行がない。落ちないで、待ちにする。"""
    landing = next(s for s in directory.all() if s.kind == "landing-zone")
    month = costs.view(landing)["month"]
    found = costs._allocated(month)
    assert found is not None
    others = {**found, "rows": [row for row in found["rows"] if row["id"] != landing.id]}
    monkeypatch.setattr(costs, "_allocated", lambda month: others)

    assert costs._share(landing, month) == {"state": module.PENDING}


def test_allocation_waits_until_every_cost_is_read(
    platform: Platform,
    azure: demo.DemoAzure,
    records: Records,
    directory: Directory,
    hub: demo.DemoGitHub,
) -> None:
    waiting: list[Callable[[], None]] = []
    costs = _costs(platform, Counted(azure), records, directory, hub, run=waiting.append)

    assert costs.allocation(TANAKA) == {"state": PENDING}
    while waiting:
        waiting.pop()()

    assert costs.allocation(TANAKA)["state"] == READY


# --- API --------------------------------------------------------------------


@pytest.mark.req("FR-PRT-18")
def test_costs_are_shown_only_for_subscriptions_the_person_can_see(client: TestClient) -> None:
    sign_in(client, "sato")

    assert client.get(f"/api/subscriptions/{SALES}/costs").json()["state"] == READY
    assert client.get(f"/api/subscriptions/{RECRUIT}/costs").status_code == 404
    assert {row["id"] for row in client.get("/api/costs").json()["rows"]} == {SALES, DATA_LAB}


@pytest.mark.req("FR-PRT-11")
def test_costs_are_not_shown_without_the_platform(client: TestClient) -> None:
    sign_in(client, "tanaka")
    client.post("/api/demo/state", json={"state": "none"})

    assert client.get(f"/api/subscriptions/{SALES}/costs").status_code == 409
    assert client.get("/api/costs").status_code == 409
    assert client.get("/api/insights").json() == {}


# --- 言語（ADR-0048） ----------------------------------------------------------


def test_cost_labels_follow_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "tanaka")

    english = client.get("/api/costs", headers={"Accept-Language": "en"}).json()
    view = client.get(
        f"/api/subscriptions/{SALES}/costs?tag=env", headers={"Accept-Language": "en"}
    ).json()

    assert [row["name"] for row in english["platform"]["subscriptions"]] == [
        "Management",
        "Connectivity",
        "Security",
        "Always-on part",
    ]
    assert view["by"]["tag"][-1]["name"] == "(without this tag)"


def test_folded_rest_is_marked_and_named_in_both_languages() -> None:
    """画面は、まとめた行を、名前ではなく印（`folded`）で見分ける。"""
    many = {f"service-{number}": float(100 - number) for number in range(module.SHOWN + 2)}
    one_more = {f"service-{number}": float(100 - number) for number in range(module.SHOWN + 1)}

    with i18n.using("en"):
        assert module._top(many)[-1]["name"] == "Other (2 items)"
        assert module._top(one_more)[-1]["name"] == "Other (1 item)"
    assert module._top(many)[-1]["name"] == "その他（2 件）"
    assert [row.get("folded", False) for row in module._top(many)] == [False] * module.SHOWN + [
        True
    ]
    # まとめるほどないときは、印の付いた行はない（「その他」という名前のサービスがあっても）。
    assert not any(row.get("folded") for row in module._top({"その他（共通）": 1.0}))
