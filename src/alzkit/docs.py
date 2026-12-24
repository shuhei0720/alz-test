"""文書（docs/）の検証と、自動生成ブロックの更新。

- 各文書の先頭に見出し情報（YAML）を置き、スキーマで検証する。
- 文書 ID・ファイル名・置き場所の対応と、相対リンクの切れを検証する。
- テストの `@pytest.mark.req` が、要件定義書にある要件 ID を指していることを検証する。
- `<!-- generated:名前:start -->` と `<!-- generated:名前:end -->` で囲んだ部分は、
  設定やスキーマから生成する。手で書いた内容が設定とずれるのを防ぐ。
- コードの抜き出し（コードブロックの直後に、元のファイルと行番号を書いたもの）は、
  そのファイルのその行と同じであることを確かめる。コードを変えて、抜き出しが古くなるのを防ぐ。
  申請で書き換わるファイル（設定、払い出しとチームの定義）は、行番号で指さない。
  払い出しとチームの定義は、取り消しの後には消してよいので、リンクもしない。
- 正本は日本語。英語版は同じ場所に `<名前>.en.md` で置き、訳したときの日本語の本文のハッシュ
  （`source_hash`）を見出し情報に書く。訳がない文書は問題に、訳が古い文書は注意にする（ADR-0048）。
"""

from __future__ import annotations

import ast
import datetime
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from alzkit import config, schema
from alzkit.paths import RepoPaths
from alzkit.problems import Problem

DIRECTORY_BY_PREFIX = {
    "REQ": "requirements",
    "DES": "design",
    "ADR": "adr",
    "OPS": "operations",
    "GUIDE": "guide",
    "LRN": "learn",
}
STATUS_LABEL = {
    "ja": {"draft": "作成中", "approved": "承認済み", "superseded": "廃止"},
    "en": {"draft": "Draft", "approved": "Approved", "superseded": "Superseded"},
}
TRANSLATION_SUFFIX = ".en.md"
"""英語版のファイル名の終わり。日本語版の `<名前>.md` に対して `<名前>.en.md`。"""
ROOT_JAPANESE_SUFFIX = ".ja.md"
"""リポジトリの直下は GitHub の慣習に合わせ、英語が `<名前>.md`、日本語が `<名前>.ja.md`。"""
SOURCE_HASH_LENGTH = 12

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
FENCED_CODE = re.compile(r"^(```|~~~).*?^\1\s*$", re.DOTALL | re.MULTILINE)
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
EXTERNAL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
QUIZ = re.compile(r"^```quiz\n(.*?)^```\s*$", re.DOTALL | re.MULTILINE)
"""学習資料（LRN）の確かめの問題。`? 問い`、`- 選択肢`、`+ 正しい選択肢`、`> 説明` の行で書く。"""
MEDIA = ("portal", "public", "media")
"""画面の GIF と静止画の置き場所。英語の文書からは、英語の画面のもの（`<名前>.en.gif`）を使う。"""
EXCERPT_SOURCE = re.compile(
    r"^（\[[^\]]+\]\((?P<ja>[^)\s]+)\)"
    r" の (?P<ja_first>[0-9]+)(?:〜(?P<ja_last>[0-9]+))? 行目(?:。.*)?）$"
    r"|^\([Ll]ines? (?P<en_first>[0-9]+)(?:(?: to |-|–)(?P<en_last>[0-9]+))?"
    r" of \[[^\]]+\]\((?P<en>[^)\s]+)\)(?:\. .*)?\)$"
)
"""コードの抜き出しの元（コードブロックの直後の行）。

日本語は `（[名前](パス) の 3〜11 行目）`、英語は `(Lines 3 to 11 of [名前](パス))`。
後ろに注記を足してよい。
"""
REQUEST_WRITTEN = ("config/settings.yaml", "config/landing-zones/", "config/teams/")
"""申請（ポータルが作る PR）が書き換えるファイル。

行がずれても、申請の PR は文書を一緒に直せないので、ここからの抜き出しは、行番号で指さない
（`（[名前](パス) から）` と書く。中身は、書いたときの見本として読む）。
ポータルが変えてよい範囲（.github/workflows/ci.yaml の「Limit what the portal may change」）と同じ。
申請の PR は、テストも文書も直せない。テストと文書の検査は、これらの中身によらない（ADR-0007）。
"""
REQUEST_REMOVED = ("config/landing-zones/", "config/teams/")
"""申請で増え、取り消しの後には消してよいファイル（払い出しとチームの定義）。

リンクがあると、定義を消す PR の検査が落ちる。文書からはリンクせず、パスだけを書く。
"""
REQUIREMENT_ROW = re.compile(r"^\|\s*((?:FR|NFR)-[A-Z]+-[0-9]{2,})\s*\|", re.MULTILINE)
GENERATED = re.compile(
    r"(<!-- generated:(?P<name>[a-z-]+):start -->\n)"
    r"(?P<body>.*?)"
    r"(<!-- generated:(?P=name):end -->)",
    re.DOTALL,
)


@dataclass(frozen=True)
class Document:
    path: Path
    meta: dict[str, Any]
    body: str

    @property
    def id(self) -> str:
        return str(self.meta.get("id", ""))


def split_front_matter(text: str) -> tuple[dict[str, Any] | None, str]:
    """見出し情報と本文に分ける。見出し情報がなければ `(None, text)`。"""
    match = FRONT_MATTER.match(text)
    if not match:
        return None, text
    meta = yaml.safe_load(match.group(1))
    # YAML は 2026-12-17 を日付型に変換する。スキーマは文字列で検証するので戻す。
    if isinstance(meta, dict):
        meta = {
            key: value.isoformat() if isinstance(value, datetime.date) else value
            for key, value in meta.items()
        }
    return meta, text[match.end() :]


def is_translation(path: Path) -> bool:
    return path.name.endswith(TRANSLATION_SUFFIX)


def translation_path(path: Path) -> Path:
    """日本語版の文書に対する、英語版のファイル。"""
    return path.with_name(path.name.removesuffix(".md") + TRANSLATION_SUFFIX)


def source_path(path: Path) -> Path:
    """英語版の文書に対する、日本語版（正本）のファイル。"""
    return path.with_name(path.name.removesuffix(TRANSLATION_SUFFIX) + ".md")


def language_of(paths: RepoPaths, path: Path) -> str:
    """文書の言語。docs/ の下は `.en.md` が英語、リポジトリの直下は `.ja.md` が日本語。"""
    if is_translation(path):
        return "en"
    if path.parent == paths.root:
        return "ja" if path.name.endswith(ROOT_JAPANESE_SUFFIX) else "en"
    return "ja"


def managed_documents(paths: RepoPaths) -> list[Path]:
    """見出し情報が必要な、日本語（正本）の文書。docs/README.md は一覧なので対象外。"""
    return sorted(
        path
        for path in paths.docs.rglob("*.md")
        if path != paths.docs / "README.md" and not is_translation(path)
    )


def translated_documents(paths: RepoPaths) -> list[Path]:
    """英語版の文書。docs/README.en.md は一覧なので対象外。"""
    return sorted(
        path
        for path in paths.docs.rglob(f"*{TRANSLATION_SUFFIX}")
        if path != paths.docs / "README.en.md"
    )


def _read(paths: RepoPaths, files: list[Path]) -> tuple[list[Document], list[Problem]]:
    documents: list[Document] = []
    problems: list[Problem] = []
    for path in files:
        source = paths.relative(path)
        meta, body = split_front_matter(path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            problems.append(
                Problem(source, "", "先頭に見出し情報（--- で囲んだ YAML）がありません")
            )
            continue
        problems += schema.validate(meta, "doc-frontmatter.schema.json", paths.schemas, source)
        documents.append(Document(path=path, meta=meta, body=body))
    return documents, problems


def read_documents(paths: RepoPaths) -> tuple[list[Document], list[Problem]]:
    """日本語（正本）の文書。"""
    return _read(paths, managed_documents(paths))


def read_translations(paths: RepoPaths) -> tuple[list[Document], list[Problem]]:
    """英語版の文書。"""
    return _read(paths, translated_documents(paths))


def source_hash(body: str) -> str:
    """訳の元になった本文のハッシュ。自動生成ブロックの中身は除く（生成し直しただけで古くしない）。"""
    text = GENERATED.sub(lambda match: match.group(1) + match.group(4), body)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:SOURCE_HASH_LENGTH]


def check_documents(paths: RepoPaths) -> list[Problem]:
    documents, problems = read_documents(paths)
    translations, translation_problems = read_translations(paths)
    problems += translation_problems
    problems += _check_identity(paths, documents)
    problems += _check_translations(paths, documents, translations)
    # リポジトリの直下の文書（README、CONTRIBUTING など）も、リンク切れを確かめる。
    for path in [
        *managed_documents(paths),
        *translated_documents(paths),
        paths.docs / "README.md",
        paths.docs / "README.en.md",
        *sorted(paths.root.glob("*.md")),
    ]:
        if path.is_file():
            problems += _check_links(paths, path)
            problems += _check_quizzes(paths, path)
            problems += _check_excerpts(paths, path)
    problems += _check_requirements(paths)
    problems += _check_generated(paths)
    return problems


def _check_identity(paths: RepoPaths, documents: list[Document]) -> list[Problem]:
    problems: list[Problem] = []
    seen: dict[str, Path] = {}
    ids = {document.id for document in documents}
    for document in documents:
        source = paths.relative(document.path)
        doc_id = document.id
        prefix = doc_id.split("-", 1)[0]
        if prefix not in DIRECTORY_BY_PREFIX:
            continue  # スキーマ違反として報告済み

        if doc_id in seen:
            problems.append(
                Problem(source, "", f"文書 ID {doc_id} が {paths.relative(seen[doc_id])} と重複")
            )
        seen.setdefault(doc_id, document.path)

        stem = document.path.stem
        if stem != doc_id and not stem.startswith(f"{doc_id}-"):
            problems.append(Problem(source, "", f"ファイル名を {doc_id}-<名前>.md にしてください"))

        expected_dir = paths.docs / DIRECTORY_BY_PREFIX[prefix]
        if document.path.parent != expected_dir:
            problems.append(
                Problem(source, "", f"{doc_id} は {paths.relative(expected_dir)}/ に置いてください")
            )

        try:
            datetime.date.fromisoformat(str(document.meta.get("updated", "")))
        except ValueError:
            problems.append(Problem(source, "/updated", "日付として正しくありません"))

        successor = document.meta.get("superseded_by")
        if document.meta.get("status") == "superseded" and not successor:
            problems.append(
                Problem(source, "/superseded_by", "廃止した文書には後継を書いてください")
            )
        if successor and successor not in ids:
            problems.append(Problem(source, "/superseded_by", f"文書 {successor} がありません"))
    return problems


def _check_translations(
    paths: RepoPaths, documents: list[Document], translations: list[Document]
) -> list[Problem]:
    problems: list[Problem] = []
    originals = {document.path: document for document in documents}
    translated = {source_path(translation.path) for translation in translations}
    for document in documents:
        source = paths.relative(document.path)
        if "source_hash" in document.meta:
            problems.append(Problem(source, "/source_hash", "source_hash は英語版にだけ書きます"))
        if document.path not in translated:
            name = translation_path(document.path).name
            problems.append(Problem(source, "", f"英語版 {name} がありません（ADR-0048）"))
    index = paths.docs / "README.md"
    if index.is_file() and not translation_path(index).is_file():
        problems.append(
            Problem(paths.relative(index), "", "英語版 README.en.md がありません（ADR-0048）")
        )

    for translation in translations:
        source = paths.relative(translation.path)
        original = originals.get(source_path(translation.path))
        if original is None:
            name = source_path(translation.path).name
            problems.append(Problem(source, "", f"日本語版 {name} がありません"))
            continue
        for key in ("id", "status", "superseded_by", "minutes"):
            if translation.meta.get(key) != original.meta.get(key):
                expected = original.meta.get(key, "なし")
                problems.append(
                    Problem(source, f"/{key}", f"日本語版と同じにしてください（{expected}）")
                )
        recorded = translation.meta.get("source_hash")
        if recorded is None:
            problems.append(
                Problem(
                    source,
                    "/source_hash",
                    "訳した日本語の本文のハッシュがありません。"
                    "`uv run alzkit docs translated <ファイル>` で書きます",
                )
            )
        elif recorded != source_hash(original.body):
            problems.append(
                Problem(
                    source,
                    "/source_hash",
                    "訳したあとに日本語版が変わっています。"
                    "訳を直したら `uv run alzkit docs translated <ファイル>`",
                    level="warning",
                )
            )
    return problems


def stale_translations(paths: RepoPaths) -> tuple[list[Path], list[Path]]:
    """英語版がない日本語の文書と、訳が古い英語版の文書。"""
    documents, _ = read_documents(paths)
    translations, _ = read_translations(paths)
    translated = {source_path(translation.path) for translation in translations}
    bodies = {document.path: document.body for document in documents}
    missing = [document.path for document in documents if document.path not in translated]
    stale = [
        translation.path
        for translation in translations
        if source_path(translation.path) in bodies
        and translation.meta.get("source_hash")
        != source_hash(bodies[source_path(translation.path)])
    ]
    return missing, stale


def mark_translated(paths: RepoPaths, path: Path) -> list[Problem]:
    """英語版の `source_hash` を、いまの日本語の本文のハッシュに書き直す。"""
    source = paths.relative(path)
    original = source_path(path)
    if not is_translation(path) or not path.is_file():
        return [Problem(source, "", f"英語版の文書（*{TRANSLATION_SUFFIX}）を指定してください")]
    if not original.is_file():
        return [Problem(source, "", f"日本語版 {original.name} がありません")]
    _, body = split_front_matter(original.read_text(encoding="utf-8"))
    text = path.read_text(encoding="utf-8")
    match = FRONT_MATTER.match(text)
    if not match:
        return [Problem(source, "", "先頭に見出し情報（--- で囲んだ YAML）がありません")]
    lines = [line for line in match.group(1).splitlines() if not line.startswith("source_hash:")]
    # 数字だけのハッシュを YAML が数として読まないよう、引用符で囲む。
    lines.append(f'source_hash: "{source_hash(body)}"')
    path.write_text("---\n" + "\n".join(lines) + "\n---\n" + text[match.end() :], encoding="utf-8")
    return []


def _strip_code(text: str) -> str:
    return INLINE_CODE.sub("", FENCED_CODE.sub("", text))


def _check_links(paths: RepoPaths, path: Path) -> list[Problem]:
    problems: list[Problem] = []
    source = paths.relative(path)
    english = language_of(paths, path) == "en"
    for target in LINK.findall(_strip_code(path.read_text(encoding="utf-8"))):
        if EXTERNAL.match(target) or target.startswith("#"):
            continue
        file_part = target.split("#", 1)[0]
        resolved = (path.parent / file_part).resolve()
        if not resolved.is_relative_to(paths.root.resolve()):
            problems.append(Problem(source, "", f"リポジトリの外を指すリンクです: {target}"))
        elif paths.relative(resolved).startswith(REQUEST_REMOVED):
            problems.append(
                Problem(
                    source,
                    "",
                    "申請で消えることがあるファイルへのリンクです。"
                    f"パスだけを書いてください: {target}",
                )
            )
        elif not resolved.exists():
            problems.append(Problem(source, "", f"リンク先がありません: {target}"))
        elif english and (counterpart := _english_counterpart(paths, resolved, path)):
            problems.append(
                Problem(
                    source,
                    "",
                    f"英語の文書からは英語版にリンクしてください: {target} → {counterpart}",
                )
            )
    return problems


def _english_counterpart(paths: RepoPaths, resolved: Path, linking: Path) -> str | None:
    """日本語の文書を指すリンクで、英語版があれば、その名前。

    自分の日本語版へのリンク（言語の切り替え）は、そのままでよい。
    """
    root = paths.root.resolve()
    if resolved.parent == root and resolved.name.endswith(ROOT_JAPANESE_SUFFIX):
        english = resolved.with_name(resolved.name.removesuffix(ROOT_JAPANESE_SUFFIX) + ".md")
    elif (
        resolved.suffix == ".md"
        and resolved.is_relative_to(paths.docs.resolve())
        and not is_translation(resolved)
    ):
        english = translation_path(resolved)
    elif resolved.parent == root.joinpath(*MEDIA) and ".en." not in resolved.name:
        english = resolved.with_name(f"{resolved.stem}.en{resolved.suffix}")
    else:
        return None
    if not english.is_file() or english == linking.resolve():
        return None
    return english.name


def _check_quizzes(paths: RepoPaths, path: Path) -> list[Problem]:
    """確かめの問題の書式。ポータルの学習の画面が、この形を前提に問題を出す。"""
    problems: list[Problem] = []
    source = paths.relative(path)
    for number, body in enumerate(QUIZ.findall(path.read_text(encoding="utf-8")), start=1):
        lines = [line for line in body.splitlines() if line.strip()]
        marks = [line[:2] for line in lines]
        if (
            any(mark not in ("? ", "- ", "+ ", "> ") for mark in marks)
            or marks[:1] != ["? "]
            or marks.count("? ") != 1
            or marks.count("+ ") != 1
            or not 2 <= marks.count("- ") + marks.count("+ ") <= 5
            or "> " not in marks
        ):
            problems.append(
                Problem(
                    source,
                    "",
                    f"{number} 問目の書式が違います。`? 問い` の 1 行、`- 選択肢` と"
                    " `+ 正しい選択肢`（正しいものは 1 つ、全部で 2〜5 個）、`> 説明` の行で書く",
                )
            )
    return problems


@dataclass(frozen=True)
class Excerpt:
    """コードの抜き出し。line は、元を書いた行（1 から数える）。"""

    line: int
    target: str
    first: int
    last: int
    code: list[str]


def excerpts(path: Path) -> list[Excerpt]:
    """文書にあるコードの抜き出し（コードブロックの直後に、元を書いたもの）。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    found: list[Excerpt] = []
    for number, line in enumerate(lines):
        match = EXCERPT_SOURCE.match(line)
        code = _code_block_before(lines, number)
        if match is None or code is None:
            continue
        first = int(match["ja_first"] or match["en_first"])
        last = int(match["ja_last"] or match["en_last"] or first)
        found.append(Excerpt(number + 1, match["ja"] or match["en"], first, last, code))
    return found


def _check_excerpts(paths: RepoPaths, path: Path) -> list[Problem]:
    """コードの抜き出しが、書いた元のファイルの、その行と同じか。

    元の行と違えば、同じ内容がいまある行を添える（行がずれただけなら、行番号を直せばよい）。
    英語版は、コードのコメントを訳すので、中身は比べない。元と行番号が日本語版と同じかを見る
    （日本語版が正本。ADR-0048）。
    """
    source = paths.relative(path)
    if is_translation(path):
        original = source_path(path)
        if not original.is_file():
            return []
        expected = [(item.target, item.first, item.last) for item in excerpts(original)]
        actual = [(item.target, item.first, item.last) for item in excerpts(path)]
        if actual == expected:
            return []
        return [
            Problem(
                source,
                "",
                "コードの抜き出しの元（ファイルと行番号）を、日本語版と同じにしてください"
                f"（日本語版: {_describe(expected)}、英語版: {_describe(actual)}）",
            )
        ]
    problems: list[Problem] = []
    for item in excerpts(path):
        resolved = (path.parent / item.target).resolve()
        if not resolved.is_file():
            continue  # リンク切れは _check_links が出す
        if resolved.is_relative_to(paths.root) and paths.relative(resolved).startswith(
            REQUEST_WRITTEN
        ):
            problems.append(
                Problem(
                    source,
                    "",
                    f"{item.line} 行目のコードの抜き出しは、申請で書き換わるファイル"
                    f"（{item.target}）を行番号で指しています。"
                    "行番号を書かずに「から」と書いてください",
                )
            )
            continue
        code = resolved.read_text(encoding="utf-8").splitlines()
        if code[item.first - 1 : item.last] == item.code:
            continue
        size = len(item.code)
        found = next(
            (
                start + 1
                for start in range(len(code) - size + 1)
                if code[start : start + size] == item.code
            ),
            None,
        )
        where = (
            f"いまは {found}〜{found + size - 1} 行目にある" if found else "同じ内容が見つからない"
        )
        problems.append(
            Problem(
                source,
                "",
                f"{item.line} 行目のコードの抜き出しが、{item.target} の"
                f" {item.first}〜{item.last} 行目と違います（{where}）",
            )
        )
    return problems


def _describe(items: list[tuple[str, int, int]]) -> str:
    return "、".join(f"{target} の {first}〜{last} 行目" for target, first, last in items) or "なし"


def _code_block_before(lines: list[str], number: int) -> list[str] | None:
    """`number` 行目の直前（空行は飛ばす）で閉じるコードブロックの中身。なければ None。"""
    end = number - 1
    while end >= 0 and not lines[end].strip():
        end -= 1
    if end < 0 or not lines[end].startswith("```"):
        return None
    start = end - 1
    while start >= 0 and not lines[start].startswith("```"):
        start -= 1
    if start < 0:
        return None
    return lines[start + 1 : end]


# --- 要件とテストの対応 -----------------------------------------------------


def requirement_ids(paths: RepoPaths) -> tuple[dict[str, str], list[Problem]]:
    """要件 ID と、それを定義している文書。同じ ID の重複は問題として返す。"""
    defined: dict[str, str] = {}
    problems: list[Problem] = []
    for path in sorted((paths.docs / DIRECTORY_BY_PREFIX["REQ"]).glob("*.md")):
        if is_translation(path):
            continue  # 英語版は、同じ要件 ID を訳しただけ
        source = paths.relative(path)
        # 対応表（自動生成ブロック）にも要件 ID の行があるので、定義としては数えない。
        text = GENERATED.sub("", path.read_text(encoding="utf-8"))
        for requirement in REQUIREMENT_ROW.findall(text):
            if requirement in defined:
                problems.append(Problem(source, "", f"要件 ID {requirement} が重複しています"))
            defined.setdefault(requirement, source)
    return defined, problems


def _requirement_marker(node: ast.AST) -> ast.Call | None:
    """`pytest.mark.req(...)` の呼び出しならそれを返す。"""
    if not isinstance(node, ast.Call):
        return None
    function = node.func
    if (
        isinstance(function, ast.Attribute)
        and function.attr == "req"
        and isinstance(function.value, ast.Attribute)
        and function.value.attr == "mark"
    ):
        return node
    return None


def requirement_references(paths: RepoPaths) -> tuple[dict[str, list[str]], list[Problem]]:
    """テストの `@pytest.mark.req` から、要件 ID ごとのテストの一覧を作る。"""
    references: dict[str, list[str]] = {}
    problems: list[Problem] = []
    for path in sorted(paths.tests.rglob("*.py")):
        source = paths.relative(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=source)

        # デコレーターとして付いているものはテスト名で、それ以外はファイル名で記録する。
        labels: dict[int, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                for decorator in node.decorator_list:
                    labels[id(decorator)] = f"{source}::{node.name}"

        for node in ast.walk(tree):
            marker = _requirement_marker(node)
            if marker is None:
                continue
            for argument in marker.args:
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    references.setdefault(argument.value, []).append(labels.get(id(node), source))
                else:
                    problems.append(
                        Problem(
                            source,
                            f"{marker.lineno} 行目",
                            "pytest.mark.req には要件 ID を文字列で直接書いてください",
                        )
                    )
    return references, problems


def _check_requirements(paths: RepoPaths) -> list[Problem]:
    defined, problems = requirement_ids(paths)
    references, reference_problems = requirement_references(paths)
    problems += reference_problems
    for requirement in sorted(set(references) - set(defined)):
        for test in references[requirement]:
            problems.append(
                Problem(test.split("::", 1)[0], "", f"要件 {requirement} は要件定義書にありません")
            )
    return problems


# --- 自動生成ブロック -------------------------------------------------------


WORDS = {
    "ja": {
        True: "有効",
        False: "無効",
        "none": "なし",
        "unavailable": "いまは有効にできない。{}。",
        "separator": "、",
        "index": ["ID", "題名", "状態", "更新日"],
        "toggles": ["項目", "キー", "説明", "費用がかかるもの"],
        "traceability": ["要件", "テスト"],
        "covered": "テストが対応している要件",
    },
    "en": {
        True: "on",
        False: "off",
        "none": "none",
        "unavailable": " It cannot be enabled for now. {}.",
        "separator": ", ",
        "index": ["ID", "Title", "Status", "Updated"],
        "toggles": ["Item", "Key", "Description", "What costs money"],
        "traceability": ["Requirement", "Tests"],
        "covered": "Requirements covered by tests",
    },
}


def _cell(value: Any, language: str) -> str:
    words = WORDS[language]
    if isinstance(value, bool):
        return str(words[value])
    if isinstance(value, list):
        return str(words["separator"]).join(_cell(item, language) for item in value) or str(
            words["none"]
        )
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], rows: list[list[Any]], language: str) -> str:
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join(":--" for _ in header) + "|",
        *("| " + " | ".join(_cell(value, language) for value in row) + " |" for row in rows),
    ]
    return "\n".join(lines) + "\n"


def render_index(paths: RepoPaths, target: Path) -> str:
    """文書一覧。`target`（一覧を載せるファイル）の言語の文書を、そこからの相対リンクで並べる。"""
    language = language_of(paths, target)
    documents, _ = read_translations(paths) if language == "en" else read_documents(paths)
    rows = []
    for document in sorted(documents, key=lambda d: (d.id.split("-")[0], d.id)):
        link = Path(
            *document.path.resolve().relative_to(target.parent.resolve(), walk_up=True).parts
        ).as_posix()
        rows.append(
            [
                document.id,
                f"[{document.meta.get('title', '')}]({link})",
                STATUS_LABEL[language].get(document.meta.get("status", ""), ""),
                document.meta.get("updated", ""),
            ]
        )
    return _table(list(WORDS[language]["index"]), rows, language)


def render_toggles(paths: RepoPaths, target: Path) -> str:
    """切り替え項目の一覧。スキーマとプロファイルから作る。英語はスキーマの `x-en` から。"""
    language = language_of(paths, target)
    items = config.read_toggle_definitions(paths.schemas)
    profiles = {
        path.stem: config.read_yaml(path)["toggles"]
        for path in sorted((paths.config / "profiles").glob("*.yaml"))
    }
    rows = []
    for key, item in items.items():
        text = {**item, **item.get("x-en", {})} if language == "en" else item
        note = WORDS[language]["unavailable"].format(text.get("x-unavailable"))
        rows.append(
            [
                text["title"],
                f"`{key}`",
                *(profile[key] for profile in profiles.values()),
                text["description"] + (note if "x-unavailable" in text else ""),
                text.get("x-cost", WORDS[language]["none"]),
            ]
        )
    title, key_header, description, cost = WORDS[language]["toggles"]
    return _table([title, key_header, *profiles, description, cost], rows, language)


def render_traceability(paths: RepoPaths, target: Path) -> str:
    """要件とテストの対応表。テストのある要件だけを並べ、全体に対する数を添える。"""
    language = language_of(paths, target)
    defined, _ = requirement_ids(paths)
    references, _ = requirement_references(paths)
    covered = sorted(requirement for requirement in references if requirement in defined)
    rows = [
        [requirement, ", ".join(f"`{test}`" for test in sorted(set(references[requirement])))]
        for requirement in covered
    ]
    summary = f"{WORDS[language]['covered']}: {len(covered)} / {len(defined)}\n\n"
    return summary + _table(list(WORDS[language]["traceability"]), rows, language)


GENERATORS: dict[str, Callable[[RepoPaths, Path], str]] = {
    "index": render_index,
    "toggles": render_toggles,
    "traceability": render_traceability,
}


def _files_with_generated_blocks(paths: RepoPaths) -> list[Path]:
    candidates = [*sorted(paths.root.glob("*.md")), *sorted(paths.docs.rglob("*.md"))]
    return [path for path in candidates if path.is_file()]


def regenerate(paths: RepoPaths, path: Path) -> tuple[str, list[Problem]]:
    """`path` の自動生成ブロックを作り直した全文を返す。"""
    problems: list[Problem] = []
    source = paths.relative(path)

    def replace(match: re.Match[str]) -> str:
        name = match.group("name")
        if name not in GENERATORS:
            problems.append(Problem(source, "", f"自動生成ブロック '{name}' は定義されていません"))
            return match.group(0)
        return match.group(1) + GENERATORS[name](paths, path) + match.group(4)

    return GENERATED.sub(replace, path.read_text(encoding="utf-8")), problems


def _check_generated(paths: RepoPaths) -> list[Problem]:
    problems: list[Problem] = []
    for path in _files_with_generated_blocks(paths):
        expected, block_problems = regenerate(paths, path)
        problems += block_problems
        if expected != path.read_text(encoding="utf-8"):
            problems.append(
                Problem(
                    paths.relative(path),
                    "",
                    "自動生成ブロックが古くなっています。`uv run alzkit docs generate` で更新",
                )
            )
    return problems


def write_generated(paths: RepoPaths) -> tuple[list[Path], list[Problem]]:
    """自動生成ブロックを書き直す。変更したファイルを返す。"""
    changed: list[Path] = []
    problems: list[Problem] = []
    for path in _files_with_generated_blocks(paths):
        expected, block_problems = regenerate(paths, path)
        problems += block_problems
        if expected != path.read_text(encoding="utf-8"):
            path.write_text(expected, encoding="utf-8")
            changed.append(path)
    return changed, problems
