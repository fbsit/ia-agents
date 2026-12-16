"""Conectores nativos por tenant (Gmail y Slack): OAuth, tokens cifrados, nodos y disparadores."""

from .errors import ConnectorConfigError, ConnectorError
from .service import ConnectionService, build_connection_service_from_env
from .store import ConnectorStore

__all__ = [
    "ConnectionService",
    "ConnectorConfigError",
    "ConnectorError",
    "ConnectorStore",
    "build_connection_service_from_env",
]
