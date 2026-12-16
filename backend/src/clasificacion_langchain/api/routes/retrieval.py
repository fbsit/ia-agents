from __future__ import annotations

from fastapi import APIRouter, Depends

from clasificacion_langchain.api.schemas import RagDecisionCreatePayload, RagDecisionRecordPayload, RetrievalComparisonPayload
from clasificacion_langchain.api.support.agent_views import (
    rag_decision_history_payload,
    retrieval_comparison_payload,
    save_rag_decision_payload,
)

from ..dependencies import get_accessible_agent, get_principal, get_runtime
from ..runtime import RuntimeContainer


router = APIRouter(tags=["retrieval"])


@router.post("/agents/{agent_id}/retrieval/decision", response_model=RagDecisionRecordPayload)
def save_rag_decision(
    agent_id: str,
    payload: RagDecisionCreatePayload,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> RagDecisionRecordPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return save_rag_decision_payload(runtime, agent, payload)


@router.get("/agents/{agent_id}/retrieval/decision-history", response_model=list[RagDecisionRecordPayload])
def list_rag_decision_history(
    agent_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> list[RagDecisionRecordPayload]:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return rag_decision_history_payload(runtime, agent)


@router.get("/agents/{agent_id}/retrieval/compare", response_model=RetrievalComparisonPayload)
def compare_retrieval(
    agent_id: str,
    since_days: int = 30,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> RetrievalComparisonPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return retrieval_comparison_payload(runtime, agent, since_days)
