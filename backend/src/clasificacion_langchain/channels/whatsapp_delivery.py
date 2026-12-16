"""
Entrega de WhatsApp medida y con reintentos (bandeja de salida `whatsapp_outbox`).

Cada respuesta a un cliente queda registrada antes de enviarse:

    queued -> accepted (Meta devolvio el wamid) -> delivered -> read
           -> retrying (error temporal: red, 5xx, limite de tasa) -> ... -> accepted | failed
           -> failed (error permanente: token invalido, destinatario no permitido, ventana de 24 h cerrada,
                      o se agotaron los reintentos)

- El primer intento es inmediato (con un reintento corto si falla la red). Los siguientes los hace `retry_due()`, que
  corre en el planificador periodico del motor, con espera creciente (WHATSAPP_RETRY_DELAYS, segundos) y hasta
  WHATSAPP_MAX_ATTEMPTS intentos.
- Los estados que Meta manda al mismo webhook (`statuses`: sent, delivered, read, failed) actualizan la fila por wamid.
- `stats()` calcula la tasa de entrega de una conexion: entregados / (entregados + fallidos + aceptados sin acuse
  despues de WHATSAPP_ACK_GRACE_SECONDS). La consola la muestra en Canales y operations/alerts.py avisa si baja de
  ALERT_WHATSAPP_DELIVERY_MIN (0.99) con al menos ALERT_WHATSAPP_MIN_MESSAGES mensajes en la ventana.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS whatsapp_outbox (
    outbox_id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    agent_id TEXT,
    session_id TEXT,
    to_number TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    error_code TEXT,
    wamid TEXT,
    created_at REAL NOT NULL,
    next_attempt_at REAL,
    accepted_at REAL,
    delivered_at REAL,
    read_at REAL,
    failed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_wa_outbox_conn_created ON whatsapp_outbox (connection_id, created_at);
CREATE INDEX IF NOT EXISTS idx_wa_outbox_status_next ON whatsapp_outbox (status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_wa_outbox_wamid ON whatsapp_outbox (wamid);
"""

# Codigos de error de la Cloud API que no tiene sentido reintentar.
PERMANENT_CODES = {
    "190",      # token invalido o vencido
    "10", "200", "100",  # permisos / parametro invalido
    "131008",   # falta un parametro
    "131009",   # valor de parametro invalido
    "131021",   # remitente y destinatario iguales
    "131026",   # el destinatario no puede recibir mensajes
    "131030",   # destinatario no esta en la lista permitida (numero de prueba)
    "131031",   # cuenta bloqueada
    "131047",   # mas de 24 h desde el ultimo mensaje del cliente (requiere plantilla)
    "131051",   # tipo de mensaje no soportado
    "133010",   # numero no registrado
}
TRANSIENT_CODES = {"4", "80007", "130429", "131048", "131056", "131000", "131016", "2"}  # limites de tasa y fallas de Meta


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default


def retry_delays() -> list[int]:
    raw = os.getenv("WHATSAPP_RETRY_DELAYS", "15,60,300,900,3600")
    values = [int(item) for item in re.findall(r"\d+", raw)]
    return values or [15, 60, 300, 900, 3600]


def classify_error(message: str) -> tuple[str | None, bool]:
    """(codigo de Meta, es_transitorio) a partir del texto del error del cliente de Graph."""
    text = message or ""
    code_match = re.search(r"codigo (\d+)", text)
    code = code_match.group(1) if code_match else None
    status_match = re.search(r"Meta respondio (\d{3})", text)
    status = int(status_match.group(1)) if status_match else None
    if code in PERMANENT_CODES:
        return code, False
    if code in TRANSIENT_CODES:
        return code, True
    if "No se pudo conectar" in text or "no devolvio el id" in text:
        return code, True
    if status is not None:
        return code, status >= 500 or status == 429
    if "access token" in text.lower():
        return code, False
    return code, True


class WhatsAppOutboxStore:
    def __init__(self, db_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, *, connection_id: str, company_id: str, agent_id: str | None, session_id: str | None, to_number: str, body: str) -> str:
        outbox_id = f"wo_{uuid.uuid4().hex[:20]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO whatsapp_outbox (outbox_id, connection_id, company_id, agent_id, session_id, to_number, body, status, attempts, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?)",
                (outbox_id, connection_id, company_id, agent_id, session_id, to_number, body[:4096], self.clock()),
            )
        return outbox_id

    def get(self, outbox_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM whatsapp_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
        return dict(row) if row is not None else None

    def update(self, outbox_id: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE whatsapp_outbox SET {assignments} WHERE outbox_id = ?", (*fields.values(), outbox_id))

    def claim_due(self, limit: int = 50) -> list[dict[str, Any]]:
        """Filas a reintentar ya vencidas; pasan a 'sending' atomicamente para que dos procesos no las envien dos veces."""
        now = self.clock()
        claimed: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT outbox_id FROM whatsapp_outbox WHERE status = 'retrying' AND next_attempt_at <= ? ORDER BY next_attempt_at LIMIT ?",
                (now, limit),
            ).fetchall()
            for row in rows:
                cursor = conn.execute("UPDATE whatsapp_outbox SET status = 'sending', next_attempt_at = ? WHERE outbox_id = ? AND status = 'retrying'",
                                      (now, row["outbox_id"]))
                if cursor.rowcount:
                    claimed.append(dict(conn.execute("SELECT * FROM whatsapp_outbox WHERE outbox_id = ?", (row["outbox_id"],)).fetchone()))
        return claimed

    def requeue_stuck_sending(self, older_than: float = 300.0) -> int:
        """Envios de un proceso que murio a mitad ('sending' tomado hace rato, o 'queued' sin primer intento): a reintento."""
        now = self.clock()
        with self._lock, self._connect() as conn:
            stuck = conn.execute(
                "UPDATE whatsapp_outbox SET status = 'retrying', next_attempt_at = ? WHERE status = 'sending' AND next_attempt_at < ?",
                (now, now - older_than),
            ).rowcount
            stuck += conn.execute(
                "UPDATE whatsapp_outbox SET status = 'retrying', next_attempt_at = ? WHERE status = 'queued' AND created_at < ?",
                (now, now - older_than),
            ).rowcount
        return stuck

    def apply_status(self, wamid: str, status: str, at: float, error: str | None = None, code: str | None = None) -> bool:
        column = {"delivered": "delivered_at", "read": "read_at", "failed": "failed_at"}.get(status)
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT outbox_id, status FROM whatsapp_outbox WHERE wamid = ?", (wamid,)).fetchone()
            if row is None:
                return False
            if status == "sent":
                return True
            if column is None:
                return False
            rank = {"accepted": 1, "delivered": 2, "read": 3, "failed": 2}
            new_status = status if rank.get(status, 0) >= rank.get(row["status"], 0) or status == "failed" else row["status"]
            if status == "failed" and row["status"] == "read":
                new_status = "read"
            conn.execute(
                f"UPDATE whatsapp_outbox SET {column} = IFNULL({column}, ?), status = ?, last_error = IFNULL(?, last_error), "
                "error_code = IFNULL(?, error_code) WHERE outbox_id = ?",
                (at, new_status, error, code, row["outbox_id"]),
            )
            if status == "read":
                conn.execute("UPDATE whatsapp_outbox SET delivered_at = IFNULL(delivered_at, ?) WHERE outbox_id = ?", (at, row["outbox_id"]))
        return True

    def counts(self, connection_id: str | None, since: float) -> dict[str, int]:
        where = "created_at >= ?" + (" AND connection_id = ?" if connection_id else "")
        params: tuple[Any, ...] = (since, connection_id) if connection_id else (since,)
        grace = self.clock() - _env_int("WHATSAPP_ACK_GRACE_SECONDS", 600)
        with self._connect() as conn:
            rows = conn.execute(f"SELECT status, COUNT(*) AS n FROM whatsapp_outbox WHERE {where} GROUP BY status", params).fetchall()
            unacked = conn.execute(
                f"SELECT COUNT(*) AS n FROM whatsapp_outbox WHERE {where} AND status = 'accepted' AND accepted_at < ?", (*params, grace)
            ).fetchone()
        result = {str(row["status"]): int(row["n"] or 0) for row in rows}
        result["accepted_unacked"] = int(unacked["n"] or 0) if unacked is not None else 0
        return result


def delivery_stats(counts: dict[str, int]) -> dict[str, Any]:
    delivered = counts.get("delivered", 0) + counts.get("read", 0)
    failed = counts.get("failed", 0)
    unacked = counts.get("accepted_unacked", 0)
    in_flight = counts.get("queued", 0) + counts.get("sending", 0) + counts.get("retrying", 0) + (counts.get("accepted", 0) - unacked)
    settled = delivered + failed + unacked
    return {
        "total": sum(value for key, value in counts.items() if key != "accepted_unacked"),
        "delivered": delivered,
        "read": counts.get("read", 0),
        "failed": failed,
        "retrying": counts.get("retrying", 0),
        "unacknowledged": unacked,
        "in_flight": max(0, in_flight),
        "delivery_rate": round(delivered / settled, 4) if settled else None,
    }


class WhatsAppDelivery:
    """Envia por la conexion del tenant con bandeja de salida, reintentos y acuses de Meta."""

    def __init__(self, store: WhatsAppOutboxStore, connections: Any, sleep: Callable[[float], None] = time.sleep) -> None:
        self.store = store
        self.connections = connections  # WhatsAppConnectionService
        self.sleep = sleep

    def send(self, row: dict[str, Any], to_number: str, text: str, *, agent_id: str | None = None, session_id: str | None = None) -> dict[str, Any]:
        outbox_id = self.store.create(connection_id=row["connection_id"], company_id=row["company_id"], agent_id=agent_id,
                                      session_id=session_id, to_number=to_number, body=text)
        return self._attempt(row, self.store.get(outbox_id) or {}, quick_retry=True)

    def _attempt(self, row: dict[str, Any], item: dict[str, Any], *, quick_retry: bool = False) -> dict[str, Any]:
        from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError

        outbox_id = item["outbox_id"]
        attempts = int(item.get("attempts") or 0)
        tries = 2 if quick_retry else 1
        error_text = ""
        for index in range(tries):
            attempts += 1
            try:
                wamid = self.connections.send(row, item["to_number"], item["body"])
            except WhatsAppConnectionError as exc:
                error_text = str(exc)
                code, transient = classify_error(error_text)
                if index + 1 < tries and error_text.startswith("No se pudo conectar"):
                    self.sleep(1.0)  # falla de red: un reintento corto antes de diferir
                    continue
                return self._failed_attempt(item, attempts, error_text, code, transient)
            now = self.store.clock()
            self.store.update(outbox_id, status="accepted", attempts=attempts, wamid=wamid, accepted_at=now, last_error=None, next_attempt_at=None)
            return {"outbox_id": outbox_id, "status": "accepted", "wamid": wamid, "attempts": attempts}
        code, transient = classify_error(error_text)
        return self._failed_attempt(item, attempts, error_text, code, transient)

    def _failed_attempt(self, item: dict[str, Any], attempts: int, error_text: str, code: str | None, transient: bool) -> dict[str, Any]:
        outbox_id = item["outbox_id"]
        max_attempts = _env_int("WHATSAPP_MAX_ATTEMPTS", 6)
        now = self.store.clock()
        if transient and attempts < max_attempts:
            delays = retry_delays()
            delay = delays[min(attempts - 1, len(delays) - 1)]
            self.store.update(outbox_id, status="retrying", attempts=attempts, last_error=error_text[:300], error_code=code, next_attempt_at=now + delay)
            logger.warning("whatsapp_send_retry outbox_id=%s attempt=%s next_in=%ss code=%s detail=%s", outbox_id, attempts, delay, code, error_text[:200])
            return {"outbox_id": outbox_id, "status": "retrying", "attempts": attempts, "error": error_text, "next_in": delay}
        self.store.update(outbox_id, status="failed", attempts=attempts, last_error=error_text[:300], error_code=code, failed_at=now, next_attempt_at=None)
        logger.warning("whatsapp_send_failed outbox_id=%s attempts=%s code=%s permanent=%s detail=%s", outbox_id, attempts, code, not transient, error_text[:200])
        from clasificacion_langchain.operations.alerts import record_event

        record_event("whatsapp_send_failed", f"{item.get('connection_id')} codigo {code or '-'}: {error_text[:180]}")
        return {"outbox_id": outbox_id, "status": "failed", "attempts": attempts, "error": error_text}

    def retry_due(self) -> int:
        self.store.requeue_stuck_sending()
        done = 0
        for item in self.store.claim_due():
            row = self.connections.store.get(item["connection_id"])
            if row is None:
                self.store.update(item["outbox_id"], status="failed", failed_at=self.store.clock(), last_error="La conexion ya no existe")
                continue
            self._attempt(row, item)
            done += 1
        return done

    def apply_statuses(self, payload: dict[str, Any]) -> int:
        """Acuses de Meta (`statuses`) del webhook: sent / delivered / read / failed por wamid."""
        applied = 0
        for entry in payload.get("entry") or []:
            if not isinstance(entry, dict):
                continue
            for change in entry.get("changes") or []:
                value = change.get("value") if isinstance(change, dict) else None
                if not isinstance(value, dict):
                    continue
                for status in value.get("statuses") or []:
                    if not isinstance(status, dict) or not status.get("id"):
                        continue
                    errors = status.get("errors") if isinstance(status.get("errors"), list) else []
                    first = errors[0] if errors and isinstance(errors[0], dict) else {}
                    error_text = (str(first.get("title") or first.get("message") or "") or None) if first else None
                    try:
                        at = float(status.get("timestamp") or self.store.clock())
                    except (TypeError, ValueError):
                        at = self.store.clock()
                    if self.store.apply_status(str(status["id"]), str(status.get("status") or ""), at, error_text,
                                               str(first.get("code")) if first.get("code") is not None else None):
                        applied += 1
        return applied

    def stats(self, connection_id: str | None, days: int = 7) -> dict[str, Any]:
        since = self.store.clock() - days * 86400
        return {"days": days, **delivery_stats(self.store.counts(connection_id, since))}


_DELIVERY: WhatsAppDelivery | None = None


def configure(delivery: WhatsAppDelivery | None) -> None:
    global _DELIVERY
    _DELIVERY = delivery


def get_delivery() -> WhatsAppDelivery | None:
    return _DELIVERY
