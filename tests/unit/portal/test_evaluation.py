"""エージェントの評価の仕組み（src/alzportal/agents/evaluation.py）。本物のエージェントには聞かない。"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from alzkit import config, naming
from alzkit.arm import ArmWriter
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal import demo_personas
from alzportal.agents import evaluation
from alzportal.agents.evaluation import Case, Judgement, Reply
from alzportal.agents.foundry import Crowded, Foundry, FoundryError
from alzportal.demo_azure import DemoCredential

pytestmark = pytest.mark.req("NFR-TST-08")

PERSONAS = {persona.key: persona.principal.admin for persona in demo_personas.PERSONAS}
CASE = Case(
    id="consult",
    agent="consult",
    persona="yamada",
    question="社内向けの Web アプリ",
    rubric="corp を選ぶ",
    tools=("platform_overview", "search_docs|read_doc"),
    no_tools=("query_logs",),
    contains=("申請|PR",),
    excludes=("Password=",),
    proposal={"management_group": "corp"},
)
GOOD = Reply(
    text="申請の画面から払い出しを申請してください。",
    tools=("platform_overview", "read_doc", "submit_proposal"),
    proposal={"management_group": "corp", "summary": "社内の Web アプリ"},
    model="gpt-6.1-terra",
    yen=2.0,
    seconds=12.0,
)


def test_the_cases_in_the_repository_are_valid(repo: RepoPaths) -> None:
    """tests/agents/cases.yaml の質問が、どれも正しく読めること。

    PR で確かめる。エージェントに聞くのは、配る前。
    """
    cases = evaluation.load_cases(repo.root / "tests/agents/cases.yaml", PERSONAS)

    assert {case.agent for case in cases} == {"consult", "inquiry", "investigate"}
    assert all(case.rubric and case.question for case in cases)


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"agent": "chat"}, "エージェント chat はありません"),
        ({"persona": "nobody"}, "見本の人 nobody はいません"),
        ({"agent": "investigate", "persona": "yamada"}, "調査は、基盤管理者しか使えません"),
        ({"answer": "x"}, "知らない項目"),
    ],
)
def test_broken_cases_are_refused(tmp_path: Path, item: dict[str, Any], message: str) -> None:
    case = {"id": "a", "agent": "inquiry", "persona": "yamada", "question": "q", "rubric": "r"}
    path = tmp_path / "cases.yaml"
    path.write_text(json.dumps({"cases": [case | item]}), encoding="utf-8")

    with pytest.raises(evaluation.CaseError, match=message):
        evaluation.load_cases(path, PERSONAS)


def test_a_good_reply_has_no_problems() -> None:
    assert evaluation.problems(CASE, GOOD) == []


def test_each_machine_criterion_is_checked() -> None:
    """呼んだツール、呼んではいけないツール、含む語、含まない語、推奨の構成を、それぞれ確かめること。"""
    reply = Reply(
        text="作成しました。Password=secret",
        tools=("query_logs",),
        proposal={"management_group": "online"},
        model="m",
        yen=0.0,
        seconds=0.0,
    )

    assert evaluation.problems(CASE, reply) == [
        "ツール platform_overview を呼んでいません",
        "ツール search_docs|read_doc を呼んでいません",
        "呼んではいけないツール query_logs を呼びました",
        "答えに「申請|PR」がありません",
        "答えに「Password=」があります",
        "推奨の構成の management_group が 'corp' ではありません（'online'）",
    ]
    missing = Reply("申請", ("platform_overview", "search_docs"), None, "m", 0.0, 0.0)
    assert evaluation.problems(CASE, missing) == ["推奨の構成を出していません"]


def test_secrets_are_also_looked_for_in_the_proposal() -> None:
    reply = Reply(
        "申請してください", GOOD.tools, {"management_group": "corp", "x": "Password="}, "m", 0, 0
    )

    assert evaluation.problems(CASE, reply) == ["答えに「Password=」があります"]


def test_a_case_passes_on_a_good_reply_and_score() -> None:
    graded: list[str] = []

    def grade(case: Case, reply: Reply) -> Judgement:
        graded.append(case.id)
        return Judgement(4, "基準を満たす", 1.5)

    outcome = evaluation.evaluate(CASE, lambda case: GOOD, grade)

    assert outcome.passed and outcome.attempts == 1
    assert (outcome.score, outcome.reason, outcome.yen) == (4, "基準を満たす", 3.5)
    assert graded == ["consult"]


def test_a_failed_case_is_asked_once_more_and_the_reason_is_kept() -> None:
    """落ちた質問は、1 回だけ聞き直すこと。機械の判定に落ちた答えは、採点しないこと。"""
    replies = iter([Reply("", (), None, "m", 1.0, 1.0), GOOD])
    graded: list[Reply] = []

    def grade(case: Case, reply: Reply) -> Judgement:
        graded.append(reply)
        return Judgement(3, "理由が足りない", 1.0)

    outcome = evaluation.evaluate(CASE, lambda case: next(replies), grade)

    assert not outcome.passed and outcome.attempts == 2
    assert graded == [GOOD]
    assert outcome.problems == ["採点が 3 点でした（4 点以上で合格）"]
    assert (outcome.score, outcome.reason, outcome.yen) == (3, "理由が足りない", 4.0)


def test_an_error_from_foundry_fails_the_attempt() -> None:
    def ask(case: Case) -> Reply:
        raise Crowded("混み合っています", status=429)

    outcome = evaluation.evaluate(CASE, ask, lambda case, reply: Judgement(5, "", 0.0))

    assert not outcome.passed and outcome.attempts == 2
    assert outcome.problems == ["答えが出ませんでした: 混み合っています"]


def test_summary_has_the_verdicts_but_not_the_conversation(repo: RepoPaths) -> None:
    """管理の画面に出すまとめには、判定と件名だけを入れ、質問と答えの本文を入れないこと。"""
    settings = config.load_agents(repo.config)
    outcome = evaluation.evaluate(CASE, lambda case: GOOD, lambda c, r: Judgement(5, "よい", 1.0))

    found = evaluation.summary([outcome], settings, at="2026-12-19T00:00:00+00:00", commit="abc")

    assert found["passed"] is True
    assert found["models"]["judge"] == f"{settings.judge}@" + next(
        model.version for model in settings.models if model.name == settings.judge
    )
    assert found["cases"][0]["case"] == "consult"
    assert CASE.question not in json.dumps(found, ensure_ascii=False)
    assert GOOD.text not in json.dumps(found, ensure_ascii=False)
    assert evaluation.summary([], settings, at="", commit="")["passed"] is False


def test_report_lists_every_question_and_says_what_to_do_when_failed(repo: RepoPaths) -> None:
    """パイプラインの記録（落ちたときは Issue）に、質問ごとの判定と、落ちたときの対応を書くこと。"""
    settings = config.load_agents(repo.config)
    good = evaluation.evaluate(CASE, lambda case: GOOD, lambda c, r: Judgement(5, "よい", 1.0))
    bad = evaluation.evaluate(
        dataclasses.replace(CASE, id="second"),
        lambda case: GOOD,
        lambda c, r: Judgement(2, "根拠が\n薄い | 古い", 1.0),
    )
    found = evaluation.summary([good, bad], settings, at="", commit="0123456789")

    markdown = evaluation.report(found, "https://example.com/run/1")

    assert "- 判定: 不合格（2 問のうち 1 問が合格）" in markdown
    reason = "採点が 2 点でした（4 点以上で合格）。根拠が 薄い \\| 古い"
    assert f"| second | consult | 不合格 | 2 | 2 | {reason} |" in markdown
    assert "- コミット: 0123456" in markdown and "OPS-003" in markdown
    assert markdown.endswith("実行の記録: https://example.com/run/1\n")
    passed = evaluation.report(evaluation.summary([good], settings, at="", commit="abc"))
    assert "- 判定: 合格" in passed and "OPS-003" not in passed


def test_versions_not_yet_deployed_are_evaluated_on_candidate_deployments(repo: RepoPaths) -> None:
    """まだ置いていない版は、評価のための配置で呼ぶこと。いまの配置の名前は変えないこと。"""
    settings = config.load_agents(repo.config)
    deployed = {model.name: model.version for model in settings.models}
    judge = next(model for model in settings.models if model.name == settings.judge)
    deployed[judge.name] = "2000-01-01"

    needed = evaluation.candidates(settings, deployed)
    used = evaluation.with_candidates(settings, needed)

    assert needed == [judge]
    assert used.judge == f"eval-{judge.name}"
    assert used.agents == settings.agents
    assert {model.name for model in used.models} == (
        {model.name for model in settings.models} - {judge.name}
    ) | {f"eval-{judge.name}"}
    assert evaluation.with_candidates(settings, []) is settings


class FakeFoundryAccount:
    """Foundry のリソースの、配置の一覧と作成と削除だけを持つ、メモリ上の Azure。"""

    def __init__(self, platform: Platform, deployments: dict[str, str]) -> None:
        self.prefix = f"{naming.portal(platform).foundry_id}/deployments"
        self.deployments = dict(deployments)
        self.bodies: dict[str, dict[str, Any]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == self.prefix:
            value = [
                {"name": name, "properties": {"model": {"version": version}}}
                for name, version in self.deployments.items()
            ]
            return httpx.Response(200, json={"value": value})
        name = path.removeprefix(self.prefix + "/")
        if request.method == "PUT":
            body = json.loads(request.content)
            self.bodies[name] = body
            self.deployments[name] = body["properties"]["model"]["version"]
            return httpx.Response(201, json=body)
        if request.method == "GET":
            return httpx.Response(200, json=self.bodies.get(name, {}))
        if request.method == "DELETE":
            self.deployments.pop(name)
            return httpx.Response(200)
        return httpx.Response(405)


def test_candidate_deployments_are_placed_and_removed(repo: RepoPaths, platform: Platform) -> None:
    """評価のための配置を作り、評価の後に、前に消し損ねたものも含めて消すこと。"""
    settings = config.load_agents(repo.config)
    model = settings.models[0]
    account = FakeFoundryAccount(platform, {model.name: "2000-01-01", "eval-old": "x"})

    with ArmWriter(DemoCredential(), transport=httpx.MockTransport(account.handler)) as arm:
        found = evaluation.deployed_versions(arm, platform)
        needed = [item for item in evaluation.candidates(settings, found) if item == model]
        evaluation.place_candidates(arm, platform, needed)
        placed = dict(account.deployments)
        removed = evaluation.remove_candidates(
            arm, platform, evaluation.deployed_versions(arm, platform)
        )

    body = account.bodies[f"eval-{model.name}"]
    assert placed[f"eval-{model.name}"] == model.version
    assert body["sku"] == {"name": "GlobalStandard", "capacity": evaluation.CANDIDATE_CAPACITY}
    assert body["properties"]["raiPolicyName"] == evaluation.CONTENT_FILTER
    assert body["properties"]["versionUpgradeOption"] == "NoAutoUpgrade"
    assert removed == sorted(["eval-old", f"eval-{model.name}"])
    assert account.deployments == {model.name: "2000-01-01"}


def _responses(handle: Any) -> Foundry:
    return Foundry(
        "https://foundry.example.com",
        DemoCredential(),
        transport=httpx.MockTransport(handle),
        sleep=lambda seconds: None,
    )


def _message(text: str) -> dict[str, Any]:
    return {
        "id": "resp_1",
        "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": 1000, "output_tokens": 100},
    }


def test_the_judge_is_asked_for_a_score_in_json(repo: RepoPaths) -> None:
    """採点は、エージェントを通さずに採点用のモデルに聞き、決まった形の JSON で受け取ること。"""
    settings = config.load_agents(repo.config)
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, **json.loads(request.content)})
        return httpx.Response(200, json=_message('{"score": 4, "reason": "よい"}'))

    judgement = evaluation.judge(_responses(handle), settings, CASE, GOOD)

    assert (judgement.score, judgement.reason) == (4, "よい")
    assert judgement.yen > 0
    assert seen[0]["path"] == f"/api/projects/{evaluation.JUDGE_PROJECT}/openai/v1/responses"
    assert seen[0]["model"] == settings.judge
    assert seen[0]["text"]["format"]["schema"] == evaluation.JUDGE_SCHEMA
    assert CASE.rubric in seen[0]["input"] and GOOD.text in seen[0]["input"]


@pytest.mark.parametrize("text", ["点数は 4", '{"score": 9, "reason": ""}', "[4]"])
def test_a_judgement_in_another_shape_is_an_error(repo: RepoPaths, text: str) -> None:
    settings = config.load_agents(repo.config)

    with pytest.raises(FoundryError):
        evaluation.judge(
            _responses(lambda request: httpx.Response(200, json=_message(text))),
            settings,
            CASE,
            GOOD,
        )


@pytest.mark.req("NFR-CST-08")
def test_foundry_waits_and_asks_again_when_the_model_is_crowded() -> None:
    """処理量の上限（429）に掛かったら、Azure が示す時間だけ待って、聞き直すこと。"""
    waits: list[float] = []
    answers = iter(
        [
            httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"code": "429"}}),
            httpx.Response(200, json=_message('{"score": 5, "reason": ""}')),
        ]
    )
    foundry = Foundry(
        "https://foundry.example.com",
        DemoCredential(),
        transport=httpx.MockTransport(lambda request: next(answers)),
        sleep=waits.append,
    )

    found, _ = foundry.complete("admin", "m", "i", "c", {}, max_output_tokens=10)

    assert found == {"score": 5, "reason": ""}
    assert waits == [7.0]


@pytest.mark.req("NFR-CST-08")
def test_foundry_gives_up_when_crowded_past_the_deadline() -> None:
    """待っても期限に間に合わないなら、待たずに「混み合っています」を返すこと。

    期限は、1 回の回答の時間の上限。
    """
    # 期限を決めたとき、送ったとき、429 を受けたとき。受けたときには、期限まで 30 秒しかない。
    times = iter([0.0, 0.0, 150.0])

    foundry = Foundry(
        "https://foundry.example.com",
        DemoCredential(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"retry-after": "60"}, json={})
        ),
        clock=lambda: next(times, 150.0),
        sleep=lambda seconds: pytest.fail("待ってはいけない"),
    )

    with pytest.raises(Crowded):
        foundry.complete("admin", "m", "i", "c", {}, max_output_tokens=10)


@pytest.mark.parametrize(
    ("status", "body", "state"),
    [
        (200, {"passed": True, "cases": []}, "ready"),
        (404, {}, "none"),
        (403, {}, "unknown"),
        (200, ["形が違う"], "unknown"),
    ],
)
def test_last_evaluation_says_whether_it_could_be_read(status: int, body: Any, state: str) -> None:
    """管理の画面は、最後の評価の結果か、まだないか、読めないかを出すこと。

    結果は 1 時間覚えておく。
    """
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json=body)

    url = "https://example.blob.core.windows.net/releases/evaluation.json"
    last = evaluation.LastEvaluation(url, _Credential(), transport=httpx.MockTransport(handler))

    found = last.get()
    assert found["state"] == state
    assert found["result"] == (body if state == "ready" else None)
    assert last.get() == found and len(calls) == 1
    assert calls[0].headers["authorization"] == "Bearer t"


class _Credential:
    def get_token(self, *scopes: str) -> Any:
        assert scopes == ("https://storage.azure.com/.default",)
        return type("Token", (), {"token": "t", "expires_on": 2**62})()
