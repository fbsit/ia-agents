"""
Tope de gasto mensual por agente.

Gasto del mes (mes calendario UTC) = tokens de los turnos de chat del agente (chat_turn_telemetry) + tokens del
trabajo del agente fuera del chat (agent_llm_spend: reindexado con embeddings, evaluaciones, memoria, artefactos de
skills), cada uno por el precio de su modelo. Precio: LLM_PRICE_<MODELO>_IN / _OUT del entorno si esta (analytics/chat_telemetry.py) y si no
la tabla de referencia de abajo (USD por 1M tokens). Los turnos de un modelo sin precio no suman al gasto y se
informan aparte (`unpriced_turns`).

Estados: ok -> warning (gasto >= warn_percent del tope) -> limit (gasto >= tope). Al llegar al tope:
  - "degrade": el agente sigue respondiendo con los documentos, sin LLM (respuesta extractiva, sin herramientas,
    sin clasificador de intencion ni extraccion de memoria; el flujo de compra sigue con sus extractores sin LLM).
  - "block":   el agente responde un mensaje fijo y no hace nada mas.
Cada cambio de estado en el mes queda en el log (`budget_warning` / `budget_limit`) y en ops_events; el ciclo de
alertas del worker lo publica en `ALERT_WEBHOOK_URL` (operations/alerts.py).

El trabajo fuera del chat se mide con `agent_spend(agent, source)`: abre un turno "spend" y al cerrar guarda los
tokens por modelo. No bloquea ese trabajo al llegar al tope (lo pide una persona desde la consola); solo lo cuenta.
No cubre los nodos LLM de flujos que no pertenecen a un agente (el nodo agente si cuenta: es un turno de chat) ni
la voz (STT/TTS se cobran por audio, no por tokens).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from clasificacion_langchain.analytics.chat_telemetry import _price_key, model_prices
from clasificacion_langchain.analytics.llm_usage import TurnUsage, current_turn, turn_usage
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

ACTIONS = ("degrade", "block")
DEFAULT_BLOCK_MESSAGE = "En este momento no puedo atender tu consulta. Por favor, inténtalo más tarde."

# Precios de referencia (USD por 1M tokens: entrada, salida). LLM_PRICE_* del entorno tiene prioridad.
REFERENCE_PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
}
_REFERENCE_BY_KEY = {_price_key(name): prices for name, prices in REFERENCE_PRICES.items()}

# Caché de prompts: multiplicador del precio de entrada para tokens (leidos del cache, escritos en el).
# Anthropic: lectura 0.1x y escritura 1.25x. OpenAI: lectura con descuento (0.5x en la familia gpt-4o), sin recargo.
CACHE_FACTORS = {"anthropic": (0.1, 1.25), "openai": (0.5, 1.0)}


def cache_factors(model: str | None) -> tuple[float, float]:
    name = (model or "").lower()
    return CACHE_FACTORS["anthropic"] if name.startswith("claude") else CACHE_FACTORS["openai"]


def turn_cost(model: str | None, prompt: int, completion: int, cached: int = 0, written: int = 0) -> float | None:
    """Costo USD de tokens de un modelo, con el descuento/recargo del cache de prompts. None si no hay precio."""
    prices = price_for(model)
    if prices is None:
        return None
    read_factor, write_factor = cache_factors(model)
    cached = max(0, min(cached, prompt))
    written = max(0, min(written, prompt - cached))
    plain = prompt - cached - written
    return (plain + cached * read_factor + written * write_factor) / 1_000_000 * prices[0] + completion / 1_000_000 * prices[1]


def price_for(model: str | None) -> tuple[float, float] | None:
    if not model:
        return None
    prices = model_prices(model)
    if prices is not None:
        return prices
    key = _price_key(model)
    if key in _REFERENCE_BY_KEY:
        return _REFERENCE_BY_KEY[key]
    # Snapshot con fecha (gpt-4o-mini-2024-07-18): se prueba sin el sufijo.
    for name_key, value in _REFERENCE_BY_KEY.items():
        if key.startswith(name_key + "_"):
            return value
    return None


@dataclass
class BudgetSettings:
    enabled: bool = False
    monthly_limit_usd: float = 50.0
    warn_percent: int = 80
    action: str = "degrade"
    block_message: str = DEFAULT_BLOCK_MESSAGE

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BudgetSettings":
        base = cls()
        data = data or {}
        return cls(
            enabled=bool(data.get("enabled", base.enabled)),
            monthly_limit_usd=float(data.get("monthly_limit_usd", base.monthly_limit_usd) or 0),
            warn_percent=int(data.get("warn_percent", base.warn_percent) or 0),
            action=str(data.get("action", base.action) or base.action),
            block_message=str(data.get("block_message", base.block_message) or "").strip() or DEFAULT_BLOCK_MESSAGE,
        )

    def validate(self) -> None:
        if self.monthly_limit_usd <= 0 or self.monthly_limit_usd > 1_000_000:
            raise ValueError("El tope mensual debe ser mayor que 0 USD")
        if not 1 <= self.warn_percent <= 99:
            raise ValueError("El aviso debe estar entre 1% y 99% del tope")
        if self.action not in ACTIONS:
            raise ValueError("La acción al llegar al tope debe ser 'degrade' o 'block'")
        if len(self.block_message) > 500:
            raise ValueError("El mensaje al detener el agente no puede superar 500 caracteres")


def _month_start_ms(now: float | None = None) -> tuple[str, int]:
    current = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc)
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.strftime("%Y-%m"), int(start.timestamp() * 1000)


class BudgetStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_budget_settings (
                    agent_id TEXT PRIMARY KEY,
                    company_id TEXT NOT NULL,
                    settings_json TEXT NOT NULL,
                    notified_month TEXT,
                    notified_state TEXT,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_llm_spend (
                    id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    model TEXT NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    created_at_ms INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_llm_spend_agent ON agent_llm_spend (company_id, agent_id, created_at_ms);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _row(self, agent: Any) -> sqlite3.Row | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_budget_settings WHERE agent_id = ?", (agent.agent_id,)).fetchone()
        return row if row is not None and row["company_id"] == agent.company_id else None

    def get(self, agent: Any) -> BudgetSettings:
        row = self._row(agent)
        if row is None:
            return BudgetSettings()
        try:
            return BudgetSettings.from_dict(json.loads(row["settings_json"] or "{}"))
        except ValueError:
            return BudgetSettings()

    def save(self, agent: Any, settings: BudgetSettings) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO agent_budget_settings (agent_id, company_id, settings_json, notified_month, notified_state, updated_at) "
                "VALUES (?, ?, ?, NULL, NULL, ?) ON CONFLICT(agent_id) DO UPDATE SET company_id = excluded.company_id, "
                "settings_json = excluded.settings_json, updated_at = excluded.updated_at",
                (agent.agent_id, agent.company_id, json.dumps(asdict(settings), ensure_ascii=False), time.time()),
            )

    def notified(self, agent: Any) -> tuple[str | None, str | None]:
        row = self._row(agent)
        return (row["notified_month"], row["notified_state"]) if row is not None else (None, None)

    def add_spend(self, agent: Any, source: str, rows: list[tuple[str, int, int, int]]) -> None:
        """rows = (modelo, llamadas, tokens de entrada, tokens de salida)."""
        now_ms = int(time.time() * 1000)
        with self._lock, self._connect() as conn:
            for model, calls, prompt, completion in rows:
                conn.execute(
                    "INSERT INTO agent_llm_spend (id, agent_id, company_id, source, model, calls, prompt_tokens, completion_tokens, created_at_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"sp_{uuid.uuid4().hex[:20]}", agent.agent_id, agent.company_id, source[:40], model[:120], calls, prompt, completion, now_ms),
                )

    def spend_rows(self, agent: Any, since_ms: int) -> list[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT source, model, SUM(calls) AS calls, SUM(prompt_tokens) AS prompt, SUM(completion_tokens) AS completion "
                "FROM agent_llm_spend WHERE company_id = ? AND agent_id = ? AND created_at_ms >= ? GROUP BY source, model",
                (agent.company_id, agent.agent_id, since_ms),
            ).fetchall()

    def delete_agent(self, agent: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_llm_spend WHERE agent_id = ? AND company_id = ?", (agent.agent_id, agent.company_id))
            conn.execute("DELETE FROM agent_budget_settings WHERE agent_id = ? AND company_id = ?", (agent.agent_id, agent.company_id))

    def mark_notified(self, agent: Any, month: str, state: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE agent_budget_settings SET notified_month = ?, notified_state = ? WHERE agent_id = ?",
                         (month, state, agent.agent_id))


class BudgetService:
    """Estado del tope por agente. El gasto se cachea unos segundos para no consultar en cada turno."""

    CACHE_SECONDS = 20.0

    def __init__(self, store: BudgetStore, telemetry_store: Any) -> None:
        self.store = store
        self.telemetry_store = telemetry_store
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()

    def _spend(self, agent: Any, since_ms: int) -> dict[str, Any]:
        if self.telemetry_store is None:
            return {"measured": False, "spent_usd": 0.0, "turns": 0, "llm_turns": 0, "unpriced_turns": 0, "unpriced_models": [],
                    "prompt_tokens": 0, "completion_tokens": 0, "chat_spent_usd": 0.0, "other_spent_usd": {}}
        with self.telemetry_store._connect() as conn:
            rows = conn.execute(
                "SELECT model, COUNT(*) AS turns, SUM(prompt_tokens) AS prompt, SUM(completion_tokens) AS completion, "
                "SUM(cached_prompt_tokens) AS cached, SUM(cache_write_tokens) AS written "
                "FROM chat_turn_telemetry WHERE company_id = ? AND agent_id = ? AND created_at_ms >= ? GROUP BY model",
                (agent.company_id, agent.agent_id, since_ms),
            ).fetchall()
        spent = 0.0
        turns = llm_turns = unpriced = 0
        prompt_total = completion_total = 0
        unpriced_models: list[str] = []
        for row in rows:
            count = int(row["turns"] or 0)
            turns += count
            model = row["model"]
            if not model:
                continue
            llm_turns += count
            prompt = int(row["prompt"] or 0)
            completion = int(row["completion"] or 0)
            prompt_total += prompt
            completion_total += completion
            cost = turn_cost(model, prompt, completion, int(row["cached"] or 0), int(row["written"] or 0))
            if cost is None:
                unpriced += count
                unpriced_models.append(str(model))
                continue
            spent += cost
        chat_spent = spent
        other_by_source: dict[str, float] = {}
        try:
            other_rows = self.store.spend_rows(agent, since_ms)
        except Exception as exc:  # noqa: BLE001 - sin la tabla el tope sigue con el chat
            logger.warning("budget_spend_rows_failed agent_id=%s detail=%s", agent.agent_id, exc)
            other_rows = []
        for row in other_rows:
            prompt = int(row["prompt"] or 0)
            completion = int(row["completion"] or 0)
            prompt_total += prompt
            completion_total += completion
            prices = price_for(row["model"])
            if prices is None:
                unpriced_models.append(str(row["model"]))
                continue
            cost = prompt / 1_000_000 * prices[0] + completion / 1_000_000 * prices[1]
            spent += cost
            other_by_source[row["source"]] = other_by_source.get(row["source"], 0.0) + cost
        return {"measured": True, "spent_usd": round(spent, 4), "turns": turns, "llm_turns": llm_turns, "unpriced_turns": unpriced,
                "unpriced_models": sorted(set(unpriced_models)), "prompt_tokens": prompt_total, "completion_tokens": completion_total,
                "chat_spent_usd": round(chat_spent, 4),
                "other_spent_usd": {source: round(value, 4) for source, value in sorted(other_by_source.items())}}

    def status(self, agent: Any, *, use_cache: bool = False) -> dict[str, Any]:
        now = time.time()
        if use_cache:
            with self._cache_lock:
                cached = self._cache.get(agent.agent_id)
            if cached and now - cached[0] < self.CACHE_SECONDS:
                return cached[1]
        settings = self.store.get(agent)
        month, since_ms = _month_start_ms(now)
        spend = self._spend(agent, since_ms)
        limit = settings.monthly_limit_usd
        percent = round(spend["spent_usd"] / limit * 100, 1) if limit > 0 else 0.0
        state = "ok"
        if settings.enabled and limit > 0:
            if spend["spent_usd"] >= limit:
                state = "limit"
            elif percent >= settings.warn_percent:
                state = "warning"
        result = {"settings": asdict(settings), "month": month, "state": state, "percent": percent, **spend}
        with self._cache_lock:
            self._cache[agent.agent_id] = (now, result)
        self._notify(agent, month, state, result)
        return result

    def save(self, agent: Any, payload: dict[str, Any]) -> dict[str, Any]:
        settings = BudgetSettings.from_dict({**asdict(self.store.get(agent)), **payload})
        settings.validate()
        self.store.save(agent, settings)
        with self._cache_lock:
            self._cache.pop(agent.agent_id, None)
        return self.status(agent)

    def check(self, agent: Any) -> tuple[str, BudgetSettings]:
        """Estado para el turno de chat: (ok|warning|limit, ajustes). Nunca rompe el chat."""
        try:
            status = self.status(agent, use_cache=True)
            return status["state"], BudgetSettings.from_dict(status["settings"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("budget_check_failed agent_id=%s detail=%s", getattr(agent, "agent_id", ""), exc)
            return "ok", BudgetSettings()

    def _notify(self, agent: Any, month: str, state: str, status: dict[str, Any]) -> None:
        if state == "ok":
            return
        try:
            notified_month, notified_state = self.store.notified(agent)
            if notified_month == month and (notified_state == state or notified_state == "limit"):
                return
            self.store.mark_notified(agent, month, state)
        except Exception as exc:  # noqa: BLE001
            logger.warning("budget_notify_state_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return
        from clasificacion_langchain.operations.alerts import record_event

        kind = "budget_limit" if state == "limit" else "budget_warning"
        name = str(getattr(agent, "name", "") or "").strip()
        label = f"{name} [{agent.agent_id}]" if name else agent.agent_id
        detail = (f"{label} ({agent.company_id}): {status['spent_usd']:.2f} de {status['settings']['monthly_limit_usd']:.2f} USD "
                  f"({status['percent']}%) en {month}")
        logger.warning("%s agent_id=%s company_id=%s spent_usd=%.4f limit_usd=%.2f percent=%s action=%s", kind, agent.agent_id,
                       agent.company_id, status["spent_usd"], status["settings"]["monthly_limit_usd"], status["percent"],
                       status["settings"]["action"])
        record_event(kind, detail)


# ------------------------------------------------------------------ gasto fuera del chat
_STORE: BudgetStore | None = None
_SERVICE: "BudgetService | None" = None


def configure(service: "BudgetService | None") -> None:
    global _STORE, _SERVICE
    _SERVICE = service
    _STORE = service.store if service is not None else None


def _spend_rows(usage: TurnUsage) -> list[tuple[str, int, int, int]]:
    totals: dict[str, list[int]] = {}
    for call in usage.llm_calls:
        if not call.ok or not call.model or call.provider == "tool":
            continue
        if call.prompt_tokens is None and call.completion_tokens is None:
            continue
        entry = totals.setdefault(call.model, [0, 0, 0])
        entry[0] += 1
        entry[1] += int(call.prompt_tokens or 0)
        entry[2] += int(call.completion_tokens or 0)
    return [(model, calls, prompt, completion) for model, (calls, prompt, completion) in totals.items()]


@contextmanager
def agent_spend(agent: Any, source: str) -> Iterator[None]:
    """Cuenta en el tope del agente lo que gasten las llamadas LLM/embeddings del bloque.

    Dentro de un turno de chat o de otro bloque de gasto no hace nada (ese turno ya lo cuenta). Nunca rompe el trabajo.
    """
    if current_turn() is not None or agent is None:
        yield
        return
    with turn_usage(kind="spend") as usage:
        try:
            yield
        finally:
            store = _STORE
            rows = _spend_rows(usage)
            if store is not None and rows:
                try:
                    store.add_spend(agent, source, rows)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("budget_spend_record_failed agent_id=%s source=%s detail=%s", getattr(agent, "agent_id", ""), source, exc)
                service = _SERVICE
                if service is not None:
                    with service._cache_lock:  # noqa: SLF001
                        service._cache.pop(agent.agent_id, None)  # noqa: SLF001
