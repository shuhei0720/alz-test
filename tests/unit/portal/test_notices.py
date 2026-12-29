"""定期通知（お知らせ、スコアの推移、メール）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import MAIL_SENDER
from alzportal.demo_personas import BY_KEY
from alzportal.directory import Directory
from alzportal.followups import BACKUP_KEY
from alzportal.notices import NOTICE, REQUEST, RUN, STALE, Notices, StillRunning
from alzportal.records import Records

from .conftest import PORTAL_URL, sign_in

pytestmark = pytest.mark.req("FR-PRT-17")

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"
SHARED_KEY = "1c5de8e1-f68d-6a17-e0d2-ec259c42768c"
VULNERABILITIES = "35f45c95-27cf-4e52-891f-8390d1de5828"
STORAGE_GUARDRAILS = "landingzones/Enforce-GR-Storage0"
TANAKA = BY_KEY["tanaka"].principal


def _items(records: Records, subscription_id: str) -> list[tuple[str, str, int, bool]]:
    row = records.get(NOTICE, subscription_id)
    assert row is not None
    return [
        (item["kind"], item["key"], item["total"], item["new"]) for item in json.loads(row["Items"])
    ]


# --- 集める -----------------------------------------------------------------


def test_high_risks_are_noticed_per_subscription_with_new_ones_first(
    notices: Notices, records: Records
) -> None:
    result = notices.run()

    # 前回のお知らせに出ていた項目（共有キー）は、新しいものに数えない。
    assert _items(records, SALES) == [
        ("policy", STORAGE_GUARDRAILS, 1, True),
        ("security", SHARED_KEY, 1, False),
    ]
    # 新しいものの中では、セキュリティを先に、リソースの多いものを先に。
    assert _items(records, DATA_LAB) == [
        ("security", VULNERABILITIES, 2, True),
        ("security", SHARED_KEY, 1, True),
    ]
    # 期限の近い適用除外は、ほかの項目より先に。
    assert _items(records, RECRUIT) == [
        ("exemption", "exemption:campaign-site-without-cmk", 0, True),
        ("policy", STORAGE_GUARDRAILS, 1, True),
    ]
    assert result["Notified"] == 3
    assert result["Items"] == 6


def test_exemptions_near_their_end_come_first_on_their_landing_zone(
    notices: Notices, records: Records
) -> None:
    sales = next(item for item in notices._directory.all() if item.id == SALES).landing_zone
    definitions = {
        name: {**item, "exemptions": []} for name, item in notices._landing_zones().items()
    }
    first = notices._landing_zones()[sales]["exemptions"][0]
    definitions[sales]["exemptions"] = [
        {**first, "name": "later", "expires": "2027-03-01"},
        {**first, "name": "soon", "expires": "2027-01-31"},
        {**first, "name": "past", "expires": "2027-01-09"},
        {key: value for key, value in first.items() if key != "expires"} | {"name": "open"},
    ]
    now = datetime(2027, 1, 10, 3, tzinfo=UTC).timestamp()
    due = Notices(
        notices._platform,
        notices._directory,
        notices._posture,
        records,
        lambda: definitions,
        portal_url=PORTAL_URL,
        clock=lambda: now,
    )

    due.run()

    # 30 日以内のものと、過ぎたものだけ。期限の早い順に、ほかの項目より先に。
    found = _items(records, SALES)
    assert found[:2] == [
        ("exemption", "exemption:past", 0, True),
        ("exemption", "exemption:soon", 0, True),
    ]
    assert all(kind != "exemption" for kind, *_ in found[2:])
    soon = json.loads(records.get(NOTICE, SALES)["Items"])[1]
    assert (soon["title"], soon["expires"], soon["days_left"]) == ("soon", "2027-01-31", 21)
    assert all(kind != "exemption" for kind, *_ in _items(records, RECRUIT))


def test_policy_is_noticed_only_when_named_important(
    notices: Notices, records: Records, platform: Any
) -> None:
    unnamed = Notices(
        platform,
        notices._directory,
        notices._posture,
        records,
        notices._landing_zones,
        portal_url=PORTAL_URL,
    )

    unnamed.run()

    assert [kind for kind, *_ in _items(records, SALES)] == ["security"]
    assert [kind for kind, *_ in _items(records, RECRUIT)] == ["exemption"]


def test_subscription_without_risks_has_an_empty_notice(notices: Notices, records: Records) -> None:
    notices.run()

    management = notices._platform.subscriptions["management"]
    assert records.get(NOTICE, management)["Total"] == 0


def test_score_of_the_day_is_kept_for_the_trend(notices: Notices, records: Records) -> None:
    notices.run()

    history = notices.history(SALES)
    assert history[-1]["score"] == 62
    assert len(history) == 9
    assert [point["date"] for point in history] == sorted(point["date"] for point in history)


def test_nothing_is_gathered_without_the_platform(
    client: TestClient, notices: Notices, records: Records, azure: DemoAzure
) -> None:
    sign_in(client, "tanaka").post("/api/demo/state", json={"state": "none"})

    assert notices.run() == {
        "Subscriptions": 0,
        "Notified": 0,
        "Items": 0,
        "Mail": False,
        "Sent": 0,
    }
    # お知らせを書かない（前回の分が残っていても、画面には出さない）。
    assert records.get(NOTICE, RECRUIT) is None
    assert azure.mails == []
    assert client.get("/api/notices").json() == {"checked_at": None, "notices": []}


# --- メール -----------------------------------------------------------------


def test_one_mail_goes_to_each_owner_for_all_their_subscriptions(
    notices: Notices, azure: DemoAzure
) -> None:
    azure.mails.clear()

    result = notices.run()

    # 営業ポータルとデータ分析基盤は、どちらも佐藤さんの担当。
    assert azure.mails == [
        {
            "to": "sato@example.com",
            "subject": "【Azure Landing Zones】リスクの高い項目が 4 件あります（新しいもの 3 件）",
        },
        {
            "to": "suzuki@example.com",
            "subject": "【Azure Landing Zones】リスクの高い項目が 2 件あります（新しいもの 2 件）",
        },
    ]
    assert (result["Mail"], result["Sent"], result["Failed"]) == (True, 2, "")


def test_mail_lists_each_subscription_with_a_link_to_its_steps(
    notices: Notices, directory: Directory
) -> None:
    subscriptions = {item.id: item for item in directory.all()}
    entries = [
        (
            subscriptions[SALES],
            [
                {"kind": "policy", "key": "p", "title": "ストレージ", "total": 1, "new": True},
                {"kind": "security", "key": "s", "title": "共有キー", "total": 2, "new": False},
            ],
        )
    ]

    message = notices._compose("sato@example.com", entries, "2026-12-19")

    assert (
        message.subject
        == "【Azure Landing Zones】リスクの高い項目が 2 件あります（新しいもの 1 件）"
    )
    assert "■ 営業ポータル（2 件）" in message.text
    assert "・［新］ポリシー: ストレージ（リソース 1 件）" in message.text
    assert "・セキュリティ: 共有キー（リソース 2 件）" in message.text
    assert f"{PORTAL_URL}/subscriptions/{SALES}" in message.text
    assert "<br>" in message.html


def test_mail_tells_the_end_of_an_exemption_and_what_to_request(
    notices: Notices, directory: Directory
) -> None:
    sales = next(item for item in directory.all() if item.id == SALES)
    exemption = {"kind": "exemption", "key": "exemption:e", "title": "e", "total": 0}
    entries = [
        (
            sales,
            [
                {**exemption, "new": True, "expires": "2027-01-31", "days_left": 21},
                {**exemption, "key": "exemption:f", "title": "f", "new": False}
                | {"expires": "2027-01-09", "days_left": -1},
            ],
        )
    ]

    text = notices._compose("sato@example.com", entries, "2027-01-10").text

    assert "・［新］適用除外: e（期限 2027-01-31、あと 21 日）" in text
    assert "・適用除外: f（期限 2027-01-09、過ぎています）" in text
    assert "期限を延ばす申請" in text


def test_platform_subscription_goes_to_the_security_contacts(notices: Notices) -> None:
    management = next(item for item in notices._directory.all() if item.kind == "platform")

    assert notices._recipients(management) == notices._platform.contacts["security"]


def test_without_mail_only_the_notices_are_written(
    notices: Notices, records: Records, azure: DemoAzure
) -> None:
    notices.mail = None
    azure.mails.clear()

    result = notices.run()

    assert azure.mails == []
    assert (result["Mail"], result["Sent"]) == (False, 0)
    assert records.get(NOTICE, SALES)["Total"] == 2


# --- 実行の記録 ---------------------------------------------------------------


def test_run_is_recorded_from_start_to_finish(notices: Notices) -> None:
    notices.run()

    (latest, *_) = notices.runs()
    assert latest["trigger"] == "schedule"
    assert latest["state"] == "done"
    assert (latest["subscriptions"], latest["notified"], latest["sent"]) == (6, 3, 2)


def test_run_that_never_finished_is_shown_as_stopped(
    notices: Notices, records: Records, platform: Any
) -> None:
    long_ago = Notices(
        platform,
        notices._directory,
        notices._posture,
        records,
        notices._landing_zones,
        portal_url=PORTAL_URL,
        clock=lambda: 1_800_000_000.0,
    )
    started = "2026-01-01T00:00:00+00:00"
    records.put(RUN, "0000000000000-x", {"At": started, "Trigger": "schedule", "State": "running"})

    assert long_ago.runs(1)[0]["state"] == "stopped"
    assert 1_800_000_000 - datetime.fromisoformat(started).timestamp() > STALE


def test_failed_run_keeps_what_went_wrong(
    notices: Notices, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(started: float) -> dict[str, Any]:
        raise TimeoutError("Azure が答えない")

    monkeypatch.setattr(notices, "_run", broken)
    with pytest.raises(TimeoutError):
        notices.run()

    latest = notices.runs(1)[0]
    assert (latest["state"], latest["error"]) == ("failed", "TimeoutError")


def test_run_started_from_the_screen_is_recorded_as_manual(
    notices: Notices, records: Records
) -> None:
    started: list[bool] = []
    notices._start = lambda: started.append(True)

    notices.start(TANAKA)
    # ジョブが動き出して、定期の実行として始める。
    notices.run("schedule")

    assert started == [True]
    (latest, *_) = notices.runs()
    assert (latest["trigger"], latest["who"]) == ("manual", TANAKA.name)
    # 頼みは 1 回だけ使う。次の定期の実行は、定期のまま。
    notices.run("schedule")
    assert notices.runs()[0]["trigger"] == "schedule"


def test_run_is_not_started_twice_while_the_job_is_starting(
    notices: Notices, records: Records
) -> None:
    """ジョブが動き出すまでの 1 分ほどは、実行の記録がない。その間に押しても、2 回は始めない。"""
    started: list[bool] = []
    notices._start = lambda: started.append(True)

    notices.start(TANAKA)
    with pytest.raises(StillRunning, match="始めているところ"):
        notices.start(TANAKA)
    assert started == [True]

    # ジョブが頼みを受け取って、終われば、また始められる。
    notices.run("schedule")
    notices.start(TANAKA)
    assert started == [True, True]


def test_run_that_could_not_be_started_can_be_started_again(
    notices: Notices, records: Records
) -> None:
    def broken() -> None:
        raise RuntimeError("down")

    notices._start = broken
    with pytest.raises(RuntimeError):
        notices.start(TANAKA)

    started: list[bool] = []
    notices._start = lambda: started.append(True)
    notices.start(TANAKA)
    assert started == [True]


def test_old_request_left_by_a_job_that_never_started_is_ignored(
    notices: Notices, records: Records
) -> None:
    records.put(*REQUEST, {"At": "2026-01-01T00:00:00+00:00", "Who": TANAKA.name})

    notices.run("schedule")

    assert notices.runs()[0]["trigger"] == "schedule"


def test_run_is_refused_while_the_last_one_is_running(notices: Notices) -> None:
    notices._start = lambda: None
    now = datetime.now(UTC).isoformat(timespec="seconds")
    notices._records.put(
        RUN, "0000000000000-y", {"At": now, "Trigger": "manual", "State": "running"}
    )

    with pytest.raises(StillRunning):
        notices.start(TANAKA)


# --- API --------------------------------------------------------------------


def test_home_shows_the_notices_of_the_subscriptions_the_person_can_see(
    client: TestClient,
) -> None:
    found = sign_in(client, "sato").get("/api/notices").json()

    assert [notice["subscription_id"] for notice in found["notices"]] == [DATA_LAB, SALES]
    assert found["checked_at"]
    assert (
        sign_in(client, "suzuki").get("/api/notices").json()["notices"][0]["subscription_id"]
        == RECRUIT
    )


def test_security_screen_carries_the_score_trend(client: TestClient) -> None:
    found = sign_in(client, "sato").get(f"/api/subscriptions/{SALES}/security").json()

    assert found["history"][-1]["score"] == found["score"]["percentage"]


def test_settings_and_runs_are_for_platform_admins(client: TestClient) -> None:
    assert sign_in(client, "sato").get("/api/platform/notifications").status_code == 403

    found = sign_in(client, "tanaka").get("/api/platform/notifications").json()

    assert found["frequency"] == "weekly"
    assert found["policies"] == [STORAGE_GUARDRAILS]
    assert found["email"] is True
    assert found["sender"] == MAIL_SENDER
    assert found["runs"][0]["state"] == "done"


def test_admin_can_run_now_and_send_a_test_mail(client: TestClient, azure: DemoAzure) -> None:
    admin = sign_in(client, "tanaka")
    azure.mails.clear()

    assert admin.post("/api/platform/notifications/run").json() == {"status": "started"}
    assert admin.get("/api/platform/notifications").json()["runs"][0]["trigger"] == "manual"

    sent = admin.post("/api/platform/notifications/test-mail", json={"to": "ops@example.com"})
    assert sent.status_code == 200
    assert azure.mails[-1] == {
        "to": "ops@example.com",
        "subject": "【Azure Landing Zones】試しのメール",
    }
    wrong = admin.post("/api/platform/notifications/test-mail", json={"to": "not an address"})
    assert wrong.status_code == 422


def test_test_mail_is_refused_when_mail_is_off(client: TestClient, notices: Notices) -> None:
    notices.mail = None

    refused = sign_in(client, "tanaka").post(
        "/api/platform/notifications/test-mail", json={"to": "ops@example.com"}
    )

    assert refused.status_code == 409
    assert "オフ" in refused.json()["detail"]


def test_run_now_is_refused_without_the_platform(client: TestClient) -> None:
    admin = sign_in(client, "tanaka")
    admin.post("/api/demo/state", json={"state": "none"})

    assert admin.post("/api/platform/notifications/run").status_code == 409


# --- 英語（ADR-0048） ---------------------------------------------------------


def test_notices_are_shown_in_the_language_of_the_screen(
    client: TestClient, records: Records
) -> None:
    sign_in(client, "sato")
    english = client.get("/api/notices", headers={"Accept-Language": "en"}).json()
    japanese = client.get("/api/notices").json()

    def titles(found: dict[str, Any], subscription_id: str) -> dict[str, str]:
        notice = next(n for n in found["notices"] if n["subscription_id"] == subscription_id)
        return {item["key"]: item["title"] for item in notice["items"]}

    # 推奨事項の名前は、読む人の言語。ポリシーの割り当ての名前は、Azure にある名前のまま。
    assert titles(english, SALES) == {
        SHARED_KEY: "Storage accounts should prevent shared key access",
        STORAGE_GUARDRAILS: "Enforce recommended guardrails for Storage Account",
    }
    assert titles(japanese, SALES)[SHARED_KEY] == (
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    )
    # 画面に返す項目は、前と同じ形（言語ごとの名前は、置き場所の中だけ）。
    assert all("titles" not in item for n in english["notices"] for item in n["items"])
    # 置いた名前は、基盤の言語（日本語）。
    stored = json.loads(records.get(NOTICE, SALES)["Items"])
    assert next(item for item in stored if item["key"] == SHARED_KEY)["title"].startswith(
        "ストレージ アカウント"
    )


def test_notice_stored_before_the_names_per_language_is_shown_as_stored(
    client: TestClient, records: Records
) -> None:
    old = {"kind": "security", "key": SHARED_KEY, "title": "前の名前", "total": 1, "new": True}
    records.put(
        NOTICE,
        SALES,
        {"At": "2026-12-01T00:00:00+00:00", "Items": json.dumps([old]), "Total": 1, "New": 1},
    )

    found = sign_in(client, "sato").get("/api/notices", headers={"Accept-Language": "en"}).json()

    sales = next(n for n in found["notices"] if n["subscription_id"] == SALES)
    assert [item["title"] for item in sales["items"]] == ["前の名前"]


def test_run_started_from_an_english_screen_still_mails_in_japanese(
    client: TestClient, azure: DemoAzure
) -> None:
    admin = sign_in(client, "tanaka")
    azure.mails.clear()

    started = admin.post("/api/platform/notifications/run", headers={"Accept-Language": "en"})

    assert started.json() == {"status": "started"}
    assert [mail["subject"] for mail in azure.mails] == [
        "【Azure Landing Zones】リスクの高い項目が 4 件あります",
        "【Azure Landing Zones】リスクの高い項目が 2 件あります",
    ]


def test_refusals_are_in_the_language_of_the_screen(client: TestClient, notices: Notices) -> None:
    admin = sign_in(client, "tanaka")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    notices._records.put(
        RUN, "0000000000000-y", {"At": now, "Trigger": "manual", "State": "running"}
    )
    english = {"Accept-Language": "en"}

    running = admin.post("/api/platform/notifications/run", headers=english)
    notices.mail = None
    off = admin.post(
        "/api/platform/notifications/test-mail", json={"to": "ops@example.com"}, headers=english
    )

    assert (running.status_code, running.json()["detail"]) == (
        409,
        "The last run has not finished yet.",
    )
    assert (off.status_code, off.json()["detail"]) == (409, "Sending mail is turned off.")


# --- 部品を切り替えたあとの後片付け ------------------------------------------------


def test_backups_left_after_turning_vm_backup_off_come_after_exemptions(
    notices: Notices, records: Records, azure: DemoAzure
) -> None:
    # 見本のプロファイル（free）では、VM の自動バックアップは無効。
    azure.policy_backups = [{"subscriptionId": SALES, "total": 2}]

    notices.run()

    assert _items(records, SALES) == [
        ("followup", BACKUP_KEY, 2, True),
        ("policy", STORAGE_GUARDRAILS, 1, True),
        ("security", SHARED_KEY, 1, False),
    ]


def test_mail_tells_how_to_clean_up_after_turning_a_part_off(
    notices: Notices, directory: Directory
) -> None:
    sales = next(item for item in directory.all() if item.id == SALES)
    backup = {"kind": "followup", "key": BACKUP_KEY, "title": "残っています", "total": 2}
    entries = [(sales, [{**backup, "new": True}])]

    text = notices._compose("sato@example.com", entries, "2026-12-21").text

    assert "・［新］後片付け: 残っています（Recovery Services コンテナー 2 個）" in text
    assert "消したデータは戻せません" in text


def test_clean_up_is_shown_in_the_language_of_the_screen(
    client: TestClient, azure: DemoAzure, notices: Notices
) -> None:
    azure.policy_backups = [{"subscriptionId": SALES, "total": 1}]
    notices.run()

    found = sign_in(client, "sato").get("/api/notices", headers={"Accept-Language": "en"}).json()

    notice = next(n for n in found["notices"] if n["subscription_id"] == SALES)
    item = next(item for item in notice["items"] if item["key"] == BACKUP_KEY)
    assert item["title"] == (
        "Backups made by the policy remain after automatic VM backup was turned off"
    )
