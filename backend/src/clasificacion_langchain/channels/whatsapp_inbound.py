"""
Mensajes entrantes de WhatsApp: acuses de Meta, idempotencia y respuesta del agente.

El webhook (api/routes/whatsapp_webhooks.py) valida firma y conexion y llama a `handle_webhook_payload`. Con la cola
durable (operations/background_jobs.py) cada mensaje se encola como `whatsapp_inbound` y el webhook responde al tiro:
si el motor se reinicia el mensaje no se pierde y Meta no reintenta por demora. Sin cola se responde en linea.
La respuesta sale por la bandeja de salida con reintentos (channels/whatsapp_delivery.py).
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict
from typing import Callable

from clasificacion_langchain.channels.whatsapp import IncomingWhatsAppMessage, parse_whatsapp_messages
from clasificacion_langchain.channels.whatsapp_send import send_whatsapp_reply

logger = logging.getLogger(__name__)

INBOUND_JOB_KIND = "whatsapp_inbound"


def handle_webhook_payload(runtime, agent, payload: dict, expected_phone: str, service, row,
                           is_new: Callable[[str, str | None], bool]) -> dict[str, object]:
    """Acuses de Meta + mensajes entrantes. Con cola durable el mensaje se responde en segundo plano (el webhook vuelve al tiro)."""
    from clasificacion_langchain.channels.whatsapp_delivery import get_delivery

    delivery = get_delivery()
    statuses = delivery.apply_statuses(payload) if delivery is not None else 0
    messages = parse_whatsapp_messages(payload)
    processed = 0
    sent = 0
    queued = 0
    jobs = getattr(runtime, "background_jobs", None)
    for incoming in messages:
        if incoming.phone_number_id and incoming.phone_number_id != expected_phone:
            continue
        if not is_new(incoming.message_id, row["connection_id"] if row else None):
            continue
        processed += 1
        if row is not None:
            service.store.update(row["connection_id"], last_inbound_at=int(time.time()))
        if agent is None:
            continue
        # El dueno del agente (numero en la conexion + firma de Meta verificada): su asistente, no un cliente.
        is_owner = getattr(service, "is_owner", None)
        owner = bool(is_owner(row, incoming.from_number)) if callable(is_owner) else False
        if not owner and row is not None and row.get("owner_only"):
            # Asistente personal: lo que escribe cualquier otro numero no llega al agente ni a su memoria.
            logger.info("whatsapp_non_owner_ignored connection_id=%s", row["connection_id"])
            continue
        is_audio = incoming.message_type in {"audio", "voice"} and bool(incoming.media_id)
        is_button = owner and incoming.message_type == "button"
        if not is_audio and not is_button and (incoming.message_type != "text" or not incoming.text.strip()):
            continue
        if jobs is not None and jobs.durable and INBOUND_JOB_KIND in jobs.handlers:
            jobs.submit(INBOUND_JOB_KIND, company_id=agent.company_id, agent_id=agent.agent_id, payload={
                "agent_id": agent.agent_id, "company_id": agent.company_id, "expected_phone": expected_phone,
                "connection_id": row["connection_id"] if row is not None else None, "incoming": asdict(incoming),
                "owner": owner,
            })
            queued += 1
            continue
        if process_incoming(runtime, agent, incoming, expected_phone, owner=owner):
            sent += 1
    return {"status": "ok", "processed": processed, "sent": sent, "queued": queued, "statuses": statuses}


def process_incoming(runtime, agent, incoming: IncomingWhatsAppMessage, expected_phone: str, owner: bool = False) -> bool:
    """Responde un mensaje entrante (en el webhook o en el worker). True si la respuesta quedo aceptada o en reintento."""
    incoming.phone_number_id = incoming.phone_number_id or expected_phone
    if incoming.message_type in {"audio", "voice"} and not incoming.text:
        text = _transcribe_audio(runtime, agent, incoming, expected_phone)
        if not text:
            return send_whatsapp_reply(phone_number_id=incoming.phone_number_id or expected_phone, to_number=incoming.from_number,
                                       text="No pude escuchar bien tu audio. ¿Me lo puedes escribir?", agent_id=agent.agent_id,
                                       session_id=incoming.session_id)
        incoming.text = text
    if owner:
        from clasificacion_langchain.channels.whatsapp_connections import get_service
        from clasificacion_langchain.channels.whatsapp_owner import handle_owner_message

        service = get_service()
        row = service.store.by_phone(incoming.phone_number_id) if service is not None else None
        return handle_owner_message(runtime, agent, incoming, row)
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
        return False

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
    return send_whatsapp_reply(phone_number_id=incoming.phone_number_id or expected_phone, to_number=incoming.from_number, text=answer.answer,
                               agent_id=agent.agent_id, session_id=incoming.session_id)


def _transcribe_audio(runtime, agent, incoming: IncomingWhatsAppMessage, expected_phone: str) -> str:
    """Audio de WhatsApp -> texto: se baja con el token de la conexion y se transcribe con el STT del canal de voz
    (clave OpenAI del tenant o modelo local). Reemplaza a la ruta de transcripcion del gateway externo."""
    from clasificacion_langchain.channels.voice.providers import transcribe
    from clasificacion_langchain.channels.whatsapp_connections import get_service
    from clasificacion_langchain.settings.llm_keys import tenant_scope

    service = get_service()
    row = service.store.by_phone(incoming.phone_number_id or expected_phone) if service is not None else None
    if row is None or row.get("company_id") != agent.company_id:
        logger.warning("whatsapp_audio_skipped agent_id=%s reason=no_connection", agent.agent_id)
        return ""
    try:
        audio, mime_type = service.client(row).download_media(str(incoming.media_id))
        with tenant_scope(agent.company_id):
            api_key = runtime.agent_service._tenant_openai_api_key(agent.company_id)  # noqa: SLF001 - mismo resolver que el chat
            text, provider = transcribe(audio, incoming.mime_type or mime_type, api_key=api_key)
    except Exception as exc:  # noqa: BLE001 - el cliente recibe un aviso en vez de silencio
        logger.warning("whatsapp_audio_transcription_failed agent_id=%s detail=%s", agent.agent_id, exc)
        return ""
    logger.info("whatsapp_audio_transcribed agent_id=%s provider=%s chars=%s", agent.agent_id, provider, len(text or ""))
    return (text or "").strip()


def register_inbound_job(runtime) -> None:
    """Handler de la cola: recarga el agente y responde el mensaje (payload con ids, nunca objetos)."""
    jobs = getattr(runtime, "background_jobs", None)
    if jobs is None or not jobs.durable:
        return

    def handle(payload: dict) -> None:
        agent = runtime.agent_service.repository.get_agent(payload["agent_id"])
        if agent is None or agent.company_id != payload.get("company_id"):
            logger.info("whatsapp_inbound_job_skipped agent_id=%s reason=agent_not_found", payload.get("agent_id"))
            return
        process_incoming(runtime, agent, IncomingWhatsAppMessage(**payload["incoming"]), payload.get("expected_phone") or "",
                         owner=bool(payload.get("owner")))

    jobs.register(INBOUND_JOB_KIND, handle)
