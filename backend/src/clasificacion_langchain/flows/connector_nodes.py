"""
Nodos nativos de Gmail y Slack para el motor de flujos.

Cada nodo usa la conexion OAuth del tenant (``connection_id``) a traves de
``FlowServices.connections`` (ConnectionService). Todas las llamadas son
reales (httpx con timeout); los errores del proveedor se traducen a mensajes
legibles y respetan la politica de reintentos del motor (429/5xx/red son
reintentables; 401/403/404 no).
"""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any, Callable

from clasificacion_langchain.connectors import gmail_api, slack_api
from clasificacion_langchain.connectors.errors import ConnectorError

from .nodes import NodeContext, NodeError, NodeResult

if TYPE_CHECKING:  # pragma: no cover
    from clasificacion_langchain.connectors.service import ConnectionService

SYSTEM_LABELS = {"INBOX", "UNREAD", "STARRED", "IMPORTANT", "SPAM", "TRASH", "SENT", "DRAFT",
                 "CATEGORY_PERSONAL", "CATEGORY_SOCIAL", "CATEGORY_PROMOTIONS", "CATEGORY_UPDATES", "CATEGORY_FORUMS"}
logger = logging.getLogger(__name__)
_MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]+)?>")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "si", "sí", "yes"} if value.strip() else default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[,\n]", value) if item.strip()]
    return []


def _service(ctx: NodeContext) -> "ConnectionService":
    service = getattr(ctx.services, "connections", None)
    if service is None:
        raise NodeError("Los conectores (Gmail/Slack) no estan disponibles en este entorno", retryable=False)
    return service


def _node_error(exc: ConnectorError) -> NodeError:
    output = {"provider_status": exc.status_code, "code": exc.code}
    if exc.retry_after is not None:
        output["retry_after_s"] = exc.retry_after
    return NodeError(str(exc), output=output, retryable=exc.retryable)


def _with_connection(ctx: NodeContext, provider: str, fn: Callable[[Any, str, dict[str, Any]], Any]) -> Any:
    service = _service(ctx)
    try:
        row = service.require(
            _text(ctx.config.get("connection_id")).strip(),
            company_id=ctx.services.company_id,
            org_id=ctx.services.org_id,
            provider=provider,
        )
        return service.call(row, lambda client, token: fn(client, token, row), timeout_s=ctx.timeout_s)
    except ConnectorError as exc:
        raise _node_error(exc) from exc


# ================================================================== triggers


def run_trigger_gmail(ctx: NodeContext) -> NodeResult:
    payload = ctx.execution.get("input") if isinstance(ctx.execution.get("input"), dict) else {}
    email = payload.get("email") if isinstance(payload.get("email"), dict) else payload
    message_id = _text(email.get("message_id") or email.get("id")).strip()
    sender = _text(email.get("from")).strip()
    subject = _text(email.get("subject")).strip()
    if not message_id and not sender and not subject:
        raise NodeError(
            "La entrada no trae un correo: completa al menos message_id, from o subject (en produccion lo entrega el disparador de Gmail)",
            retryable=False,
        )
    output = {
        "message_id": message_id,
        "thread_id": _text(email.get("thread_id") or email.get("threadId")).strip(),
        "from": sender,
        "to": _text(email.get("to")).strip(),
        "subject": subject,
        "snippet": _text(email.get("snippet")),
        "body_text": _text(email.get("body_text")),
        "date": _text(email.get("date")).strip(),
        "labels": _list(email.get("labels")),
    }
    if ctx.config.get("connection_id"):
        output["connection_id"] = _text(ctx.config.get("connection_id"))
    return NodeResult(output=output)


def slack_event_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Normaliza un evento de Slack (sobre completo o ya aplanado) a los campos que usa el flujo."""
    event = payload.get("event") if isinstance(payload.get("event"), dict) else payload
    event_type = _text(event.get("type") or payload.get("event_type")).strip() or "message"
    channel_type = _text(event.get("channel_type")).strip()
    kind = _text(payload.get("event_kind")).strip()
    if not kind:
        if event_type == "app_mention":
            kind = "app_mention"
        elif channel_type == "im":
            kind = "direct_message"
        else:
            kind = "message"
    text = _text(event.get("text"))
    ts = _text(event.get("ts")).strip()
    thread_ts = _text(event.get("thread_ts")).strip()
    return {
        "text": text,
        "text_clean": _MENTION.sub("", text).strip(),
        "user": _text(event.get("user")).strip(),
        "channel": _text(event.get("channel")).strip(),
        "channel_type": channel_type,
        "ts": ts,
        "thread_ts": thread_ts or None,
        "reply_thread_ts": thread_ts or ts,
        "event_type": event_type,
        "event_kind": kind,
        "team_id": _text(payload.get("team_id") or event.get("team")).strip(),
        "event_id": _text(payload.get("event_id")).strip() or None,
    }


def run_trigger_slack(ctx: NodeContext) -> NodeResult:
    payload = ctx.execution.get("input") if isinstance(ctx.execution.get("input"), dict) else {}
    fields = slack_event_fields(payload)
    if not fields["text"].strip():
        raise NodeError(
            "La entrada no trae 'text' del evento de Slack (en produccion lo entrega la Events API)",
            retryable=False,
        )
    if not fields["channel"]:
        raise NodeError("La entrada no trae 'channel' del evento de Slack", retryable=False)
    if ctx.config.get("connection_id"):
        fields["connection_id"] = _text(ctx.config.get("connection_id"))
    return NodeResult(output=fields)


# ===================================================================== gmail


def _addresses(value: Any, field: str, required: bool = False) -> str:
    raw = ", ".join(_list(value)) if isinstance(value, list) else _text(value).strip()
    addresses = gmail_api.split_addresses(raw)
    invalid = [item for item in addresses if "@" not in item]
    if invalid:
        raise NodeError(f"Direccion no valida en '{field}': {', '.join(invalid)}", retryable=False)
    if required and not addresses:
        raise NodeError(f"Falta el destinatario ('{field}')", retryable=False)
    return ", ".join(addresses)


def _body(ctx: NodeContext) -> tuple[str, str]:
    body = _text(ctx.config.get("body"))
    if not body.strip():
        raise NodeError("El cuerpo del correo quedo vacio despues de resolver variables", retryable=False)
    if _text(ctx.config.get("body_format")).strip().lower() == "html":
        return "", body
    return body, ""


def _deliver(client: Any, token: str, raw: str, thread_id: str | None, mode: str) -> dict[str, Any]:
    if mode == "draft":
        draft = gmail_api.create_draft(client, token, raw, thread_id)
        message = draft.get("message") if isinstance(draft.get("message"), dict) else {}
        return {"mode": "draft", "draft_id": draft.get("id"), "message_id": message.get("id"), "thread_id": message.get("threadId")}
    sent = gmail_api.send_raw(client, token, raw, thread_id)
    return {"mode": "send", "message_id": sent.get("id"), "thread_id": sent.get("threadId"), "label_ids": sent.get("labelIds") or []}


def run_gmail_send(ctx: NodeContext) -> NodeResult:
    to = _addresses(ctx.config.get("to"), "to", required=True)
    cc = _addresses(ctx.config.get("cc"), "cc")
    subject = _text(ctx.config.get("subject")).strip()
    reply_to = _text(ctx.config.get("reply_to_message_id")).strip()
    body_text, body_html = _body(ctx)
    mode = "draft" if _text(ctx.config.get("mode")).strip().lower() == "draft" else "send"
    if not subject and not reply_to:
        raise NodeError("Falta el asunto del correo", retryable=False)

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        thread_id = None
        in_reply_to = references = None
        final_subject = subject
        if reply_to:
            original = gmail_api.parse_message(gmail_api.get_message(client, token, reply_to, fmt="metadata"), include_body=False)
            thread_id = original.get("thread_id")
            in_reply_to = original.get("rfc822_message_id") or None
            references = original.get("references") or None
            final_subject = subject or gmail_api.reply_subject(original.get("subject") or "")
        raw = gmail_api.build_mime(
            to=to, cc=cc, subject=final_subject, body_text=body_text, body_html=body_html,
            in_reply_to=in_reply_to, references=references,
        )
        result = _deliver(client, token, raw, thread_id, mode)
        result.update({"to": to, "cc": cc, "subject": final_subject, "in_reply_to": in_reply_to})
        return result

    return NodeResult(output=_with_connection(ctx, "gmail", action))


def run_gmail_reply(ctx: NodeContext) -> NodeResult:
    message_id = _text(ctx.config.get("message_id")).strip()
    if not message_id:
        raise NodeError("Falta message_id del correo a responder", retryable=False)
    body_text, body_html = _body(ctx)
    reply_all = _bool(ctx.config.get("reply_all"))
    mode = "draft" if _text(ctx.config.get("mode")).strip().lower() == "draft" else "send"

    def action(client: Any, token: str, row: dict[str, Any]) -> dict[str, Any]:
        original = gmail_api.get_message(client, token, message_id, fmt="metadata")
        parsed = gmail_api.parse_message(original, include_body=False)
        headers = {str(item.get("name", "")).lower(): str(item.get("value", "")) for item in (original.get("payload") or {}).get("headers") or []}
        own = (row.get("account_email") or "").lower()
        recipients = gmail_api.split_addresses(headers.get("reply-to") or parsed["from"])
        cc_list: list[str] = []
        if reply_all:
            cc_list = [item for item in gmail_api.split_addresses(f"{parsed['to']}, {parsed['cc']}") if item.lower() != own and item not in recipients]
        recipients = [item for item in recipients if item.lower() != own] or recipients
        if not recipients:
            raise ConnectorError("El correo original no tiene remitente al que responder")
        subject = gmail_api.reply_subject(parsed.get("subject") or "")
        raw = gmail_api.build_mime(
            to=", ".join(recipients), cc=", ".join(cc_list), subject=subject, body_text=body_text, body_html=body_html,
            in_reply_to=parsed.get("rfc822_message_id") or None, references=parsed.get("references") or None,
        )
        result = _deliver(client, token, raw, parsed.get("thread_id"), mode)
        result.update({"to": ", ".join(recipients), "cc": ", ".join(cc_list), "subject": subject, "in_reply_to": parsed.get("rfc822_message_id")})
        return result

    return NodeResult(output=_with_connection(ctx, "gmail", action))


def _unread_query_kind(query: str) -> str | None:
    """'inbox' / 'all' si la consulta es solo de no leidos (contador exacto por etiquetas); None si no."""
    tokens = {token for token in query.lower().split() if token}
    unread = {"is:unread", "label:unread"}
    inbox = {"in:inbox", "label:inbox"}
    if len(tokens) == 1 and tokens <= unread:
        return "all"
    if len(tokens) == 2 and len(tokens & unread) == 1 and len(tokens & inbox) == 1:
        return "inbox"
    return None


def _label_count(client: Any, token: str, label_id: str, field: str) -> int:
    value = gmail_api.get_label(client, token, label_id).get(field)
    return int(value) if str(value or "0").isdigit() else 0


def gmail_search_totals(client: Any, token: str, *, query: str, page: dict[str, Any], page_token: str | None) -> dict[str, Any]:
    """
    Totales reales para no afirmar cifras falsas:
    - consultas solo de no leidos: users.labels.get (exacto; 'is:unread' descuenta spam y papelera
      porque la busqueda de Gmail tampoco los incluye);
    - si todo cabe en la pagina: exacto;
    - si no: conteo de ids (1 llamada, hasta 500, exacto) y sobre eso resultSizeEstimate (aprox.).
    """
    has_more = bool(page.get("next_page_token"))
    kind = _unread_query_kind(query)
    if kind:
        try:
            if kind == "inbox":
                total = _label_count(client, token, "INBOX", "messagesUnread")
            else:
                total = _label_count(client, token, "UNREAD", "messagesTotal")
                total -= _label_count(client, token, "SPAM", "messagesUnread") + _label_count(client, token, "TRASH", "messagesUnread")
            return {"total": max(total, 0), "total_exact": True, "total_source": "etiquetas", "unread_total": max(total, 0)}
        except ConnectorError as exc:
            logger.info("gmail_label_count_failed detail=%s (se cuenta por busqueda)", exc)
    if not has_more and not page_token:
        return {"total": len(page["messages"]), "total_exact": True, "total_source": "pagina"}
    counted = gmail_api.list_messages_page(client, token, query=query, max_results=500, ids_only=True)
    if not counted.get("next_page_token"):
        return {"total": len(counted["messages"]), "total_exact": True, "total_source": "conteo"}
    estimate = max(int(page.get("result_size_estimate") or 0), int(counted.get("result_size_estimate") or 0), len(counted["messages"]))
    return {"total": estimate, "total_exact": False, "total_source": "estimado"}


def run_gmail_search(ctx: NodeContext) -> NodeResult:
    query = _text(ctx.config.get("query")).strip()
    max_results = _int(ctx.config.get("max_results"), 10, 1, gmail_api.MAX_SEARCH_RESULTS)
    include_body = _bool(ctx.config.get("include_body"))
    body_max = _int(ctx.config.get("body_max_chars"), 1500, 200, 8000)
    page_token = _text(ctx.config.get("page_token")).strip() or None

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        page = gmail_api.list_messages_page(client, token, query=query, max_results=max_results, page_token=page_token)
        messages = []
        for item in page["messages"][:max_results]:
            raw = gmail_api.get_message(client, token, item["id"], fmt="full" if include_body else "metadata")
            parsed = gmail_api.parse_message(raw, include_body=include_body, body_max_chars=body_max)
            parsed.pop("rfc822_message_id", None)
            parsed.pop("references", None)
            parsed.pop("message_id", None)
            messages.append(parsed)
        totals = gmail_search_totals(client, token, query=query, page=page, page_token=page_token)
        return {
            "query": query, "count": len(messages), "messages": messages,
            "has_more": bool(page["next_page_token"]), "next_page_token": page["next_page_token"],
            "result_size_estimate": page["result_size_estimate"], **totals,
        }

    return NodeResult(output=_with_connection(ctx, "gmail", action))


def run_gmail_get(ctx: NodeContext) -> NodeResult:
    message_id = _text(ctx.config.get("message_id")).strip()
    if not message_id:
        raise NodeError("Falta message_id", retryable=False)
    body_max = _int(ctx.config.get("body_max_chars"), 8000, 200, 20000)

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        return gmail_api.parse_message(gmail_api.get_message(client, token, message_id), include_body=True, body_max_chars=body_max)

    return NodeResult(output=_with_connection(ctx, "gmail", action))


def run_gmail_label(ctx: NodeContext) -> NodeResult:
    message_id = _text(ctx.config.get("message_id")).strip()
    if not message_id:
        raise NodeError("Falta message_id", retryable=False)
    add_names = _list(ctx.config.get("add_labels"))
    remove_names = _list(ctx.config.get("remove_labels"))
    mark = _text(ctx.config.get("mark_as")).strip().lower()
    if mark == "read":
        remove_names.append("UNREAD")
    elif mark == "unread":
        add_names.append("UNREAD")
    if not add_names and not remove_names:
        raise NodeError("Indica etiquetas a agregar/quitar o marcar como leido", retryable=False)

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        custom = [name for name in add_names + remove_names if name.upper() not in SYSTEM_LABELS]
        by_name: dict[str, str] = {}
        if custom:
            for label in gmail_api.list_labels(client, token):
                by_name[str(label.get("name", "")).lower()] = str(label.get("id"))
                by_name[str(label.get("id", "")).lower()] = str(label.get("id"))

        def resolve(name: str) -> str:
            if name.upper() in SYSTEM_LABELS:
                return name.upper()
            label_id = by_name.get(name.lower())
            if not label_id:
                raise ConnectorError(f"La etiqueta '{name}' no existe en Gmail", status_code=404)
            return label_id

        add = [resolve(name) for name in add_names]
        remove = [resolve(name) for name in remove_names]
        result = gmail_api.modify_message(client, token, message_id, add=add, remove=remove)
        return {"message_id": result.get("id") or message_id, "labels": result.get("labelIds") or [], "added": add, "removed": remove}

    return NodeResult(output=_with_connection(ctx, "gmail", action))


# ===================================================================== slack


def resolve_channel(client: Any, token: str, channel: str) -> str:
    clean = channel.strip()
    if not clean:
        raise ConnectorError("Falta el canal de Slack")
    if slack_api.CHANNEL_ID.match(clean):
        return clean
    name = clean.lstrip("#").lower()
    for item in slack_api.list_channels(client, token):
        if str(item.get("name") or "").lower() == name:
            return str(item["id"])
    raise ConnectorError(f"No existe el canal '{clean}' o el bot no puede verlo", status_code=404)


def _blocks(value: Any) -> list[Any] | None:
    if value in (None, "", []):
        return None
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise NodeError(f"blocks no es JSON valido: {exc}", retryable=False) from exc
        if isinstance(parsed, dict) and isinstance(parsed.get("blocks"), list):
            return parsed["blocks"]
        if isinstance(parsed, list):
            return parsed
    raise NodeError("blocks debe ser una lista JSON de bloques de Slack", retryable=False)


def _post(ctx: NodeContext, *, require_thread: bool) -> NodeResult:
    channel = _text(ctx.config.get("channel")).strip()
    text = _text(ctx.config.get("text"))
    thread_ts = _text(ctx.config.get("thread_ts")).strip() or None
    blocks = _blocks(ctx.config.get("blocks"))
    if not text.strip():
        raise NodeError("El texto del mensaje quedo vacio despues de resolver variables", retryable=False)
    if not channel:
        raise NodeError("Selecciona el canal de Slack", retryable=False)
    if require_thread and not thread_ts:
        raise NodeError("Falta thread_ts del hilo a responder", retryable=False)

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        channel_id = resolve_channel(client, token, channel)
        payload = slack_api.post_message(client, token, channel=channel_id, text=text[:40000], thread_ts=thread_ts, blocks=blocks)
        message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        return {"ok": True, "channel": payload.get("channel") or channel_id, "ts": payload.get("ts"), "thread_ts": thread_ts,
                "text": message.get("text", text)[:2000]}

    return NodeResult(output=_with_connection(ctx, "slack", action))


def run_slack_post_message(ctx: NodeContext) -> NodeResult:
    return _post(ctx, require_thread=False)


def run_slack_reply_thread(ctx: NodeContext) -> NodeResult:
    return _post(ctx, require_thread=True)


def run_slack_list_channels(ctx: NodeContext) -> NodeResult:
    needle = _text(ctx.config.get("query")).strip().lower().lstrip("#")

    def action(client: Any, token: str, _row: dict[str, Any]) -> dict[str, Any]:
        channels = slack_api.list_channels(client, token)
        if needle:
            channels = [item for item in channels if needle in str(item.get("name") or "").lower()]
        return {"count": len(channels), "channels": channels}

    return NodeResult(output=_with_connection(ctx, "slack", action))


def run_slack_get_user(ctx: NodeContext) -> NodeResult:
    user_id = _text(ctx.config.get("user_id")).strip()
    if not user_id:
        raise NodeError("Falta user_id", retryable=False)
    return NodeResult(output=_with_connection(ctx, "slack", lambda client, token, _row: slack_api.user_info(client, token, user_id)))


CONNECTOR_EXECUTORS: dict[str, Callable[[NodeContext], NodeResult]] = {
    "trigger.gmail": run_trigger_gmail,
    "trigger.slack": run_trigger_slack,
    "gmail.send": run_gmail_send,
    "gmail.reply": run_gmail_reply,
    "gmail.search": run_gmail_search,
    "gmail.get": run_gmail_get,
    "gmail.label": run_gmail_label,
    "slack.post_message": run_slack_post_message,
    "slack.reply_thread": run_slack_reply_thread,
    "slack.list_channels": run_slack_list_channels,
    "slack.get_user": run_slack_get_user,
}
