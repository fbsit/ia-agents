"""
Libro de uso (billable_events). Base para cobrar por uso SIN precios todavia.

Cada evento: tenant (company_id + org_id), agente (si aplica), tipo, cantidad, dia (UTC, YYYY-MM-DD) y una
clave de idempotencia UNICA: registrar dos veces el mismo hecho (reintento, doble hook) no duplica la fila.

Tipos de evento:
  chat_turn               turno de chat respondido por un agente (meta: canal, proveedor/modelo, tokens si el LLM los informo)
  tool_read / tool_write  ejecucion de una herramienta del agente (lectura / escritura)
  flow_execution          ejecucion de un flujo (manual, disparador, agente, comercio)
  commerce_cart           carrito creado o actualizado en la tienda
  commerce_checkout_link  link de checkout / pago entregado al cliente
  commerce_draft_order    borrador de pedido creado en la tienda
  memory_extraction       extraccion de memoria de una conversacion (LLM)

Como se conectaran precios despues (no implementado): una tabla de tarifas por plan
(event_type -> precio unitario, tramos, incluidos del plan) se aplica sobre summary() del periodo;
la factura = sum(cantidad * tarifa) por tipo menos lo incluido. Como el libro guarda hechos y no montos,
cambiar precios no requiere migrar datos, y la idempotencia garantiza que no se cobre dos veces.

record() nunca rompe al llamador: si el libro no esta configurado o falla, solo registra un aviso.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

EVENT_TYPES = ("chat_turn", "tool_read", "tool_write", "flow_execution", "commerce_cart", "commerce_checkout_link",
               "commerce_draft_order", "memory_extraction")
EVENT_LABELS = {
    "chat_turn": "Turnos de chat (LLM)",
    "tool_read": "Herramientas de lectura",
    "tool_write": "Herramientas de escritura",
    "flow_execution": "Ejecuciones de flujos",
    "commerce_cart": "Carritos de tienda",
    "commerce_checkout_link": "Links de checkout enviados",
    "commerce_draft_order": "Borradores de pedido",
    "memory_extraction": "Extracciones de memoria",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS billable_events (
    event_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL DEFAULT '',
    agent_id TEXT,
    event_type TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    day TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_billable_tenant_day ON billable_events (company_id, org_id, day);
"""


def _day(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


class UsageLedger:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, *, company_id: str, event_type: str, org_id: str | None = "", agent_id: str | None = None, quantity: int = 1,
               idempotency_key: str | None = None, meta: dict[str, Any] | None = None, at_ms: int | None = None) -> bool:
        """Registra un evento. Devuelve False si la clave de idempotencia ya existia (no se duplica)."""
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Tipo de evento de uso desconocido: {event_type}")
        if not company_id:
            raise ValueError("company_id es obligatorio")
        now = int(at_ms or time.time() * 1000)
        key = idempotency_key or f"{event_type}:{uuid.uuid4().hex}"
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO billable_events (event_id, idempotency_key, company_id, org_id, agent_id, event_type, quantity, day, "
                "created_at_ms, meta_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"ev_{uuid.uuid4().hex[:20]}", key[:300], company_id, org_id or "", agent_id or None, event_type, max(1, int(quantity or 1)),
                 _day(now), now, json.dumps(meta or {}, ensure_ascii=False, default=str)[:2000]),
            )
            return cursor.rowcount > 0

    def count(self, *, company_id: str, event_type: str, from_day: str) -> int:
        """Cantidad de un tipo de evento del tenant desde un dia (todas las orgs del company_id)."""
        with self._connect() as conn:
            row = conn.execute("SELECT SUM(quantity) AS total FROM billable_events WHERE company_id = ? AND event_type = ? AND day >= ?",
                               (company_id, event_type, from_day)).fetchone()
        return int((row["total"] if row is not None else 0) or 0)

    def summary(self, *, company_id: str, org_id: str, from_day: str, to_day: str) -> dict[str, Any]:
        """Totales del tenant en [from_day, to_day] (inclusive): por tipo, por dia y por agente."""
        params = (company_id, org_id, from_day, to_day)
        where = "company_id = ? AND org_id = ? AND day >= ? AND day <= ?"
        with self._connect() as conn:
            by_type = conn.execute(f"SELECT event_type, SUM(quantity) AS total FROM billable_events WHERE {where} GROUP BY event_type", params).fetchall()
            by_day = conn.execute(f"SELECT day, event_type, SUM(quantity) AS total FROM billable_events WHERE {where} GROUP BY day, event_type ORDER BY day",
                                  params).fetchall()
            by_agent = conn.execute(f"SELECT agent_id, event_type, SUM(quantity) AS total FROM billable_events WHERE {where} AND agent_id IS NOT NULL "
                                    "GROUP BY agent_id, event_type", params).fetchall()
            tokens = conn.execute(f"SELECT meta_json FROM billable_events WHERE {where} AND event_type = 'chat_turn'", params).fetchall()
        totals = {event_type: 0 for event_type in EVENT_TYPES}
        for row in by_type:
            totals[row["event_type"]] = int(row["total"] or 0)
        days: dict[str, dict[str, int]] = {}
        for row in by_day:
            days.setdefault(row["day"], {})[row["event_type"]] = int(row["total"] or 0)
        agents: dict[str, dict[str, int]] = {}
        for row in by_agent:
            agents.setdefault(row["agent_id"], {})[row["event_type"]] = int(row["total"] or 0)
        prompt_tokens = completion_tokens = 0
        for row in tokens:
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except ValueError:
                continue
            prompt_tokens += int(meta.get("prompt_tokens") or 0)
            completion_tokens += int(meta.get("completion_tokens") or 0)
        return {
            "from": from_day, "to": to_day, "totals": totals, "labels": EVENT_LABELS,
            "days": [{"day": day, **values} for day, values in sorted(days.items())],
            "agents": [{"agent_id": agent_id, **values} for agent_id, values in agents.items()],
            "tokens": {"prompt": prompt_tokens, "completion": completion_tokens},
        }


_LEDGER: UsageLedger | None = None


def configure(ledger: UsageLedger | None) -> None:
    global _LEDGER
    _LEDGER = ledger


def get_ledger() -> UsageLedger | None:
    return _LEDGER


def record(**kwargs: Any) -> bool:
    """Hook seguro para los componentes: no-op si no hay libro configurado; nunca lanza."""
    ledger = _LEDGER
    if ledger is None or not kwargs.get("company_id"):
        return False
    try:
        return ledger.record(**kwargs)
    except Exception as exc:  # noqa: BLE001 - medir uso nunca rompe un turno
        logger.warning("usage_record_failed event_type=%s detail=%s", kwargs.get("event_type"), exc)
        return False
