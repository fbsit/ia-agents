"""Suscripciones, pagos y eventos de proveedores de pago (sobre dbapi: SQLite o Postgres)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from clasificacion_langchain.persistence import dbapi

SCHEMA = """
CREATE TABLE IF NOT EXISTS billing_subscriptions (
    company_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL DEFAULT '',
    plan_key TEXT NOT NULL,
    status TEXT NOT NULL,
    provider TEXT,
    currency TEXT,
    provider_customer_id TEXT,
    provider_subscription_id TEXT,
    current_period_end REAL,
    trial_end REAL,
    cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
    limits_override_json TEXT,
    pending_plan_key TEXT,
    note TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_billing_sub_provider ON billing_subscriptions (provider, provider_subscription_id);
CREATE TABLE IF NOT EXISTS billing_payments (
    payment_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_ref TEXT,
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    plan_key TEXT,
    period_end REAL,
    note TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_billing_pay_company ON billing_payments (company_id, created_at);
CREATE TABLE IF NOT EXISTS billing_events (
    event_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    event_type TEXT NOT NULL,
    company_id TEXT,
    status TEXT NOT NULL,
    detail TEXT,
    received_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_billing_events_received ON billing_events (received_at);
"""

STATUSES = ("trialing", "active", "past_due", "canceled", "suspended", "pending")


class BillingStore:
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

    # ------------------------------------------------------------ suscripciones
    def get(self, company_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM billing_subscriptions WHERE company_id = ?", (company_id,)).fetchone()
        return self._sub(row)

    def by_provider_subscription(self, provider: str, subscription_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM billing_subscriptions WHERE provider = ? AND provider_subscription_id = ?",
                               (provider, subscription_id)).fetchone()
        return self._sub(row)

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM billing_subscriptions ORDER BY updated_at DESC").fetchall()
        return [sub for sub in (self._sub(row) for row in rows) if sub is not None]

    @staticmethod
    def _sub(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["limits_override"] = json.loads(data.pop("limits_override_json") or "{}")
        data["cancel_at_period_end"] = bool(data.get("cancel_at_period_end"))
        return data

    def upsert(self, company_id: str, **fields: Any) -> dict[str, Any]:
        now = self.clock()
        if "limits_override" in fields:
            fields["limits_override_json"] = json.dumps(fields.pop("limits_override") or {}, ensure_ascii=False)
        if "cancel_at_period_end" in fields:
            fields["cancel_at_period_end"] = 1 if fields["cancel_at_period_end"] else 0
        with self._lock, self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM billing_subscriptions WHERE company_id = ?", (company_id,)).fetchone()
            if exists is None:
                base = {"org_id": "", "plan_key": fields.get("plan_key") or "interno", "status": fields.get("status") or "active",
                        "created_at": now, "updated_at": now, **fields}
                columns = ["company_id", *base.keys()]
                conn.execute(f"INSERT INTO billing_subscriptions ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                             (company_id, *base.values()))
            elif fields:
                fields["updated_at"] = now
                assignments = ", ".join(f"{name} = ?" for name in fields)
                conn.execute(f"UPDATE billing_subscriptions SET {assignments} WHERE company_id = ?", (*fields.values(), company_id))
        return self.get(company_id) or {}

    # ------------------------------------------------------------ pagos
    def add_payment(self, *, company_id: str, provider: str, amount: float, currency: str, status: str, provider_ref: str | None = None,
                    plan_key: str | None = None, period_end: float | None = None, note: str | None = None) -> str:
        payment_id = f"pay_{uuid.uuid4().hex[:20]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO billing_payments (payment_id, company_id, provider, provider_ref, amount, currency, status, plan_key, period_end, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (payment_id, company_id, provider, provider_ref, float(amount), currency.upper(), status, plan_key, period_end, note, self.clock()),
            )
        return payment_id

    def payments(self, company_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if company_id:
                rows = conn.execute("SELECT * FROM billing_payments WHERE company_id = ? ORDER BY created_at DESC LIMIT ?", (company_id, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM billing_payments ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------ eventos (idempotencia)
    def claim_event(self, provider: str, event_id: str, event_type: str, company_id: str | None) -> bool:
        """True si es la primera vez que llega este evento del proveedor (los reintentos del proveedor no se aplican dos veces)."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO billing_events (event_key, provider, event_type, company_id, status, received_at) VALUES (?, ?, ?, ?, 'received', ?)",
                (f"{provider}:{event_id}", provider, event_type, company_id, self.clock()),
            )
            return cursor.rowcount > 0

    def finish_event(self, provider: str, event_id: str, status: str, detail: str | None = None, company_id: str | None = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE billing_events SET status = ?, detail = ?, company_id = IFNULL(?, company_id) WHERE event_key = ?",
                         (status, (detail or "")[:300] or None, company_id, f"{provider}:{event_id}"))

    def release_event(self, provider: str, event_id: str) -> None:
        """Un evento que fallo al aplicarse se libera para que el reintento del proveedor lo procese."""
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM billing_events WHERE event_key = ?", (f"{provider}:{event_id}",))

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM billing_events ORDER BY received_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
