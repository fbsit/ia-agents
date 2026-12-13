"""Persistencia de la biblioteca de conocimiento: ajustes, tokens por developer, entradas y aportes (dbapi)."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence import dbapi

ENTRY_STATUSES = ("publicada", "por_revisar", "descartada")
TOKEN_PREFIX = "bib_"


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").strip().encode("utf-8")).hexdigest()


class LibraryStore:
    def __init__(self, db_path: str | Path, clock: Any = time.time) -> None:
        self.db_path = str(db_path)
        self.clock = clock
        self._lock = threading.Lock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS library_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    review_threshold REAL NOT NULL DEFAULT 0.7,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS library_tokens (
                    token_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    hint TEXT NOT NULL,
                    created_by TEXT,
                    created_at REAL NOT NULL,
                    last_used_at REAL,
                    revoked_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_library_tokens_agent ON library_tokens (company_id, agent_id);
                CREATE TABLE IF NOT EXISTS library_entries (
                    entry_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    system TEXT,
                    tags_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    review_reasons_json TEXT NOT NULL,
                    authors_json TEXT NOT NULL,
                    document_id TEXT,
                    merge_into TEXT,
                    version INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_library_entries_agent ON library_entries (company_id, agent_id, status);
                CREATE TABLE IF NOT EXISTS library_contributions (
                    contribution_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    entry_id TEXT,
                    author TEXT NOT NULL,
                    source TEXT NOT NULL,
                    project TEXT,
                    raw_text TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_library_contrib_agent ON library_contributions (company_id, agent_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_library_contrib_entry ON library_contributions (entry_id, created_at);
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(library_settings)").fetchall()}
            if "agent_tools" not in columns:
                # El propio agente consulta y alimenta su biblioteca como herramientas (opt-in por agente).
                conn.execute("ALTER TABLE library_settings ADD COLUMN agent_tools INTEGER NOT NULL DEFAULT 0")
            if "mcp_library_only" not in columns:
                # Las preguntas por MCP responden solo con la biblioteca (no con los demas documentos del agente).
                conn.execute("ALTER TABLE library_settings ADD COLUMN mcp_library_only INTEGER NOT NULL DEFAULT 0")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ ajustes
    def settings(self, company_id: str, agent_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT enabled, review_threshold, agent_tools, mcp_library_only, updated_at FROM library_settings "
                "WHERE agent_id = ? AND company_id = ?",
                (agent_id, company_id),
            ).fetchone()
        if row is None:
            return {"enabled": False, "review_threshold": 0.7, "agent_tools": False, "mcp_library_only": False, "updated_at": None}
        return {"enabled": bool(row["enabled"]), "review_threshold": float(row["review_threshold"]),
                "agent_tools": bool(row["agent_tools"]), "mcp_library_only": bool(row["mcp_library_only"]),
                "updated_at": row["updated_at"]}

    def save_settings(self, company_id: str, agent_id: str, *, enabled: bool, review_threshold: float,
                      agent_tools: bool | None = None, mcp_library_only: bool | None = None) -> dict[str, Any]:
        current = self.settings(company_id, agent_id)
        if agent_tools is None:
            agent_tools = current["agent_tools"]
        if mcp_library_only is None:
            mcp_library_only = current["mcp_library_only"]
        now = self.clock()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM library_settings WHERE agent_id = ?", (agent_id,))
            conn.execute(
                "INSERT INTO library_settings (agent_id, company_id, enabled, review_threshold, agent_tools, mcp_library_only, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (agent_id, company_id, 1 if enabled else 0, float(review_threshold), 1 if agent_tools else 0,
                 1 if mcp_library_only else 0, now),
            )
        return self.settings(company_id, agent_id)

    # ------------------------------------------------------------ tokens
    def create_token(self, company_id: str, agent_id: str, label: str, created_by: str | None) -> tuple[dict[str, Any], str]:
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        token_id = uuid.uuid4().hex
        now = self.clock()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO library_tokens (token_id, company_id, agent_id, label, token_hash, hint, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (token_id, company_id, agent_id, label, token_hash(token), token[-4:], created_by, now),
            )
        return self.token(company_id, agent_id, token_id) or {}, token

    def token(self, company_id: str, agent_id: str, token_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM library_tokens WHERE token_id = ? AND company_id = ? AND agent_id = ?",
                (token_id, company_id, agent_id),
            ).fetchone()
        return self._token_view(row) if row else None

    def tokens(self, company_id: str, agent_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM library_tokens WHERE company_id = ? AND agent_id = ? ORDER BY created_at DESC",
                (company_id, agent_id),
            ).fetchall()
        return [self._token_view(row) for row in rows]

    def revoke_token(self, company_id: str, agent_id: str, token_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE library_tokens SET revoked_at = ? WHERE token_id = ? AND company_id = ? AND agent_id = ? AND revoked_at IS NULL",
                (self.clock(), token_id, company_id, agent_id),
            )
        return self.token(company_id, agent_id, token_id)

    def resolve_token(self, token: str) -> dict[str, Any] | None:
        """Token vigente -> {token_id, company_id, agent_id, label}. Marca el ultimo uso."""
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM library_tokens WHERE token_hash = ? AND revoked_at IS NULL", (token_hash(token),)
            ).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE library_tokens SET last_used_at = ? WHERE token_id = ?", (self.clock(), row["token_id"]))
        return self._token_view(row)

    @staticmethod
    def _token_view(row: Any) -> dict[str, Any]:
        return {
            "token_id": row["token_id"],
            "company_id": row["company_id"],
            "agent_id": row["agent_id"],
            "label": row["label"],
            "hint": f"…{row['hint']}",
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
            "revoked": row["revoked_at"] is not None,
        }

    # ------------------------------------------------------------ entradas
    def save_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        data = dict(entry)
        data.setdefault("entry_id", uuid.uuid4().hex)
        data.setdefault("created_at", now)
        data["updated_at"] = now
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM library_entries WHERE entry_id = ?", (data["entry_id"],))
            conn.execute(
                "INSERT INTO library_entries (entry_id, company_id, agent_id, title, kind, system, tags_json, summary, body, status, "
                "confidence, review_reasons_json, authors_json, document_id, merge_into, version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    data["entry_id"], data["company_id"], data["agent_id"], data["title"], data["kind"], data.get("system"),
                    json.dumps(data.get("tags") or [], ensure_ascii=False), data["summary"], data["body"], data["status"],
                    float(data.get("confidence") or 0.0), json.dumps(data.get("review_reasons") or [], ensure_ascii=False),
                    json.dumps(data.get("authors") or [], ensure_ascii=False), data.get("document_id"), data.get("merge_into"), int(data.get("version") or 1),
                    data["created_at"], data["updated_at"],
                ),
            )
        return self.entry(data["company_id"], data["agent_id"], data["entry_id"]) or data

    def entry(self, company_id: str, agent_id: str, entry_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM library_entries WHERE entry_id = ? AND company_id = ? AND agent_id = ?",
                (entry_id, company_id, agent_id),
            ).fetchone()
        return self._entry_view(row) if row else None

    def entries(self, company_id: str, agent_id: str, *, statuses: tuple[str, ...] = ("publicada",)) -> list[dict[str, Any]]:
        marks = ",".join("?" for _ in statuses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM library_entries WHERE company_id = ? AND agent_id = ? AND status IN ({marks}) ORDER BY updated_at DESC",
                (company_id, agent_id, *statuses),
            ).fetchall()
        return [self._entry_view(row) for row in rows]

    def counts(self, company_id: str, agent_id: str) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM library_entries WHERE company_id = ? AND agent_id = ? GROUP BY status",
                (company_id, agent_id),
            ).fetchall()
        result = {status: 0 for status in ENTRY_STATUSES}
        for row in rows:
            result[row["status"]] = int(row["total"])
        return result

    def delete_entry(self, company_id: str, agent_id: str, entry_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM library_entries WHERE entry_id = ? AND company_id = ? AND agent_id = ?",
                         (entry_id, company_id, agent_id))

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            for table in ("library_settings", "library_tokens", "library_entries", "library_contributions"):
                conn.execute(f"DELETE FROM {table} WHERE agent_id = ?", (agent_id,))

    @staticmethod
    def _entry_view(row: Any) -> dict[str, Any]:
        return {
            "entry_id": row["entry_id"],
            "company_id": row["company_id"],
            "agent_id": row["agent_id"],
            "title": row["title"],
            "kind": row["kind"],
            "system": row["system"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "summary": row["summary"],
            "body": row["body"],
            "status": row["status"],
            "confidence": float(row["confidence"]),
            "review_reasons": json.loads(row["review_reasons_json"] or "[]"),
            "authors": json.loads(row["authors_json"] or "[]"),
            "document_id": row["document_id"],
            "merge_into": row["merge_into"],
            "version": int(row["version"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------ aportes
    def add_contribution(self, *, company_id: str, agent_id: str, entry_id: str | None, author: str, source: str,
                         project: str | None, raw_text: str, action: str, detail: dict[str, Any]) -> dict[str, Any]:
        contribution_id = uuid.uuid4().hex
        now = self.clock()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO library_contributions (contribution_id, company_id, agent_id, entry_id, author, source, project, raw_text, "
                "action, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (contribution_id, company_id, agent_id, entry_id, author, source, project, raw_text, action,
                 json.dumps(detail, ensure_ascii=False), now),
            )
        return {"contribution_id": contribution_id, "entry_id": entry_id, "author": author, "source": source, "project": project,
                "action": action, "detail": detail, "created_at": now}

    def contributions(self, company_id: str, agent_id: str, *, entry_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        sql = "SELECT * FROM library_contributions WHERE company_id = ? AND agent_id = ?"
        params: list[Any] = [company_id, agent_id]
        if entry_id:
            sql += " AND entry_id = ?"
            params.append(entry_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "contribution_id": row["contribution_id"],
                "entry_id": row["entry_id"],
                "author": row["author"],
                "source": row["source"],
                "project": row["project"],
                "excerpt": (row["raw_text"] or "")[:280],
                "action": row["action"],
                "detail": json.loads(row["detail_json"] or "{}"),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
