"""画面を通したテストの共通の部品。"""

from __future__ import annotations

import re
from typing import Any

from playwright.sync_api import Page, expect

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
REQUEST_MARK = {"x-alzportal-request": "1"}
NARROW = {"viewport": {"width": 390, "height": 844}}
# 指で操作するスマホ。幅が狭いだけの窓（NARROW）と違い、押すものを大きくする決まりも効く。
PHONE = {**NARROW, "has_touch": True, "is_mobile": True}


def days_left(days: int) -> re.Pattern[str]:
    """「あと N 日」。見本の期限は、サーバーを起動した日から数える。

    テストの途中で日付（協定世界時）が変わると、1 日減る。その 1 日も認める。
    """
    return re.compile(f"あと ({days - 1}|{days}) 日")


def cards(page: Page) -> Any:
    return page.get_by_role("main").get_by_role("article")


REASON = "月末のバッチ処理のために、サブネットを 1 つ足したい。"


def open_subscription(page: Page, subscription_id: str, tab: str = "") -> None:
    page.goto(f"/subscriptions/{subscription_id}" + (f"?tab={tab}" if tab else ""))
    expect(page.get_by_role("list", name="要約")).to_be_visible()


def assert_room_for_fingers(page: Page) -> None:
    """押すもの（ボタン、入力欄、メニューや一覧のリンク）が、指で押せる大きさか。

    文の中のリンクは、行の高さのままでよい。見本のデータを切り替える帯は、見本のときだけの
    道具なので数えない。
    """
    small, fine = page.evaluate(
        """() => {
            const shown = element => element.getClientRects().length > 0;
            const all = selector => [...document.querySelectorAll(selector)]
                .filter(element => shown(element) && !element.closest(".demobar"));
            // 入力欄と、選ぶ箱は、それを包むラベルの全体が、押せる。
            const height = element =>
                (element.closest("label.field, label.form__check") ?? element)
                    .getBoundingClientRect().height;
            // 一覧のリンクは、その行の中身が、リンクだけのもの。文の中のリンクは、数えない。
            const listed = all("li > a:only-child").filter(element =>
                element.parentElement.textContent.trim() === element.textContent.trim());
            const pressed = [...all("button, summary, input, select, nav a"), ...listed];
            return [
                pressed.filter(element => height(element) < 40)
                    .map(element => element.textContent.trim().slice(0, 20) || element.tagName),
                all("input:not([type=checkbox]), select, textarea")
                    .filter(element => parseFloat(getComputedStyle(element).fontSize) < 16)
                    .map(element => element.tagName),
            ];
        }"""
    )

    assert small == []
    # 文字が 16px より小さい入力欄は、iOS が入力のときに画面を拡大してしまう（選ぶ箱は、関係ない）。
    assert fine == []


def exemption_ledger(page: Page) -> Any:
    return page.get_by_role("table", name="適用除外の台帳")
