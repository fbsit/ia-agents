"""
Fase 26: tareas de codigo delegadas al runner local del dueno (gateway firmado, /api/internal/ai/...).

Runner (Jarvis en el PC, autenticado como el usuario del tenant):
- POST /agents/{agent_id}/coding/runner/heartbeat        {runner_id, label, projects:[{key,label}]}
- POST /agents/{agent_id}/coding/jobs/claim              {runner_id} -> tarea o null
- POST /agents/{agent_id}/coding/jobs/{job_id}/events    {message}
- POST /agents/{agent_id}/coding/jobs/{job_id}/complete  {status, summary, result}

Consola:
- GET  /agents/{agent_id}/coding                          estado: habilitado, runners, ultimas tareas
- PUT  /agents/{agent_id}/coding/settings                 {enabled}
- GET  /agents/{agent_id}/coding/jobs/{job_id}            detalle con eventos
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["coding"])


class HeartbeatPayload(BaseModel):
    runner_id: str = Field(min_length=3, max_length=80)
    label: str = ""
    projects: list[dict[str, Any]] = []


class ClaimPayload(BaseModel):
    runner_id: str = Field(min_length=3, max_length=80)


class EventPayload(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class CompletePayload(BaseModel):
    status: str
    summary: str = ""
    result: dict[str, Any] = {}


class SettingsPayload(BaseModel):
    enabled: bool


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any]:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    service = getattr(runtime, "coding_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las tareas de codigo no estan disponibles en este motor")
    return service, _resolve_internal_agent(runtime, company_id, org_id, agent_id)


@router.get("/agents/{agent_id}/coding")
def coding_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    projects, online = service.projects(agent)
    return {"enabled": service.store.is_enabled(agent), "runner_online": online, "projects": projects,
            "runners": service.store.runners(agent), "jobs": service.store.list_jobs(agent, 20)}


@router.put("/agents/{agent_id}/coding/settings")
def coding_settings(agent_id: str, payload: SettingsPayload, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    service.store.set_enabled(agent, payload.enabled)
    return {"enabled": service.store.is_enabled(agent)}


@router.post("/agents/{agent_id}/coding/runner/heartbeat")
def runner_heartbeat(agent_id: str, payload: HeartbeatPayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return service.heartbeat(agent, payload.runner_id, payload.label, payload.projects)


@router.post("/agents/{agent_id}/coding/jobs/claim")
def claim_job(agent_id: str, payload: ClaimPayload, request: Request,
              context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return {"job": service.claim(agent, payload.runner_id)}


@router.post("/agents/{agent_id}/coding/jobs/{job_id}/events")
def job_event(agent_id: str, job_id: str, payload: EventPayload, request: Request,
              context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    if not service.store.add_event(agent, job_id, payload.message):
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return {"ok": True}


@router.post("/agents/{agent_id}/coding/jobs/{job_id}/complete")
def complete_job(agent_id: str, job_id: str, payload: CompletePayload, request: Request,
                 context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    try:
        job = service.store.finish(agent, job_id, status=payload.status, summary=payload.summary, result=payload.result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return job


@router.get("/agents/{agent_id}/coding/jobs/{job_id}")
def get_job(agent_id: str, job_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    job = service.store.get_job(agent, job_id, with_events=True)
    if job is None:
        raise HTTPException(status_code=404, detail="Tarea no encontrada")
    return job
