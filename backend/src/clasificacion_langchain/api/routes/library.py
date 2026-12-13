"""
Biblioteca de conocimiento del agente (aportes de developers, clasificados por el agente bibliotecario).

Consola (gateway firmado, /api/internal/ai/...):
- GET  /agents/{id}/library                               estado: ajustes, tokens, por revisar, publicadas, ultimos aportes
- PUT  /agents/{id}/library/settings                      {enabled, review_threshold, agent_tools?, mcp_library_only?}
- POST /agents/{id}/library/tokens                        {label} -> token (se muestra UNA vez)
- POST /agents/{id}/library/tokens/{token_id}/revoke
- POST /agents/{id}/library/contributions                 {text, project?, author?} aporte manual desde la consola
- GET  /agents/{id}/library/entries/{entry_id}            detalle con historial de aportes
- POST /agents/{id}/library/entries/{entry_id}/approve    {title?, kind?, system?, tags?, summary?, body?, separate?}
- POST /agents/{id}/library/entries/{entry_id}/update     edita una entrada publicada (nueva version)
- POST /agents/{id}/library/entries/{entry_id}/discard

Publica (token del developer en Authorization: Bearer bib_...):
- POST /public/library/mcp                                servidor MCP (JSON-RPC)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from clasificacion_langchain.library import LibraryError, LibraryMcpServer, LibraryNotFound

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["library"])
public_router = APIRouter(prefix="/public/library", tags=["library"])


class SettingsPayload(BaseModel):
    enabled: bool
    review_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    agent_tools: bool | None = None  # el propio agente consulta y alimenta la biblioteca (None = no cambia)
    mcp_library_only: bool | None = None  # por MCP responde solo con la biblioteca, no con los demas documentos (None = no cambia)


class TokenPayload(BaseModel):
    label: str = Field(min_length=2, max_length=80)


class ContributionPayload(BaseModel):
    text: str = Field(min_length=1, max_length=30_000)
    project: str | None = None
    author: str | None = Field(default=None, max_length=120)


class EntryEdits(BaseModel):
    title: str | None = None
    kind: str | None = None
    system: str | None = None
    tags: list[str] | None = None
    summary: str | None = None
    body: str | None = None
    separate: bool = False  # solo al aprobar: publicar aparte en vez de fusionar con la entrada propuesta

    def edits(self) -> dict[str, Any]:
        return {key: value for key, value in self.model_dump(exclude={"separate"}).items() if value is not None}


def _service(request: Request) -> Any:
    service = getattr(get_runtime(request), "library_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="La biblioteca no esta disponible en este motor")
    return service


def _ctx(request: Request, context: tuple[str, str, str, str], agent_id: str) -> tuple[Any, Any, str]:
    company_id, org_id, user_id, _ = context
    service = _service(request)
    return service, _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except LibraryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/library")
def library_overview(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.overview(agent)


@router.put("/agents/{agent_id}/library/settings")
def library_settings(agent_id: str, payload: SettingsPayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return service.save_settings(agent, enabled=payload.enabled, review_threshold=payload.review_threshold,
                                 agent_tools=payload.agent_tools, mcp_library_only=payload.mcp_library_only)


@router.post("/agents/{agent_id}/library/tokens")
def library_create_token(agent_id: str, payload: TokenPayload, request: Request,
                         context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.create_token(agent, payload.label, user_id))


@router.post("/agents/{agent_id}/library/tokens/{token_id}/revoke")
def library_revoke_token(agent_id: str, token_id: str, request: Request,
                         context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.revoke_token(agent, token_id))


@router.post("/agents/{agent_id}/library/contributions")
def library_contribute(agent_id: str, payload: ContributionPayload, request: Request,
                       context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    author = (payload.author or "").strip() or user_id or "consola"
    return _guard(lambda: service.submit(agent, text=payload.text, author=author, source="consola", project=payload.project,
                                         rate_key=f"console:{user_id}"))


@router.get("/agents/{agent_id}/library/entries/{entry_id}")
def library_entry(agent_id: str, entry_id: str, request: Request,
                  context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, _ = _ctx(request, context, agent_id)
    return _guard(lambda: service.entry_detail(agent, entry_id))


@router.post("/agents/{agent_id}/library/entries/{entry_id}/approve")
def library_approve(agent_id: str, entry_id: str, payload: EntryEdits, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.approve(agent, entry_id, payload.edits(), reviewer=user_id, separate=payload.separate))


@router.post("/agents/{agent_id}/library/entries/{entry_id}/update")
def library_update(agent_id: str, entry_id: str, payload: EntryEdits, request: Request,
                   context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.update_entry(agent, entry_id, payload.edits(), reviewer=user_id))


@router.post("/agents/{agent_id}/library/entries/{entry_id}/discard")
def library_discard(agent_id: str, entry_id: str, request: Request,
                    context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    service, agent, user_id = _ctx(request, context, agent_id)
    return _guard(lambda: service.discard(agent, entry_id, reviewer=user_id))


# ------------------------------------------------------------------ MCP publico
def _bearer(request: Request) -> str:
    header = request.headers.get("Authorization") or ""
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


@public_router.post("/mcp")
async def library_mcp(request: Request) -> Response:
    runtime = get_runtime(request)
    service = getattr(runtime, "library_service", None)
    if service is None:
        return JSONResponse({"detail": "La biblioteca no esta disponible"}, status_code=503)
    token = service.store.resolve_token(_bearer(request))
    if token is None:
        return JSONResponse({"detail": "Token de biblioteca invalido o revocado"}, status_code=401)
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON invalido"}}, status_code=400)
    agent_service = runtime.agent_service

    def ask(agent: Any, question: str, session_id: str) -> dict[str, Any]:
        # El chat normal del agente en el canal "mcp": RAG y solo las herramientas de lectura de la biblioteca (sin
        # conectores, memoria del dueno ni codigo), con limites de plan y gasto y auditoria.
        answer = agent_service.chat(agent, question, agent.company_id, session_id=session_id, channel="mcp", origin="library_mcp")
        return {"answer": answer.answer, "sources": list(answer.sources or [])}

    server = LibraryMcpServer(service, agent_service.repository.get_agent, ask=ask)
    # El clasificador llama al LLM (sincrono): fuera del event loop.
    from starlette.concurrency import run_in_threadpool

    response = await run_in_threadpool(server.handle, message, token)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response)


@public_router.get("/mcp")
def library_mcp_stream() -> Response:
    # Sin canal SSE de servidor a cliente: el transporte permite responder 405.
    return Response(status_code=405, headers={"Allow": "POST"})


@public_router.delete("/mcp")
def library_mcp_close() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
