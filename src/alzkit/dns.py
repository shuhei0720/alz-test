"""Private DNS ゾーンの名前の決まり。

- 基盤の共有のゾーン（Private Link 用）は config/private-dns-zones.yaml にある。Terraform の
  modules/config の private_dns_zone_names と同じ値
- カスタムのゾーンは、払い出しの定義の private_dns_zones に書き、基盤が接続用サブスクリプションに
  作る。すべてのハブにリンクするので、名前がほかのゾーンと重なると、どちらかの名前が引けなくなる。
  そのため、同じ名前だけでなく、上下の関係にある名前（`a.example` と `b.a.example`）も重なりとみなす

検証は `alzkit.validate` が使い、ポータルの申請のフォームも同じ規則で確かめる。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from alzkit import config
from alzkit.problems import Language

SHARED_ZONES_FILE = "private-dns-zones.yaml"

# Private Link の名前に使う語。カスタムのゾーンには使えない。
RESERVED_LABELS = ("privatelink",)


def region_codes(config_dir: Path) -> dict[str, str]:
    """リージョンの略号。Azure Backup のゾーンの名前に入る。"""
    return dict(config.read_yaml(config_dir / SHARED_ZONES_FILE)["backup_region_codes"])


def shared_zone_names(config_dir: Path, primary_region: str) -> list[str]:
    """基盤の共有のゾーンの名前。{regionName} と {regionCode} は主リージョンに置き換える。"""
    data = config.read_yaml(config_dir / SHARED_ZONES_FILE)
    code = region_codes(config_dir)[primary_region]
    return [
        name.replace("{regionName}", primary_region).replace("{regionCode}", code)
        for name in data["zones"]
    ]


def overlaps(first: str, second: str) -> bool:
    """同じ名前か、一方が他方の下にある（`a.example` と `b.a.example`）。

    大文字と小文字は区別しない。
    """
    a, b = first.lower(), second.lower()
    return a == b or a.endswith(f".{b}") or b.endswith(f".{a}")


def under(name: str, suffix: str) -> bool:
    """`name` が `suffix` の下にある（同じ名前は含まない）。"""
    return name.lower().endswith(f".{suffix.lower()}")


def custom_zone_problem(
    name: str,
    *,
    suffixes: Iterable[str],
    shared: Iterable[str],
    taken: Mapping[str, str],
    language: Language = "ja",
) -> str | None:
    """カスタムのゾーンの名前に問題があれば、その説明。なければ None。

    `suffixes` は、カスタムのゾーンを作ってよい名前の末尾（config/settings.yaml の
    custom_dns_suffixes）。`shared` は基盤の共有のゾーン。`taken` は、ほかのカスタムのゾーンの
    名前から、持ち主（払い出しの名前）。`language` は説明の言語（英語は、ポータルの画面に出す。
    ADR-0048）。
    """

    def text(ja: str, en: str) -> str:
        return en if language == "en" else ja

    labels = name.lower().split(".")
    if any(label in RESERVED_LABELS for label in labels):
        return text(
            "privatelink を含む名前は、Private Link 用です。カスタムのゾーンには使えません",
            "Names with privatelink are for Private Link and cannot be used for custom zones",
        )
    allowed = sorted(suffixes)
    if not any(under(name, suffix) for suffix in allowed):
        if not allowed:
            return text(
                "カスタムのゾーンを作れる名前の末尾が、基盤の設定（custom_dns_suffixes）に"
                "ありません",
                "The platform settings have no name suffixes for custom zones "
                "(custom_dns_suffixes)",
            )
        return text(
            f"名前は、次のどれかの下にしてください: {', '.join(allowed)}",
            f"Put the name under one of: {', '.join(allowed)}",
        )
    for zone in shared:
        if overlaps(name, zone):
            return text(
                f"基盤の共有のゾーン {zone} と重なります",
                f"Overlaps the shared platform zone {zone}",
            )
    for zone, owner in sorted(taken.items()):
        if overlaps(name, zone):
            if zone.lower() == name.lower():
                return text(
                    f"{owner} に同じ名前のゾーンがあります",
                    f"{owner} already has a zone with the same name",
                )
            return text(
                f"{owner} のゾーン {zone} と重なります（一方が他方の下にある名前は作れません）",
                f"Overlaps the zone {zone} of {owner} (one zone name cannot be under the other)",
            )
    return None
