"""
Motor de ejecucion de flujos (orden topologico, trazas por nodo, depuracion
paso a paso).

El motor no conoce la base de datos del catalogo: recibe el grafo y las
definiciones publicadas de skills en el payload, y delega en ``FlowServices``
las llamadas reales (agente RAG en proceso, HTTP, LLM).
"""

from __future__ import annotations

import concurrent.futures
import copy
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from .graph import TRIGGER_TYPES, FlowGraph, FlowNode, parse_graph
from .connector_nodes import CONNECTOR_EXECUTORS
from .workspace_nodes import WORKSPACE_EXECUTORS
from .nodes import NODE_EXECUTORS, NodeBlocked, NodeContext, NodeError, NodeResult, control_status_from_output
from .templating import TemplateError, TemplateScope, render_value

DEFAULT_TIMEOUT_MS = 30_000
MAX_TIMEOUT_MS = 120_000
MAX_RETRIES = 5
DEFAULT_BACKOFF_MS = 500
MAX_BACKOFF_MS = 10_000

NODE_EXECUTORS.update(CONNECTOR_EXECUTORS)
NODE_EXECUTORS.update(WORKSPACE_EXECUTORS)


def _run_trigger_memory_due(ctx: NodeContext) -> NodeResult:
    """Fase 21: la entrada es la memoria que vence (memory, subject, due_at, due_label); se entrega tal cual."""
    payload = ctx.execution.get("input") if isinstance(ctx.execution.get("input"), dict) else {}
    if not isinstance(payload.get("memory"), dict):
        raise NodeError("La entrada no trae una memoria: en produccion la entrega el programador de recordatorios", retryable=False)
    return NodeResult(output=payload)


NODE_EXECUTORS["trigger.memory_due"] = _run_trigger_memory_due


def _run_commerce_stage(ctx: NodeContext) -> NodeResult:
    """Fase 22: la etapa del flujo de compra es configuracion del motor de checkout; en una ejecucion manual
    solo informa su configuracion (el motor real corre en el chat y deja su traza con origin=commerce)."""
    config = {key: value for key, value in ctx.config.items() if key not in {"timeout_ms", "retries"}}
    return NodeResult(output={"stage": config.get("stage"), "enabled": bool(config.get("enabled", True)), "config": config})


NODE_EXECUTORS["commerce.stage"] = _run_commerce_stage

AgentRunner = Callable[..., dict[str, Any]]
LlmRunner = Callable[[str], dict[str, Any]]


@dataclass
class FlowServices:
    """Dependencias externas reales inyectadas por la capa API (o por los tests)."""

    company_id: str
    org_id: str
    user_id: str
    agent_runner: AgentRunner | None = None
    llm_runner: LlmRunner | None = None
    skills: dict[str, dict[str, Any]] = field(default_factory=dict)
    http_transport: Any = None  # httpx.BaseTransport opcional (tests)
    # ConnectionService (Gmail/Slack por tenant). Opcional para no romper a quien no lo use.
    connections: Any = None


@dataclass
class RunOptions:
    stop_after_node_id: str | None = None
    pinned_outputs: dict[str, Any] = field(default_factory=dict)
    # Disparador que inicia la ejecucion (eventos Gmail/Slack): los demas disparadores se omiten.
    entry_node_id: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> "RunOptions":
        payload = payload or {}
        stop_after = payload.get("stop_after_node_id")
        pinned = payload.get("pinned_outputs")
        entry = payload.get("entry_node_id")
        return cls(
            stop_after_node_id=stop_after.strip() if isinstance(stop_after, str) and stop_after.strip() else None,
            pinned_outputs=dict(pinned) if isinstance(pinned, dict) else {},
            entry_node_id=entry.strip() if isinstance(entry, str) and entry.strip() else None,
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _int_option(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _run_with_timeout(func: Callable[[], Any], timeout_s: float) -> Any:
    """Ejecuta ``func`` en un hilo daemon y espera como maximo ``timeout_s``."""
    result: dict[str, Any] = {}
    done = threading.Event()

    def target() -> None:
        try:
            result["value"] = func()
        except BaseException as exc:  # noqa: BLE001 - se re-lanza en el hilo llamador
            result["error"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=target, name="flow-node", daemon=True)
    worker.start()
    if not done.wait(timeout_s):
        raise concurrent.futures.TimeoutError()
    if "error" in result:
        raise result["error"]
    return result.get("value")


class FlowEngine:
    def __init__(self, services: FlowServices, sleep: Callable[[float], None] = time.sleep) -> None:
        self.services = services
        self._sleep = sleep

    # ------------------------------------------------------------------ API
    def run(
        self,
        graph_payload: Any,
        execution_input: dict[str, Any] | None,
        options: RunOptions | None = None,
        execution_id: str | None = None,
    ) -> dict[str, Any]:
        graph = parse_graph(graph_payload)
        return self._run_graph(graph, execution_input or {}, options or RunOptions(), execution_id)

    # ------------------------------------------------------------ internals
    def _run_graph(
        self,
        graph: FlowGraph,
        execution_input: dict[str, Any],
        options: RunOptions,
        execution_id: str | None,
    ) -> dict[str, Any]:
        execution_id = execution_id or f"fx_{uuid.uuid4().hex[:16]}"
        started = time.perf_counter()
        started_at = _now_iso()
        if options.stop_after_node_id and options.stop_after_node_id not in {node.id for node in graph.nodes}:
            raise ValueError(f"stop_after_node_id '{options.stop_after_node_id}' no existe en el grafo")

        results: dict[str, dict[str, Any]] = {}  # node_id -> {"status", "output", "branch"}
        nodes_by_key: dict[str, dict[str, Any]] = {}
        trace: list[dict[str, Any]] = []
        execution_scope = {"id": execution_id, "input": execution_input}
        final_status = "completed"
        final_output: Any = None
        end_output: Any = None
        last_ok_output: Any = None
        stop_reason: str | None = None
        paused = False
        reached_stop = False
        pending: list[str] = []

        for node_id in graph.order:
            node = graph.node(node_id)
            if stop_reason is not None:
                trace.append(self._skipped_entry(node, stop_reason))
                continue
            if paused:
                pending.append(node_id)
                continue
            if options.entry_node_id and node.type in TRIGGER_TYPES and node.id != options.entry_node_id:
                trace.append(self._skipped_entry(node, "Este disparador no inicio la ejecucion"))
                continue

            activation = self._activation_input(graph, node, results, execution_input)
            if activation is _NOT_ACTIVE:
                trace.append(self._skipped_entry(node, "Rama no tomada o nodo previo sin salida valida"))
                if options.stop_after_node_id == node_id:
                    reached_stop = True
                continue

            entry = self._execute_node(
                node,
                activation,
                nodes_by_key,
                execution_scope,
                options.pinned_outputs,
            )
            trace.append(entry)
            status = entry["status"]
            results[node_id] = {"status": status, "output": entry.get("output"), "branch": entry.get("branch")}
            if status in {"ok", "blocked"}:
                record = {"output": entry.get("output"), "status": status}
                nodes_by_key[node.id] = record
                nodes_by_key[node.name] = record
            if status == "ok":
                last_ok_output = entry.get("output")
                if node.type == "logic.end":
                    end_output = entry.get("output")
            if status == "error":
                final_status = "failed"
            elif status == "blocked" and final_status == "completed":
                final_status = "blocked"
            elif status == "ok" and node.type == "logic.handoff":
                final_status = "handoff"
                final_output = entry.get("output")
                stop_reason = f"Flujo detenido: derivado a humano en '{node.name}'"

            if options.stop_after_node_id:
                is_target = options.stop_after_node_id == node_id
                if is_target:
                    reached_stop = True
                # Se pausa tras el nodo objetivo; si el objetivo quedo omitido, tras el
                # siguiente nodo realmente ejecutado (los omitidos no consumen un paso).
                if reached_stop and stop_reason is None and (is_target or not entry.get("pinned")):
                    paused = True

        if paused and pending:
            final_status = "paused"
        if final_output is None:
            final_output = end_output if end_output is not None else last_ok_output
        failed_entry = next((item for item in trace if item["status"] == "error"), None)
        blocked_entry = next((item for item in trace if item["status"] == "blocked"), None)
        error_text = None
        if final_status == "failed" and failed_entry is not None:
            error_text = f"{failed_entry['name']}: {failed_entry.get('error')}"
        elif final_status == "blocked" and blocked_entry is not None:
            error_text = f"{blocked_entry['name']}: {blocked_entry.get('error')}"

        return {
            "execution_id": execution_id,
            "status": final_status,
            "started_at": started_at,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "order": list(graph.order),
            "pending_node_ids": pending,
            "trace": trace,
            "output": final_output if isinstance(final_output, dict) else {"value": final_output},
            "error": error_text,
        }

    def _activation_input(
        self,
        graph: FlowGraph,
        node: FlowNode,
        results: dict[str, dict[str, Any]],
        execution_input: dict[str, Any],
    ) -> Any:
        incoming = graph.incoming(node.id)
        if not incoming:
            return execution_input
        for edge in incoming:
            source = results.get(edge.source)
            if source is None or source["status"] != "ok":
                continue
            if edge.source_handle is not None and edge.source_handle != source.get("branch"):
                continue
            return source["output"]
        return _NOT_ACTIVE

    def _skipped_entry(self, node: FlowNode, reason: str) -> dict[str, Any]:
        return {
            "node_id": node.id,
            "name": node.name,
            "type": node.type,
            "status": "skipped",
            "started_at": None,
            "duration_ms": 0,
            "input": None,
            "output": None,
            "error": None,
            "reason": reason,
            "attempts": 0,
        }

    def _execute_node(
        self,
        node: FlowNode,
        activation_input: Any,
        nodes_by_key: dict[str, dict[str, Any]],
        execution_scope: dict[str, Any],
        pinned_outputs: dict[str, Any],
    ) -> dict[str, Any]:
        started_at = _now_iso()
        started = time.perf_counter()
        entry: dict[str, Any] = {
            "node_id": node.id,
            "name": node.name,
            "type": node.type,
            "status": "ok",
            "started_at": started_at,
            "duration_ms": 0,
            "input": None,
            "output": None,
            "error": None,
            "attempts": 0,
        }
        scope = TemplateScope(nodes_by_key=nodes_by_key, current_input=activation_input, execution=execution_scope)
        config = {key: value for key, value in node.config.items() if key not in {"timeout_ms", "retries", "retry_backoff_ms"}}
        try:
            rendered = render_value(copy.deepcopy(config), scope)
        except TemplateError as exc:
            entry.update(status="error", error=f"Variable no valida: {exc}", duration_ms=_elapsed(started))
            return entry
        entry["input"] = {"data": activation_input, "config": rendered}

        if node.id in pinned_outputs:
            output = pinned_outputs[node.id]
            status, branch, error = control_status_from_output(node, output)
            entry.update(status=status, output=output, branch=branch, error=error, pinned=True, duration_ms=0)
            return entry

        executor = NODE_EXECUTORS[node.type]
        timeout_ms = _int_option(node.config.get("timeout_ms"), DEFAULT_TIMEOUT_MS, 100, MAX_TIMEOUT_MS)
        retries = _int_option(node.config.get("retries"), 0, 0, MAX_RETRIES)
        backoff_ms = _int_option(node.config.get("retry_backoff_ms"), DEFAULT_BACKOFF_MS, 0, MAX_BACKOFF_MS)
        context = NodeContext(
            node=node,
            config=rendered,
            input=activation_input,
            execution=execution_scope,
            services=self.services,
            timeout_s=timeout_ms / 1000.0,
        )

        attempt_errors: list[str] = []
        attempts = 0
        while True:
            attempts += 1
            try:
                result = _run_with_timeout(lambda: executor(context), timeout_ms / 1000.0)
                entry.update(status="ok", output=result.output, branch=result.branch, error=None)
                break
            except NodeBlocked as exc:
                entry.update(status="blocked", output=exc.output, error=str(exc))
                break
            except concurrent.futures.TimeoutError:
                message = f"Tiempo de espera agotado ({timeout_ms} ms)"
                attempt_errors.append(message)
                entry.update(status="error", error=message, output=None)
            except NodeError as exc:
                attempt_errors.append(str(exc))
                entry.update(status="error", error=str(exc), output=exc.output)
                if not exc.retryable:
                    break
            except Exception as exc:  # noqa: BLE001 - cualquier fallo real del nodo queda en la traza
                message = f"{type(exc).__name__}: {exc}"
                attempt_errors.append(message)
                entry.update(status="error", error=message, output=None)
            if attempts > retries:
                break
            self._sleep(min(MAX_BACKOFF_MS, backoff_ms * (2 ** (attempts - 1))) / 1000.0)

        entry["attempts"] = attempts
        if attempts > 1:
            entry["attempt_errors"] = attempt_errors
        if entry["status"] == "error" and attempts > 1:
            entry["error"] = f"{entry['error']} (tras {attempts} intentos)"
        entry["duration_ms"] = _elapsed(started)
        return entry


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


class _NotActive:
    pass


_NOT_ACTIVE = _NotActive()


def execute_single_skill(
    services: FlowServices,
    skill_id: str,
    execution_input: dict[str, Any] | None,
    timeout_ms: int | None = None,
    retries: int = 0,
) -> dict[str, Any]:
    """Ejecuta una skill publicada como flujo de un nodo (ruta /runtime/skills/{id}/execute)."""
    definition = services.skills.get(skill_id) or {}
    skill_type = str((definition.get("definition") or {}).get("type") or "http").lower()
    node_type = "skill.prompt" if skill_type == "prompt" else "skill.http"
    params = execution_input or {}
    graph = {
        "nodes": [
            {
                "id": "skill",
                "type": node_type,
                "name": str(definition.get("name") or skill_id),
                "config": {
                    "skill_id": skill_id,
                    "mapping": {key: f"{{{{ $execution.input['{key}'] }}}}" for key in params},
                    **({"timeout_ms": timeout_ms} if timeout_ms else {}),
                    "retries": retries,
                },
            }
        ],
        "edges": [],
    }
    result = FlowEngine(services).run(graph, params)
    node_output = result["trace"][0].get("output") if result["trace"] else None
    if isinstance(node_output, dict):
        result["output"] = node_output
    return result
