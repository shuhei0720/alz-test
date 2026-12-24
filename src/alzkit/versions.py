"""固定しているバージョンと最新版の差を調べ、書き換える（NFR-OPS-04）。

対象は、Dependabot が見ないもの。

- Azure の API バージョン（`.tf` の `型@バージョン`）。固定している azapi が知っている、
  最新の安定版に合わせる
- ALZ と AMBA のライブラリ、Terraform、uv、TFLint。GitHub のタグの最新に合わせる

Azure の資格情報は使わない。azapi は、知らないバージョンを plan で断り、知っている一覧を返す。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx

from alzkit.paths import RepoPaths

API = re.compile(r'"(Microsoft\.\w+(?:/\w+)+)@(\d{4}-\d{2}-\d{2}(?:-preview)?)"')

# 安定版の最新ではなく、プレビュー版の最新を使う型と、その理由。
USE_PREVIEW = {
    "Microsoft.Insights/diagnosticSettings": (
        "安定版（2016-09-01）は、管理グループの診断設定とカテゴリグループを扱えない"
    ),
    "Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials": (
        "安定版は、信頼の条件を式で書けない（main の内容で動くジョブだけ、に絞れない）"
    ),
}

# azapi が知っている最新の版を、Azure がまだ受け付けない型と、使う版。Azure が受け付けたら外す。
HELD = {
    "Microsoft.BillingBenefits/reservationOrderAliases": (
        "2022-11-01",
        "2026-06-01 は、Azure が InvalidResourceType で断る（受け付けるのは 2022-11-01 まで。"
        "2026-12-19、実環境）",
    ),
    "Microsoft.Security/pricings": (
        "2024-01-01",
        "2026-07-01 は、CSPM の機密データの検出を有効にするとき、"
        "securityOperatorResourceId を求めて InvalidInputJson で断る"
        "（初めて有効にするサブスクリプションには、まだない）。"
        "2024-01-01 は求めない（2026-12-20、実環境）",
    ),
}


@dataclass(frozen=True)
class Tagged:
    """GitHub のタグで版を追うもの。`written` と `tag` の最初のグループが版。"""

    name: str
    path: str
    written: str
    repository: str
    tag: str


TAGGED = (
    Tagged(
        "ALZ ライブラリ",
        "lib/alz_library_metadata.json",
        r'"path": "platform/alz",\s*"ref": "([\d.]+)"',
        "Azure/Azure-Landing-Zones-Library",
        r"platform/alz/(\d+\.\d+\.\d+)",
    ),
    Tagged(
        "AMBA ライブラリ",
        "lib/alz_library_metadata.json",
        r'"path": "platform/amba",\s*"ref": "([\d.]+)"',
        "Azure/Azure-Landing-Zones-Library",
        r"platform/amba/(\d+\.\d+\.\d+)",
    ),
    Tagged(
        "Terraform",
        ".github/actions/setup/action.yaml",
        r'terraform_version: "([\d.]+)"',
        "hashicorp/terraform",
        r"v(\d+\.\d+\.\d+)",
    ),
    Tagged(
        "uv",
        ".github/actions/setup/action.yaml",
        r'(?m)^ +version: "([\d.]+)"',
        "astral-sh/uv",
        r"(\d+\.\d+\.\d+)",
    ),
    Tagged(
        "TFLint",
        ".github/workflows/ci.yaml",
        r"tflint_version: v([\d.]+)",
        "terraform-linters/tflint",
        r"v(\d+\.\d+\.\d+)",
    ),
)

TFLINT_CHECKSUM = re.compile(r"checksums: ([0-9a-f]{64})")
TFLINT_CHECKSUMS_URL = (
    "https://github.com/terraform-linters/tflint/releases/download/v{version}/checksums.txt"
)


@dataclass(frozen=True)
class Outdated:
    """最新ではない記述。`path` の中の `old` を `new` に置き換えると、最新になる。"""

    name: str
    path: Path
    old: str
    new: str


Tags = Callable[[str], list[str]]
Versions = Callable[[str], list[str]]


def newest(type_name: str, versions: list[str]) -> str:
    """使うべき API バージョン。安定版の最新。安定版がない型と `USE_PREVIEW` の型は、全体の最新。

    `HELD` の型は、そこに書いた版。
    """
    if type_name in HELD:
        return HELD[type_name][0]
    stable = [version for version in versions if not version.endswith("-preview")]
    candidates = versions if type_name in USE_PREVIEW or not stable else stable
    # 同じ日付なら、安定版のほうが新しい。
    return max(candidates, key=lambda version: (version[:10], not version.endswith("-preview")))


def terraform_files(paths: RepoPaths) -> list[Path]:
    return sorted(
        path
        for directory in ("stacks", "modules")
        for path in (paths.root / directory).rglob("*.tf")
        if ".terraform" not in path.parts
    )


def outdated_apis(paths: RepoPaths, versions: Versions) -> Iterator[Outdated]:
    """`.tf` にある API バージョンのうち、最新ではないもの。azapi が知らない型は調べない。"""
    known: dict[str, list[str]] = {}
    for path in terraform_files(paths):
        for type_name, used in sorted(set(API.findall(path.read_text(encoding="utf-8")))):
            if type_name not in known:
                known[type_name] = versions(type_name)
            if known[type_name] and used != (latest := newest(type_name, known[type_name])):
                yield Outdated(type_name, path, f'"{type_name}@{used}"', f'"{type_name}@{latest}"')


def latest_tag(tagged: Tagged, tags: Tags) -> str:
    found = [
        match.group(1)
        for tag in tags(tagged.repository)
        if (match := re.fullmatch(tagged.tag, tag))
    ]
    return max(found, key=lambda version: tuple(int(part) for part in version.split(".")))


def outdated_tagged(paths: RepoPaths, tags: Tags) -> Iterator[Outdated]:
    for tagged in TAGGED:
        path = paths.root / tagged.path
        match = re.search(tagged.written, path.read_text(encoding="utf-8"))
        if match is None:
            raise ValueError(f"{tagged.path} に {tagged.name} の版が見つかりません")
        latest = latest_tag(tagged, tags)
        if match.group(1) != latest:
            old = match.group(0)
            yield Outdated(tagged.name, path, old, old.replace(match.group(1), latest))


def find(paths: RepoPaths, versions: Versions, tags: Tags) -> list[Outdated]:
    return [*outdated_tagged(paths, tags), *outdated_apis(paths, versions)]


def update(found: list[Outdated], checksum: Callable[[str], str]) -> None:
    """ファイルを書き換える。TFLint は、ダウンロードの検証に使う SHA-256 も合わせる。"""
    for item in found:
        text = item.path.read_text(encoding="utf-8").replace(item.old, item.new)
        if item.name == "TFLint":
            version = item.new.rsplit("v", 1)[1]
            text = TFLINT_CHECKSUM.sub(f"checksums: {checksum(version)}", text)
        item.path.write_text(text, encoding="utf-8")


# --- 外への問い合わせ --------------------------------------------------------------


def github_tags(repository: str) -> list[str]:
    result = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", f"https://github.com/{repository}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.split("refs/tags/", 1)[1] for line in result.stdout.splitlines()]


def tflint_checksum(version: str) -> str:
    response = httpx.get(TFLINT_CHECKSUMS_URL.format(version=version), follow_redirects=True)
    response.raise_for_status()
    for line in response.text.splitlines():
        if line.endswith("tflint_linux_amd64.zip"):
            return line.split()[0]
    raise ValueError(f"TFLint {version} の checksums.txt に linux_amd64 がありません")


PROBE = """
terraform {
  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "%s"
    }
  }
}

provider "azapi" {}

resource "azapi_resource" "probe" {
  type      = "%s@1900-01-01"
  parent_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/probe"
  name      = "probe"
  body      = {}
}
"""

AZAPI_VERSION = re.compile(r'registry\.terraform\.io/azure/azapi" \{\s*version\s*=\s*"([^"]+)"')
SUPPORTED = re.compile(r"supported versions are \[([^\]]*)\]")


class AzapiSchema:
    """固定している azapi が知っている API バージョンを、型ごとに返す。

    存在しないバージョンで plan を作ると、azapi は知っている一覧を付けて断る。
    型を 1 つずつ調べる（まとめて調べると、一部の型のエラーが出ないことがある）。
    """

    def __init__(self, paths: RepoPaths) -> None:
        lock = next((paths.root / "stacks").glob("*/.terraform.lock.hcl"))
        match = AZAPI_VERSION.search(lock.read_text(encoding="utf-8"))
        if match is None:
            raise ValueError(f"{lock} に azapi の版が見つかりません")
        self._azapi = match.group(1)
        self._directory = tempfile.TemporaryDirectory()
        self._initialised = False

    def __call__(self, type_name: str) -> list[str]:
        directory = Path(self._directory.name)
        (directory / "main.tf").write_text(PROBE % (self._azapi, type_name), encoding="utf-8")
        if not self._initialised:
            subprocess.run(
                ["terraform", "init", "-input=false"],
                cwd=directory,
                capture_output=True,
                check=True,
            )
            self._initialised = True
        plan = subprocess.run(
            ["terraform", "plan", "-input=false", "-json"],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
        )
        for line in plan.stdout.splitlines():
            detail = json.loads(line).get("diagnostic", {}).get("detail", "")
            if match := SUPPORTED.search(detail):
                return match.group(1).replace(",", " ").split()
        return []
