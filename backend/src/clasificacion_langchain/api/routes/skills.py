"""
Fase 24: paquetes de skill.

Internas (gateway firmado, /api/internal/ai/...):
- GET /skills                              catalogo de skills instaladas (+ paquetes invalidos, para diagnostico)
- GET /agents/{agent_id}/skill-artifacts   artefactos generados por el agente (mas recientes primero)

Publica (link que el agente entrega por chat/WhatsApp; el id de 128 bits es el capability token):
- GET /public/skill-artifacts/{artifact_id}  el HTML generado, con CSP sandbox (sin scripts)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from clasificacion_langchain.skills.outputs import ARTIFACT_CSP, failed_page, pending_page

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["skills"])
public_router = APIRouter(tags=["skills-public"])


def _skill_service(runtime: Any) -> Any:
    service = getattr(runtime, "skill_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Las skills no estan disponibles en este entorno")
    return service


@router.get("/skills")
def list_skills(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service = _skill_service(get_runtime(request))
    return {"items": service.catalog(), "invalid": service.registry.errors}


@router.get("/agents/{agent_id}/skill-artifacts")
def list_agent_artifacts(agent_id: str, request: Request, limit: int = 50,
                         context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    service = _skill_service(runtime)
    items = [record.public() | {"url": service.artifact_url(record.artifact_id)}
             for record in service.artifacts.list_for_agent(agent.company_id, agent.agent_id, limit)]
    return {"items": items}


def _html(body: str | bytes, status_code: int = 200, *, cache: str = "no-store") -> HTMLResponse:
    return HTMLResponse(
        content=body, status_code=status_code,
        headers={"Content-Security-Policy": ARTIFACT_CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                 "Cache-Control": cache, "X-Robots-Tag": "noindex, nofollow"},
    )


@public_router.get("/public/skill-artifacts/{artifact_id}", response_class=HTMLResponse)
def get_public_artifact(artifact_id: str, request: Request) -> HTMLResponse:
    service = _skill_service(get_runtime(request))
    record = service.artifacts.get(artifact_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Artefacto no encontrado")
    if record.status == "pending":
        return _html(pending_page(record.title))
    if record.status == "failed":
        return _html(failed_page(record.title), status_code=410)
    content = service.artifacts.read_content(record)
    if content is None:
        return _html(failed_page(record.title), status_code=410)
    return _html(content, cache="private, max-age=3600")
