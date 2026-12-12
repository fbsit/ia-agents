"""Llamadas reales a Google OAuth y Gmail API (httpx), sin SDK de Google."""

from __future__ import annotations

import base64
import html
import re
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses
from typing import Any
from urllib.parse import urlencode

import httpx

from .errors import ConnectorError, google_http_error, google_oauth_error, network_error

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
]

# Google Workspace (fase 18): permisos incrementales sobre la misma app OAuth del tenant.
CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"]
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file"]
SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
WORKSPACE_SCOPES = SCOPES + CALENDAR_SCOPES + DRIVE_SCOPES + SHEETS_SCOPES
SCOPE_SETS = {"gmail": SCOPES, "workspace": WORKSPACE_SCOPES}

MAX_SEARCH_RESULTS = 50


def authorization_url(*, client_id: str, redirect_uri: str, state: str, code_challenge: str | None, scopes: list[str] | None = None) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes or SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = "S256"
    return f"{AUTH_URL}?{urlencode(params)}"


def _request(client: httpx.Client, method: str, url: str, action: str, **kwargs: Any) -> httpx.Response:
    try:
        response = client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise network_error("gmail", action, exc) from exc
    if response.status_code >= 400:
        if url in (TOKEN_URL, REVOKE_URL):
            raise google_oauth_error(response, action)
        raise google_http_error(response, action)
    return response


def exchange_code(client: httpx.Client, *, client_id: str, client_secret: str, code: str, redirect_uri: str,
                  code_verifier: str | None) -> dict[str, Any]:
    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if code_verifier:
        data["code_verifier"] = code_verifier
    response = _request(client, "POST", TOKEN_URL, "canjear el codigo OAuth", data=data)
    return response.json()


def refresh_access_token(client: httpx.Client, *, client_id: str, client_secret: str, refresh_token: str) -> dict[str, Any]:
    response = _request(
        client,
        "POST",
        TOKEN_URL,
        "renovar el token de acceso",
        data={"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token, "grant_type": "refresh_token"},
    )
    return response.json()


def revoke(client: httpx.Client, token: str) -> None:
    _request(client, "POST", REVOKE_URL, "revocar el acceso", data={"token": token})


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def get_profile(client: httpx.Client, token: str) -> dict[str, Any]:
    return _request(client, "GET", f"{GMAIL_BASE}/profile", "leer el perfil de Gmail", headers=_auth(token)).json()


def list_message_ids(client: httpx.Client, token: str, *, query: str = "", max_results: int = 10,
                     label_ids: list[str] | None = None) -> list[dict[str, str]]:
    params: list[tuple[str, str]] = [("maxResults", str(max(1, min(MAX_SEARCH_RESULTS, int(max_results)))))]
    if query:
        params.append(("q", query))
    for label in label_ids or []:
        params.append(("labelIds", label))
    payload = _request(client, "GET", f"{GMAIL_BASE}/messages", "buscar correos", headers=_auth(token), params=params).json()
    return [item for item in payload.get("messages") or [] if isinstance(item, dict) and item.get("id")]


def list_messages_page(client: httpx.Client, token: str, *, query: str = "", max_results: int = 10,
                       page_token: str | None = None, label_ids: list[str] | None = None,
                       ids_only: bool = False) -> dict[str, Any]:
    """Una pagina de messages.list con paginacion: ids, nextPageToken y resultSizeEstimate (estimado)."""
    limit = 500 if ids_only else MAX_SEARCH_RESULTS
    params: list[tuple[str, str]] = [("maxResults", str(max(1, min(limit, int(max_results)))))]
    if query:
        params.append(("q", query))
    if page_token:
        params.append(("pageToken", page_token))
    for label in label_ids or []:
        params.append(("labelIds", label))
    if ids_only:
        params.append(("fields", "messages(id),nextPageToken,resultSizeEstimate"))
    payload = _request(client, "GET", f"{GMAIL_BASE}/messages", "buscar correos", headers=_auth(token), params=params).json()
    try:
        estimate = int(payload.get("resultSizeEstimate") or 0)
    except (TypeError, ValueError):
        estimate = 0
    return {
        "messages": [item for item in payload.get("messages") or [] if isinstance(item, dict) and item.get("id")],
        "next_page_token": payload.get("nextPageToken") or None,
        "result_size_estimate": estimate,
    }


def get_label(client: httpx.Client, token: str, label_id: str) -> dict[str, Any]:
    """users.labels.get: contadores exactos (messagesTotal, messagesUnread, threadsUnread)."""
    return _request(client, "GET", f"{GMAIL_BASE}/labels/{label_id}", "leer la etiqueta", headers=_auth(token)).json()


def get_message(client: httpx.Client, token: str, message_id: str, *, fmt: str = "full") -> dict[str, Any]:
    params: list[tuple[str, str]] = [("format", fmt)]
    if fmt == "metadata":
        for header in ("From", "To", "Cc", "Subject", "Date", "Message-ID", "References"):
            params.append(("metadataHeaders", header))
    return _request(
        client, "GET", f"{GMAIL_BASE}/messages/{message_id}", "leer el correo", headers=_auth(token), params=params
    ).json()


def send_raw(client: httpx.Client, token: str, raw: str, thread_id: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"raw": raw}
    if thread_id:
        body["threadId"] = thread_id
    return _request(client, "POST", f"{GMAIL_BASE}/messages/send", "enviar el correo", headers=_auth(token), json=body).json()


def create_draft(client: httpx.Client, token: str, raw: str, thread_id: str | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"raw": raw}
    if thread_id:
        message["threadId"] = thread_id
    return _request(client, "POST", f"{GMAIL_BASE}/drafts", "crear el borrador", headers=_auth(token), json={"message": message}).json()


def modify_message(client: httpx.Client, token: str, message_id: str, *, add: list[str], remove: list[str]) -> dict[str, Any]:
    return _request(
        client,
        "POST",
        f"{GMAIL_BASE}/messages/{message_id}/modify",
        "modificar etiquetas",
        headers=_auth(token),
        json={"addLabelIds": add, "removeLabelIds": remove},
    ).json()


def list_labels(client: httpx.Client, token: str) -> list[dict[str, Any]]:
    payload = _request(client, "GET", f"{GMAIL_BASE}/labels", "listar etiquetas", headers=_auth(token)).json()
    return [item for item in payload.get("labels") or [] if isinstance(item, dict)]


def history_list(client: httpx.Client, token: str, *, start_history_id: str, page_token: str | None = None) -> dict[str, Any]:
    params: list[tuple[str, str]] = [
        ("startHistoryId", str(start_history_id)),
        ("historyTypes", "messageAdded"),
        ("maxResults", "100"),
    ]
    if page_token:
        params.append(("pageToken", page_token))
    return _request(client, "GET", f"{GMAIL_BASE}/history", "leer el historial de Gmail", headers=_auth(token), params=params).json()


def watch(client: httpx.Client, token: str, topic: str, label_ids: list[str] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"topicName": topic, "labelFilterBehavior": "include", "labelIds": label_ids or ["INBOX"]}
    return _request(client, "POST", f"{GMAIL_BASE}/watch", "activar notificaciones push", headers=_auth(token), json=body).json()


# ------------------------------------------------------------------ MIME / parsing

_HEADER_INJECTION = re.compile(r"[\r\n]")


def _clean_header(value: str) -> str:
    return _HEADER_INJECTION.sub(" ", value or "").strip()


def build_mime(*, to: str, subject: str, body_text: str = "", body_html: str = "", cc: str = "", bcc: str = "",
               in_reply_to: str | None = None, references: str | None = None, from_addr: str | None = None) -> str:
    """Construye el mensaje RFC 5322 y lo devuelve en base64url (campo raw de Gmail)."""
    message = EmailMessage(policy=SMTP)
    if from_addr:
        message["From"] = _clean_header(from_addr)
    message["To"] = _clean_header(to)
    if cc:
        message["Cc"] = _clean_header(cc)
    if bcc:
        message["Bcc"] = _clean_header(bcc)
    message["Subject"] = _clean_header(subject)
    if in_reply_to:
        message["In-Reply-To"] = _clean_header(in_reply_to)
        message["References"] = _clean_header(f"{references} {in_reply_to}".strip() if references else in_reply_to)
    text = body_text or (html_to_text(body_html) if body_html else "")
    message.set_content(text or "", subtype="plain", charset="utf-8")
    if body_html:
        message.add_alternative(body_html, subtype="html", charset="utf-8")
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")


def split_addresses(value: str) -> list[str]:
    return [address for _, address in getaddresses([value or ""]) if address]


def html_to_text(value: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", value or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\x0b\f\r]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _decode_part(data: str | None) -> str:
    if not data:
        return ""
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
    except (ValueError, TypeError):
        return ""


def _find_body(payload: dict[str, Any]) -> tuple[str, str]:
    plain, rich = "", ""
    stack = [payload]
    while stack:
        part = stack.pop(0)
        if not isinstance(part, dict):
            continue
        mime = str(part.get("mimeType") or "")
        filename = part.get("filename")
        body = part.get("body") if isinstance(part.get("body"), dict) else {}
        if mime == "text/plain" and not filename and not plain:
            plain = _decode_part(body.get("data"))
        elif mime == "text/html" and not filename and not rich:
            rich = _decode_part(body.get("data"))
        for child in part.get("parts") or []:
            stack.append(child)
    return plain, rich


def _has_attachments(payload: dict[str, Any]) -> bool:
    for part in payload.get("parts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("filename") or ((part.get("body") or {}).get("attachmentId") and not str(part.get("mimeType", "")).startswith("text/")):
            return True
        if part.get("parts") and _has_attachments(part):
            return True
    return False


def parse_message(message: dict[str, Any], *, include_body: bool = True, body_max_chars: int = 4000) -> dict[str, Any]:
    payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
    headers = {str(item.get("name", "")).lower(): str(item.get("value", "")) for item in payload.get("headers") or [] if isinstance(item, dict)}
    result: dict[str, Any] = {
        "message_id": message.get("id"),
        "id": message.get("id"),
        "thread_id": message.get("threadId"),
        "threadId": message.get("threadId"),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "cc": headers.get("cc", ""),
        "subject": headers.get("subject", ""),
        "date": headers.get("date", ""),
        "snippet": html.unescape(str(message.get("snippet") or "")),
        "labels": list(message.get("labelIds") or []),
        "rfc822_message_id": headers.get("message-id", ""),
    }
    if str(message.get("internalDate") or "").isdigit():
        result["internal_date_ms"] = int(message["internalDate"])
    if payload.get("parts"):  # solo con format=full: sin llamadas extra por mensaje
        result["has_attachments"] = _has_attachments(payload)
    if headers.get("references"):
        result["references"] = headers["references"]
    if include_body:
        plain, rich = _find_body(payload)
        text = plain or html_to_text(rich)
        limit = max(200, min(20_000, int(body_max_chars or 4000)))
        result["body_text"] = text[:limit]
        result["body_truncated"] = len(text) > limit
    return result


def reply_subject(subject: str) -> str:
    return subject if subject.lower().startswith("re:") else f"Re: {subject}".strip()


def ensure_ok_message(message: Any, action: str) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise ConnectorError(f"Gmail devolvio una respuesta inesperada al {action}")
    return message
