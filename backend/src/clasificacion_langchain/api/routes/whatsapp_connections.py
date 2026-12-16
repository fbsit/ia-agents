"""
Fase 24: conexiones de WhatsApp del tenant (internas, gateway firmado, /api/internal/ai/...). Todo acotado al tenant.

- GET    /connections/whatsapp                    conexiones del tenant (sin secretos: solo pistas) + agentes del tenant
- POST   /connections/whatsapp                    crear
- GET|PUT|DELETE /connections/whatsapp/{id}
- POST   /connections/whatsapp/{id}/test          GET /{phone_number_id}?fields=display_phone_number,verified_name,quality_rating
- POST   /connections/whatsapp/{id}/send-test     mensaje de prueba real a un numero ({to, text})
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.channels.whatsapp_connections import DEFAULT_API_VERSION, WhatsAppConnectionError, get_service

from ..dependencies import get_runtime
from .internal import internal_context

router = APIRouter(prefix="/internal/ai", tags=["whatsapp-connections"])


class SendTestPayload(BaseModel):
    to: str = Field(min_length=6, max_length=20)
    text: str = Field(default="Mensaje de prueba desde la plataforma.", min_length=1, max_length=1000)


def _service():
    service = get_service()
    if service is None:
        raise HTTPException(status_code=503, detail="Las conexiones de WhatsApp no estan disponibles")
    return service


def _fail(exc: Exception) -> HTTPException:
    return HTTPException(status_code=int(getattr(exc, "status_code", 400) or 400), detail=str(exc))


def _agents(request: Request, company_id: str, org_id: str) -> list[Any]:
    return get_runtime(request).agent_service.repository.list_agents({org_id}, company_id=company_id)


def _view(service, row: dict[str, Any], base: str | None, agents: list[Any]) -> dict[str, Any]:
    data = service.public(row, base or "")
    names = {agent.agent_id: agent.name for agent in agents}
    data["agent_name"] = names.get(row.get("agent_id") or "")
    return data


@router.get("/connections/whatsapp")
def list_connections(request: Request, context=Depends(internal_context), x_public_base_url: str | None = Header(default=None)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    service = _service()
    agents = _agents(request, company_id, org_id)
    return {
        "items": [_view(service, row, x_public_base_url, agents) for row in service.store.list(company_id=company_id, org_id=org_id)],
        "agents": [{"agent_id": agent.agent_id, "name": agent.name} for agent in agents],
        "defaults": {"api_version": DEFAULT_API_VERSION, "public_base_url": service.default_base_url() or (x_public_base_url or "").rstrip("/")},
    }


def _save(request: Request, context, payload: dict[str, Any], connection_id: str | None, base: str | None) -> dict[str, Any]:
    company_id, org_id, user_id, _ = context
    service = _service()
    agents = _agents(request, company_id, org_id)
    ids = {agent.agent_id for agent in agents}
    try:
        row = service.save(company_id=company_id, org_id=org_id, user_id=user_id, payload=payload, connection_id=connection_id,
                           agent_ok=lambda agent_id: agent_id in ids)
    except WhatsAppConnectionError as exc:
        raise _fail(exc) from exc
    return _view(service, row, base, agents)


@router.post("/connections/whatsapp")
def create_connection(payload: dict[str, Any], request: Request, context=Depends(internal_context),
                      x_public_base_url: str | None = Header(default=None)) -> dict[str, Any]:
    return _save(request, context, payload, None, x_public_base_url)


@router.get("/connections/whatsapp/{connection_id}")
def get_connection(connection_id: str, request: Request, context=Depends(internal_context),
                   x_public_base_url: str | None = Header(default=None)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    service = _service()
    try:
        row = service.require(connection_id, company_id=company_id, org_id=org_id)
    except WhatsAppConnectionError as exc:
        raise _fail(exc) from exc
    return _view(service, row, x_public_base_url, _agents(request, company_id, org_id))


@router.put("/connections/whatsapp/{connection_id}")
def update_connection(connection_id: str, payload: dict[str, Any], request: Request, context=Depends(internal_context),
                      x_public_base_url: str | None = Header(default=None)) -> dict[str, Any]:
    return _save(request, context, payload, connection_id, x_public_base_url)


@router.delete("/connections/whatsapp/{connection_id}")
def delete_connection(connection_id: str, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    try:
        _service().delete(connection_id, company_id=company_id, org_id=org_id)
    except WhatsAppConnectionError as exc:
        raise _fail(exc) from exc
    return {"deleted": connection_id}


@router.post("/connections/whatsapp/{connection_id}/test")
def test_connection(connection_id: str, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    service = _service()
    try:
        row = service.require(connection_id, company_id=company_id, org_id=org_id)
    except WhatsAppConnectionError as exc:
        raise _fail(exc) from exc
    return service.probe(row)


@router.post("/connections/whatsapp/{connection_id}/send-test")
def send_test(connection_id: str, payload: SendTestPayload, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    service = _service()
    to = "".join(ch for ch in payload.to if ch.isdigit())
    if len(to) < 8:
        raise HTTPException(status_code=400, detail="Numero de destino invalido (formato internacional, solo digitos)")
    try:
        row = service.require(connection_id, company_id=company_id, org_id=org_id)
        message_id = service.send(row, to, payload.text)
    except WhatsAppConnectionError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "message_id": message_id}
