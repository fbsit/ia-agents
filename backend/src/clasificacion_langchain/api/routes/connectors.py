"""
Rutas de conectores nativos (fase 16).

Internas (firmadas por el gateway, /api/internal/ai/...):
- GET    /connections                           cuentas del tenant + estado de configuracion
- POST   /connections/{provider}/authorize-url  URL OAuth (state firmado por Spring)
- POST   /connections/{provider}/exchange       canje del codigo y guardado cifrado
- POST   /connections/{id}/test                 ping real (Gmail getProfile / Slack auth.test)
- DELETE /connections/{id}                      revoca en el proveedor y marca revocada
- GET    /connections/{id}/slack/channels       canales para el selector del inspector
- PUT    /runtime/flows/{flow_id}/triggers      registro de disparadores del flujo publicado
- GET    /runtime/flows/{flow_id}/triggers      estado de esos registros

Publicas (/api/webhooks/...):
- POST /webhooks/slack/events   Events API (firma v0 + ventana de 5 min sobre el cuerpo crudo)
- POST /webhooks/gmail/push     push de Pub/Sub (token compartido en query)
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from clasificacion_langchain.connectors import slack_api
from clasificacion_langchain.connectors.errors import ConnectorConfigError, ConnectorError
from clasificacion_langchain.flows import FlowValidationError
from clasificacion_langchain.flows.runtime import FlowRuntimeError, normalize_skills, parse_graph_definition

from ..dependencies import get_runtime
from .internal import internal_context

router = APIRouter(prefix="/internal/ai", tags=["connectors"])
public_router = APIRouter(prefix="/webhooks", tags=["connector-webhooks"])

PROVIDERS = {"gmail", "slack"}


class AuthorizeUrlPayload(BaseModel):
    state: str
    nonce: str
    redirect_uri: str
    # Fase 18: "workspace" amplia permisos de Google (Calendar, Drive, Sheets).
    scope_set: str | None = None


class ExchangePayload(BaseModel):
    code: str
    nonce: str
    redirect_uri: str


class TriggerSyncPayload(BaseModel):
    version: int = 0
    definition: Any | None = None
    skills: dict[str, Any] | None = None
    active: bool = True
    flow_name: str | None = None


def _service(request: Request):
    service = getattr(get_runtime(request), "connection_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Los conectores no estan disponibles (fallo al iniciar el almacen de conexiones)")
    return service


def _provider(provider: str) -> str:
    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail=f"Proveedor no soportado: {provider}")
    return provider


def _http(exc: ConnectorError) -> HTTPException:
    if isinstance(exc, ConnectorConfigError):
        return HTTPException(status_code=409, detail=str(exc))
    if exc.status_code in {400, 404, 409}:
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/connections")
def list_connections(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    service = _service(request)
    return {
        "items": service.list_public(company_id=company_id, org_id=org_id),
        "providers": service.providers_status(company_id, org_id),
    }


class AppPayload(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None
    signing_secret: str | None = None
    pubsub_topic: str | None = None
    push_token: str | None = None
    rotate_app_key: bool = False


@router.get("/connections/apps")
def list_apps(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    """Apps OAuth propias del tenant (sin secretos: solo pistas enmascaradas) y fuente efectiva."""
    company_id, org_id, _, _ = context
    return {"providers": _service(request).providers_status(company_id, org_id)}


@router.put("/connections/apps/{provider}")
def save_app(provider: str, payload: AppPayload, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    try:
        return _service(request).save_app(_provider(provider), company_id=company_id, org_id=org_id, user_id=user_id, payload=payload.model_dump())
    except ConnectorError as exc:
        raise _http(exc) from exc


@router.delete("/connections/apps/{provider}")
def delete_app(provider: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    try:
        return _service(request).delete_app(_provider(provider), company_id=company_id, org_id=org_id)
    except ConnectorError as exc:
        raise _http(exc) from exc


@router.post("/connections/{provider}/authorize-url")
def authorize_url(provider: str, payload: AuthorizeUrlPayload, request: Request,
                  context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    try:
        url = _service(request).authorization_url(
            provider=_provider(provider), org_id=org_id, company_id=company_id, user_id=user_id,
            state=payload.state, nonce=payload.nonce, redirect_uri=payload.redirect_uri,
            scope_set=payload.scope_set if payload.scope_set in {"gmail", "workspace"} else "gmail",
        )
    except ConnectorError as exc:
        raise _http(exc) from exc
    return {"provider": provider, "authorization_url": url}


@router.post("/connections/{provider}/exchange")
def exchange(provider: str, payload: ExchangePayload, request: Request,
             context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    try:
        return _service(request).exchange(
            provider=_provider(provider), code=payload.code, nonce=payload.nonce, org_id=org_id,
            company_id=company_id, user_id=user_id, redirect_uri=payload.redirect_uri,
        )
    except ConnectorError as exc:
        raise _http(exc) from exc


@router.post("/connections/{connection_id}/test")
def test_connection(connection_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    try:
        return _service(request).test(connection_id, company_id=company_id, org_id=org_id)
    except ConnectorError as exc:
        raise _http(exc) from exc


@router.delete("/connections/{connection_id}")
def delete_connection(connection_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    try:
        return _service(request).revoke(connection_id, company_id=company_id, org_id=org_id)
    except ConnectorError as exc:
        raise _http(exc) from exc


@router.get("/connections/{connection_id}/slack/channels")
def slack_channels(connection_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    service = _service(request)
    try:
        row = service.require(connection_id, company_id=company_id, org_id=org_id, provider="slack")
        channels = service.call(row, lambda client, token: slack_api.list_channels(client, token), timeout_s=15)
    except ConnectorError as exc:
        raise _http(exc) from exc
    return {"connection_id": connection_id, "channels": channels}


@router.put("/runtime/flows/{flow_id}/triggers")
def sync_triggers(flow_id: str, payload: TriggerSyncPayload, request: Request,
                  context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    trigger_runtime = getattr(runtime, "trigger_runtime", None)
    if trigger_runtime is None:
        raise HTTPException(status_code=503, detail="El runtime de disparadores no esta disponible")
    try:
        graph = parse_graph_definition(payload.definition) if payload.definition is not None else None
        return trigger_runtime.sync_flow(
            flow_id=flow_id, company_id=company_id, org_id=org_id, user_id=user_id, version=payload.version,
            graph=graph, skills={key: value for key, value in normalize_skills(payload.skills or {}).items()},
            active=payload.active and graph is not None, flow_name=payload.flow_name,
        )
    except (FlowValidationError, FlowRuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runtime/flows/{flow_id}/triggers")
def list_triggers(flow_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, _, _, _ = context
    service = _service(request)
    items = [
        {key: reg.get(key) for key in ("flow_id", "node_id", "provider", "connection_id", "version", "last_run_at", "last_error", "updated_at")}
        for reg in service.store.list_registrations(company_id=company_id, flow_id=flow_id)
    ]
    return {"flow_id": flow_id, "items": items}


# ------------------------------------------------------------------ webhooks


async def _slack_events(request: Request, secret: str, tenant: tuple[str, str] | None):
    body = await request.body()  # bytes exactos: la firma se calcula sobre el cuerpo crudo
    ok, reason = slack_api.verify_signature(
        signing_secret=secret,
        timestamp=request.headers.get("x-slack-request-timestamp"),
        body=body,
        signature=request.headers.get("x-slack-signature"),
    )
    if not ok:
        return JSONResponse(status_code=401, content={"detail": reason})
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"detail": "Cuerpo JSON invalido"})
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"detail": "Cuerpo JSON invalido"})
    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge")}
    trigger_runtime = getattr(get_runtime(request), "trigger_runtime", None)
    if trigger_runtime is None:
        return JSONResponse(status_code=503, content={"detail": "Disparadores no disponibles"})
    result = await asyncio.to_thread(trigger_runtime.handle_slack_event, payload, tenant)
    if request.headers.get("x-slack-retry-num"):
        result["retry"] = request.headers.get("x-slack-retry-num")
    return result


@public_router.post("/slack/events")
async def slack_events(request: Request):
    """URL global: credencial de Slack de la plataforma (SLACK_SIGNING_SECRET)."""
    secret = os.getenv("SLACK_SIGNING_SECRET", "").strip()
    if not secret:
        return JSONResponse(status_code=503, content={"detail": "Falta SLACK_SIGNING_SECRET en el AI Engine"})
    return await _slack_events(request, secret, None)


@public_router.post("/slack/events/{app_key}")
async def slack_events_tenant(app_key: str, request: Request):
    """URL por tenant: la app_key opaca identifica la app de Slack del tenant y su signing secret."""
    service = _service(request)
    app = service.app_by_key(app_key, "slack")
    secret = service.cipher.decrypt(app.get("signing_secret_enc")) if app else None
    if not app or not secret:
        # Misma respuesta para clave inexistente o app sin signing secret: no se revela que tenants existen.
        return JSONResponse(status_code=404, content={"detail": "App de Slack no encontrada o sin signing secret"})
    return await _slack_events(request, secret, (app["company_id"], app["org_id"]))


async def _gmail_push(request: Request, expected: str, tenant: tuple[str, str] | None):
    provided = request.query_params.get("token", "")
    if not hmac.compare_digest(expected, provided):
        return JSONResponse(status_code=401, content={"detail": "Token de push invalido"})
    try:
        envelope = await request.json()
        data = envelope["message"]["data"]
        decoded = json.loads(base64.b64decode(data + "=" * (-len(data) % 4)).decode("utf-8"))
        email = str(decoded["emailAddress"])
    except (ValueError, KeyError, TypeError):
        return JSONResponse(status_code=400, content={"detail": "Mensaje de Pub/Sub invalido"})
    trigger_runtime = getattr(get_runtime(request), "trigger_runtime", None)
    if trigger_runtime is None:
        return JSONResponse(status_code=503, content={"detail": "Disparadores no disponibles"})
    polled = await asyncio.to_thread(trigger_runtime.handle_gmail_push, email, str(decoded.get("historyId") or ""), tenant)
    return {"received": True, "connections": len(polled)}


@public_router.post("/gmail/push")
async def gmail_push(request: Request):
    expected = os.getenv("GMAIL_PUSH_TOKEN", "").strip()
    if not expected:
        return JSONResponse(status_code=503, content={"detail": "Falta GMAIL_PUSH_TOKEN en el AI Engine"})
    return await _gmail_push(request, expected, None)


@public_router.post("/gmail/push/{app_key}")
async def gmail_push_tenant(app_key: str, request: Request):
    service = _service(request)
    app = service.app_by_key(app_key, "gmail")
    expected = service.cipher.decrypt(app.get("push_token_enc")) if app else None
    if not app or not expected:
        return JSONResponse(status_code=404, content={"detail": "App de Gmail no encontrada o sin token de push"})
    return await _gmail_push(request, expected, (app["company_id"], app["org_id"]))
