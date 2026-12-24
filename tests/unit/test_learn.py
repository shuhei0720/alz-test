"""学習資料（docs/learn/）が使う、画面の録画がそろっていること（FR-PRT-36）。

録画は tests/e2e/record.py が撮り、portal/public/media/ に置く。ポータルは、録画をサイトの直下
（/media/）から出し、動きを減らす設定の人には、GIF の隣の PNG（最後の絵）を出す。
章の中のリンク（文書、コード、録画）があることは、`alzkit docs check` が確かめる。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MEDIA = REPO / "portal" / "public" / "media"
COURSE = REPO / "docs" / "learn"
RECORDING = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+\.gif)>?")
MAX_BYTES = 1_500_000
"""GIF 1 つの大きさの上限。章を開く人の通信量を抑える。"""

pytestmark = pytest.mark.req("FR-PRT-36")


def _recordings() -> list[tuple[str, str, Path]]:
    """章の中の録画。章の名前、説明（alt）、ファイルの場所。"""
    return [
        (chapter.name, alt, (chapter.parent / target).resolve())
        for chapter in sorted(COURSE.glob("*.md"))
        for alt, target in RECORDING.findall(chapter.read_text(encoding="utf-8"))
    ]


def test_every_recording_has_a_still_picture_and_is_small() -> None:
    for gif in sorted(MEDIA.glob("*.gif")):
        assert gif.with_suffix(".png").is_file(), gif.name
        assert gif.stat().st_size < MAX_BYTES, gif.name


def test_every_recording_is_taken_in_both_languages() -> None:
    """日本語の画面の録画は `<名前>.gif`、英語の画面の録画は `<名前>.en.gif`。両方を撮る。"""
    names = {gif.name.removesuffix(".gif") for gif in MEDIA.glob("*.gif")}
    japanese = {name for name in names if not name.endswith(".en")}

    assert japanese
    assert names == japanese | {f"{name}.en" for name in japanese}


def test_chapters_take_recordings_from_the_portal_and_say_what_they_show() -> None:
    """ポータルが出せるのは portal/public/ の下だけ。説明は、録画の下に出し、読み上げにも使う。"""
    for chapter, alt, gif in _recordings():
        assert gif.parent == MEDIA.resolve(), (chapter, gif)
        assert alt.strip(), (chapter, gif.name)


def test_chapters_show_recordings_in_their_own_language() -> None:
    """英語の章（`.en.md`）は英語の画面の録画を、日本語の章は日本語の画面の録画を見せる。"""
    found = _recordings()

    assert found
    for chapter, _, gif in found:
        assert chapter.endswith(".en.md") == gif.name.endswith(".en.gif"), (chapter, gif.name)
