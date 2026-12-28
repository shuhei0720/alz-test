"""紹介ページ（portal/site/）と学習資料（/learn）が見せる、画面の録画を撮る。

見本のデータでポータルを起動し、利用者と同じように画面を操作して撮る。写るのは見本の人と会社だけ。
場面ごとに、日本語の画面と英語の画面を撮って、portal/public/media/ に置く。

    <名前>.gif、<名前>.png          日本語の画面の録画と、その代表の絵（最後の絵）
    <名前>.en.gif、<名前>.en.png    英語の画面の録画と、その代表の絵

代表の絵は、動きを減らす設定の人に出す。録画と同じ大きさ。

    (cd portal && npm ci && npm run build)                              画面をビルドする
    uv run --group e2e python tests/e2e/record.py                       すべての場面を両方の言語で
    uv run --group e2e python tests/e2e/record.py deploy teams          場面を選んで撮る
    uv run --group e2e python tests/e2e/record.py learn --language en   学習資料の場面を英語で撮る

場面 setup だけは、紹介ページから始める初期設定を撮る。GitHub と Azure は、偽のもの
（tests/setup_world.py）。

場面の名前の代わりに、intro（紹介ページの場面）か learn（学習資料の場面）とも書ける。
ブラウザーは Playwright のもの。ほかのブラウザーを使うときは、ALZPORTAL_BROWSER にその場所を書く。

撮るときだけ、見本の表示の帯（役と基盤の状態を選ぶもの）を隠し、画面にマウスの矢印と、押したところの輪
（スマホでは指の跡）を重ねる。重ねた絵は、Playwright が送る本物のマウスとタッチの操作に付いて動く。
押す前には、矢印を押すものまで動かして、少し止める。画面を変えたら撮り直す。
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image, ImageChops
from playwright.sync_api import Browser, Locator, Page, expect, sync_playwright

from alzkit.paths import RepoPaths

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tests.setup_world import SUBSCRIPTIONS, World, published  # noqa: E402

MEDIA = REPO / "portal" / "public" / "media"
DESKTOP = {"width": 1100, "height": 700}
PHONE = {"width": 390, "height": 760}
COLORS = 128
"""GIF の色の数。画面は色が少ないので、これで足りる（ファイルを小さくする）。"""
FEWER_COLORS = (96, 64)
"""上限を超えたときに、順に試す色の数。"""
MAX_BYTES = 1_500_000
"""GIF 1 つの大きさの上限（tests/unit/test_intro.py、test_learn.py と同じ）。"""
LANGUAGES = {"ja": ("", "ja-JP"), "en": (".en", "en-US")}
"""言語ごとの、ファイル名の終わりと、ブラウザーのロケール（Accept-Language）。"""
REQUEST_MARK = {"x-alzportal-request": "1"}
MOVE_FRAME = 50
"""矢印を動かす間の、絵 1 枚の時間（ミリ秒）。"""

# 画面に重ねる絵。最前面（top layer）に置くので、開いたダイアログ（showModal）よりも上に出る。
# 押すことも、並びも変えない（pointer-events: none、position: fixed）。読み上げにも出さない。
OVERLAY = """
(() => {
  const MODE = "__MODE__";
  const KEY = "alzportal.recording.pointer";
  const ARROW =
    '<svg xmlns="http://www.w3.org/2000/svg" width="34" height="39" viewBox="0 0 26 30">' +
    '<path d="M3 2v22l5.6-5.3 4 8.9 4-1.8-4-8.8H20z" fill="#1d2127" stroke="#fff"' +
    ' stroke-width="2" stroke-linejoin="round"/></svg>';
  const STYLE = `
    .demobar { display: none !important; }
    #recording-layer { position: fixed; inset: 0; width: 100vw; height: 100vh; max-width: none;
      max-height: none; margin: 0; padding: 0; border: 0; background: transparent; overflow: hidden;
      pointer-events: none; z-index: 2147483647; }
    #recording-layer .cursor { position: absolute; left: 0; top: 0; display: none; }
    #recording-layer .ring { position: absolute; width: 46px; height: 46px; margin: -23px 0 0 -23px;
      box-sizing: border-box; border: 4px solid #d0362b; border-radius: 50%;
      background: rgb(208 54 43 / 0.2); animation: recording-ring 900ms ease-out forwards; }
    #recording-layer .finger { position: absolute; width: 48px; height: 48px;
      margin: -24px 0 0 -24px; box-sizing: border-box; border: 2px solid #fff; border-radius: 50%;
      background: rgb(29 33 39 / 0.4); animation: recording-finger 900ms ease-out forwards; }
    @keyframes recording-ring {
      0% { transform: scale(0.7); opacity: 1; } 40% { transform: scale(1); opacity: 1; }
      to { transform: scale(1.5); opacity: 0; } }
    @keyframes recording-finger {
      0%, 50% { transform: scale(1); opacity: 1; } to { transform: scale(1.2); opacity: 0; } }`;
  let layer = null;
  let cursor = null;

  // 開いたダイアログより上に出す。最前面の中では、あとから出したものが上になる。
  const raise = () => {
    if (!layer?.isConnected || !layer.showPopover) return;
    if (layer.matches(":popover-open")) layer.hidePopover();
    layer.showPopover();
  };
  const place = (x, y) => {
    if (!cursor) return;
    // 矢印の先（絵の 4, 3）を、マウスの場所に合わせる。
    cursor.style.transform = `translate(${x - 4}px, ${y - 3}px)`;
    cursor.style.display = "block";
  };
  const mark = (kind, x, y) => {
    if (!layer) return;
    const shape = document.createElement("div");
    shape.className = kind;
    shape.style.left = `${x}px`;
    shape.style.top = `${y}px`;
    shape.addEventListener("animationend", () => shape.remove());
    layer.append(shape);
  };
  const start = () => {
    const style = document.createElement("style");
    style.textContent = STYLE;
    document.head.append(style);
    layer = document.createElement("div");
    layer.id = "recording-layer";
    layer.popover = "manual";
    layer.setAttribute("aria-hidden", "true");
    if (MODE === "mouse") {
      layer.innerHTML = `<div class="cursor">${ARROW}</div>`;
      cursor = layer.firstElementChild;
      // 読み込み直しても、マウスは同じ場所にある。
      const saved = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
      if (saved) place(saved.x, saved.y);
    }
    document.body.append(layer);
    raise();
    new MutationObserver(raise).observe(document.body, {
      subtree: true, attributes: true, attributeFilter: ["open"],
    });
  };
  const options = { capture: true, passive: true };
  if (MODE === "mouse") {
    addEventListener("mousemove", (event) => {
      place(event.clientX, event.clientY);
      sessionStorage.setItem(KEY, JSON.stringify({ x: event.clientX, y: event.clientY }));
    }, options);
    addEventListener("mousedown", (event) => mark("ring", event.clientX, event.clientY), options);
  } else {
    addEventListener("touchstart", (event) => {
      for (const touch of event.changedTouches) mark("finger", touch.clientX, touch.clientY);
    }, options);
  }
  addEventListener("DOMContentLoaded", start);
})();
"""
# 画面の言語。ポータルは、ブラウザーに覚えた言語を先に使う（portal/src/i18n.tsx）。
LANGUAGE_SETUP = """
try { localStorage.setItem("alzportal.language", __LANGUAGE__); } catch {}
"""

_language = "ja"


def say(ja: str, en: str) -> str:
    """いま撮っている言語の文言。画面の文言で探すときと、入力する文に使う。"""
    return en if _language == "en" else ja


def consulted() -> str:
    return say(
        "社内向けの問い合わせ窓口を作りたい。社員 300 人が使う。",
        "We want an internal help desk. About 300 employees will use it.",
    )


class Film:
    """録画の 1 本。画面を撮った絵と、それを出しておく時間を並べる。"""

    def __init__(self, page: Page, url: str, touch: bool) -> None:
        self.page = page
        self.url = url
        self.touch = touch
        self.frames: list[tuple[Image.Image, int]] = []
        size = page.viewport_size or DESKTOP
        # 矢印は、画面の右寄りの、何もないところから動き出す。
        self.x, self.y = size["width"] * 0.62, size["height"] * 0.55

    def open(self, path: str) -> None:
        # 読み込み中の表示を撮らないように、通信が落ち着くまで待つ。
        self.page.goto(path, wait_until="networkidle")
        if not self.touch:
            self.page.mouse.move(self.x, self.y)

    def frame(self, ms: int) -> None:
        """いまの画面を撮る。待たない（動いている途中を撮る）。"""
        shot = Image.open(io.BytesIO(self.page.screenshot()))
        self.frames.append((shot.convert("RGB"), ms))

    def snap(self, ms: int = 1200) -> None:
        """画面が落ち着くのを少し待ってから撮り、ms の間、出しておく。"""
        self.page.wait_for_timeout(250)
        self.frame(ms)

    def settle(self) -> None:
        """最後の絵を、押した印が消えてから撮り直す。PNG に、消えかけの輪を残さない。"""
        self.page.wait_for_timeout(1000)
        shot = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
        self.frames[-1] = (shot, self.frames[-1][1])

    def point(self, target: Locator) -> tuple[float, float]:
        """押すものの真ん中。画面の外なら、見えるところまで動かす（動いたら、撮る）。"""
        before = self.page.evaluate("scrollY")
        target.scroll_into_view_if_needed()
        if self.page.evaluate("scrollY") != before:
            self.snap(400)
        # 押せるようになるまで待つ（押さない）。
        target.click(trial=True)
        # 折り返したリンクは、囲む四角の真ん中が文字の外になる。最初の行の真ん中を押す。
        x, y = target.evaluate(
            """element => {
              const rect = [...element.getClientRects()].find((r) => r.width > 1 && r.height > 1)
                ?? element.getBoundingClientRect();
              return [rect.x + rect.width / 2, rect.y + rect.height / 2];
            }"""
        )
        return x, y

    def move(self, x: float, y: float) -> None:
        """矢印を、なめらかに動かす。動きの初めと終わりは、ゆっくり。"""
        steps = max(6, min(14, round(math.dist((self.x, self.y), (x, y)) / 50)))
        start = (self.x, self.y)
        for step in range(1, steps + 1):
            done = step / steps
            eased = done * done * (3 - 2 * done)
            self.page.mouse.move(
                start[0] + (x - start[0]) * eased, start[1] + (y - start[1]) * eased
            )
            self.frame(MOVE_FRAME)
        self.x, self.y = x, y

    def click(self, target: Locator, pause: int = 300, leaves: bool = False) -> None:
        """押すものまで矢印を動かし、少し止めてから押す。スマホでは、指で触れる。

        leaves は、押すと別のページへ移るもの。移っている途中は撮れないので、着くまで待つ。"""
        x, y = self.point(target)
        if self.touch:
            self.frame(pause)
            self.page.touchscreen.tap(x, y)
            self.frame(150)
            return
        self.move(x, y)
        self.frame(pause)
        self.page.mouse.down()
        self.frame(100)
        if leaves:
            with self.page.expect_navigation():
                self.page.mouse.up()
        else:
            self.page.mouse.up()
        self.frame(100)

    def type(self, target: Locator, text: str) -> None:
        """入れるところを押してから、打っているように少しずつ入れる。"""
        self.click(target)
        size = max(1, math.ceil(len(text) / 7))
        for start in range(0, len(text), size):
            target.press_sequentially(text[start : start + size], delay=15)
            self.frame(110)

    def choose(self, select: Locator, value: str) -> None:
        """一覧から選ぶ。押して選択肢を開き、キーボードで選ぶ（開いた選択肢は、マウスで押せない）。"""
        self.click(select)
        self.snap(400)
        values: list[str] = select.evaluate("select => [...select.options].map((o) => o.value)")
        now: int = select.evaluate("select => select.selectedIndex")
        wanted = values.index(value)
        for _ in range(abs(wanted - now)):
            self.page.keyboard.press("ArrowDown" if wanted > now else "ArrowUp")
            self.frame(250)
        self.page.keyboard.press("Enter")
        if select.input_value() != value:
            select.select_option(value)

    def scroll(self, pixels: int, ms: int = 1200) -> None:
        """画面をずらす。矢印は動かさない（ホイールを回したように）。ms が 0 なら撮らない。"""
        self.page.evaluate(
            "pixels => window.scrollBy({ top: pixels, behavior: 'instant' })", pixels
        )
        if ms:
            self.snap(ms)

    def watch(self, done: Locator, ms: int = 600, limit: float = 60) -> None:
        """変わっていく画面を、done が出るまで撮る。変わったときの絵だけを残し、ms ずつ出す。"""
        end = time.monotonic() + limit
        while not done.is_visible():
            if time.monotonic() > end:
                raise TimeoutError(f"{limit} 秒たっても、終わりませんでした: {done}")
            self.page.wait_for_timeout(500)
            shot = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
            if ImageChops.difference(self.frames[-1][0], shot).getbbox():
                self.frames.append((shot, ms))

    def save(self, name: str, language: str) -> None:
        """GIF と、代表の絵（最後の絵）の PNG を書く。大きすぎるときは、色を減らす。"""
        suffix = LANGUAGES[language][0]
        gif = MEDIA / f"{name}{suffix}.gif"
        for colors in (COLORS, *FEWER_COLORS):
            pictures = self._pictures(colors)
            pictures[0].save(
                gif,
                save_all=True,
                append_images=pictures[1:],
                duration=[ms for _, ms in self.frames],
                loop=0,
                optimize=True,
            )
            if gif.stat().st_size < MAX_BYTES:
                break
        pictures[-1].save(MEDIA / f"{name}{suffix}.png", optimize=True)
        seconds = sum(ms for _, ms in self.frames) / 1000
        size = gif.stat().st_size // 1024
        print(f"{gif.relative_to(REPO)}: {seconds:.1f} 秒、{colors} 色、{size} KB", flush=True)

    def _pictures(self, colors: int) -> list[Image.Image]:
        """すべての絵を、同じ色の組で描き直す。絵ごとに色を選ぶと、同じ画面でも色がずれて、
        変わったところだけを書く GIF の工夫が効かなくなる。"""
        frames = [frame for frame, _ in self.frames]
        keys = [frames[0]]
        for frame in frames[1:]:
            box = ImageChops.difference(keys[-1], frame).getbbox()
            if box and (box[2] - box[0]) * (box[3] - box[1]) > frame.width * frame.height / 8:
                keys.append(frame)
        keys = keys[:: max(1, math.ceil(len(keys) / 16))]
        sheet = Image.new("RGB", (frames[0].width, frames[0].height * len(keys)))
        for index, key in enumerate(keys):
            sheet.paste(key, (0, frames[0].height * index))
        palette = sheet.quantize(colors, dither=Image.Dither.NONE)
        return [frame.quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames]


@contextmanager
def portal() -> Iterator[str]:
    """見本のデータでポータルを起動し、応えるようになったら、その URL を渡す。"""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    log = Path(tempfile.mkstemp(suffix=".log")[1])
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "alzportal", "--demo"],
            cwd=REPO,
            # 見本のパイプラインは、ジョブ 1 つを 0.6 秒で進める（デプロイの段階が進むのが見える）。
            env={**os.environ, "PORT": str(port), "ALZPORTAL_DEMO_PACE": "0.6"},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(300):
                try:
                    if httpx.get(f"{url}/healthz", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)
            else:
                raise SystemExit(f"ポータルが起動しませんでした: {log.read_text()}")
            yield url
        finally:
            process.terminate()
            process.wait(timeout=10)


def open_page(browser: Browser, url: str, persona: str, phone: bool, language: str) -> Page:
    context = browser.new_context(
        viewport=PHONE if phone else DESKTOP,
        base_url=url,
        is_mobile=phone,
        has_touch=phone,
        locale=LANGUAGES[language][1],
        # 初期設定の画面は、外からのスタイルを受け付けない。重ねる絵のために、撮るときだけ外す。
        bypass_csp=True,
    )
    context.add_init_script(LANGUAGE_SETUP.replace("__LANGUAGE__", json.dumps(language)))
    context.add_init_script(OVERLAY.replace("__MODE__", "touch" if phone else "mouse"))
    page = context.new_page()
    if not persona:
        return page
    as_person(page, url, persona)
    # 見本のデータを、はじめの状態に戻す（前に撮った場面の申請やメンバーを残さない）。
    page.request.post("/api/demo/state", data={"state": "deployed"}, headers=REQUEST_MARK)
    return page


def as_person(page: Page, url: str, persona: str) -> None:
    page.context.add_cookies([{"name": "demo_user", "value": persona, "url": url}])


def menu(page: Page) -> Locator:
    return page.get_by_role("navigation", name=say("メニュー", "Menu"))


# --- 紹介ページの場面 -----------------------------------------------------------


def consult(film: Film) -> None:
    """構成の相談: 作りたいものを書くと、エージェントが推奨の構成を出し、申請の下書きになる。"""
    page = film.page
    film.open("/")
    film.snap(900)
    film.click(menu(page).get_by_role("link", name=say("相談", "Advice"), exact=True))
    film.snap(600)
    film.type(page.get_by_label(say("相談したいこと", "What you want advice on")), consulted())
    film.click(page.get_by_role("button", name=say("相談する", "Ask"), exact=True))
    proposal = page.get_by_role(
        "region", name=re.compile(say("推奨の構成", "Recommended configuration"))
    )
    expect(proposal).to_be_visible(timeout=15_000)
    film.snap(900)
    proposal.scroll_into_view_if_needed()
    film.snap(1600)
    film.scroll(420, 1500)
    request = say(
        "この構成で払い出しを申請する", "Request subscription vending with this configuration"
    )
    film.click(proposal.get_by_role("link", name=request))
    expect(page.get_by_label(say("表示名", "Display name"))).to_have_value(re.compile(".+"))
    film.snap(1800)


def request(film: Film) -> None:
    """申請と承認: 利用者が申請を出し、基盤管理者が承認すると、パイプラインが Azure に適用する。"""
    page = film.page
    film.open("/requests/new?landing_zone=sales-portal")
    film.snap(900)
    vnet = say("VNet の払い出しと拡張", "VNet vending and expansion")
    film.click(page.get_by_role("link", name=vnet))
    film.snap(700)
    subnets = page.get_by_role("group", name=say("サブネット", "Subnets")).get_by_role("listitem")
    film.click(page.get_by_role("button", name=say("サブネットを足す", "Add to Subnets")))
    film.type(subnets.nth(2).get_by_label(say("名前", "Name")), "snet-batch")
    film.type(subnets.nth(2).get_by_label(say("大きさ", "Size")), "27")
    film.type(
        page.get_by_label(say("申請の理由", "Reason for the request")),
        say(
            "月末のバッチ処理のために、サブネットを 1 つ足したい。",
            "Add one subnet for the month-end batch jobs.",
        ),
    )
    film.click(page.get_by_role("button", name=say("申請を出す", "Send the request")))
    passed = say("検査に通りました。基盤管理者が承認すると", "The checks passed. Applying starts")
    expect(page.get_by_text(passed)).to_be_visible(timeout=20_000)
    film.snap(1400)

    # 基盤管理者（田中）が、申請の一覧から開いて承認する。
    as_person(page, film.url, "tanaka")
    film.open("/requests")
    film.snap(900)
    waiting = page.get_by_role("table", name=say("対応を待っているもの", "Waiting for you"))
    film.click(
        waiting.get_by_role("link", name=f"{vnet}{say('（営業ポータル）', ' (営業ポータル)')}")
    )
    film.snap(900)
    film.click(page.get_by_role("button", name=say("承認する", "Approve"), exact=True))
    dialog = page.get_by_role("dialog", name=say("この申請を承認しますか", "Approve this request?"))
    film.click(dialog.get_by_role("button", name=say("承認する", "Approve"), exact=True))
    expect(page.get_by_text(say("Azure に適用しています", "Applying to Azure"))).to_be_visible()
    film.snap(900)
    expect(page.get_by_text(say("適用が終わりました", "Applying finished"))).to_be_visible(
        timeout=20_000
    )
    film.snap(1800)


def diagram(film: Film) -> None:
    """構成図: Azure にあるものを読んで描く。状態（正常、差分あり、失敗など）が要素ごとに出る。"""
    page = film.page
    film.open("/diagram")
    expect(page.get_by_role("region", name=say("階層の図", "Diagram of Hierarchy"))).to_be_visible()
    film.snap(1400)
    film.scroll(380, 1500)
    film.scroll(-380, 0)
    views = page.get_by_role("navigation", name=say("切り口", "Views"))
    film.click(views.get_by_role("link", name=say("ネットワーク", "Network")))
    film.snap(1000)
    film.scroll(380, 1500)
    film.scroll(-380, 0)
    film.click(views.get_by_role("link", name=say("スタック", "Stacks")))
    film.snap(1000)
    film.scroll(380, 1800)


def dashboard(film: Film) -> None:
    """費用とセキュリティ: サブスクリプションごとに、費用、スコア、非準拠を見る。"""
    page = film.page
    film.open("/")
    sales = page.get_by_role("article", name="営業ポータル")
    sales.scroll_into_view_if_needed()
    film.snap(1100)
    film.click(sales.get_by_role("link", name=say("費用と準拠を見る", "See costs and compliance")))
    expect(page.get_by_role("heading", level=1)).to_have_text("営業ポータル")
    film.snap(1300)
    film.scroll(420, 1400)
    contents = page.get_by_role("navigation", name=say("表示する内容", "What to show"))
    film.click(contents.get_by_role("link", name=say("セキュリティ", "Security"), exact=True))
    score = page.get_by_role("heading", name=say("セキュアスコア", "Secure score"), exact=True)
    expect(score).to_be_visible()
    film.snap(1100)
    film.scroll(420, 1400)
    film.click(contents.get_by_role("link", name=say("準拠", "Compliance"), exact=True))
    film.snap(1100)
    film.scroll(420, 1800)


def notice_investigation(film: Film) -> None:
    """お知らせからの調査: お知らせから、エージェントにログとパイプラインを調べさせる。"""
    page = film.page
    film.open("/")
    film.snap(1100)
    film.click(page.get_by_role("link", name=say("この件を調査する", "Investigate this")).first)
    asked = page.get_by_label(say("調べること", "What to investigate"))
    expect(asked).to_have_value(re.compile(".+"))
    film.snap(1300)
    film.click(page.get_by_role("button", name=say("相談する", "Ask"), exact=True))
    answer = page.get_by_role("heading", name=say("次にやること", "Next steps"))
    expect(answer).to_be_visible(timeout=15_000)
    film.snap(1200)
    film.scroll(400, 1500)
    film.scroll(400, 1800)


def phone(film: Film) -> None:
    """スマホ: メニューを畳み、表はカードにする。横にずらさずに読める。"""
    page = film.page
    film.open("/")
    film.snap(1000)
    film.scroll(500, 1000)
    open_menu = page.get_by_role("button", name=say("メニューを開く", "Open the menu"))
    film.click(open_menu)
    film.snap(700)
    film.click(menu(page).get_by_role("link", name=say("構成図", "Diagram"), exact=True))
    film.snap(1000)
    film.scroll(500, 1000)
    film.click(open_menu)
    film.snap(400)
    film.click(menu(page).get_by_role("link", name=say("相談", "Advice"), exact=True))
    film.snap(700)
    film.type(page.get_by_label(say("相談したいこと", "What you want advice on")), consulted())
    film.click(page.get_by_role("button", name=say("相談する", "Ask"), exact=True))
    proposal = page.get_by_role(
        "region", name=re.compile(say("推奨の構成", "Recommended configuration"))
    )
    expect(proposal).to_be_visible(timeout=15_000)
    film.snap(1000)
    film.scroll(600, 1100)
    film.scroll(600, 1800)


# --- 学習資料の場面。どれも基盤管理者（田中）か、利用者（佐藤）として撮る。 ---------------


def approve(film: Film) -> None:
    """毎日: お知らせと、対応を待っている申請を見て、中身と検査の結果を確かめてから承認する。"""
    page = film.page
    # 撮る前に、利用者（佐藤）が予算の変更を申請しておく。
    as_person(page, film.url, "sato")
    page.goto("/requests/new/budget?landing_zone=sales-portal")
    page.get_by_label(say("月の予算", "Monthly budget")).fill("50000")
    page.get_by_label(say("申請の理由", "Reason for the request")).fill(
        say("利用者が増えたので、予算を上げたい。", "More people use it now, so raise the budget.")
    )
    page.get_by_role("button", name=say("申請を出す", "Send the request")).click()
    expect(page.get_by_text(say("検査に通りました。", "The checks passed."))).to_be_visible(
        timeout=20_000
    )

    as_person(page, film.url, "tanaka")
    film.open("/")
    film.snap(1100)
    film.scroll(300, 1100)
    film.scroll(-300, 0)
    film.click(menu(page).get_by_role("link", name=say("申請", "Requests"), exact=True))
    film.snap(900)
    waiting = page.get_by_role("table", name=say("対応を待っているもの", "Waiting for you"))
    film.click(waiting.get_by_role("link").first)
    film.snap(1000)
    film.scroll(400, 1400)
    film.scroll(400, 1200)
    film.click(page.get_by_role("button", name=say("承認する", "Approve"), exact=True))
    dialog = page.get_by_role("dialog", name=say("この申請を承認しますか", "Approve this request?"))
    film.snap(600)
    film.click(dialog.get_by_role("button", name=say("承認する", "Approve"), exact=True))
    expect(page.get_by_text(say("Azure に適用しています", "Applying to Azure"))).to_be_visible()
    film.snap(900)
    expect(page.get_by_text(say("適用が終わりました", "Applying finished"))).to_be_visible(
        timeout=20_000
    )
    film.snap(1800)


def deploy(film: Film) -> None:
    """基盤のデプロイと削除: 管理の画面から起動し、段階ごとの進み具合を見る。"""
    page = film.page
    film.open("/admin")
    film.snap(1000)
    film.click(page.get_by_role("button", name=say("基盤をデプロイする", "Deploy the platform")))
    dialog = page.get_by_role("dialog", name=say("基盤をデプロイしますか", "Deploy the platform?"))
    film.snap(700)
    film.click(dialog.get_by_role("button", name=say("デプロイを始める", "Start deploying")))
    main = page.get_by_role("main")
    expect(main.get_by_text(say("デプロイ中", "Deploying"), exact=True)).to_be_visible()
    film.snap(500)
    # 段階ごとに、待ち、実行中、成功と変わっていく。画面は、数秒おきに進み具合を読み直す。
    current = page.get_by_role("heading", name=say("いまのデプロイ", "Current run: Deploy"))
    current.evaluate("heading => heading.scrollIntoView({ block: 'start' })")
    film.snap(400)
    film.watch(main.get_by_text(say("デプロイ済み", "Deployed"), exact=True), ms=300)
    # 終わると、見出しが「最後のデプロイ」に変わる。
    expect(
        page.get_by_role("heading", name=say("最後のデプロイ", "Last run: Deploy"))
    ).to_be_visible()
    film.snap(900)
    # 削除は、確かめのため、最上位の管理グループ ID を入れてから始める。
    film.click(page.get_by_role("button", name=say("基盤を削除する", "Destroy the platform")))
    dialog = page.get_by_role("dialog", name=say("基盤を削除しますか", "Destroy the platform?"))
    film.snap(700)
    root = dialog.locator("label .mono").inner_text()
    film.type(dialog.get_by_role("textbox"), root)
    film.click(dialog.get_by_role("button", name=say("削除を始める", "Start destroying")))
    expect(main.get_by_text(say("削除中", "Destroying"), exact=True)).to_be_visible()
    film.snap(500)
    current = page.get_by_role("heading", name=say("いまの削除", "Current run: Destroy"))
    current.evaluate("heading => heading.scrollIntoView({ block: 'start' })")
    film.snap(400)
    # 削除は、デプロイと逆の順に進む。3 つ目の段階が終わるところまで撮る。
    done = page.locator(".progress", has=current).locator("li[data-state=succeeded]")
    film.watch(done.nth(2), ms=350, limit=30)
    film.snap(1500)


def settings(film: Film) -> None:
    """基盤の構成: プロファイルと部品を選び、費用のかかるものを確かめて、申請として出す。"""
    page = film.page
    film.open("/admin")
    section = page.get_by_role(
        "link", name=say("基盤の構成を変える", "Change platform configuration")
    )
    section.scroll_into_view_if_needed()
    film.snap(1000)
    film.click(section)
    expect(page.get_by_role("heading", level=1)).to_have_text(
        say("基盤の構成", "Platform configuration")
    )
    film.snap(1100)
    film.choose(page.get_by_role("combobox", name=say("プロファイル", "Profile")), "production")
    film.snap(1100)
    film.scroll(450, 1300)
    film.scroll(450, 1300)
    film.type(
        page.get_by_label(say("申請の理由", "Reason for the request")),
        say(
            "本番に近い構成で、ログの集め方を確かめる。",
            "Check how logs are collected, with a setup close to production.",
        ),
    )
    film.click(page.get_by_role("button", name=say("申請を出す", "Send the request")))
    expect(page.get_by_role("table", name=say("変わるところ", "Changes"))).to_be_visible()
    film.snap(1300)
    film.scroll(400, 1800)


def recommendations(film: Film) -> None:
    """推奨事項: すべてのサブスクリプションの分をまとめて見て、受け入れるものを全体で除外する。"""
    page = film.page
    film.open("/admin")
    film.snap(600)
    film.click(page.get_by_role("link", name=say("推奨事項を見る", "See recommendations")))
    expect(page.get_by_role("heading", level=1)).to_have_text(
        say("推奨事項（基盤全体）", "Recommendations (whole platform)")
    )
    film.snap(900)
    found = page.get_by_role(
        "region", name=re.compile(say("満たしていない推奨事項", "Unmet recommendations"))
    )
    first = found.locator("details").first
    film.click(first.locator("summary"))
    film.snap(1000)
    film.scroll(350, 900)
    exempt = say("基盤全体で除外する", "Exempt for the whole platform")
    film.click(first.get_by_role("link", name=exempt))
    expect(page.get_by_role("heading", level=1)).to_have_text(
        say("基盤全体の適用除外", "Platform-wide exemptions")
    )
    film.snap(800)
    film.scroll(400, 600)
    category = page.get_by_role("combobox", name=say("区分必須", "CategoryRequired")).last
    film.choose(category, "waiver")
    film.type(
        page.get_by_role("textbox", name=say("理由必須", "ReasonRequired"), exact=True),
        say(
            "共有キーで読むツールを、すべてのシステムで使っている。",
            "Every system uses a tool that reads with a shared key.",
        ),
    )
    film.type(
        page.get_by_label(say("申請の理由", "Reason for the request")),
        say("全体で受け入れると決めたため。", "We decided to accept it everywhere."),
    )
    film.click(page.get_by_role("button", name=say("申請を出す", "Send the request")))
    expect(page.get_by_role("table", name=say("変わるところ", "Changes"))).to_be_visible()
    film.snap(1600)


def investigate(film: Film) -> None:
    """調べる: 気になることを書くと、エージェントがログやパイプラインの記録を読んでまとめる。"""
    page = film.page
    film.open("/admin")
    link = page.get_by_role("link", name=say("調査を始める", "Start an investigation"))
    # 調査の欄の下（定期通知の設定）は見せない。差出人のメールアドレスが写る。
    link.evaluate("link => link.scrollIntoView({ block: 'end' })")
    film.scroll(40, 1000)
    film.click(link)
    expect(page.get_by_role("heading", level=1)).to_have_text(say("調査", "Investigation"))
    film.snap(800)
    film.type(
        page.get_by_label(say("調べること", "What to investigate")),
        say(
            "昨日の夜から、営業ポータルのアラートが増えている。原因を調べて。",
            "Alerts for the sales portal have increased since last night. Find the cause.",
        ),
    )
    film.click(page.get_by_role("button", name=say("相談する", "Ask"), exact=True))
    answer = page.get_by_role("heading", name=say("次にやること", "Next steps"))
    expect(answer).to_be_visible(timeout=15_000)
    film.snap(1200)
    film.scroll(400, 1500)
    film.scroll(400, 1800)


def ledger(film: Film) -> None:
    """台帳: サブスクリプション、DNS、ファイアウォール、適用除外、権限を、検索と絞り込みで見る。"""
    page = film.page
    film.open("/ledger")
    film.snap(900)
    search = page.get_by_role("searchbox", name=say("台帳の中を探す", "Search the ledger"))
    film.type(search, say("営業", "sales"))
    film.snap(400)
    film.click(page.get_by_role("button", name="営業ポータル", exact=True))
    film.snap(1100)
    tabs = page.get_by_role("navigation", name=say("台帳の種類", "Ledgers"))
    # 台帳ごとに開き、表が見えるところまでずらす。開くと、画面は先頭に戻る。
    for ja, en, ms in (
        ("DNS ゾーン", "DNS zones", 1000),
        ("ファイアウォール", "Firewall", 1000),
        ("適用除外", "Exemptions", 1000),
        ("権限", "Access", 1600),
    ):
        film.click(tabs.get_by_role("link", name=say(ja, en)))
        film.snap(400)
        film.scroll(360, ms)


def notices(film: Film) -> None:
    """定期通知: ホームのお知らせ、定期通知の設定と記録（いますぐ実行）、Entra ID のログを見る。"""
    page = film.page
    film.open("/")
    film.snap(1300)
    film.click(menu(page).get_by_role("link", name=say("管理", "Admin"), exact=True))
    section = page.get_by_role("region", name=say("定期通知", "Scheduled notifications"))
    run = section.get_by_role("button", name=say("いますぐ実行する", "Run now"))
    # 設定の最後の行（メールの差出人）は、見本でも実在のドメインの形なので、写さない。
    # その行が画面の下に隠れるところで設定を見せ、次に、ボタンが画面の上に来るまで送る。
    sender = section.locator("dd").filter(has_text="@")
    sender.evaluate("row => scrollTo(0, scrollY + row.getBoundingClientRect().top - innerHeight)")
    film.snap(300)
    # 矢印は、見ている設定の見出しへ（押したところに残ると、ほかのボタンに重なる）。
    heading = section.get_by_role("heading", name=say("定期通知", "Scheduled notifications"))
    box = heading.bounding_box()
    assert box
    film.move(box["x"] + box["width"] + 40, box["y"] + box["height"] / 2)
    film.snap(1400)
    run.evaluate("button => scrollTo(0, scrollY + button.getBoundingClientRect().top - 12)")
    film.snap(500)
    film.click(run)
    dialog = page.get_by_role(
        "dialog", name=say("定期通知を、いますぐ実行しますか", "Run scheduled notifications now?")
    )
    film.snap(800)
    film.click(dialog.get_by_role("button", name=say("実行する", "Run"), exact=True))
    expect(dialog).to_have_count(0)
    latest = section.get_by_role("table").get_by_role("row").nth(1)
    expect(latest).to_contain_text(say("完了", "Done"))
    film.snap(1500)
    logs = page.get_by_role("region", name=say("Entra ID のログ", "Entra ID logs"))
    logs.scroll_into_view_if_needed()
    film.snap(1800)


def addresses(film: Film) -> None:
    """IP アドレス: プールごとの使い方と空き、割り当て済みの VNet を見る。"""
    page = film.page
    film.open("/")
    film.snap(800)
    film.click(menu(page).get_by_role("link", name=say("IP アドレス", "IP addresses"), exact=True))
    expect(page.get_by_role("heading", level=1)).to_have_text(say("IP アドレス", "IP addresses"))
    film.snap(1400)
    pools = page.get_by_role("region", name=say("プール", "Pools"), exact=True)
    pools.scroll_into_view_if_needed()
    film.snap(1400)
    # 払い出し用のプール（入れ子のいちばん内側）の、空いている範囲を開く。
    name = "japaneast の払い出し用（スポーク）"
    pool = page.locator("li.pool").filter(has=page.get_by_role("heading", name=name, exact=True))
    film.click(pool.last.locator(":scope > details > summary"))
    film.snap(1500)
    allocated = page.get_by_role("table", name=say("割り当て済みの VNet", "Allocated VNets"))
    allocated.scroll_into_view_if_needed()
    film.snap(1800)


def teams(film: Film) -> None:
    """チーム: チームを開いてメンバーを足し、チームが使えるサブスクリプションを確かめる。"""
    page = film.page
    film.open("/")
    film.snap(800)
    film.click(menu(page).get_by_role("link", name=say("チーム", "Teams"), exact=True))
    film.snap(1100)
    team = page.get_by_role("article", name="営業ポータルの開発チーム")
    film.click(team.get_by_role("link", name="営業ポータルの開発チーム"))
    film.snap(1100)
    people = page.get_by_role(
        "searchbox", name=say("名前かサインインの名前", "Name or sign-in name")
    )
    film.type(people, "nakamura")
    film.snap(500)
    film.click(page.get_by_role("button", name=say("中村 由美 を足す", "Add 中村 由美")))
    members = page.get_by_role("table", name=say("メンバー", "Members"), exact=True)
    expect(members).to_contain_text("中村 由美")
    film.snap(1300)
    usable = page.get_by_role(
        "region", name=say("使えるサブスクリプション", "Subscriptions you can use")
    )
    usable.scroll_into_view_if_needed()
    film.snap(1800)


def docs(film: Film) -> None:
    """文書: 探して開く。学習資料の章を開いて、確かめの問題に答える。最後に、言語を切り替える。"""
    page = film.page
    film.open("/docs")
    film.snap(700)
    search = page.get_by_role("searchbox", name=say("文書を探す", "Search documents"))
    film.type(search, say("ガードレール", "guardrail"))
    film.snap(500)
    film.click(page.get_by_role("main").get_by_role("link", name=re.compile("^GUIDE-002")))
    expect(page.get_by_role("heading", level=1)).to_contain_text(say("ガードレール", "guardrails"))
    film.snap(1000)
    film.click(menu(page).get_by_role("link", name=say("学習", "Course"), exact=True))
    film.snap(700)
    chapters = page.get_by_role("region", name=say("章の一覧", "Chapters"))
    film.click(chapters.get_by_role("link", name=say("全体像と思想", "Overview and philosophy")))
    film.snap(700)
    question = say(
        "基盤全体を削除しました。削除されるものはどれですか。",
        "You destroyed the whole platform. Which of these is deleted?",
    )
    quiz = page.locator("form").filter(has=page.get_by_role("group", name=question)).first
    quiz.scroll_into_view_if_needed()
    film.snap(800)
    film.click(quiz.get_by_role("radio", name=say("ハブ VNet", "The hub VNet"), exact=True))
    film.click(quiz.get_by_role("button", name=say("答えを確かめる", "Check the answer")))
    expect(quiz.locator("[aria-live=polite]")).to_contain_text(say("正解です。", "Correct."))
    film.snap(1200)
    # 右上で、もう一方の言語に切り替える（英語の画面では日本語に）。章も、もう一方の言語で出る。
    # 選ぶところの名前も、言語とともに変わる。
    switch = page.get_by_role("combobox", name=re.compile("^(表示する言語|Language)$"))
    film.choose(switch, say("en", "ja"))
    other = page.get_by_role(
        "group",
        name=say(
            "You destroyed the whole platform. Which of these is deleted?",
            "基盤全体を削除しました。削除されるものはどれですか。",
        ),
    )
    expect(other).to_be_visible()
    film.snap(400)
    other.scroll_into_view_if_needed()
    film.snap(1800)


def setup(film: Film) -> None:
    """初期設定: GitHub とつなぎ、サインインし、設定を選び、できあがったら main を保護する。"""
    page = film.page
    world = World(RepoPaths(REPO), pace=0.5)
    world.site = film.url
    world.browser(page)
    film.open("/")
    film.snap(1200)
    start = page.get_by_role("main").get_by_role("link", name=say("はじめる", "Get started"))
    film.click(start.first, leaves=True)
    create = page.get_by_role("button", name=say("GitHub App を作る", "Create the GitHub App"))
    expect(create).to_be_visible()
    film.snap(1200)
    film.click(create, leaves=True)
    film.snap(900)
    film.click(page.get_by_role("link", name="Create GitHub App"), leaves=True)
    install = page.get_by_role("link", name=say("GitHub で入れる", "Install on GitHub"))
    expect(install).to_be_visible()
    film.snap(900)
    film.click(install, leaves=True)
    film.snap(900)
    film.click(page.get_by_role("link", name="Install"), leaves=True)
    use = page.get_by_role("button", name=re.compile(say("を使う$", "^Use ")))
    expect(use).to_be_visible()
    film.snap(900)
    film.click(use)
    enter = page.get_by_role("link", name=say("Microsoft の画面を開く", "Open the Microsoft page"))
    expect(enter).to_be_visible(timeout=30_000)
    film.snap(1500)
    film.click(enter)
    roles = page.get_by_role("group", name=say("サブスクリプション", "Subscriptions"))
    expect(roles).to_be_visible(timeout=30_000)
    film.snap(900)
    ids = {name: key for key, name in SUBSCRIPTIONS.items()}
    for role, name in (
        (say("ポータルとパイプライン", "Portal and pipelines"), "contoso-portal"),
        (say("管理", "Management"), "contoso-management"),
        (say("接続", "Connectivity"), "contoso-connectivity"),
        (say("セキュリティ", "Security"), "contoso-security"),
    ):
        film.choose(roles.get_by_label(role, exact=True), ids[name])
    domain = say(
        "ポータルから作るアカウントのドメイン", "Domain of accounts created from the portal"
    )
    film.choose(page.get_by_label(domain), "contoso.onmicrosoft.com")
    film.snap(600)
    check = page.get_by_role("button", name=say("確かめて、次へ", "Check and continue"))
    film.click(check)
    run = page.get_by_role("button", name=say("実行する", "Run"), exact=True)
    expect(run).to_be_visible(timeout=30_000)
    film.snap(1200)
    film.click(run)
    opened = page.get_by_role("link", name=say("ポータルを開く", "Open the portal"))
    film.watch(opened, ms=450)
    film.snap(1500)
    film.click(page.get_by_role("link", name=say("main を保護する", "Protect main")), leaves=True)
    begin = page.get_by_role("button", name=say("GitHub で始める", "Start on GitHub"))
    expect(begin).to_be_visible()
    film.snap(1500)
    film.click(begin, leaves=True)
    film.click(page.get_by_role("link", name="Create GitHub App"), leaves=True)
    film.click(page.get_by_role("link", name="Install"), leaves=True)
    expect(page.get_by_text(say("main を保護しました", "main is protected"))).to_be_visible()
    film.snap(1800)


@dataclass(frozen=True)
class Scene:
    name: str
    """録画のファイル名（portal/public/media/<名前>.gif）。"""
    shown: tuple[str, ...]
    """見せるところ。intro（紹介ページ、Intro.tsx）と learn（学習資料の章、docs/learn/）。"""
    persona: str
    """撮る人（見本の人の鍵）。空なら、紹介ページと初期設定の画面。"""
    phone: bool
    act: Callable[[Film], None]


INTRO = ("intro",)
LEARN = ("learn",)
BOTH = ("intro", "learn")

SCENES = [
    Scene("consult", INTRO, "yamada", False, consult),
    Scene("request", BOTH, "sato", False, request),
    Scene("diagram", BOTH, "sato", False, diagram),
    Scene("dashboard", BOTH, "sato", False, dashboard),
    Scene("notice-investigation", INTRO, "tanaka", False, notice_investigation),
    Scene("phone", INTRO, "sato", True, phone),
    Scene("approve", BOTH, "tanaka", False, approve),
    Scene("deploy", BOTH, "tanaka", False, deploy),
    Scene("settings", BOTH, "tanaka", False, settings),
    Scene("recommendations", BOTH, "tanaka", False, recommendations),
    Scene("investigate", LEARN, "tanaka", False, investigate),
    Scene("ledger", LEARN, "tanaka", False, ledger),
    Scene("notices", LEARN, "tanaka", False, notices),
    Scene("addresses", LEARN, "tanaka", False, addresses),
    Scene("teams", LEARN, "sato", False, teams),
    Scene("docs", LEARN, "tanaka", False, docs),
    Scene("setup", LEARN, "", False, setup),
]


def record(browser: Browser, url: str, scene: Scene, language: str) -> None:
    global _language
    _language = language
    page = open_page(browser, url, scene.persona, scene.phone, language)
    try:
        film = Film(page, url, scene.phone)
        scene.act(film)
        film.settle()
        film.save(scene.name, language)
    finally:
        page.context.close()


def chosen(names: list[str]) -> list[Scene]:
    """引数の名前の場面。intro と learn は、そこで見せる場面のすべて。何もなければ、すべて。"""
    known = {scene.name for scene in SCENES} | {"intro", "learn"}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SystemExit(f"知らない場面です: {', '.join(unknown)}（{', '.join(sorted(known))}）")
    wanted = set(names)
    return [
        scene
        for scene in SCENES
        if not wanted or scene.name in wanted or wanted.intersection(scene.shown)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="画面の録画を撮る。")
    parser.add_argument("names", nargs="*", help="場面の名前か、intro か learn。省略すると、すべて")
    parser.add_argument(
        "--language", choices=list(LANGUAGES), action="append", help="撮る言語。省略すると、両方"
    )
    arguments = parser.parse_args()
    scenes = chosen(arguments.names)
    languages = arguments.language or list(LANGUAGES)
    MEDIA.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("ALZPORTAL_BROWSER"))
        for language in languages:
            # 言語ごとに、ポータルを起動し直す。見本を戻しても、ポータルは覚えたものを持っている
            # （終わった実行のジョブを、実行の番号で。チームに足した人を、しばらく）。同じ
            # ポータルのままだと、デプロイの進み具合が撮れず（前の言語のデプロイと番号が同じ）、
            # 足した人も残る。
            for place, mine in (
                (portal, [scene for scene in scenes if scene.persona]),
                (published, [scene for scene in scenes if not scene.persona]),
            ):
                if not mine:
                    continue
                with place() as url:
                    for scene in mine:
                        record(browser, url, scene, language)
        browser.close()


if __name__ == "__main__":
    main()
