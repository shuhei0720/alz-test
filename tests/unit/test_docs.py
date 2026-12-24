from __future__ import annotations

from pathlib import Path

import pytest

from alzkit import docs
from alzkit.paths import RepoPaths

VALID = """---
id: {doc_id}
title: {title}
status: draft
updated: 2026-12-17
---

# {title}
"""


def _write(paths: RepoPaths, relative: str, text: str) -> Path:
    path = paths.docs / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _doc(paths: RepoPaths, relative: str, doc_id: str, body: str = "", title: str = "題名") -> Path:
    return _write(paths, relative, VALID.format(doc_id=doc_id, title=title) + body)


def _messages(paths: RepoPaths, *, translations: bool = False) -> list[str]:
    """問題の一覧。英語版がないことは、英語版を調べるテストだけで見る。"""
    return [
        str(problem)
        for problem in docs.check_documents(paths)
        if translations or not str(problem).endswith("がありません（ADR-0048）")
    ]


def _translate(paths: RepoPaths, relative: str, body: str, **meta: str) -> Path:
    """日本語版 `relative` の英語版を、いまの日本語の本文のハッシュで書く。"""
    original = paths.docs / relative
    source_meta, source_body = docs.split_front_matter(original.read_text(encoding="utf-8"))
    assert source_meta is not None
    fields = {
        **source_meta,
        "title": "Title",
        "source_hash": docs.source_hash(source_body),
        **meta,
    }
    front = "\n".join(f"{key}: {value}" for key, value in fields.items())
    path = docs.translation_path(original)
    path.write_text(f"---\n{front}\n---\n\n# Title\n{body}", encoding="utf-8")
    return path


def test_front_matter_is_split_and_dates_stay_strings() -> None:
    meta, body = docs.split_front_matter(VALID.format(doc_id="REQ-001", title="要件"))

    assert meta == {
        "id": "REQ-001",
        "title": "要件",
        "status": "draft",
        "updated": "2026-12-17",
    }
    assert body.strip() == "# 要件"
    assert docs.split_front_matter("# 見出し情報なし\n") == (None, "# 見出し情報なし\n")


def test_valid_documents_pass(scratch_repo: RepoPaths) -> None:
    _doc(
        scratch_repo,
        "requirements/REQ-001-requirements.md",
        "REQ-001",
        "[設計](../design/DES-001.md)\n",
    )
    _doc(scratch_repo, "design/DES-001.md", "DES-001")

    assert _messages(scratch_repo) == []


def test_missing_front_matter(scratch_repo: RepoPaths) -> None:
    _write(scratch_repo, "design/DES-001-x.md", "# 見出し情報なし\n")
    assert any("見出し情報" in message for message in _messages(scratch_repo))


def test_front_matter_is_validated_by_schema(scratch_repo: RepoPaths) -> None:
    _write(
        scratch_repo,
        "design/DES-001-x.md",
        VALID.format(doc_id="DES-001", title="題名").replace("status: draft", "status: done"),
    )
    problems = docs.check_documents(scratch_repo)
    assert [p.location for p in problems if "ADR-0048" not in p.message] == ["/status"]


def test_id_filename_and_directory_must_agree(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/architecture.md", "DES-001")
    _doc(scratch_repo, "design/ADR-0001-x.md", "ADR-0001")

    messages = _messages(scratch_repo)

    assert any("ファイル名を DES-001-<名前>.md" in message for message in messages)
    assert any("ADR-0001 は docs/adr/ に置いて" in message for message in messages)


def test_duplicate_ids(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/DES-001-a.md", "DES-001")
    _doc(scratch_repo, "design/DES-001-b.md", "DES-001")
    assert any("重複" in message for message in _messages(scratch_repo))


def test_invalid_date(scratch_repo: RepoPaths) -> None:
    _write(
        scratch_repo,
        "design/DES-001-x.md",
        VALID.format(doc_id="DES-001", title="題名").replace("2026-12-17", "'2026-13-40'"),
    )
    assert any("日付として正しくありません" in message for message in _messages(scratch_repo))


def test_superseded_document_needs_existing_successor(scratch_repo: RepoPaths) -> None:
    text = VALID.format(doc_id="ADR-0001", title="旧").replace(
        "status: draft", "status: superseded"
    )
    _write(scratch_repo, "adr/ADR-0001-old.md", text)
    assert any("後継を書いて" in message for message in _messages(scratch_repo))

    _write(
        scratch_repo,
        "adr/ADR-0001-old.md",
        text.replace("updated:", "superseded_by: ADR-0002\nupdated:"),
    )
    assert any("文書 ADR-0002 がありません" in message for message in _messages(scratch_repo))

    _doc(scratch_repo, "adr/ADR-0002-new.md", "ADR-0002")
    assert _messages(scratch_repo) == []


def test_broken_and_escaping_links_are_reported(scratch_repo: RepoPaths) -> None:
    body = "[ない](missing.md) [外](../../../etc/passwd) [外部](https://example.com) [節](#x)\n"
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001", body)

    messages = _messages(scratch_repo)

    assert len(messages) == 2
    assert any("リンク先がありません: missing.md" in message for message in messages)
    assert any("リポジトリの外を指す" in message for message in messages)


def test_links_to_files_that_requests_remove_are_reported(scratch_repo: RepoPaths) -> None:
    """払い出しとチームの定義には、リンクしない。

    取り消した払い出しの定義は、消してよい（OPS-004）。リンクがあると、消す PR の検査が落ちる。
    """
    zone = "../../config/landing-zones/sales-portal.yaml"
    team = "../../config/teams/new-team.yaml"
    body = f"[払い出し]({zone}) [チーム]({team}) [設定](../../config/settings.yaml) `{zone}`\n"
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001", body)

    messages = _messages(scratch_repo)

    assert len(messages) == 2
    assert any(f"パスだけを書いてください: {zone}" in message for message in messages)
    assert any(f"パスだけを書いてください: {team}" in message for message in messages)


def test_links_inside_code_are_ignored(scratch_repo: RepoPaths) -> None:
    body = "`[x](missing.md)`\n\n```\n[y](missing-too.md)\n```\n"
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001", body)
    assert _messages(scratch_repo) == []


def test_link_with_anchor_checks_the_file_part(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001", "[節](DES-002-y.md#section)\n")
    _doc(scratch_repo, "design/DES-002-y.md", "DES-002")
    assert _messages(scratch_repo) == []


def test_generated_index_is_checked_and_rewritten(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "requirements/REQ-001-requirements.md", "REQ-001", title="要件定義書")
    _doc(scratch_repo, "adr/ADR-0001-x.md", "ADR-0001", title="判断")
    readme = _write(
        scratch_repo,
        "README.md",
        "# 文書\n\n<!-- generated:index:start -->\n古い\n<!-- generated:index:end -->\n",
    )

    assert any("自動生成ブロックが古く" in message for message in _messages(scratch_repo))

    changed, problems = docs.write_generated(scratch_repo)

    assert changed == [readme] and problems == []
    text = readme.read_text(encoding="utf-8")
    assert "| ADR-0001 | [判断](adr/ADR-0001-x.md) | 作成中 | 2026-12-17 |" in text
    assert text.index("ADR-0001") < text.index("REQ-001")
    assert "古い" not in text
    assert _messages(scratch_repo) == []
    assert docs.write_generated(scratch_repo) == ([], [])


@pytest.mark.req("FR-DOC-03")
def test_generated_toggles_table_follows_schema_and_profiles(scratch_repo: RepoPaths) -> None:
    table = docs.render_toggles(scratch_repo, scratch_repo.docs / "x.md")

    lines = table.splitlines()
    assert lines[0] == "| 項目 | キー | free | production | 説明 | 費用がかかるもの |"
    assert any(line.startswith("| Azure Firewall | `firewall` | 無効 | 有効 |") for line in lines)
    # 費用のかかる項目には何にかかるかを、かからない項目には「なし」を書く。
    costs = {line.split(" | ")[1]: line.rstrip(" |").split(" | ")[-1] for line in lines[2:]}
    assert costs["`guardrails_enforced`"] == "なし"
    assert costs["`firewall`"] not in ("", "なし")
    # 有効にできない項目には、その理由を書く。
    unavailable = [line.split(" | ")[1] for line in lines if "いまは有効にできない。" in line]
    assert unavailable == ["`vm_backup`"]
    assert any(
        line.startswith("| DDoS 保護 | `ddos_protection` | none | network |")
        for line in table.splitlines()
    )
    # 一覧で書く項目は、並べて出す。
    assert any(
        line.startswith(
            "| Defender for Cloud の有料プラン | `defender_plans` | resource_manager、key_vault | "
        )
        for line in table.splitlines()
    )


def test_unknown_generated_block(scratch_repo: RepoPaths) -> None:
    _write(
        scratch_repo, "README.md", "<!-- generated:nope:start -->\n<!-- generated:nope:end -->\n"
    )
    assert any("'nope' は定義されていません" in message for message in _messages(scratch_repo))


REQUIREMENTS = """
| ID | 要件 |
|:--|:--|
| FR-NET-01 | ハブを置く |
| NFR-OPS-03 | 削除を止める |
"""


def _test_file(paths: RepoPaths, relative: str, text: str) -> None:
    path = paths.tests / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_requirement_markers_must_point_to_defined_requirements(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "requirements/REQ-001-requirements.md", "REQ-001", REQUIREMENTS)
    _test_file(
        scratch_repo,
        "spec/test_network.py",
        "import pytest\n\n\n"
        '@pytest.mark.req("FR-NET-01", "FR-NET-99")\n'
        "def test_hub():\n    pass\n",
    )

    assert _messages(scratch_repo) == [
        "[error] tests/spec/test_network.py: 要件 FR-NET-99 は要件定義書にありません"
    ]


def test_requirement_marker_arguments_must_be_literal_strings(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "requirements/REQ-001-requirements.md", "REQ-001", REQUIREMENTS)
    _test_file(
        scratch_repo,
        "spec/test_network.py",
        'import pytest\n\nID = "FR-NET-01"\n\n\n@pytest.mark.req(ID)\ndef test_hub():\n    pass\n',
    )

    assert _messages(scratch_repo) == [
        "[error] tests/spec/test_network.py:6 行目: "
        "pytest.mark.req には要件 ID を文字列で直接書いてください"
    ]


def test_duplicate_requirement_ids_are_reported(scratch_repo: RepoPaths) -> None:
    _doc(
        scratch_repo,
        "requirements/REQ-001-requirements.md",
        "REQ-001",
        REQUIREMENTS + "| FR-NET-01 | 重複 |\n",
    )

    assert _messages(scratch_repo) == [
        "[error] docs/requirements/REQ-001-requirements.md: 要件 ID FR-NET-01 が重複しています"
    ]


def test_traceability_table_lists_tests_per_requirement(scratch_repo: RepoPaths) -> None:
    block = "<!-- generated:traceability:start -->\n<!-- generated:traceability:end -->\n"
    path = _doc(
        scratch_repo, "requirements/REQ-001-requirements.md", "REQ-001", REQUIREMENTS + block
    )
    _test_file(
        scratch_repo,
        "plan/test_guard.py",
        "import pytest\n\n"
        'pytestmark = pytest.mark.req("NFR-OPS-03")\n\n\n'
        '@pytest.mark.req("NFR-OPS-03")\ndef test_guard():\n    pass\n',
    )

    assert any("古くなっています" in message for message in _messages(scratch_repo))
    docs.write_generated(scratch_repo)

    text = path.read_text(encoding="utf-8")
    assert "テストが対応している要件: 1 / 2" in text
    assert (
        "| NFR-OPS-03 | `tests/plan/test_guard.py`, `tests/plan/test_guard.py::test_guard` |"
        in text
    )
    assert "FR-NET-01 |  " not in text
    assert _messages(scratch_repo) == []


@pytest.mark.req("FR-DOC-02")
def test_repository_documents_pass(repository: RepoPaths) -> None:
    assert [str(problem) for problem in docs.check_documents(repository)] == []


@pytest.mark.parametrize("prefix", sorted(docs.DIRECTORY_BY_PREFIX))
def test_every_id_prefix_in_schema_has_a_directory(repo: RepoPaths, prefix: str) -> None:
    from alzkit import schema

    pattern = schema.load_schemas(repo.schemas)["doc-frontmatter.schema.json"]["properties"]["id"][
        "pattern"
    ]
    assert prefix in pattern


# --- 英語版（ADR-0048） ------------------------------------------------------


def test_every_document_needs_an_english_version(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001")

    assert _messages(scratch_repo, translations=True) == [
        "[error] docs/design/DES-001-x.md: 英語版 DES-001-x.en.md がありません（ADR-0048）"
    ]

    _translate(scratch_repo, "design/DES-001-x.md", "")
    assert _messages(scratch_repo, translations=True) == []


def test_english_version_must_match_the_japanese_identity(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001")
    _translate(scratch_repo, "design/DES-001-x.md", "", id="DES-002", status="approved")

    messages = _messages(scratch_repo, translations=True)
    assert (
        "[error] docs/design/DES-001-x.en.md:/id: 日本語版と同じにしてください（DES-001）"
        in messages
    )
    assert (
        "[error] docs/design/DES-001-x.en.md:/status: 日本語版と同じにしてください（draft）"
        in messages
    )


def test_english_version_without_japanese_source(scratch_repo: RepoPaths) -> None:
    _write(
        scratch_repo,
        "design/DES-001-x.en.md",
        "---\nid: DES-001\ntitle: T\nstatus: draft\nupdated: 2026-12-20\n"
        "source_hash: 000000000000\n---\n",
    )
    assert "日本語版 DES-001-x.md がありません" in " ".join(_messages(scratch_repo))


def test_source_hash_is_required_only_in_english(scratch_repo: RepoPaths) -> None:
    _write(
        scratch_repo,
        "design/DES-001-x.md",
        VALID.format(doc_id="DES-001", title="題名").replace(
            "status: draft", "status: draft\nsource_hash: 0123456789ab"
        ),
    )
    _translate(scratch_repo, "design/DES-001-x.md", "")
    path = scratch_repo.docs / "design/DES-001-x.en.md"
    path.write_text(
        "\n".join(line for line in path.read_text().splitlines() if "source_hash" not in line),
        encoding="utf-8",
    )

    messages = _messages(scratch_repo)
    assert any("DES-001-x.md:/source_hash: source_hash は英語版にだけ" in m for m in messages)
    assert any(
        "DES-001-x.en.md:/source_hash: 訳した日本語の本文のハッシュがありません" in m
        for m in messages
    )


def test_changed_japanese_makes_the_translation_stale_but_not_an_error(
    scratch_repo: RepoPaths,
) -> None:
    original = _doc(scratch_repo, "design/DES-001-x.md", "DES-001", "本文\n")
    english = _translate(scratch_repo, "design/DES-001-x.md", "Body\n")
    assert docs.stale_translations(scratch_repo) == ([], [])

    original.write_text(original.read_text(encoding="utf-8") + "足した段落\n", encoding="utf-8")

    problems = docs.check_documents(scratch_repo)
    assert [p.level for p in problems] == ["warning"]
    assert "訳したあとに日本語版が変わっています" in problems[0].message
    assert docs.stale_translations(scratch_repo) == ([], [english])

    assert docs.mark_translated(scratch_repo, english) == []
    assert docs.check_documents(scratch_repo) == []
    assert english.read_text(encoding="utf-8").endswith("# Title\nBody\n")


def test_dates_and_generated_blocks_do_not_make_translations_stale(
    scratch_repo: RepoPaths,
) -> None:
    body = "<!-- generated:index:start -->\n<!-- generated:index:end -->\n"
    original = _doc(scratch_repo, "design/DES-001-x.md", "DES-001", body)
    english = _translate(scratch_repo, "design/DES-001-x.md", body)
    docs.write_generated(scratch_repo)
    original.write_text(
        original.read_text(encoding="utf-8").replace("2026-12-17", "2026-12-20"), encoding="utf-8"
    )

    assert docs.stale_translations(scratch_repo) == ([], [])
    assert "| DES-001 | [Title](DES-001-x.en.md) | Draft |" in english.read_text(encoding="utf-8")
    assert "| DES-001 | [題名](DES-001-x.md) | 作成中 |" in original.read_text(encoding="utf-8")


def test_english_documents_link_to_english_versions(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001", "[次](DES-002-y.md)\n")
    _doc(scratch_repo, "design/DES-002-y.md", "DES-002")
    _translate(scratch_repo, "design/DES-002-y.md", "")
    _translate(
        scratch_repo, "design/DES-001-x.md", "[Next](DES-002-y.md)\n[日本語](DES-001-x.md)\n"
    )

    assert _messages(scratch_repo) == [
        "[error] docs/design/DES-001-x.en.md: 英語の文書からは英語版にリンクしてください: "
        "DES-002-y.md → DES-002-y.en.md"
    ]

    _translate(scratch_repo, "design/DES-001-x.md", "[Next](DES-002-y.en.md)\n")
    assert _messages(scratch_repo) == []


def test_english_documents_use_english_screen_recordings(scratch_repo: RepoPaths) -> None:
    media = scratch_repo.root / "portal" / "public" / "media"
    media.mkdir(parents=True)
    for name in ("approve.gif", "approve.en.gif", "phone.gif"):
        (media / name).write_bytes(b"GIF89a")
    image = "../../portal/public/media"
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001", f"![承認]({image}/approve.gif)\n")
    _translate(
        scratch_repo,
        "learn/LRN-001-x.md",
        f"![Approve]({image}/approve.gif)\n![Phone]({image}/phone.gif)\n",
    )

    assert _messages(scratch_repo) == [
        "[error] docs/learn/LRN-001-x.en.md: 英語の文書からは英語版にリンクしてください: "
        f"{image}/approve.gif → approve.en.gif"
    ]


QUIZ = """
```quiz
? 申請を承認するのはだれ？
- 利用者
+ 基盤管理者
> 承認は基盤管理者の仕事です。
```
"""


def test_quizzes_follow_the_format(scratch_repo: RepoPaths) -> None:
    broken = QUIZ.replace("+ 基盤管理者", "- 基盤管理者")
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001", QUIZ + broken + QUIZ.replace("> ", "* "))

    assert _messages(scratch_repo) == [
        f"[error] docs/learn/LRN-001-x.md: {number} 問目の書式が違います。`? 問い` の 1 行、"
        "`- 選択肢` と `+ 正しい選択肢`（正しいものは 1 つ、全部で 2〜5 個）、`> 説明` の行で書く"
        for number in (2, 3)
    ]


def test_learning_material_must_keep_its_reading_time(scratch_repo: RepoPaths) -> None:
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001")
    _translate(scratch_repo, "learn/LRN-001-x.md", "", minutes=10)  # type: ignore[arg-type]

    assert _messages(scratch_repo) == [
        "[error] docs/learn/LRN-001-x.en.md:/minutes: 日本語版と同じにしてください（なし）"
    ]


def test_root_documents_follow_the_github_convention(scratch_repo: RepoPaths) -> None:
    (scratch_repo.root / "README.md").write_text("[日本語](README.ja.md) [C](CONTRIBUTING.ja.md)\n")
    (scratch_repo.root / "README.ja.md").write_text("[English](README.md)\n")
    (scratch_repo.root / "CONTRIBUTING.md").write_text("# Contributing\n")
    (scratch_repo.root / "CONTRIBUTING.ja.md").write_text("# 貢献\n")

    assert _messages(scratch_repo) == [
        "[error] README.md: 英語の文書からは英語版にリンクしてください: "
        "CONTRIBUTING.ja.md → CONTRIBUTING.md"
    ]


def test_translation_paths() -> None:
    path = Path("docs/adr/ADR-0001-x.md")
    assert docs.translation_path(path) == Path("docs/adr/ADR-0001-x.en.md")
    assert docs.source_path(docs.translation_path(path)) == path
    assert docs.is_translation(Path("docs/adr/ADR-0001-x.en.md"))
    assert not docs.is_translation(path)


def test_source_hash_is_written_as_a_string(scratch_repo: RepoPaths) -> None:
    """数字だけのハッシュでも、数として読まれないこと。"""
    _doc(scratch_repo, "design/DES-001-x.md", "DES-001")
    english = _translate(scratch_repo, "design/DES-001-x.md", "", source_hash="000000000000")
    assert docs.mark_translated(scratch_repo, english) == []

    meta, _ = docs.split_front_matter(english.read_text(encoding="utf-8"))
    assert meta is not None and isinstance(meta["source_hash"], str)
    assert '\nsource_hash: "' in english.read_text(encoding="utf-8")


CODE = "a = 1\n# 説明\nb = 2\nc = 3\n"
EXCERPT = "\n```hcl\n# 説明\nb = 2\n```\n\n（[x.tf](../../x.tf) の {lines} 行目）\n"


@pytest.mark.req("FR-DOC-02")
def test_code_excerpts_must_match_the_lines_they_name(scratch_repo: RepoPaths) -> None:
    (scratch_repo.root / "x.tf").write_text(CODE, encoding="utf-8")
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001", EXCERPT.format(lines="2〜3"))
    assert _messages(scratch_repo) == []

    # コードの前に行が増えると、抜き出しの行番号がずれる。
    (scratch_repo.root / "x.tf").write_text("z = 0\n" + CODE, encoding="utf-8")
    assert _messages(scratch_repo) == [
        "[error] docs/learn/LRN-001-x.md: 15 行目のコードの抜き出しが、../../x.tf の 2〜3 行目と"
        "違います（いまは 3〜4 行目にある）"
    ]

    (scratch_repo.root / "x.tf").write_text(CODE.replace("b = 2", "b = 5"), encoding="utf-8")
    assert _messages(scratch_repo) == [
        "[error] docs/learn/LRN-001-x.md: 15 行目のコードの抜き出しが、../../x.tf の 2〜3 行目と"
        "違います（同じ内容が見つからない）"
    ]


@pytest.mark.req("FR-DOC-02")
def test_files_that_requests_rewrite_are_not_named_by_line(scratch_repo: RepoPaths) -> None:
    """申請がファイルを書き換えると、行がずれる。申請の PR は、文書を一緒に直せない。

    払い出しとチームの定義は、リンクもしない（抜き出しの元として書けない）ので、ここでは設定のファイルで見る。
    """
    target = "config/settings.yaml"
    file = scratch_repo.root / target
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(CODE, encoding="utf-8")
    block = "\n```yaml\n# 説明\nb = 2\n```\n\n"
    _doc(
        scratch_repo,
        "learn/LRN-001-x.md",
        "LRN-001",
        f"{block}（[{target}](../../{target}) の 2〜3 行目）\n",
    )
    assert _messages(scratch_repo) == [
        "[error] docs/learn/LRN-001-x.md: 15 行目のコードの抜き出しは、申請で書き換わるファイル"
        f"（../../{target}）を行番号で指しています。行番号を書かずに「から」と書いてください"
    ]

    # 行番号を書かなければ、中身が変わっても、検査は通る。
    _doc(
        scratch_repo,
        "learn/LRN-001-x.md",
        "LRN-001",
        f"{block}（[{target}](../../{target}) から）\n",
    )
    file.write_text("z = 0\n" + CODE.replace("b = 2", "b = 5"), encoding="utf-8")
    assert _messages(scratch_repo) == []


def test_code_block_without_a_source_line_is_not_an_excerpt(scratch_repo: RepoPaths) -> None:
    (scratch_repo.root / "x.tf").write_text(CODE, encoding="utf-8")
    body = "\n```hcl\nb = 9\n```\n\n[x.tf](../../x.tf) の 2〜3 行目を見る。\n"
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001", body)
    assert _messages(scratch_repo) == []


def test_english_excerpts_name_the_same_lines_as_japanese(scratch_repo: RepoPaths) -> None:
    (scratch_repo.root / "x.tf").write_text(CODE, encoding="utf-8")
    _doc(scratch_repo, "learn/LRN-001-x.md", "LRN-001", EXCERPT.format(lines="2〜3"))
    # 英語版は、コードのコメントを訳してよい。元と行番号だけを、日本語版と比べる。
    english = "\n```hcl\n# Note\nb = 2\n```\n\n(Lines {lines} of [x.tf](../../x.tf). A note.)\n"
    _translate(scratch_repo, "learn/LRN-001-x.md", english.format(lines="2 to 3"))
    assert _messages(scratch_repo, translations=True) == []

    _translate(scratch_repo, "learn/LRN-001-x.md", english.format(lines="2-4"))
    assert _messages(scratch_repo, translations=True) == [
        "[error] docs/learn/LRN-001-x.en.md: コードの抜き出しの元（ファイルと行番号）を、"
        "日本語版と同じにしてください（日本語版: ../../x.tf の 2〜3 行目、"
        "英語版: ../../x.tf の 2〜4 行目）"
    ]
