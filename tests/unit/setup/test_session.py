"""初期設定の作業。画面から頼まれた順に、最後まで進むこと。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from alzkit.paths import RepoPaths
from alzsetup import session as module
from alzsetup.session import IDLE_SECONDS, Session, serve
from tests.setup_world import SECTION, SUBSCRIPTIONS, World
from tests.unit.setup.page import PageSide


@pytest.fixture
def start(repo: RepoPaths) -> Callable[..., PageSide]:
    def begin(case: str = "", *, signed_in: bool = True) -> PageSide:
        world = World(repo, case=case)
        page = PageSide(world)
        if signed_in:
            world.signed_in.set()
            world.signed_in_again.set()
        world.work(page.key)
        page.until(lambda message: message["state"]["signin"]["prompt"] or signed_in)
        page.ask("hello", pem=world.pem, app_id=1, slug="alz-portal-sample")
        if signed_in:
            page.until(lambda message: message["state"]["person"])
        return page

    return begin


def _answers(page: PageSide) -> dict[str, Any]:
    answers: dict[str, Any] = page.ask("options")["answers"]
    ids = list(SUBSCRIPTIONS)
    answers["subscriptions"] = dict(zip(answers["subscriptions"], ids, strict=False))
    if answers["user_domain"] is None:  # 選ぶまで進めない。ここでは「使わない」を選ぶ。
        answers["user_domain"] = ""
    return answers


@pytest.mark.req("FR-SET-02", "FR-SET-04")
def test_setup_goes_from_the_code_to_a_portal(start: Callable[..., PageSide]) -> None:
    page = start(signed_in=False)
    message = page.read()
    assert message and message["state"]["signin"]["prompt"]["code"]
    page.world.signed_in.set()
    page.until(lambda found: found["state"]["person"])

    answers = _answers(page)
    assert page.ask("check", **answers)["faults"] == []
    assert page.ask("run", **answers) == {"faults": []}
    for _ in range(3000):
        if page.world.runs[0]["status"] == "completed":
            break
        module.time.sleep(0.01)
    assert page.world.runs[0]["conclusion"] == "success"
    assert page.world.committed
    # やり取りのブランチは、残らない。
    assert page.world.files == {}


@pytest.mark.req("FR-SET-02")
def test_nothing_works_before_signing_in(start: Callable[..., PageSide]) -> None:
    page = start(signed_in=False)
    for name in ("options", "retry"):
        with pytest.raises(RuntimeError, match="サインインしてください"):
            page.ask(name)


def test_choices_left_out_are_pointed_at(start: Callable[..., PageSide]) -> None:
    page = start()
    answers = page.ask("options")["answers"]
    faults = page.ask("run", **answers)["faults"]
    assert {fault["field"] for fault in faults} >= {"subscriptions.control_plane"}
    message = page.read()
    assert message and message["state"]["run"] is None


def test_values_of_the_original_environment_are_not_offered(
    start: Callable[..., PageSide],
) -> None:
    """ひな形に入っている値を、そのまま使わせない。連絡先は、サインインした人から始める。"""
    answers = start().ask("options")["answers"]
    assert set(answers["subscriptions"].values()) == {""}
    assert answers["contacts"] == ["admin@contoso.onmicrosoft.com"]
    # 「使わない」のまま、気づかずに進ませない。1 つしかない請求先は、入れておく。
    assert answers["user_domain"] is None
    assert answers["billing_scope"] == SECTION


@pytest.mark.req("FR-SET-02")
def test_billing_scope_and_domain_are_not_left_unchosen(
    start: Callable[..., PageSide],
) -> None:
    page = start()
    unchosen = dict.fromkeys(("billing_scope", "user_domain"))
    faults = page.ask("check", **(_answers(page) | unchosen))["faults"]
    assert [fault["field"] for fault in faults] == ["billing_scope", "user_domain"]


@pytest.mark.parametrize(("names", "chosen"), [("", ""), ("a", "a"), ("ab", None)])
def test_only_billing_scope_is_chosen_from_the_start(names: str, chosen: str | None) -> None:
    """2 つ以上あるときは、払う相手を勝手に決めない。"""
    assert module._default_scope([{"id": name, "name": name} for name in names]) == chosen


@pytest.mark.req("FR-SET-02")
def test_personal_account_signs_in_once_more_and_is_not_offered_as_a_contact(
    start: Callable[..., PageSide],
) -> None:
    """個人の Microsoft アカウント。2 回目のコードの理由を画面に渡し、通知先には勧めない。"""
    page = start("personal", signed_in=False)
    page.world.signed_in.set()
    message = page.until(
        lambda found: (found["state"]["signin"]["prompt"] or {}).get("code") == "SAMPLE456"
    )
    assert message["state"]["signin"]["again"] == "Contoso"
    assert message["state"]["person"] is None

    page.world.signed_in_again.set()
    message = page.until(lambda found: found["state"]["person"])
    assert message["state"]["person"]["account"] == "someone@outlook.example"
    assert message["state"]["signin"]["again"] == ""
    assert page.ask("options")["answers"]["contacts"] == []


def test_existing_platform_in_the_tenant_is_shown(start: Callable[..., PageSide]) -> None:
    assert start("installed").ask("options")["installed"] == ["alz"]
    assert start().ask("options")["installed"] == []


@pytest.mark.req("FR-GOV-01", "FR-SET-04")
def test_name_already_used_by_a_management_group_with_contents_is_pointed_at(
    start: Callable[..., PageSide],
) -> None:
    """前からある管理グループを最上位にはできない。何かを作る前に、名前の入力欄で言う。"""
    page = start("in_use")
    answers = _answers(page)

    for command in ("check", "run"):
        faults = page.ask(command, **answers)["faults"]
        assert [fault["field"] for fault in faults] == ["root_id"]
        assert "管理グループ Production" in faults[0]["message"]
    assert page.world.runs == [] or page.world.runs[0]["status"] != "completed"

    # 名前を変えれば、進める。
    assert page.ask("check", **(answers | {"root_id": "contoso"}))["faults"] == []


def test_person_chooses_the_tenant(start: Callable[..., PageSide], repo: RepoPaths) -> None:
    world = World(repo, case="tenants")
    page = PageSide(world)
    world.signed_in.set()
    world.work(page.key)
    message = page.until(lambda found: found["state"]["signin"]["tenants"])
    tenants = message["state"]["signin"]["tenants"]
    assert [item["name"] for item in tenants] == ["Contoso", "Fabrikam"]
    page.ask("tenant", id=tenants[1]["id"])
    state = page.until(lambda found: found["state"]["person"])["state"]
    assert state["person"]["tenant"] == "Fabrikam"


@pytest.mark.req("FR-SET-04")
def test_settings_are_chosen_again_after_a_failure(start: Callable[..., PageSide]) -> None:
    page = start("refused")
    answers = _answers(page) | {"billing_scope": SECTION}
    page.ask("run", **answers)
    state = page.until(lambda found: found["state"]["run"]["state"] == "failed")["state"]
    errors = [step["error"] for step in state["run"]["steps"] if step["error"]]
    assert "請求先" in errors[0]["ja"] and "billing scope" in errors[0]["en"]

    page.ask("change")
    again = page.ask("options")["answers"]
    assert again == answers
    page.ask("run", **(again | {"billing_scope": ""}))
    page.until(lambda found: found["state"]["run"]["state"] != "failed")


def test_running_work_cannot_be_replaced(repo: RepoPaths) -> None:
    session = Session(World(repo).services())

    class Running:
        class progress:
            state = "running"

    session.runner = Running()  # type: ignore[assignment]
    for name, body in (("change", {}), ("signin", {"tenant": ""})):
        command = module.Command(1, name, body, "ja")
        assert "もう始まっています" in session.handle(command)["error"]


@pytest.mark.req("FR-SET-03")
def test_strong_permissions_do_not_outlive_the_run(repo: RepoPaths) -> None:
    """画面から何も届かないまま終わるときも、取り消されたときも、作業の間の権限を外す。"""
    world = World(repo)
    session = Session(world.services())
    restored: list[bool] = []

    class Access:
        held = True

        def restore(self) -> None:
            restored.append(True)

    session.access = Access()  # type: ignore[assignment]
    now = iter([0.0, 1.0, float(IDLE_SECONDS) + 2])
    page = PageSide(world)
    assert not serve(
        world.channel(page.key), session, clock=lambda: next(now), sleep=lambda _: None
    )
    assert restored == [True]
    assert world.files == {}

    def cancelled(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        serve(world.channel(page.key), session, sleep=cancelled)
    assert restored == [True, True]
