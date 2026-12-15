"""
Rutinas programadas y avisos al dueno (rutas internas; las proxea Spring).

- GET    /agents/{id}/routines                         rutinas, avisos recientes, corridas y limites
- POST   /agents/{id}/routines                         {name, prompt, schedule, timezone?, active_from?, active_to?, enabled?}
- PUT    /agents/{id}/routines/settings                {agent_tools?, browser_read?}: el agente programa rutinas por
                                                      conversacion; las rutinas leen correo y agenda en el Chrome del PC
- PUT    /agents/{id}/routines/{routine_id}            mismos campos (parcial)
- DELETE /agents/{id}/routines/{routine_id}
- POST   /agents/{id}/routines/{routine_id}/run        corre ahora (en segundo plano)
- POST   /agents/{id}/proposals/{action_id}/approve    bandeja: aprobar (ejecuta una sola vez) o
- POST   /agents/{id}/proposals/{action_id}/reject     rechazar una propuesta
- POST   /agents/{id}/routines/proposals/resume        reanuda las propuestas pausadas por el disyuntor
- POST   /agents/{id}/notifications/claim              el escritorio de Jarvis recoge avisos no entregados
- POST   /agents/{id}/notifications/{id}/read
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.routines import RoutineError, RoutineNotFound

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["routines"])


class RoutinePayload(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    prompt: str | None = Field(default=None, max_length=2000)
    schedule: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, max_length=64)
    active_from: str | None = Field(default=None, max_length=5)
    active_to: str | None = Field(default=None, max_length=5)
    enabled: bool | None = None
    can_propose: bool | None = None
    browser_access: str | None = Field(default=None, pattern="^(|si|no)$")

    def data(self) -> dict[str, Any]:
        return {key: value for key, value in self.model_dump().items() if value is not None}


class SettingsPayload(BaseModel):
    agent_tools: bool | None = None
    browser_read: bool | None = None


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any, str]:
    company_id, org_id, user_id, _ = context
    service = getattr(get_runtime(request), "routine_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las rutinas no estan disponibles en este motor")
    return service, _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except RoutineNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RoutineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/routines")
def routines_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.overview(agent)


@router.post("/agents/{agent_id}/routines")
def routine_create(agent_id: str, payload: RoutinePayload, request: Request,
                   context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.create(agent, payload.data(), created_by=user_id))


@router.put("/agents/{agent_id}/routines/settings")
def routine_settings(agent_id: str, payload: SettingsPayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    result: dict[str, Any] = {}
    if payload.agent_tools is not None:
        result.update(service.set_agent_tools(agent, payload.agent_tools, owner_user_id=user_id))
    if payload.browser_read is not None:
        result.update(service.set_browser_read(agent, payload.browser_read))
    return result


@router.put("/agents/{agent_id}/routines/{routine_id}")
def routine_update(agent_id: str, routine_id: str, payload: RoutinePayload, request: Request,
                   context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.update(agent, routine_id, payload.data()))


@router.delete("/agents/{agent_id}/routines/{routine_id}")
def routine_delete(agent_id: str, routine_id: str, request: Request,
                   context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    _guard(lambda: service.delete(agent, routine_id))
    return {"deleted": True, "routine_id": routine_id}


@router.post("/agents/{agent_id}/routines/{routine_id}/run")
def routine_run(agent_id: str, routine_id: str, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.run_now(agent, routine_id))


@router.post("/agents/{agent_id}/proposals/{action_id}/{decision}")
def proposal_decide(agent_id: str, action_id: str, decision: str, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=404, detail="Decision desconocida")
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.decide(agent, action_id, decision, decided_by=user_id))


@router.post("/agents/{agent_id}/routines/proposals/resume")
def proposals_resume(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.resume_proposals(agent)


@router.post("/agents/{agent_id}/notifications/claim")
def notifications_claim(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return {"notifications": service.claim_desktop(agent)}


@router.post("/agents/{agent_id}/notifications/{notification_id}/read")
def notification_read(agent_id: str, notification_id: str, request: Request,
                      context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    _guard(lambda: service.mark_read(agent, notification_id))
    return {"read": True, "notification_id": notification_id}
