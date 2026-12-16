"""Configuracion de comercio por agente: conexion de tienda del tenant y flujo de compra."""

from __future__ import annotations

import time
from typing import Any

from .sqlite_base import SqliteBase


class CommerceAgentSettingsStore(SqliteBase):
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS commerce_agent_settings (
        agent_id TEXT PRIMARY KEY,
        company_id TEXT NOT NULL,
        org_id TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        connection_id TEXT,
        flow_id TEXT,
        updated_by TEXT,
        updated_at INTEGER NOT NULL
    );
    """

    def get(self, agent: Any) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM commerce_agent_settings WHERE agent_id = ?", (agent.agent_id,)).fetchone()
        if row is None or row["company_id"] != agent.company_id or row["org_id"] != agent.org_id:
            return None
        return dict(row)

    def save(self, agent: Any, *, enabled: bool, connection_id: str | None, flow_id: str | None, user_id: str | None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO commerce_agent_settings (agent_id, company_id, org_id, enabled, connection_id, flow_id, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET company_id = excluded.company_id, org_id = excluded.org_id, enabled = excluded.enabled,
                    connection_id = excluded.connection_id, flow_id = excluded.flow_id, updated_by = excluded.updated_by, updated_at = excluded.updated_at
                """,
                (agent.agent_id, agent.company_id, agent.org_id, 1 if enabled else 0, connection_id, flow_id, user_id, int(time.time())),
            )
