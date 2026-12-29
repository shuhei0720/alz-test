"""エージェントの評価。質問と合格の基準は cases.yaml にある（conftest.py の説明を参照）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alzportal.agents import evaluation
from alzportal.demo_personas import PERSONAS

CASES = evaluation.load_cases(
    Path(__file__).with_name("cases.yaml"),
    {persona.key: persona.principal.admin for persona in PERSONAS},
)


@pytest.mark.req("NFR-TST-08")
@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_agent_answers_meet_the_criteria(harness: Any, case: evaluation.Case) -> None:
    """質問に、基準を満たす答えを返すこと（機械の判定と、採点用のモデルの 4 点以上）。"""
    outcome = evaluation.evaluate(case, harness.ask, harness.grade)
    harness.outcomes.append(outcome)

    tools = ", ".join(outcome.tools) or "なし"
    assert outcome.passed, (
        f"{case.id}: {'、'.join(outcome.problems)}（{outcome.attempts} 回聞いた。"
        f"呼んだツール: {tools}。採点の理由: {outcome.reason or 'なし'}）"
    )
