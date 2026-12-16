"""
Fase 22: comercio por proveedor (internas, gateway firmado, /api/internal/ai/...). Todo acotado al tenant.

Tiendas (Tenant > Conexiones > Tienda):
- GET  /commerce/providers                         proveedores registrados y su formulario de configuracion
- GET  /connections/stores                         conexiones de tienda del tenant (sin secretos)
- POST /connections/stores                         crear
- GET|PUT|DELETE /connections/stores/{id}
- POST /connections/stores/{id}/test               prueba de lectura (buscar un producto)
- POST /connections/stores/{id}/test-tool          probar una herramienta (las que escriben piden confirm_write)
- POST /connections/stores/migrate-legacy          crea la tienda ClubHx desde CLUBHX_* y los campos clubhx_* (idempotente)
Flujo de compra y agente:
- GET  /commerce/workflow/default-graph            grafo estandar "Flujo de compra" (con marcador); ?provider_key= el del proveedor
- GET  /commerce/workflow/provider-graphs          (fase 23) flujos propios de los proveedores de las tiendas activas del tenant
                                                   (Spring los crea y publica una vez, idempotente por marcador)
- GET  /commerce/workflows                         (fase 23) flujos de compra publicados del tenant: proveedor, version,
                                                   tiendas que lo usan y agentes vinculados (explicito o automatico)
- GET|PUT /agents/{id}/commerce                    conexion de tienda + flujo de compra del agente; capacidades y etapas efectivas
- POST /agents/{id}/commerce/simulate              simula un turno con el proveedor real (solo lectura salvo allow_writes)
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context

router = APIRouter(prefix="/internal/ai", tags=["commerce"])


def _commerce(request: Request):
    return get_runtime(request).agent_service.commerce()


def _fail(exc: Exception) -> HTTPException:
    return HTTPException(status_code=int(getattr(exc, "status_code", 400) or 400), detail=str(exc))


class ToolTestPayload(BaseModel):
    tool: str = Field(min_length=3, max_length=60)
    arguments: dict[str, Any] = Field(default_factory=dict)
    confirm_write: bool = False


class AgentCommercePayload(BaseModel):
    enabled: bool = True
    connection_id: str | None = None
    flow_id: str | None = None


class SimulatePayload(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(min_length=1, max_length=120)
    channel: str = "widget_public"
    allow_writes: bool = False


@router.get("/commerce/providers")
def providers(_context=Depends(internal_context)) -> dict[str, Any]:
    from clasificacion_langchain.commerce.domain.capabilities import CAPABILITY_LABELS
    from clasificacion_langchain.commerce.domain.types import STRUCTURED_TOOL_NAMES
    from clasificacion_langchain.commerce.providers import registry

    return {"providers": [spec.public() for spec in registry.all_specs()], "capabilities": CAPABILITY_LABELS,
            "tools": [name for name in STRUCTURED_TOOL_NAMES if name] + ["create_checkout_link", "send_whatsapp"]}


@router.get("/connections/stores")
def list_stores(request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    return {"items": _commerce(request).stores.list(company_id=company_id, org_id=org_id)}


@router.post("/connections/stores/migrate-legacy")
def migrate_legacy(request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    agents = runtime.agent_service.repository.list_agents({org_id}, company_id=company_id)
    result = _commerce(request).stores.migrate_legacy(company_id=company_id, org_id=org_id, user_id=user_id, agents=agents, env=dict(os.environ))
    return result


@router.post("/connections/stores")
def create_store(payload: dict[str, Any], request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, user_id, _ = context
    try:
        return _commerce(request).stores.save(company_id=company_id, org_id=org_id, user_id=user_id, payload=payload)
    except ValueError as exc:
        raise _fail(exc) from exc


@router.get("/connections/stores/{connection_id}")
def get_store(connection_id: str, request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    stores = _commerce(request).stores
    try:
        return stores.public(stores.require(connection_id, company_id=company_id, org_id=org_id))
    except ValueError as exc:
        raise _fail(exc) from exc


@router.put("/connections/stores/{connection_id}")
def update_store(connection_id: str, payload: dict[str, Any], request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, user_id, _ = context
    try:
        return _commerce(request).stores.save(company_id=company_id, org_id=org_id, user_id=user_id, payload=payload, connection_id=connection_id)
    except ValueError as exc:
        raise _fail(exc) from exc


@router.delete("/connections/stores/{connection_id}")
def delete_store(connection_id: str, request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    try:
        _commerce(request).stores.delete(connection_id, company_id=company_id, org_id=org_id)
    except ValueError as exc:
        raise _fail(exc) from exc
    return {"deleted": connection_id}


@router.post("/connections/stores/{connection_id}/test")
def test_store(connection_id: str, request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    try:
        return _commerce(request).stores.test(connection_id, company_id=company_id, org_id=org_id)
    except ValueError as exc:
        raise _fail(exc) from exc


@router.post("/connections/stores/{connection_id}/test-tool")
def test_tool(connection_id: str, payload: ToolTestPayload, request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    company_id, org_id, _, _ = context
    try:
        return _commerce(request).stores.test_tool(connection_id, company_id=company_id, org_id=org_id, tool=payload.tool,
                                                   arguments=payload.arguments, confirm_write=payload.confirm_write)
    except ValueError as exc:
        raise _fail(exc) from exc


def _workflow_package(provider_key: str | None = None) -> dict[str, Any]:
    from clasificacion_langchain.commerce.domain.workflow import (
        CHANNEL_BEHAVIORS, FIXED_GUARDS, GUARD_TOGGLES, STAGE_CATALOG, STAGE_ORDER, default_graph as build, provider_marker,
    )
    from clasificacion_langchain.commerce.providers import registry
    from clasificacion_langchain.commerce.providers.base import ProviderSettings

    spec = None
    if provider_key:
        try:
            spec = registry.get_spec(provider_key)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if spec.workflow is None:
            spec = None
    marker = provider_marker(spec.key if spec else None)
    if spec is not None:
        # Capacidades "posibles" del proveedor (con todos los opcionales encendidos): solo se rotulan como
        # "gestionado por" las etapas que el proveedor nunca cubre; el resto lo ajusta cada conexion en ejecucion.
        potential = None
        if spec.workflow.get("apply_capabilities", True):
            potential = spec.capabilities(ProviderSettings(base_url="", config={"shipping_quote": "si"},
                                                           secrets={field.name: "x" for field in spec.fields if field.secret}))
        graph = build(spec.key, spec.workflow, potential)
        name = str(spec.workflow.get("name") or f"Flujo de compra · {spec.label}")
        description = (f"Flujo de compra para tiendas {spec.label}: lo que resuelve el checkout de {spec.label} no se pide en el chat. {marker}")
    else:
        graph = build()
        name = "Flujo de compra"
        description = f"Etapas del checkout conversacional: el motor de compra lee esta configuracion al publicarla. {marker}"
    return {
        "name": name, "description": description, "marker": marker, "provider_key": spec.key if spec else None, "graph": graph,
        "brand": {"key": spec.key, "label": spec.label, **(spec.brand or {})} if spec else None,
        "catalog": {key: {"label": STAGE_CATALOG[key]["label"], "mandatory": STAGE_CATALOG[key]["mandatory"],
                          "capability": STAGE_CATALOG[key].get("capability"), "slots": STAGE_CATALOG[key]["slots"]} for key in STAGE_ORDER},
        "guards": GUARD_TOGGLES, "fixed_guards": FIXED_GUARDS, "channel_behaviors": {k: list(v) for k, v in CHANNEL_BEHAVIORS.items()},
    }


@router.get("/commerce/workflow/default-graph")
def default_graph(provider_key: str | None = None, _context=Depends(internal_context)) -> dict[str, Any]:
    return _workflow_package(provider_key)


@router.get("/commerce/workflow/provider-graphs")
def provider_graphs(request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    """Un flujo por proveedor con flujo propio que tenga al menos una tienda activa en el tenant."""
    from clasificacion_langchain.commerce.providers import registry

    company_id, org_id, _, _ = context
    keys: list[str] = []
    for row in _commerce(request).stores.store.list(company_id=company_id, org_id=org_id):
        if row["status"] != "active" or row["provider_key"] in keys:
            continue
        try:
            if registry.get_spec(row["provider_key"]).workflow is not None:
                keys.append(row["provider_key"])
        except KeyError:
            continue
    return {"items": [_workflow_package(key) for key in keys]}


def _effective_bindings(service: Any, runtime: Any, company_id: str, org_id: str) -> list[dict[str, Any]]:
    """Agente -> flujo efectivo (vinculo explicito o automatico por proveedor de la tienda), sin construir proveedores."""
    from clasificacion_langchain.commerce.providers import registry

    rows = {row["connection_id"]: row for row in service.stores.store.list(company_id=company_id, org_id=org_id)}
    bindings = []
    for agent in runtime.agent_service.repository.list_agents({org_id}, company_id=company_id):
        settings = service.agent_settings.get(agent) or {}
        if settings and not settings.get("enabled", 1):
            continue
        row = rows.get(settings.get("connection_id") or "")
        if row is not None:
            provider_key, connection = row["provider_key"], {"connection_id": row["connection_id"], "label": row["label"], "status": row["status"]}
        elif str(getattr(agent, "clubhx_tenant_id", "") or "").strip():
            provider_key, connection = "clubhx", None  # configuracion antigua (CLUBHX_* / campos del agente)
        else:
            continue
        flow_id = settings.get("flow_id")
        mode = "explicito" if flow_id else "automatico"
        if not flow_id:
            try:
                has_own = registry.get_spec(provider_key).workflow is not None
            except KeyError:
                has_own = False
            definition = service.workflows.get(company_id=company_id, org_id=org_id, flow_id=None, provider_key=provider_key if has_own else None)
            flow_id = definition.flow_id if definition else None
        bindings.append({"agent_id": agent.agent_id, "agent_name": agent.name, "provider_key": provider_key, "connection": connection,
                         "flow_id": flow_id, "mode": mode})
    return bindings


@router.get("/commerce/workflows")
def list_workflows(request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    from clasificacion_langchain.commerce.providers import registry

    company_id, org_id, _, _ = context
    service = _commerce(request)
    bindings = _effective_bindings(service, get_runtime(request), company_id, org_id)
    connections = service.stores.store.list(company_id=company_id, org_id=org_id)
    generic_providers = {spec.key for spec in registry.all_specs() if spec.workflow is None}
    labels = {spec.key: spec.label for spec in registry.all_specs()}
    brands = _brands()
    items = []
    for row in service.workflows.list(company_id=company_id, org_id=org_id):
        provider_key = row.get("provider_key") or ""
        used_by = [item for item in connections if (item["provider_key"] == provider_key if provider_key else item["provider_key"] in generic_providers)]
        items.append({
            "flow_id": row["flow_id"], "name": row["flow_name"], "version": row["version"], "updated_at": row["updated_at"],
            "provider_key": provider_key or None, "provider_label": labels.get(provider_key) if provider_key else None,
            "connections": [{"connection_id": item["connection_id"], "label": item["label"], "provider_key": item["provider_key"],
                             "provider_label": labels.get(item["provider_key"], item["provider_key"]), "status": item["status"]} for item in used_by],
            "agents": [{"agent_id": item["agent_id"], "agent_name": item["agent_name"], "mode": item["mode"],
                        "connection": item["connection"]} for item in bindings if item["flow_id"] == row["flow_id"]],
        })
    return {"items": items, "provider_labels": labels, "brands": brands}


def _brands() -> dict[str, Any]:
    """Fase 25: identidad visual por proveedor ("" = flujo sin proveedor)."""
    from clasificacion_langchain.commerce.providers import registry
    from clasificacion_langchain.commerce.providers.base import DEFAULT_BRAND, NO_PROVIDER_BRAND

    brands: dict[str, Any] = {spec.key: {"key": spec.key, "label": spec.label, **(spec.brand or DEFAULT_BRAND)} for spec in registry.all_specs()}
    brands[""] = dict(NO_PROVIDER_BRAND)
    return brands


@router.get("/commerce/providers/brands")
def provider_brands(_context=Depends(internal_context)) -> dict[str, Any]:
    return {"brands": _brands()}


@router.post("/commerce/workflows/migrate-legacy")
def migrate_legacy_workflows(request: Request, context=Depends(internal_context)) -> dict[str, Any]:
    """
    Fase 25 (idempotente): cada flujo de compra generico heredado ([flujo-compra], sin proveedor) se asigna a un proveedor:
    1) si un agente lo usa con una tienda del tenant -> el proveedor de esa tienda;
    2) si no, y el tenant tiene exactamente una tienda -> ese proveedor;
    3) si no -> queda "Sin proveedor" (la consola muestra "Asigna una tienda").
    No se asigna a un proveedor que ya tiene su propio flujo en el tenant. Spring renombra el flujo y su marcador
    con la respuesta ({flow_id, provider_key, name, marker}).
    """
    from clasificacion_langchain.commerce.domain.workflow import provider_marker
    from clasificacion_langchain.commerce.providers import registry

    company_id, org_id, _, _ = context
    service = _commerce(request)
    labels = {spec.key: spec.label for spec in registry.all_specs()}
    stores = {row["connection_id"]: row for row in service.stores.store.list(company_id=company_id, org_id=org_id)}
    with service.agent_settings._connect() as conn:  # noqa: SLF001 - lectura acotada al tenant
        settings = [dict(row) for row in conn.execute("SELECT flow_id, connection_id FROM commerce_agent_settings WHERE company_id = ? AND org_id = ?",
                                                      (company_id, org_id)).fetchall()]
    rows = service.workflows.list(company_id=company_id, org_id=org_id)
    taken = {row["provider_key"] for row in rows if row.get("provider_key")}
    items = []
    for row in rows:
        if row.get("provider_key"):
            continue
        bound = {stores[item["connection_id"]]["provider_key"] for item in settings
                 if item.get("flow_id") == row["flow_id"] and item.get("connection_id") in stores}
        provider = next(iter(bound)) if len(bound) == 1 else None
        if provider is None and not bound and len(stores) == 1:
            provider = next(iter(stores.values()))["provider_key"]
        if provider is not None and (provider in taken or provider not in labels):
            provider = None
        if provider:
            spec = registry.get_spec(provider)
            name = str((spec.workflow or {}).get("name") or f"Flujo de compra · {labels[provider]}")
            service.workflows.set_provider(flow_id=row["flow_id"], company_id=company_id, provider_key=provider, flow_name=name)
            taken.add(provider)
        else:
            name = "Flujo de compra · Sin proveedor"
        items.append({"flow_id": row["flow_id"], "provider_key": provider, "provider_label": labels.get(provider or ""), "name": name,
                      "marker": provider_marker(provider)})
    return {"items": items}


def _agent(agent_id: str, request: Request, context=Depends(internal_context)):
    company_id, org_id, user_id, _ = context
    return _resolve_internal_agent(get_runtime(request), company_id, org_id, agent_id), user_id


def _agent_view(service: Any, agent: Any) -> dict[str, Any]:
    from clasificacion_langchain.commerce.domain.workflow import validate_workflow

    settings = service.agent_settings.get(agent) or {}
    resolved = service.factory.resolve(agent, agent.company_id)
    warnings: list[str] = []
    workflow = None
    capabilities = None
    if resolved.provider is not None:
        workflow = service.workflow_for(agent, resolved.provider, settings.get("flow_id"))
        capabilities = resolved.provider.capabilities().public()
        warnings.extend(validate_workflow(workflow))
    if resolved.source == "incomplete":
        warnings.append(resolved.detail or "La conexion de tienda esta incompleta")
    if resolved.source == "none":
        warnings.append("Sin tienda: asocia una conexion de tienda del tenant (Tenant > Conexiones > Tienda)")
    if resolved.source == "legacy_env":
        warnings.append("Usando la configuracion antigua (CLUBHX_* / campos del agente): migra a una conexion de tienda")
    return {
        "settings": {"enabled": bool(settings.get("enabled", 1)), "connection_id": settings.get("connection_id"), "flow_id": settings.get("flow_id")},
        # Fase 23: sin flujo elegido el agente usa el flujo propio del proveedor de su tienda (o el generico).
        "workflow_binding": "explicito" if settings.get("flow_id") else ("automatico" if workflow is not None and workflow.flow_id else "por_defecto"),
        "source": resolved.source, "connection": resolved.connection, "capabilities": capabilities,
        "workflow": workflow.public() if workflow else None, "warnings": warnings,
        "connections": service.stores.list(company_id=agent.company_id, org_id=agent.org_id),
        "workflows": service.workflows.list(company_id=agent.company_id, org_id=agent.org_id),
    }


@router.get("/agents/{agent_id}/commerce")
def get_agent_commerce(request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, _ = resolved
    return _agent_view(_commerce(request), agent)


@router.put("/agents/{agent_id}/commerce")
def put_agent_commerce(payload: AgentCommercePayload, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    agent, user_id = resolved
    service = _commerce(request)
    if payload.connection_id:
        try:
            service.stores.require(payload.connection_id, company_id=agent.company_id, org_id=agent.org_id)
        except ValueError as exc:
            raise _fail(exc) from exc
    if payload.flow_id and not any(item["flow_id"] == payload.flow_id for item in service.workflows.list(company_id=agent.company_id, org_id=agent.org_id)):
        raise HTTPException(status_code=400, detail="El flujo de compra no esta publicado en este tenant")
    service.agent_settings.save(agent, enabled=payload.enabled, connection_id=payload.connection_id or None, flow_id=payload.flow_id or None, user_id=user_id)
    return _agent_view(service, agent)


@router.post("/agents/{agent_id}/commerce/simulate")
def simulate(payload: SimulatePayload, request: Request, resolved=Depends(_agent)) -> dict[str, Any]:
    from clasificacion_langchain.agents.role_knowledge import build_role_context

    agent, _ = resolved
    runtime = get_runtime(request)
    turn = _commerce(request).handle(
        agent_service=runtime.agent_service, agent=agent, message=payload.message, company_id=agent.company_id,
        session_id=f"sim-{payload.session_id}", channel=payload.channel, user_id=f"sim-{payload.session_id}",
        role_context=build_role_context(agent=agent, channel=payload.channel), simulate=True, allow_writes=payload.allow_writes,
    )
    if turn.payload is not None:
        # Igual que en el chat: el estado del checkout avanza para el siguiente turno de la simulacion.
        from clasificacion_langchain.commerce.application import resolvers

        try:
            resolvers.update_agent_memory_from_payload(
                agent_id=agent.agent_id, company_id=agent.company_id, session_id=f"sim-{payload.session_id}", user_message=payload.message,
                answer=str(turn.payload.get("answer") or ""), payload=turn.payload, channel=payload.channel, reminder_recipient=None,
                agent_service=runtime.agent_service,
            )
        except Exception:  # noqa: BLE001
            pass
    return {
        "handled": turn.payload is not None, "source": turn.source,
        "answer": str((turn.payload or {}).get("answer") or ""), "redirect_to": (turn.payload or {}).get("redirect_to"),
        "checkout_stage": (turn.payload or {}).get("checkout_stage"), "products": (turn.payload or {}).get("products"),
        "trace": (turn.trace or {}).get("trace", []), "execution_id": (turn.trace or {}).get("execution_id"), "calls": turn.calls,
    }
