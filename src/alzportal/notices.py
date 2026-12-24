"""定期通知（FR-PRT-17）。リスクの高い項目を、サブスクリプションごとにまとめて知らせる。

項目は 4 種類: セキュリティの推奨事項、ポリシーの非準拠、期限まで 30 日以内か期限を過ぎた
適用除外（払い出しの定義の exemptions。払い出したサブスクリプションだけ）、部品を切り替えたあとに
パイプラインでは片付かないもの（followups.py）。

定期ジョブ（`python -m alzportal notify`）が、設定の頻度で動かす。基盤管理者は、画面からも動かせる。

- お知らせ: サブスクリプションごとに、最新の 1 件をテーブルに置く（`notice`、行の名前は
  サブスクリプション ID）。前回から増えた項目に印を付け、先に並べる
- スコアの推移: 実行のたびに、その日のセキュアスコアを残す（`score-<サブスクリプション ID>`、
  行の名前は日付）。Azure は、過去のスコアを返さない
- メール: 設定でオンのときだけ。宛先ごとに 1 通にまとめる。項目が 0 件の宛先には送らない
- 実行の記録: 始めたときに書き、終わったら結果を書き足す（`notify`。新しい順に読める）

宛先は、払い出したサブスクリプションでは払い出しの定義の owner、ほかのサブスクリプションでは
セキュリティ連絡先（config/settings.yaml の contacts.security）。

実行とメールは、基盤の言語（日本語）。お知らせの項目には、言語ごとの名前（`titles`）も置き、
画面では読む人の言語で出す（ADR-0048）。`titles` のない、前からある項目は、日本語のまま出す。
"""

from __future__ import annotations

import html
import json
import logging
import secrets
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from alzkit import exemptions
from alzkit.config import Platform
from alzportal import i18n
from alzportal.auth import Principal
from alzportal.directory import Directory, LandingZones, Subscription
from alzportal.followups import BACKUP_KEY, Followups
from alzportal.i18n import t
from alzportal.mail import Mail, MailError, Message
from alzportal.posture import Posture
from alzportal.records import Records

log = logging.getLogger("alzportal.notices")

NOTICE = "notice"
RUN = "notify"
SCORE = "score-"
# 基盤管理者が画面から始めた実行の、頼み（行は 1 つ）。ジョブは、これを読んで「手動」と記録する。
REQUEST = ("notify-request", "next")
# スコアの推移として返す数。週 1 回なら半年、毎日なら 1 か月と少し。
HISTORY = 26
# 1 回の実行で、メールを送り続けてよい時間（秒）。ジョブの制限時間（stacks/portal の
# replicaTimeout）より短くする。
SENDING_BUDGET = 3 * 3600
# この時間を過ぎても終わっていない実行は、途中で止まったものとして扱う（秒）。
STALE = 4 * 3600
# 画面から頼んでから、ジョブが動き出して、実行の記録を書くまでにかかる時間の上限（秒）。
# ふつうは 1 分ほど。この間は、実行の記録がまだないので、頼みの記録で、二重の開始を断る。
STARTING = 10 * 60
# 期限のある適用除外を先に（過ぎると、ポリシーがまた効き、デプロイが拒否されうる）。
# 切り替えたあとの後片付けは、その次（費用がかかり続けるか、ログが届いていない）。
_KIND_ORDER = {"exemption": 0, "followup": 1, "security": 2, "policy": 3}
# 行の名前（RowKey）は、新しいものほど小さくする（records.py と同じ）。
_END_OF_TIME = 10**13


class StillRunning(Exception):
    """前の実行が、まだ終わっていない。"""


class Notices:
    def __init__(
        self,
        platform: Platform,
        directory: Directory,
        posture: Posture,
        records: Records,
        landing_zones: LandingZones,
        *,
        portal_url: str,
        mail: Mail | None = None,
        followups: Followups | None = None,
        start: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._platform = platform
        self._directory = directory
        self._posture = posture
        self._records = records
        self._landing_zones = landing_zones
        self._portal_url = portal_url
        self.mail = mail
        self._followups = followups
        self._start = start
        self._clock = clock

    # --- 実行 -----------------------------------------------------------------

    def start(self, principal: Principal) -> None:
        """基盤管理者が、画面から実行を始める。ジョブを起動する（見本では、その場で実行する）。

        前の実行が終わっていなければ、`StillRunning`（同じメールが 2 通届かないように）。
        """
        if any(run["state"] == "running" for run in self.runs(1)):
            raise StillRunning(
                t("前の実行が、まだ終わっていません。", "The last run has not finished yet.")
            )
        if self._start is not None and self._asked():
            raise StillRunning(
                t(
                    "実行を、始めているところです。少し待ってください。",
                    "The run is being started. Wait a moment.",
                )
            )
        self._records.add_event(principal, "notify")
        if self._start is None:
            self.run("manual", principal.name)
            return
        self._records.put(*REQUEST, {"At": _iso(self._clock()), "Who": principal.name})
        try:
            self._start()
        except Exception:
            # 起動できなかった。頼みを残すと、しばらく始め直せず、次の定期の実行が手動と記録される。
            self._records.merge(*REQUEST, {"Taken": True})
            raise

    def _asked(self) -> bool:
        """画面からの頼みを、ジョブがまだ受け取っていないか（起動している途中）。"""
        request = self._records.get(*REQUEST)
        if not request or request.get("Taken"):
            return False
        return self._clock() - datetime.fromisoformat(request["At"]).timestamp() < STARTING

    def run(self, trigger: str = "schedule", who: str = "") -> dict[str, Any]:
        """リスクの高い項目を集め、お知らせとスコアを書き、設定でオンならメールを送る。

        定期ジョブからの実行（`schedule`）は、画面からの頼みが残っていれば、手動として記録する。
        画面から始めた実行（見本）も、定期ジョブと同じく、基盤の言語（日本語）で動く。
        """
        started = self._clock()
        if trigger == "schedule":
            trigger, who = self._take_request(started, who)
        key = f"{_END_OF_TIME - int(started * 1000):013d}-{secrets.token_hex(4)}"
        self._records.put(
            RUN, key, {"At": _iso(started), "Trigger": trigger, "Who": who, "State": "running"}
        )
        try:
            with i18n.using(i18n.DEFAULT):
                result = self._run(started)
        except Exception as error:
            log.exception("定期通知に失敗しました")
            self._records.merge(RUN, key, {"State": "failed", "Error": type(error).__name__})
            raise
        self._records.merge(RUN, key, {"State": "done", **result})
        return result

    def _take_request(self, now: float, who: str) -> tuple[str, str]:
        request = self._records.get(*REQUEST)
        if not request or request.get("Taken"):
            return "schedule", who
        self._records.merge(*REQUEST, {"Taken": True})
        # ジョブが起動できずに残った、古い頼みは数えない。
        if now - datetime.fromisoformat(request["At"]).timestamp() > STALE:
            return "schedule", who
        return "manual", request["Who"]

    def _run(self, started: float) -> dict[str, Any]:
        settings = self._platform.notifications
        # 基盤がない間は、何もしない（推奨事項もポリシーの状態も、基盤のものがない）。
        if not self._directory.deployed():
            return {"Subscriptions": 0, "Notified": 0, "Items": 0, "Mail": False, "Sent": 0}
        subscriptions = self._directory.all()
        risks = self._posture.risks(settings.policies)
        followups = self._followups.found() if self._followups else {}
        scores = self._posture.summary()
        today = _iso(started)[:10]
        due = self._due(date.fromisoformat(today))

        notices: list[tuple[Subscription, list[dict[str, Any]]]] = []
        for subscription in subscriptions:
            found = [*followups.get(subscription.id, []), *risks.get(subscription.id, [])]
            if subscription.kind == "landing-zone":
                found = [*due.get(subscription.landing_zone, []), *found]
            items = self._mark_new(subscription.id, found)
            self._records.put(
                NOTICE,
                subscription.id,
                {
                    "At": _iso(started),
                    "Items": json.dumps(items, ensure_ascii=False),
                    "Total": len(items),
                    "New": sum(item["new"] for item in items),
                },
            )
            score = scores.get(subscription.id, {}).get("score")
            if score is not None:
                self._records.put(f"{SCORE}{subscription.id}", today, {"Score": score})
            if items:
                notices.append((subscription, items))

        sent, failed = 0, []
        if self.mail is not None:
            by_address: dict[str, list[tuple[Subscription, list[dict[str, Any]]]]] = defaultdict(
                list
            )
            for subscription, items in notices:
                for address in self._recipients(subscription):
                    by_address[address].append((subscription, items))
            deadline = time.monotonic() + SENDING_BUDGET
            for address, entries in sorted(by_address.items()):
                try:
                    self.mail.send(self._compose(address, entries, today), deadline=deadline)
                    sent += 1
                except MailError as error:
                    log.warning("お知らせのメールを送れませんでした: %s", error)
                    failed.append(address)
        return {
            "Subscriptions": len(subscriptions),
            "Notified": len(notices),
            "Items": sum(len(items) for _, items in notices),
            "Mail": self.mail is not None,
            "Sent": sent,
            "Failed": ", ".join(failed),
        }

    def _due(self, on: date) -> dict[str, list[dict[str, Any]]]:
        """期限まで 30 日以内か、期限を過ぎた適用除外。払い出しの名前ごと、期限の早い順。"""
        found: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in exemptions.due(self._landing_zones(), on):
            found[item.landing_zone].append(
                {
                    "kind": "exemption",
                    "key": f"exemption:{item.name}",
                    "title": item.name,
                    "total": 0,
                    "expires": item.expires.isoformat(),
                    "days_left": item.days_left,
                }
            )
        return found

    def _mark_new(self, subscription_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """前回のお知らせになかった項目に印を付け、先に並べる。"""
        before = self._records.get(NOTICE, subscription_id)
        known = {item["key"] for item in json.loads(before["Items"])} if before else set()
        marked = [{**item, "new": item["key"] not in known} for item in items]
        return sorted(
            marked,
            key=lambda item: (not item["new"], _KIND_ORDER[item["kind"]], -item["total"]),
        )

    def _recipients(self, subscription: Subscription) -> list[str]:
        if subscription.kind == "landing-zone":
            owner = self._landing_zones().get(subscription.landing_zone, {}).get("owner")
            return [owner] if owner else []
        return list(self._platform.contacts.get("security", []))

    def test_mail(self, principal: Principal, to: str) -> str:
        """設定を確かめるためのメールを 1 通送る。受け付けた番号を返す。"""
        if self.mail is None:
            raise MailError(
                t("メールの送信は、設定でオフになっています。", "Sending mail is turned off.")
            )
        self._records.add_event(principal, "test-mail")
        # 画面で待たせるのは、1 分まで。
        return self.mail.send(self._test_message(to), deadline=time.monotonic() + 60)

    def _test_message(self, to: str) -> Message:
        """試しのメール。定期通知のメールと同じく、基盤の言語（日本語）で書く。"""
        name = self._platform.root_display_name
        text = (
            f"{name} のポータルからの、試しのメールです。\n"
            "このメールが届いていれば、定期通知をメールで受け取れます。\n\n"
            f"ポータル: {self._portal_url}\n\n"
            "このメールは送信専用です。返信しても届きません。\n"
        )
        return Message(to, f"【{name}】試しのメール", text, _html(text))

    def _compose(
        self,
        address: str,
        entries: list[tuple[Subscription, list[dict[str, Any]]]],
        today: str,
    ) -> Message:
        name = self._platform.root_display_name
        total = sum(len(items) for _, items in entries)
        new = sum(item["new"] for _, items in entries for item in items)
        lines = [
            f"{name} のポータルからのお知らせです（{today} 時点）。",
            "担当のサブスクリプションに、リスクの高い項目があります。",
            "",
        ]
        for subscription, items in entries:
            lines.append(f"■ {subscription.display_name}（{len(items)} 件）")
            for item in items:
                mark = "［新］" if item["new"] else ""
                lines.append(f"  ・{mark}{_describe(item)}")
            lines.append(f"  対策の手順: {self._portal_url}/subscriptions/{subscription.id}")
            lines.append("")
        lines.append(
            "対策の手順は、ポータルのサブスクリプションの画面（セキュリティ、準拠）にあります。"
        )
        if any(item["kind"] == "exemption" for _, items in entries for item in items):
            lines.append(
                "適用除外を続けるなら期限を延ばす申請を、やめるなら外す申請を、"
                "ポータルの申請（払い出しの変更）から出してください。"
            )
        keys = {item["key"] for _, items in entries for item in items}
        if BACKUP_KEY in keys:
            lines.append(
                "残ったバックアップが要らなければ、Azure ポータルで、バックアップを止めてから"
                "データとコンテナーを消してください。消したデータは戻せません。"
            )
        lines += [
            "このメールは送信専用です。返信しても届きません。",
        ]
        text = "\n".join(lines) + "\n"
        subject = f"【{name}】リスクの高い項目が {total} 件あります" + (
            f"（新しいもの {new} 件）" if new else ""
        )
        return Message(address, subject, text, _html(text))

    # --- 読み取り ---------------------------------------------------------------

    def for_principal(self, principal: Principal) -> dict[str, Any]:
        """この人が見られるサブスクリプションのお知らせ。項目のあるものだけ、新しい項目の多い順。

        項目の名前は、画面の言語。
        """
        rows = {row["RowKey"]: row for row in self._records.rows(NOTICE)}
        notices = []
        for subscription in self._directory.visible_to(principal):
            row = rows.get(subscription.id)
            if row is None or not row["Total"]:
                continue
            notices.append(
                {
                    "subscription_id": subscription.id,
                    "display_name": subscription.display_name,
                    "at": row["At"],
                    "new": row["New"],
                    "items": [_in_language(item) for item in json.loads(row["Items"])],
                }
            )
        notices.sort(key=lambda notice: (-notice["new"], -len(notice["items"])))
        checked = max((row["At"] for row in rows.values()), default=None)
        return {"checked_at": checked, "notices": notices}

    def history(self, subscription_id: str) -> list[dict[str, Any]]:
        """セキュアスコア（%）の推移。古い順に、新しいものから `HISTORY` 件まで。"""
        rows = self._records.rows(f"{SCORE}{subscription_id}")
        return [{"date": row["RowKey"], "score": row["Score"]} for row in rows[-HISTORY:]]

    def runs(self, limit: int = 10) -> list[dict[str, Any]]:
        """実行の記録。新しい順。"""
        found = []
        for row in self._records.rows(RUN, limit):
            state = row["State"]
            started = datetime.fromisoformat(row["At"]).timestamp()
            if state == "running" and self._clock() - started > STALE:
                state = "stopped"
            found.append(
                {
                    "at": row["At"],
                    "trigger": row["Trigger"],
                    "who": row.get("Who", ""),
                    "state": state,
                    "subscriptions": row.get("Subscriptions"),
                    "notified": row.get("Notified"),
                    "items": row.get("Items"),
                    "mail": row.get("Mail"),
                    "sent": row.get("Sent"),
                    "failed": row.get("Failed", ""),
                    "error": row.get("Error", ""),
                }
            )
        return found

    def settings(self) -> dict[str, Any]:
        settings = self._platform.notifications
        return {
            "frequency": settings.frequency,
            "policies": list(settings.policies),
            "email": settings.email,
            # 設定でオンでも、送信の窓口がまだできていなければ、送れない。
            "sender": self.mail.sender if self.mail else None,
        }


def _in_language(item: dict[str, Any]) -> dict[str, Any]:
    """お知らせの項目を、画面の言語にする。言語ごとの名前のない項目は、置いたときの名前のまま。"""
    shown = {key: value for key, value in item.items() if key != "titles"}
    shown["title"] = (item.get("titles") or {}).get(i18n.current()) or item["title"]
    return shown


def _describe(item: dict[str, Any]) -> str:
    """メールの 1 行。"""
    if item["kind"] == "exemption":
        left = item["days_left"]
        when = "過ぎています" if left < 0 else f"あと {left} 日"
        return f"適用除外: {item['title']}（期限 {item['expires']}、{when}）"
    if item["kind"] == "followup":
        if item["key"] == BACKUP_KEY:
            return f"後片付け: {item['title']}（Recovery Services コンテナー {item['total']} 個）"
        return f"後片付け: {item['title']}"
    kind = "セキュリティ" if item["kind"] == "security" else "ポリシー"
    return f"{kind}: {item['title']}（リソース {item['total']} 件）"


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds")


def _html(text: str) -> str:
    """本文（文字だけ）を、そのまま読める HTML にする。"""
    body = html.escape(text).replace("\n", "<br>\n")
    return f'<div style="font-family:sans-serif;font-size:14px;line-height:1.7">{body}</div>'
