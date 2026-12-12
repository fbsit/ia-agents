"""
Historial de versiones de la configuracion del agente (agents/versions.py), via gateway firmado (/api/internal/ai/...).

- GET  /agents/{agent_id}/versions                       lista (mas nueva primero) con secciones cambiadas
- GET  /agents/{agent_id}/versions/compare?from_v=&to_v=  cambios campo por campo entre dos versiones
- GET  /agents/{agent_id}/versions/{number}               foto, cambios contra la anterior y lo que cambiaria al restaurar
- POST /agents/{agent_id}/versions/{number}/restore       aplica esa version (crea una version nueva)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["versions"])


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any]:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    service = getattr(runtime, "version_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="El historial de versiones no está disponible en este motor")
    return service, _resolve_internal_agent(runtime, company_id, org_id, agent_id)


@router.get("/agents/{agent_id}/versions")
def list_versions(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    return service.list_view(agent)


@router.get("/agents/{agent_id}/versions/compare")
def compare_versions(agent_id: str, request: Request, from_v: int = Query(..., ge=1), to_v: int = Query(..., ge=1),
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    try:
        return service.compare(agent, from_v, to_v)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/versions/{number}")
def get_version(agent_id: str, number: int, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    try:
        return service.detail(agent, number)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/agents/{agent_id}/versions/{number}/restore")
def restore_version(agent_id: str, number: int, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent = _ctx(request, context, agent_id)
    try:
        return service.restore(agent, number, context[2])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
