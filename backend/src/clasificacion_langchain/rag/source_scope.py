"""Alcance de fuentes del RAG por turno: limita que documentos puede recuperar una respuesta.

Uso: las preguntas que llegan por el MCP de la biblioteca de un agente con ``mcp_library_only`` solo ven las entradas de la
biblioteca, no los documentos personales subidos a mano. Lo aplican los indices al filtrar los chunks de la empresa, asi
que vale para TF-IDF, denso, hibrido y documentos en vivo.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Iterator

_allowed: ContextVar[Callable[[str], bool] | None] = ContextVar("rag_source_scope", default=None)


@contextmanager
def source_scope(predicate: Callable[[str], bool] | None) -> Iterator[None]:
    token = _allowed.set(predicate)
    try:
        yield
    finally:
        _allowed.reset(token)


def source_allowed(source: str) -> bool:
    predicate = _allowed.get()
    return True if predicate is None else bool(predicate(source))
