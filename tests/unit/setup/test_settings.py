"""初期設定の答えから、設定のファイルを作る。"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from alzkit import config, dns, validate
from alzkit.config import GitHubRepository
from alzsetup import settings

from .conftest import NEW, TENANT


def _edited(source, answers, repository=NEW):
    return settings.edit(source, answers, tenant_id=TENANT, repository=repository)


@pytest.mark.req("FR-SET-02")
def test_answers_become_a_valid_configuration(source, answers, tmp_path):
    given = answers(
        regions=[
            {"name": "japaneast", "address_space": "10.10.0.0/16"},
            {"name": "japanwest", "address_space": "10.20.0.0/16"},
        ],
        user_domain="contoso.onmicrosoft.com",
        billing_scope="/providers/Microsoft.Billing/billingAccounts/a/enrollmentAccounts/b",
    )
    paths, _ = settings.write(source, _edited(source, given), tmp_path / "new")
    assert settings.check(paths, given) == []

    platform = config.load(paths.config)
    assert platform.tenant_id == TENANT
    assert platform.github == NEW
    assert platform.primary_region.name == "japaneast"
    assert platform.new_subscriptions
    # 請求先そのものは、リポジトリに書かない。
    assert "billingAccounts" not in (paths.config / config.PLATFORM_FILE).read_text("utf-8")
    assert not (paths.config / "seed.yaml").exists()


@pytest.mark.req("FR-SET-02")
def test_copied_repository_does_not_keep_the_original_environment(source, answers, tmp_path):
    """ひな形から作ったリポジトリに、元の環境の定義と切り替えを残さない。"""
    edited = _edited(source, answers())
    owned = [
        path for directory in settings.OWNED for path in (source.root / directory).glob("*.yaml")
    ]
    assert edited.removed == sorted(source.relative(path) for path in owned)
    written = yaml.safe_load(edited.files[settings.SETTINGS])
    assert written["profile"] == "free"
    assert not {"toggles", "reservations", "benchmark_exemptions"} & set(written)
    original = config.load(source.config)
    everything = "".join(edited.files.values())
    for value in (original.tenant_id, *original.subscriptions.values(), original.github.owner):
        assert value not in everything


@pytest.mark.req("FR-SET-02")
def test_own_repository_keeps_its_operation_settings(source, answers):
    """自分のリポジトリでやり直すときは、払い出しも、構成の切り替えも残す。"""
    original = config.load(source.config)
    before = config.read_yaml(source.config / config.SETTINGS_FILE)
    edited = _edited(source, answers(), original.github)
    assert edited.removed == []
    written = yaml.safe_load(edited.files[settings.SETTINGS])
    kept = ("profile", "toggles", "reservations", "tags", "notifications")
    assert {name: written.get(name) for name in kept} == {name: before.get(name) for name in kept}


@pytest.mark.req("FR-SET-02")
def test_separate_security_contacts_are_kept(scratch_repo, answers):
    """ポータルでセキュリティの通知先を分けていたら、やり直しても、1 つにまとめない。"""
    original = config.load(scratch_repo.config)
    path = scratch_repo.config / config.SETTINGS_FILE
    document = config.read_yaml(path)
    for security, expected in ((["soc@contoso.com"], ["soc@contoso.com"]), (None, ["new@x.com"])):
        document["contacts"] = {
            "security": security or ["ops@contoso.com"],
            "platform_alerts": ["ops@contoso.com"],
        }
        path.write_text(yaml.safe_dump(document, allow_unicode=True), "utf-8")
        edited = _edited(scratch_repo, answers(contacts=["new@x.com"]), original.github)
        contacts = yaml.safe_load(edited.files[settings.SETTINGS])["contacts"]
        assert contacts == {"security": expected, "platform_alerts": ["new@x.com"]}


@pytest.mark.req("FR-SET-02")
def test_faults_outside_the_form_name_the_file(source, answers, tmp_path):
    """画面にない所（払い出しの定義など）の指摘には、どのファイルのことかを付ける。"""
    original = config.load(source.config)
    given = answers(regions=[{"name": "koreacentral", "address_space": "10.10.0.0/16"}])
    paths, _ = settings.write(source, _edited(source, given, original.github), tmp_path / "new")
    outside = [fault.message for fault in settings.check(paths, given) if not fault.field]
    assert outside
    assert all(message.startswith("config/landing-zones/") for message in outside)


@pytest.mark.req("FR-SET-02")
def test_primary_region_is_fixed_once_seeded(scratch_repo, answers, tmp_path):
    """常設部分がもうあれば、主リージョンの変更を、始める前に断る。片付けた後なら、変えられる。"""
    original = config.load(scratch_repo.config)
    primary = original.primary_region
    (scratch_repo.config / config.SEED_FILE).write_text(
        yaml.safe_dump(
            {
                "region": primary.name,
                "region_short_name": primary.short_name,
                "plan_client_id": TENANT,
            }
        ),
        "utf-8",
    )
    for path in (scratch_repo.config / "landing-zones").glob("*.yaml"):
        path.unlink()
    other = "koreacentral" if primary.name != "koreacentral" else "japaneast"
    given = answers(regions=[{"name": other, "address_space": "10.10.0.0/16"}])
    for seeded, fields in ((True, ["regions.0.name"]), (False, [])):
        edited = settings.edit(
            scratch_repo, given, tenant_id=TENANT, repository=original.github, seeded=seeded
        )
        paths, _ = settings.write(scratch_repo, edited, tmp_path / f"new-{seeded}")
        assert [fault.field for fault in settings.check(paths, given)] == fields


@pytest.mark.req("FR-SET-02")
@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"root_id": "Not Valid"}, "root_id"),
        ({"contacts": []}, "contacts"),
        ({"contacts": ["not-an-address"]}, "contacts"),
        ({"subscriptions": {}}, "subscriptions.control_plane"),
        (
            {"regions": [{"name": "japaneast", "address_space": "10.10.0.0/24"}]},
            "regions.0.address_space",
        ),
        (
            {
                "regions": [
                    {"name": "japaneast", "address_space": "10.10.0.0/16"},
                    {"name": "japanwest", "address_space": "10.10.0.0/16"},
                ]
            },
            "regions.1.address_space",
        ),
        ({"budgets": {}}, "budgets"),
        ({"user_domain": "no spaces allowed"}, "user_domain"),
    ],
)
def test_mistakes_point_to_the_field(source, answers, tmp_path, changes, field):
    given = answers(**changes)
    paths, _ = settings.write(source, _edited(source, given), tmp_path / "new")
    faults = settings.missing(given) or settings.check(paths, given)
    assert field in {fault.field for fault in faults}, faults
    assert all(fault.message for fault in faults)


@pytest.mark.req("FR-SET-02")
def test_same_subscription_for_two_roles_is_refused(source, answers, tmp_path):
    given = answers()
    given.subscriptions["security"] = given.subscriptions["management"]
    paths, _ = settings.write(source, _edited(source, given), tmp_path / "new")
    assert settings.check(paths, given)


@pytest.mark.req("FR-SET-02")
def test_every_region_can_be_chosen(source, answers, tmp_path):
    """表にあるどのリージョンも、そのまま短縮名に使える。"""
    codes = dns.region_codes(source.config)
    assert len(set(codes.values())) == len(codes)
    for index, name in enumerate(codes):
        given = answers(regions=[{"name": name, "address_space": "10.10.0.0/16"}])
        paths, _ = settings.write(source, _edited(source, given), tmp_path / str(index))
        assert settings.check(paths, given) == [], name


@pytest.mark.req("FR-SET-02")
def test_organization_repository_is_recorded(source, answers):
    repository = GitHubRepository("contoso", 1, "alz", 2, owner_type="Organization")
    written = yaml.safe_load(_edited(source, answers(), repository).files[settings.PLATFORM])
    assert written["github"]["owner_type"] == "Organization"


@pytest.mark.req("FR-SET-02")
def test_current_answers_come_back(source):
    """やり直すときに出す最初の値は、いまの設定のまま。"""
    found = settings.current_answers(source)
    platform = config.load(source.config)
    assert found["root_id"] == platform.root_id
    assert found["regions"][0]["name"] == platform.primary_region.name
    assert set(found["subscriptions"]) == set(settings.ROLES)


def test_template_itself_is_valid(source: object) -> None:
    assert isinstance(Path(__file__), Path)
    assert not [p for p in validate.validate_config(source, strict=True) if p.level == "error"]
