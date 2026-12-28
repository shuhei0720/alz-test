"""設定。画面での答えから、設定のファイルを作り、CI と同じ規則で確かめる。"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from alzkit import config, dns, library, validate
from alzkit.config import GitHubRepository
from alzkit.paths import RepoPaths
from alzportal import forms
from alzportal.i18n import current, t

PLATFORM = f"config/{config.PLATFORM_FILE}"
SETTINGS = f"config/{config.SETTINGS_FILE}"
SEED = "config/seed.yaml"
# 払い出しとチームの定義。ひな形に入っている、元の環境のものを消す。
OWNED = ("config/landing-zones", "config/teams")
# 検証（alzkit.validate）が読むもの。
CHECKED = ("config", "schemas", "lib")

PLATFORM_HEADER = """\
# 基盤全体の入力のうち、種まきで決めるもの。初期設定の画面で書いた。
# 項目の意味と制約は schemas/platform.schema.json にある。
# ここを変えたら、種まき（uv run alzkit seed apply）をやり直す。
# 手順: docs/operations/OPS-001-initial-setup.md
# 運用で変える設定（リージョン、予算、通知先など）は、config/settings.yaml にある。
# 検証: uv run alzkit validate --strict
#
# リポジトリを公開しているなら、ここに書いた ID は誰でも読める。

"""

ROLES = ("control_plane", "management", "connectivity", "security")
"""サブスクリプションの役割。どれも、別のサブスクリプションにする。"""


@dataclass(frozen=True)
class Answers:
    """画面での答え。"""

    root_id: str
    root_display_name: str
    subscriptions: Mapping[str, str]
    """役割（`ROLES`）から、サブスクリプションの ID へ。"""
    regions: Sequence[Mapping[str, str]]
    """`name` と `address_space`。先頭が、主リージョン。"""
    contacts: Sequence[str]
    budgets: Mapping[str, int]
    user_domain: str | None = ""
    """空は「使わない」。`None` は、まだ選んでいない（気づかずに「使わない」で進めない）。"""
    billing_scope: str | None = ""
    """請求先。空と `None` は、上と同じ。

    公開しないので、設定のファイルには書かない（種まきが Azure に控える）。
    """


@dataclass(frozen=True)
class Edited:
    """リポジトリに入れる変更。"""

    files: dict[str, str]
    removed: list[str] = field(default_factory=list)
    seeded: bool = False
    """常設部分が、もう Azure にある。主リージョンは変えられない。"""


@dataclass(frozen=True)
class Fault:
    """直すところ。`field` は、画面の入力欄の名前（分からなければ空）。"""

    field: str
    message: str


def is_own(paths: RepoPaths, repository: GitHubRepository) -> bool:
    """設定が、このリポジトリのものか。ひな形から作った直後は、元のリポジトリのもの。"""
    found = config.read_yaml(paths.config / config.PLATFORM_FILE)["github"]["repository_id"]
    return bool(found == repository.repository_id)


def current_answers(paths: RepoPaths) -> dict[str, Any]:
    """いまの設定を、画面の答えの形にする。やり直しのとき、前の答えから始められるようにする。"""
    platform = config.read_yaml(paths.config / config.PLATFORM_FILE)
    settings = config.read_yaml(paths.config / config.SETTINGS_FILE)
    regions = sorted(settings["regions"].items(), key=lambda item: item[1]["role"] != "primary")
    return {
        "root_id": platform["root_id"],
        "root_display_name": platform["root_display_name"],
        "subscriptions": {
            "control_plane": platform["control_plane"]["subscription_id"],
            **{name: platform["subscriptions"][name] for name in ROLES[1:]},
        },
        "regions": [
            {"name": name, "address_space": region["address_space"]} for name, region in regions
        ],
        "contacts": list(settings["contacts"]["platform_alerts"]),
        "budgets": {name: settings["budgets"].get(name, 0) for name in ROLES},
        "user_domain": platform.get("user_domain", ""),
    }


def edit(
    paths: RepoPaths,
    answers: Answers,
    *,
    tenant_id: str,
    repository: GitHubRepository,
    seeded: bool = False,
) -> Edited:
    """答えを、設定のファイルにする。`paths` は、リポジトリの `main` の中身。

    `seeded` は、このリポジトリの常設部分が、もう Azure にあるか。
    """
    own = is_own(paths, repository)
    platform: dict[str, Any] = {
        "root_id": answers.root_id,
        "root_display_name": answers.root_display_name,
        "tenant_id": tenant_id,
    }
    if answers.user_domain:
        platform["user_domain"] = answers.user_domain
    if answers.billing_scope:
        platform["new_subscriptions"] = True
    before = config.read_yaml(paths.config / config.PLATFORM_FILE) if own else {}
    identity = before.get("subscriptions", {}).get("identity")
    platform["subscriptions"] = {
        **{name: answers.subscriptions.get(name, "") for name in ROLES[1:]},
        **({"identity": identity} if identity else {}),
    }
    platform["control_plane"] = {"subscription_id": answers.subscriptions.get(ROLES[0], "")}
    platform["github"] = {
        "owner": repository.owner,
        "owner_id": repository.owner_id,
        "repository": repository.repository,
        "repository_id": repository.repository_id,
    }
    if repository.owner_type != "User":
        platform["github"]["owner_type"] = repository.owner_type

    settings = config.read_yaml(paths.config / config.SETTINGS_FILE)
    codes = dns.region_codes(paths.config)
    settings["regions"] = {
        region["name"]: {
            "role": "primary" if index == 0 else "secondary",
            "short_name": codes.get(region["name"], ""),
            "address_space": region["address_space"],
        }
        for index, region in enumerate(answers.regions)
    }
    settings["budgets"] = {**({"identity": 0} if identity else {}), **answers.budgets}
    if identity:
        old = config.read_yaml(paths.config / config.SETTINGS_FILE)["budgets"]
        settings["budgets"]["identity"] = old["identity"]
    contacts = settings["contacts"]
    # 画面では、通知先を 1 組だけ聞く。ポータルで、セキュリティの通知先を分けていたら、変えない。
    apart = own and contacts["security"] != contacts["platform_alerts"]
    settings["contacts"] = {
        "security": contacts["security"] if apart else list(answers.contacts),
        "platform_alerts": list(answers.contacts),
    }
    removed: list[str] = []
    if not own:
        # 元の環境だけの値を、持ち込まない。構成は、費用のかからない free から始める。
        settings["profile"] = "free"
        for name in ("reservations", "toggles", "benchmark_exemptions", "dns_forwarding_rules"):
            settings.pop(name, None)
        removed = sorted(
            paths.relative(path)
            for directory in OWNED
            for path in (paths.root / directory).glob("*.yaml")
        )
    return Edited(
        files={
            PLATFORM: PLATFORM_HEADER + _dump(platform),
            SETTINGS: forms.header("platform") + _dump(settings),
        },
        removed=removed,
        seeded=seeded,
    )


def write(source: RepoPaths, edited: Edited, directory: Path) -> tuple[RepoPaths, Edited]:
    """変更を当てた設定を、`directory` に作る。設定から作るファイル（lib/）の変更を、足して返す。"""
    for name in CHECKED:
        shutil.copytree(source.root / name, directory / name)
    for path in edited.removed:
        (directory / path).unlink()
    if not edited.seeded:
        # 種まきで決まった主リージョンに、縛られないようにする。種まきが、書き直す。
        (directory / SEED).unlink(missing_ok=True)
    for path, text in edited.files.items():
        (directory / path).write_text(text, encoding="utf-8")
    paths = RepoPaths(directory)
    changed = [paths.relative(path) for path in library.generate(paths)]
    generated = {
        path: (directory / path).read_text(encoding="utf-8")
        for path in changed
        if (directory / path).is_file()
    }
    return paths, Edited(
        files={**edited.files, **generated},
        removed=[*edited.removed, *(path for path in changed if path not in generated)],
        seeded=edited.seeded,
    )


def missing(answers: Answers) -> list[Fault]:
    """選び忘れ、書き忘れ。"""
    faults = [
        Fault(f"subscriptions.{role}", t("選んでください", "Choose one"))
        for role in ROLES
        if not answers.subscriptions.get(role)
    ]
    if not answers.contacts:
        faults.append(Fault("contacts", t("1 つ以上書いてください", "Enter at least one")))
    faults += [
        Fault(name, t("選んでください", "Choose one"))
        for name in ("billing_scope", "user_domain")
        if getattr(answers, name) is None
    ]
    return faults


def check(paths: RepoPaths, answers: Answers) -> list[Fault]:
    """CI と同じ規則で確かめる。`paths` は、変更を当てた設定。"""
    found = []
    for problem in validate.validate_config(paths, strict=True):
        if problem.level != "error":
            continue
        field_name = _field(problem.source, problem.location, answers)
        message = problem.message_in(current())
        # 画面にない所の指摘は、どのファイルのことかを付ける。
        found.append(Fault(field_name, message if field_name else f"{problem.source}: {message}"))
    # 同じ答えを 2 か所に書くもの（通知先）は、同じ指摘が 2 つ出る。
    return list(dict.fromkeys(found))


def _field(source: str, location: str, answers: Answers) -> str:
    """設定のファイルの中の位置を、画面の入力欄の名前にする。"""
    parts = location.strip("/").split("/")
    if source == PLATFORM:
        if parts[0] == "control_plane":
            return "subscriptions.control_plane"
        if parts[0] in ("root_id", "root_display_name", "user_domain"):
            return parts[0]
        return ".".join(parts[:2]) if parts[0] == "subscriptions" else ""
    if source == SETTINGS:
        if parts[0] in ("contacts",):
            return "contacts"
        if parts[0] == "budgets":
            return ".".join(parts[:2])
        if parts == ["regions"]:
            # 主リージョンは、種まきの後は変えられない。
            return "regions.0.name"
        names = [region["name"] for region in answers.regions]
        if parts[0] == "regions" and len(parts) > 1 and parts[1] in names:
            kind = "address_space" if parts[-1] == "address_space" else "name"
            return f"regions.{names.index(parts[1])}.{kind}"
    return ""


def _dump(value: Mapping[str, Any]) -> str:
    return yaml.safe_dump(dict(value), allow_unicode=True, sort_keys=False, width=1000)
