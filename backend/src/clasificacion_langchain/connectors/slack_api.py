"""Llamadas reales a Slack Web API / OAuth v2 (httpx) y verificacion de firma de eventos."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from .errors import ConnectorError, network_error, slack_api_error, slack_http_error

AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
API_BASE = "https://slack.com/api"

BOT_SCOPES = [
    "chat:write",
    "channels:read",
    "channels:history",
    "groups:read",
    "groups:history",
    "im:history",
    "users:read",
    "app_mentions:read",
]

SIGNATURE_WINDOW_SECONDS = 300
CHANNEL_ID = re.compile(r"^[CGD][A-Z0-9]{6,}$")


def authorization_url(*, client_id: str, redirect_uri: str, state: str) -> str:
    params = {"client_id": client_id, "scope": ",".join(BOT_SCOPES), "redirect_uri": redirect_uri, "state": state}
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _call(client: httpx.Client, method: str, api: str, action: str, *, token: str | None = None,
          data: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None,
          params: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        if json_body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            response = client.request(method, f"{API_BASE}/{api}", headers=headers, json=json_body)
        else:
            response = client.request(method, f"{API_BASE}/{api}", headers=headers, data=data, params=params)
    except httpx.HTTPError as exc:
        raise network_error("slack", action, exc) from exc
    if response.status_code >= 400:
        raise slack_http_error(response, action)
    try:
        payload = response.json()
    except ValueError as exc:
        raise ConnectorError(f"Slack devolvio una respuesta no JSON al {action}") from exc
    if not isinstance(payload, dict) or not payload.get("ok"):
        error = str((payload or {}).get("error") or "unknown_error") if isinstance(payload, dict) else "unknown_error"
        needed = payload.get("needed") if isinstance(payload, dict) else None
        raise slack_api_error(error, action, response, needed=needed)
    return payload


def exchange_code(client: httpx.Client, *, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict[str, Any]:
    return _call(
        client, "POST", "oauth.v2.access", "canjear el codigo OAuth",
        data={"client_id": client_id, "client_secret": client_secret, "code": code, "redirect_uri": redirect_uri},
    )


def refresh_token(client: httpx.Client, *, client_id: str, client_secret: str, refresh: str) -> dict[str, Any]:
    return _call(
        client, "POST", "oauth.v2.access", "renovar el token",
        data={"client_id": client_id, "client_secret": client_secret, "grant_type": "refresh_token", "refresh_token": refresh},
    )


def auth_test(client: httpx.Client, token: str) -> dict[str, Any]:
    return _call(client, "POST", "auth.test", "verificar el token", token=token)


def revoke(client: httpx.Client, token: str) -> None:
    _call(client, "POST", "auth.revoke", "revocar el token", token=token)


def post_message(client: httpx.Client, token: str, *, channel: str, text: str, thread_ts: str | None = None,
                 blocks: list[Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"channel": channel, "text": text}
    if thread_ts:
        body["thread_ts"] = thread_ts
    if blocks:
        body["blocks"] = blocks
    return _call(client, "POST", "chat.postMessage", "publicar el mensaje", token=token, json_body=body)


def list_channels(client: httpx.Client, token: str, *, limit: int = 200, max_pages: int = 5) -> list[dict[str, Any]]:
    channels: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(max_pages):
        params: dict[str, Any] = {"types": "public_channel,private_channel", "exclude_archived": "true", "limit": str(limit)}
        if cursor:
            params["cursor"] = cursor
        payload = _call(client, "GET", "conversations.list", "listar canales", token=token, params=params)
        for item in payload.get("channels") or []:
            if isinstance(item, dict):
                channels.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "is_private": bool(item.get("is_private")),
                        "is_member": bool(item.get("is_member")),
                        "num_members": item.get("num_members"),
                    }
                )
        cursor = str(((payload.get("response_metadata") or {}).get("next_cursor")) or "")
        if not cursor:
            break
    return channels


def user_info(client: httpx.Client, token: str, user_id: str) -> dict[str, Any]:
    payload = _call(client, "GET", "users.info", "leer el usuario", token=token, params={"user": user_id})
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    profile = user.get("profile") if isinstance(user.get("profile"), dict) else {}
    return {
        "id": user.get("id"),
        "name": user.get("name"),
        "real_name": user.get("real_name") or profile.get("real_name"),
        "display_name": profile.get("display_name"),
        "email": profile.get("email"),
        "is_bot": bool(user.get("is_bot")),
        "tz": user.get("tz"),
    }


def verify_signature(*, signing_secret: str, timestamp: str | None, body: bytes, signature: str | None,
                     now: float | None = None) -> tuple[bool, str]:
    """Firma v0 de Slack: HMAC-SHA256(secret, "v0:{ts}:{body}") con ventana anti-replay de 5 minutos."""
    if not timestamp or not signature:
        return False, "Faltan cabeceras de firma de Slack"
    try:
        sent = int(timestamp)
    except ValueError:
        return False, "Timestamp de Slack invalido"
    current = time.time() if now is None else now
    if abs(current - sent) > SIGNATURE_WINDOW_SECONDS:
        return False, "Evento de Slack fuera de la ventana de 5 minutos (posible replay)"
    base = b"v0:" + timestamp.encode("ascii") + b":" + body
    expected = "v0=" + hmac.new(signing_secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return False, "Firma de Slack invalida"
    return True, ""
