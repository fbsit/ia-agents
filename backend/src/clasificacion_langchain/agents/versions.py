"""
Historial de versiones de la configuracion de un agente.

Una version es una foto de toda la configuracion editable del agente: datos del agente (objetivo, tono, modelo...),
memoria, herramientas, voz y tope de gasto. Cada parte es una "seccion" que sabe leer y aplicar su configuracion;
el runtime registra las que existen en el motor. Los documentos no se versionan (tienen su propio indice).

- `track(agent, source, user_id, fn)`: asegura una version base antes del primer cambio, ejecuta el guardado y
  registra una version nueva si la foto cambio. Lo usan las rutas que guardan configuracion.
- `restore(agent, number, user_id)`: aplica la foto de esa version seccion por seccion. Si una seccion falla (p. ej.
  un flujo que ya no esta publicado), las demas se aplican igual y el error se informa. Restaurar crea otra version.

Tabla `agent_config_versions` via dbapi (SQLite o Postgres).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

SECTION_LABELS = {
    "agent": "Agente",
    "memory": "Memoria",
    "tools": "Herramientas",
    "voice": "Voz",
    "budget": "Tope de gasto",
}
SOURCE_LABELS = {**SECTION_LABELS, "baseline": "Versión inicial", "restore": "Restauración"}
# Campos que cambian solos al guardar y no son configuracion.
_VOLATILE_KEYS = {"updated_at", "updated_by", "unbound_writes"}


@dataclass(slots=True)
class VersionSection:
    key: str
    read: Callable[[Any], dict[str, Any]]
    apply: Callable[[Any, dict[str, Any], str | None], Any]


class AgentVersionStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_config_versions (
                    version_id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    note TEXT,
                    created_by TEXT,
                    created_at REAL NOT NULL,
                    snapshot_json TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_config_versions_agent ON agent_config_versions (agent_id, number)")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "version_id": row["version_id"],
            "number": int(row["number"]),
            "source": row["source"],
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": float(row["created_at"]),
            "snapshot": json.loads(row["snapshot_json"] or "{}"),
        }

    def latest(self, agent: Any) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_config_versions WHERE agent_id = ? AND company_id = ? ORDER BY number DESC LIMIT 1",
                (agent.agent_id, agent.company_id),
            ).fetchone()
        return self._row(row) if row is not None else None

    def get(self, agent: Any, number: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_config_versions WHERE agent_id = ? AND company_id = ? AND number = ?",
                (agent.agent_id, agent.company_id, int(number)),
            ).fetchone()
        return self._row(row) if row is not None else None

    def list(self, agent: Any, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_config_versions WHERE agent_id = ? AND company_id = ? ORDER BY number DESC LIMIT ?",
                (agent.agent_id, agent.company_id, int(limit)),
            ).fetchall()
        return [self._row(row) for row in rows]

    def insert(self, agent: Any, snapshot: dict[str, Any], source: str, note: str | None, user_id: str | None) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(number) AS n FROM agent_config_versions WHERE agent_id = ? AND company_id = ?",
                (agent.agent_id, agent.company_id),
            ).fetchone()
            number = int(row["n"] or 0) + 1
            version_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO agent_config_versions (version_id, agent_id, company_id, number, source, note, created_by, created_at, snapshot_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, agent.agent_id, agent.company_id, number, source, note, user_id, time.time(),
                 json.dumps(snapshot, ensure_ascii=False, sort_keys=True)),
            )
        return self.get(agent, number) or {}

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_config_versions WHERE agent_id = ?", (agent_id,))


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k not in _VOLATILE_KEYS}
    return value


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Cambios campo por campo (un nivel dentro de cada seccion)."""
    changes: list[dict[str, Any]] = []
    for section in sorted(set(before) | set(after), key=lambda k: list(SECTION_LABELS).index(k) if k in SECTION_LABELS else 99):
        old = before.get(section) or {}
        new = after.get(section) or {}
        for field in sorted(set(old) | set(new)):
            if old.get(field) != new.get(field):
                changes.append({
                    "section": section,
                    "section_label": SECTION_LABELS.get(section, section),
                    "field": field,
                    "before": old.get(field),
                    "after": new.get(field),
                })
    return changes


class AgentVersionService:
    def __init__(self, store: AgentVersionStore) -> None:
        self.store = store
        self.sections: dict[str, VersionSection] = {}

    def register(self, key: str, read: Callable[[Any], dict[str, Any]], apply: Callable[[Any, dict[str, Any], str | None], Any]) -> None:
        self.sections[key] = VersionSection(key, read, apply)

    # ----------------------------------------------------------------- foto
    def snapshot(self, agent: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, section in self.sections.items():
            try:
                result[key] = _clean(section.read(agent))
            except Exception as exc:  # noqa: BLE001 - una seccion caida no impide versionar el resto
                logger.warning("agent_version_read_failed agent_id=%s section=%s detail=%s", agent.agent_id, key, exc)
        return json.loads(json.dumps(result, ensure_ascii=False, sort_keys=True, default=str))

    def ensure_baseline(self, agent: Any, user_id: str | None = None) -> None:
        if self.store.latest(agent) is None:
            self.store.insert(agent, self.snapshot(agent), "baseline", None, user_id)

    def record(self, agent: Any, source: str, user_id: str | None, note: str | None = None) -> dict[str, Any] | None:
        """Registra una version si la configuracion cambio respecto de la ultima."""
        current = self.snapshot(agent)
        latest = self.store.latest(agent)
        if latest is not None and latest["snapshot"] == current:
            return None
        version = self.store.insert(agent, current, source, note, user_id)
        logger.info("agent_version_recorded agent_id=%s number=%s source=%s", agent.agent_id, version.get("number"), source)
        return version

    def track(self, agent: Any, source: str, user_id: str | None, fn: Callable[[], Any]) -> Any:
        """Ejecuta un guardado de configuracion dejando versiones antes y despues. Nunca rompe el guardado."""
        try:
            self.ensure_baseline(agent, user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent_version_baseline_failed agent_id=%s detail=%s", agent.agent_id, exc)
        result = fn()
        try:
            self.record(agent, source, user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent_version_record_failed agent_id=%s detail=%s", agent.agent_id, exc)
        return result

    # ------------------------------------------------------------ consultas
    def list_view(self, agent: Any) -> dict[str, Any]:
        self.ensure_baseline(agent)
        rows = self.store.list(agent)
        current = self.snapshot(agent)
        items = []
        for index, row in enumerate(rows):
            previous = rows[index + 1]["snapshot"] if index + 1 < len(rows) else None
            changes = diff_snapshots(previous, row["snapshot"]) if previous is not None else []
            items.append({
                "number": row["number"],
                "source": row["source"],
                "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
                "note": row["note"],
                "created_by": row["created_by"],
                "created_at": row["created_at"],
                "changed_sections": sorted({c["section_label"] for c in changes}),
                "change_count": len(changes),
            })
        return {
            "agent_id": agent.agent_id,
            "current_number": rows[0]["number"] if rows else None,
            "current_matches_latest": bool(rows) and rows[0]["snapshot"] == current,
            "versions": items,
        }

    def detail(self, agent: Any, number: int) -> dict[str, Any]:
        row = self.store.get(agent, number)
        if row is None:
            raise LookupError(f"No existe la versión {number}")
        previous = self.store.get(agent, number - 1) if number > 1 else None
        return {
            "number": row["number"],
            "source": row["source"],
            "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "snapshot": row["snapshot"],
            "changes": diff_snapshots(previous["snapshot"], row["snapshot"]) if previous is not None else [],
            # Lo que cambiaria si se restaura esta version sobre la configuracion actual.
            "restore_changes": diff_snapshots(self.snapshot(agent), row["snapshot"]),
        }

    def compare(self, agent: Any, from_number: int, to_number: int) -> dict[str, Any]:
        older, newer = self.store.get(agent, from_number), self.store.get(agent, to_number)
        if older is None or newer is None:
            raise LookupError("Versión inexistente")
        return {"from": from_number, "to": to_number, "changes": diff_snapshots(older["snapshot"], newer["snapshot"])}

    # ------------------------------------------------------------ restaurar
    def restore(self, agent: Any, number: int, user_id: str | None) -> dict[str, Any]:
        row = self.store.get(agent, number)
        if row is None:
            raise LookupError(f"No existe la versión {number}")
        self.ensure_baseline(agent, user_id)
        applied: list[str] = []
        failed: list[dict[str, str]] = []
        for key, section in self.sections.items():
            if key not in row["snapshot"]:
                continue
            try:
                section.apply(agent, row["snapshot"][key], user_id)
                applied.append(key)
            except Exception as exc:  # noqa: BLE001 - se informa por seccion
                logger.warning("agent_version_restore_failed agent_id=%s section=%s detail=%s", agent.agent_id, key, exc)
                failed.append({"section": key, "section_label": SECTION_LABELS.get(key, key), "error": str(exc)})
        version = self.record(agent, "restore", user_id, note=f"Restaurada desde v{number}")
        return {
            "restored_from": number,
            "new_number": version.get("number") if version else None,
            "applied": [SECTION_LABELS.get(key, key) for key in applied],
            "failed": failed,
        }
