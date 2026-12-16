"""
Fase 21: memoria por persona (internas, gateway firmado, /api/internal/ai/...). Todo queda acotado al
tenant del agente (company_id + org_id del gateway).

- GET  /agents/{id}/memory/config                         configuracion + estado del secreto de identidad (solo pista)
- PUT  /agents/{id}/memory/config
- POST /agents/{id}/memory/identity-secret/rotate         secreto nuevo (se muestra UNA vez)
- GET  /agents/{id}/memory/subjects?q=                    personas con memoria
- GET  /agents/{id}/memory/subjects/{kind}/{subject_id}   detalle: memorias, historial, proximos, conversaciones
- GET  /agents/{id}/memory/subjects/{kind}/{subject_id}/export
- POST /agents/{id}/memory/subjects/{kind}/{subject_id}/forget-all   derecho al olvido
- POST /agents/{id}/memory/items/{item_id}                editar
- POST /agents/{id}/memory/items/{item_id}/forget
- GET  /agents/{id}/memory/sessions/{session_id}/extraction  nuevas memorias del ultimo turno
- POST /agents/{id}/memory/sessions/{session_id}/end      cierra la sesion (borra memorias de modo sesion)
- GET  /agents/{id}/conversations/{session_id}/summary    resumen compacto de la conversacion
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context
from clasificacion_langchain.api.support.versioning import tracked

router = APIRouter(prefix="/internal/ai", tags=["memory"])


class ForgetAllPayload(BaseModel):
    delete_transcripts: bool = False


def _memory(request: Request):
    service = getattr(get_runtime(request), "memory_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="La memoria no esta disponible en este motor")
    return service


def _agent(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)):
    company_id, org_id, user_id, _ = context
    return _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


@router.get("/agents/{agent_id}/memory/config")
def get_config(request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    return _memory(request).config_view(agent)


@router.put("/agents/{agent_id}/memory/config")
def put_config(payload: dict[str, Any], request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, user_id = resolved
    config = payload.get("config") if isinstance(payload.get("config"), dict) else payload
    service = _memory(request)
    return tracked(get_runtime(request), agent, "memory", user_id, lambda: service.save_config(agent, config, user_id))


@router.post("/agents/{agent_id}/memory/identity-secret/rotate")
def rotate_secret(request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    return _memory(request).rotate_identity_secret(agent)


@router.get("/agents/{agent_id}/memory/subjects")
def list_subjects(request: Request, resolved=Depends(_agent), q: str = Query(default="", max_length=120),
                  limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    agent, _ = resolved
    service = _memory(request)
    return {"subjects": service.subjects(agent, q.strip(), limit), "mode": service.config_for(agent).mode}


@router.get("/agents/{agent_id}/memory/subjects/{kind}/{subject_id:path}/export")
def export_subject(kind: str, subject_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    try:
        return _memory(request).export_subject(agent, kind, subject_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/agents/{agent_id}/memory/subjects/{kind}/{subject_id:path}/forget-all")
def forget_all(kind: str, subject_id: str, payload: ForgetAllPayload, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    try:
        return _memory(request).forget_subject(agent, kind, subject_id, delete_transcripts=payload.delete_transcripts)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/memory/subjects/{kind}/{subject_id:path}")
def subject_detail(kind: str, subject_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    try:
        return _memory(request).subject_detail(agent, kind, subject_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/agents/{agent_id}/memory/items/{item_id}/forget")
def forget_item(item_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, user_id = resolved
    done = _memory(request).forget_items(agent, [item_id], actor=f"console:{user_id}")
    if not done:
        raise HTTPException(status_code=404, detail="Memoria no encontrada en este tenant")
    return {"forgotten": item_id}


@router.post("/agents/{agent_id}/memory/items/{item_id}")
def edit_item(item_id: str, payload: dict[str, Any], request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, user_id = resolved
    try:
        return _memory(request).edit_item(agent, item_id, payload, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/memory/sessions/{session_id}/extraction")
def last_extraction(session_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    return _memory(request).last_extraction(agent, session_id)


@router.post("/agents/{agent_id}/memory/sessions/{session_id}/end")
def end_session(session_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    return _memory(request).end_session(agent, session_id)


@router.get("/agents/{agent_id}/conversations/{session_id}/summary")
def conversation_summary(session_id: str, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    row = _memory(request).store.get_summary(agent.company_id, agent.agent_id, session_id)
    if row is None:
        return {"session_id": session_id, "summary": None}
    return {"session_id": session_id, "summary": row["summary"], "version": row["version"], "covered_turns": row["covered_until_message_id"],
            "tokens_before": row["tokens_before"], "tokens_after": row["tokens_after"], "updated_at": row["updated_at"]}
