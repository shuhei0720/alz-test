"""申請の状態と、進み具合の形。申請を扱うモジュール（request_*.py と requests.py）が使う。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple

from alzportal import i18n
from alzportal.github import Reason
from alzportal.i18n import t
from alzportal.request_kinds import KINDS

INQUIRY = "inquiry"
PURCHASE = "purchase"
BY_KEY = {kind.key: kind for kind in KINDS}
"""申請の種類。キーから引く。"""

# 申請の状態。
CHECKING = "checking"
"""PR の検査が動いている。"""
CHECK_FAILED = "check_failed"
"""PR の検査が失敗した。承認できない。"""
WAITING = "waiting"
"""検査に通った。基盤管理者の承認を待っている。"""
APPLYING = "applying"
"""承認された。払い出しのパイプラインが、適用している。"""
READY = "ready"
"""アカウントの申請が、承認された。申請した人が、受け取る（作って、はじめのパスワードを見る）。"""
DONE = "done"
APPLY_FAILED = "apply_failed"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
NOT_SENT = "not_sent"
"""GitHub に出せなかった。出し直す。"""
OPEN = "open"
"""問い合わせ。答えを待っている。"""
ANSWERED = "answered"

APPROVED = "approved"

# 進んでいない理由。
APPROVAL = "approval"
"""適用の実行が、GitHub の環境の承認を待って、止まっている（環境に、承認者を設定してあるとき）。"""
LATE = "late"
"""しばらくたっても、検査や適用が始まらない。"""
DATABRICKS = "databricks"
"""適用が、会社の Databricks の最初の設定を、人がするのを待っている（alzkit.databricks）。"""

CLOSED = "closed"
EXISTS = "exists"


class Refused(Exception):
    """いまは受け付けられない。理由（画面に出す文）を持つ。"""


@dataclass(frozen=True)
class Check:
    name: str
    state: str
    """`running`、`passed`、`failed`。"""
    url: str
    reasons: list[Reason] = field(default_factory=list)
    """落ちた理由。失敗した検査だけ。理由を書いていない検査（ログを見る）は空。"""


class Progress(NamedTuple):
    """申請の進み具合。"""

    state: str
    checks: list[Check]
    url: str
    """GitHub の、PR か、実行のページ。"""
    stuck: str = ""
    """進んでいない理由（`APPROVAL`、`LATE`、`DATABRICKS`）。進んでいれば、空。"""


def is_open(row: Mapping[str, Any]) -> bool:
    """申請が、まだ終わっていないか（承認か、適用か、アカウントの受け取りを待っている）。"""
    return row.get("Decision", "") in ("", APPROVED) and row.get("Result") not in (
        DONE,
        APPLY_FAILED,
    )


def with_databricks(row: Mapping[str, Any]) -> bool:
    """申請した後の払い出しに、Databricks の一式があるか。"""
    return "databricks" in (json.loads(row.get("After") or "null") or {}).get("services", {})


def moment(now: float, at: str | None = None) -> str:
    """記録に書く時刻。`at`（GitHub の時刻）がなければ、`now`。"""
    try:
        found = datetime.fromisoformat(at or "")
    except ValueError:
        found = datetime.fromtimestamp(now, UTC)
    return found.astimezone(UTC).isoformat(timespec="seconds")


def notes() -> dict[str, str]:
    """ポータルが記録に書く、決まった文（差し戻しの理由など）。

    記録には日本語で書き（`written`）、見せるときに、見る人の言語にする（`shown`）。
    """
    return {
        CLOSED: t("GitHub の側で、PR が閉じられました。", "The pull request was closed on GitHub."),
        EXISTS: t(
            "このサインインの名前のアカウントが、もうあります。"
            "パスワードを受け取れなかったなら、基盤管理者に問い合わせてください"
            "（Entra 管理センターで、パスワードをリセットする）。",
            "An account with this sign-in name already exists. If you did not receive the "
            "password, ask a platform administrator (they reset it in the Microsoft Entra admin "
            "center).",
        ),
    }


def written(key: str) -> str:
    """記録に書く、決まった文。基盤の言語（日本語）で書く。"""
    with i18n.using("ja"):
        return notes()[key]


def shown(note: str) -> str:
    """記録の差し戻しの理由か答え。ポータルが書いた決まった文は、見る人の言語にする。"""
    with i18n.using("ja"):
        known = {text: key for key, text in notes().items()}
    return notes()[known[note]] if note in known else note
