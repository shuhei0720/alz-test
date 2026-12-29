"""セキュリティ、準拠、推奨事項。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from alzkit import naming
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal import i18n
from alzportal.demo_azure import DemoAzure, DemoCredential
from alzportal.demo_github import DemoGitHub
from alzportal.demo_insights import CUSTOM_RBAC, SHARED_KEY, SUBNET_NSG
from alzportal.directory import Directory, Subscription
from alzportal.posture import Posture, _advisor_categories, plain

from .conftest import sign_in

pytestmark = pytest.mark.req("FR-PRT-16")

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"


def _subscription(directory: Directory, subscription_id: str) -> Subscription:
    return next(item for item in directory.all() if item.id == subscription_id)


class Watched:
    """見本の Azure への問い合わせを見張る。ポリシーの定義の読み取りを数え、
    非準拠の問い合わせの答えを、差し替えることもできる。"""

    def __init__(self, azure: DemoAzure) -> None:
        self._inner = azure.transport()
        self.definitions_read = 0
        self.assessments_read = 0
        self.noncompliant: list[dict[str, Any]] | None = None

    def client(self) -> ArmClient:
        return ArmClient(DemoCredential(), transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if "/policydefinitions/" in request.url.path.lower():
            self.definitions_read += 1
        if "/assessmentmetadata/" in request.url.path.lower():
            self.assessments_read += 1
        asked = json.loads(request.content).get("query", "") if request.content else ""
        if self.noncompliant is not None and asked.startswith("// alzportal:noncompliant\n"):
            return httpx.Response(200, json={"data": self.noncompliant})
        return self._inner.handle_request(request)


# --- 要約 -------------------------------------------------------------------


def test_summary_counts_what_needs_attention_per_subscription(posture: Posture) -> None:
    found = posture.summary()

    # 非準拠には、MCSB のものを数えない（セキュリティの推奨事項として数える）。
    assert found[SALES] == {"score": 62, "high": 1, "noncompliant": 2, "advisor": 1}
    assert found[DATA_LAB] == {"score": 45, "high": 2, "noncompliant": 1, "advisor": 2}
    assert found[RECRUIT] == {"score": 80, "high": 0, "noncompliant": 1, "advisor": 2}


# --- セキュリティ -----------------------------------------------------------


def test_security_shows_the_score_and_what_would_raise_it(posture: Posture) -> None:
    found = posture.security(SALES)

    assert found["score"] == {"current": 31.0, "max": 50.0, "percentage": 62}
    # 失っている点の大きいコントロールが先。名前は日本語にする。
    assert [(item["name"], item["current"], item["max"]) for item in found["controls"]] == [
        ("アクセスと権限を管理する", 0.0, 4.0),
        ("転送中のデータを暗号化する", 0.0, 4.0),
        ("監査とログ記録を有効にする", 0.0, 1.0),
        ("脆弱性を直す", 6.0, 6.0),
    ]
    # 重大度の高いものが先。訳のあるものは日本語、ないものは英語のまま。
    assert [(item["severity"], item["title"]) for item in found["recommendations"]] == [
        ("high", "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"),
        ("medium", "App Service アプリでは、最新の TLS バージョンを使う必要がある"),
        ("low", "Diagnostic logs in App Service should be enabled"),
    ]


def test_recommendation_carries_the_steps_the_resources_and_the_gain(posture: Posture) -> None:
    first, second, _ = posture.security(SALES)["recommendations"]

    assert first["description"] == [
        "ストレージ アカウントへの要求を、Azure Active Directory（Azure AD）で"
        "承認することを監査します。",
        "既定では、Azure AD の資格情報か、アカウントのアクセス キーで承認できます。",
    ]
    assert first["remediation"] == [
        "共有キーによるアクセスを禁止するには:",
        "・ストレージ アカウントを開きます。",
        "・設定 の 構成 を選びます。",
        "・ストレージ アカウント キーへのアクセスを許可する を 無効 にします。",
    ]
    assert first["control"] == "アクセスと権限を管理する"
    assert first["gain"] == 4.0
    assert first["link"].startswith("https://portal.azure.com/")
    assert [resource.rsplit("/", 1)[-1] for resource in first["resources"]] == ["stsalesdoc"]
    # 同じ推奨事項に当たるリソースは、1 つの項目にまとめる。
    assert [r.rsplit("/", 1)[-1] for r in second["resources"]] == ["app-sales", "app-sales-stg"]


def test_recommendation_names_the_benchmark_policy_it_comes_from(posture: Posture) -> None:
    found = {item["key"]: item["mcsb"] for item in posture.security(DATA_LAB)["recommendations"]}

    # MCSB のポリシーから出たものは、そのポリシーの定義の名前（適用除外の申請に書く）。
    # ポリシーから出たものでないものは、空（申請では除外できない）。
    assert sorted(found.values()) == ["", SHARED_KEY]


def test_recommendation_text_is_read_once_per_key(
    platform: Platform, azure: DemoAzure, hub: DemoGitHub
) -> None:
    watched = Watched(azure)
    posture = Posture(platform, watched.client(), hub.definitions, remember=0)

    posture.security(SALES)
    read = watched.assessments_read
    posture.security(SALES)
    posture.security(DATA_LAB)

    # 推奨事項の訳は、種類ごとに 1 回だけ読む。訳のないものも、ないと覚える。
    # ほかのサブスクリプションでは、まだ読んでいない種類（1 つ）だけを読む。
    assert read == 3
    assert watched.assessments_read == 4


def test_text_from_azure_is_shown_without_its_markup() -> None:
    assert plain("One &amp; two<br><br>three <b>bold</b>   text") == [
        "One & two",
        "three bold text",
    ]
    assert plain("<p>Steps:</p><ul><li>First</li><li>Second <a href='x'>link</a></li></ul>") == [
        "Steps:",
        "・First",
        "・Second link",
    ]
    assert plain("") == []


# --- 準拠 -------------------------------------------------------------------


def test_noncompliance_is_grouped_by_assignment_with_blocking_ones_first(
    posture: Posture, directory: Directory
) -> None:
    groups = posture.compliance(_subscription(directory, SALES))["groups"]

    # MCSB のもの（v1 と v2）は出さない。セキュリティの推奨事項として出る。
    assert [(group["name"], group["items"][0]["effect"]) for group in groups] == [
        ("Enforce-GR-Storage0", "deny"),
        ("Deny-Subnet-Without-Nsg", "deny"),
    ]
    storage = groups[0]
    assert storage["title"] == "Enforce recommended guardrails for Storage Account"
    # ポリシーの定義の名前と説明は、日本語で頼んだもの。
    assert storage["items"] == [
        {
            "reference": "Deny-Storage-Public",
            "title": (
                "ストレージ アカウントでは、パブリック ネットワーク アクセスを無効にする必要がある"
            ),
            "description": (
                "パブリック ネットワーク アクセスを無効にすると、ストレージ アカウントが"
                "インターネットに公開されなくなり、セキュリティが高まります。"
            ),
            "effect": "deny",
            "message": "Recommended guardrails must be enforced for Storage Account.",
            "total": 1,
            "resources": [
                f"/subscriptions/{SALES}/resourcegroups/rg-sales-data/providers/"
                "microsoft.storage/storageaccounts/stsalesdoc"
            ],
        }
    ]


def test_group_names_the_assignment_the_way_an_exemption_request_writes_it(
    posture: Posture, directory: Directory
) -> None:
    groups = posture.compliance(_subscription(directory, SALES))["groups"]

    assert {group["name"]: group["exemptable"] for group in groups} == {
        "Enforce-GR-Storage0": "landingzones/Enforce-GR-Storage0",
        "Deny-Subnet-Without-Nsg": "landingzones/Deny-Subnet-Without-Nsg",
    }


def test_assignment_to_the_top_group_is_written_as_root(
    platform: Platform,
    azure: DemoAzure,
    hub: DemoGitHub,
    directory: Directory,
) -> None:
    root = naming.management_group_ids(platform)["root"]
    watched = Watched(azure)
    watched.noncompliant = [
        {
            "assignment": "Audit-Example",
            "scope": f"/providers/Microsoft.Management/managementGroups/{root}",
            "definition": "/providers/microsoft.authorization/policydefinitions/unknown",
            "reference": "",
            "effect": "audit",
            "resources": [f"/subscriptions/{SALES}"],
            "total": 1,
        }
    ]
    posture = Posture(platform, watched.client(), hub.definitions, remember=0)

    groups = posture.compliance(_subscription(directory, SALES))["groups"]

    assert [group["exemptable"] for group in groups] == ["root/Audit-Example"]


def test_assignment_the_platform_did_not_make_cannot_be_exempted_by_request(
    platform: Platform,
    azure: DemoAzure,
    hub: DemoGitHub,
    directory: Directory,
) -> None:
    watched = Watched(azure)
    row = {
        "definition": "/providers/microsoft.authorization/policydefinitions/unknown",
        "reference": "",
        "effect": "audit",
        "resources": [f"/subscriptions/{SALES}"],
        "total": 1,
    }
    watched.noncompliant = [
        {**row, "assignment": "SecurityCenterBuiltIn", "scope": f"/subscriptions/{SALES}"},
        {
            **row,
            "assignment": "Someone-Elses",
            "scope": "/providers/Microsoft.Management/managementGroups/another",
        },
    ]
    posture = Posture(platform, watched.client(), hub.definitions, remember=0)

    groups = posture.compliance(_subscription(directory, SALES))["groups"]

    assert [(group["name"], group["exemptable"]) for group in groups] == [
        ("SecurityCenterBuiltIn", ""),
        ("Someone-Elses", ""),
    ]
    # 割り当てや定義の名前が読めなければ、Azure での名前のまま出す。
    assert groups[0]["title"] == "SecurityCenterBuiltIn"
    assert groups[0]["items"][0]["title"] == "SecurityCenterBuiltIn"


def test_exemptions_in_force_come_from_the_definition(
    posture: Posture, directory: Directory
) -> None:
    sales = posture.compliance(_subscription(directory, SALES))["exemptions"]
    lab = posture.compliance(_subscription(directory, DATA_LAB))["exemptions"]

    assert [(item["name"], item.get("assignment"), item.get("expires")) for item in sales] == [
        ("disks-without-customer-key", "landingzones/Enforce-Encrypt-CMK0", sales[0]["expires"]),
        # 期限のないものも、効いている。
        ("gateway-subnet-without-nsg", "landingzones/Deny-Subnet-Without-Nsg", None),
        # MCSB のポリシーを除外するもの。割り当てはなく、ポリシーの名前を添える。
        ("custom-roles", None, None),
    ]
    assert sales[0]["expires"]
    assert (sales[2]["mcsb"], sales[2]["titles"]) == (
        [CUSTOM_RBAC],
        ["カスタム RBAC ロールの使用状況を監査する"],
    )
    assert lab == []


def test_expired_exemption_is_not_listed(
    posture: Posture, directory: Directory, hub: DemoGitHub
) -> None:
    definition = hub.definitions()["sales-portal"]
    definition["exemptions"][0]["expires"] = "2026-01-31"
    hub.files["config/landing-zones/sales-portal.yaml"] = json.dumps(definition)

    # 期限を過ぎたものだけが消える。期限のないものは残る。
    found = posture.compliance(_subscription(directory, SALES))["exemptions"]
    assert [item["name"] for item in found] == ["gateway-subnet-without-nsg", "custom-roles"]


def test_definition_names_are_read_once(
    platform: Platform,
    azure: DemoAzure,
    hub: DemoGitHub,
    directory: Directory,
) -> None:
    watched = Watched(azure)
    posture = Posture(platform, watched.client(), hub.definitions, remember=0)
    sales = _subscription(directory, SALES)

    posture.compliance(sales)
    read = watched.definitions_read
    posture.compliance(sales)

    assert read == 3
    assert watched.definitions_read == read


# --- Advisor ----------------------------------------------------------------


def test_advisor_is_listed_by_impact_with_the_category_in_japanese(posture: Posture) -> None:
    found = posture.advisor(DATA_LAB)["recommendations"]

    assert [(item["impact"], item["category"], item["problem"]) for item in found] == [
        ("high", "費用", "Right-size or shutdown underutilized virtual machines"),
        ("medium", "信頼性", "Enable Soft Delete to protect your blob data"),
    ]
    assert [r.rsplit("/", 1)[-1] for r in found[0]["resources"]] == ["vm-batch-02"]


def test_advice_for_the_subscription_itself_lists_no_resource(posture: Posture) -> None:
    found = posture.advisor(RECRUIT)["recommendations"]

    assert [(item["category"], item["resources"]) for item in found if item["impact"] == "low"] == [
        ("運用", [])
    ]


# --- 基盤全体（基盤管理者の画面） -------------------------------------------


@pytest.mark.req("FR-SEC-08")
def test_platform_security_gathers_each_recommendation_across_subscriptions(
    posture: Posture, directory: Directory
) -> None:
    found = posture.platform_security(directory.all())["recommendations"]

    # 重大度の高い順。同じ重大度では、当たっているサブスクリプションの多いものが先。
    assert [(item["severity"], len(item["subscriptions"])) for item in found] == [
        ("high", 2),
        ("high", 1),
        ("medium", 1),
        ("low", 2),
    ]
    first = found[0]
    assert first["title"] == "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    assert first["mcsb"] == SHARED_KEY
    assert first["resources"] == 2
    # サブスクリプションは、ポータルでの呼び名を添える。
    names = {item.id: item.display_name for item in directory.all()}
    assert first["subscriptions"] == [
        {"id": sid, "name": names[sid]} for sid in sorted([SALES, DATA_LAB])
    ]
    # ポリシーから出たものでないものは、基盤全体でも除外できない。
    assert found[1]["mcsb"] == ""


@pytest.mark.req("FR-SEC-08")
def test_platform_exemptions_are_shown_once_for_both_versions(
    posture: Posture, directory: Directory
) -> None:
    found = posture.platform_security(directory.all())["exemptions"]

    # 版（-v1、-v2）はまとめる。どこで決めたものか（設計、自動）が付く。
    assert [(item["name"], item["scope"], item["origin"], item["versions"]) for item in found] == [
        ("custom-roles", "root", "design", ["v2"]),
        ("alz-overlap", "root", "auto", ["v1", "v2"]),
    ]
    # 除外しているポリシーは、参照 ID ではなく、定義の名前と表示名で出す。
    assert found[0]["policies"] == [
        {"id": CUSTOM_RBAC, "title": "カスタム RBAC ロールの使用状況を監査する"}
    ]
    assert found[1]["policies"] == [
        {
            "id": SUBNET_NSG,
            "title": "サブネットは、ネットワーク セキュリティ グループに関連付ける必要がある",
        }
    ]
    assert found[0]["category"] == "waiver"
    assert found[0]["reason"].startswith("基盤は、権限を最小にするため")


@pytest.mark.req("FR-SEC-08")
def test_platform_security_is_for_administrators(client: TestClient) -> None:
    assert sign_in(client, "sato").get("/api/platform/security").status_code == 403
    found = sign_in(client, "tanaka").get("/api/platform/security")
    assert found.status_code == 200
    assert found.json()["recommendations"]

    client.post("/api/demo/state", json={"state": "none"})
    assert client.get("/api/platform/security").status_code == 409


# --- API --------------------------------------------------------------------


def test_home_gets_the_numbers_of_every_visible_subscription(client: TestClient) -> None:
    found = sign_in(client, "sato").get("/api/insights").json()

    assert set(found) == {SALES, DATA_LAB}
    assert {key: found[SALES][key] for key in ("score", "high", "noncompliant", "advisor")} == {
        "score": 62,
        "high": 1,
        "noncompliant": 2,
        "advisor": 1,
    }
    assert found[SALES]["cost"]["state"] == "ready"


@pytest.mark.req("FR-PRT-18")
@pytest.mark.parametrize("screen", ["security", "compliance", "advisor"])
def test_findings_are_shown_only_for_subscriptions_the_person_can_see(
    client: TestClient, screen: str
) -> None:
    assert sign_in(client, "sato").get(f"/api/subscriptions/{SALES}/{screen}").status_code == 200
    assert sign_in(client, "suzuki").get(f"/api/subscriptions/{SALES}/{screen}").status_code == 404
    assert sign_in(client, "tanaka").get(f"/api/subscriptions/{SALES}/{screen}").status_code == 200


@pytest.mark.req("FR-PRT-11")
def test_findings_are_not_shown_without_the_platform(client: TestClient) -> None:
    sign_in(client, "tanaka").post("/api/demo/state", json={"state": "none"})

    assert client.get("/api/insights").json() == {}


# --- 英語（ADR-0048） ---------------------------------------------------------


def test_security_screen_in_english_reads_the_texts_from_azure_in_english(
    client: TestClient,
) -> None:
    english = sign_in(client, "sato").get(
        f"/api/subscriptions/{SALES}/security", headers={"Accept-Language": "en"}
    )
    japanese = client.get(f"/api/subscriptions/{SALES}/security")

    found = english.json()
    # コントロールの名前は、Azure が返す英語のまま。
    assert [item["name"] for item in found["controls"]] == [
        "Manage access and permissions",
        "Encrypt data in transit",
        "Enable auditing and logging",
        "Remediate vulnerabilities",
    ]
    first = found["recommendations"][0]
    assert first["title"] == "Storage accounts should prevent shared key access"
    assert first["control"] == "Manage access and permissions"
    assert first["remediation"][0] == "To prevent shared key access:"
    assert first["remediation"][1] == "・Go to the storage account."
    # 言語ごとに覚えるので、英語で読んだあとも、日本語は日本語。
    assert japanese.json()["recommendations"][0]["title"] == (
        "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある"
    )


def test_texts_are_asked_for_in_the_language_and_kept_per_language(
    platform: Platform, azure: DemoAzure, hub: DemoGitHub
) -> None:
    asked: list[str] = []
    inner = azure.transport()

    def handle(request: httpx.Request) -> httpx.Response:
        if "/assessmentmetadata/" in request.url.path.lower():
            asked.append(request.headers.get("Accept-Language", ""))
        return inner.handle_request(request)

    arm = ArmClient(DemoCredential(), transport=httpx.MockTransport(handle))
    posture = Posture(platform, arm, hub.definitions, remember=0)

    posture.security(SALES)
    with i18n.using("en"):
        posture.security(SALES)
        posture.security(SALES)

    # 種類ごとに、日本語で 1 回、英語で 1 回だけ読む。
    assert asked == ["ja-JP"] * 3 + ["en-US"] * 3


def test_compliance_in_english_names_the_policies_in_english(
    posture: Posture, directory: Directory
) -> None:
    with i18n.using("en"):
        found = posture.compliance(_subscription(directory, SALES))

    assert found["groups"][0]["items"][0]["title"] == (
        "Storage accounts should disable public network access"
    )
    assert found["exemptions"][2]["titles"] == ["Audit usage of custom RBAC roles"]


def test_advisor_category_follows_the_language(posture: Posture) -> None:
    with i18n.using("en"):
        english = posture.advisor(DATA_LAB)["recommendations"]
    japanese = posture.advisor(DATA_LAB)["recommendations"]

    assert [item["category"] for item in english] == ["Cost", "Reliability"]
    assert [item["category"] for item in japanese] == ["費用", "信頼性"]


@pytest.mark.req("FR-SEC-08")
def test_platform_exemptions_in_english_name_the_policies_in_english(
    posture: Posture, directory: Directory
) -> None:
    with i18n.using("en"):
        found = posture.platform_security(directory.all())

    assert found["recommendations"][0]["title"] == (
        "Storage accounts should prevent shared key access"
    )
    assert found["exemptions"][0]["policies"] == [
        {"id": CUSTOM_RBAC, "title": "Audit usage of custom RBAC roles"}
    ]
    # 理由は、基盤の設定に書いたもの（データ）なので、訳さない。
    assert found["exemptions"][0]["reason"].startswith("基盤は、権限を最小にするため")


def test_risks_carry_the_names_in_every_language(posture: Posture) -> None:
    found = posture.risks([])[SALES]

    assert found == [
        {
            "kind": "security",
            "key": "1c5de8e1-f68d-6a17-e0d2-ec259c42768c",
            "title": "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある",
            "titles": {
                "ja": "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある",
                "en": "Storage accounts should prevent shared key access",
            },
            "total": 1,
        }
    ]


def test_advisor_categories_have_both_languages() -> None:
    found = {}
    for language in i18n.LANGUAGES:
        with i18n.using(language):
            found[language] = set(_advisor_categories())

    assert (
        found["ja"]
        == found["en"]
        == {
            "Cost",
            "HighAvailability",
            "Performance",
            "OperationalExcellence",
        }
    )
