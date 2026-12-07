"""
Auditoria de conversaciones persistente en SQLite (misma base que agentes,
usuarios y organizaciones: SQLITE_DB_PATH, por defecto data/local_api.db).

Misma interfaz y mismo esquema logico que PostgresChatAuditStore
(chat_conversations / chat_messages / chat_events): conversaciones, turnos,
estado de handoff (needs_human / human_active / closed) y mensajes humanos
sobreviven a reinicios. Es el backend por defecto cuando la persistencia es
SQLite; antes el unico backend local era "memory" y todo se perdia al cerrar.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from clasificacion_langchain.analytics.chat_audit import (
    ChatAuditCostRow,
    ChatAuditRecord,
    ChatAuditSummaryRow,
    ConversationMessageRow,
    ConversationSummary,
)

_SHORT_CIRCUIT = ("repeat_cached", "repeat_generic", "conversation_closed")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _parse(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class SqliteChatAuditStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        # Un solo escritor por proceso: evita "database is locked" entre hilos de uvicorn.
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _ensure_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS chat_conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    visitor_id TEXT,
                    external_user_id TEXT,
                    authenticated_user_id TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    ended_at TEXT,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(company_id, agent_id, session_id, channel)
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    message_text TEXT NOT NULL,
                    intent_label TEXT,
                    route TEXT,
                    response_mode TEXT,
                    sources_count INTEGER NOT NULL DEFAULT 0,
                    used_llm INTEGER NOT NULL DEFAULT 0,
                    cached_response INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER REFERENCES chat_conversations(id) ON DELETE SET NULL,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chat_conversations_company_agent_updated
                    ON chat_conversations (company_id, agent_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_chat_messages_conversation
                    ON chat_messages (conversation_id, id);
                CREATE INDEX IF NOT EXISTS idx_chat_messages_company_agent_created
                    ON chat_messages (company_id, agent_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_chat_events_company_created
                    ON chat_events (company_id, created_at DESC);
                """
            )

    # ---- escritura ----

    def _upsert_conversation(self, conn: sqlite3.Connection, record: ChatAuditRecord, now: str) -> int:
        conn.execute(
            """
            INSERT INTO chat_conversations (
                company_id, agent_id, session_id, channel,
                visitor_id, external_user_id, authenticated_user_id,
                status, started_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
            ON CONFLICT (company_id, agent_id, session_id, channel) DO UPDATE SET
                visitor_id = COALESCE(excluded.visitor_id, chat_conversations.visitor_id),
                external_user_id = COALESCE(excluded.external_user_id, chat_conversations.external_user_id),
                authenticated_user_id = COALESCE(excluded.authenticated_user_id, chat_conversations.authenticated_user_id),
                updated_at = excluded.updated_at
            """,
            (
                record.company_id,
                record.agent_id,
                record.session_id,
                record.channel,
                record.visitor_id,
                record.external_user_id,
                record.authenticated_user_id,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT id FROM chat_conversations WHERE company_id = ? AND agent_id = ? AND session_id = ? AND channel = ?",
            (record.company_id, record.agent_id, record.session_id, record.channel),
        ).fetchone()
        return int(row["id"])

    def record(self, record: ChatAuditRecord) -> None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conversation_id = self._upsert_conversation(conn, record, now)
            conn.execute(
                """
                INSERT INTO chat_messages (
                    conversation_id, company_id, agent_id, session_id, role, message_text, created_at
                ) VALUES (?, ?, ?, ?, 'user', ?, ?)
                """,
                (conversation_id, record.company_id, record.agent_id, record.session_id, record.user_message, now),
            )
            conn.execute(
                """
                INSERT INTO chat_messages (
                    conversation_id, company_id, agent_id, session_id, role, message_text, intent_label,
                    route, response_mode, sources_count, used_llm, cached_response, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    record.company_id,
                    record.agent_id,
                    record.session_id,
                    record.assistant_message,
                    record.intent_label,
                    record.route,
                    record.response_mode,
                    record.sources_count,
                    1 if record.used_llm else 0,
                    1 if record.cached_response else 0,
                    record.latency_ms,
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE chat_conversations SET
                    message_count = message_count + 2,
                    updated_at = ?,
                    status = CASE
                        WHEN ? = 'conversation_closed' THEN 'closed'
                        WHEN ? = 'human_handoff' AND status = 'open' THEN 'needs_human'
                        ELSE status
                    END,
                    ended_at = CASE WHEN ? = 'conversation_closed' THEN ? ELSE ended_at END
                WHERE id = ?
                """,
                (now, record.response_mode, record.workflow_action_type, record.response_mode, now, conversation_id),
            )
            if record.response_mode in _SHORT_CIRCUIT:
                conn.execute(
                    """
                    INSERT INTO chat_events (
                        conversation_id, company_id, agent_id, session_id, event_type, payload_text, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        record.company_id,
                        record.agent_id,
                        record.session_id,
                        record.response_mode,
                        f"route={record.route or ''};intent={record.intent_label or ''}",
                        now,
                    ),
                )

    # ---- lectura ----

    def _since_iso(self, since_days: int) -> str:
        return (datetime.now(UTC) - timedelta(days=max(1, since_days))).isoformat(timespec="microseconds")

    def summary(self, company_id: str | None = None, since_days: int = 30) -> list[ChatAuditSummaryRow]:
        params: list[object] = [self._since_iso(since_days)]
        where_company = ""
        if company_id:
            where_company = " AND company_id = ?"
            params.append(company_id)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT company_id, agent_id,
                    SUM(CASE WHEN role = 'assistant' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN role = 'assistant' AND response_mode = 'repeat_cached' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN role = 'assistant' AND response_mode = 'repeat_generic' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN role = 'assistant' AND response_mode = 'conversation_closed' THEN 1 ELSE 0 END)
                FROM chat_messages
                WHERE created_at >= ?{where_company}
                GROUP BY company_id, agent_id
                ORDER BY company_id, agent_id
                """,
                tuple(params),
            ).fetchall()
        return [
            ChatAuditSummaryRow(
                company_id=str(row[0]),
                agent_id=str(row[1]),
                assistant_messages=int(row[2] or 0),
                cached_responses=int(row[3] or 0),
                generic_repeat_responses=int(row[4] or 0),
                closed_conversations=int(row[5] or 0),
            )
            for row in rows
        ]

    def cost_summary(
        self,
        avg_llm_cost_usd: float,
        company_id: str | None = None,
        since_days: int = 30,
    ) -> list[ChatAuditCostRow]:
        params: list[object] = [self._since_iso(since_days)]
        where_company = ""
        if company_id:
            where_company = " AND company_id = ?"
            params.append(company_id)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT company_id, agent_id,
                    SUM(CASE WHEN role = 'assistant' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN role = 'assistant' AND used_llm = 1
                        AND COALESCE(response_mode, '') NOT IN ('repeat_cached', 'repeat_generic', 'conversation_closed')
                        THEN 1 ELSE 0 END),
                    SUM(CASE WHEN role = 'assistant'
                        AND COALESCE(response_mode, '') IN ('repeat_cached', 'repeat_generic', 'conversation_closed')
                        THEN 1 ELSE 0 END)
                FROM chat_messages
                WHERE created_at >= ?{where_company}
                GROUP BY company_id, agent_id
                ORDER BY company_id, agent_id
                """,
                tuple(params),
            ).fetchall()
        effective_cost = max(0.0, avg_llm_cost_usd)
        return [
            ChatAuditCostRow(
                company_id=str(row[0]),
                agent_id=str(row[1]),
                assistant_messages=int(row[2] or 0),
                llm_messages=int(row[3] or 0),
                avoided_llm_calls=int(row[4] or 0),
                estimated_spent_usd=round(int(row[3] or 0) * effective_cost, 6),
                estimated_saved_usd=round(int(row[4] or 0) * effective_cost, 6),
            )
            for row in rows
        ]

    def list_conversations(
        self, *, company_id: str, agent_id: str, status: str | None = None, limit: int = 50
    ) -> list[ConversationSummary]:
        params: list[object] = [company_id, agent_id]
        where_status = ""
        if status:
            where_status = " AND c.status = ?"
            params.append(status)
        params.append(max(1, min(limit, 200)))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.session_id, c.channel, c.status, c.message_count, c.started_at, c.updated_at,
                       c.visitor_id, c.external_user_id, c.authenticated_user_id,
                       COALESCE((SELECT m.message_text FROM chat_messages m
                                 WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1), '')
                FROM chat_conversations c
                WHERE c.company_id = ? AND c.agent_id = ?{where_status}
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [
            ConversationSummary(
                session_id=str(row[0]),
                channel=str(row[1]),
                status=str(row[2]),
                message_count=int(row[3]),
                started_at=_parse(row[4]),
                updated_at=_parse(row[5]),
                visitor_id=row[6],
                external_user_id=row[7],
                authenticated_user_id=row[8],
                last_message_preview=str(row[9] or ""),
            )
            for row in rows
        ]

    def _find_conversation(
        self, conn: sqlite3.Connection, *, company_id: str, agent_id: str, session_id: str, channel: str | None
    ) -> tuple[int, str] | None:
        params: list[object] = [company_id, agent_id, session_id]
        where_channel = ""
        if channel:
            where_channel = " AND channel = ?"
            params.append(channel)
        row = conn.execute(
            f"""
            SELECT id, channel FROM chat_conversations
            WHERE company_id = ? AND agent_id = ? AND session_id = ?{where_channel}
            ORDER BY updated_at DESC LIMIT 1
            """,
            tuple(params),
        ).fetchone()
        return (int(row[0]), str(row[1])) if row else None

    def delete_session(self, *, company_id: str, agent_id: str, session_id: str) -> int:
        """Fase 21 (derecho al olvido): borra las conversaciones de una sesion con sus mensajes y eventos."""
        with self._lock, self._connect() as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT id FROM chat_conversations WHERE company_id = ? AND agent_id = ? AND session_id = ?", (company_id, agent_id, session_id)
            ).fetchall()]
            for conversation_id in ids:
                conn.execute("DELETE FROM chat_messages WHERE conversation_id = ?", (conversation_id,))
                conn.execute("DELETE FROM chat_events WHERE conversation_id = ?", (conversation_id,))
                conn.execute("DELETE FROM chat_conversations WHERE id = ?", (conversation_id,))
        return len(ids)

    def list_messages(
        self, *, company_id: str, agent_id: str, session_id: str, channel: str | None = None
    ) -> list[ConversationMessageRow]:
        with self._connect() as conn:
            found = self._find_conversation(
                conn, company_id=company_id, agent_id=agent_id, session_id=session_id, channel=channel
            )
            if found is None:
                return []
            rows = conn.execute(
                "SELECT role, message_text, created_at, intent_label FROM chat_messages WHERE conversation_id = ? ORDER BY id ASC",
                (found[0],),
            ).fetchall()
        return [
            ConversationMessageRow(
                role=str(row[0]), message_text=str(row[1]), created_at=_parse(row[2]), intent_label=row[3]
            )
            for row in rows
        ]

    def add_human_message(
        self, *, company_id: str, agent_id: str, session_id: str, message_text: str, channel: str | None = None
    ) -> str | None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            found = self._find_conversation(
                conn, company_id=company_id, agent_id=agent_id, session_id=session_id, channel=channel
            )
            if found is None:
                return None
            conversation_id, resolved_channel = found
            conn.execute(
                """
                INSERT INTO chat_messages (conversation_id, company_id, agent_id, session_id, role, message_text, created_at)
                VALUES (?, ?, ?, ?, 'human_agent', ?, ?)
                """,
                (conversation_id, company_id, agent_id, session_id, message_text, now),
            )
            conn.execute(
                "UPDATE chat_conversations SET message_count = message_count + 1, updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return resolved_channel

    def add_customer_message(
        self,
        *,
        company_id: str,
        agent_id: str,
        session_id: str,
        channel: str,
        message_text: str,
        visitor_id: str | None = None,
        external_user_id: str | None = None,
    ) -> None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_conversations (
                    company_id, agent_id, session_id, channel, visitor_id, external_user_id,
                    status, started_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'human_active', ?, ?)
                ON CONFLICT (company_id, agent_id, session_id, channel) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (company_id, agent_id, session_id, channel, visitor_id, external_user_id, now, now),
            )
            row = conn.execute(
                "SELECT id FROM chat_conversations WHERE company_id = ? AND agent_id = ? AND session_id = ? AND channel = ?",
                (company_id, agent_id, session_id, channel),
            ).fetchone()
            conversation_id = int(row[0])
            conn.execute(
                """
                INSERT INTO chat_messages (conversation_id, company_id, agent_id, session_id, role, message_text, created_at)
                VALUES (?, ?, ?, ?, 'user', ?, ?)
                """,
                (conversation_id, company_id, agent_id, session_id, message_text, now),
            )
            conn.execute(
                "UPDATE chat_conversations SET message_count = message_count + 1, updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )

    def set_conversation_status(
        self, *, company_id: str, agent_id: str, session_id: str, status: str, channel: str | None = None
    ) -> bool:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            found = self._find_conversation(
                conn, company_id=company_id, agent_id=agent_id, session_id=session_id, channel=channel
            )
            if found is None:
                return False
            conn.execute(
                "UPDATE chat_conversations SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, found[0]),
            )
        return True

    def get_conversation_status(
        self, *, company_id: str, agent_id: str, session_id: str, channel: str | None = None
    ) -> str | None:
        with self._connect() as conn:
            params: list[object] = [company_id, agent_id, session_id]
            where_channel = ""
            if channel:
                where_channel = " AND channel = ?"
                params.append(channel)
            row = conn.execute(
                f"""
                SELECT status FROM chat_conversations
                WHERE company_id = ? AND agent_id = ? AND session_id = ?{where_channel}
                ORDER BY updated_at DESC LIMIT 1
                """,
                tuple(params),
            ).fetchone()
        return str(row[0]) if row else None
