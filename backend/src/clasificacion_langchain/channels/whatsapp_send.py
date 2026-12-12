from __future__ import annotations

import logging
import os

from clasificacion_langchain.channels.meta_whatsapp_api import MetaWhatsAppClient

logger = logging.getLogger(__name__)


def send_whatsapp_reply(*, phone_number_id: str, to_number: str, text: str, agent_id: str | None = None,
                        session_id: str | None = None) -> bool:
    """
    Envia un mensaje de texto real a WhatsApp via la Graph API de Meta.
    Lo usan la respuesta automatica del bot y la respuesta humana (conversations/reply).

    Fase 24: si el numero (phone_number_id) es una conexion de WhatsApp del tenant, se usa SU access token y SU
    version de Graph API (y queda registrado el ultimo envio / error en la conexion). El token global
    WHATSAPP_ACCESS_TOKEN queda solo como respaldo para configuraciones antiguas por agente.
    Con conexion del tenant el envio pasa por la bandeja de salida (channels/whatsapp_delivery.py): queda registrado,
    se reintenta si el error es temporal y se mide con los acuses de Meta. True = aceptado o en reintento.
    No levanta excepcion: el llamador solo necesita saber si se pudo entregar o no.
    """
    from clasificacion_langchain.channels.whatsapp_delivery import get_delivery

    from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError, get_service

    service = get_service()
    row = service.store.by_phone(phone_number_id) if service is not None and phone_number_id else None
    if row is not None and service.secrets(row).get("access_token"):
        delivery = get_delivery()
        if delivery is not None:
            result = delivery.send(row, to_number, text, agent_id=agent_id, session_id=session_id)
            return result["status"] in {"accepted", "retrying"}
        try:
            service.send(row, to_number, text)
            return True
        except WhatsAppConnectionError as exc:
            logger.warning("whatsapp_send_failed connection_id=%s to=%s detail=%s", row["connection_id"], to_number, exc)
            return False
    access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    if not access_token:
        logger.warning("whatsapp_send_skipped reason=missing_access_token phone_number_id=%s", phone_number_id)
        return False
    client = MetaWhatsAppClient(access_token=access_token)
    try:
        client.send_text_message(phone_number_id=phone_number_id, to_number=to_number, text=text)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("whatsapp_send_failed phone_number_id=%s to=%s detail=%s", phone_number_id, to_number, exc)
        return False


def agent_phone_number_id(runtime, agent) -> str:
    """Numero que atiende el agente: el de su conexion de WhatsApp del tenant o, si no tiene, el de su config antigua."""
    from clasificacion_langchain.channels.whatsapp_connections import get_service

    service = get_service()
    row = service.store.by_agent(agent.agent_id) if service is not None else None
    if row is not None and row["company_id"] == agent.company_id:
        return row["phone_number_id"]
    try:
        return str(runtime.agent_service.get_whatsapp_channel_config(agent).get("phone_number_id") or "").strip()
    except Exception:  # noqa: BLE001
        return ""
