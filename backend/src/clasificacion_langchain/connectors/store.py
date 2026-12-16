"""
Persistencia SQLite de conexiones OAuth por tenant, estados OAuth pendientes,
registros de disparadores de flujos publicados y deduplicacion de eventos.

Las tablas se crean solas (igual que el resto de stores) en SQLITE_DB_PATH.
Los tokens se guardan SOLO cifrados (ver crypto.py) y nunca salen por la API.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

PUBLIC_FIELDS = (
    "connection_id",
    "org_id",
    "company_id",
    "provider",
    "account_label",
    "account_email",
    "team_id",
    "team_name",
    "bot_user_id",
    "scopes",
    "expires_at",
    "status",
    "last_error",
    "created_by",
    "created_at",
    "updated_at",
    "last_used_at",
    "gmail_watch_expiration",
    "oauth_source",
)


def _now() -> int:
    return int(time.time())


class ConnectorStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS connector_connections (
                    connection_id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    account_label TEXT NOT NULL DEFAULT '',
                    account_email TEXT,
                    team_id TEXT,
                    team_name TEXT,
                    bot_user_id TEXT,
                    scopes TEXT NOT NULL DEFAULT '',
                    access_token_enc TEXT,
                    refresh_token_enc TEXT,
                    expires_at INTEGER,
                    status TEXT NOT NULL DEFAULT 'active',
                    last_error TEXT,
                    created_by TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_used_at INTEGER,
                    gmail_history_id TEXT,
                    gmail_watch_expiration INTEGER,
                    metadata_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_connector_tenant
                    ON connector_connections (company_id, org_id, provider);
                CREATE INDEX IF NOT EXISTS idx_connector_team ON connector_connections (team_id);

                CREATE TABLE IF NOT EXISTS connector_oauth_pending (
                    nonce TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    code_verifier TEXT,
                    redirect_uri TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS flow_trigger_registrations (
                    flow_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    connection_id TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    graph_json TEXT NOT NULL,
                    skills_json TEXT NOT NULL,
                    published_by TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_run_at INTEGER,
                    last_error TEXT,
                    PRIMARY KEY (flow_id, node_id)
                );
                CREATE INDEX IF NOT EXISTS idx_trigger_conn
                    ON flow_trigger_registrations (connection_id, active);

                CREATE TABLE IF NOT EXISTS connector_apps (
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    app_key TEXT NOT NULL UNIQUE,
                    client_id TEXT NOT NULL DEFAULT '',
                    client_secret_enc TEXT,
                    signing_secret_enc TEXT,
                    pubsub_topic TEXT,
                    push_token_enc TEXT,
                    updated_by TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (company_id, org_id, provider)
                );

                CREATE TABLE IF NOT EXISTS agent_tool_flows (
                    flow_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    side_effect TEXT NOT NULL,
                    graph_json TEXT NOT NULL,
                    skills_json TEXT NOT NULL,
                    published_by TEXT NOT NULL,
                    flow_name TEXT,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (company_id, flow_id)
                );

                CREATE TABLE IF NOT EXISTS agent_tool_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    updated_by TEXT,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS connector_events_seen (
                    event_key TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL
                );
                """
            )
            # Fase 17: app OAuth con la que se autorizo cada conexion (para refresh/revoke).
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(connector_connections)").fetchall()}
            if "oauth_client_id" not in columns:
                conn.execute("ALTER TABLE connector_connections ADD COLUMN oauth_client_id TEXT")
            if "oauth_source" not in columns:
                conn.execute("ALTER TABLE connector_connections ADD COLUMN oauth_source TEXT")
            # Fase 19: etiqueta de accion de los flujos-herramienta (accion de escritura que realizan).
            tool_columns = {row["name"] for row in conn.execute("PRAGMA table_info(agent_tool_flows)").fetchall()}
            if "action_tag" not in tool_columns:
                conn.execute("ALTER TABLE agent_tool_flows ADD COLUMN action_tag TEXT")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ connections
    @staticmethod
    def public_view(row: dict[str, Any]) -> dict[str, Any]:
        view = {key: row.get(key) for key in PUBLIC_FIELDS}
        view["scopes"] = [item for item in str(row.get("scopes") or "").split() if item]
        view["has_refresh_token"] = bool(row.get("refresh_token_enc"))
        return view

    def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM connector_connections WHERE connection_id = ?", (connection_id,)).fetchone()
        return dict(row) if row else None

    def list_connections(self, *, company_id: str, org_id: str, provider: str | None = None, include_revoked: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM connector_connections WHERE company_id = ? AND org_id = ?"
        params: list[Any] = [company_id, org_id]
        if provider:
            sql += " AND provider = ?"
            params.append(provider)
        if not include_revoked:
            sql += " AND status != 'revoked'"
        sql += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def find_by_team(self, team_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM connector_connections WHERE provider = 'slack' AND team_id = ? AND status = 'active'",
                (team_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def find_by_email(self, email: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM connector_connections WHERE provider = 'gmail' AND lower(account_email) = lower(?) AND status = 'active'",
                (email,),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_connection(self, *, match: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        """Reutiliza la conexion del mismo tenant+proveedor+cuenta (reconectar) o crea una nueva."""
        now = _now()
        with self._lock, self._connect() as conn:
            where = " AND ".join(f"{key} = ?" for key in match)
            existing = conn.execute(
                f"SELECT connection_id, refresh_token_enc FROM connector_connections WHERE {where}",
                tuple(match.values()),
            ).fetchone()
            if existing:
                data = dict(values)
                if not data.get("refresh_token_enc"):
                    data.pop("refresh_token_enc", None)  # Google solo lo reenvia a veces: conservar el anterior.
                data.update(updated_at=now, status="active", last_error=None)
                sets = ", ".join(f"{key} = ?" for key in data)
                conn.execute(
                    f"UPDATE connector_connections SET {sets} WHERE connection_id = ?",
                    (*data.values(), existing["connection_id"]),
                )
                connection_id = existing["connection_id"]
            else:
                connection_id = f"conn_{uuid.uuid4().hex[:20]}"
                data = {**match, **values, "connection_id": connection_id, "created_at": now, "updated_at": now, "status": "active"}
                columns = ", ".join(data)
                marks = ", ".join("?" for _ in data)
                conn.execute(f"INSERT INTO connector_connections ({columns}) VALUES ({marks})", tuple(data.values()))
        return self.get_connection(connection_id) or {}

    def update_connection(self, connection_id: str, **values: Any) -> None:
        if not values:
            return
        values["updated_at"] = _now()
        sets = ", ".join(f"{key} = ?" for key in values)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE connector_connections SET {sets} WHERE connection_id = ?", (*values.values(), connection_id))

    def touch(self, connection_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE connector_connections SET last_used_at = ? WHERE connection_id = ?", (_now(), connection_id))

    def find_by_team_for_tenant(self, team_id: str, company_id: str, org_id: str) -> list[dict[str, Any]]:
        return [row for row in self.find_by_team(team_id) if row["company_id"] == company_id and row["org_id"] == org_id]

    def count_live_connections(self, *, company_id: str, org_id: str, provider: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM connector_connections WHERE company_id = ? AND org_id = ? AND provider = ? AND status != 'revoked'",
                (company_id, org_id, provider),
            ).fetchone()
        return int(row["n"])

    # ------------------------------------------------------- apps por tenant
    def get_app(self, *, company_id: str, org_id: str, provider: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM connector_apps WHERE company_id = ? AND org_id = ? AND provider = ?",
                (company_id, org_id, provider),
            ).fetchone()
        return dict(row) if row else None

    def get_app_by_key(self, app_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM connector_apps WHERE app_key = ?", (app_key,)).fetchone()
        return dict(row) if row else None

    def save_app(self, *, company_id: str, org_id: str, provider: str, values: dict[str, Any], app_key: str | None = None) -> dict[str, Any]:
        now = _now()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT app_key FROM connector_apps WHERE company_id = ? AND org_id = ? AND provider = ?",
                (company_id, org_id, provider),
            ).fetchone()
            if existing:
                data = dict(values, updated_at=now)
                if app_key:
                    data["app_key"] = app_key
                sets = ", ".join(f"{key} = ?" for key in data)
                conn.execute(
                    f"UPDATE connector_apps SET {sets} WHERE company_id = ? AND org_id = ? AND provider = ?",
                    (*data.values(), company_id, org_id, provider),
                )
            else:
                data = {
                    "company_id": company_id, "org_id": org_id, "provider": provider,
                    "app_key": app_key or uuid.uuid4().hex, "created_at": now, "updated_at": now, **values,
                }
                columns = ", ".join(data)
                marks = ", ".join("?" for _ in data)
                conn.execute(f"INSERT INTO connector_apps ({columns}) VALUES ({marks})", tuple(data.values()))
        return self.get_app(company_id=company_id, org_id=org_id, provider=provider) or {}

    def delete_app(self, *, company_id: str, org_id: str, provider: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM connector_apps WHERE company_id = ? AND org_id = ? AND provider = ?", (company_id, org_id, provider)
            )
        return cursor.rowcount > 0

    # ------------------------------------------------ flujos como herramienta
    def replace_tool_flow(self, *, flow_id: str, company_id: str, org_id: str, row: dict[str, Any] | None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_tool_flows WHERE company_id = ? AND flow_id = ?", (company_id, flow_id))
            if row is None:
                return
            conn.execute(
                """
                INSERT INTO agent_tool_flows (flow_id, company_id, org_id, node_id, version, tool_name, description, fields_json,
                    side_effect, graph_json, skills_json, published_by, flow_name, updated_at, action_tag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    flow_id, company_id, org_id, row["node_id"], int(row["version"]), row["tool_name"], row["description"],
                    json.dumps(row["fields"], ensure_ascii=False), row["side_effect"], json.dumps(row["graph"], ensure_ascii=False),
                    json.dumps(row.get("skills") or {}, ensure_ascii=False), row["published_by"], row.get("flow_name"), _now(),
                    row.get("action_tag") or None,
                ),
            )

    @staticmethod
    def _tool_flow(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["fields"] = json.loads(data.pop("fields_json") or "[]")
        data["graph"] = json.loads(data.pop("graph_json") or "{}")
        data["skills"] = json.loads(data.pop("skills_json") or "{}")
        return data

    def list_tool_flows(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_tool_flows WHERE company_id = ? AND org_id = ? ORDER BY tool_name", (company_id, org_id)
            ).fetchall()
        return [self._tool_flow(row) for row in rows]

    def get_tool_flow(self, *, company_id: str, org_id: str, flow_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_tool_flows WHERE company_id = ? AND org_id = ? AND flow_id = ?", (company_id, org_id, flow_id)
            ).fetchone()
        return self._tool_flow(row) if row else None

    def get_agent_tools(self, agent_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_tool_settings WHERE agent_id = ?", (agent_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["config"] = json.loads(data.pop("config_json") or "{}")
        return data

    def save_agent_tools(self, *, agent_id: str, company_id: str, org_id: str, config: dict[str, Any], user_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_tool_settings (agent_id, company_id, org_id, config_json, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET config_json = excluded.config_json, updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (agent_id, company_id, org_id, json.dumps(config, ensure_ascii=False), user_id, _now()),
            )

    # ---------------------------------------------------------- oauth pending
    def put_pending(self, *, nonce: str, provider: str, org_id: str, company_id: str, user_id: str,
                    code_verifier: str | None, redirect_uri: str, ttl_seconds: int = 900) -> None:
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM connector_oauth_pending WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT OR REPLACE INTO connector_oauth_pending VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nonce, provider, org_id, company_id, user_id, code_verifier, redirect_uri, now, now + ttl_seconds),
            )

    def pop_pending(self, nonce: str) -> dict[str, Any] | None:
        """Un solo uso: se borra al leerlo (protege contra repeticion del callback)."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM connector_oauth_pending WHERE nonce = ?", (nonce,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM connector_oauth_pending WHERE nonce = ?", (nonce,))
        data = dict(row)
        if int(data["expires_at"]) < _now():
            return None
        return data

    # --------------------------------------------------------- registrations
    def replace_registrations(self, *, flow_id: str, company_id: str, org_id: str, rows: list[dict[str, Any]]) -> None:
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM flow_trigger_registrations WHERE flow_id = ? AND company_id = ?", (flow_id, company_id))
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO flow_trigger_registrations (
                        flow_id, node_id, company_id, org_id, version, provider, connection_id, config_json,
                        graph_json, skills_json, published_by, active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        flow_id,
                        row["node_id"],
                        company_id,
                        org_id,
                        int(row["version"]),
                        row["provider"],
                        row["connection_id"],
                        json.dumps(row.get("config") or {}, ensure_ascii=False),
                        json.dumps(row["graph"], ensure_ascii=False),
                        json.dumps(row.get("skills") or {}, ensure_ascii=False),
                        row["published_by"],
                        now,
                        now,
                    ),
                )

    @staticmethod
    def _registration(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["config"] = json.loads(data.pop("config_json") or "{}")
        data["graph"] = json.loads(data.pop("graph_json") or "{}")
        data["skills"] = json.loads(data.pop("skills_json") or "{}")
        data["active"] = bool(data["active"])
        return data

    def list_registrations(self, *, provider: str | None = None, connection_id: str | None = None,
                           company_id: str | None = None, flow_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM flow_trigger_registrations WHERE active = 1"
        params: list[Any] = []
        for column, value in (("provider", provider), ("connection_id", connection_id), ("company_id", company_id), ("flow_id", flow_id)):
            if value is not None:
                sql += f" AND {column} = ?"
                params.append(value)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._registration(row) for row in rows]

    def mark_registration_run(self, flow_id: str, node_id: str, error: str | None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE flow_trigger_registrations SET last_run_at = ?, last_error = ? WHERE flow_id = ? AND node_id = ?",
                (_now(), (error or None) and error[:500], flow_id, node_id),
            )

    # ---------------------------------------------------------------- dedupe
    def claim_event(self, key: str, ttl_seconds: int = 7 * 86400) -> bool:
        """True si el evento es nuevo (y queda reclamado); False si ya se proceso."""
        now = _now()
        with self._lock, self._connect() as conn:
            try:
                conn.execute("INSERT INTO connector_events_seen (event_key, created_at) VALUES (?, ?)", (key, now))
            except sqlite3.IntegrityError:
                return False
            if now % 50 == 0:
                conn.execute("DELETE FROM connector_events_seen WHERE created_at < ?", (now - ttl_seconds,))
        return True
