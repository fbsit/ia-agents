"""
Captura del uso REAL de LLM y de los tiempos de retrieval durante un turno de chat.

AgentService.chat abre un "turno" (contextvar) y cada llamada a un proveedor
(generacion, clasificador de intenciones, extractores commerce) reporta aca lo
que devolvio el proveedor: modelo efectivamente usado (campo `model` de la
respuesta cuando existe) y tokens del campo `usage`. Si el proveedor no
devuelve usage, los tokens quedan en None: nunca se estiman.

Fuera de un turno (p. ej. scripts) las llamadas se ignoran. El trabajo de un agente fuera del chat
(reindexado, evaluaciones, memoria, artefactos de skills) abre un turno de tipo "spend"
(`usage/budget.py:agent_spend`) para que su gasto cuente en el tope mensual del agente.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass
class LlmCall:
    purpose: str
    provider: str
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    duration_ms: int | None
    ok: bool = True
    error: str | None = None
    # Caché de prompts: tokens de entrada leidos del cache y escritos en el (incluidos en prompt_tokens).
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "cached_tokens": self.cached_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "purpose": self.purpose,
            "provider": self.provider,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "duration_ms": self.duration_ms,
            "ok": self.ok,
            "error": self.error,
        }


@dataclass
class TurnUsage:
    llm_calls: list[LlmCall] = field(default_factory=list)
    retrieval_ms: list[int] = field(default_factory=list)
    # "chat" = turno de chat (telemetria del turno); "spend" = trabajo del agente fuera del chat (tope de gasto).
    kind: str = "chat"

    # ---- agregados que se persisten en la telemetria ----
    def generation_call(self) -> LlmCall | None:
        """Ultima llamada de generacion exitosa (la que produjo la respuesta)."""
        for call in reversed(self.llm_calls):
            if call.ok and call.purpose == "generation":
                return call
        for call in reversed(self.llm_calls):
            if call.ok:
                return call
        return None

    def tokens(self) -> tuple[int | None, int | None]:
        prompt: int | None = None
        completion: int | None = None
        for call in self.llm_calls:
            if call.prompt_tokens is not None:
                prompt = (prompt or 0) + call.prompt_tokens
            if call.completion_tokens is not None:
                completion = (completion or 0) + call.completion_tokens
        return prompt, completion

    def cache_tokens(self) -> tuple[int, int]:
        """(tokens de entrada leidos del cache, escritos en el) del turno."""
        read = sum(int(call.cached_tokens or 0) for call in self.llm_calls)
        write = sum(int(call.cache_write_tokens or 0) for call in self.llm_calls)
        return read, write

    def generation_ms(self) -> int | None:
        values = [c.duration_ms for c in self.llm_calls if c.purpose == "generation" and c.duration_ms is not None]
        return sum(values) if values else None

    def total_retrieval_ms(self) -> int | None:
        return sum(self.retrieval_ms) if self.retrieval_ms else None


_CURRENT: ContextVar[TurnUsage | None] = ContextVar("chat_turn_usage", default=None)


@contextmanager
def turn_usage(kind: str = "chat") -> Iterator[TurnUsage]:
    """Abre un turno. Si ya hay uno abierto del mismo tipo (chat anidado), se reutiliza.

    Un chat dentro de un turno "spend" (p. ej. una evaluacion que hace preguntas al agente) abre su propio turno:
    su gasto queda en la telemetria del chat y no se cuenta dos veces.
    """
    current = _CURRENT.get()
    if current is not None and current.kind == kind:
        yield current
        return
    usage = TurnUsage(kind=kind)
    token = _CURRENT.set(usage)
    try:
        yield usage
    finally:
        _CURRENT.reset(token)


def current_turn() -> TurnUsage | None:
    return _CURRENT.get()


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def openai_usage(result: Any) -> tuple[int | None, int | None]:
    """Tokens del campo `usage` de /v1/chat/completions (None si no vienen)."""
    usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        return None, None
    return _as_int(usage.get("prompt_tokens")), _as_int(usage.get("completion_tokens"))


def anthropic_usage(result: Any) -> tuple[int | None, int | None]:
    """Tokens del campo `usage` de /v1/messages (input_tokens / output_tokens)."""
    usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        return None, None
    prompt = _as_int(usage.get("input_tokens"))
    # Tokens leidos/escritos en cache de prompt tambien son entrada facturable.
    for key in ("cache_creation_input_tokens", "cache_read_input_tokens"):
        extra = _as_int(usage.get(key))
        if extra is not None and prompt is not None:
            prompt += extra
    return prompt, _as_int(usage.get("output_tokens"))


def cache_usage(provider: str, result: Any) -> tuple[int | None, int | None]:
    """(leidos del cache, escritos en el). OpenAI: usage.prompt_tokens_details.cached_tokens; Anthropic: cache_*_input_tokens."""
    usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        return None, None
    if provider == "anthropic":
        return _as_int(usage.get("cache_read_input_tokens")), _as_int(usage.get("cache_creation_input_tokens"))
    details = usage.get("prompt_tokens_details")
    return (_as_int(details.get("cached_tokens")) if isinstance(details, dict) else None), None


def response_model(result: Any, requested: str | None) -> str | None:
    """Modelo reportado por el proveedor; si no viene, el solicitado."""
    if isinstance(result, dict):
        value = result.get("model")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return requested


def record_llm_result(
    *,
    purpose: str,
    provider: str,
    requested_model: str | None,
    result: Any,
    started_at: float,
) -> None:
    """Registra una respuesta exitosa del proveedor en el turno abierto (si hay)."""
    usage = _CURRENT.get()
    if usage is None:
        return
    if provider == "anthropic":
        prompt, completion = anthropic_usage(result)
    else:
        prompt, completion = openai_usage(result)
    cached, written = cache_usage(provider, result)
    usage.llm_calls.append(
        LlmCall(
            purpose=purpose,
            provider=provider,
            model=response_model(result, requested_model),
            prompt_tokens=prompt,
            completion_tokens=completion,
            duration_ms=int((time.perf_counter() - started_at) * 1000),
            cached_tokens=cached,
            cache_write_tokens=written,
        )
    )


def record_embedding_result(*, provider: str, requested_model: str | None, result: Any, started_at: float) -> None:
    """Embeddings: solo se cuentan dentro de un turno "spend" (en el chat no cambian la telemetria del turno)."""
    usage = _CURRENT.get()
    if usage is None or usage.kind != "spend":
        return
    prompt, _ = openai_usage(result)
    usage.llm_calls.append(
        LlmCall(purpose="embedding", provider=provider, model=response_model(result, requested_model), prompt_tokens=prompt,
                completion_tokens=0, duration_ms=int((time.perf_counter() - started_at) * 1000))
    )


def record_llm_failure(
    *,
    purpose: str,
    provider: str,
    requested_model: str | None,
    started_at: float,
    error: str,
) -> None:
    usage = _CURRENT.get()
    if usage is None:
        return
    usage.llm_calls.append(
        LlmCall(
            purpose=purpose,
            provider=provider,
            model=requested_model,
            prompt_tokens=None,
            completion_tokens=None,
            duration_ms=int((time.perf_counter() - started_at) * 1000),
            ok=False,
            error=error[:200],
        )
    )


@contextmanager
def retrieval_timer() -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        usage = _CURRENT.get()
        if usage is not None:
            usage.retrieval_ms.append(int((time.perf_counter() - started) * 1000))


def record_tool_call(*, name: str, duration_ms: int, ok: bool, error: str | None = None) -> None:
    """Fase 18: herramienta ejecutada por el agente en el turno (nombre, duracion, estado)."""
    usage = _CURRENT.get()
    if usage is None:
        return
    usage.llm_calls.append(
        LlmCall(purpose="tool", provider="tool", model=name, prompt_tokens=None, completion_tokens=None,
                duration_ms=duration_ms, ok=ok, error=(error or None) and error[:200])
    )
