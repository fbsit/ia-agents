"""Ensamblado de la infraestructura de comercio (lo usa el runtime de la API)."""

from __future__ import annotations

from typing import Any

from clasificacion_langchain.commerce.application.use_cases import CommerceService

from .agent_settings import CommerceAgentSettingsStore
from .provider_factory import ProviderFactory
from .store_connections import StoreConnectionService, StoreConnectionStore
from .workflow_repository import SqliteWorkflowDefinitionRepository


def build_commerce_service(sqlite_path: str, *, cipher: Any = None, execution_service: Any = None) -> CommerceService:
    stores = StoreConnectionService(StoreConnectionStore(sqlite_path), cipher=cipher)
    settings = CommerceAgentSettingsStore(sqlite_path)
    service = CommerceService(factory=ProviderFactory(stores, settings), workflows=SqliteWorkflowDefinitionRepository(sqlite_path),
                              execution_service=execution_service)
    service.stores = stores  # type: ignore[attr-defined]
    service.agent_settings = settings  # type: ignore[attr-defined]
    return service
