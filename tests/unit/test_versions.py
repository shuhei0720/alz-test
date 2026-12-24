"""固定しているバージョンと最新版の比較。外には問い合わせない。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from alzkit import versions
from alzkit.paths import RepoPaths

pytestmark = pytest.mark.req("NFR-OPS-04")

TAGS = {
    "Azure/Azure-Landing-Zones-Library": [
        "platform/alz/2026.9.0",
        "platform/alz/2026.12.1",
        "platform/amba/2026.10.0",
        "platform/amba/2026.6.2",
    ],
    "hashicorp/terraform": ["v1.9.8", "v1.17.3", "v1.18.0-rc1"],
    "astral-sh/uv": ["0.9.30", "0.14.0"],
    "terraform-linters/tflint": ["v0.66.0", "v0.9.0"],
}


@pytest.mark.parametrize(
    ("type_name", "known", "expected"),
    [
        ("Microsoft.A/b", ["2020-01-01", "2023-04-01", "2024-02-01-preview"], "2023-04-01"),
        ("Microsoft.A/b", ["2024-02-01-preview", "2024-02-01"], "2024-02-01"),
        ("Microsoft.A/b", ["2015-11-01-preview"], "2015-11-01-preview"),
        (
            "Microsoft.Insights/diagnosticSettings",
            ["2016-09-01", "2021-05-01-preview"],
            "2021-05-01-preview",
        ),
        (
            "Microsoft.BillingBenefits/reservationOrderAliases",
            ["2022-11-01", "2026-06-01"],
            "2022-11-01",
        ),
    ],
)
def test_newest_is_the_latest_stable_version(
    type_name: str, known: list[str], expected: str
) -> None:
    """安定版の最新を選ぶ。安定版がない型と、理由を書いた型だけ、プレビュー版を選ぶ。

    Azure がまだ受け付けない版は、理由を書いた型だけ、受け付ける版に留める。
    """
    assert versions.newest(type_name, known) == expected


def test_outdated_api_versions_are_found(tmp_path: Path) -> None:
    stack = tmp_path / "stacks" / "one"
    stack.mkdir(parents=True)
    (stack / "main.tf").write_text(
        'type = "Microsoft.A/old@2020-01-01"\n'
        'type = "Microsoft.A/current@2024-01-01"\n'
        'type = "Microsoft.A/unknown@2020-01-01"\n',
        encoding="utf-8",
    )
    # プロバイダーのキャッシュの中は見ない。
    cache = stack / ".terraform" / "modules"
    cache.mkdir(parents=True)
    (cache / "main.tf").write_text('type = "Microsoft.A/old@2019-01-01"\n', encoding="utf-8")
    known = {"Microsoft.A/old": ["2020-01-01", "2024-01-01"], "Microsoft.A/current": ["2024-01-01"]}

    found = list(versions.outdated_apis(RepoPaths(tmp_path), lambda name: known.get(name, [])))

    assert [(item.name, item.old, item.new) for item in found] == [
        ("Microsoft.A/old", '"Microsoft.A/old@2020-01-01"', '"Microsoft.A/old@2024-01-01"')
    ]


def test_every_tagged_version_is_written_where_expected(repo: RepoPaths) -> None:
    """版を書いている場所の形が変わったら、ここで気づく。"""
    for tagged in versions.TAGGED:
        text = (repo.root / tagged.path).read_text(encoding="utf-8")
        assert len(re.findall(tagged.written, text)) == 1, tagged.name
    ci = (repo.root / ".github/workflows/ci.yaml").read_text(encoding="utf-8")
    assert len(versions.TFLINT_CHECKSUM.findall(ci)) == 1


def test_latest_tag_ignores_prereleases_and_compares_numbers() -> None:
    latest = {
        tagged.name: versions.latest_tag(tagged, TAGS.__getitem__) for tagged in versions.TAGGED
    }
    assert latest == {
        "ALZ ライブラリ": "2026.12.1",
        "AMBA ライブラリ": "2026.10.0",
        "Terraform": "1.17.3",
        "uv": "0.14.0",
        "TFLint": "0.66.0",
    }


def test_update_rewrites_the_files(tmp_path: Path) -> None:
    terraform = tmp_path / "main.tf"
    terraform.write_text('type = "Microsoft.A/b@2020-01-01"\n', encoding="utf-8")
    workflow = tmp_path / "ci.yaml"
    workflow.write_text(f"tflint_version: v0.1.0\nchecksums: {'0' * 64}\n", encoding="utf-8")

    versions.update(
        [
            versions.Outdated(
                "Microsoft.A/b",
                terraform,
                '"Microsoft.A/b@2020-01-01"',
                '"Microsoft.A/b@2024-01-01"',
            ),
            versions.Outdated(
                "TFLint", workflow, "tflint_version: v0.1.0", "tflint_version: v0.2.0"
            ),
        ],
        checksum=lambda version: {"0.2.0": "a" * 64}[version],
    )

    assert terraform.read_text(encoding="utf-8") == 'type = "Microsoft.A/b@2024-01-01"\n'
    assert workflow.read_text(encoding="utf-8") == (
        f"tflint_version: v0.2.0\nchecksums: {'a' * 64}\n"
    )
