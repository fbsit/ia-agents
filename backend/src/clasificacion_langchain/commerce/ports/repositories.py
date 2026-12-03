"""Puertos de persistencia del comercio."""

from __future__ import annotations

from typing import Any, Protocol

from clasificacion_langchain.commerce.domain.workflow import WorkflowDefinition


class WorkflowDefinitionRepository(Protocol):
    """Flujo de compra publicado (por tenant y flujo). Con cache que se invalida al publicar."""

    def get(self, *, company_id: str, org_id: str, flow_id: str | None) -> WorkflowDefinition | None: ...

    def save_published(self, *, flow_id: str, company_id: str, org_id: str, version: int, graph: dict[str, Any], flow_name: str | None) -> None: ...

    def remove(self, *, flow_id: str, company_id: str) -> None: ...


class CheckoutStateRepository(Protocol):
    """Estado del checkout por sesion (hoy: el resumen de sesion del chat)."""

    def load(self, company_id: str, agent_id: str, session_id: str) -> Any: ...

    def save(self, company_id: str, agent_id: str, session_id: str, state: Any) -> None: ...


class CartRefStore(Protocol):
    """Referencia al carrito del proveedor por sesion (fase 23; neutra respecto del proveedor)."""

    def get(self, *, company_id: str, provider_key: str, session_ref: str) -> str | None: ...

    def put(self, *, company_id: str, provider_key: str, session_ref: str, cart_ref: str) -> None: ...

    def clear(self, *, company_id: str, provider_key: str, session_ref: str) -> None: ...


class StoreConnectionRepository(Protocol):
    def get(self, connection_id: str) -> dict[str, Any] | None: ...

    def list(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]: ...
