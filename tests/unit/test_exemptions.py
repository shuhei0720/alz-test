from __future__ import annotations

import datetime
import shutil

import pytest

from alzkit import exemptions
from alzkit.__main__ import main
from alzkit.paths import RepoPaths

TODAY = datetime.date(2027, 3, 1)


def _item(name: str, expires: str | None = None) -> dict:
    return {"name": name, "expires": expires} if expires else {"name": name}


@pytest.mark.req("FR-GOV-04")
def test_exemption_works_through_its_last_day() -> None:
    definition = {
        "exemptions": [
            _item("yesterday", "2027-02-28"),
            _item("today", "2027-03-01"),
            _item("tomorrow", "2027-03-02"),
            _item("forever"),
        ]
    }

    assert [item["name"] for item in exemptions.active(definition, TODAY)] == [
        "today",
        "tomorrow",
        "forever",
    ]
    assert exemptions.active({}, TODAY) == []


@pytest.mark.req("FR-GOV-04", "FR-VND-08")
def test_decommissioned_landing_zone_keeps_no_exemption() -> None:
    definition = {
        "decommissioned": True,
        "exemptions": [_item("tomorrow", "2027-03-02"), _item("forever")],
    }

    assert exemptions.active(definition, TODAY) == []


@pytest.mark.req("FR-GOV-04")
def test_exemptions_near_or_past_their_expiry_are_reported() -> None:
    definitions = {
        "shop": {
            "exemptions": [
                _item("far", "2027-04-01"),
                _item("soon", "2027-03-31"),
                _item("gone", "2027-02-01"),
                # 期限のないものは、知らせない。
                _item("forever"),
            ]
        },
        "portal": {"exemptions": [_item("last-day", "2027-03-01")]},
        "plain": {},
        # 廃止した払い出しには、適用除外を作らない。知らせもしない。
        "closed": {"decommissioned": True, "exemptions": [_item("gone", "2027-02-01")]},
    }

    found = exemptions.due(definitions, TODAY)

    # 30 日以内と、過ぎたもの。期限の早い順。
    assert [(item.landing_zone, item.name, item.days_left) for item in found] == [
        ("shop", "gone", -28),
        ("portal", "last-day", 0),
        ("shop", "soon", 30),
    ]
    assert "期限切れ" in str(found[0])
    assert "あと 30 日" in str(found[2])
    assert [item.name for item in exemptions.due(definitions, TODAY, within=31)][-1] == "far"


@pytest.mark.req("FR-GOV-04")
def test_command_fails_while_something_is_due(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    # リポジトリにある払い出しの定義（申請で変わり、取り消しの後には消える）によらないよう、
    # このテストの払い出しだけを置く。
    folder = scratch_repo.config / "landing-zones"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = folder / "shop.yaml"
    text = "display_name: 店舗の予約\n"
    far = exemptions.today() + datetime.timedelta(days=exemptions.WARN_DAYS + 1)
    soon = exemptions.today() + datetime.timedelta(days=exemptions.WARN_DAYS)
    arguments = ["--root", str(scratch_repo.root), "policy", "exemptions"]

    def request(expires: datetime.date) -> None:
        # 日付は、引用符なしで書く（利用者が書くとおり）。
        path.write_text(
            f"{text}exemptions:\n  - name: disks-without-customer-key\n    expires: {expires}\n",
            encoding="utf-8",
        )

    request(far)
    assert main(arguments) == 0
    assert not [line for line in capsys.readouterr().out.splitlines() if line.startswith("- ")]

    request(soon)
    assert main(arguments) == 1
    # Issue の本文になる。「- 」で始まる行が、知らせる項目。
    (line,) = [line for line in capsys.readouterr().out.splitlines() if line.startswith("- ")]
    assert line.startswith("- shop の disks-without-customer-key: ")
    assert line.endswith(f"期限 {soon}（あと {exemptions.WARN_DAYS} 日）")


GUID = "a451c1ef-c6ca-483d-87ed-f49761e3ffb5"
ONLY_V2 = "f0e6e85b-9b9f-4a4b-b67b-f730d42f1b0b"
MEMBERS = {
    "v1": {GUID: ["customRbacV1"]},
    "v2": {GUID: ["useRbacRulesMonitoring"], ONLY_V2: ["appServiceLatestTlsMonitoring"]},
}


@pytest.mark.req("FR-GOV-04")
def test_benchmark_exemption_covers_every_version_that_has_the_policy() -> None:
    item = {"name": "custom-roles", "mcsb": [GUID.upper()], "category": "waiver", "reason": "r"}

    assert exemptions.names(item) == ["custom-roles-v1", "custom-roles-v2"]
    # v1 と v2 の割り当ての、両方に掛ける。大文字で書いても、同じポリシー。
    assert exemptions.expanded(item, MEMBERS) == [
        {
            "category": "waiver",
            "reason": "r",
            "name": "custom-roles-v1",
            "assignment": "root/Deploy-ASC-Monitoring",
            "policies": ["customRbacV1"],
        },
        {
            "category": "waiver",
            "reason": "r",
            "name": "custom-roles-v2",
            "assignment": "root/Deploy-MCSB2-Monitoring",
            "policies": ["useRbacRulesMonitoring"],
        },
    ]


@pytest.mark.req("FR-GOV-04")
def test_benchmark_exemption_skips_a_version_without_the_policy() -> None:
    item = {"name": "tls", "mcsb": [ONLY_V2], "category": "waiver", "reason": "r"}

    assert [entry["name"] for entry in exemptions.expanded(item, MEMBERS)] == ["tls-v2"]
    assert (
        exemptions.expanded({**item, "mcsb": ["0" * 8 + "-0000-0000-0000-" + "0" * 12]}, MEMBERS)
        == []
    )


def test_exemption_with_an_assignment_is_kept_as_written() -> None:
    item = {"name": "one", "assignment": "corp/Deny-Public-Endpoints", "policies": ["a"]}

    assert exemptions.names(item) == ["one"]
    assert exemptions.expanded(item, MEMBERS) == [item]
