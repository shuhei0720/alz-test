"""失敗した Terraform を、続きからやり直す。

待てば通ると分かっている失敗は、次の 2 つ。通るまで、1 分おきに、1 時間までやり直す。

- 作ったばかりの Databricks に断られたとき（ADR-0055）。通信の決まりが行き渡るまで、同じ呼び出しが
  断られたり通ったりする。
- Azure が書き込みを受け付けた直後の読み取りが「ない」（404）か「見えない」（403）と返ったとき。
  反映が遅れているだけで、ものはできている。azapi は、作成の完了を確かめる途中の読み取りでは、
  待たずに失敗にする（2.14.0 のソースで確認。2026-12-27 に、ポリシーの定義 1 件で起きた）。
  リソースの `retry` には書けない。同じ設定を、ふだんの読み取りにも使うので、手で消されたものを
  plan が待ち続けてしまう（modules/config/outputs.tf の `on_write`）。

2 つ目では、できているのに、state に入っていないことがある。そのまま適用し直すと「もうある」と
断られるので、先に state に入れる（`_adopt`）。

ほかの失敗は、`always` のとき（適用のジョブ）だけ、間隔をあけて 2 回までやり直す。順番待ちや
反映待ちは、Azure の断り方が多く、全部を前もって書いておけないため。設定の間違いや枠の不足は、
やり直しても通らないので、2 回でやめる。
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from alzkit import annotations, databricks

WAIT = 60.0
LIMIT = 3600.0
"""待てば通る失敗を、やり直すまでの間隔と、最初の失敗からあきらめるまでの時間（秒）。1 時間。"""

WAITS = (120.0, 300.0)
"""ほかの失敗を、やり直すまでの間隔（秒）。この数だけやり直す。"""

LATEST = 5400.0
"""始めてからこれだけたったら、ほかの失敗は、もうやり直さない（秒）。1 時間半。

ジョブの時間の上限（3 時間）で、適用の途中に打ち切られないようにする。
"""

ONCE_ONLY = "Microsoft.BillingBenefits/"
"""自動ではやり直さないもの（予約と節約プランの購入）。買い物は、人が確かめてからやり直す。"""

_WRITTEN = re.compile(
    r"with (?P<address>.+?), on \S+ line \d+, in resource "
    r".*(?:creating/updating|updating|performing action) "
    r'.*\(ResourceId \\?"(?P<id>[^"\\]+)\\?" / Api Version \\?"(?P<version>[^"\\]+)\\?"\)"?: '
    r"GET https://\S+ -+ RESPONSE (?:403|404): "
)
"""書き込みは受け付けられ、その直後の読み取り（GET）だけが断られた、azapi のエラー。"""


@dataclass(frozen=True)
class Unread:
    """作ったが、まだ読めないもの。"""

    address: str
    resource_id: str
    api_version: str

    @property
    def importable(self) -> bool:
        """作ったもの（azapi_resource）か。設定の変更や操作は、同じことをもう一度頼めばよい。"""
        return re.search(r"(?:^|\.)azapi_resource\.", self.address) is not None


def unread(stderr: str) -> list[Unread]:
    """Terraform の標準エラー出力から、作った直後の読み取りだけが断られたものを取り出す。"""
    found = []
    for block in annotations.terraform_blocks(stderr):
        match = _WRITTEN.search(" ".join(" ".join(block).split()))
        if match and ONCE_ONLY not in match["id"]:
            found.append(Unread(match["address"], match["id"], match["version"]))
    return found


def _adopt(item: Unread) -> bool:
    """できているものを、作り直さずに使えるようにする。まだ読めなければ False。

    state に入っていれば（失敗の直後に読めたとき）、作りかけの印を外す。印が付いたままだと、
    Terraform は消して作り直す。入っていなければ、取り込む。違うところがあれば、次の適用が直す。
    """

    def terraform(*arguments: str) -> tuple[bool, str]:
        done = subprocess.run(
            ["terraform", *arguments],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        return done.returncode == 0, done.stdout

    listed, addresses = terraform("state", "list", item.address)
    if listed and addresses.strip():
        # 印が付いていなければ（もとからあったものの変更）、断られるだけ。そのまま使える。
        print(terraform("untaint", "-lock-timeout=30m", item.address)[1], flush=True)
        return True
    imported, output = terraform(
        "import",
        "-input=false",
        "-lock-timeout=30m",
        item.address,
        f"{item.resource_id}?api-version={item.api_version}",
    )
    print(output, flush=True)
    return imported


def run(
    command: Sequence[str],
    *,
    again: Sequence[str] = (),
    always: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """コマンドを動かし、失敗したら、やり直す。終了コードを返す。

    `always` でなければ、やり直すのは、待てば通る失敗のときだけ。やり直しでは、`again` があれば、
    代わりにそれを動かす。標準エラー出力には、最後の回のものだけを書く（ジョブの注釈にするため）。
    途中の回のものは、標準出力に書く。
    """
    started = clock()
    deadline = None
    others = iter(WAITS if always else ())
    while True:
        done = subprocess.run(list(command), stderr=subprocess.PIPE, text=True, check=False)
        refused = done.returncode != 0 and databricks.REFUSED in done.stderr
        waiting = unread(done.stderr) if done.returncode != 0 else []
        now = clock()
        if not (refused or waiting):
            wait = next(others, None) if done.returncode and now - started < LATEST else None
            if wait is None:
                sys.stderr.write(done.stderr)
                return done.returncode
            print(done.stderr, flush=True)
            print(
                annotations.warning(f"失敗したので、{wait:.0f} 秒後に、続きからやり直す。"),
                flush=True,
            )
            sleep(wait)
            command = again or command
            continue
        deadline = now + LIMIT if deadline is None else deadline
        if now >= deadline:
            sys.stderr.write(done.stderr)
            return done.returncode
        print(done.stderr, flush=True)
        if refused:
            print(
                "Databricks の通信の決まりが、まだ行き渡っていない（作ってから 1 時間ほどは、"
                f"断られたり通ったりする）。{WAIT:.0f} 秒後に、続きからやり直す。",
                flush=True,
            )
        for item in waiting:
            print(
                f"{item.address} は、作った直後で、まだ読めない（Azure の反映待ち）。"
                f"{WAIT:.0f} 秒後に、続きからやり直す。",
                flush=True,
            )
        sleep(WAIT)
        pending = [item for item in waiting if item.importable]
        while pending := [item for item in pending if not _adopt(item)]:
            if clock() >= deadline:
                sys.stderr.write(done.stderr)
                return done.returncode
            sleep(WAIT)
        command = again or command
