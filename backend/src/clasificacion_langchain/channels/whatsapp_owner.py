"""
El dueno del agente por WhatsApp: su asistente en el celular, no un cliente mas.

- Quien es el dueno: un numero de la lista ``owner_numbers`` de la conexion, y solo si la conexion tiene App Secret (Meta
  firma cada mensaje y el webhook rechaza firmas invalidas: nadie se hace pasar por ese numero).
- Sus mensajes (texto o audio) van al chat del agente en el canal ``mobile``: herramientas del dueno (correo, calendario,
  biblioteca, PC, rutinas, tareas), su memoria de la consola y respuestas largas. No pasan por el rol de vendedor.
- Las acciones pendientes llegan con botones. Una escritura normal se confirma con "Confirmar"; las que solo se aprueban
  con boton (y las propuestas de rutinas y tareas) con "Aprobar", igual que en la bandeja de la consola: un boton
  interactivo de WhatsApp trae el id que puso el motor, no texto que pueda inventar un modelo o un correo.
- Los avisos del agente (rutinas, planes de tareas, resultados, propuestas) tambien llegan al celular, con botones cuando
  hay algo que decidir. Meta solo deja escribir texto libre dentro de las 24 h desde el ultimo mensaje del dueno: fuera de
  esa ventana el aviso queda en la consola y en Jarvis de escritorio, como siempre.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

MOBILE_CHANNEL = "mobile"
TRUNCATED_SPEECH = "Te dejé el resto por escrito."  # cierre del audio cuando la respuesta no cabe entera
WINDOW_SECONDS = 24 * 3600 - 300  # margen para no chocar con el corte de Meta
_BUTTON = re.compile(r"^(cfm|cnl|apr|rej|tap|trj|rba|rbn):([A-Za-z0-9_-]{6,80})$")
# Jarvis propuso otra via ("puedo leer tu calendario en tu Chrome, ¿lo hago?"): el boton se vuelve la respuesta del dueno.
ROUTE_BUTTONS = [{"id": "sug:aceptar", "title": "Sí, hazlo"}, {"id": "sug:rechazar", "title": "No"}]
ROUTE_REPLIES = {"sug:aceptar": "Sí, hazlo por esa vía.", "sug:rechazar": "No, déjalo así."}


# ------------------------------------------------------------------ mensajes del dueno
def handle_owner_message(runtime: Any, agent: Any, incoming: Any, row: dict[str, Any] | None) -> bool:
    """Responde un mensaje del dueno (texto ya transcrito o boton). True si la respuesta quedo aceptada."""
    from clasificacion_langchain.channels.whatsapp_connections import get_service

    service = get_service()
    if service is not None and row is not None:
        service.store.touch_owner(row["connection_id"], str(incoming.from_number))
    message = incoming.text
    if incoming.message_type == "button":
        message = ROUTE_REPLIES.get(str(incoming.text or "").strip())
        if message is None:
            text = decide_button(runtime, agent, incoming)
            return _send_text(agent, incoming, text)
    answer = runtime.agent_service.chat(
        agent=agent, message=message, company_id=agent.company_id, session_id=incoming.session_id,
        external_user_id=incoming.from_number, channel=MOBILE_CHANNEL, origin="whatsapp_owner",
        subject=owner_subject(runtime, agent, incoming.from_number),
    )
    deliver_screenshots(runtime, agent, str(incoming.from_number), answer)
    pending = getattr(answer, "pending_action", None)
    if isinstance(pending, dict) and pending.get("action_id"):
        return send_buttons(agent, str(incoming.from_number), answer.answer, pending_buttons(pending))
    if proposes_route(answer) and send_buttons(agent, str(incoming.from_number), answer.answer, ROUTE_BUTTONS):
        return True
    # Si el dueno hablo, se le responde hablando (la voz del agente); si algo falla, va el texto.
    if incoming.message_type in {"audio", "voice"} and send_voice_reply(runtime, agent, incoming, answer.answer):
        return True
    return _send_text(agent, incoming, answer.answer)


def send_voice_reply(runtime: Any, agent: Any, incoming: Any, text: str) -> bool:
    """Nota de voz con la respuesta (voz configurada en Agente -> Voz). Si la respuesta es mas larga que lo que se lee
    en voz alta, el texto completo va despues en un mensaje aparte. False si no se pudo: el que llama manda el texto."""
    import base64

    from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError, get_service

    voice = getattr(runtime, "voice_service", None)
    service = get_service()
    row = service.store.by_agent(agent.agent_id) if service is not None else None
    if voice is None or row is None or row["company_id"] != agent.company_id or not (text or "").strip():
        return False
    try:
        spoken = voice.speak(agent, text, rest_note=TRUNCATED_SPEECH)
        client = service.client(row)
        media_id = client.upload_media(row["phone_number_id"], base64.b64decode(spoken["audio_base64"]), spoken["mime_type"])
        client.send_audio(row["phone_number_id"], str(incoming.from_number), media_id)
    except (WhatsAppConnectionError, Exception) as exc:  # noqa: BLE001 - sin voz se responde por texto
        logger.warning("whatsapp_owner_voice_failed agent_id=%s detail=%s", agent.agent_id, exc)
        return False
    logger.info("whatsapp_owner_voice_sent agent_id=%s provider=%s chars=%s", agent.agent_id, spoken.get("provider"),
                len(spoken.get("spoken_text") or ""))
    if str(spoken.get("spoken_text") or "").endswith(TRUNCATED_SPEECH):
        _send_text(agent, incoming, text)  # lo que no cabia en el audio
    return True


def deliver_screenshots(runtime: Any, agent: Any, to: str, answer: Any) -> int:
    """Manda como imagen las capturas de pantalla que tomo este turno. La imagen va del PC al dueno sin pasar por el modelo,
    y el motor la borra al tomarla (se entrega una sola vez)."""
    from clasificacion_langchain.channels.whatsapp_connections import get_service
    from clasificacion_langchain.local_tools.service import SCREENSHOT_TOOL_NAME

    jobs = [str(call.get("execution_id")) for call in (getattr(answer, "tool_calls", None) or [])
            if isinstance(call, dict) and call.get("name") == SCREENSHOT_TOOL_NAME and call.get("status") == "ok" and call.get("execution_id")]
    local = getattr(runtime, "local_tool_service", None)
    service = get_service()
    row = service.store.by_agent(agent.agent_id) if service is not None else None
    if not jobs or local is None or row is None or row["company_id"] != agent.company_id:
        return 0
    sent = 0
    for job_id in jobs:
        image = local.take_screenshot_image(agent, job_id)
        if image is None:
            continue
        try:
            client = service.client(row)
            media_id = client.upload_media(row["phone_number_id"], image[0], image[1], filename="captura.jpg")
            client.send_image(row["phone_number_id"], to, media_id, caption="Captura de tu pantalla")
            sent += 1
        except Exception as exc:  # noqa: BLE001 - el texto de la respuesta igual llega
            logger.warning("whatsapp_owner_screenshot_failed agent_id=%s detail=%s", agent.agent_id, exc)
    logger.info("whatsapp_owner_screenshot_sent agent_id=%s count=%s", agent.agent_id, sent)
    return sent


def owner_subject(runtime: Any, agent: Any, number: str) -> Any:
    """La memoria del dueno es la misma que en la consola y la voz (el dueno de las rutinas); si no hay, la de su numero."""
    from clasificacion_langchain.memory import MemorySubject

    routines = getattr(runtime, "routine_service", None)
    owner = None
    if routines is not None:
        try:
            owner = routines.store.owner(agent.company_id, agent.agent_id)
        except Exception:  # noqa: BLE001
            owner = None
    return MemorySubject("console", owner, True) if owner else MemorySubject("phone", str(number), True)


def proposes_route(answer: Any) -> bool:
    from clasificacion_langchain.agents.capabilities import PROPOSED_ROUTE

    return any(isinstance(call, dict) and call.get("name") == PROPOSED_ROUTE for call in (getattr(answer, "tool_calls", None) or []))


def pending_buttons(pending: dict[str, Any]) -> list[dict[str, str]]:
    action_id = str(pending["action_id"])
    if pending.get("risk"):
        # Solo se aprueba con boton: queda en la bandeja y se decide como alli (cuenta en el disyuntor si es de rutina).
        return [{"id": f"apr:{action_id}", "title": "Aprobar"}, {"id": f"rej:{action_id}", "title": "Rechazar"}]
    return [{"id": f"cfm:{action_id}", "title": "Confirmar"}, {"id": f"cnl:{action_id}", "title": "Cancelar"}]


def decide_button(runtime: Any, agent: Any, incoming: Any) -> str:
    """Un boton apretado por el dueno: ejecuta exactamente la decision de ese id (una sola vez; los servicios lo garantizan)."""
    match = _BUTTON.match(str(incoming.text or ""))
    if match is None:
        return "No reconozco ese botón. Escríbeme lo que necesitas."
    kind, ref = match.groups()
    decided_by = f"whatsapp:{incoming.from_number}"
    try:
        if kind in {"cfm", "cnl"}:
            answer = runtime.agent_service.resolve_action_turn(agent=agent, action_id=ref, session_id=incoming.session_id,
                                                                decision="confirm" if kind == "cfm" else "cancel", channel=MOBILE_CHANNEL)
            deliver_screenshots(runtime, agent, str(incoming.from_number), answer)
            return answer.answer
        if kind in {"apr", "rej"}:
            result = runtime.routine_service.decide(agent, ref, "approve" if kind == "apr" else "reject", decided_by=decided_by)
            if result["status"] == "rechazada":
                return "Listo, rechacé la propuesta. No se ejecutó nada."
            return result.get("answer") or "Aprobada y ejecutada."
        if kind in {"rba", "rbn"}:
            return runtime.routine_service.decide_browser(agent, ref, allow=kind == "rba")
        if kind == "tap":
            task = runtime.task_service.approve(agent, ref, decided_by=decided_by)
            where = "en tu PC con Claude Code" if task.get("executor") == "local" else "con la API"
            return f"Plan aprobado: empiezo «{task['title']}» {where}. Te aviso cuando termine."
        task = runtime.task_service.reject(agent, ref, decided_by=decided_by)
        return f"Listo, rechacé el plan de «{task['title']}»."
    except Exception as exc:  # noqa: BLE001 - errores de negocio (vencida, ya decidida) vuelven como texto al dueno
        logger.info("whatsapp_owner_button_failed agent_id=%s kind=%s detail=%s", agent.agent_id, kind, exc)
        detail = getattr(exc, "args", [None])[0] or str(exc)
        return f"No pude completar eso: {detail}"


def _send_text(agent: Any, incoming: Any, text: str) -> bool:
    from clasificacion_langchain.channels.whatsapp_send import send_whatsapp_reply

    return send_whatsapp_reply(phone_number_id=incoming.phone_number_id, to_number=incoming.from_number, text=text,
                               agent_id=agent.agent_id, session_id=incoming.session_id)


def send_buttons(agent: Any, to: str, body: str, buttons: list[dict[str, str]]) -> bool:
    """Texto (si es largo, en un mensaje aparte) + mensaje con botones. Sin conexion del tenant, solo el texto."""
    from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError, get_service

    service = get_service()
    row = service.store.by_agent(agent.agent_id) if service is not None else None
    if row is None or row["company_id"] != agent.company_id:
        return False
    prompt = body.strip() or "¿Qué hago?"
    try:
        if len(prompt) > 1000:
            service.send(row, to, prompt)
            prompt = "¿Qué hago con esto?"
        service.client(row).send_buttons(row["phone_number_id"], to, prompt, buttons)
        return True
    except WhatsAppConnectionError as exc:
        logger.warning("whatsapp_owner_buttons_failed agent_id=%s detail=%s", agent.agent_id, exc)
        try:
            service.send(row, to, prompt + "\n\n(No pude mostrar los botones: decide en la consola.)")
        except WhatsAppConnectionError:
            return False
        return True


# ------------------------------------------------------------------ avisos al celular
class OwnerNotifier:
    """Escucha los avisos del agente (RoutineStore.notify) y los manda al WhatsApp del dueno si su ventana de 24 h esta abierta."""

    def __init__(self, service: Any, clock: Any = time.time) -> None:
        self.service = service  # WhatsAppConnectionService
        self.clock = clock

    def __call__(self, company_id: str, agent_id: str, title: str, body: str, actions: list[dict[str, str]] | None = None) -> int:
        row = self.service.store.by_agent(agent_id)
        if row is None or row["company_id"] != company_id or not self.service.secrets(row).get("app_secret"):
            return 0
        sent = 0
        text = f"*{title}*\n\n{body}".strip()[:3800]
        for number in self.service.owner_numbers(row):
            last = self.service.store.owner_window(row["connection_id"], number)
            if last is None or self.clock() - last > WINDOW_SECONDS:
                logger.info("whatsapp_owner_notice_skipped agent_id=%s reason=outside_24h_window", agent_id)
                continue
            try:
                if actions:
                    if len(text) > 1000:
                        self.service.send(row, number, text)
                        self.service.client(row).send_buttons(row["phone_number_id"], number, "¿Qué hago?", actions)
                    else:
                        self.service.client(row).send_buttons(row["phone_number_id"], number, text, actions)
                else:
                    self.service.send(row, number, text)
                sent += 1
            except Exception as exc:  # noqa: BLE001 - el aviso igual queda en la consola y en el escritorio
                logger.warning("whatsapp_owner_notice_failed agent_id=%s detail=%s", agent_id, exc)
        return sent
