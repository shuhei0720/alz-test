"""エージェントとの相談。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from alzportal.api.common import Admin, Served, Signed

router = APIRouter()


@router.get("/api/agents/usage")
def agent_usage(services: Served, principal: Signed) -> dict[str, Any]:
    """エージェントを使える量の、2 つの枠（FR-AGT-13）。"""
    return services.agents.usage(principal)


@router.get("/api/agents/conversations")
def agent_conversations(services: Served, principal: Signed, agent: str) -> list[dict[str, Any]]:
    """自分の相談の一覧。"""
    return services.agents.conversations(principal, agent)


@router.post("/api/agents/conversations")
def start_conversation(services: Served, principal: Signed, body: dict[str, Any]) -> dict[str, Any]:
    """新しい相談を始め、最初の質問に答える。答えが出るまで返さない（長いと数分）。"""
    return services.agents.start(
        principal,
        str(body.get("agent", "")),
        str(body.get("subscription_id") or ""),
        str(body.get("question", "")),
    )


@router.get("/api/agents/conversations/{conversation_id}")
def agent_conversation(services: Served, principal: Signed, conversation_id: str) -> dict[str, Any]:
    return services.agents.conversation(principal, conversation_id)


@router.post("/api/agents/conversations/{conversation_id}/questions")
def ask_agent(
    services: Served, principal: Signed, conversation_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """相談の続きを聞く。"""
    question = str(body.get("question", ""))
    return services.agents.ask(principal, conversation_id, question)


@router.post("/api/agents/conversations/{conversation_id}/turns/{number}/feedback")
def rate_answer(
    services: Served, principal: Signed, conversation_id: str, number: int, body: dict[str, Any]
) -> dict[str, Any]:
    rating = str(body.get("rating", ""))
    return services.agents.feedback(principal, conversation_id, number, rating)


@router.get("/api/agents/proposals/{proposal_id}")
def agent_proposal(services: Served, principal: Signed, proposal_id: str) -> dict[str, Any]:
    """推奨の構成と、払い出しの申請の下書き（FR-AGT-09）。"""
    return services.agents.proposal(principal, proposal_id)


@router.get("/api/agents/stats")
def agent_stats(services: Served, principal: Admin) -> dict[str, Any]:
    """エージェントの利用状況と、モデルの版と廃止の予定（FR-AGT-12）。"""
    return services.agents.stats()
