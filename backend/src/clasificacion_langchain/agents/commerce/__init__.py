"""
Compatibilidad (fase 22): el paquete se movio a clasificacion_langchain.commerce (arquitectura por capas).

Cada submodulo antiguo (agents.commerce.<nombre>) es un ALIAS del modulo nuevo (mismo objeto en
sys.modules), asi que `from clasificacion_langchain.agents.commerce import resolvers` y los
monkeypatch de pruebas siguen actuando sobre el codigo real. Codigo nuevo: importar desde
clasificacion_langchain.commerce.*.
"""

from __future__ import annotations

import importlib
import sys

_MOVED = {
    "types": "domain", "state": "domain", "slots": "domain", "guards": "domain", "commands": "domain", "cart_snapshot": "domain",
    "graph": "application", "router": "application", "resolver": "application", "routing": "application", "resolvers": "application",
    "checkout_resolver": "application", "lookup_cart": "application", "resume_timeout": "application", "helpers": "application",
    "extractors": "application", "recent_products": "application", "prompting": "application",
    "tool_ports": "ports",
    "widget_payload": "channels", "response_mapper": "channels", "checkout_link": "channels",
    "persistence": "infrastructure", "intent_parser": "infrastructure", "llm_json": "infrastructure", "tool_executor": "infrastructure",
    "tenant_config": "providers.clubhx",
}

for _name, _layer in _MOVED.items():
    _module = importlib.import_module(f"clasificacion_langchain.commerce.{_layer}.{_name}")
    sys.modules[f"{__name__}.{_name}"] = _module
    globals()[_name] = _module

from clasificacion_langchain.commerce.application.graph import build_checkout_workflow_graph  # noqa: E402
from clasificacion_langchain.commerce.application.resolver import CheckoutWorkflowResolver  # noqa: E402
from clasificacion_langchain.commerce.application.router import CommerceWorkflowRouter  # noqa: E402
from clasificacion_langchain.commerce.channels.response_mapper import map_checkout_response_payload  # noqa: E402
from clasificacion_langchain.commerce.domain.commands import CheckoutCommand, parse_checkout_command  # noqa: E402
from clasificacion_langchain.commerce.domain.guards import GuardDecision, evaluate_tool_guard  # noqa: E402
from clasificacion_langchain.commerce.domain.state import WhatsAppCheckoutState  # noqa: E402
from clasificacion_langchain.commerce.infrastructure.persistence import CheckoutSessionSummaryAdapter  # noqa: E402

__all__ = [
    "CheckoutCommand",
    "CheckoutSessionSummaryAdapter",
    "CheckoutWorkflowResolver",
    "CommerceWorkflowRouter",
    "GuardDecision",
    "WhatsAppCheckoutState",
    "build_checkout_workflow_graph",
    "evaluate_tool_guard",
    "map_checkout_response_payload",
    "parse_checkout_command",
]
