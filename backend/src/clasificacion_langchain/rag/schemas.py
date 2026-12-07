from __future__ import annotations

from typing import Any

from dataclasses import dataclass, field


@dataclass
class KnowledgeDocument:
    company_id: str
    source: str
    text: str
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class ChunkedDocument:
    chunk_id: str
    company_id: str
    source: str
    text: str
    position: int
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class RetrievedChunk:
    chunk_id: str
    company_id: str
    source: str
    text: str
    score: float
    position: int


@dataclass
class RAGAnswer:
    answer: str
    company_id: str
    sources: list[str]
    retrieved_chunks: list[RetrievedChunk]
    intent_label: str | None = None
    route: str | None = None
    route_reason: str | None = None
    response_mode: str | None = None
    fallback_applied: bool = False
    retrieval_min_score: float | None = None
    # Campos del flujo commerce (checkout conversacional). Vacios en respuestas RAG puras.
    redirect_to: str | None = None
    workflow_action: dict[str, Any] | None = None
    cart_action: dict[str, Any] | None = None
    cart_actions: list[dict[str, Any]] | None = None
    products: list[dict[str, Any]] | None = None
    # Fase 18: herramientas del agente (accion pendiente de confirmacion y llamadas del turno).
    pending_action: dict[str, Any] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    # Fase 19: bloques tipados para tarjetas (correos, eventos, archivos, resultado de accion).
    display_blocks: list[dict[str, Any]] | None = None
    # Fase 21: memoria por persona usada en el turno (sin el bloque interno del prompt).
    memory: dict[str, Any] | None = None
