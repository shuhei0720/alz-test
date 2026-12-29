from __future__ import annotations

import pytest

from alzkit import docs
from alzkit.paths import RepoPaths
from alzportal import documents, i18n
from alzportal.documents import Library

pytestmark = pytest.mark.req("FR-PRT-10")


def test_index_lists_every_document_once(library: Library) -> None:
    index = library.index()
    ids = [entry["id"] for entry in index]

    assert ids == sorted(set(ids))
    assert {"REQ-001", "DES-001", "DES-007", "OPS-001"} <= set(ids)
    assert "body" not in index[0]


def test_kind_follows_the_identifier(library: Library) -> None:
    kinds = {entry["id"].split("-")[0]: entry["kind"] for entry in library.index()}
    expected = {
        "ADR": "decision",
        "DES": "design",
        "GUIDE": "guide",
        "LRN": "learn",
        "OPS": "operations",
        "REQ": "requirements",
    }

    assert {"ADR", "DES", "GUIDE", "OPS", "REQ"} <= set(kinds)
    assert kinds == {prefix: expected[prefix] for prefix in kinds}


def test_every_kind_of_document_has_a_name(library: Library) -> None:
    """文書の種類を増やしたら、ポータルでの分け方も決める。"""
    assert "other" not in {entry["kind"] for entry in library.index()}


def test_document_carries_its_text_and_place(library: Library) -> None:
    entry = library.get("DES-007")

    assert entry is not None
    assert entry.path == "design/DES-007-portal.md"
    assert entry.body.lstrip().startswith("# ")
    assert library.get("DES-999") is None


def test_search_puts_title_matches_first(library: Library) -> None:
    results = library.search("ポータル")

    assert "DES-007" in [result["id"] for result in results if "ポータル" in result["title"]]
    assert all("snippet" in result for result in results)
    in_title = ["ポータル" in result["title"] for result in results]
    assert in_title == sorted(in_title, reverse=True)


def test_snippet_is_plain_text(library: Library) -> None:
    """抜粋は、画面にそのまま出す。Markdown の記号やリンク先を残さない。"""
    snippets = [result["snippet"] for result in library.search("フォールバック")]

    assert snippets
    for snippet in snippets:
        assert not set(snippet) & set("#|`*[]")
        assert "](" not in snippet and ".md" not in snippet


def test_snippet_does_not_start_inside_a_link() -> None:
    """抜粋の頭が、リンクのどこに当たっても、リンク先を残さない。"""
    body = "前の文。[設計](../design/DES-005-network.md)の 6 章を見る。" + "続きの文。" * 40
    for position in range(len(body)):
        snippet = documents._snippet(body, position)
        assert ".md" not in snippet and "(" not in snippet and "]" not in snippet


@pytest.mark.req("FR-AGT-14")
def test_search_finds_documents_with_more_of_the_words_first(library: Library) -> None:
    """語を並べて探したら、語ごとに探し、多くの語を含む文書を先に返すこと（エージェントの探し方）。"""
    results = library.search("適用除外　申請 どこにも書いていないことば")
    ids = [result["id"] for result in results]

    assert "GUIDE-002" in ids
    both = [
        result["id"]
        for result in results
        if all(word in library.get(result["id"]).body for word in ("適用除外", "申請"))
    ]
    assert ids[: len(both)] == both


def test_search_ignores_case_and_blank_text(library: Library) -> None:
    assert library.search("container apps") == library.search("Container Apps") != []
    assert library.search("   ") == []
    assert library.search("どこにも書いていないことば") == []


# --- 英語版（ADR-0048） ------------------------------------------------------

JAPANESE = (
    "---\nid: ADR-0001\ntitle: 判断\nstatus: draft\nupdated: 2026-12-20\n---\n\n"
    "# 判断\n\n本文の段落。\n"
)


def _english(body_hash: str) -> str:
    return (
        "---\nid: ADR-0001\ntitle: Decision\nstatus: draft\nupdated: 2026-12-20\n"
        f"source_hash: {body_hash}\n---\n\n# Decision\n\nA paragraph.\n"
    )


def _library(scratch_repo: RepoPaths, *, english: str | None) -> Library:
    folder = scratch_repo.docs / "adr"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ADR-0001-x.md").write_text(JAPANESE, encoding="utf-8")
    (folder / "ADR-0002-y.md").write_text(
        JAPANESE.replace("ADR-0001", "ADR-0002").replace("判断", "別の判断"), encoding="utf-8"
    )
    if english is not None:
        (folder / "ADR-0001-x.en.md").write_text(english, encoding="utf-8")
    return Library(scratch_repo)


def test_documents_follow_the_language_of_the_screen(scratch_repo: RepoPaths) -> None:
    _, body = docs.split_front_matter(JAPANESE)
    library = _library(scratch_repo, english=_english(docs.source_hash(body)))

    assert library.get("ADR-0001").title == "判断"
    with i18n.using("en"):
        entry = library.get("ADR-0001")
        index = {item["id"]: item for item in library.index()}
    assert (entry.title, entry.language, entry.stale) == ("Decision", "en", False)
    assert entry.path == "adr/ADR-0001-x.en.md" and entry.source_path == "adr/ADR-0001-x.md"
    # 英語版のない文書は、日本語版を返す。
    assert index["ADR-0002"]["title"] == "別の判断" and index["ADR-0002"]["language"] == "ja"


def test_outdated_translation_is_marked(scratch_repo: RepoPaths) -> None:
    library = _library(scratch_repo, english=_english("000000000000"))

    with i18n.using("en"):
        assert library.get("ADR-0001").stale is True


def test_search_finds_both_languages_and_answers_in_the_screen_language(
    scratch_repo: RepoPaths,
) -> None:
    _, body = docs.split_front_matter(JAPANESE)
    library = _library(scratch_repo, english=_english(docs.source_hash(body)))

    with i18n.using("en"):
        by_japanese = library.search("段落")
        by_english = library.search("paragraph")
    assert [hit["title"] for hit in by_japanese] == ["Decision", "別の判断"]
    assert [hit["title"] for hit in by_english] == ["Decision"]
    assert [hit["title"] for hit in library.search("paragraph")] == ["判断"]


# --- 学習資料（FR-PRT-36） ---------------------------------------------------

CHAPTER = (
    "---\nid: LRN-001\ntitle: 基盤の全体像\nstatus: draft\nupdated: 2026-12-20\n"
    "summary: 基盤を形づくる部品と、その分け方\nminutes: 30\n---\n\n# 基盤の全体像\n\n本文。\n"
)


def _course(scratch_repo: RepoPaths, *, english: str | None) -> Library:
    folder = scratch_repo.docs / "learn"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "LRN-001-overview.md").write_text(CHAPTER, encoding="utf-8")
    (folder / "LRN-002-next.md").write_text(
        CHAPTER.replace("LRN-001", "LRN-002").replace("全体像", "次の章"), encoding="utf-8"
    )
    if english is not None:
        (folder / "LRN-001-overview.en.md").write_text(english, encoding="utf-8")
    return Library(scratch_repo)


@pytest.mark.req("FR-PRT-36")
def test_chapters_carry_their_summary_and_reading_time(scratch_repo: RepoPaths) -> None:
    _, body = docs.split_front_matter(CHAPTER)
    english = (
        "---\nid: LRN-001\ntitle: The platform as a whole\nstatus: draft\nupdated: 2026-12-20\n"
        "summary: The parts of the platform and how they are divided\nminutes: 30\n"
        f"source_hash: {docs.source_hash(body)}\n---\n\n# The platform as a whole\n\nText.\n"
    )
    library = _course(scratch_repo, english=english)

    index = {item["id"]: item for item in library.index()}
    assert index["LRN-001"]["kind"] == "learn"
    assert index["LRN-001"]["summary"] == "基盤を形づくる部品と、その分け方"
    assert index["LRN-001"]["minutes"] == 30
    with i18n.using("en"):
        english_index = {item["id"]: item for item in library.index()}
        found = library.search("whole")
    first = english_index["LRN-001"]
    assert first["summary"] == "The parts of the platform and how they are divided"
    assert first["minutes"] == 30
    assert found[0]["summary"] == first["summary"]
    # 英語版のない章は、日本語版のまま。
    assert english_index["LRN-002"]["summary"] == "基盤を形づくる部品と、その分け方"
    assert english_index["LRN-002"]["language"] == "ja"


@pytest.mark.req("FR-PRT-36")
def test_translation_without_a_summary_falls_back_to_the_original(
    scratch_repo: RepoPaths,
) -> None:
    english = (
        "---\nid: LRN-001\ntitle: The platform as a whole\nstatus: draft\nupdated: 2026-12-20\n"
        "source_hash: 000000000000\n---\n\n# The platform as a whole\n"
    )
    library = _course(scratch_repo, english=english)

    with i18n.using("en"):
        item = {entry["id"]: entry for entry in library.index()}["LRN-001"]
    assert (item["title"], item["summary"], item["minutes"]) == (
        "The platform as a whole",
        "基盤を形づくる部品と、その分け方",
        30,
    )


def test_other_documents_carry_no_summary(library: Library) -> None:
    """ひとことの説明と時間は、学習資料の見出し情報にだけある。ほかの文書の一覧の形は変えない。"""
    entry = {item["id"]: item for item in library.index()}["DES-007"]

    assert "summary" not in entry and "minutes" not in entry
