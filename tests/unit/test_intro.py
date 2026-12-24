"""紹介ページ（portal/site/Intro.tsx）が使う録画と文書が、そろっていること（FR-PRT-35）。

紹介ページは、GitHub Pages に置く。録画は tests/e2e/record.py が撮り、portal/public/media/ に置く。
日本語の画面の録画は `<名前>.gif`、英語の画面の録画は `<名前>.en.gif`。動きを減らす設定の人には、
隣の PNG（最後の絵）を出す。画面を変えたら、撮り直す。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MEDIA = REPO / "portal" / "public" / "media"
PAGE = (REPO / "portal" / "site" / "Intro.tsx").read_text(encoding="utf-8")
MAX_BYTES = 1_500_000
"""GIF 1 つの大きさの上限。ページを開く人の通信量を抑える。"""

pytestmark = pytest.mark.req("FR-PRT-35")


def _block(start: str) -> str:
    """ページの中の、定数の中身（`const <名前> = {` から `} as const;` まで）。"""
    begin = PAGE.index(f"const {start} = {{")
    return PAGE[begin : PAGE.index("} as const;", begin)]


def _recordings() -> dict[str, tuple[int, int]]:
    """ページが使う録画の名前と、ページに書いた大きさ（幅、高さ）。"""
    found = re.findall(
        r'^\s*"?([\w-]+)"?: \{ width: (\d+), height: (\d+) \},$',
        _block("RECORDINGS"),
        re.MULTILINE,
    )
    return {name: (int(width), int(height)) for name, width, height in found}


def _size(picture: Path) -> tuple[int, int]:
    """GIF と PNG の、絵の大きさ。ファイルの頭に書いてある。"""
    head = picture.read_bytes()[:24]
    if picture.suffix == ".gif":
        return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


LANGUAGES = ("", ".en")
"""録画の、言語ごとのファイル名の終わり。日本語と英語の両方を、必ず撮る。"""


def test_page_shows_ten_recordings() -> None:
    assert len(_recordings()) == 10


def test_every_recording_has_a_still_picture_of_the_size_the_page_says() -> None:
    """ページに書いた大きさは、読み込む前に場所を空けておくのに使う。違うと、画面がずれる。"""
    for name, size in _recordings().items():
        for language in LANGUAGES:
            gif = MEDIA / f"{name}{language}.gif"
            png = gif.with_suffix(".png")

            assert gif.is_file(), gif.name
            assert png.is_file(), png.name
            assert gif.stat().st_size < MAX_BYTES, gif.name
            assert _size(gif) == size, gif.name
            assert _size(png) == size, png.name


def test_every_recording_says_what_it_shows_in_both_languages() -> None:
    """説明（alt）は読み上げに使う。日本語と英語の、両方の辞書にある。"""
    for name in _recordings():
        texts = re.findall(rf'"?{re.escape(name)}"?: \{{\n\s*step:.*?\n\s*}},', PAGE, re.DOTALL)

        assert len(texts) == 2, name
        for text in texts:
            alt = re.search(r'alt:\s*"([^"]+)"', text)
            assert alt and len(alt.group(1)) >= 20, (name, text)


def test_linked_documents_exist_in_both_languages() -> None:
    """文書へのリンクは、GitHub の上のファイル。日本語の画面は日本語の、英語の画面は英語の文書。"""
    docs = _block("DOCS")
    pairs = re.findall(r'ja: "([^"]+)", en: "([^"]+)"', docs)
    translated = re.findall(r'translated\("([^"]+)"\)', docs)

    assert pairs and translated
    for ja, en in [*pairs, *((f"{path}.md", f"{path}.en.md") for path in translated)]:
        assert (REPO / ja).is_file(), ja
        assert (REPO / en).is_file(), en


def test_links_go_only_to_the_repository() -> None:
    """外へのリンクは、このリポジトリ（template.ts）だけ。ページは、ほかのサイトを読まない。"""
    assert set(re.findall(r"https?://[^\s\"'`]+", PAGE)) == {"https://github.com/${TEMPLATE}"}


def test_no_personal_information_is_written() -> None:
    """撮るのは見本の人と会社だけ。ページの文にも、メールアドレスやテナントの名前を書かない。"""
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", PAGE)
    assert "onmicrosoft.com" not in PAGE
