"""メールの送信（Azure Communication Services）。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from alzportal import i18n
from alzportal.demo_azure import DemoCredential
from alzportal.mail import MAIL_API, MAIL_SCOPE, Mail, MailError, Message

pytestmark = pytest.mark.req("FR-PRT-17")

ENDPOINT = "https://acs-alz-portal.japan.communication.azure.com"
SENDER = "DoNotReply@0000.azurecomm.net"
MESSAGE = Message("sato@example.com", "件名", "本文", "<p>本文</p>")


class Clock:
    """止まった時計。待つと、その分だけ進む。"""

    def __init__(self) -> None:
        self.now = 1000.0
        self.waits: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


class Scopes:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def get_token(self, *scopes: str) -> Any:
        self.asked += scopes
        return DemoCredential().get_token(*scopes)


def _mail(answers: list[httpx.Response], sent: list[httpx.Request], clock: Clock) -> Mail:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return answers.pop(0)

    return Mail(
        ENDPOINT,
        SENDER,
        DemoCredential(),
        transport=httpx.MockTransport(handle),
        sleep=clock.sleep,
        clock=lambda: clock.now,
    )


def test_message_is_sent_from_the_managed_domain_without_tracking() -> None:
    sent: list[httpx.Request] = []
    scopes = Scopes()
    mail = Mail(
        ENDPOINT,
        SENDER,
        scopes,
        transport=httpx.MockTransport(
            lambda request: sent.append(request) or httpx.Response(202, json={"id": "op-1"})
        ),
    )

    assert mail.send(MESSAGE) == "op-1"

    (request,) = sent
    assert str(request.url) == f"{ENDPOINT}/emails:send?api-version={MAIL_API}"
    assert request.headers["Authorization"].startswith("Bearer ")
    assert request.headers["Operation-Id"]
    assert scopes.asked == [MAIL_SCOPE]
    assert json.loads(request.content) == {
        "senderAddress": SENDER,
        "recipients": {"to": [{"address": "sato@example.com"}]},
        "content": {"subject": "件名", "plainText": "本文", "html": "<p>本文</p>"},
        "userEngagementTrackingDisabled": True,
    }


def test_messages_are_spaced_to_stay_under_five_a_minute() -> None:
    clock, sent = Clock(), []
    mail = _mail([httpx.Response(202, json={"id": str(n)}) for n in range(3)], sent, clock)

    for _ in range(3):
        mail.send(MESSAGE)

    assert clock.waits == [13.0, 13.0]
    assert len(sent) == 3


def test_limit_is_waited_out_and_the_same_message_is_sent_again() -> None:
    clock, sent = Clock(), []
    mail = _mail(
        [
            httpx.Response(429, headers={"retry-after": "120"}),
            httpx.Response(202, json={"id": "op-2"}),
        ],
        sent,
        clock,
    )

    assert mail.send(MESSAGE) == "op-2"

    assert clock.waits == [120.0]
    # 同じ番号で送り直す。Azure が先の 1 通を受け付けていても、2 通にならない。
    assert sent[0].headers["Operation-Id"] == sent[1].headers["Operation-Id"]


def test_limit_past_the_deadline_is_an_error() -> None:
    clock, sent = Clock(), []
    mail = _mail([httpx.Response(429, headers={"retry-after": "3600"})], sent, clock)

    with pytest.raises(MailError, match="上限"):
        mail.send(MESSAGE, deadline=clock.now + 60)

    assert clock.waits == []


def test_limit_without_a_deadline_gives_up_after_a_few_tries() -> None:
    """期限のない送信が、上限に当たり続けても、終わる。待ち時間が日時で返っても、落ちない。"""
    clock, sent = Clock(), []
    date = {"retry-after": "Wed, 23 Dec 2026 00:00:00 GMT"}
    mail = _mail([httpx.Response(429, headers=date) for _ in range(10)], sent, clock)

    with pytest.raises(MailError, match="上限"):
        mail.send(MESSAGE)

    assert len(sent) == 5
    assert set(clock.waits) == {60.0}


def test_a_service_that_cannot_be_reached_is_a_mail_error() -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    mail = Mail(ENDPOINT, SENDER, DemoCredential(), transport=httpx.MockTransport(unreachable))

    with pytest.raises(MailError, match="つなげませんでした"):
        mail.send(MESSAGE)


def test_failure_names_the_status_and_the_code_but_not_the_recipient() -> None:
    clock, sent = Clock(), []
    refused = httpx.Response(403, json={"error": {"code": "Forbidden", "message": "x@y"}})
    mail = _mail([refused, httpx.Response(500, text="oops")], sent, clock)

    with pytest.raises(MailError) as first:
        mail.send(MESSAGE)
    with pytest.raises(MailError) as second:
        mail.send(MESSAGE)

    assert str(first.value) == "メールを送れませんでした（403 Forbidden）"
    assert str(second.value) == "メールを送れませんでした（500）"
    assert "sato@example.com" not in str(first.value)


def test_failure_is_told_in_the_language_of_the_screen() -> None:
    clock, sent = Clock(), []
    refused = httpx.Response(403, json={"error": {"code": "Forbidden"}})
    mail = _mail([refused, httpx.Response(429, headers={"retry-after": "3600"})], sent, clock)

    with i18n.using("en"):
        with pytest.raises(MailError) as failed:
            mail.send(MESSAGE)
        with pytest.raises(MailError, match="limit"):
            mail.send(MESSAGE, deadline=clock.now + 60)

    assert str(failed.value) == "Could not send the email (403 Forbidden)"
