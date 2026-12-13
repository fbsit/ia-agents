"""
Herramientas locales: el runner del PC del dueno anuncia lo que ofrece, toma trabajos y devuelve resultados.

- GET  /agents/{id}/local                         capacidades en linea (consola)
- POST /agents/{id}/local/heartbeat               {runner_id, label, capabilities: {web, browser, folders: [alias]}}
- POST /agents/{id}/local/jobs/claim              {runner_id} -> {job} | {job: null}
- POST /agents/{id}/local/jobs/{job_id}/complete  {runner_id, ok, result?, error?}

Todo es una consulta saliente desde el PC: no se abre ningun puerto alla.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.local_tools import LocalToolError

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["local-tools"])


class HeartbeatPayload(BaseModel):
    runner_id: str = Field(min_length=1, max_length=80)
    label: str = Field(default="", max_length=80)
    capabilities: dict[str, Any] = Field(default_factory=dict)


class ClaimPayload(BaseModel):
    runner_id: str = Field(min_length=1, max_length=80)


class CompletePayload(BaseModel):
    runner_id: str = Field(min_length=1, max_length=80)
    ok: bool
    result: Any = None
    error: str | None = Field(default=None, max_length=1000)


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any]:
    company_id, org_id, _, _ = context
    service = getattr(get_runtime(request), "local_tool_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las herramientas locales no estan disponibles en este motor")
    return service, _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id)


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except LocalToolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/local")
def local_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return {"capabilities": service.capabilities(agent)}


@router.post("/agents/{agent_id}/local/heartbeat")
def local_heartbeat(agent_id: str, payload: HeartbeatPayload, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return _guard(lambda: service.heartbeat(agent, payload.runner_id, payload.label, payload.capabilities))


@router.post("/agents/{agent_id}/local/jobs/claim")
def local_claim(agent_id: str, payload: ClaimPayload, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return {"job": service.claim(agent, payload.runner_id)}


@router.post("/agents/{agent_id}/local/jobs/{job_id}/complete")
def local_complete(agent_id: str, job_id: str, payload: CompletePayload, request: Request,
                   context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return _guard(lambda: service.complete(agent, job_id, payload.runner_id, payload.ok, payload.result, payload.error))
