from __future__ import annotations

from fastapi import APIRouter, Depends

from clasificacion_langchain.api.schemas import AgentFeedbackCreatePayload, AgentFeedbackSummaryPayload
from clasificacion_langchain.api.support.agent_views import record_feedback_payload
from clasificacion_langchain.api.support.presenters import to_agent_feedback_summary_payload

from ..dependencies import get_accessible_agent, get_principal, get_runtime
from ..runtime import RuntimeContainer


router = APIRouter(tags=["feedback"])


@router.post("/agents/{agent_id}/feedback", response_model=AgentFeedbackSummaryPayload)
def record_feedback(
    agent_id: str,
    payload: AgentFeedbackCreatePayload,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentFeedbackSummaryPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    return record_feedback_payload(runtime, agent, payload)


@router.get("/agents/{agent_id}/feedback/summary", response_model=AgentFeedbackSummaryPayload)
def feedback_summary(
    agent_id: str,
    principal=Depends(get_principal),
    runtime: RuntimeContainer = Depends(get_runtime),
) -> AgentFeedbackSummaryPayload:
    agent = get_accessible_agent(runtime, principal, agent_id)
    summary = runtime.feedback_service.summary(agent.company_id, agent.agent_id)
    return to_agent_feedback_summary_payload(summary)
