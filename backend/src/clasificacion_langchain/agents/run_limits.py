"""
Limites de una corrida larga del ToolAgent (tareas en segundo plano, etapa 4 de autonomia).

Un chat normal tiene ``MAX_TOOL_STEPS`` rondas de herramientas. Una tarea aprobada por el dueno corre dentro de
``run_limits(RunLimits(...))`` y el loop del ToolAgent usa esos topes en vez del fijo: mas pasos, presupuesto en USD
medido con el uso real del turno y un plazo. Al tocar cualquiera de los tres, el loop deja de ofrecer herramientas y
el modelo responde con lo que tiene (el borrador sale igual, marcado como incompleto).

Es un contextvar: solo afecta al hilo y al turno que lo abrieron, nunca a otros chats del agente.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterator


@dataclass
class RunLimits:
    max_steps: int
    budget_usd: float | None = None
    deadline: float | None = None  # epoch
    max_tokens: int | None = None  # tokens de salida por llamada (un borrador necesita mas que una respuesta de chat)
    clock: Callable[[], float] = time.time
    steps_used: int = 0
    spent_usd: float = 0.0
    unpriced_calls: int = 0
    stop_reason: str | None = None  # pasos | presupuesto | plazo

    def allow_more(self, step: int) -> bool:
        """Puede hacer otra ronda de herramientas. Registra por que se detuvo la primera vez que no puede."""
        if step >= self.max_steps:
            self.stop_reason = self.stop_reason or "pasos"
            return False
        if self.budget_usd is not None and self.spent_usd >= self.budget_usd:
            self.stop_reason = self.stop_reason or "presupuesto"
            return False
        if self.deadline is not None and self.clock() >= self.deadline:
            self.stop_reason = self.stop_reason or "plazo"
            return False
        return True

    def measure(self, usage: Any, step: int) -> None:
        """Actualiza el gasto con las llamadas LLM del turno en curso (tokens reales devueltos por el proveedor)."""
        self.steps_used = max(self.steps_used, step)
        if usage is None:
            return
        from clasificacion_langchain.usage.budget import turn_cost

        total, unpriced = 0.0, 0
        for call in getattr(usage, "llm_calls", []):
            if not call.ok or call.provider == "tool" or (call.prompt_tokens is None and call.completion_tokens is None):
                continue
            cost = turn_cost(call.model, int(call.prompt_tokens or 0), int(call.completion_tokens or 0),
                             int(call.cached_tokens or 0), int(call.cache_write_tokens or 0))
            if cost is None:
                unpriced += 1
            else:
                total += cost
        self.spent_usd, self.unpriced_calls = total, unpriced


_LIMITS: ContextVar[RunLimits | None] = ContextVar("tool_run_limits", default=None)


@contextmanager
def run_limits(limits: RunLimits) -> Iterator[RunLimits]:
    token = _LIMITS.set(limits)
    try:
        yield limits
    finally:
        _LIMITS.reset(token)


def current_limits() -> RunLimits | None:
    return _LIMITS.get()
