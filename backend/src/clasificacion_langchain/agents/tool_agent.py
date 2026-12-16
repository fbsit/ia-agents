"""
Herramientas del agente (fase 18): function calling nativo (OpenAI / Anthropic)
sobre flujos publicados como herramienta y acciones de conectores del tenant.

Reglas:
- Las cuentas son SIEMPRE del tenant: cada herramienta de conector usa una
  conexion elegida en la configuracion del agente y se valida contra el
  tenant del agente en cada llamada (el ejecutor de flujos vuelve a validar).
- Herramientas de escritura (side_effect=write) no se ejecutan sin
  confirmacion: el turno se detiene con una accion pendiente (10 min) que se
  confirma o cancela una sola vez (idempotente).
- Maximo 4 pasos de herramientas por turno; cada llamada con timeout.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from clasificacion_langchain.analytics.llm_usage import current_turn, record_llm_failure, record_llm_result, record_tool_call
from clasificacion_langchain.connectors.errors import ConnectorError
from clasificacion_langchain.connectors.store import ConnectorStore
from clasificacion_langchain.flows.tool_registry import PAGED_TYPES, READ_TYPES, TOOL_SPECS, WRITE_TYPES, ToolArgsError, json_schema, validate_args

from clasificacion_langchain import llm_cache

from . import capabilities, injection, risk
from .run_limits import current_limits
from .tool_policies import (
    ToolUsageStore, cap_results, check_limits, clean_limits, clean_output, normalize_display, render_template, summary_for_llm, total_text,
)
from clasificacion_langchain.persistence import dbapi

logger = logging.getLogger(__name__)

MAX_TOOL_STEPS = 4
PENDING_TTL_SECONDS = 600
TOOL_RESULT_MAX_CHARS = 4000
MCP_CHANNEL = "mcp"  # canal de las preguntas que llegan por el MCP de la biblioteca
SCHEDULE_CHANNEL = "schedule"  # corridas de rutinas programadas: solo herramientas de lectura
PROPOSE_CHANNEL = "schedule_propose"  # rutinas que pueden PROPONER acciones: lecturas + escrituras permitidas (quedan pendientes)
TASK_CHANNEL = "task"  # tareas largas aprobadas (etapa 4): lecturas + escrituras que quedan como propuesta en la bandeja
TASK_READ_CHANNEL = "task_read"  # tarea con las propuestas pausadas por el disyuntor: solo lectura
# Fase 26: tambien variantes habladas ("si, dale", "hazlo", "si por favor") que llegan por voz.
CONFIRM_WORDS = re.compile(
    r"^\s*(s[ií](,?\s*(confirmo|dale|hazlo|por favor|adelante|claro))?|confirmo|confirmar|confirma|confirmado|dale|hazlo|ok|okay|de acuerdo|adelante|procede)[\s.!]*$",
    re.IGNORECASE,
)
CANCEL_WORDS = re.compile(r"^\s*(no|cancelar|cancela|cancelo|no,? gracias|mejor no)[\s.!]*$", re.IGNORECASE)


class ToolConfigError(ValueError):
    pass


class ActionError(RuntimeError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


# =================================================================== toolkit


@dataclass
class AgentTool:
    name: str  # nombre de funcion para el LLM
    kind: str  # flow | connector
    label: str
    description: str
    side_effect: str
    params: list[dict[str, Any]]
    flow: dict[str, Any] | None = None
    node_type: str | None = None
    connection_id: str | None = None
    key: str = ""  # clave para limites y formato: tipo de conector, accion enlazada o flow:<id>
    action: str | None = None  # accion de escritura que realiza (flujos enlazados)
    limits: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] = field(default_factory=dict)

    def editable_fields(self) -> list[str]:
        return [str(p["name"]) for p in self.params if str(p.get("type") or "string") == "string"]


class AgentToolkit:
    """
    Configuracion de herramientas por agente y resolucion segura (tenant del agente).

    Principio (fase 19): herramientas sueltas para CONSULTAR, flujos para ACTUAR. Las
    acciones de lectura de conectores se ofrecen directo; las de escritura solo via un
    flujo publicado del mismo tenant enlazado a esa accion (bindings).
    """

    def __init__(self, store: ConnectorStore, connections: Any) -> None:
        self.store = store
        self.connections = connections
        # Fase 24: claves de skills instaladas (las inyecta el runtime con el SkillRegistry).
        self.skill_keys: Callable[[], set[str]] | None = None

    def config(self, agent: Any) -> dict[str, Any]:
        row = self.store.get_agent_tools(agent.agent_id)
        if row is None or row["company_id"] != agent.company_id or row["org_id"] != agent.org_id:
            return {"flows": [], "connector_tools": [], "skills": [], "connections": {}, "bindings": {}, "limits": {}, "output": {}, "unbound_writes": []}
        config = row["config"]
        stored = list(config.get("connector_tools") or [])
        # Compatibilidad: configuraciones previas con escrituras sueltas quedan marcadas y apagadas.
        unbound = [item for item in stored if item in WRITE_TYPES and item not in (config.get("bindings") or {})]
        return {
            "flows": list(config.get("flows") or []),
            "connector_tools": [item for item in stored if item in READ_TYPES],
            "skills": [str(item) for item in config.get("skills") or []],
            "connections": dict(config.get("connections") or {}),
            "bindings": dict(config.get("bindings") or {}),
            "limits": {k: clean_limits(v) for k, v in (config.get("limits") or {}).items()},
            "output": {k: clean_output(v) for k, v in (config.get("output") or {}).items()},
            "unbound_writes": sorted(set(unbound) | set(config.get("unbound_writes") or [])),
            "updated_at": row.get("updated_at"),
            "updated_by": row.get("updated_by"),
        }

    def save(self, agent: Any, payload: dict[str, Any], user_id: str) -> dict[str, Any]:
        flows = [str(item) for item in payload.get("flows") or []]
        connector_tools = [str(item) for item in payload.get("connector_tools") or []]
        skills = list(dict.fromkeys(str(item) for item in payload.get("skills") or []))
        if skills:
            installed = self.skill_keys() if self.skill_keys is not None else set()
            unknown_skills = [item for item in skills if item not in installed]
            if unknown_skills:
                raise ToolConfigError("Skills no instaladas en este motor: " + ", ".join(unknown_skills))
        connections = {str(k): str(v) for k, v in (payload.get("connections") or {}).items() if v}
        bindings = {str(k): str(v) for k, v in (payload.get("bindings") or {}).items() if v}
        available = {item["flow_id"]: item for item in self.store.list_tool_flows(company_id=agent.company_id, org_id=agent.org_id)}
        unknown_flows = [item for item in flows if item not in available]
        if unknown_flows:
            raise ToolConfigError("Flujos no publicados como herramienta en este tenant: " + ", ".join(unknown_flows))
        unknown_types = [item for item in connector_tools if item not in TOOL_SPECS]
        if unknown_types:
            raise ToolConfigError("Herramientas de conector desconocidas: " + ", ".join(unknown_types))
        raw_writes = [item for item in connector_tools if item in WRITE_TYPES]
        if raw_writes:
            labels = ", ".join(TOOL_SPECS[item].label for item in raw_writes)
            raise ToolConfigError(f"Las acciones de escritura no se habilitan sueltas ({labels}): asocia cada una a un flujo publicado (Acciones estandar).")
        for action, flow_id in bindings.items():
            if action not in WRITE_TYPES:
                raise ToolConfigError(f"'{action}' no es una accion de escritura")
            flow = available.get(flow_id)
            if flow is None:
                raise ToolConfigError(f"El flujo enlazado a {TOOL_SPECS[action].label} no esta publicado como herramienta en este tenant")
            if flow.get("side_effect") != "write" or (flow.get("action_tag") or "") != action:
                raise ToolConfigError(f"El flujo '{flow.get('flow_name') or flow['tool_name']}' no es compatible con {TOOL_SPECS[action].label} (etiqueta de accion distinta)")
        for provider, connection_id in connections.items():
            if provider not in {"gmail", "slack"}:
                raise ToolConfigError(f"Proveedor no soportado: {provider}")
            try:
                self.connections.require(connection_id, company_id=agent.company_id, org_id=agent.org_id, provider=provider)
            except ConnectorError as exc:
                raise ToolConfigError(f"Conexion de {provider} no valida para el tenant del agente: {exc}") from exc
        needed = {TOOL_SPECS[item].provider for item in connector_tools}
        missing = [provider for provider in needed if provider not in connections]
        if missing:
            label = {"gmail": "Google Workspace", "slack": "Slack"}
            raise ToolConfigError("Elige la cuenta del tenant para: " + ", ".join(label[p] for p in missing))
        limits = {str(k): clean_limits(v) for k, v in (payload.get("limits") or {}).items()}
        output = {str(k): clean_output(v) for k, v in (payload.get("output") or {}).items()}
        self.store.save_agent_tools(
            agent_id=agent.agent_id, company_id=agent.company_id, org_id=agent.org_id,
            config={"flows": flows, "connector_tools": connector_tools, "skills": skills, "connections": connections, "bindings": bindings,
                    "limits": {k: v for k, v in limits.items() if v}, "output": {k: v for k, v in output.items() if v}},
            user_id=user_id,
        )
        return self.config(agent)

    def resolve(self, agent: Any) -> list[AgentTool]:
        """Herramientas vigentes. Nunca se ofrece una escritura cruda: solo su flujo enlazado."""
        config = self.config(agent)
        tools: list[AgentTool] = []
        by_flow = {item["flow_id"]: item for item in self.store.list_tool_flows(company_id=agent.company_id, org_id=agent.org_id)}

        def flow_tool(flow: dict[str, Any], key: str, action: str | None) -> AgentTool:
            return AgentTool(
                name=flow["tool_name"], kind="flow", label=flow.get("flow_name") or flow["tool_name"], description=flow["description"],
                side_effect=flow["side_effect"], params=list(flow["fields"]), flow=flow, key=key, action=action,
                limits=config["limits"].get(key, {}), output=config["output"].get(key, {}),
            )

        for action, flow_id in config["bindings"].items():
            flow = by_flow.get(flow_id)
            if flow is not None and action in WRITE_TYPES and (flow.get("action_tag") or "") == action and flow.get("side_effect") == "write":
                tools.append(flow_tool(flow, action, action))
        bound_ids = {tool.flow["flow_id"] for tool in tools if tool.flow}
        for flow_id in config["flows"]:
            flow = by_flow.get(flow_id)
            if flow is None or flow_id in bound_ids:
                continue
            tag = flow.get("action_tag") or ""
            if tag in WRITE_TYPES:
                tools.append(flow_tool(flow, tag, tag))
            else:
                tools.append(flow_tool(flow, f"flow:{flow_id}", None))
        for node_type in config["connector_tools"]:
            spec = TOOL_SPECS.get(node_type)
            if spec is None or spec.side_effect != "read":
                continue
            connection_id = config["connections"].get(spec.provider)
            if not connection_id:
                continue
            row = self.connections.store.get_connection(connection_id)
            if row is None or row["company_id"] != agent.company_id or row["org_id"] != agent.org_id or row["status"] == "revoked":
                continue
            limits = config["limits"].get(spec.type, {})
            tools.append(AgentTool(
                name=spec.tool_name, kind="connector", label=spec.label, description=_read_description(spec.type, spec.description),
                side_effect=spec.side_effect, params=_read_params(spec, limits), node_type=spec.type, connection_id=connection_id,
                key=spec.type, limits=limits, output=config["output"].get(spec.type, {}),
            ))
        seen: set[str] = set()
        unique = []
        for tool in tools:
            if tool.name not in seen:
                seen.add(tool.name)
                unique.append(tool)
        return unique


def _read_description(node_type: str, description: str) -> str:
    if node_type not in PAGED_TYPES:
        return description
    return (description + " Si el usuario pide 'todos', omite max_results (se usa el maximo permitido). Informa siempre"
            " 'mostrando X de N' con los campos total / total_exacto del resultado (si no es exacto: '~N aprox.'); nunca inventes un total."
            " Para 'ver mas' / 'los siguientes' llama de nuevo con pagina_siguiente=true.")


def _read_params(spec: Any, limits: dict[str, Any]) -> list[dict[str, Any]]:
    """Parametros que ve el LLM: el tope configurado en max_results y, si pagina, pagina_siguiente."""
    params = []
    cap = limits.get("max_results")
    for param in spec.params:
        item = param.__dict__ | {"enum": list(param.enum)}
        if param.name in {"max_results", "max_slots"}:
            item["description"] = (f"{param.description}. Omitelo para traer {cap} (el maximo configurado); usa menos solo si el usuario pide pocos"
                                   if cap else f"{param.description}. Omitelo para usar el valor por defecto; si el usuario pide 'todos' usa el maximo")
        params.append(item)
    if spec.type in PAGED_TYPES:
        params.append({"name": "pagina_siguiente", "type": "boolean", "required": False, "enum": [], "multiline": False, "internal": False,
                       "description": "true SOLO para continuar la ultima busqueda de esta herramienta en la conversacion (el sistema reutiliza la consulta)"})
    return params


# ============================================================ pending actions


class PendingActionStore(Protocol):
    def put(self, action: dict[str, Any]) -> None: ...
    def get(self, action_id: str) -> dict[str, Any] | None: ...
    def transition(self, action_id: str, from_status: str, to_status: str, updates: dict[str, Any] | None = None) -> bool: ...
    def latest_for_session(self, key: str) -> dict[str, Any] | None: ...


class SqlitePendingActionStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_pending_actions (
                    action_id TEXT PRIMARY KEY,
                    session_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    data_json TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_session ON agent_pending_actions (session_key, created_at DESC)")

    def _connect(self) -> sqlite3.Connection:
        conn = dbapi.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def put(self, action: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_pending_actions WHERE expires_at < ?", (time.time() - 86400,))
            conn.execute(
                "INSERT OR REPLACE INTO agent_pending_actions VALUES (?, ?, ?, ?, ?, ?)",
                (action["action_id"], action["session_key"], action["status"], action["expires_at"], time.time(), json.dumps(action, ensure_ascii=False, default=str)),
            )

    def get(self, action_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT data_json, status FROM agent_pending_actions WHERE action_id = ?", (action_id,)).fetchone()
        if row is None:
            return None
        data = json.loads(row["data_json"])
        data["status"] = row["status"]
        return data

    def transition(self, action_id: str, from_status: str, to_status: str, updates: dict[str, Any] | None = None) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT data_json FROM agent_pending_actions WHERE action_id = ? AND status = ?", (action_id, from_status)).fetchone()
            if row is None:
                return False
            data = json.loads(row["data_json"])
            data.update(updates or {})
            data["status"] = to_status
            cursor = conn.execute(
                "UPDATE agent_pending_actions SET status = ?, data_json = ?, expires_at = ? WHERE action_id = ? AND status = ?",
                (to_status, json.dumps(data, ensure_ascii=False, default=str), float(data.get("expires_at") or 0), action_id, from_status),
            )
            return cursor.rowcount == 1

    def latest_for_session(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT action_id FROM agent_pending_actions WHERE session_key = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1", (key,)
            ).fetchone()
        return self.get(row["action_id"]) if row else None


class RedisPendingActionStore:
    """Mismo contrato sobre Redis (el store de sesiones del chat); transiciones atomicas con WATCH."""

    def __init__(self, client: Any) -> None:
        self.client = client

    @staticmethod
    def _key(action_id: str) -> str:
        return f"agent_action:{action_id}"

    def put(self, action: dict[str, Any]) -> None:
        ttl = max(60, int(action["expires_at"] - time.time()) + 3600)
        pipe = self.client.pipeline()
        pipe.set(self._key(action["action_id"]), json.dumps(action, ensure_ascii=False, default=str), ex=ttl)
        pipe.set(f"agent_action_session:{action['session_key']}", action["action_id"], ex=ttl)
        pipe.execute()

    def get(self, action_id: str) -> dict[str, Any] | None:
        raw = self.client.get(self._key(action_id))
        return json.loads(raw) if raw else None

    def transition(self, action_id: str, from_status: str, to_status: str, updates: dict[str, Any] | None = None) -> bool:
        import redis

        key = self._key(action_id)
        with self.client.pipeline() as pipe:
            try:
                pipe.watch(key)
                raw = pipe.get(key)
                if not raw:
                    return False
                data = json.loads(raw)
                if data.get("status") != from_status:
                    return False
                data.update(updates or {})
                data["status"] = to_status
                ttl = pipe.ttl(key)
                if updates and "expires_at" in updates:  # una propuesta de la bandeja puede esperar mas que el chat
                    ttl = max(int(ttl) if ttl and ttl > 0 else 0, int(float(updates["expires_at"]) - time.time()) + 3600)
                pipe.multi()
                pipe.set(key, json.dumps(data, ensure_ascii=False, default=str), ex=max(60, int(ttl) if ttl and ttl > 0 else 3600))
                pipe.execute()
                return True
            except redis.WatchError:
                return False

    def latest_for_session(self, key: str) -> dict[str, Any] | None:
        action_id = self.client.get(f"agent_action_session:{key}")
        if not action_id:
            return None
        data = self.get(action_id if isinstance(action_id, str) else action_id.decode())
        return data if data and data.get("status") == "pending" else None


def build_pending_store(sqlite_db_path: str) -> PendingActionStore:
    url = os.getenv("REDIS_URL", "").strip()
    backend = os.getenv("AGENT_ACTIONS_BACKEND", "auto").strip().lower()
    if url and backend in {"auto", "redis"}:
        try:
            import redis

            client = redis.Redis.from_url(url, decode_responses=True)
            client.ping()
            return RedisPendingActionStore(client)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent_actions_redis_unavailable detail=%s (se usa SQLite)", exc)
    return SqlitePendingActionStore(sqlite_db_path)


# ================================================================ LLM clients


@dataclass
class LlmTurn:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # {id, name, args}
    stop_reason: str = ""  # end_turn | tool_use | max_tokens | refusal ... (vacio si el proveedor no lo informa)


class ToolLlmClient(Protocol):
    provider: str
    model: str

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[AgentTool] | None,
                 allow_tools: bool = True) -> LlmTurn: ...


def _http_client(transport: Any, timeout: float) -> httpx.Client:
    kwargs: dict[str, Any] = {"timeout": timeout}
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs)


class OpenAIToolClient:
    provider = "openai"

    def __init__(self, api_key: str, model: str, transport: Any = None, timeout: float = 60.0, max_tokens: int | None = None) -> None:
        self.api_key, self.model, self.transport, self.timeout, self.max_tokens = api_key, model, transport, timeout, max_tokens

    @staticmethod
    def _messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in messages:
            if item["role"] == "assistant" and item.get("tool_calls"):
                out.append({
                    "role": "assistant", "content": item.get("content") or None,
                    "tool_calls": [{"id": call["id"], "type": "function", "function": {"name": call["name"], "arguments": json.dumps(call["args"], ensure_ascii=False)}} for call in item["tool_calls"]],
                })
            elif item["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": item["tool_call_id"], "content": item["content"]})
            else:
                out.append({"role": item["role"], "content": item["content"]})
        return out

    supports_forced_tool = True

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[AgentTool] | None,
                 allow_tools: bool = True, force_tool: str | None = None) -> LlmTurn:
        body: dict[str, Any] = {"model": self.model, "temperature": 0.1, "messages": self._messages(system, messages)}
        if self.max_tokens:
            body["max_completion_tokens"] = self.max_tokens
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description[:1000], "parameters": json_schema(t.params)}} for t in tools]
            if not allow_tools:
                body["tool_choice"] = "none"
            elif force_tool and any(t.name == force_tool for t in tools):
                body["tool_choice"] = {"type": "function", "function": {"name": force_tool}}
        started = time.perf_counter()
        try:
            with _http_client(self.transport, self.timeout) as client:
                response = client.post("https://api.openai.com/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {self.api_key}"})
        except httpx.HTTPError as exc:
            record_llm_failure(purpose="generation", provider="openai", requested_model=self.model, started_at=started, error="network")
            raise RuntimeError(f"No se pudo conectar con OpenAI: {exc}") from exc
        if response.status_code >= 400:
            record_llm_failure(purpose="generation", provider="openai", requested_model=self.model, started_at=started, error=f"http_{response.status_code}")
            raise RuntimeError(f"Error HTTP {response.status_code} de OpenAI: {response.text[:300]}")
        result = response.json()
        record_llm_result(purpose="generation", provider="openai", requested_model=self.model, result=result, started_at=started)
        message = ((result.get("choices") or [{}])[0] or {}).get("message") or {}
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            try:
                args = json.loads(function.get("arguments") or "{}")
            except ValueError:
                args = {"_invalid_json": function.get("arguments")}
            calls.append({"id": call.get("id") or uuid.uuid4().hex, "name": function.get("name"), "args": args})
        finish = str(((result.get("choices") or [{}])[0] or {}).get("finish_reason") or "")
        return LlmTurn(text=str(message.get("content") or ""), tool_calls=calls, stop_reason="max_tokens" if finish == "length" else finish)


class AnthropicToolClient:
    provider = "anthropic"

    def __init__(self, api_key: str, model: str, transport: Any = None, timeout: float = 60.0, max_tokens: int | None = None) -> None:
        self.api_key, self.model, self.transport, self.timeout, self.max_tokens = api_key, model, transport, timeout, max_tokens

    @staticmethod
    def _messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in messages:
            if item["role"] == "assistant" and item.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if item.get("content"):
                    blocks.append({"type": "text", "text": item["content"]})
                blocks.extend({"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["args"]} for call in item["tool_calls"])
                out.append({"role": "assistant", "content": blocks})
            elif item["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": item["tool_call_id"], "content": item["content"]}
                if item.get("is_error"):
                    block["is_error"] = True
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
            else:
                out.append({"role": item["role"], "content": item["content"]})
        return out

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[AgentTool] | None,
                 allow_tools: bool = True) -> LlmTurn:
        body: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens or 1024, "temperature": 0.1,
                                "system": llm_cache.anthropic_system(system),
                                "messages": llm_cache.anthropic_mark_last_message(self._messages(messages))}
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description[:1000], "input_schema": json_schema(t.params)} for t in tools]
            if not allow_tools:
                # El historial ya trae bloques tool_use/tool_result: las herramientas se siguen declarando y se apagan con tool_choice.
                body["tool_choice"] = {"type": "none"}
        started = time.perf_counter()
        try:
            with _http_client(self.transport, self.timeout) as client:
                response = client.post(
                    "https://api.anthropic.com/v1/messages", json=body,
                    headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                )
        except httpx.HTTPError as exc:
            record_llm_failure(purpose="generation", provider="anthropic", requested_model=self.model, started_at=started, error="network")
            raise RuntimeError(f"No se pudo conectar con Anthropic: {exc}") from exc
        if response.status_code >= 400:
            record_llm_failure(purpose="generation", provider="anthropic", requested_model=self.model, started_at=started, error=f"http_{response.status_code}")
            raise RuntimeError(f"Error HTTP {response.status_code} de Anthropic: {response.text[:300]}")
        result = response.json()
        record_llm_result(purpose="generation", provider="anthropic", requested_model=self.model, result=result, started_at=started)
        texts, calls = [], []
        for block in result.get("content") or []:
            if block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                calls.append({"id": block.get("id") or uuid.uuid4().hex, "name": block.get("name"), "args": block.get("input") or {}})
        return LlmTurn(text="\n".join(t for t in texts if t).strip(), tool_calls=calls, stop_reason=str(result.get("stop_reason") or ""))


# ================================================================ orchestrator

ToolExecutor = Callable[[Any, AgentTool, dict[str, Any], str], dict[str, Any]]


@dataclass
class ToolTurnResult:
    answer: str
    tool_calls: list[dict[str, Any]]
    pending_action: dict[str, Any] | None = None
    display_blocks: list[dict[str, Any]] = field(default_factory=list)


def _truncate(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= TOOL_RESULT_MAX_CHARS else text[:TOOL_RESULT_MAX_CHARS] + " ...[recortado]"


def _with_totals(output: Any) -> Any:
    """En modo libre: los totales van primero para que el LLM no los pierda si el resultado se recorta."""
    if not isinstance(output, dict) or "has_more" not in output:
        return output
    head = {"total": output.get("total"), "total_exacto": bool(output.get("total_exact")),
            "total_texto": total_text(output.get("total"), bool(output.get("total_exact"))),
            "mostrando": output.get("count"), "hay_mas": bool(output.get("has_more"))}
    return {"resumen": head, **{k: v for k, v in output.items() if k not in {"next_page_token"}}}


def _email_actions(tools: list[AgentTool]) -> dict[str, bool]:
    """Botones de las tarjetas segun lo que el agente realmente puede hacer (marcar leido = flujo enlazado, con confirmacion)."""
    return {
        "read": any(tool.node_type == "gmail.get" for tool in tools),
        "reply": any(tool.action in {"gmail.reply", "gmail.send"} for tool in tools),
        "mark_read": any(tool.action == "gmail.label" for tool in tools),
        "more": any(tool.node_type == "gmail.search" for tool in tools),
    }


def _preview(tool: AgentTool, args: dict[str, Any]) -> str:
    labels = {str(p["name"]): str(p.get("description") or p["name"]) for p in tool.params}
    lines = [f"{tool.label}"]
    for key, value in args.items():
        shown = ", ".join(value) if isinstance(value, list) else str(value)
        if len(shown) > 400:
            shown = shown[:400] + "..."
        lines.append(f"- {labels.get(key, key).split(' (')[0]}: {shown}")
    return "\n".join(lines)


class ToolAgent:
    def __init__(self, toolkit: AgentToolkit, pending: PendingActionStore, executor: ToolExecutor | None = None,
                 clock: Callable[[], float] = time.time, usage: ToolUsageStore | None = None) -> None:
        self.toolkit = toolkit
        self.pending = pending
        self.executor = executor
        self.clock = clock
        self.usage = usage
        # Fase 21: herramientas internas de memoria (MemoryService); las inyecta el runtime.
        self.memory = None
        # Fase 24: paquetes de skill genericos (SkillService); los inyecta el runtime.
        self.skills = None
        # Fase 26: tareas de codigo en el runner local del dueno (CodingService); las inyecta el runtime.
        self.coding = None
        # Biblioteca de conocimiento del propio agente (LibraryAgentTools); la inyecta el runtime.
        self.library = None
        # Rutinas programadas (RoutineAgentTools); las inyecta el runtime.
        self.routines = None
        # Tareas largas en segundo plano (TaskAgentTools): encargar y consultar; las inyecta el runtime.
        self.tasks = None
        # Herramientas locales del PC del dueno (LocalToolService): web, paginas y archivos; las inyecta el runtime.
        self.local = None
        # Bandeja de aprobaciones: recibe cada accion pendiente que solo se confirma con boton (la inyecta el runtime).
        self.on_pending: Callable[[dict[str, Any]], Any] | None = None

    @staticmethod
    def session_key(company_id: str, agent_id: str, session_id: str) -> str:
        return f"{company_id}:{agent_id}:{session_id}"

    def tools_for(self, agent: Any, channel: str | None = None) -> list[AgentTool]:
        if channel == MCP_CHANNEL:
            # Preguntas de developers por el MCP de la biblioteca: solo consultar conocimiento. Nunca conectores
            # (correo, calendario...), memoria del dueno, codigo en su PC ni escrituras.
            return [tool for tool in self.library_tools(agent, channel) if tool.side_effect == "read"]
        try:
            tools = self.toolkit.resolve(agent)
        except Exception as exc:  # noqa: BLE001 - sin herramientas el chat sigue como siempre
            logger.warning("agent_tools_resolve_failed agent_id=%s detail=%s", agent.agent_id, exc)
            tools = []
        tools = tools + self.memory_tools(agent, {tool.name for tool in tools})
        tools = tools + self.skill_tools(agent, {tool.name for tool in tools})
        tools = tools + self.library_tools(agent, channel, {tool.name for tool in tools})
        tools = tools + self.routine_tools(agent, channel, {tool.name for tool in tools})
        tools = tools + self.task_tools(agent, channel, {tool.name for tool in tools})
        tools = tools + self.local_tools(agent, channel, {tool.name for tool in tools})
        tools = tools + self.coding_tools(agent, channel, {tool.name for tool in tools})
        tools = [tool for tool in tools if risk.tier(tool) != risk.NUNCA]  # lista dura: ni se ofrecen
        if channel in {SCHEDULE_CHANNEL, TASK_READ_CHANNEL}:
            # Una rutina corre sin el usuario presente: solo lee. Impuesto aqui, no en el prompt.
            tools = [tool for tool in tools if tool.side_effect == "read"]
        elif channel in {PROPOSE_CHANNEL, TASK_CHANNEL}:
            # Puede proponer escrituras (quedan pendientes en la bandeja), salvo las que una rutina nunca propone.
            tools = [tool for tool in tools if tool.side_effect == "read" or risk.allowed_in_routine(tool)]
        return tools

    def local_tools(self, agent: Any, channel: str | None, taken: set[str] | None = None) -> list[AgentTool]:
        """Manos en el PC del dueno (etapa 3): solo con un runner en linea y solo en sus canales y rutinas."""
        if self.local is None:
            return []
        try:
            defs = self.local.tool_defs(agent, channel)
        except Exception as exc:  # noqa: BLE001
            logger.warning("local_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="local", label=item["label"], description=item["description"],
                          side_effect=item["side_effect"], params=item["params"], key=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def routine_tools(self, agent: Any, channel: str | None, taken: set[str] | None = None) -> list[AgentTool]:
        """Programar y consultar rutinas: solo en canales del dueno (voice/internal; channel=None = confirmacion)."""
        if self.routines is None:
            return []
        try:
            defs = self.routines.tool_defs(agent, channel)
        except Exception as exc:  # noqa: BLE001
            logger.warning("routine_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="routines", label=item["label"], description=item["description"],
                          side_effect=item["side_effect"], params=item["params"], key=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def task_tools(self, agent: Any, channel: str | None, taken: set[str] | None = None) -> list[AgentTool]:
        """Encargar y consultar tareas largas: solo en canales del dueno (voice/internal; channel=None = confirmacion)."""
        if self.tasks is None:
            return []
        try:
            defs = self.tasks.tool_defs(agent, channel)
        except Exception as exc:  # noqa: BLE001
            logger.warning("task_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="tasks", label=item["label"], description=item["description"],
                          side_effect=item["side_effect"], params=item["params"], key=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def library_tools(self, agent: Any, channel: str | None, taken: set[str] | None = None) -> list[AgentTool]:
        """Biblioteca del agente: buscar y leer en todo canal; guardar solo en canales del dueno (channel=None = confirmacion)."""
        if self.library is None:
            return []
        try:
            defs = self.library.tool_defs(agent, channel)
        except Exception as exc:  # noqa: BLE001 - sin biblioteca el chat sigue como siempre
            logger.warning("library_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="library", label=item["label"], description=item["description"],
                          side_effect=item["side_effect"], params=item["params"], key=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def coding_tools(self, agent: Any, channel: str | None, taken: set[str] | None = None) -> list[AgentTool]:
        """Fase 26: tareas de codigo. Solo canales del dueno (voice/internal); channel=None = confirmacion de algo ya creado."""
        if self.coding is None:
            return []
        try:
            defs = self.coding.tool_defs(agent, channel)
        except Exception as exc:  # noqa: BLE001
            logger.warning("coding_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="coding", label=item["label"], description=item["description"],
                          side_effect=item["side_effect"], params=item["params"], key=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def skill_tools(self, agent: Any, taken: set[str] | None = None) -> list[AgentTool]:
        """Fase 24: skills habilitadas en el agente. Siempre de lectura: generan contenido, no tocan sistemas externos."""
        if self.skills is None:
            return []
        try:
            config = self.toolkit.config(agent)
            defs = self.skills.tool_defs(agent, config.get("skills") or [])
        except Exception as exc:  # noqa: BLE001 - sin skills el chat sigue como siempre
            logger.warning("skill_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        limits = config.get("limits", {})
        output = config.get("output", {})
        return [AgentTool(name=item["name"], kind="skill", label=item["label"], description=item["description"], side_effect="read",
                          params=item["params"], key=item["key"], limits=limits.get(item["key"], {}), output=output.get(item["key"], {}),
                          node_type=item["key"])
                for item in defs if item["name"] not in (taken or set())]

    def memory_tools(self, agent: Any, taken: set[str] | None = None) -> list[AgentTool]:
        """Fase 21: memoria de la persona (solo su sujeto). No son acciones de conector: sin flujo enlazado, pero con limites."""
        if self.memory is None:
            return []
        try:
            defs = self.memory.tool_defs(agent)
            limits = self.toolkit.config(agent).get("limits", {}) if defs else {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("memory_tools_failed agent_id=%s detail=%s", agent.agent_id, exc)
            return []
        return [AgentTool(name=item["name"], kind="memory", label=item["label"], description=item["description"], side_effect=item["side_effect"],
                          params=item["params"], key=item["key"], limits=limits.get(item["key"], {}))
                for item in defs if item["name"] not in (taken or set())]

    def create_memory_forget(self, agent: Any, session_id: str, *, memory_ids: list[str], query: str, preview: str) -> dict[str, Any]:
        """Comando 'olvida X': accion pendiente deterministica (sin LLM) que se confirma con la misma tarjeta."""
        tool = next((tool for tool in self.memory_tools(agent) if tool.key == "memory.forget"), None)
        name = tool.name if tool else "memory_forget"
        action = {
            "action_id": f"act_{uuid.uuid4().hex[:20]}",
            "session_key": self.session_key(agent.company_id, agent.agent_id, session_id),
            "agent_id": agent.agent_id, "company_id": agent.company_id, "org_id": agent.org_id, "session_id": session_id,
            "tool": name, "tool_label": "Olvidar recuerdos", "args": {"query": query, "memory_ids": memory_ids}, "editable_fields": [],
            "preview": preview, "tool_call_id": f"mem_{uuid.uuid4().hex[:12]}", "remaining_calls": [], "messages": [], "step": 0,
            "system": "", "displays": [], "executed": [], "deterministic": True, "status": "pending",
            "created_at": self.clock(), "expires_at": self.clock() + PENDING_TTL_SECONDS,
        }
        self.pending.put(action)
        return action

    # ---------------------------------------------------------------- loop
    def run(self, *, agent: Any, client: ToolLlmClient, system: str, messages: list[dict[str, Any]], session_id: str,
            tools: list[AgentTool], start_step: int = 0, executed: list[dict[str, Any]] | None = None,
            displays: list[dict[str, Any]] | None = None, taint: injection.TaintTracker | None = None) -> ToolTurnResult:
        executed = executed if executed is not None else []
        displays = displays if displays is not None else []
        if taint is None:
            # Procedencia del turno: lo que escribio el usuario y el conocimiento recuperado (contenido externo).
            taint = injection.TaintTracker()
            for text in injection.user_texts(messages):
                taint.add_user_text(text)
            for segment in injection.extract_wrapped(system):
                if taint.add_external("conocimiento", segment):
                    self._report_injection(agent, session_id, "conocimiento", taint.suspicious[-1]["findings"])
        by_name = {tool.name: tool for tool in tools}
        step = start_step
        rerouted = False
        # Tareas largas (etapa 4): mas pasos, presupuesto y plazo propios; un chat normal no abre limites.
        limits = current_limits()
        while True:
            allow = limits.allow_more(step) if limits is not None else step < MAX_TOOL_STEPS
            hint = intent_tool(messages, by_name) if allow and step == start_step and not executed else None
            if hint and getattr(client, "supports_forced_tool", False):
                # Pedido obvio (revisar el correo, poner musica) y la herramienta esta: un modelo chico a veces responde
                # "no tengo acceso" sin intentarlo. Solo en el primer paso; despues decide el modelo.
                turn = client.complete(system, messages, tools, allow_tools=allow, force_tool=hint)
            else:
                turn = client.complete(system, messages, tools, allow_tools=allow)
            if limits is not None:
                limits.measure(current_turn(), step)
            if turn.stop_reason in {"max_tokens", "refusal"}:
                logger.warning("agent_tool_turn_stopped agent_id=%s reason=%s step=%s", agent.agent_id, turn.stop_reason, step)
            if not turn.tool_calls or not allow:
                answer = turn.text.strip() or "No pude completar la solicitud con las herramientas disponibles."
                if allow and not rerouted and not executed and tools and capabilities.gave_up(answer) and capabilities.capability_prompt(tools):
                    # Se rindio sin intentar nada: una segunda pasada busca otra via (y la propone, no la ejecuta).
                    rerouted = True
                    system = system + capabilities.REROUTE_NOTE
                    logger.info("agent_tool_reroute agent_id=%s session_id=%s", getattr(agent, "agent_id", ""), session_id)
                    continue
                if rerouted and not executed and capabilities.proposes_route(answer):
                    executed.append({"name": capabilities.PROPOSED_ROUTE, "label": "Propuso otra via", "side_effect": "read",
                                     "status": "proposed", "duration_ms": 0})
                return ToolTurnResult(answer=answer, tool_calls=executed, display_blocks=displays)
            messages.append({"role": "assistant", "content": turn.text, "tool_calls": turn.tool_calls})
            for index, call in enumerate(turn.tool_calls):
                tool = by_name.get(str(call.get("name")))
                if tool is None:
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": "Error: herramienta no habilitada para este agente.", "is_error": True})
                    executed.append({"name": call.get("name"), "status": "rejected", "duration_ms": 0, "error": "no habilitada"})
                    continue
                try:
                    args = validate_args(tool.params, call.get("args") or {})
                except ToolArgsError as exc:
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": f"Error: {exc}", "is_error": True})
                    executed.append({"name": tool.name, "status": "invalid_args", "duration_ms": 0, "error": str(exc)})
                    continue
                if tool.side_effect == "write":
                    # Los limites se revisan ANTES de pedir confirmacion (y otra vez al ejecutar).
                    refusal = self._limit_refusal(agent, tool, args, session_id)
                    if refusal:
                        messages.append({"role": "tool", "tool_call_id": call["id"], "content": self._refuse(agent, tool, session_id, refusal, executed)})
                        continue
                    action = self._create_pending(agent, session_id, tool, args, call["id"], messages, turn.tool_calls[index + 1:], step, executed, system, displays,
                                                  taint=taint)
                    lead = turn.text.strip()
                    answer = (lead + "\n\n" if lead else "") + "Antes de ejecutar necesito tu confirmacion:\n" + action["preview"]
                    return ToolTurnResult(answer=answer, tool_calls=executed, pending_action=self.public_action(action), display_blocks=displays)
                content = self._guard_output(agent, session_id, tool, self._execute(agent, tool, args, session_id, executed, displays, tools), taint)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": content,
                                 **({"is_error": True} if executed and executed[-1].get("status") in {"error", "limited"} else {})})
            step += 1

    def _guard_output(self, agent: Any, session_id: str, tool: AgentTool, content: str, taint: injection.TaintTracker) -> str:
        """Resultado de herramienta = contenido externo: se marca, se revisa y se recuerda su procedencia."""
        findings = taint.add_external(tool.label or tool.name, content)
        if findings:
            self._report_injection(agent, session_id, tool.name, findings)
        return injection.guard_tool_output(tool.name, content, findings)

    @staticmethod
    def _report_injection(agent: Any, session_id: str, source: str, findings: list[str]) -> None:
        logger.warning("prompt_injection_suspected agent_id=%s company_id=%s session_id=%s source=%s findings=%s",
                       getattr(agent, "agent_id", ""), getattr(agent, "company_id", ""), session_id, source, ",".join(findings))
        from clasificacion_langchain.operations.alerts import record_event

        record_event("prompt_injection_suspected", f"{getattr(agent, 'agent_id', '')} ({getattr(agent, 'company_id', '')}) {source}: {', '.join(findings)}")

    def _limit_refusal(self, agent: Any, tool: AgentTool, args: dict[str, Any], session_id: str) -> str | None:
        if self.usage is None or not tool.limits:
            return None
        return check_limits(usage=self.usage, agent_id=agent.agent_id, key=tool.key or tool.name, name=tool.name, args=args,
                            limits=tool.limits, session_id=session_id, now=self.clock())

    def _refuse(self, agent: Any, tool: AgentTool, session_id: str, reason: str, executed: list[dict[str, Any]]) -> str:
        record_tool_call(name=tool.name, duration_ms=0, ok=False, error=reason)
        if self.usage is not None:
            self.usage.record_block(agent_id=agent.agent_id, company_id=agent.company_id, tool_key=tool.key or tool.name, session_id=session_id, reason=reason)
        logger.info("agent_tool_limited agent_id=%s tool=%s reason=%s", agent.agent_id, tool.name, reason)
        executed.append({"name": tool.name, "label": tool.label, "side_effect": tool.side_effect, "status": "limited", "duration_ms": 0, "error": reason})
        return f"Rechazado por limite: {reason}. Informa al usuario; no reintentes."

    def _execute(self, agent: Any, tool: AgentTool, args: dict[str, Any], session_id: str, executed: list[dict[str, Any]],
                 displays: list[dict[str, Any]] | None = None, tools: list[AgentTool] | None = None, raw: bool = False) -> str:
        refusal = self._limit_refusal(agent, tool, args, session_id)
        if refusal:
            return self._refuse(agent, tool, session_id, refusal, executed)
        paged = tool.node_type in PAGED_TYPES
        offset = 0
        if paged:
            # Paginacion del lado del servidor: el LLM solo pide "pagina_siguiente"; consulta y token salen del contexto guardado.
            wants_next = bool(args.pop("pagina_siguiente", False))
            args.pop("page_token", None)
            if wants_next:
                cursor = self.usage.get_cursor(agent.agent_id, session_id, tool.key or tool.name) if self.usage is not None else None
                if not cursor or not cursor.get("next_token"):
                    executed.append({"name": tool.name, "label": tool.label, "side_effect": tool.side_effect, "status": "error", "duration_ms": 0,
                                     "error": "sin pagina siguiente"})
                    return "No hay una pagina siguiente de la ultima busqueda en esta conversacion: ya se mostraron todos los resultados. Informalo al usuario."
                args = {**cursor["args"], "page_token": cursor["next_token"]}
                offset = int(cursor.get("shown") or 0)
        args = cap_results(args, tool.params, tool.limits)
        started = time.perf_counter()
        if tool.kind == "memory":
            try:
                result = self.memory.execute_tool(agent, tool.key, args, session_id) if self.memory is not None else {"ok": False, "error": "Memoria no disponible"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "coding":
            try:
                result = self.coding.execute_tool(agent, tool.key, args, session_id) if self.coding is not None else {"ok": False, "error": "Tareas de codigo no disponibles"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "local":
            try:
                result = self.local.execute_tool(agent, tool.key, args, session_id) if self.local is not None else {"ok": False, "error": "Herramientas locales no disponibles"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "routines":
            try:
                result = self.routines.execute_tool(agent, tool.key, args, session_id) if self.routines is not None else {"ok": False, "error": "Rutinas no disponibles"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "tasks":
            try:
                result = self.tasks.execute_tool(agent, tool.key, args, session_id) if self.tasks is not None else {"ok": False, "error": "Tareas no disponibles"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "library":
            try:
                result = self.library.execute_tool(agent, tool.key, args, session_id) if self.library is not None else {"ok": False, "error": "Biblioteca no disponible"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif tool.kind == "skill":
            try:
                skill_key = tool.key.split(":", 1)[1]
                result = self.skills.execute_tool(agent, skill_key, args, session_id) if self.skills is not None else {"ok": False, "error": "Skills no disponibles"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        elif self.executor is None:
            result = {"ok": False, "error": "Ejecutor de herramientas no disponible"}
        else:
            try:
                result = self.executor(agent, tool, args, session_id)
            except Exception as exc:  # noqa: BLE001 - el error vuelve al LLM como resultado
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        duration = int((time.perf_counter() - started) * 1000)
        ok = bool(result.get("ok"))
        if self.usage is not None:
            self.usage.increment(agent.agent_id, tool.key or tool.name, session_id, now=self.clock())
        record_tool_call(name=tool.name, duration_ms=duration, ok=ok, error=result.get("error"))
        if ok:
            # Fase 23: libro de uso (herramienta de lectura / escritura ejecutada con exito).
            from clasificacion_langchain.usage import record as record_usage

            record_usage(company_id=str(getattr(agent, "company_id", "") or ""), org_id=str(getattr(agent, "org_id", "") or ""),
                         agent_id=str(getattr(agent, "agent_id", "") or "") or None,
                         event_type="tool_write" if tool.side_effect == "write" else "tool_read",
                         idempotency_key=f"tool:{result.get('execution_id')}" if result.get("execution_id") else None,
                         meta={"tool": tool.key or tool.name, "kind": tool.kind, "duration_ms": duration})
        executed.append({"name": tool.name, "label": tool.label, "side_effect": tool.side_effect, "status": "ok" if ok else "error",
                         "duration_ms": duration, "error": result.get("error"), "execution_id": result.get("execution_id")})
        if not ok:
            return "Error al ejecutar la herramienta: " + str(result.get("error") or "desconocido")
        output = result.get("output")
        mode = (tool.output or {}).get("mode") or "cards"
        max_items = int((tool.output or {}).get("max_items") or 10)
        block = normalize_display(tool.node_type or tool.action or tool.key, output, offset=offset,
                                  max_items=max_items if mode == "cards" else None, now=datetime.now(timezone.utc))
        if paged and isinstance(output, dict) and self.usage is not None:
            shown_now = len(block.get("items") or []) if block else int(output.get("count") or 0)
            base = {k: v for k, v in args.items() if k != "page_token"}
            self.usage.save_cursor(agent.agent_id, session_id, tool.key or tool.name, base, output.get("next_page_token"), offset + shown_now)
        if block is None or mode == "free" or raw:
            # raw: quien llama no tiene pantalla (Claude Code por MCP en una tarea): recibe los datos, no tarjetas.
            return _truncate(_with_totals(output))
        if mode == "template":
            text = render_template(block, tool.output.get("template"), int(tool.output.get("max_items") or 5))
            return _truncate({"texto_sugerido": text, "encabezado": block.get("summary_label"),
                              "instruccion": "Usa este texto tal cual para presentar los resultados (puedes anteponer el encabezado). No afirmes otro total.",
                              "datos": _with_totals(output)})
        if block.get("type") == "email_list":
            block["actions"] = _email_actions(tools or [])
        if displays is not None:
            displays.append({**block, "tool": tool.name})
        view = summary_for_llm(block)
        if view:
            return _truncate(view)
        shown = len(block.get("items") or []) if isinstance(block.get("items"), list) else 1
        return _truncate({"mostrado_al_usuario": f"Se mostraron {shown} tarjeta(s) con estos datos. No repitas su contenido; agrega solo un comentario breve.",
                          "datos": output})

    # ------------------------------------------------------- llamadas externas
    def call_for_task(self, *, agent: Any, channel: str, name: str, args: Any, session_id: str,
                      taint: injection.TaintTracker) -> dict[str, Any]:
        """Una herramienta pedida por Claude Code en el PC durante una tarea (por MCP), con las mismas guardas del chat.

        Solo las herramientas del canal de la tarea (``task`` / ``task_read``). Una lectura se ejecuta y vuelve marcada como
        datos; una escritura nunca se ejecuta: queda como accion pendiente deterministica (se aprueba con boton en la bandeja,
        sin volver a llamar a un LLM). Devuelve ``{"content", "is_error"}`` o ``{"pending": accion}``."""
        tools = self.tools_for(agent, channel)
        tool = next((item for item in tools if item.name == name), None)
        if tool is None:
            return {"content": f"La herramienta {name} no esta disponible en esta tarea.", "is_error": True}
        try:
            clean = validate_args(tool.params, args if isinstance(args, dict) else {})
        except ToolArgsError as exc:
            return {"content": f"Argumentos invalidos: {exc}", "is_error": True}
        executed: list[dict[str, Any]] = []
        if tool.side_effect == "write":
            refusal = self._limit_refusal(agent, tool, clean, session_id)
            if refusal:
                return {"content": self._refuse(agent, tool, session_id, refusal, executed), "is_error": True}
            action = self._create_pending(agent, session_id, tool, clean, f"mcp_{uuid.uuid4().hex[:12]}", [], [], 0, executed,
                                          taint=taint)
            action["deterministic"] = True  # al aprobarla solo se ejecuta la herramienta: no hay conversacion que seguir
            self.pending.put(action)
            return {"pending": self.public_action(action)}
        content = self._guard_output(agent, session_id, tool, self._execute(agent, tool, clean, session_id, executed, None, tools, raw=True), taint)
        return {"content": content, "is_error": bool(executed and executed[-1].get("status") in {"error", "limited"})}

    # ------------------------------------------------------------- pending
    def _create_pending(self, agent: Any, session_id: str, tool: AgentTool, args: dict[str, Any], call_id: str,
                        messages: list[dict[str, Any]], remaining: list[dict[str, Any]], step: int,
                        executed: list[dict[str, Any]], system: str = "", displays: list[dict[str, Any]] | None = None,
                        taint: injection.TaintTracker | None = None) -> dict[str, Any]:
        reasons = taint.assess(args) if taint is not None else []
        preview = _preview(tool, args)
        if reasons:
            preview = "⚠ Revisa antes de confirmar: " + " ".join(reasons) + "\n" + preview
            logger.warning("agent_action_risky agent_id=%s tool=%s reasons=%s", agent.agent_id, tool.name, " | ".join(reasons))
        if risk.tier(tool) == risk.BOTON:
            reasons = [*reasons, risk.BUTTON_REASON]
        action = {
            "action_id": f"act_{uuid.uuid4().hex[:20]}",
            "session_key": self.session_key(agent.company_id, agent.agent_id, session_id),
            "agent_id": agent.agent_id,
            "company_id": agent.company_id,
            "org_id": agent.org_id,
            "session_id": session_id,
            "tool": tool.name,
            "tool_label": tool.label,
            "args": args,
            "editable_fields": [name for name in tool.editable_fields() if name in args or name in {p["name"] for p in tool.params if p.get("required")}],
            "preview": preview,
            "risk": reasons,
            "risk_tier": risk.tier(tool),
            "taint": taint.to_dict() if taint is not None else None,
            "tool_call_id": call_id,
            "remaining_calls": remaining,
            "messages": messages,
            "step": step,
            "system": system,
            "displays": list(displays or []),
            "executed": list(executed),
            "status": "pending",
            "created_at": self.clock(),
            "expires_at": self.clock() + PENDING_TTL_SECONDS,
        }
        self.pending.put(action)
        executed.append({"name": tool.name, "label": tool.label, "side_effect": "write", "status": "pending_confirmation", "duration_ms": 0})
        if reasons and self.on_pending is not None:
            try:
                self.on_pending(action)
            except Exception as exc:  # noqa: BLE001 - la bandeja es un aviso extra; la accion sigue pendiente
                logger.warning("agent_pending_inbox_failed agent_id=%s detail=%s", agent.agent_id, exc)
        return action

    @staticmethod
    def public_action(action: dict[str, Any]) -> dict[str, Any]:
        return {
            "action_id": action["action_id"],
            "tool": action["tool"],
            "tool_label": action.get("tool_label"),
            "side_effect": "write",
            "args": action["args"],
            "editable_fields": action.get("editable_fields") or [],
            "preview": action["preview"],
            # Motivos de riesgo (contenido externo sospechoso): no se confirma con un "si" por chat, solo con el boton.
            "risk": list(action.get("risk") or []),
            "expires_at": int(action["expires_at"]),
            "status": action.get("status", "pending"),
        }

    def pending_for_session(self, company_id: str, agent_id: str, session_id: str) -> dict[str, Any] | None:
        action = self.pending.latest_for_session(self.session_key(company_id, agent_id, session_id))
        if action and action.get("expires_at", 0) < self.clock():
            return None
        return action

    def _load(self, agent: Any, action_id: str, session_id: str) -> dict[str, Any]:
        action = self.pending.get(action_id)
        if action is None or action["agent_id"] != agent.agent_id or action["company_id"] != agent.company_id or action["session_id"] != session_id:
            raise ActionError("Accion no encontrada para esta conversacion", 404)
        return action

    def confirm(self, *, agent: Any, action_id: str, session_id: str, client: ToolLlmClient | None, system: str | None = None,
                edits: dict[str, Any] | None = None) -> ToolTurnResult:
        action = self._load(agent, action_id, session_id)
        system = system or action.get("system") or ""
        if action["status"] == "done":
            return ToolTurnResult(answer=action["result"]["answer"], tool_calls=action["result"]["tool_calls"], display_blocks=action["result"].get("display_blocks") or [])
        if action["status"] != "pending":
            raise ActionError({"cancelled": "La accion fue cancelada", "executing": "La accion ya se esta ejecutando",
                               "expired": "La accion expiro"}.get(action["status"], "La accion no esta pendiente"), 409)
        if action["expires_at"] < self.clock():
            self.pending.transition(action_id, "pending", "expired")
            raise ActionError("La accion expiro (10 minutos). Pidela de nuevo al agente.", 410)
        tools = {tool.name: tool for tool in self.tools_for(agent)}
        tool = tools.get(action["tool"])
        if tool is None and action.get("deterministic") and self.memory is not None:
            forced = [item for item in self.memory.tool_defs(agent, force=True) if item["name"] == action["tool"]]
            if forced:
                item = forced[0]
                tool = AgentTool(name=item["name"], kind="memory", label=item["label"], description=item["description"],
                                 side_effect=item["side_effect"], params=item["params"], key=item["key"])
                tools[tool.name] = tool
        if tool is None:
            raise ActionError("La herramienta ya no esta habilitada para este agente", 409)
        if risk.tier(tool) == risk.NUNCA:
            # Lista dura: ninguna aprobacion la habilita (boton, chat ni API).
            self.pending.transition(action_id, "pending", "cancelled")
            logger.warning("agent_action_never_refused agent_id=%s tool=%s", agent.agent_id, tool.name)
            raise ActionError("Esta accion esta prohibida para el agente y no se puede ejecutar", 403)
        args = dict(action["args"])
        if edits:
            for key, value in edits.items():
                if key in action.get("editable_fields", []) and isinstance(value, str):
                    args[key] = value
            try:
                args = validate_args(tool.params, args)
            except ToolArgsError as exc:
                raise ActionError(str(exc), 400) from exc
        # Exactamente una ejecucion: solo quien gana la transicion pending -> executing ejecuta.
        if not self.pending.transition(action_id, "pending", "executing", {"args": args}):
            current = self.pending.get(action_id) or {}
            if current.get("status") == "done":
                return ToolTurnResult(answer=current["result"]["answer"], tool_calls=current["result"]["tool_calls"], display_blocks=current["result"].get("display_blocks") or [])
            raise ActionError("La accion ya fue procesada", 409)
        messages = action["messages"]
        executed: list[dict[str, Any]] = list(action.get("executed") or [])
        executed = [item for item in executed if not (item.get("name") == tool.name and item.get("status") == "pending_confirmation")]
        displays: list[dict[str, Any]] = []
        output = self._execute(agent, tool, args, session_id, executed, displays, list(tools.values()))
        messages.append({"role": "tool", "tool_call_id": action["tool_call_id"],
                         "content": self._guard_output(agent, session_id, tool, output, injection.TaintTracker.from_dict(action.get("taint")))})
        for call in action.get("remaining_calls") or []:
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": "No ejecutado: se esperaba la confirmacion de otra accion. Vuelve a solicitarlo si sigue siendo necesario."})
        if client is None or action.get("deterministic"):
            last = executed[-1]
            summary = next((block.get("summary") for block in reversed(displays) if block.get("type") == "action_result" and block.get("summary")), None)
            answer = (summary or "Listo, ejecute la accion confirmada.") if last.get("status") == "ok" else f"No se pudo ejecutar la accion: {last.get('error')}"
            result = ToolTurnResult(answer=answer, tool_calls=executed, display_blocks=displays)
        else:
            try:
                result = self.run(agent=agent, client=client, system=system, messages=messages, session_id=session_id,
                                  tools=list(tools.values()), start_step=int(action.get("step", 0)) + 1, executed=executed, displays=displays,
                                  taint=injection.TaintTracker.from_dict(action.get("taint")))
            except Exception as exc:  # noqa: BLE001 - la accion ya se ejecuto: se informa igual
                last = executed[-1]
                result = ToolTurnResult(answer=("Listo, ejecute la accion confirmada." if last.get("status") == "ok" else f"No se pudo ejecutar: {last.get('error')}")
                                        + f" (no pude redactar la respuesta final: {exc})", tool_calls=executed, display_blocks=displays)
        self.pending.transition(action_id, "executing", "done", {"result": {"answer": result.answer, "tool_calls": result.tool_calls, "display_blocks": result.display_blocks}})
        return result

    def cancel(self, *, agent: Any, action_id: str, session_id: str, client: ToolLlmClient | None, system: str | None = None) -> ToolTurnResult:
        action = self._load(agent, action_id, session_id)
        system = system or action.get("system") or ""
        if action["status"] == "cancelled":
            return ToolTurnResult(answer=action.get("result", {}).get("answer") or "La accion ya estaba cancelada.", tool_calls=[])
        if not self.pending.transition(action_id, "pending", "cancelled"):
            raise ActionError("La accion ya no esta pendiente", 409)
        messages = action["messages"]
        messages.append({"role": "tool", "tool_call_id": action["tool_call_id"], "content": "El usuario cancelo esta accion; no se ejecuto."})
        for call in action.get("remaining_calls") or []:
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": "No ejecutado (accion cancelada)."})
        answer = "Entendido, cancele la accion. No se realizo ningun cambio."
        if client is not None and not action.get("deterministic"):
            try:
                turn = client.complete(system, messages, self.tools_for(agent), allow_tools=False)
                answer = turn.text.strip() or answer
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent_cancel_llm_failed detail=%s", exc)
        executed = [{"name": action["tool"], "status": "cancelled", "duration_ms": 0}]
        self.pending.transition(action_id, "cancelled", "cancelled", {"result": {"answer": answer, "tool_calls": executed}})
        return ToolTurnResult(answer=answer, tool_calls=executed)


# Pedidos obvios -> herramienta (solo si esta disponible). Nunca para escribir o enviar: esos los decide el modelo y confirma el dueno.
_INTENT_TOOLS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(agenda|calendario|reuni[oó]n(es)?)\b", re.I), "revisar_agenda"),
    (re.compile(r"\b(correos?|mails?|e-?mails?|bandeja|outlook|gmail|inbox)\b", re.I), "revisar_correo"),
    (re.compile(r"\b(archivos?|carpetas?|escritorio|descargas|mis documentos|desktop)\b", re.I), "listar_archivos"),
    (re.compile(r"\b(pon|pone|ponme|ponle|reproduce|reproduceme|toca|tocame)\b.*\b(youtube|canci[oó]n|m[uú]sica|tema|video|cumbia|"
                r"reggaet[oó]n|guaracha|salsa|bachata|rock|pop)\b", re.I), "poner_en_youtube"),
]
# "Armame una rutina que revise mi correo" no es revisar el correo ahora: programar o encargar lo decide el modelo.
_LATER_INTENT = re.compile(r"\b(rutinas?|todos los d[ií]as|cada (d[ií]a|ma[ñn]ana|tarde|noche|lunes|semana|\d+|una|dos|tres)|"
                           r"recu[eé]rd[a-z]*|av[ií]s[a-z]*me|programa[a-z]*|ag[eé]nd(ar|ame|ale|amela|emos)|encarg[a-z]*|tareas?)\b", re.I)
_WRITE_INTENT = re.compile(r"\b(env[ií]a|env[ií][aá]le|manda|m[aá]ndale|escribe|escr[ií]bele|redacta|responde|resp[oó]ndele|reenv[ií]a|borra|elimina)\b", re.I)


# Pedir algo que se repite o para despues ("todos los dias a las 9 revisame la agenda", "recuerdame...") es una rutina, no
# un evento de calendario: se fuerza programar_rutina, que igual pide confirmacion antes de guardarse.
_ROUTINE_INTENT = re.compile(r"\b((arm|cre|program|configur|hac|agreg|dej)[a-z]*\b.{0,40}\brutinas?|todos los d[ií]as|"
                             r"cada (d[ií]a|ma[ñn]ana|tarde|noche|lunes|martes|mi[eé]rcoles|jueves|viernes|semana|\d+ ?(h|horas?|min))|"
                             r"recu[eé]rd[a-z]*me|av[ií]s[a-z]*me)\b", re.I)
_SCREENSHOT_INTENT = re.compile(r"\b(pantallazo|screenshot|captura(s)?( de)?( (la|mi|tu))? ?pantalla|captura)\b", re.I)
_TASK_INTENT = re.compile(r"\b(encarg[a-z]*|tareas?|investig[a-z]*)\b", re.I)
# "¿Que tenia que hacer a las 9?" pregunta por lo programado, no pide programar: una pregunta no fuerza crear nada.
_QUESTION = re.compile(r"\?|^\W*(qu[eé]|cu[aá]l(es)?|cu[aá]ndo|cu[aá]nt[oa]s?|c[oó]mo|d[oó]nde|tengo|ten[ií]a|hay|me (dijiste|recordaste))\b", re.I)


def intent_tool(messages: list[dict[str, Any]], by_name: dict[str, Any]) -> str | None:
    last = next((item for item in reversed(messages) if item.get("role") == "user"), None)
    text = str((last or {}).get("content") or "") if isinstance((last or {}).get("content"), str) else ""
    if not text:
        return None
    if ("programar_rutina" in by_name and _ROUTINE_INTENT.search(text) and not _TASK_INTENT.search(text)
            and not _QUESTION.search(text)):
        return "programar_rutina"
    if "captura_de_pantalla" in by_name and _SCREENSHOT_INTENT.search(text) and not _LATER_INTENT.search(text):
        # Igual pide confirmacion antes de capturar; "manda un pantallazo" no es enviar un mensaje a terceros.
        return "captura_de_pantalla"
    if _WRITE_INTENT.search(text) or _LATER_INTENT.search(text):
        return None
    for pattern, name in _INTENT_TOOLS:
        if name in by_name and pattern.search(text):
            return name
    return None


def build_system_prompt(*, objective: str | None, tone: str | None, system_rules: str | None, context_block: str, tools: list[AgentTool]) -> str:
    writes = [tool.name for tool in tools if tool.side_effect == "write"]
    limits = current_limits()
    max_steps = limits.max_steps if limits is not None else MAX_TOOL_STEPS
    return (
        "Eres un asistente empresarial. Responde SIEMPRE en espanol, claro y breve.\n"
        + injection.SYSTEM_RULE
        + f"Objetivo del agente: {objective or 'Resolver consultas de negocio con precision'}.\n"
        f"Tono: {tone or 'profesional y cercano'}.\n"
        f"Reglas del rol: {system_rules or 'Sin reglas adicionales.'}\n"
        "Usa las herramientas solo cuando sean necesarias para cumplir la solicitud; no inventes datos que una herramienta debe obtener.\n"
        f"En cada mensaje puedes hacer como maximo {max_steps} rondas de llamadas a herramientas; despues debes responder con lo que tengas.\n"
        + (f"Las herramientas {', '.join(writes)} modifican datos: el sistema pedira confirmacion al usuario antes de ejecutarlas.\n" if writes else "")
        + "Cuando un resultado diga que ya se mostraron tarjetas al usuario, no repitas esos datos: agrega solo un comentario breve (1-2 oraciones, sin listas ni negritas).\n"
        + "Nunca afirmes un total o una cantidad que la herramienta no devolvio: usa los campos total / total_exacto / total_texto / hay_mas; "
          "si el total no es exacto di 'aprox.' o '~'; si no hay total, di solo cuantos muestras y si hay mas.\n"
        + "Si el usuario pide ver mas o los siguientes resultados, llama la misma herramienta con pagina_siguiente=true.\n"
        + "Si la respuesta usa el conocimiento recuperado, basate solo en el.\n"
        + "Cada fragmento o entrada es un documento distinto: usa solo los que tratan lo que se pregunta (mira su titulo) e "
          "ignora los demas aunque aparezcan. Nunca mezcles en una respuesta datos de documentos de temas o clientes distintos. "
          "Si ninguno trata lo que se pregunta, dilo en vez de describir otro documento. Si un fragmento solo trae el encabezado "
          "o el resumen y necesitas el detalle, leelo con la herramienta de lectura antes de decir que no hay informacion.\n"
        + capabilities.capability_prompt(tools)
        + "Conocimiento recuperado:\n"
        + (injection.wrap("conocimiento", context_block, injection.scan(context_block)) if context_block else "(sin contexto relevante)")
    )
