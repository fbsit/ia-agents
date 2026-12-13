"""
Tareas largas en segundo plano (rutas internas; las proxea Spring).

- GET  /agents/{id}/tasks                        tareas recientes, limites y si las propuestas estan pausadas
- POST /agents/{id}/tasks                        {request, title?, budget_usd?, max_steps?}: encarga y pide el plan
- GET  /agents/{id}/tasks/{task_id}
- POST /agents/{id}/tasks/{task_id}/approve      {budget_usd?, max_steps?}: aprueba el plan y la pone en cola
- POST /agents/{id}/tasks/{task_id}/reject       rechaza el plan
- POST /agents/{id}/tasks/{task_id}/cancel       cancela antes de que empiece a ejecutarse
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.tasks import TaskError, TaskNotFound

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["tasks"])


class TaskPayload(BaseModel):
    request: str = Field(max_length=4000)
    title: str | None = Field(default=None, max_length=100)
    budget_usd: float | None = None
    max_steps: int | None = None


class ApprovePayload(BaseModel):
    budget_usd: float | None = None
    max_steps: int | None = None


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any, str]:
    company_id, org_id, user_id, _ = context
    service = getattr(get_runtime(request), "task_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las tareas no estan disponibles en este motor")
    return service, _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/tasks")
def tasks_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.overview(agent)


@router.post("/agents/{agent_id}/tasks")
def task_create(agent_id: str, payload: TaskPayload, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.create(agent, payload.model_dump(), created_by=user_id))


@router.get("/agents/{agent_id}/tasks/{task_id}")
def task_get(agent_id: str, task_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.get(agent, task_id))


@router.post("/agents/{agent_id}/tasks/{task_id}/approve")
def task_approve(agent_id: str, task_id: str, request: Request, payload: ApprovePayload | None = None,
                 context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    body = payload or ApprovePayload()
    return _guard(lambda: service.approve(agent, task_id, decided_by=user_id, budget_usd=body.budget_usd, max_steps=body.max_steps))


@router.post("/agents/{agent_id}/tasks/{task_id}/{decision}")
def task_decide(agent_id: str, task_id: str, decision: str, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    if decision not in {"reject", "cancel"}:
        raise HTTPException(status_code=404, detail="Decision desconocida")
    service, agent, user_id = _ctx(request, context, agent_id)
    if decision == "reject":
        return _guard(lambda: service.reject(agent, task_id, decided_by=user_id))
    return _guard(lambda: service.cancel(agent, task_id, decided_by=user_id))
