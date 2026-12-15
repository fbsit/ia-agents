"""
Fase 24: WhatsApp Cloud API como CONEXION DEL TENANT (Tenant > Conexiones > WhatsApp).

- Una conexion por numero (phone_number_id). Campos no secretos en columnas; access_token y app_secret cifrados con el
  cifrador de conectores (TokenCipher) y NUNCA devueltos: la API solo entrega pistas (...abcd).
- Webhook publico por conexion: {base}/api/webhooks/whatsapp/{app_key} (app_key opaco). GET valida hub.verify_token
  de ESA conexion; POST valida X-Hub-Signature-256 (HMAC-SHA256 del cuerpo crudo con app_secret).
- Un agente por numero (agent_id). El envio usa el token y la version de Graph API de la conexion; el token global
  WHATSAPP_ACCESS_TOKEN queda solo como respaldo de configuraciones antiguas por agente.
- Idempotencia persistente de mensajes entrantes (SQLite, id de mensaje de Meta, TTL).
- Migracion automatica (idempotente) desde {knowledge_dir}/{company_id}/whatsapp.config.json al iniciar el motor.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

DEFAULT_API_VERSION = "v23.0"
SECRET_FIELDS = ("access_token", "app_secret")
CLEAR = "__clear__"
IDEMPOTENCY_TTL_SECONDS = 7 * 24 * 3600
GRAPH_BASE = "https://graph.facebook.com"

SCHEMA = """
CREATE TABLE IF NOT EXISTS whatsapp_connections (
    connection_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    app_key TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    phone_number_id TEXT NOT NULL,
    business_account_id TEXT,
    display_phone TEXT,
    verify_token TEXT NOT NULL,
    api_version TEXT NOT NULL,
    public_base_url TEXT,
    agent_id TEXT,
    secrets_enc TEXT,
    secret_hints_json TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'manual',
    legacy_agent_id TEXT,
    created_by TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    verified_at INTEGER,
    last_inbound_at INTEGER,
    last_signature TEXT,
    last_send_at INTEGER,
    last_send_error TEXT,
    last_test_at INTEGER,
    last_test_ok INTEGER,
    last_test_detail TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wa_conn_phone ON whatsapp_connections (phone_number_id);
CREATE INDEX IF NOT EXISTS idx_wa_conn_tenant ON whatsapp_connections (company_id, org_id);
CREATE TABLE IF NOT EXISTS whatsapp_owner_windows (
    connection_id TEXT NOT NULL,
    number TEXT NOT NULL,
    last_inbound_at INTEGER NOT NULL,
    PRIMARY KEY (connection_id, number)
);
CREATE TABLE IF NOT EXISTS whatsapp_processed_messages (
    message_id TEXT PRIMARY KEY,
    connection_id TEXT,
    created_at INTEGER NOT NULL
);
"""


class WhatsAppConnectionError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def normalize_numbers(value: Any) -> list[str]:
    """Numeros de WhatsApp como los manda Meta en ``from``: solo digitos, con codigo de pais (ej. 56912345678)."""
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,;\n]+", str(value or ""))  # "+56 9 1234 5678" es un solo numero
    found: list[str] = []
    for item in items:
        digits = re.sub(r"\D", "", str(item or ""))
        if not digits:
            continue
        if not 8 <= len(digits) <= 15:
            raise WhatsAppConnectionError(f"Numero del dueno invalido: {item} (usa el codigo de pais, ej. 56912345678)")
        if digits not in found:
            found.append(digits)
    if len(found) > 5:
        raise WhatsAppConnectionError("Hasta 5 numeros de dueno por conexion")
    return found


def _hint(value: str) -> str:
    return ("..." + value[-4:]) if len(value) > 8 else "****"


def _now() -> int:
    return int(time.time())


def signature_valid(app_secret: str, raw_body: bytes, header: str | None) -> bool:
    """X-Hub-Signature-256 = "sha256=" + hex(HMAC-SHA256(app_secret, cuerpo crudo))."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip())


class WhatsAppConnectionStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(whatsapp_connections)").fetchall()}
            if "owner_numbers" not in columns:
                # Numeros del dueno del agente: sus mensajes van por el canal del dueno (channels/whatsapp_owner.py).
                conn.execute("ALTER TABLE whatsapp_connections ADD COLUMN owner_numbers TEXT")
            if "owner_only" not in columns:
                # Asistente personal: solo el dueno conversa; los demas numeros se ignoran (sin respuesta ni memoria).
                conn.execute("ALTER TABLE whatsapp_connections ADD COLUMN owner_only INTEGER NOT NULL DEFAULT 0")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def upsert(self, row: dict[str, Any]) -> None:
        columns = list(row)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"INSERT INTO whatsapp_connections ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) "
                f"ON CONFLICT(connection_id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in columns if c != 'connection_id')}",
                tuple(row[c] for c in columns),
            )

    def update(self, connection_id: str, **fields: Any) -> None:
        if not fields:
            return
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE whatsapp_connections SET {', '.join(f'{k} = ?' for k in fields)} WHERE connection_id = ?",
                         (*fields.values(), connection_id))

    def _one(self, where: str, params: tuple) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(f"SELECT * FROM whatsapp_connections WHERE {where}", params).fetchone()
        return dict(row) if row else None

    def get(self, connection_id: str) -> dict[str, Any] | None:
        return self._one("connection_id = ?", (connection_id,))

    def by_app_key(self, app_key: str) -> dict[str, Any] | None:
        return self._one("app_key = ?", (app_key,))

    def by_phone(self, phone_number_id: str) -> dict[str, Any] | None:
        return self._one("phone_number_id = ?", (phone_number_id,))

    def by_agent(self, agent_id: str) -> dict[str, Any] | None:
        return self._one("agent_id = ? ORDER BY updated_at DESC", (agent_id,))

    def list(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM whatsapp_connections WHERE company_id = ? AND org_id = ? ORDER BY created_at",
                                (company_id, org_id)).fetchall()
        return [dict(row) for row in rows]

    def delete(self, connection_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM whatsapp_connections WHERE connection_id = ?", (connection_id,))

    # ------------------------------------------------------ idempotencia
    def touch_owner(self, connection_id: str, number: str, now: int | None = None) -> None:
        """Ultimo mensaje del dueno: Meta solo deja escribirle texto libre dentro de las 24 h siguientes."""
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM whatsapp_owner_windows WHERE connection_id = ? AND number = ?", (connection_id, number))
            conn.execute("INSERT INTO whatsapp_owner_windows (connection_id, number, last_inbound_at) VALUES (?, ?, ?)",
                         (connection_id, number, int(now or _now())))

    def owner_window(self, connection_id: str, number: str) -> int | None:
        with self._connect() as conn:
            row = conn.execute("SELECT last_inbound_at FROM whatsapp_owner_windows WHERE connection_id = ? AND number = ?",
                               (connection_id, number)).fetchone()
        return int(row["last_inbound_at"]) if row else None

    def mark_message(self, message_id: str, connection_id: str | None, now: int | None = None) -> bool:
        """True si el mensaje es nuevo (y queda marcado); False si ya se proceso dentro del TTL."""
        now = now or _now()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM whatsapp_processed_messages WHERE created_at < ?", (now - IDEMPOTENCY_TTL_SECONDS,))
            cursor = conn.execute("INSERT OR IGNORE INTO whatsapp_processed_messages (message_id, connection_id, created_at) VALUES (?, ?, ?)",
                                  (message_id, connection_id, now))
            return cursor.rowcount > 0


class GraphClient:
    """Cliente minimo de la Graph API de WhatsApp (httpx; transporte inyectable en pruebas)."""

    def __init__(self, *, access_token: str, api_version: str, transport: Any = None, timeout: float = 20.0) -> None:
        self.access_token = access_token
        self.api_version = api_version or DEFAULT_API_VERSION
        self.transport = transport
        self.timeout = timeout

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if not self.access_token:
            raise WhatsAppConnectionError("La conexion de WhatsApp no tiene access token", 409)
        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport
        try:
            with httpx.Client(**client_kwargs) as client:
                response = client.request(method, f"{GRAPH_BASE}/{self.api_version}/{path.lstrip('/')}",
                                          headers={"Authorization": f"Bearer {self.access_token}"}, **kwargs)
        except httpx.HTTPError as exc:
            raise WhatsAppConnectionError(f"No se pudo conectar con Meta ({type(exc).__name__})", 502) from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            error = payload.get("error") if isinstance(payload, dict) else None
            message = (error or {}).get("message") if isinstance(error, dict) else None
            code = (error or {}).get("code") if isinstance(error, dict) else None
            raise WhatsAppConnectionError(f"Meta respondio {response.status_code}{f' (codigo {code})' if code else ''}: "
                                          f"{message or response.text[:200]}", 502)
        return payload if isinstance(payload, dict) else {}

    def phone_info(self, phone_number_id: str) -> dict[str, Any]:
        return self._request("GET", phone_number_id, params={"fields": "display_phone_number,verified_name,quality_rating"})

    def download_media(self, media_id: str, max_bytes: int = 16 * 1024 * 1024) -> tuple[bytes, str]:
        """Audio/imagen de un mensaje entrante: GET /{media_id} da una URL temporal que se baja con el mismo token."""
        info = self._request("GET", media_id)
        url = str(info.get("url") or "")
        if not url.startswith("https://"):
            raise WhatsAppConnectionError("Meta no devolvio la URL del archivo", 502)
        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport
        try:
            with httpx.Client(**client_kwargs) as client:
                response = client.get(url, headers={"Authorization": f"Bearer {self.access_token}"})
        except httpx.HTTPError as exc:
            raise WhatsAppConnectionError(f"No se pudo descargar el archivo de Meta ({type(exc).__name__})", 502) from exc
        if response.status_code >= 400:
            raise WhatsAppConnectionError(f"Meta respondio {response.status_code} al descargar el archivo", 502)
        if len(response.content) > max_bytes:
            raise WhatsAppConnectionError("El archivo supera el tamano maximo", 413)
        return response.content, str(info.get("mime_type") or response.headers.get("content-type") or "audio/ogg")

    def send_buttons(self, phone_number_id: str, to: str, body: str, buttons: list[dict[str, str]]) -> str:
        """Mensaje con botones de respuesta (hasta 3): el id del boton vuelve en el webhook como button_reply."""
        result = self._request("POST", f"{phone_number_id}/messages", json=_button_payload(to, body, buttons))
        messages = result.get("messages") or []
        return str(messages[0].get("id") or "") if messages and isinstance(messages[0], dict) else ""

    def upload_media(self, phone_number_id: str, data: bytes, mime_type: str, filename: str = "respuesta.mp3") -> str:
        """Sube un archivo a Meta (POST /{phone}/media) y devuelve su media id para mandarlo en un mensaje."""
        result = self._request("POST", f"{phone_number_id}/media", data={"messaging_product": "whatsapp", "type": mime_type},
                               files={"file": (filename, data, mime_type)})
        media_id = str(result.get("id") or "")
        if not media_id:
            raise WhatsAppConnectionError("Meta no devolvio el id del archivo subido", 502)
        return media_id

    def send_audio(self, phone_number_id: str, to: str, media_id: str) -> str:
        payload = {"messaging_product": "whatsapp", "to": to, "type": "audio", "audio": {"id": media_id}}
        result = self._request("POST", f"{phone_number_id}/messages", json=payload)
        messages = result.get("messages") or []
        return str(messages[0].get("id") or "") if messages and isinstance(messages[0], dict) else ""

    def send_image(self, phone_number_id: str, to: str, media_id: str, caption: str = "") -> str:
        image: dict[str, Any] = {"id": media_id}
        if caption:
            image["caption"] = caption[:1000]
        result = self._request("POST", f"{phone_number_id}/messages", json={"messaging_product": "whatsapp", "to": to, "type": "image",
                                                                            "image": image})
        messages = result.get("messages") or []
        return str(messages[0].get("id") or "") if messages and isinstance(messages[0], dict) else ""

    def send_text(self, phone_number_id: str, to: str, text: str) -> str:
        payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"preview_url": False, "body": text}}
        result = self._request("POST", f"{phone_number_id}/messages", json=payload)
        messages = result.get("messages") or []
        if not messages or not isinstance(messages[0], dict):
            raise WhatsAppConnectionError("Meta no devolvio el id del mensaje", 502)
        return str(messages[0].get("id") or "")


def _button_payload(to: str, body: str, buttons: list[dict[str, str]]) -> dict[str, Any]:
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive",
            "interactive": {"type": "button", "body": {"text": body[:1024]},
                            "action": {"buttons": [{"type": "reply", "reply": {"id": item["id"][:256], "title": item["title"][:20]}}
                                                   for item in buttons[:3]]}}}


class WhatsAppConnectionService:
    def __init__(self, store: WhatsAppConnectionStore, cipher: Any = None) -> None:
        self.store = store
        self.cipher = cipher
        self.transport: Any = None  # transporte httpx (pruebas)

    # ------------------------------------------------------------ cifrado
    def _encrypt(self, values: dict[str, str]) -> str | None:
        if not values:
            return None
        raw = json.dumps(values)
        return self.cipher.encrypt(raw) if self.cipher is not None else "plain:" + raw

    def secrets(self, row: dict[str, Any]) -> dict[str, str]:
        value = row.get("secrets_enc")
        if not value:
            return {}
        try:
            raw = value[6:] if value.startswith("plain:") else (self.cipher.decrypt(value) if self.cipher is not None else "{}")
            return json.loads(raw or "{}")
        except Exception:  # noqa: BLE001 - clave de cifrado cambiada: se tratan como ausentes
            logger.warning("whatsapp_connection_secrets_unreadable connection_id=%s", row.get("connection_id"))
            return {}

    # -------------------------------------------------------------- vistas
    @staticmethod
    def default_base_url() -> str:
        for name in ("AI_ENGINE_PUBLIC_BASE_URL", "PUBLIC_WIDGET_API_BASE_URL"):
            value = os.getenv(name, "").strip()
            if value:
                return value.rstrip("/")
        return ""

    def webhook_url(self, row: dict[str, Any], fallback_base: str = "") -> str:
        base = (row.get("public_base_url") or "").strip().rstrip("/") or self.default_base_url() or fallback_base.rstrip("/") or "http://localhost:8080"
        return f"{base}/api/webhooks/whatsapp/{row['app_key']}"

    def legacy_webhook_url(self, row: dict[str, Any], fallback_base: str = "") -> str | None:
        if not row.get("legacy_agent_id"):
            return None
        base = (row.get("public_base_url") or "").strip().rstrip("/") or self.default_base_url() or fallback_base.rstrip("/") or "http://localhost:8080"
        return f"{base}/api/internal/ai/agents/{row['legacy_agent_id']}/channels/whatsapp/webhook"

    def public(self, row: dict[str, Any], fallback_base: str = "") -> dict[str, Any]:
        secrets_ = self.secrets(row)
        hints = json.loads(row.get("secret_hints_json") or "{}")
        warnings = []
        if not secrets_.get("access_token"):
            warnings.append("Falta el access token: el agente no puede responder.")
        if not secrets_.get("app_secret"):
            warnings.append("Sin App Secret: los mensajes entrantes se aceptan con la firma no verificada.")
        if not row.get("agent_id"):
            warnings.append("Ningún agente responde este número.")
        owners = self.owner_numbers(row)
        if owners and not secrets_.get("app_secret"):
            warnings.append("Hay números de dueño pero falta el App Secret: sin firma de Meta no se reconocen como dueño.")
        if row.get("owner_only") and not (owners and secrets_.get("app_secret")):
            warnings.append("Solo el dueño está activo pero falta el App Secret o los números del dueño: no responde a nadie.")
        return {
            "connection_id": row["connection_id"], "provider": "whatsapp", "label": row["label"], "phone_number_id": row["phone_number_id"],
            "business_account_id": row["business_account_id"], "display_phone": row["display_phone"], "verify_token": row["verify_token"],
            "api_version": row["api_version"], "public_base_url": row["public_base_url"], "agent_id": row["agent_id"],
            "secret_hints": hints, "has_access_token": bool(secrets_.get("access_token")), "has_app_secret": bool(secrets_.get("app_secret")),
            "webhook_url": self.webhook_url(row, fallback_base), "legacy_webhook_url": self.legacy_webhook_url(row, fallback_base),
            "owner_numbers": owners, "owner_mode": bool(owners and secrets_.get("app_secret")), "owner_only": bool(row.get("owner_only")),
            "legacy_agent_id": row["legacy_agent_id"], "source": row["source"], "company_id": row["company_id"], "org_id": row["org_id"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "status": {
                "configured": bool(secrets_.get("access_token") and row.get("agent_id")),
                "verified_at": row["verified_at"], "last_inbound_at": row["last_inbound_at"], "last_signature": row["last_signature"],
                "last_send_at": row["last_send_at"], "last_send_error": row["last_send_error"],
                "last_test": {"at": row["last_test_at"], "ok": None if row["last_test_ok"] is None else bool(row["last_test_ok"]),
                              "detail": row["last_test_detail"]},
            },
            "warnings": warnings,
            "delivery": self._delivery_stats(row["connection_id"]),
        }

    @staticmethod
    def _delivery_stats(connection_id: str) -> dict[str, Any] | None:
        from clasificacion_langchain.channels.whatsapp_delivery import get_delivery

        delivery = get_delivery()
        if delivery is None:
            return None
        try:
            return delivery.stats(connection_id)
        except Exception:  # noqa: BLE001 - la vista de la conexion no depende de la medicion
            return None

    # ----------------------------------------------------------- escritura
    def require(self, connection_id: str | None, *, company_id: str, org_id: str) -> dict[str, Any]:
        row = self.store.get(connection_id or "")
        if row is None or row["company_id"] != company_id or row["org_id"] != org_id:
            raise WhatsAppConnectionError("Conexion de WhatsApp no encontrada en este tenant", 404)
        return row

    def list(self, *, company_id: str, org_id: str, fallback_base: str = "") -> list[dict[str, Any]]:
        return [self.public(row, fallback_base) for row in self.store.list(company_id=company_id, org_id=org_id)]

    def save(self, *, company_id: str, org_id: str, user_id: str | None, payload: dict[str, Any], connection_id: str | None = None,
             agent_ok: Callable[[str], bool] | None = None, source: str = "manual", legacy_agent_id: str | None = None) -> dict[str, Any]:
        previous = self.require(connection_id, company_id=company_id, org_id=org_id) if connection_id else None

        def text(name: str, limit: int = 200) -> str | None:
            if name in payload:
                return str(payload.get(name) or "").strip()[:limit] or None
            return (previous or {}).get(name)

        phone = text("phone_number_id", 40)
        if not phone or not re.fullmatch(r"\d{6,30}", phone):
            raise WhatsAppConnectionError("phone_number_id invalido: es el identificador numerico del numero (API Setup en Meta)")
        waba = text("business_account_id", 40)
        if waba and not re.fullmatch(r"\d{6,30}", waba):
            raise WhatsAppConnectionError("business_account_id (WABA) invalido: debe ser numerico")
        other = self.store.by_phone(phone)
        if other is not None and other["connection_id"] != (previous or {}).get("connection_id"):
            raise WhatsAppConnectionError("Ese numero ya esta conectado" + (" en este tenant" if other["company_id"] == company_id else " en otro tenant"), 409)
        verify_token = text("verify_token", 120) or (previous or {}).get("verify_token") or secrets.token_urlsafe(24)
        if len(verify_token) < 8:
            raise WhatsAppConnectionError("El verify token debe tener al menos 8 caracteres")
        api_version = text("api_version", 12) or DEFAULT_API_VERSION
        if not re.fullmatch(r"v\d{1,3}\.\d", api_version):
            raise WhatsAppConnectionError("Version de Graph API invalida (ej. v23.0)")
        base = text("public_base_url", 300)
        if base and not base.startswith(("https://", "http://")):
            raise WhatsAppConnectionError("La URL publica debe empezar con https://")
        agent_id = text("agent_id", 80)
        if agent_id and agent_ok is not None and not agent_ok(agent_id):
            raise WhatsAppConnectionError("El agente no pertenece a este tenant", 404)
        if agent_id:
            bound = self.store.by_agent(agent_id)
            if bound is not None and bound["connection_id"] != (previous or {}).get("connection_id"):
                raise WhatsAppConnectionError("Ese agente ya responde otro numero de WhatsApp", 409)
        owners = normalize_numbers(payload["owner_numbers"]) if "owner_numbers" in payload else self.owner_numbers(previous or {})
        owner_only = bool(payload["owner_only"]) if "owner_only" in payload else bool((previous or {}).get("owner_only"))
        values = self.secrets(previous) if previous else {}
        raw_secrets = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        for name in SECRET_FIELDS:
            value = raw_secrets.get(name, payload.get(name))
            if value == CLEAR:
                values.pop(name, None)
            elif isinstance(value, str) and value.strip():
                values[name] = value.strip()
        now = _now()
        row = {
            "connection_id": (previous or {}).get("connection_id") or f"wa_{uuid.uuid4().hex[:16]}",
            "company_id": company_id, "org_id": org_id,
            "app_key": (previous or {}).get("app_key") or secrets.token_urlsafe(18),
            "label": (text("label", 120) or (previous or {}).get("label") or "WhatsApp"),
            "phone_number_id": phone, "business_account_id": waba, "display_phone": text("display_phone", 40),
            "verify_token": verify_token, "api_version": api_version, "public_base_url": base.rstrip("/") if base else None,
            "agent_id": agent_id, "secrets_enc": self._encrypt(values), "owner_numbers": ",".join(owners) or None,
            "owner_only": 1 if owner_only else 0,
            "secret_hints_json": json.dumps({name: _hint(value) for name, value in values.items()}),
            "source": (previous or {}).get("source") or source, "legacy_agent_id": (previous or {}).get("legacy_agent_id") or legacy_agent_id,
            "created_by": (previous or {}).get("created_by") or user_id, "created_at": (previous or {}).get("created_at") or now, "updated_at": now,
        }
        self.store.upsert(row)
        return self.store.get(row["connection_id"]) or row

    def delete(self, connection_id: str, *, company_id: str, org_id: str) -> None:
        self.require(connection_id, company_id=company_id, org_id=org_id)
        self.store.delete(connection_id)

    # ------------------------------------------------------------- dueno
    @staticmethod
    def owner_numbers(row: dict[str, Any]) -> list[str]:
        return [item for item in str(row.get("owner_numbers") or "").split(",") if item]

    def is_owner(self, row: dict[str, Any] | None, number: str) -> bool:
        """El remitente es el dueno solo si la conexion verifica la firma de Meta (App Secret) y su numero esta en la lista."""
        if row is None or not number:
            return False
        return bool(self.secrets(row).get("app_secret")) and re.sub(r"\D", "", str(number)) in self.owner_numbers(row)

    # ----------------------------------------------------------------- Meta
    def client(self, row: dict[str, Any]) -> GraphClient:
        return GraphClient(access_token=self.secrets(row).get("access_token", ""), api_version=row["api_version"], transport=self.transport)

    def probe(self, row: dict[str, Any]) -> dict[str, Any]:
        try:
            info = self.client(row).phone_info(row["phone_number_id"])
            ok = True
            detail = (f"{info.get('verified_name') or 'sin nombre verificado'} · {info.get('display_phone_number') or row['phone_number_id']}"
                      f" · calidad {info.get('quality_rating') or 'desconocida'}")
            updates: dict[str, Any] = {}
            if info.get("display_phone_number") and not row.get("display_phone"):
                updates["display_phone"] = str(info["display_phone_number"])[:40]
        except WhatsAppConnectionError as exc:
            ok, info, detail, updates = False, {}, str(exc)[:300], {}
        self.store.update(row["connection_id"], last_test_at=_now(), last_test_ok=1 if ok else 0, last_test_detail=detail, **updates)
        return {"ok": ok, "detail": detail, "result": info}

    def send(self, row: dict[str, Any], to: str, text: str) -> str:
        try:
            message_id = self.client(row).send_text(row["phone_number_id"], to, text)
        except WhatsAppConnectionError as exc:
            self.store.update(row["connection_id"], last_send_error=f"{time.strftime('%Y-%m-%d %H:%M')} · {str(exc)[:280]}")
            raise
        self.store.update(row["connection_id"], last_send_at=_now(), last_send_error=None)
        return message_id

    # ------------------------------------------------------------ migracion
    def migrate_legacy(self, agents: list[Any], read_config: Callable[[Any], dict[str, Any]], env: dict[str, str]) -> list[dict[str, Any]]:
        """Crea (una vez) la conexion del tenant desde whatsapp.config.json de cada agente y la vincula a ese agente."""
        results = []
        token = (env.get("WHATSAPP_ACCESS_TOKEN") or "").strip()
        for agent in agents:
            try:
                config = read_config(agent) or {}
            except Exception:  # noqa: BLE001 - archivo ilegible: se omite
                continue
            phone = str(config.get("phone_number_id") or "").strip()
            if not phone:
                continue
            existing = self.store.by_phone(phone)
            if existing is not None:
                results.append({"agent_id": agent.agent_id, "outcome": "existing", "connection_id": existing["connection_id"]})
                continue
            payload = {
                "label": f"WhatsApp · {agent.name}"[:120], "phone_number_id": phone,
                "business_account_id": str(config.get("business_account_id") or "").strip() or None,
                "verify_token": str(config.get("verify_token") or "").strip() or None,
                "agent_id": None if self.store.by_agent(agent.agent_id) else agent.agent_id,
                "secrets": {"access_token": token} if token else {},
            }
            try:
                row = self.save(company_id=agent.company_id, org_id=agent.org_id, user_id=None, payload=payload, source="migracion",
                                legacy_agent_id=agent.agent_id)
                results.append({"agent_id": agent.agent_id, "outcome": "created", "connection_id": row["connection_id"]})
                logger.info("whatsapp_connection_migrated agent_id=%s connection_id=%s", agent.agent_id, row["connection_id"])
            except WhatsAppConnectionError as exc:
                logger.warning("whatsapp_connection_migration_skipped agent_id=%s detail=%s", agent.agent_id, exc)
                results.append({"agent_id": agent.agent_id, "outcome": "skipped", "detail": str(exc)})
        return results


_SERVICE: WhatsAppConnectionService | None = None


def configure(service: WhatsAppConnectionService | None) -> None:
    global _SERVICE
    _SERVICE = service


def get_service() -> WhatsAppConnectionService | None:
    return _SERVICE
