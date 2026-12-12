"""
Telemetria real por turno de chat (todos los canales: widget, playground, API,
WhatsApp y el nodo "agente" de los flujos).

Cada turno que pasa por AgentService.chat deja una fila en chat_turn_telemetry
(SQLite, misma base que el resto: SQLITE_DB_PATH) con:
- latencia de punta a punta medida en el servidor, y retrieval/generacion
  cuando se pueden medir (llm_usage.py);
- ruta / response_mode, fuentes citadas, top_k y si hubo error;
- proveedor + modelo REALMENTE usados (None si fue extractivo sin LLM) y los
  tokens que informo el proveedor en `usage` (None si no los informo: nunca se
  estiman).

Costo: solo si hay tabla de precios en el entorno, por modelo y por 1M tokens:
    LLM_PRICE_<MODELO>_IN / LLM_PRICE_<MODELO>_OUT   (USD por 1M tokens)
<MODELO> es el nombre en mayusculas con todo lo que no sea letra/numero
reemplazado por "_" (gpt-4o-mini -> GPT_4O_MINI). Sin tabla, el costo se omite.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChatTurnTelemetry:
    company_id: str
    org_id: str | None
    agent_id: str
    session_id: str | None
    channel: str
    origin: str | None
    latency_ms: int
    retrieval_ms: int | None
    generation_ms: int | None
    route: str | None
    response_mode: str | None
    provider: str | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    llm_calls: list[dict[str, Any]]
    sources_count: int
    top_k: int | None
    error: bool
    error_type: str | None = None
    created_at_ms: int | None = None
    # Caché de prompts (incluidos en prompt_tokens): leidos del cache y escritos en el.
    cached_prompt_tokens: int | None = None
    cache_write_tokens: int | None = None


def _percentile(sorted_values: list[int], pct: float) -> int | None:
    """Percentil por rango mas cercano (nearest-rank) sobre valores ordenados."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_values)))
    return int(sorted_values[min(rank, len(sorted_values)) - 1])


def _price_key(model: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", model.upper()).strip("_")


def price_table_configured() -> bool:
    return any(key.startswith("LLM_PRICE_") for key in os.environ)


def model_prices(model: str | None) -> tuple[float, float] | None:
    """(USD por 1M tokens de entrada, de salida) del entorno, o None si no esta configurado.

    Prueba el nombre exacto y, si el proveedor devolvio un snapshot con fecha
    (gpt-4o-mini-2024-07-18, claude-sonnet-4-6-20250101), el nombre sin fecha.
    """
    if not model:
        return None
    candidates = [model]
    stripped = re.sub(r"-\d{4}-\d{2}-\d{2}$|-\d{8}$", "", model)
    if stripped != model:
        candidates.append(stripped)
    for candidate in candidates:
        key = _price_key(candidate)
        raw_in = os.getenv(f"LLM_PRICE_{key}_IN", "").strip()
        raw_out = os.getenv(f"LLM_PRICE_{key}_OUT", "").strip()
        if raw_in and raw_out:
            try:
                return float(raw_in), float(raw_out)
            except ValueError:
                logger.warning("llm_price_invalid model=%s", candidate)
                return None
    return None


class SqliteChatTelemetryStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_turn_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at_ms INTEGER NOT NULL,
                    company_id TEXT NOT NULL,
                    org_id TEXT,
                    agent_id TEXT NOT NULL,
                    session_id TEXT,
                    channel TEXT NOT NULL,
                    origin TEXT,
                    latency_ms INTEGER NOT NULL,
                    retrieval_ms INTEGER,
                    generation_ms INTEGER,
                    route TEXT,
                    response_mode TEXT,
                    provider TEXT,
                    model TEXT,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    llm_calls_json TEXT,
                    sources_count INTEGER NOT NULL DEFAULT 0,
                    top_k INTEGER,
                    error INTEGER NOT NULL DEFAULT 0,
                    error_type TEXT
                )
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(chat_turn_telemetry)").fetchall()}
            for column in ("cached_prompt_tokens", "cache_write_tokens"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE chat_turn_telemetry ADD COLUMN {column} INTEGER")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_turn_tel_company_created ON chat_turn_telemetry (company_id, created_at_ms)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_turn_tel_agent_created ON chat_turn_telemetry (agent_id, created_at_ms)"
            )

    def record(self, row: ChatTurnTelemetry) -> None:
        created = row.created_at_ms if row.created_at_ms is not None else int(time.time() * 1000)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_turn_telemetry (
                    created_at_ms, company_id, org_id, agent_id, session_id, channel, origin,
                    latency_ms, retrieval_ms, generation_ms, route, response_mode,
                    provider, model, prompt_tokens, completion_tokens, llm_calls_json,
                    sources_count, top_k, error, error_type, cached_prompt_tokens, cache_write_tokens
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created,
                    row.company_id,
                    row.org_id,
                    row.agent_id,
                    row.session_id,
                    row.channel,
                    row.origin,
                    int(row.latency_ms),
                    row.retrieval_ms,
                    row.generation_ms,
                    row.route,
                    row.response_mode,
                    row.provider,
                    row.model,
                    row.prompt_tokens,
                    row.completion_tokens,
                    json.dumps(row.llm_calls, ensure_ascii=False) if row.llm_calls else None,
                    int(row.sources_count),
                    row.top_k,
                    1 if row.error else 0,
                    row.error_type,
                    row.cached_prompt_tokens,
                    row.cache_write_tokens,
                ),
            )

    def fetch(
        self,
        *,
        company_id: str,
        agent_id: str | None,
        since_ms: int,
        until_ms: int,
        company_ids: list[str] | None = None,
    ) -> list[sqlite3.Row]:
        companies = sorted({company_id, *(company_ids or [])})
        placeholders = ",".join("?" for _ in companies)
        params: list[Any] = [*companies, since_ms, until_ms]
        where_agent = ""
        if agent_id:
            where_agent = " AND agent_id = ?"
            params.append(agent_id)
        with self._connect() as conn:
            return conn.execute(
                f"""
                SELECT created_at_ms, agent_id, channel, origin, latency_ms, retrieval_ms, generation_ms,
                       route, response_mode, provider, model, prompt_tokens, completion_tokens,
                       sources_count, top_k, error, error_type
                FROM chat_turn_telemetry
                WHERE company_id IN ({placeholders}) AND created_at_ms >= ? AND created_at_ms < ?{where_agent}
                ORDER BY created_at_ms ASC
                """,
                tuple(params),
            ).fetchall()


def _latency_block(values: list[int]) -> dict[str, int | None]:
    ordered = sorted(values)
    return {
        "p50": _percentile(ordered, 50),
        "p95": _percentile(ordered, 95),
        "p99": _percentile(ordered, 99),
        "avg": int(sum(ordered) / len(ordered)) if ordered else None,
        "max": ordered[-1] if ordered else None,
        "samples": len(ordered),
    }


def aggregate_turns(
    rows: list[Any],
    *,
    since_ms: int,
    until_ms: int,
    buckets: int,
    by_agent: bool,
) -> dict[str, Any]:
    """Agregados reales (sin relleno): conteos, percentiles, tokens, mix de modelos y serie."""
    buckets = max(1, min(buckets, 200))
    bucket_ms = max(1, (until_ms - since_ms) // buckets)
    series = [
        {"start_ms": since_ms + i * bucket_ms, "count": 0, "errors": 0, "llm_turns": 0, "prompt_tokens": 0, "completion_tokens": 0, "_lat": []}
        for i in range(buckets)
    ]
    latencies: list[int] = []
    retrievals: list[int] = []
    generations: list[int] = []
    errors = 0
    prompt_total = 0
    completion_total = 0
    turns_with_usage = 0
    llm_turns = 0
    mix: dict[tuple[str | None, str | None, str | None], int] = {}
    channels: dict[str, int] = {}
    routes: dict[str, int] = {}
    agents: dict[str, dict[str, Any]] = {}
    cost_total = 0.0
    priced_turns = 0
    unpriced_llm_turns = 0
    sources_total = 0

    for row in rows:
        created = int(row["created_at_ms"])
        latency = int(row["latency_ms"])
        is_error = bool(row["error"])
        provider = row["provider"]
        model = row["model"]
        prompt = row["prompt_tokens"]
        completion = row["completion_tokens"]
        latencies.append(latency)
        if row["retrieval_ms"] is not None:
            retrievals.append(int(row["retrieval_ms"]))
        if row["generation_ms"] is not None:
            generations.append(int(row["generation_ms"]))
        sources_total += int(row["sources_count"] or 0)
        if is_error:
            errors += 1
        if provider:
            llm_turns += 1
        if prompt is not None or completion is not None:
            turns_with_usage += 1
            prompt_total += int(prompt or 0)
            completion_total += int(completion or 0)
        key = (provider, model, row["route"])
        mix[key] = mix.get(key, 0) + 1
        channel = str(row["channel"] or "otros")
        channels[channel] = channels.get(channel, 0) + 1
        route = str(row["route"] or row["response_mode"] or "sin_ruta")
        routes[route] = routes.get(route, 0) + 1

        if provider and model:
            prices = model_prices(model)
            if prices and prompt is not None and completion is not None:
                cost_total += prompt / 1_000_000 * prices[0] + completion / 1_000_000 * prices[1]
                priced_turns += 1
            else:
                unpriced_llm_turns += 1

        idx = min(buckets - 1, max(0, (created - since_ms) // bucket_ms))
        bucket = series[idx]
        bucket["count"] += 1
        bucket["errors"] += 1 if is_error else 0
        bucket["llm_turns"] += 1 if provider else 0
        bucket["prompt_tokens"] += int(prompt or 0)
        bucket["completion_tokens"] += int(completion or 0)
        bucket["_lat"].append(latency)

        if by_agent:
            agent = agents.setdefault(
                str(row["agent_id"]),
                {"agent_id": str(row["agent_id"]), "count": 0, "errors": 0, "_lat": [], "prompt_tokens": 0, "completion_tokens": 0, "llm_turns": 0},
            )
            agent["count"] += 1
            agent["errors"] += 1 if is_error else 0
            agent["_lat"].append(latency)
            agent["prompt_tokens"] += int(prompt or 0)
            agent["completion_tokens"] += int(completion or 0)
            agent["llm_turns"] += 1 if provider else 0

    for bucket in series:
        ordered = sorted(bucket.pop("_lat"))
        bucket["p50_ms"] = _percentile(ordered, 50)
        bucket["p95_ms"] = _percentile(ordered, 95)

    count = len(rows)
    result: dict[str, Any] = {
        "since_ms": since_ms,
        "until_ms": until_ms,
        "bucket_ms": bucket_ms,
        "count": count,
        "errors": errors,
        "error_rate": round(errors / count, 6) if count else None,
        "latency_ms": _latency_block(latencies),
        "retrieval_ms": _latency_block(retrievals),
        "generation_ms": _latency_block(generations),
        "llm_turns": llm_turns,
        "extractive_turns": count - llm_turns,
        "tokens": {
            "prompt": prompt_total if turns_with_usage else None,
            "completion": completion_total if turns_with_usage else None,
            "turns_with_usage": turns_with_usage,
        },
        "avg_sources": round(sources_total / count, 3) if count else None,
        "model_mix": [
            {"provider": key[0], "model": key[1], "route": key[2], "count": value}
            for key, value in sorted(mix.items(), key=lambda item: -item[1])
        ],
        "channels": [{"channel": key, "count": value} for key, value in sorted(channels.items(), key=lambda item: -item[1])],
        "routes": [{"route": key, "count": value} for key, value in sorted(routes.items(), key=lambda item: -item[1])],
        "series": series,
        "cost": None,
    }
    if price_table_configured():
        result["cost"] = {
            "currency": "USD",
            "total": round(cost_total, 6),
            "priced_turns": priced_turns,
            "unpriced_llm_turns": unpriced_llm_turns,
        }
    if by_agent:
        rows_out = []
        for agent in agents.values():
            ordered = sorted(agent.pop("_lat"))
            agent["p50_ms"] = _percentile(ordered, 50)
            agent["p95_ms"] = _percentile(ordered, 95)
            agent["error_rate"] = round(agent["errors"] / agent["count"], 6) if agent["count"] else None
            rows_out.append(agent)
        result["by_agent"] = sorted(rows_out, key=lambda item: -item["count"])
    return result


class ChatTelemetryService:
    def __init__(self, store: SqliteChatTelemetryStore | None) -> None:
        self.store = store

    def enabled(self) -> bool:
        return self.store is not None

    def record(self, row: ChatTurnTelemetry) -> None:
        if self.store is None:
            return
        try:
            self.store.record(row)
        except Exception as exc:  # noqa: BLE001 - la telemetria nunca rompe el chat
            logger.warning("chat_telemetry_record_failed agent_id=%s detail=%s", row.agent_id, exc)

    def summary(
        self,
        *,
        company_id: str,
        agent_id: str | None = None,
        since_ms: int,
        until_ms: int,
        buckets: int = 24,
        by_agent: bool = False,
        company_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        rows = (
            self.store.fetch(
                company_id=company_id, agent_id=agent_id, since_ms=since_ms, until_ms=until_ms, company_ids=company_ids
            )
            if self.store is not None
            else []
        )
        result = aggregate_turns(rows, since_ms=since_ms, until_ms=until_ms, buckets=buckets, by_agent=by_agent)
        result["company_id"] = company_id
        result["company_ids"] = sorted({company_id, *(company_ids or [])})
        result["agent_id"] = agent_id
        result["enabled"] = self.store is not None
        return result


def build_chat_telemetry_service_from_env(sqlite_db_path: str) -> ChatTelemetryService:
    backend = os.getenv("CHAT_TELEMETRY_BACKEND", "sqlite").strip().lower()
    if backend in {"", "none", "off", "disabled"}:
        return ChatTelemetryService(store=None)
    if backend != "sqlite":
        logger.warning("chat_telemetry_unknown_backend backend=%s (se usa sqlite)", backend)
    path = os.getenv("CHAT_TELEMETRY_SQLITE_PATH", "").strip() or sqlite_db_path
    try:
        return ChatTelemetryService(store=SqliteChatTelemetryStore(path))
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat_telemetry_disabled reason=init_failed detail=%s", exc)
        return ChatTelemetryService(store=None)
