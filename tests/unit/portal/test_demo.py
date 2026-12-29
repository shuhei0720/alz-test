"""見本のデータでの起動。画面の帯の言葉と、見本の Azure が答える言語（ADR-0048）、見本の設定。"""

from __future__ import annotations

import threading
from pathlib import Path

import httpx
import yaml
from fastapi.testclient import TestClient

from alzkit import config, validate
from alzkit.arm import ARM_ENDPOINT
from alzkit.paths import RepoPaths
from alzportal import demo, demo_config, i18n
from alzportal.demo_azure import DemoAzure
from alzportal.demo_config import LANDING_ZONES, SETTINGS
from alzportal.demo_github import DemoGitHub
from alzportal.demo_insights import SHARED_KEY
from alzportal.demo_personas import PERSONAS
from alzportal.demo_teams import TEAMS
from alzportal.forms import PLATFORM_FILE

from .conftest import sign_in

STORAGE_SHARED_KEY = "1c5de8e1-f68d-6a17-e0d2-ec259c42768c"
APP_LOGS = "00c6d40b-e990-6acf-d4f3-471e747a27c4"


def test_demo_controls_are_labelled_in_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "tanaka")
    english = client.get("/api/session", headers={"Accept-Language": "en"}).json()["demo"]
    japanese = client.get("/api/session").json()["demo"]

    assert [persona["label"] for persona in english["personas"]] == [
        "User (owner of the sales portal)",
        "User (developer of the recruiting site)",
        "Platform administrator",
        "Person without a subscription",
    ]
    assert [state["label"] for state in english["states"]] == [
        "Platform deployed",
        "No platform",
        "Initial setup not done",
    ]
    assert japanese["personas"][2]["label"] == "基盤管理者"
    assert japanese["states"][0]["label"] == "基盤がある"
    # 人の名前は、見本のデータなので、訳さない。
    assert [p["name"] for p in english["personas"]] == [p["name"] for p in japanese["personas"]]
    assert english["personas"][0]["name"] == "佐藤 花子"


def test_unknown_state_is_refused_in_the_language_of_the_screen(client: TestClient) -> None:
    refused = client.post("/api/demo/state", json={"state": "x"}, headers={"Accept-Language": "en"})

    assert refused.status_code == 400
    assert refused.json()["detail"] == "State must be one of deployed, none, setup: x"


def test_every_demo_label_has_both_languages() -> None:
    for language in i18n.LANGUAGES:
        with i18n.using(language):
            assert set(demo.state_labels()) == set(demo.STATES), language
            assert all(persona.label for persona in PERSONAS), language


def _ask(azure: DemoAzure, path: str, language: str | None) -> httpx.Response:
    headers = {"Accept-Language": language} if language else {}
    with httpx.Client(base_url=ARM_ENDPOINT, transport=azure.transport()) as client:
        return client.get(path, headers=headers)


def test_demo_azure_answers_in_the_language_it_is_asked_for(azure: DemoAzure) -> None:
    """本物の Azure と同じく、推奨事項とポリシーの定義の文は、Accept-Language の言語で返す。"""
    assessment = f"/providers/Microsoft.Security/assessmentMetadata/{STORAGE_SHARED_KEY}"
    definition = f"/providers/Microsoft.Authorization/policyDefinitions/{SHARED_KEY}"

    def name(path: str, language: str | None) -> str:
        return _ask(azure, path, language).json()["properties"]["displayName"]

    assert name(assessment, "ja-JP") == (
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    )
    assert name(assessment, "en-US") == "Storage accounts should prevent shared key access"
    assert name(definition, "ja-JP") == (
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    )
    assert name(definition, "en-US") == "Storage accounts should prevent shared key access"
    # 言語を頼まなければ、英語。
    assert name(definition, None) == "Storage accounts should prevent shared key access"


def test_recommendation_without_a_translation_is_only_in_english(
    azure: DemoAzure,
) -> None:
    path = f"/providers/Microsoft.Security/assessmentMetadata/{APP_LOGS}"

    assert _ask(azure, path, "ja-JP").status_code == 404
    found = _ask(azure, path, "en-US").json()["properties"]
    assert found["displayName"] == "Diagnostic logs in App Service should be enabled"


def test_the_demo_does_not_follow_the_settings_of_the_repository(
    scratch_repo: RepoPaths, edit_platform, tmp_path: Path
) -> None:
    """運用で設定を変えても、見本は変わらない。

    ポータルの申請（基盤の設定、払い出し、チーム）が作る PR が、見本を確かめるテストで落ちない。
    """
    edit_platform(
        lambda data: data.update(
            profile="production",
            budgets={**data["budgets"], "management": 9000},
            notifications={"frequency": "daily", "email": False},
            firewall_rules=[],
        )
    )
    for folder in ("landing-zones", config.TEAMS_DIR):
        for file in (scratch_repo.config / folder).glob("*.yaml"):
            file.unlink()

    sample = demo_config.sample_repo(scratch_repo, tmp_path / "demo")

    assert config.read_yaml(sample.config / config.SETTINGS_FILE) == SETTINGS
    assert config.read_landing_zone_files(sample.config) == LANDING_ZONES
    assert config.read_teams(sample.config) == TEAMS
    # 設計で決めたもの（ポリシー、階層、プロファイルなど）と、設定のほかは、リポジトリのまま。
    for name in ("policy.yaml", "management-groups.yaml", "profiles/free.yaml"):
        assert (sample.config / name).read_bytes() == (scratch_repo.config / name).read_bytes()
    assert (sample.schemas, sample.docs) == (scratch_repo.schemas, scratch_repo.docs)


def test_the_sample_settings_pass_the_checks_of_ci(repo: RepoPaths) -> None:
    """見本の設定は、CI と同じ、厳しい検証を通る。申請の検証は、ここに申請の中身を置いて行う。"""
    assert validate.validate_config(repo, strict=True) == []


def test_the_demo_main_holds_the_sample_settings(hub: DemoGitHub, repo: RepoPaths) -> None:
    """見本の GitHub の `main` にある設定は、見本の設定のフォルダのもの。

    通知先だけは違う。画面には見本の宛先（仮のメールアドレス）を出し、検証のもとには、検証を通る宛先を置く。
    """

    def without_contacts(settings: dict) -> dict:
        return {key: value for key, value in settings.items() if key != "contacts"}

    main = yaml.safe_load(hub.files[PLATFORM_FILE])
    sample = config.read_yaml(repo.config / config.SETTINGS_FILE)

    assert without_contacts(main) == without_contacts(sample)
    assert list(main) == list(sample)


def test_switching_the_state_does_not_break_requests_in_flight(hub: DemoGitHub) -> None:
    """画面は、いくつもの問い合わせを同時に送る。状態を切り替えている間の問い合わせも、答える。

    見本の GitHub は、スレッドをまたいで呼ばれる。切り替えの途中の一覧を読むと、
    「読んでいる間に辞書の大きさが変わった」で落ちる。
    """
    failures: list[BaseException] = []

    def switch() -> None:
        for _ in range(200):
            hub.reset_runs()

    def ask() -> None:
        try:
            for _ in range(200):
                hub.changed()
                hub.definitions()
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=switch), *(threading.Thread(target=ask) for _ in range(4))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not failures
