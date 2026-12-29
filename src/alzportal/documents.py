"""このリポジトリの文書（docs/）を、ポータルで見せる。

文書は日本語が正本で、英語版（`*.en.md`）を隣に置く（ADR-0048）。画面の言語の版を返し、英語版がなければ
日本語版を返す。英語版が、訳したあとに変わった日本語版より古ければ、そのことを知らせる（`stale`）。
探すときは、両方の言語の本文から探す（エージェントは、利用者の言語の語で探す）。
学習資料（LRN）は、ポータルの学習の画面が章として見せる。章の一覧に出すため、ひとことの説明（summary）と
読むのにかかる時間（minutes）も返す。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from alzkit import docs
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.i18n import Language

KIND_BY_PREFIX = {
    "GUIDE": "guide",
    "REQ": "requirements",
    "DES": "design",
    "ADR": "decision",
    "OPS": "operations",
    "LRN": "learn",
}
SNIPPET_RADIUS = 60
MAX_RESULTS = 30


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    kind: str
    status: str
    updated: str
    path: str
    """リポジトリの中の場所（docs/ からの相対パス）。文書の中のリンクを解決するのに使う。"""
    body: str
    language: Language = "ja"
    """この版の言語。英語版がなく日本語版を返したときは ja。"""
    stale: bool = False
    """英語版で、訳したあとに日本語版が変わったもの。"""
    source_path: str = ""
    """日本語版（正本）の場所。英語版のときだけ。"""
    abstract: str = ""
    """ひとことの説明（見出し情報の summary）。学習資料だけが持つ。"""
    minutes: int | None = None
    """読むのにかかる時間（分）。学習資料だけが持つ。"""

    def summary(self) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "status": self.status,
            "updated": self.updated,
            "path": self.path,
            "language": self.language,
            "stale": self.stale,
            "source_path": self.source_path,
        }
        # 学習資料の章の一覧に出すもの。持っている文書だけが返す。
        if self.abstract:
            summary["summary"] = self.abstract
        if self.minutes is not None:
            summary["minutes"] = self.minutes
        return summary


def _entry(
    paths: RepoPaths,
    document: docs.Document,
    language: Language,
    original: docs.Document | None = None,
    **extra: Any,
) -> Entry:
    """一覧と本文に出す形。`original` は、英語版のときの日本語版（正本）。

    ひとことの説明と時間が英語版になければ、日本語版のものを使う。
    """
    meta = {**(original.meta if original else {}), **document.meta}
    minutes = meta.get("minutes")
    return Entry(
        id=document.id,
        title=str(document.meta.get("title", document.id)),
        kind=KIND_BY_PREFIX.get(document.id.split("-", 1)[0], "other"),
        status=str(document.meta.get("status", "")),
        updated=str(document.meta.get("updated", "")),
        path=document.path.relative_to(paths.docs).as_posix(),
        body=document.body,
        language=language,
        abstract=str(meta.get("summary", "")),
        minutes=minutes if isinstance(minutes, int) else None,
        **extra,
    )


class Library:
    def __init__(self, paths: RepoPaths) -> None:
        documents, _ = docs.read_documents(paths)
        translations, _ = docs.read_translations(paths)
        japanese = {
            document.id: _entry(paths, document, "ja") for document in documents if document.id
        }
        sources = {document.path: document for document in documents}
        english: dict[str, Entry] = {}
        for translation in translations:
            original = sources.get(docs.source_path(translation.path))
            if not translation.id or original is None:
                continue
            english[translation.id] = _entry(
                paths,
                translation,
                "en",
                original,
                stale=translation.meta.get("source_hash") != docs.source_hash(original.body),
                source_path=original.path.relative_to(paths.docs).as_posix(),
            )
        self._entries: dict[Language, dict[str, Entry]] = {
            "ja": japanese,
            # 英語版のない文書は、日本語版を返す。
            "en": {**japanese, **english},
        }

    def _current(self, language: Language | None) -> dict[str, Entry]:
        return self._entries[language or i18n.current()]

    def index(self, language: Language | None = None) -> list[dict[str, Any]]:
        """文書の一覧。`language` を省くと、画面の言語。"""
        entries = self._current(language).values()
        return [entry.summary() for entry in sorted(entries, key=lambda e: e.id)]

    def get(self, document_id: str, language: Language | None = None) -> Entry | None:
        """文書。`language` を省くと、画面の言語（英語版がなければ日本語版）。"""
        return self._current(language).get(document_id)

    def search(self, text: str, language: Language | None = None) -> list[dict[str, Any]]:
        """題名と本文から探す。大文字と小文字は区別しない。

        空白で区切った語ごとに探す（エージェントは、語を並べて探す）。多くの語を含むものを先に、
        同じ数なら、題名に含む語の多いものを先に返す。語を 1 つも含まないものは返さない。
        両方の言語の版から探し、`language`（省くと画面の言語）の版で返す。
        """
        terms = list(dict.fromkeys(text.lower().split()))
        if not terms:
            return []
        shown = self._current(language)
        found: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        for document_id, entry in shown.items():
            versions = [entry, *(v[document_id] for v in self._entries.values())]
            texts = [(version.title.lower(), version.body.lower()) for version in versions]
            hits = [term for term in terms if any(term in t or term in b for t, b in texts)]
            if not hits:
                continue
            in_title = sum(any(term in t for t, _ in texts) for term in hits)
            # 抜粋は、返す版から。返す版に語がなければ、最初の段落。
            body = texts[0][1]
            position = min((body.find(term) for term in hits if term in body), default=-1)
            found.append(
                (
                    (-len(hits), -in_title, entry.id),
                    {**entry.summary(), "snippet": _snippet(entry.body, position)},
                )
            )
        return [item for _, item in sorted(found, key=lambda pair: pair[0])][:MAX_RESULTS]


# 抜粋から取り除く、Markdown の記号（見出し、表、強調、コード、リンク先）。
MARKUP = re.compile(r"\]\([^)]*\)?|[#|*`\[\]]|^[-:| ]+$", re.MULTILINE)
LINK_CUT = re.compile(r"\](\([^)\n]*)?\Z")
"""リンク先の途中で終わる文字の並び。"""


def _snippet(body: str, position: int) -> str:
    """見つかった場所の前後を、1 行にして返す。本文になければ、最初の段落。"""
    if position < 0:
        position = 0
    start = max(0, position - SNIPPET_RADIUS)
    # リンク先の途中から始まるなら、リンク先の頭まで戻す（リンク先は、下でまとめて消える）。
    if cut := LINK_CUT.search(body, 0, start):
        start = cut.start()
    end = min(len(body), position + SNIPPET_RADIUS)
    text = " ".join(MARKUP.sub(" ", body[start:end]).split())
    return ("…" if start > 0 else "") + text + ("…" if end < len(body) else "")
