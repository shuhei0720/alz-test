"""仮想マシンの中の確認（check.sh）の結果を判定する。

    az vm run-command invoke ... --output json | uv run python samples/judge.py

結果の表を、標準出力と、GitHub Actions のジョブの概要（GITHUB_STEP_SUMMARY があれば）に書く。
1 つでも期待と違えば、終了コード 1 で終わる。
"""

from __future__ import annotations

import ipaddress
import json
import os
import sys
from pathlib import Path
from typing import Any


def checks(result: dict[str, Any]) -> list[tuple[str, bool, str]]:
    """（確かめたこと、期待どおりか、見えた値）の一覧。"""
    address = str(result.get("dns", ""))
    try:
        private = ipaddress.ip_address(address).is_private
    except ValueError:
        private = False
    return [
        ("Web サーバーが応答する", result.get("web") == 1, str(result.get("web"))),
        (
            "ストレージの名前が、プライベートなアドレスに解決される",
            private,
            address or "（解決できない）",
        ),
        (
            "マネージド ID で、プライベート エンドポイント経由で書ける",
            result.get("write") == "201",
            str(result.get("write")),
        ),
        ("書いた内容を読める", result.get("read") == 1, str(result.get("read"))),
        # 000 は、つながらなかった（ファイアウォールが止めた、または出口がない）。
        (
            "許可していないインターネットの宛先には出られない",
            result.get("internet") == "000",
            str(result.get("internet")),
        ),
    ]


def parse(output: dict[str, Any]) -> dict[str, Any]:
    """実行コマンドの応答から、check.sh が最後に出した JSON の行を取り出す。"""
    message = "".join(item.get("message", "") for item in output.get("value", []))
    for line in reversed(message.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            return json.loads(line)
    raise SystemExit(f"確認の結果が見つかりません:\n{message}")


def main() -> int:
    found = checks(parse(json.load(sys.stdin)))
    lines = ["| 確かめたこと | 結果 | 値 |", "|:--|:--|:--|"]
    lines += [f"| {name} | {'OK' if ok else 'NG'} | `{value}` |" for name, ok, value in found]
    report = "\n".join(lines)
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write(f"## 見本の確認\n\n{report}\n")
    return 0 if all(ok for _, ok, _ in found) else 1


if __name__ == "__main__":
    sys.exit(main())
