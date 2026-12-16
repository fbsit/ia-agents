"""Resuelve el proveedor de tienda de un agente: conexion del tenant asociada -> (compatibilidad) ClubHx por env/agente."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .agent_settings import CommerceAgentSettingsStore
from .store_connections import StoreConnectionError, StoreConnectionService

logger = logging.getLogger(__name__)


@dataclass
class ResolvedProvider:
    provider: Any | None
    source: str  # connection | legacy_env | none | disabled | incomplete
    connection: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    detail: str = ""


class ProviderFactory:
    def __init__(self, stores: StoreConnectionService, agent_settings: CommerceAgentSettingsStore) -> None:
        self.stores = stores
        self.agent_settings = agent_settings

    def resolve(self, agent: Any, company_id: str, transport: Any = None) -> ResolvedProvider:
        settings = self.agent_settings.get(agent)
        if settings is not None and not settings["enabled"]:
            return ResolvedProvider(None, "disabled", settings=settings)
        if settings is not None and settings.get("connection_id"):
            try:
                row = self.stores.require(settings["connection_id"], company_id=agent.company_id, org_id=agent.org_id)
                provider = self.stores.build_provider(row, transport)
                return ResolvedProvider(provider, "connection", self.stores.public(row), settings)
            except StoreConnectionError as exc:
                logger.warning("commerce_store_connection_unusable agent_id=%s detail=%s", agent.agent_id, exc)
                return ResolvedProvider(None, "incomplete", settings=settings, detail=str(exc))
        from clasificacion_langchain.commerce.providers.clubhx.provider import build_legacy

        provider = build_legacy(company_id, agent=agent)
        return ResolvedProvider(provider, "legacy_env" if provider else "none", settings=settings)
