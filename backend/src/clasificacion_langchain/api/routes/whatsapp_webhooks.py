"""
Webhooks de WhatsApp Cloud API.

Fase 24 (conexion del tenant):
- GET  /webhooks/whatsapp/{app_key}   verificacion de Meta con el verify token de ESA conexion (marca verified_at)
- POST /webhooks/whatsapp/{app_key}   valida X-Hub-Signature-256 con el App Secret de la conexion (sin App Secret se acepta
                                      y queda "firma no verificada"); enruta por app_key + phone_number_id al agente vinculado.
Ruta antigua por agente (se mantiene, compatibilidad):
- GET|POST /internal/ai/agents/{agent_id}/channels/whatsapp/webhook  acepta el verify token del archivo antiguo o el de la
                                      conexion vinculada; si la conexion tiene App Secret tambien exige la firma.
Ambas usan idempotencia persistente (SQLite) por id de mensaje y responden con el token de la conexion.
"""

from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from clasificacion_langchain.channels.idempotency import InMemoryIdempotencyStore
from clasificacion_langchain.channels.whatsapp import parse_whatsapp_messages
from clasificacion_langchain.channels.whatsapp_connections import get_service, signature_valid
from clasificacion_langchain.channels.whatsapp_send import send_whatsapp_reply

from ..dependencies import get_runtime


logger = logging.getLogger(__name__)

router = APIRouter(tags=["whatsapp-webhooks"])
_wa_idempotency = InMemoryIdempotencyStore(ttl_seconds=300)  # respaldo si no hay servicio de conexiones


def _find_agent_by_phone_number_id(runtime, phone_number_id: str):
    for agent in runtime.agent_service.repository.list_all_agents():
        config = runtime.agent_service.get_whatsapp_channel_config(agent)
        if str(config.get("phone_number_id") or "").strip() == phone_number_id:
            return agent
    return None


def _check_signature(service, row, raw: bytes, header: str | None) -> None:
    """Con App Secret: firma obligatoria y valida (403 si no). Sin App Secret: se acepta y se marca "no_verificada"."""
    app_secret = service.secrets(row).get("app_secret") if row is not None else None
    if not app_secret:
        if row is not None:
            service.store.update(row["connection_id"], last_signature="no_verificada")
        return
    if not signature_valid(app_secret, raw, header):
        service.store.update(row["connection_id"], last_signature="invalida")
        raise HTTPException(status_code=403, detail="Firma X-Hub-Signature-256 invalida")
    service.store.update(row["connection_id"], last_signature="valida")


def _is_new(service, message_id: str, connection_id: str | None) -> bool:
    if not message_id:
        return True
    if service is not None:
        return service.store.mark_message(message_id, connection_id)
    return _wa_idempotency.mark_if_new(message_id)


def _handle_messages(runtime, agent, payload: dict, expected_phone: str, service, row) -> dict[str, object]:
    messages = parse_whatsapp_messages(payload)
    processed = 0
    sent = 0
    for incoming in messages:
        if incoming.phone_number_id and incoming.phone_number_id != expected_phone:
            continue
        if not _is_new(service, incoming.message_id, row["connection_id"] if row else None):
            continue
        processed += 1
        if row is not None:
            service.store.update(row["connection_id"], last_inbound_at=int(time.time()))
        if agent is None or incoming.message_type != "text" or not incoming.text.strip():
            continue

        # Si una persona ya tomo esta conversacion (ver /conversations/{id}/takeover),
        # el bot no responde: solo se registra el mensaje entrante para que la
        # persona lo vea en la consola.
        status = runtime.chat_audit_service.get_conversation_status(
            company_id=agent.company_id,
            agent_id=agent.agent_id,
            session_id=incoming.session_id,
            channel="whatsapp",
        )
        if status == "human_active":
            runtime.chat_audit_service.add_customer_message(
                company_id=agent.company_id,
                agent_id=agent.agent_id,
                session_id=incoming.session_id,
                channel="whatsapp",
                message_text=incoming.text,
                external_user_id=incoming.from_number,
            )
            continue

        from clasificacion_langchain.memory import MemorySubject

        answer = runtime.agent_service.chat(
            agent=agent,
            message=incoming.text,
            company_id=agent.company_id,
            session_id=incoming.session_id,
            external_user_id=incoming.from_number,
            channel="whatsapp",
            # Fase 21: en WhatsApp la persona es su numero (verificado por Meta).
            subject=MemorySubject("phone", str(incoming.from_number), True),
        )
        if send_whatsapp_reply(phone_number_id=incoming.phone_number_id or expected_phone, to_number=incoming.from_number, text=answer.answer):
            sent += 1
    return {"status": "ok", "processed": processed, "sent": sent}


# ------------------------------------------------------------ ruta por conexion (fase 24)


@router.get("/webhooks/whatsapp/{app_key}", response_class=PlainTextResponse)
def verify_connection_webhook(
    app_key: str,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> str:
    service = get_service()
    row = service.store.by_app_key(app_key) if service is not None else None
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook de WhatsApp no encontrado")
    if hub_mode != "subscribe" or not hub_verify_token or hub_verify_token != row["verify_token"]:
        raise HTTPException(status_code=403, detail="Verificacion de webhook invalida")
    service.store.update(row["connection_id"], verified_at=int(time.time()))
    return str(hub_challenge or "")


@router.post("/webhooks/whatsapp/{app_key}")
async def receive_connection_webhook(app_key: str, request: Request) -> dict[str, object]:
    service = get_service()
    row = service.store.by_app_key(app_key) if service is not None else None
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook de WhatsApp no encontrado")
    raw = await request.body()
    _check_signature(service, row, raw, request.headers.get("x-hub-signature-256"))
    try:
        payload = json.loads(raw or b"{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Cuerpo JSON invalido") from exc
    runtime = get_runtime(request)
    agent = runtime.agent_service.repository.get_agent(row["agent_id"]) if row.get("agent_id") else None
    if agent is not None and agent.company_id != row["company_id"]:
        agent = None  # nunca responder con un agente de otro tenant
    return _handle_messages(runtime, agent, payload if isinstance(payload, dict) else {}, row["phone_number_id"], service, row)


# ---------------------------------------------------------- ruta antigua por agente


def _legacy_connection(service, agent):
    row = service.store.by_agent(agent.agent_id) if service is not None else None
    return row if row is not None and row["company_id"] == agent.company_id else None


@router.get("/internal/ai/agents/{agent_id}/channels/whatsapp/webhook", response_class=PlainTextResponse)
def verify_whatsapp_webhook(
    agent_id: str,
    request: Request,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> str:
    runtime = get_runtime(request)
    agent = runtime.agent_service.repository.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    service = get_service()
    row = _legacy_connection(service, agent)
    config = runtime.agent_service.get_whatsapp_channel_config(agent)
    accepted = {str(config.get("verify_token") or "").strip(), (row or {}).get("verify_token") or ""} - {""}
    if hub_mode != "subscribe" or not hub_verify_token or hub_verify_token not in accepted:
        raise HTTPException(status_code=403, detail="Verificacion de webhook invalida")
    if row is not None:
        service.store.update(row["connection_id"], verified_at=int(time.time()))
    return str(hub_challenge or "")


@router.post("/internal/ai/agents/{agent_id}/channels/whatsapp/webhook")
async def receive_whatsapp_webhook(agent_id: str, request: Request) -> dict[str, object]:
    runtime = get_runtime(request)
    agent = runtime.agent_service.repository.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    service = get_service()
    row = _legacy_connection(service, agent)
    raw = await request.body()
    if row is not None:
        _check_signature(service, row, raw, request.headers.get("x-hub-signature-256"))
    try:
        payload = json.loads(raw or b"{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Cuerpo JSON invalido") from exc
    expected = row["phone_number_id"] if row is not None else str(runtime.agent_service.get_whatsapp_channel_config(agent).get("phone_number_id") or "")
    return _handle_messages(runtime, agent, payload if isinstance(payload, dict) else {}, expected, service, row)
