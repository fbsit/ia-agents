"""
Flujo de compra en BD. El flujo vive en el catalogo de flujos (Spring); al publicarse, la sincronizacion de
disparadores entrega aqui el grafo publicado (version incluida). Lectura con cache por (tenant, flujo) que se
invalida en cada publicacion o despublicacion.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from clasificacion_langchain.commerce.domain.workflow import WorkflowDefinition, graph_provider, workflow_from_graph

from .sqlite_base import SqliteBase


class SqliteWorkflowDefinitionRepository(SqliteBase):
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS commerce_workflows (
        flow_id TEXT NOT NULL,
        company_id TEXT NOT NULL,
        org_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        flow_name TEXT,
        graph_json TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (flow_id, company_id)
    );
    """

    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        # Fase 23: proveedor para el que se armo el flujo ("" = generico). La tabla ya existe en instalaciones previas.
        with self._connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(commerce_workflows)").fetchall()}
            if "provider_key" not in columns:
                conn.execute("ALTER TABLE commerce_workflows ADD COLUMN provider_key TEXT NOT NULL DEFAULT ''")
        self._cache: dict[tuple[str, str], WorkflowDefinition | None] = {}
        self._cache_lock = threading.Lock()
        self.loads = 0  # lecturas reales a la BD (para verificar la cache)

    def save_published(self, *, flow_id: str, company_id: str, org_id: str, version: int, graph: dict[str, Any], flow_name: str | None) -> None:
        # Fase 25: un flujo migrado a un proveedor conserva su proveedor aunque el grafo republicado no lo traiga.
        with self._connect() as conn:
            row = conn.execute("SELECT provider_key FROM commerce_workflows WHERE flow_id = ? AND company_id = ?", (flow_id, company_id)).fetchone()
        previous_provider = str(row["provider_key"] or "") if row else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO commerce_workflows (flow_id, company_id, org_id, version, flow_name, graph_json, updated_at, provider_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(flow_id, company_id) DO UPDATE SET org_id = excluded.org_id, version = excluded.version, flow_name = excluded.flow_name,
                    graph_json = excluded.graph_json, updated_at = excluded.updated_at, provider_key = excluded.provider_key
                """,
                (flow_id, company_id, org_id, int(version), flow_name, json.dumps(graph, ensure_ascii=False), int(time.time()),
                 graph_provider(graph) or previous_provider),
            )
        self.invalidate(company_id)

    def set_provider(self, *, flow_id: str, company_id: str, provider_key: str, flow_name: str | None) -> None:
        """Fase 25: asigna un flujo generico heredado a un proveedor (nombre + proveedor + disparador del grafo)."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT graph_json FROM commerce_workflows WHERE flow_id = ? AND company_id = ?", (flow_id, company_id)).fetchone()
            if row is None:
                return
            graph = json.loads(row["graph_json"] or "{}")
            for node in graph.get("nodes") or []:
                if isinstance(node, dict) and node.get("type") == "trigger.chat":
                    node["config"] = {**(node.get("config") or {}), "commerce_provider": provider_key}
            conn.execute("UPDATE commerce_workflows SET provider_key = ?, flow_name = COALESCE(?, flow_name), graph_json = ? "
                         "WHERE flow_id = ? AND company_id = ?", (provider_key, flow_name, json.dumps(graph, ensure_ascii=False), flow_id, company_id))
        self.invalidate(company_id)

    def remove(self, *, flow_id: str, company_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM commerce_workflows WHERE flow_id = ? AND company_id = ?", (flow_id, company_id))
        self.invalidate(company_id)

    def invalidate(self, company_id: str) -> None:
        with self._cache_lock:
            for key in [key for key in self._cache if key[0] == company_id]:
                self._cache.pop(key, None)

    def list(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT flow_id, version, flow_name, updated_at, provider_key FROM commerce_workflows WHERE company_id = ? AND org_id = ? "
                                "ORDER BY updated_at DESC", (company_id, org_id)).fetchall()
        return [dict(row) for row in rows]

    def get(self, *, company_id: str, org_id: str, flow_id: str | None, provider_key: str | None = None) -> WorkflowDefinition | None:
        """
        Flujo efectivo: un flow_id explicito (vinculado al agente) gana; si no, el flujo propio del proveedor de la
        tienda (fase 23, auto-vinculo); si no, el ultimo flujo generico publicado.
        """
        key = (company_id, flow_id or f"*:{provider_key or ''}")
        with self._cache_lock:
            if key in self._cache:
                return self._cache[key]
        with self._connect() as conn:
            self.loads += 1
            row = None
            if flow_id:
                row = conn.execute("SELECT * FROM commerce_workflows WHERE flow_id = ? AND company_id = ? AND org_id = ?",
                                   (flow_id, company_id, org_id)).fetchone()
            else:
                if provider_key:
                    row = conn.execute("SELECT * FROM commerce_workflows WHERE company_id = ? AND org_id = ? AND provider_key = ? "
                                       "ORDER BY updated_at DESC LIMIT 1", (company_id, org_id, provider_key)).fetchone()
                if row is None:
                    row = conn.execute("SELECT * FROM commerce_workflows WHERE company_id = ? AND org_id = ? AND provider_key = '' "
                                       "ORDER BY updated_at DESC LIMIT 1", (company_id, org_id)).fetchone()
        definition = workflow_from_graph(json.loads(row["graph_json"]), row["flow_id"], int(row["version"])) if row else None
        with self._cache_lock:
            self._cache[key] = definition
        return definition
