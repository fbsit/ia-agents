"""
Tope de gasto mensual por agente (usage/budget.py), via gateway firmado (/api/internal/ai/...).

- GET /agents/{agent_id}/budget   ajustes + gasto del mes y estado (ok | warning | limit)
- PUT /agents/{agent_id}/budget   {enabled, monthly_limit_usd, warn_percent, action, block_message}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context
from clasificacion_langchain.api.support.versioning import tracked

router = APIRouter(prefix="/internal/ai", tags=["budget"])


class BudgetPayload(BaseModel):
    enabled: bool | None = None
    monthly_limit_usd: float | None = None
    warn_percent: int | None = None
    action: str | None = None
    block_message: str | None = None


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any]:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    service = getattr(runtime, "budget_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="El tope de gasto no está disponible en este motor")
    return service, _resolve_internal_agent(runtime, company_id, org_id, agent_id)


@router.get("/agents/{agent_id}/budget")
def get_budget(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return service.status(agent)


@router.put("/agents/{agent_id}/budget")
def put_budget(agent_id: str, payload: BudgetPayload, request: Request,
               context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    data = payload.model_dump(exclude_none=True)
    try:
        return tracked(get_runtime(request), agent, "budget", context[2], lambda: service.save(agent, data))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
