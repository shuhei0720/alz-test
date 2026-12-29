"""エージェントとの相談。どのプロジェクトで聞くかを決め、Foundry に聞き、記録に残す。

- 構成の相談と問い合わせ: 利用者が見られる払い出しのサブスクリプションを選ぶと、その払い出しの
  プロジェクト（`lz-<払い出しの名前>`。ID は、そのサブスクリプションの閲覧者）で聞く。選ばなければ、
  共通のプロジェクト（`shared`。ID にロールがなく、Azure の資源を読めない）で聞く（FR-AGT-10）。
- 調査: 基盤管理者だけ。基盤管理者のプロジェクト（`admin`）で聞く（FR-AGT-07）。

記録の区切りは records.py にある。使える量の上限は usage.py にある。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from alzkit import naming
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Agents as AgentSettings
from alzkit.config import Platform
from alzkit.seed_resources import COGNITIVE_SERVICES_API
from alzportal import i18n
from alzportal.agents import usage
from alzportal.agents.definitions import (
    ANSWERING,
    CONSULT,
    INVESTIGATE,
    KINDS,
    answer_language,
    definition,
    title,
)
from alzportal.agents.foundry import Answer, Blocked, Foundry, FoundryError, Usage
from alzportal.agents.tools import Asker, Tools, draft
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.directory import Directory, Subscription
from alzportal.forms import Invalid
from alzportal.i18n import t
from alzportal.records import Records, newest_first
from alzportal.request_states import Refused

log = logging.getLogger("alzportal")

HISTORY = "agent-history"
CONVERSATION = "agent-conversation"
USAGE = "agent-usage"
LEDGER = "agent-ledger"
PROPOSAL = "agent-proposal"
FEEDBACK = "agent-feedback"
HEAD = "0000"
_SYSTEM = {"PartitionKey", "RowKey", "Timestamp"}
"""テーブルが付ける欄。読んだ行を書き戻すときは、外す。"""

MAX_QUESTION = 4000
"""1 回の質問の文字数の上限。"""
MAX_TURNS = 30
"""1 つの相談で聞ける回数。長い相談は、前の内容を毎回読み直すので、費用が増える。"""
KEPT_DAYS = 60
"""Foundry が応答を残す日数。過ぎた相談は、続けられない（前の応答をたどれない）。"""
MAX_ANSWER = 30_000
"""記録に残す答えの文字数の上限（テーブルの 1 つの欄に入るのは 32,000 文字まで）。"""
RATINGS = ("good", "bad")
RECENT = 20
"""利用状況に出す、最近の相談の数（基盤管理者が、全員の相談を読む入り口）。"""
JST = timezone(timedelta(hours=9), "JST")
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
"""英語の月の名前（strftime の %B は、動かす環境のロケールで変わる）。"""


def blocked_text() -> str:
    """コンテンツフィルターが止めた質問の、答えの代わりに出す文。"""
    return t(
        "この質問には答えられませんでした。安全のための仕組み（コンテンツフィルター）が、"
        "質問か、調べた内容に、エージェントへの指示を書き換えようとする文などを見つけて止めました。"
        "書き方を変えて、もう一度聞いてください。",
        "This question could not be answered. A safety mechanism (the content filter) found text"
        " in the question, or in what was looked up, that tries to rewrite the agent's"
        " instructions, and stopped it. Rephrase the question and ask again.",
    )


class NotFound(Exception):
    """相談、推奨の構成、サブスクリプションが見つからない（見られない）。"""


class Forbidden(Exception):
    """この人には使えない。"""


class Limited(Exception):
    """使える量の枠を使い切った。"""

    def __init__(self, window: usage.Window) -> None:
        resets = window.resets.astimezone(JST) if window.resets else None
        if resets:
            english = f"on {MONTHS[resets.month - 1]} {resets.day} at {resets:%H:%M} JST"
            when = t(f"{resets:%m 月 %d 日 %H:%M}", english)
        else:
            when = t("しばらく後", "later")
        if window.key == "weekly":
            name = t("週の枠", "weekly")
        else:
            name = t(f"{window.hours} 時間の枠", f"{window.hours}-hour")
        super().__init__(
            t(
                f"エージェントを使える量（{name}）を使い切りました。{when}に戻ります。"
                "急ぎのときは、申請の「問い合わせ」で、基盤管理者に聞いてください。",
                f"You have used up your {name} allowance for the agents. It resets {when}."
                " If it is urgent, send a question to the platform administrators from Requests.",
            )
        )
        self.window = window


class Agents:
    def __init__(
        self,
        platform: Platform,
        settings: AgentSettings,
        *,
        directory: Directory,
        tools: Tools,
        foundry: Foundry,
        records: Records,
        arm: ArmClient,
        evaluation: Callable[[], dict[str, Any]] = lambda: {"state": "none", "result": None},
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._platform = platform
        self._settings = settings
        self._prices = {model.name: model.price for model in settings.models}
        self._directory = directory
        self._tools = tools
        self._foundry = foundry
        self._records = records
        self._arm = arm
        self._evaluation = evaluation
        self._clock = clock
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        self._models = TtlCache(6 * 3600)

    # --- 使える量 -----------------------------------------------------------

    def usage(self, principal: Principal) -> dict[str, Any]:
        """2 つの枠の、使った割合と、戻る時刻。基盤管理者には上限がない（`limited` が偽）。"""
        current = self._windows(principal, self._now())
        return {
            "limited": not principal.admin,
            "warn": usage.WARN,
            "windows": [window.described() for window in current],
        }

    def _windows(self, principal: Principal, now: datetime) -> list[usage.Window]:
        row = self._records.get(USAGE, principal.object_id)
        return usage.windows(row, self._platform.agent_limits, now)

    # --- 相談 ---------------------------------------------------------------

    def conversations(self, principal: Principal, kind: str) -> list[dict[str, Any]]:
        """この人の相談。新しい順に 50 件。"""
        self._allowed(principal, kind)
        rows = self._records.rows(_history(kind, principal), limit=50)
        return [
            {
                "id": row["RowKey"],
                "agent": kind,
                "title": row["Title"],
                "subscription": _subscription_of(row),
                "at": row["At"],
                "updated": row["Updated"],
                "turns": row["Turns"],
            }
            for row in rows
        ]

    def start(
        self, principal: Principal, kind: str, subscription_id: str, question: str
    ) -> dict[str, Any]:
        """新しい相談を始めて、最初の質問に答える。"""
        self._allowed(principal, kind)
        question = _question(question)
        subscription = None
        if subscription_id and kind != INVESTIGATE:
            subscription = self._subscription(principal, subscription_id)
        project = (
            naming.ADMIN_PROJECT
            if kind == INVESTIGATE
            else naming.agent_project(subscription.landing_zone if subscription else None)
        )
        now = self._clock()
        conversation_id = newest_first(now)
        head = {
            "WhoId": principal.object_id,
            "Who": principal.name,
            "Agent": kind,
            "Project": project,
            "SubscriptionId": subscription.id if subscription else "",
            "LandingZone": subscription.landing_zone if subscription else "",
            "DisplayName": subscription.display_name if subscription else "",
            "Title": question.splitlines()[0][:80],
            "At": _iso(now),
            "Response": "",
            "Turns": 0,
        }
        with self._one_at_a_time(principal):
            response = self._turn(principal, conversation_id, head, subscription, question)
        return self.conversation(principal, conversation_id) | {"answered": response}

    def ask(self, principal: Principal, conversation_id: str, question: str) -> dict[str, Any]:
        """相談の続きを聞く。聞けるのは、相談を始めた本人だけ。"""
        head = self._head(principal, conversation_id)
        if head["WhoId"] != principal.object_id:
            raise Forbidden(
                t(
                    "ほかの人の相談には、質問できません。",
                    "You cannot ask questions in someone else's conversation.",
                )
            )
        question = _question(question)
        if head["Turns"] >= MAX_TURNS:
            raise Refused(
                t(
                    "この相談は長くなったので、続けられません。新しい相談を始めてください。",
                    "This conversation has become too long to continue. Start a new one.",
                )
            )
        if _expired(head, self._clock()):
            raise Refused(
                t(
                    f"この相談は、{KEPT_DAYS} 日たったので続けられません。"
                    "新しい相談を始めてください。",
                    f"This conversation cannot be continued because {KEPT_DAYS} days have"
                    " passed. Start a new one.",
                )
            )
        subscription = None
        if head["SubscriptionId"]:
            # 権限を外されたサブスクリプションの相談は、続けられない。
            subscription = self._subscription(principal, head["SubscriptionId"])
        with self._one_at_a_time(principal):
            response = self._turn(principal, conversation_id, head, subscription, question)
        return self.conversation(principal, conversation_id) | {"answered": response}

    def conversation(self, principal: Principal, conversation_id: str) -> dict[str, Any]:
        """相談の中身。本人と基盤管理者が読める。"""
        rows = self._rows(conversation_id)
        head = rows.get(HEAD)
        if head is None or not _readable(principal, head):
            raise NotFound(t("相談が見つかりません", "Conversation not found"))
        mine = head["WhoId"] == principal.object_id
        turns = [self._described(row) for key, row in sorted(rows.items()) if key != HEAD]
        return {
            "id": conversation_id,
            "agent": head["Agent"],
            "title": head["Title"],
            "subscription": _subscription_of(head),
            "at": head["At"],
            "mine": mine,
            "who": "" if mine else head["Who"],
            "turns": turns,
            "can_continue": mine
            and head["Turns"] < MAX_TURNS
            and not _expired(head, self._clock()),
        }

    def feedback(
        self, principal: Principal, conversation_id: str, number: int, rating: str
    ) -> dict[str, Any]:
        """回答に、役に立ったか（good）、立たなかったか（bad）を付ける。本人だけ。"""
        if rating not in RATINGS:
            message = t("good か bad を選んでください", "Choose good or bad")
            raise Invalid([{"location": "/rating", "message": message}])
        head = self._head(principal, conversation_id)
        if head["WhoId"] != principal.object_id:
            raise Forbidden(
                t(
                    "評価を付けられるのは、相談した本人だけです。",
                    "Only the person who asked can rate the answers.",
                )
            )
        key = f"{number:04d}"
        turn = self._records.get(_conversation(conversation_id), key) if number > 0 else None
        if turn is None:
            raise NotFound(t("回答が見つかりません", "Answer not found"))
        self._records.merge(_conversation(conversation_id), key, {"Feedback": rating})
        self._records.put(
            FEEDBACK,
            f"{conversation_id}-{key}",
            {
                "Agent": head["Agent"],
                "Rating": rating,
                "WhoId": principal.object_id,
                "Who": principal.name,
                "Question": turn["Question"][:200],
                "At": _iso(self._clock()),
            },
        )
        return {"number": number, "feedback": rating}

    def proposal(self, principal: Principal, proposal_id: str) -> dict[str, Any]:
        """推奨の構成と、払い出しの申請の下書き。本人と基盤管理者が読める。"""
        row = self._records.get(PROPOSAL, proposal_id) if _key(proposal_id) else None
        if row is None or not _readable(principal, row):
            raise NotFound(t("推奨の構成が見つかりません", "Recommended configuration not found"))
        content = json.loads(row["Content"])
        return {
            "id": proposal_id,
            "conversation": row["Conversation"],
            "at": row["At"],
            **content,
            "draft": draft(content),
        }

    # --- 1 回の質問 ---------------------------------------------------------

    def _turn(
        self,
        principal: Principal,
        conversation_id: str,
        head: dict[str, Any],
        subscription: Subscription | None,
        question: str,
    ) -> int:
        """質問に答え、記録に残す。何回目の回答かを返す。"""
        kind, project = head["Agent"], head["Project"]
        asked = self._clock()
        current = self._windows(principal, _datetime(asked))
        blocking = usage.blocking(current)
        if blocking and not principal.admin:
            raise Limited(blocking)
        model = self._settings.agents[kind]
        found = definition(
            kind, model, self._tools.functions(), subscription=subscription is not None
        )
        version = self._foundry.version(project, found.name, found.body, found.digest)
        number = int(head["Turns"]) + 1
        proposals: list[str] = []
        asker = Asker(
            principal,
            subscription,
            propose=lambda content: self._propose(
                principal, conversation_id, number, content, proposals
            ),
        )
        reference = {"type": "agent_reference", "name": found.name, "version": version}
        context = self._context(principal, subscription, asked)
        blocked = False
        try:
            answer = self._foundry.answer(
                project,
                reference,
                [
                    {"type": "message", "role": "developer", "content": context},
                    {"type": "message", "role": "user", "content": question},
                ],
                previous=head["Response"] or None,
                run=lambda name, arguments: self._tools.run(asker, name, arguments),
                max_tool_calls=self._settings.max_tool_calls,
                max_output_tokens=self._settings.max_output_tokens,
                # 調べ過ぎて上限に掛かっても、推奨の構成は出せるようにする。
                uncounted=ANSWERING,
                # 相談は、推奨の構成を出すのが仕事。上限に掛かったら、指名して出させる。
                closing="submit_proposal" if kind == CONSULT else "",
            )
        except Blocked as error:
            log.warning("エージェントの質問を、コンテンツフィルターが止めた: %s", conversation_id)
            blocked = True
            answer = Answer(blocked_text(), head["Response"], error.usage, ())
        except FoundryError as error:
            self._count(principal, conversation_id, head, model, error.usage, asked, current)
            raise
        yen = self._count(principal, conversation_id, head, model, answer.usage, asked, current)
        self._save(
            conversation_id,
            head,
            number,
            question,
            answer,
            {
                "Model": model,
                "Version": version,
                "Yen": yen,
                "Seconds": round(self._clock() - asked, 1),
                "Blocked": blocked,
                "Proposal": proposals[-1] if proposals else "",
            },
        )
        return number

    def _context(self, principal: Principal, subscription: Subscription | None, now: float) -> str:
        """ポータルが、質問に添える情報。利用者は書き換えられない（利用者の質問とは別に送る）。

        モデルへの文なので、指示文と同じ日本語で書く。答える言語は、この質問をした画面の言語
        （質問ごとに決める。相談の途中で変わってもよい）。
        """
        today = _datetime(now).astimezone(JST)
        lines = [
            "ポータルから:",
            f"- 質問した人: {'基盤管理者' if principal.admin else '利用者'}",
            f"- 今日: {today:%Y-%m-%d}（日本時間 {today:%H:%M}）",
            answer_language(i18n.current()),
        ]
        if subscription:
            lines.append(
                f"- 選んだサブスクリプション: {subscription.display_name}"
                f"（ID {subscription.id}、払い出しの名前 {subscription.landing_zone}、"
                f"管理グループ {subscription.management_group}）。"
                "Azure のツールで読めるのは、このサブスクリプションだけ"
            )
        return "\n".join(lines)

    def _propose(
        self,
        principal: Principal,
        conversation_id: str,
        number: int,
        content: dict[str, Any],
        proposals: list[str],
    ) -> str:
        proposal_id = newest_first(self._clock())
        self._records.add(
            PROPOSAL,
            proposal_id,
            {
                "WhoId": principal.object_id,
                "Who": principal.name,
                "Conversation": conversation_id,
                "Turn": number,
                "At": _iso(self._clock()),
                "Content": json.dumps(content, ensure_ascii=False),
            },
        )
        proposals.append(proposal_id)
        return proposal_id

    def _count(
        self,
        principal: Principal,
        conversation_id: str,
        head: dict[str, Any],
        model: str,
        used: Usage,
        asked: float,
        current: list[usage.Window],
    ) -> float:
        """使った量を、枠と利用状況に足す。円を返す。"""
        yen = self._prices[model].yen(
            used.input_tokens, used.cached_tokens, used.cache_write_tokens, used.output_tokens
        )
        if used == Usage():
            return 0.0
        fields = usage.added(current, yen, _datetime(asked))
        self._records.put(
            USAGE,
            principal.object_id,
            {"Who": principal.name, "Admin": principal.admin, **fields},
        )
        self._records.add(
            f"{LEDGER}-{_datetime(asked):%Y%m}",
            newest_first(asked),
            {
                "WhoId": principal.object_id,
                "Who": principal.name,
                "Admin": principal.admin,
                "Agent": head["Agent"],
                "Conversation": conversation_id,
                "Title": head["Title"],
                "At": _iso(asked),
                "Model": model,
                **_tokens(used),
                "Yen": float(round(yen, 6)),
            },
        )
        return float(round(yen, 6))

    def _save(
        self,
        conversation_id: str,
        head: dict[str, Any],
        number: int,
        question: str,
        answer: Answer,
        more: dict[str, Any],
    ) -> None:
        partition = _conversation(conversation_id)
        now = _iso(self._clock())
        self._records.put(
            partition,
            f"{number:04d}",
            {
                "At": now,
                "Question": question,
                "Answer": answer.text[:MAX_ANSWER],
                "Tools": json.dumps([asdict(tool) for tool in answer.tools], ensure_ascii=False),
                **_tokens(answer.usage),
                "Feedback": "",
                **more,
            },
        )
        head = {key: value for key, value in head.items() if key not in _SYSTEM}
        head.update({"Response": answer.response_id, "Turns": number, "Updated": now})
        self._records.put(partition, HEAD, head)
        self._records.put(
            _history(head["Agent"], head["WhoId"]),
            conversation_id,
            {
                key: head[key]
                for key in ("Title", "SubscriptionId", "LandingZone", "DisplayName", "At")
            }
            | {"Updated": now, "Turns": number},
        )

    # --- 基盤管理者 ---------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        """今月の利用状況（FR-AGT-12）。エージェントとモデルごと、利用者ごと。評価と、モデルの版。"""
        month = _datetime(self._clock())
        rows = self._records.rows(f"{LEDGER}-{month:%Y%m}")
        by_agent: dict[tuple[str, str], dict[str, Any]] = defaultdict(_zero)
        by_user: dict[str, dict[str, Any]] = defaultdict(_zero)
        for row in rows:
            for item in (by_agent[(row["Agent"], row["Model"])], by_user[row["WhoId"]]):
                item["answers"] += 1
                item["tokens"] += row["InputTokens"] + row["OutputTokens"]
                item["yen"] += row["Yen"]
            by_user[row["WhoId"]].update(name=row["Who"], admin=row["Admin"])
        # 記録は新しい順に並ぶので、相談ごとに最初の行が、最後に質問した時刻。
        recent: dict[str, dict[str, Any]] = {}
        for row in rows:
            if len(recent) == RECENT:
                break
            recent.setdefault(
                row["Conversation"],
                {
                    "conversation": row["Conversation"],
                    "agent": row["Agent"],
                    "title": row["Title"],
                    "who": row["Who"],
                    "at": row["At"],
                },
            )
        feedback = self._records.rows(FEEDBACK, limit=500)
        return {
            "month": f"{month:%Y-%m}",
            "agents": [
                {"agent": agent, "title": title(agent), "model": model, **_rounded(item)}
                for (agent, model), item in sorted(by_agent.items())
            ],
            "users": sorted(
                (_rounded(item) for item in by_user.values()), key=lambda item: -item["yen"]
            ),
            "recent": list(recent.values()),
            "feedback": {
                "good": sum(row["Rating"] == "good" for row in feedback),
                "bad": sum(row["Rating"] == "bad" for row in feedback),
                # 役に立たなかった相談は、評価（tests/agents/）に足す候補にする。
                "bad_recent": [
                    {
                        "conversation": row["RowKey"].rsplit("-", 1)[0],
                        "agent": row["Agent"],
                        "title": title(row["Agent"]),
                        "question": row["Question"],
                        "who": row["Who"],
                        "at": row["At"],
                    }
                    for row in feedback
                    if row["Rating"] == "bad"
                ][:20],
            },
            "models": self.models(),
            # 最後の評価（tests/agents）。質問と答えの本文は入っていない。
            "evaluation": self._evaluation(),
        }

    def models(self) -> list[dict[str, Any]]:
        """使っているモデルの版と、廃止の予定（Foundry が知らせる日）。6 時間覚えておく。"""

        def load() -> dict[tuple[str, str], str]:
            wanted = {(model.name, model.version) for model in self._settings.models}
            found: dict[tuple[str, str], str] = {}
            path = f"{naming.portal(self._platform).foundry_id}/models"
            for item in self._arm.list(path, COGNITIVE_SERVICES_API):
                key = (item.get("name", ""), item.get("version", ""))
                if key in wanted:
                    found[key] = (item.get("deprecation") or {}).get("inference", "")
                    if len(found) == len(wanted):
                        break
            return found

        try:
            retires: dict[tuple[str, str], str] | None = self._models.get("models", load)
        except ArmError as error:
            # 読めなくても、利用状況は出す。廃止の予定は「確かめられない」と出す。
            log.warning("モデルの一覧を読めなかった: %s", error)
            retires = None
        uses: dict[str, list[str]] = defaultdict(list)
        for agent, model in self._settings.agents.items():
            uses[model].append(title(agent))
        uses[self._settings.judge].append(t("評価の採点", "Evaluation grading"))
        return [
            {
                "name": model.name,
                "version": model.version,
                "uses": uses[model.name],
                "retires": (retires or {}).get((model.name, model.version)) or None,
                "known": retires is not None,
            }
            for model in self._settings.models
        ]

    # --- 内部 ---------------------------------------------------------------

    def _allowed(self, principal: Principal, kind: str) -> None:
        if kind not in KINDS:
            raise NotFound(t("このエージェントはありません", "There is no such agent"))
        if kind == INVESTIGATE and not principal.admin:
            raise Forbidden(
                t(
                    "調査のエージェントは、基盤管理者だけが使えます。",
                    "Only platform administrators can use the investigation agent.",
                )
            )

    def _subscription(self, principal: Principal, subscription_id: str) -> Subscription:
        """相談で選べるサブスクリプション。この人が見られる、払い出したもの（閲覧者以上）。"""
        found = self._directory.find(principal, subscription_id)
        if found is None or found.kind != "landing-zone" or not found.landing_zone:
            raise NotFound(t("サブスクリプションが見つかりません", "Subscription not found"))
        return found

    def _head(self, principal: Principal, conversation_id: str) -> dict[str, Any]:
        head = (
            self._records.get(_conversation(conversation_id), HEAD)
            if _key(conversation_id)
            else None
        )
        if head is None or not _readable(principal, head):
            raise NotFound(t("相談が見つかりません", "Conversation not found"))
        return head

    def _rows(self, conversation_id: str) -> dict[str, dict[str, Any]]:
        if not _key(conversation_id):
            return {}
        return {row["RowKey"]: row for row in self._records.rows(_conversation(conversation_id))}

    def _described(self, row: dict[str, Any]) -> dict[str, Any]:
        proposal = None
        if row.get("Proposal"):
            stored = self._records.get(PROPOSAL, row["Proposal"])
            if stored:
                proposal = {"id": row["Proposal"], **json.loads(stored["Content"])}
        blocked = bool(row.get("Blocked"))
        return {
            "number": int(row["RowKey"]),
            "at": row["At"],
            "question": row["Question"],
            # 止めたときの文は、ポータルの文。読む人の言語で出す（記録には、そのときの言語で残る）。
            "answer": blocked_text() if blocked else row["Answer"],
            "tools": json.loads(row["Tools"]),
            "blocked": blocked,
            "proposal": proposal,
            "feedback": row.get("Feedback", ""),
            "yen": row["Yen"],
            "model": row["Model"],
            "seconds": row["Seconds"],
        }

    @contextmanager
    def _one_at_a_time(self, principal: Principal) -> Iterator[None]:
        """1 人が同時に聞けるのは 1 つまで。重ねて聞くと、使える量の確かめを、すり抜けられる。"""
        with self._lock:
            if principal.object_id in self._busy:
                raise Refused(
                    t(
                        "前の質問に答えています。答えが出てから、次の質問をしてください。",
                        "The previous question is still being answered. Ask the next one after"
                        " the answer is ready.",
                    )
                )
            self._busy.add(principal.object_id)
        try:
            yield
        finally:
            with self._lock:
                self._busy.discard(principal.object_id)

    def _now(self) -> datetime:
        return _datetime(self._clock())


def _question(text: str) -> str:
    question = text.strip()
    if not question:
        message = t("質問を書いてください", "Write a question")
        raise Invalid([{"location": "/question", "message": message}])
    if len(question) > MAX_QUESTION:
        message = t(
            f"{MAX_QUESTION:,} 文字までにしてください（いまは {len(question):,} 文字）",
            f"Use at most {MAX_QUESTION:,} characters (now {len(question):,})",
        )
        raise Invalid([{"location": "/question", "message": message}])
    return question


def _readable(principal: Principal, row: dict[str, Any]) -> bool:
    return principal.admin or row["WhoId"] == principal.object_id


def _expired(head: dict[str, Any], now: float) -> bool:
    updated = datetime.fromisoformat(head.get("Updated") or head["At"])
    return _datetime(now) - updated > timedelta(days=KEPT_DAYS - 1)


def _subscription_of(row: dict[str, Any]) -> dict[str, str] | None:
    if not row.get("SubscriptionId"):
        return None
    return {
        "id": row["SubscriptionId"],
        "landing_zone": row["LandingZone"],
        "display_name": row["DisplayName"],
    }


def _history(kind: str, who: Principal | str) -> str:
    object_id = who.object_id if isinstance(who, Principal) else who
    return f"{HISTORY}-{kind}-{object_id}"


def _conversation(conversation_id: str) -> str:
    return f"{CONVERSATION}-{conversation_id}"


def _key(text: str) -> bool:
    """行の名前と、区切りに使える文字だけか（URL から来た ID を、そのまま問い合わせに入れない）。"""
    return (
        bool(text)
        and len(text) <= 64
        and all(c.isascii() and (c.isalnum() or c == "-") for c in text)
    )


def _tokens(used: Usage) -> dict[str, int]:
    return {
        "InputTokens": used.input_tokens,
        "CachedTokens": used.cached_tokens,
        "CacheWriteTokens": used.cache_write_tokens,
        "OutputTokens": used.output_tokens,
    }


def _zero() -> dict[str, Any]:
    return {"answers": 0, "tokens": 0, "yen": 0.0}


def _rounded(item: dict[str, Any]) -> dict[str, Any]:
    return {**item, "yen": round(item["yen"], 1)}


def _datetime(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _iso(seconds: float) -> str:
    return _datetime(seconds).isoformat(timespec="seconds")
