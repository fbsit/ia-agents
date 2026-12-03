"""Persistencia SQLite de la memoria por persona (fase 21). Tablas creadas al iniciar."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_agent_config (
    agent_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    config_json TEXT NOT NULL,
    identity_secret_enc TEXT,
    identity_secret_hint TEXT,
    identity_rotated_at INTEGER,
    updated_at INTEGER NOT NULL,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS memory_subjects (
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    subject_kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    display_name TEXT,
    email TEXT,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    PRIMARY KEY (company_id, agent_id, subject_kind, subject_id)
);
CREATE TABLE IF NOT EXISTS memory_sessions (
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    subject_kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL,
    channel TEXT,
    started_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    ended_at INTEGER,
    last_extraction_json TEXT,
    PRIMARY KEY (company_id, agent_id, session_id)
);
CREATE TABLE IF NOT EXISTS memory_items (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    subject_kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    session_id TEXT,
    type TEXT NOT NULL,
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    value_json TEXT,
    importance INTEGER NOT NULL DEFAULT 3,
    confidence REAL NOT NULL DEFAULT 0.7,
    status TEXT NOT NULL DEFAULT 'active',
    supersedes_id TEXT,
    source_conversation_id TEXT,
    source_message_id TEXT,
    source_quote TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    last_used_at INTEGER,
    reinforcement_count INTEGER NOT NULL DEFAULT 0,
    due_at INTEGER,
    expires_at INTEGER,
    embedding TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_subject ON memory_items (company_id, subject_kind, subject_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_due ON memory_items (company_id, status, due_at);
CREATE TABLE IF NOT EXISTS memory_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    subject_kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_history_subject ON memory_history (company_id, subject_kind, subject_id, created_at);
CREATE TABLE IF NOT EXISTS conversation_summaries (
    company_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    covered_until_message_id INTEGER NOT NULL DEFAULT 0,
    tokens_before INTEGER NOT NULL DEFAULT 0,
    tokens_after INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (company_id, agent_id, conversation_id)
);
CREATE TABLE IF NOT EXISTS memory_due_fired (
    flow_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    fired_at INTEGER NOT NULL,
    PRIMARY KEY (flow_id, node_id, memory_id)
);
"""

ITEM_FIELDS = (
    "id", "company_id", "org_id", "agent_id", "subject_id", "subject_kind", "scope", "session_id", "type", "topic", "content", "value_json",
    "importance", "confidence", "status", "supersedes_id", "source_conversation_id", "source_message_id", "source_quote", "created_at",
    "updated_at", "last_used_at", "reinforcement_count", "due_at", "expires_at", "embedding",
)


def _dumps(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


class MemoryStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ config
    def get_config_row(self, agent_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memory_agent_config WHERE agent_id = ?", (agent_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["config"] = json.loads(data.pop("config_json") or "{}")
        return data

    def save_config(self, *, agent_id: str, company_id: str, org_id: str, config: dict[str, Any], user_id: str | None) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_agent_config (agent_id, company_id, org_id, config_json, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at, updated_by = excluded.updated_by
                """,
                (agent_id, company_id, org_id, _dumps(config), now, user_id),
            )

    def save_identity_secret(self, *, agent_id: str, company_id: str, org_id: str, secret_enc: str, hint: str) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_agent_config (agent_id, company_id, org_id, config_json, identity_secret_enc, identity_secret_hint, identity_rotated_at, updated_at)
                VALUES (?, ?, ?, '{}', ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET identity_secret_enc = excluded.identity_secret_enc,
                    identity_secret_hint = excluded.identity_secret_hint, identity_rotated_at = excluded.identity_rotated_at
                """,
                (agent_id, company_id, org_id, secret_enc, hint, now, now),
            )

    # ---------------------------------------------------------- sujetos
    def touch_subject(self, *, company_id: str, org_id: str, agent_id: str, kind: str, subject_id: str, verified: bool,
                      display_name: str | None, email: str | None) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_subjects (company_id, org_id, agent_id, subject_kind, subject_id, verified, display_name, email, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, agent_id, subject_kind, subject_id) DO UPDATE SET last_seen = excluded.last_seen,
                    verified = MAX(memory_subjects.verified, excluded.verified),
                    display_name = COALESCE(excluded.display_name, memory_subjects.display_name),
                    email = COALESCE(excluded.email, memory_subjects.email)
                """,
                (company_id, org_id, agent_id, kind, subject_id, 1 if verified else 0, display_name, email, now, now),
            )

    def list_subjects(self, *, company_id: str, org_id: str, agent_ids: list[str] | None, query: str = "", limit: int = 100) -> list[dict[str, Any]]:
        sql = """
            SELECT s.subject_kind, s.subject_id, MAX(s.verified) AS verified, MAX(s.display_name) AS display_name, MAX(s.email) AS email,
                   MIN(s.first_seen) AS first_seen, MAX(s.last_seen) AS last_seen,
                   (SELECT COUNT(*) FROM memory_items m WHERE m.company_id = s.company_id AND m.org_id = s.org_id AND m.subject_kind = s.subject_kind
                        AND m.subject_id = s.subject_id AND m.status = 'active' {agent_filter_m}) AS memories
            FROM memory_subjects s WHERE s.company_id = ? AND s.org_id = ? {agent_filter}
        """
        params: list[Any] = []
        agent_filter = agent_filter_m = ""
        if agent_ids is not None:
            marks = ",".join("?" for _ in agent_ids) or "''"
            agent_filter = f" AND s.agent_id IN ({marks})"
            agent_filter_m = f" AND m.agent_id IN ({marks})"
        sql = sql.format(agent_filter=agent_filter, agent_filter_m=agent_filter_m)
        if agent_ids is not None:
            params.extend(agent_ids)
        params.extend([company_id, org_id])
        if agent_ids is not None:
            params.extend(agent_ids)
        if query:
            sql += " AND (s.subject_id LIKE ? OR IFNULL(s.display_name, '') LIKE ? OR IFNULL(s.email, '') LIKE ?)"
            like = f"%{query}%"
            params.extend([like, like, like])
        # company_id/org_id ya estan fijos por el WHERE; van en el GROUP BY porque Postgres (a diferencia
        # de SQLite) exige agrupar las columnas que usa la subconsulta correlacionada.
        sql += " GROUP BY s.company_id, s.org_id, s.subject_kind, s.subject_id ORDER BY last_seen DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def get_subject(self, *, company_id: str, org_id: str, kind: str, subject_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT subject_kind, subject_id, MAX(verified) AS verified, MAX(display_name) AS display_name, MAX(email) AS email,
                          MIN(first_seen) AS first_seen, MAX(last_seen) AS last_seen
                   FROM memory_subjects WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ?
                   GROUP BY subject_kind, subject_id""",
                (company_id, org_id, kind, subject_id),
            ).fetchone()
        return dict(row) if row else None

    def delete_subject(self, *, company_id: str, org_id: str, kind: str, subject_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM memory_subjects WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ?",
                         (company_id, org_id, kind, subject_id))

    # ---------------------------------------------------------- sesiones
    def bind_session(self, *, company_id: str, org_id: str, agent_id: str, session_id: str, kind: str, subject_id: str, verified: bool,
                     mode: str, channel: str) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_sessions (company_id, org_id, agent_id, session_id, subject_kind, subject_id, verified, mode, channel, started_at, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, agent_id, session_id) DO UPDATE SET subject_kind = excluded.subject_kind, subject_id = excluded.subject_id,
                    verified = excluded.verified, mode = excluded.mode, channel = excluded.channel, last_seen = excluded.last_seen, ended_at = NULL
                """,
                (company_id, org_id, agent_id, session_id, kind, subject_id, 1 if verified else 0, mode, channel, now, now),
            )

    def get_session(self, company_id: str, agent_id: str, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memory_sessions WHERE company_id = ? AND agent_id = ? AND session_id = ?",
                               (company_id, agent_id, session_id)).fetchone()
        return dict(row) if row else None

    def set_session_extraction(self, company_id: str, agent_id: str, session_id: str, payload: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE memory_sessions SET last_extraction_json = ? WHERE company_id = ? AND agent_id = ? AND session_id = ?",
                         (_dumps(payload), company_id, agent_id, session_id))

    def end_session(self, company_id: str, agent_id: str, session_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE memory_sessions SET ended_at = ? WHERE company_id = ? AND agent_id = ? AND session_id = ?",
                         (int(time.time()), company_id, agent_id, session_id))

    def subject_sessions(self, *, company_id: str, org_id: str, kind: str, subject_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT agent_id, session_id, channel, mode, started_at, last_seen, ended_at FROM memory_sessions "
                "WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ? ORDER BY last_seen DESC",
                (company_id, org_id, kind, subject_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_subject_sessions(self, *, company_id: str, org_id: str, kind: str, subject_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM memory_sessions WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ?",
                         (company_id, org_id, kind, subject_id))

    # ------------------------------------------------------------ items
    @staticmethod
    def _item(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["value"] = json.loads(data.pop("value_json") or "null") or {}
        raw = data.pop("embedding", None)
        data["embedding"] = json.loads(raw) if raw else None
        return data

    def insert_item(self, item: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        row = {field: None for field in ITEM_FIELDS}
        row.update({k: v for k, v in item.items() if k in ITEM_FIELDS})
        row["id"] = row["id"] or f"mem_{uuid.uuid4().hex[:20]}"
        row["value_json"] = _dumps(item.get("value") or {})
        row["embedding"] = _dumps(item.get("embedding")) if item.get("embedding") else None
        row["created_at"] = row["created_at"] or now
        row["updated_at"] = row["updated_at"] or now
        row["status"] = row["status"] or "active"
        row["reinforcement_count"] = row["reinforcement_count"] or 0
        with self._lock, self._connect() as conn:
            conn.execute(f"INSERT INTO memory_items ({', '.join(ITEM_FIELDS)}) VALUES ({', '.join('?' for _ in ITEM_FIELDS)})",
                         tuple(row[field] for field in ITEM_FIELDS))
        return self.get_item(row["id"]) or {}

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
        return self._item(row) if row else None

    def update_item(self, item_id: str, **changes: Any) -> dict[str, Any] | None:
        if "value" in changes:
            changes["value_json"] = _dumps(changes.pop("value") or {})
        if "embedding" in changes:
            changes["embedding"] = _dumps(changes["embedding"]) if changes["embedding"] else None
        changes.setdefault("updated_at", int(time.time()))
        columns = [key for key in changes if key in ITEM_FIELDS]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE memory_items SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?",
                         tuple(changes[c] for c in columns) + (item_id,))
        return self.get_item(item_id)

    def touch_used(self, ids: list[str]) -> None:
        if not ids:
            return
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE memory_items SET last_used_at = ? WHERE id IN ({','.join('?' for _ in ids)})", (int(time.time()), *ids))

    def list_items(self, *, company_id: str, org_id: str, kind: str, subject_id: str, agent_ids: list[str] | None = None,
                   statuses: tuple[str, ...] = ("active",), scope: str | None = None, session_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM memory_items WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ?"
        params: list[Any] = [company_id, org_id, kind, subject_id]
        if statuses:
            sql += f" AND status IN ({','.join('?' for _ in statuses)})"
            params.extend(statuses)
        if agent_ids is not None:
            sql += f" AND agent_id IN ({','.join('?' for _ in agent_ids) or chr(39) * 2})"
            params.extend(agent_ids)
        if scope == "session":
            sql += " AND scope = 'session' AND session_id = ?"
            params.append(session_id or "")
        elif scope == "persistent":
            sql += " AND scope = 'persistent'"
        sql += " ORDER BY updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._item(row) for row in rows]

    def due_items(self, *, company_id: str, org_id: str, agent_id: str | None, types: list[str], until: int, since: int) -> list[dict[str, Any]]:
        sql = ("SELECT * FROM memory_items WHERE company_id = ? AND org_id = ? AND status = 'active' AND due_at IS NOT NULL "
               "AND due_at <= ? AND due_at >= ?")
        params: list[Any] = [company_id, org_id, until, since]
        if agent_id:
            sql += " AND agent_id = ?"
            params.append(agent_id)
        if types:
            sql += f" AND type IN ({','.join('?' for _ in types)})"
            params.extend(types)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY due_at", tuple(params)).fetchall()
        return [self._item(row) for row in rows]

    def expire_items(self, now: int) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.execute("UPDATE memory_items SET status = 'expired', updated_at = ? WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?",
                                  (now, now))
            return cursor.rowcount

    def delete_items(self, ids: list[str]) -> None:
        if not ids:
            return
        with self._lock, self._connect() as conn:
            conn.execute(f"DELETE FROM memory_items WHERE id IN ({','.join('?' for _ in ids)})", tuple(ids))

    def delete_session_items(self, company_id: str, agent_id: str, session_id: str) -> list[str]:
        with self._lock, self._connect() as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT id FROM memory_items WHERE company_id = ? AND agent_id = ? AND scope = 'session' AND session_id = ?",
                (company_id, agent_id, session_id)).fetchall()]
            conn.execute("DELETE FROM memory_items WHERE company_id = ? AND agent_id = ? AND scope = 'session' AND session_id = ?",
                         (company_id, agent_id, session_id))
        return ids

    def delete_subject_items(self, *, company_id: str, org_id: str, kind: str, subject_id: str) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.execute("DELETE FROM memory_items WHERE company_id = ? AND org_id = ? AND subject_kind = ? AND subject_id = ?",
                                  (company_id, org_id, kind, subject_id))
            conn.execute("DELETE FROM memory_history WHERE company_id = ? AND subject_kind = ? AND subject_id = ?", (company_id, kind, subject_id))
            return cursor.rowcount

    # ---------------------------------------------------------- historia
    def add_history(self, *, item: dict[str, Any], action: str, actor: str, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        def slim(value: dict[str, Any] | None) -> dict[str, Any] | None:
            if value is None:
                return None
            return {k: value.get(k) for k in ("content", "topic", "type", "importance", "confidence", "status", "value", "reinforcement_count", "due_at")}

        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO memory_history (memory_id, company_id, agent_id, subject_kind, subject_id, action, actor, before_json, after_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item["id"], item["company_id"], item["agent_id"], item["subject_kind"], item["subject_id"], action, actor,
                 _dumps(slim(before)), _dumps(slim(after)), int(time.time())),
            )

    def history(self, *, company_id: str, kind: str, subject_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_history WHERE company_id = ? AND subject_kind = ? AND subject_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (company_id, kind, subject_id, limit),
            ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["before"] = json.loads(data.pop("before_json") or "null")
            data["after"] = json.loads(data.pop("after_json") or "null")
            result.append(data)
        return result

    # ---------------------------------------------------------- resumenes
    def get_summary(self, company_id: str, agent_id: str, conversation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM conversation_summaries WHERE company_id = ? AND agent_id = ? AND conversation_id = ?",
                               (company_id, agent_id, conversation_id)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["summary"] = json.loads(data.pop("summary_json") or "{}")
        return data

    def save_summary(self, *, company_id: str, agent_id: str, conversation_id: str, summary: dict[str, Any], covered_until: int,
                     tokens_before: int, tokens_after: int) -> int:
        current = self.get_summary(company_id, agent_id, conversation_id)
        version = (current["version"] + 1) if current else 1
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversation_summaries (company_id, agent_id, conversation_id, version, summary_json, covered_until_message_id, tokens_before, tokens_after, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, agent_id, conversation_id) DO UPDATE SET version = excluded.version, summary_json = excluded.summary_json,
                    covered_until_message_id = excluded.covered_until_message_id, tokens_before = excluded.tokens_before,
                    tokens_after = excluded.tokens_after, updated_at = excluded.updated_at
                """,
                (company_id, agent_id, conversation_id, version, _dumps(summary), covered_until, tokens_before, tokens_after, int(time.time())),
            )
        return version

    def delete_summary(self, company_id: str, agent_id: str, conversation_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM conversation_summaries WHERE company_id = ? AND agent_id = ? AND conversation_id = ?",
                         (company_id, agent_id, conversation_id))

    # ------------------------------------------------------------ disparos
    def claim_due(self, flow_id: str, node_id: str, memory_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute("INSERT OR IGNORE INTO memory_due_fired (flow_id, node_id, memory_id, fired_at) VALUES (?, ?, ?, ?)",
                                  (flow_id, node_id, memory_id, int(time.time())))
            return cursor.rowcount == 1
