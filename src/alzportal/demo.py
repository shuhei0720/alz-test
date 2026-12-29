"""見本のデータ。Azure にも GitHub にもつながずに、ポータルを動かす。

画面を通したテスト（tests/e2e）と、手元での確認に使う。`python -m alzportal --demo` で起動する。
本物と同じコードを通すため、差し替えるのは通信だけにする。
Azure への問い合わせに、ここのデータで答える。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import Request

from alzportal.demo_azure import DemoAzure
from alzportal.demo_github import TEAM_FILES, DemoGitHub, DemoVault
from alzportal.demo_http import json_response
from alzportal.demo_insights import PREVIOUS_NOTICE, score_history
from alzportal.demo_personas import BY_KEY, PERSONA_COOKIE, PERSONAS, persona_of
from alzportal.demo_teams import DemoGraph
from alzportal.i18n import pick, t
from alzportal.notices import Notices
from alzportal.vault import jwk

STATES = ("deployed", "none", "setup")
"""見本の基盤の状態。画面の帯で切り替える。"""


def state_labels() -> dict[str, str]:
    """画面の帯に出す、基盤の状態の名前。"""
    return pick(
        {
            "ja": {"deployed": "基盤がある", "none": "基盤がない", "setup": "初期設定がまだ"},
            "en": {
                "deployed": "Platform deployed",
                "none": "No platform",
                "setup": "Initial setup not done",
            },
        }
    )


class DemoTable:
    """ストレージのテーブルの代わりに答える。"""

    URL = "https://demo.table.core.windows.net"

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.reset()

    def reset(self) -> None:
        """はじめからある記録だけにする。最初のデプロイを、基盤管理者が起動した。

        これまでの定期通知が残した、スコアの推移と、前回のお知らせもある。
        """
        today = datetime.now(UTC).date()
        subscription_id, key = PREVIOUS_NOTICE
        before = {"kind": "security", "key": key, "title": "", "total": 1, "new": True}
        self.rows = [
            *(
                {"PartitionKey": f"score-{sub}", "RowKey": day, "Score": score}
                for sub, day, score in score_history(today)
            ),
            {
                "PartitionKey": "notice",
                "RowKey": subscription_id,
                "At": (today - timedelta(weeks=1)).isoformat() + "T23:17:00+00:00",
                "Items": json.dumps([before]),
                "Total": 1,
                "New": 1,
            },
            *_agent_usage(),
            {
                "PartitionKey": "event",
                "RowKey": "9",
                "At": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 24 * 3600)),
                "Who": BY_KEY["tanaka"].principal.name,
                "WhoId": BY_KEY["tanaka"].principal.object_id,
                "What": "deploy",
                "Target": DemoGitHub.FIRST_DEPLOY,
            },
        ]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/records" and method == "POST":
            new = json.loads(request.content)
            if self._find(new["PartitionKey"], new["RowKey"]):
                return json_response({"odata.error": {"code": "EntityAlreadyExists"}}, 409)
            self.rows.append(new)
            return httpx.Response(204)
        if path == "/records()" and method == "GET":
            wanted = re.fullmatch(r"PartitionKey eq '([\w-]+)'", request.url.params["$filter"])
            assert wanted, "query not in the demo"
            rows = [row for row in self.rows if row["PartitionKey"] == wanted.group(1)]
            # 本物と同じく、行の名前の順に返す。
            rows.sort(key=lambda row: row["RowKey"])
            return json_response({"value": rows[: int(request.url.params.get("$top", 1000))]})
        one = re.fullmatch(r"/records\(PartitionKey='([\w-]+)',RowKey='([\w-]+)'\)", path)
        row = self._find(one.group(1), one.group(2)) if one else None
        if one and method == "PUT":
            if row is not None:
                self.rows.remove(row)
            self.rows.append(json.loads(request.content))
            return httpx.Response(204)
        if row is not None and method == "GET":
            return json_response(row)
        if row is not None and method == "MERGE":
            row.update(json.loads(request.content))
            return httpx.Response(204)
        return json_response({"odata.error": {"code": "ResourceNotFound"}}, 404)

    def _find(self, partition: str, key: str) -> dict[str, Any] | None:
        for row in self.rows:
            if (row["PartitionKey"], row["RowKey"]) == (partition, key):
                return row
        return None


def _agent_usage() -> list[dict[str, Any]]:
    """エージェントを使った量（短い枠は 5 時間で 100 円、週の枠は 500 円の設定のとき）。

    佐藤さんは、短い枠の 8 割を超えている。鈴木さんは、短い枠を使い切っていて、2 時間後に戻る。
    """
    now = datetime.now(UTC).replace(microsecond=0)

    def row(persona: str, hours_ago: float, used: float, days_ago: float, week: float) -> dict:
        principal = BY_KEY[persona].principal
        return {
            "PartitionKey": "agent-usage",
            "RowKey": principal.object_id,
            "Who": principal.name,
            "Admin": principal.admin,
            "WindowStart": (now - timedelta(hours=hours_ago)).isoformat(),
            "WindowYen": used,
            "WeekStart": (now - timedelta(days=days_ago)).isoformat(),
            "WeekYen": week,
        }

    return [row("sato", 1, 86.0, 2, 120.0), row("suzuki", 3, 100.4, 1, 100.4)]


class Demo:
    """見本のデータでの起動を、画面から操作するための窓口。役と、基盤の状態を切り替える。"""

    def __init__(
        self,
        azure: DemoAzure,
        github: DemoGitHub,
        vault: DemoVault,
        table: DemoTable,
        forget: Callable[[], None],
        notices: Notices,
        *,
        graph: DemoGraph,
    ) -> None:
        self._azure = azure
        self._notices = notices
        self._graph = graph
        self.github = github
        self._vault = vault
        self._table = table
        self._forget = forget
        # デプロイが終われば基盤があり、削除が終われば基盤がない。途中は、終わったスタックの分だけ。
        github.on_finish = lambda action: self._show("deployed" if action == "deploy" else "none")
        azure.changed = github.changed
        azure.team_members = graph.team_members
        azure.team_groups = graph.team_groups
        azure.application_principals = graph.application_principals
        github.on_applied = self._applied
        # はじめは、初期設定が済んでいる。
        self.set_state(azure.state)

    def describe(self, request: Request) -> dict[str, Any]:
        return {
            "personas": [
                {"key": p.key, "label": p.label, "name": p.principal.name} for p in PERSONAS
            ],
            "persona": persona_of(request).key,
            "persona_cookie": PERSONA_COOKIE,
            "states": [{"key": key, "label": label} for key, label in state_labels().items()],
            "state": self._azure.state,
        }

    def set_state(self, state: str) -> None:
        """画面の帯から、状態を切り替える。パイプラインの履歴と記録も、はじめの状態に戻す。"""
        if state not in STATES:
            states = ", ".join(STATES)
            raise ValueError(
                t(f"状態は {states} のどれか: {state}", f"State must be one of {states}: {state}")
            )
        self.github.reset_runs()
        self._table.reset()
        self._azure.reset()
        self._graph.reset()
        self._show(state)
        # 今朝の定期通知が、もう動いたことにする（お知らせと、今日のスコアがある）。
        self._notices.run("schedule")

    def _applied(self, path: str, definition: dict[str, Any]) -> None:
        """申請が適用された。見本の Azure（権限、サブスクリプション、アドレスの予約）か、
        見本の Entra ID（チームのグループ）に映す。"""
        if path.startswith(TEAM_FILES):
            self._graph.applied(path.removeprefix(TEAM_FILES).removesuffix(".yaml"), definition)
        else:
            self._azure.apply(path, definition)
        self._forget()

    def _show(self, state: str) -> None:
        self._azure.state = state
        # 初期設定がまだなら、GitHub App も鍵もない。ほかの状態では、インストールまで済んでいる。
        ready = state != "setup"
        self.github.exists = self.github.installed = self.github.protected = ready
        tags = {"app_id": str(DemoGitHub.APP_ID), "slug": DemoGitHub.SLUG}
        self._vault.key = {"key": jwk(self.github.key), "tags": tags} if ready else None
        # 覚えている読み取り結果を捨てる。捨てないと、切り替えが 1 分ほど画面に出ない。
        self._forget()
