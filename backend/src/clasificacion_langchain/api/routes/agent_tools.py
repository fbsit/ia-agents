"""
Fase 18: herramientas del agente.

Internas (gateway firmado, /api/internal/ai/...):
- GET  /agents/{agent_id}/tools                      config + catalogo (flujos-herramienta del tenant, acciones de conectores, cuentas del tenant)
- PUT  /agents/{agent_id}/tools                      habilitar herramientas y elegir la cuenta del tenant por proveedor
- POST /agents/{agent_id}/actions/{action_id}/confirm  ejecuta la accion pendiente (una sola vez) y responde el agente
- POST /agents/{agent_id}/actions/{action_id}/cancel   cancela la accion pendiente

Publica (widget, mismo token de embed que el chat): POST /public/widget/actions/{action_id}/{decision}
"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from clasificacion_langchain.agents.tool_agent import ActionError, ToolConfigError
from clasificacion_langchain.api.schemas import AgentActionPayload, AgentChatResponsePayload, PublicWidgetActionPayload, PublicWidgetChatResponsePayload
from clasificacion_langchain.api.support.widget import public_widget_session_id, public_widget_token
from clasificacion_langchain.connectors.errors import ConnectorError
from clasificacion_langchain.flows.standard_actions import STANDARD_ACTIONS, standard_catalog, standard_flow
from clasificacion_langchain.flows.tool_registry import SPECS, TOOL_SPECS

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context
from clasificacion_langchain.api.support.versioning import tracked

router = APIRouter(prefix="/internal/ai", tags=["agent-tools"])
public_router = APIRouter(tags=["agent-tools-public"])


class AgentToolsPayload(BaseModel):
    flows: list[str] = []
    connector_tools: list[str] = []
    skills: list[str] = []
    connections: dict[str, str] = {}
    bindings: dict[str, str] = {}
    limits: dict[str, dict[str, Any]] = {}
    output: dict[str, dict[str, Any]] = {}


class StandardGraphsPayload(BaseModel):
    connections: dict[str, str] = {}
    actions: list[str] | None = None


def _tool_agent(runtime: Any):
    tool_agent = getattr(runtime.agent_service, "tool_agent", None)
    if tool_agent is None:
        raise HTTPException(status_code=503, detail="Las herramientas del agente no estan disponibles en este entorno")
    return tool_agent


def _tools_view(runtime: Any, agent: Any) -> dict[str, Any]:
    tool_agent = _tool_agent(runtime)
    toolkit = tool_agent.toolkit
    client = runtime.agent_service.tool_client_for(agent, agent.company_id)
    flows = [
        {key: item.get(key) for key in ("flow_id", "flow_name", "tool_name", "description", "side_effect", "fields", "version", "updated_at", "action_tag")}
        for item in toolkit.store.list_tool_flows(company_id=agent.company_id, org_id=agent.org_id)
    ]
    usage = tool_agent.usage.today(agent.agent_id) if tool_agent.usage is not None else {}
    connections = runtime.connection_service.list_public(company_id=agent.company_id, org_id=agent.org_id) if runtime.connection_service else []
    return {
        "agent_id": agent.agent_id,
        "config": toolkit.config(agent),
        "active_tools": [tool.name for tool in tool_agent.tools_for(agent)],
        "llm": {"available": client is not None, "provider": getattr(client, "provider", None), "model": getattr(client, "model", None)},
        "flows": flows,
        "connector_tools": [spec.public() | {"standard_tool_name": STANDARD_ACTIONS[spec.type].tool_name if spec.type in STANDARD_ACTIONS else None} for spec in SPECS],
        "connections": connections,
        "skills": runtime.skill_service.catalog() if getattr(runtime, "skill_service", None) is not None else [],
        "usage_today": usage,
        "limits_timezone": __import__("os").getenv("TOOL_LIMITS_TIMEZONE", "America/Santiago"),
    }


@router.get("/agents/{agent_id}/tools")
def get_agent_tools(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    return _tools_view(runtime, agent)


@router.put("/agents/{agent_id}/tools")
def save_agent_tools(agent_id: str, payload: AgentToolsPayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    try:
        toolkit = _tool_agent(runtime).toolkit
        tracked(runtime, agent, "tools", user_id, lambda: toolkit.save(agent, payload.model_dump(), user_id))
    except ToolConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _tools_view(runtime, agent)


def _answer_payload(agent: Any, session_id: str, answer: Any) -> AgentChatResponsePayload:
    return AgentChatResponsePayload(
        agent_id=agent.agent_id, company_id=agent.company_id, session_id=session_id, answer=answer.answer, sources=answer.sources,
        intent_label=answer.intent_label, route=answer.route, route_reason=answer.route_reason, response_mode=answer.response_mode,
        pending_action=answer.pending_action, tool_calls=answer.tool_calls, display_blocks=answer.display_blocks,
    )


@router.get("/standard-actions")
def list_standard_actions(context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    """Catalogo de acciones estandar (grafos sin conexion) para la galeria de plantillas."""
    return {"items": standard_catalog()}


@router.post("/standard-actions/graphs")
def standard_action_graphs(payload: StandardGraphsPayload, request: Request,
                           context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    """Grafos de las acciones estandar con la cuenta del tenant ya elegida (las crea/publica el gateway)."""
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    service = runtime.connection_service
    if service is None:
        raise HTTPException(status_code=503, detail="Conectores no disponibles")
    connections = {k: v for k, v in payload.connections.items() if v}
    for provider, connection_id in connections.items():
        try:
            service.require(connection_id, company_id=company_id, org_id=org_id, provider=provider)
        except ConnectorError as exc:
            raise HTTPException(status_code=400, detail=f"Conexion de {provider} no valida para este tenant: {exc}") from exc
    actions = payload.actions or list(STANDARD_ACTIONS)
    unknown = [item for item in actions if item not in STANDARD_ACTIONS]
    if unknown:
        raise HTTPException(status_code=400, detail="Acciones sin flujo estandar: " + ", ".join(unknown))
    items, skipped = [], []
    for action in actions:
        provider = TOOL_SPECS[action].provider
        if provider not in connections:
            skipped.append({"action": action, "reason": f"sin cuenta de {'Google Workspace' if provider == 'gmail' else 'Slack'} elegida"})
            continue
        items.append(standard_flow(action, connections[provider]))
    return {"items": items, "skipped": skipped}


@router.post("/agents/{agent_id}/actions/{action_id}/{decision}", response_model=AgentChatResponsePayload)
def resolve_agent_action(agent_id: str, action_id: str, decision: str, payload: AgentActionPayload, request: Request,
                         context: tuple[str, str, str, str] = Depends(internal_context)) -> AgentChatResponsePayload:
    if decision not in {"confirm", "cancel"}:
        raise HTTPException(status_code=404, detail="Decision no soportada")
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    session_id = payload.session_id.strip()
    try:
        answer = runtime.agent_service.resolve_action_turn(agent=agent, action_id=action_id, session_id=session_id, decision=decision,
                                                           edits=payload.args, channel="internal")
    except ActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _answer_payload(agent, session_id, answer)


@public_router.post("/public/widget/actions/{action_id}/{decision}", response_model=PublicWidgetChatResponsePayload)
def resolve_widget_action(action_id: str, decision: str, payload: PublicWidgetActionPayload, request: Request) -> PublicWidgetChatResponsePayload:
    if decision not in {"confirm", "cancel"}:
        raise HTTPException(status_code=404, detail="Decision no soportada")
    runtime = get_runtime(request)
    agent = runtime.agent_service.repository.get_agent(payload.widget_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Widget no encontrado")
    if not hmac.compare_digest(public_widget_token(agent.agent_id, agent.company_id), payload.widget_token):
        raise HTTPException(status_code=403, detail="widget_token invalido")
    session_id = public_widget_session_id(payload.widget_id, payload.session_id)
    try:
        answer = runtime.agent_service.resolve_action_turn(agent=agent, action_id=action_id, session_id=session_id, decision=decision,
                                                           edits=payload.args, channel="widget_public")
    except ActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return PublicWidgetChatResponsePayload(
        widget_id=payload.widget_id, session_id=session_id, answer=answer.answer, sources=answer.sources, route=answer.route,
        intent_label=answer.intent_label, response_mode=answer.response_mode, pending_action=answer.pending_action, tool_calls=answer.tool_calls,
        display_blocks=answer.display_blocks,
    )
