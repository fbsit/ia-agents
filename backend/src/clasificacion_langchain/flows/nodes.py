"""Ejecutores por tipo de nodo. Cada ejecutor devuelve solo datos reales."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote

import httpx

from .templating import render_simple_placeholders

if TYPE_CHECKING:  # pragma: no cover
    from .engine import FlowServices
    from .graph import FlowNode


class NodeError(RuntimeError):
    def __init__(self, message: str, output: Any = None, retryable: bool = True) -> None:
        super().__init__(message)
        self.output = output
        self.retryable = retryable


class NodeBlocked(RuntimeError):
    """El guardrail bloqueo la rama: no se reintenta y los nodos siguientes se omiten."""

    def __init__(self, message: str, output: Any) -> None:
        super().__init__(message)
        self.output = output


@dataclass
class NodeResult:
    output: Any
    branch: str | None = None


@dataclass
class NodeContext:
    node: "FlowNode"
    config: dict[str, Any]  # config ya renderizada con variables
    input: Any
    execution: dict[str, Any]
    services: "FlowServices"
    timeout_s: float


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------- triggers
def run_trigger_webhook(ctx: NodeContext) -> NodeResult:
    payload = ctx.execution.get("input")
    return NodeResult(output=payload if isinstance(payload, dict) else {"value": payload})


def run_trigger_chat(ctx: NodeContext) -> NodeResult:
    payload = ctx.execution.get("input") if isinstance(ctx.execution.get("input"), dict) else {}
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        raise NodeError("La entrada no trae 'message' (texto del chat)", retryable=False)
    channel = payload.get("channel") or ctx.config.get("channel") or "flow"
    output: dict[str, Any] = {"message": message.strip(), "channel": str(channel)}
    if payload.get("session_id"):
        output["session_id"] = str(payload["session_id"])
    return NodeResult(output=output)


# ------------------------------------------------------------------- agent
def run_agent_rag(ctx: NodeContext) -> NodeResult:
    runner = ctx.services.agent_runner
    if runner is None:
        raise NodeError("El servicio de agentes no esta disponible en este entorno", retryable=False)
    agent_id = _text(ctx.config.get("agent_id")).strip()
    if not agent_id:
        raise NodeError("Selecciona un agente para este nodo", retryable=False)
    message = _text(ctx.config.get("message")).strip()
    if not message:
        raise NodeError("El mensaje para el agente quedo vacio despues de resolver variables", retryable=False)
    channel = _text(ctx.config.get("channel")).strip()
    if not channel and isinstance(ctx.input, dict):
        channel = _text(ctx.input.get("channel")).strip()
    session_id = _text(ctx.config.get("session_id")).strip()
    if not session_id and isinstance(ctx.input, dict):
        session_id = _text(ctx.input.get("session_id")).strip()
    output = runner(
        agent_id=agent_id,
        message=message,
        channel=channel or "flow",
        session_id=session_id or f"flow-{ctx.execution.get('id')}",
    )
    return NodeResult(output=output)


# ------------------------------------------------------------------ skills
def _skill_definition(ctx: NodeContext) -> tuple[str, dict[str, Any], dict[str, Any]]:
    skill_id = _text(ctx.config.get("skill_id")).strip()
    if not skill_id:
        raise NodeError("Selecciona una skill publicada para este nodo", retryable=False)
    record = ctx.services.skills.get(skill_id)
    if not isinstance(record, dict):
        raise NodeError(
            "La skill no esta publicada o no pertenece a la organizacion (publicala antes de usarla)",
            retryable=False,
        )
    definition = record.get("definition")
    if not isinstance(definition, dict):
        raise NodeError("La definicion publicada de la skill no es un objeto JSON", retryable=False)
    return skill_id, record, definition


def _mapped_params(ctx: NodeContext, definition: dict[str, Any]) -> dict[str, Any]:
    mapping = ctx.config.get("mapping")
    params: dict[str, Any] = {}
    if isinstance(mapping, dict):
        for key, value in mapping.items():
            if value is None or (isinstance(value, str) and value == ""):
                continue
            params[str(key)] = value
    schema = definition.get("input_schema") if isinstance(definition.get("input_schema"), dict) else {}
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    missing = [str(name) for name in required if params.get(str(name)) in (None, "")]
    if missing:
        raise NodeError("Faltan parametros requeridos de la skill: " + ", ".join(missing), retryable=False)
    return params


_PATH_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def run_skill_http(ctx: NodeContext) -> NodeResult:
    _, record, definition = _skill_definition(ctx)
    skill_type = _text(definition.get("type") or "http").lower()
    if skill_type == "prompt":
        return run_skill_prompt(ctx)
    url_template = _text(definition.get("url") or definition.get("endpoint")).strip()
    if not url_template:
        raise NodeError("La skill no declara 'url'", retryable=False)
    method = _text(definition.get("method") or "GET").upper()
    params = _mapped_params(ctx, definition)

    used: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in params:
            raise NodeError(f"Falta el parametro de ruta '{name}'", retryable=False)
        used.add(name)
        return quote(_text(params[name]), safe="")

    url = _PATH_PARAM.sub(replace, url_template)
    remaining = {key: value for key, value in params.items() if key not in used}
    headers = {}
    raw_headers = definition.get("headers")
    if isinstance(raw_headers, dict):
        headers = {str(key): render_simple_placeholders(_text(value), params) for key, value in raw_headers.items()}

    timeout_s = ctx.timeout_s
    definition_timeout = definition.get("timeout_ms")
    if isinstance(definition_timeout, (int, float)) and definition_timeout > 0:
        timeout_s = min(timeout_s, float(definition_timeout) / 1000.0)

    request_kwargs: dict[str, Any] = {"headers": headers}
    if method in {"GET", "DELETE", "HEAD", "OPTIONS"}:
        request_kwargs["params"] = {key: _text(value) for key, value in remaining.items()}
    else:
        request_kwargs["json"] = remaining

    client_kwargs: dict[str, Any] = {"timeout": timeout_s, "follow_redirects": False}
    if ctx.services.http_transport is not None:
        client_kwargs["transport"] = ctx.services.http_transport
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.request(method, url, **request_kwargs)
    except httpx.TimeoutException as exc:
        raise NodeError(f"Tiempo de espera agotado llamando {method} {url}") from exc
    except httpx.HTTPError as exc:
        raise NodeError(f"No se pudo conectar con {method} {url}: {exc}") from exc

    output: dict[str, Any] = {
        "status_code": response.status_code,
        "ok": response.is_success,
        "method": method,
        "url": str(response.request.url),
        "skill": record.get("name"),
        "version": record.get("version"),
    }
    content_type = response.headers.get("content-type", "")
    body_text = response.text
    if "json" in content_type:
        try:
            output["json"] = response.json()
        except ValueError:
            output["text"] = body_text[:20_000]
    else:
        output["text"] = body_text[:20_000]
    if not response.is_success:
        raise NodeError(
            f"HTTP {response.status_code} en {method} {url}",
            output=output,
            retryable=response.status_code >= 500 or response.status_code == 429,
        )
    return NodeResult(output=output)


def run_skill_prompt(ctx: NodeContext) -> NodeResult:
    _, record, definition = _skill_definition(ctx)
    template = _text(definition.get("template") or definition.get("prompt")).strip()
    if not template:
        raise NodeError("La skill prompt no declara 'template'", retryable=False)
    params = _mapped_params(ctx, definition)
    prompt = render_simple_placeholders(template, params)
    runner = ctx.services.llm_runner
    if runner is None:
        raise NodeError("No hay proveedor LLM disponible para ejecutar la skill prompt", retryable=False)
    result = runner(prompt)
    output = {"prompt": prompt, "skill": record.get("name"), "version": record.get("version")}
    output.update(result)
    return NodeResult(output=output)


# ------------------------------------------------------------------- logic
def _to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _loose_equal(left: Any, right: Any) -> bool:
    if left == right:
        return True
    left_number, right_number = _to_number(left), _to_number(right)
    if left_number is not None and right_number is not None:
        return left_number == right_number
    if isinstance(left, bool) or isinstance(right, bool):
        return _text(left).strip().lower() == _text(right).strip().lower()
    return _text(left) == _text(right)


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (str, list, dict, tuple)):
        return len(value) > 0
    return True


def evaluate_condition(left: Any, op: str, right: Any) -> bool:
    if op == "exists":
        return _is_present(left)
    if op == "not_exists":
        return not _is_present(left)
    if op == "==":
        return _loose_equal(left, right)
    if op == "!=":
        return not _loose_equal(left, right)
    if op == "contains":
        if isinstance(left, (list, tuple)):
            return any(_loose_equal(item, right) for item in left)
        if isinstance(left, dict):
            return _text(right) in left
        return _text(right).lower() in _text(left).lower()
    if op in {">", "<", ">=", "<="}:
        left_number, right_number = _to_number(left), _to_number(right)
        if left_number is None or right_number is None:
            raise NodeError(f"El operador '{op}' requiere valores numericos", retryable=False)
        return {
            ">": left_number > right_number,
            "<": left_number < right_number,
            ">=": left_number >= right_number,
            "<=": left_number <= right_number,
        }[op]
    raise NodeError(f"Operador no soportado: '{op}'", retryable=False)


def run_logic_if(ctx: NodeContext) -> NodeResult:
    op = _text(ctx.config.get("op") or "==").strip()
    left = ctx.config.get("left")
    right = ctx.config.get("right")
    result = evaluate_condition(left, op, right)
    branch = "true" if result else "false"
    return NodeResult(output={"result": result, "branch": branch, "left": left, "op": op, "right": right}, branch=branch)


def run_logic_guardrail(ctx: NodeContext) -> NodeResult:
    text = _text(ctx.config.get("text"))
    violations: list[dict[str, str]] = []
    if ctx.config.get("require_non_empty", True) and not text.strip():
        violations.append({"rule": "require_non_empty", "detail": "El texto esta vacio"})
    max_length = _to_number(ctx.config.get("max_length"))
    if max_length is not None and max_length > 0 and len(text) > max_length:
        violations.append({"rule": "max_length", "detail": f"{len(text)} caracteres (maximo {int(max_length)})"})
    terms = ctx.config.get("forbidden_terms")
    if isinstance(terms, str):
        terms = [item for item in re.split(r"[,\n]", terms)]
    if isinstance(terms, list):
        lowered = text.lower()
        hits = [str(term).strip() for term in terms if str(term).strip() and str(term).strip().lower() in lowered]
        if hits:
            violations.append({"rule": "forbidden_terms", "detail": "Terminos prohibidos: " + ", ".join(hits)})
    if ctx.config.get("require_sources"):
        sources = ctx.config.get("sources")
        if not isinstance(sources, list) or len(sources) == 0:
            violations.append({"rule": "require_sources", "detail": "La respuesta no trae fuentes recuperadas"})
    output = {"passed": not violations, "violations": violations, "text": text, "text_length": len(text)}
    if violations:
        raise NodeBlocked("Bloqueado por guardrail: " + "; ".join(item["detail"] for item in violations), output)
    return NodeResult(output=output)


def run_logic_handoff(ctx: NodeContext) -> NodeResult:
    reason = _text(ctx.config.get("reason")).strip() or "Derivado a un agente humano"
    output: dict[str, Any] = {"handoff": True, "reason": reason}
    if isinstance(ctx.input, dict):
        for key in ("message", "answer", "session_id", "channel"):
            if key in ctx.input:
                output[key] = ctx.input[key]
    return NodeResult(output=output)


def run_logic_end(ctx: NodeContext) -> NodeResult:
    response = ctx.config.get("response")
    if response in (None, ""):
        response = ctx.input
    return NodeResult(output=response if isinstance(response, dict) else {"response": response})


NODE_EXECUTORS: dict[str, Callable[[NodeContext], NodeResult]] = {
    "trigger.webhook": run_trigger_webhook,
    "trigger.chat": run_trigger_chat,
    "agent.rag": run_agent_rag,
    "skill.http": run_skill_http,
    "skill.prompt": run_skill_prompt,
    "logic.if": run_logic_if,
    "logic.guardrail": run_logic_guardrail,
    "logic.handoff": run_logic_handoff,
    "logic.end": run_logic_end,
}


def control_status_from_output(node: "FlowNode", output: Any) -> tuple[str, str | None, str | None]:
    """Estado/rama de un nodo cuya salida viene fijada (pinned) de un paso anterior."""
    if node.type == "logic.if":
        branch = output.get("branch") if isinstance(output, dict) else None
        if branch not in {"true", "false"}:
            return "error", None, "La salida fijada de la condicion no trae 'branch'"
        return "ok", branch, None
    if node.type in {"logic.guardrail", "logic.policy"} and isinstance(output, dict) and output.get("passed") is False:
        return "blocked", None, "Bloqueado por guardrail (salida fijada)"
    return "ok", None, None
