"""
Comercio conversacional (fase 22): checkout por chat independiente del proveedor de tienda.

Capas (la dependencia apunta hacia adentro: domain <- application <- infrastructure / providers / channels):
- domain/          estado, etapas, slots, reglas de guardia, capacidades y definicion del flujo de compra (puro, sin IO)
- application/     motor del checkout (planificar -> guardia -> ejecutar -> mapear) y casos de uso
- ports/           contratos: CommerceProvider, repositorios, notificador de canal
- providers/       registro + un paquete por proveedor (clubhx, generic_http, _template)
- channels/        mapeo de la respuesta por canal (web/widget, WhatsApp)
- infrastructure/  persistencia, conexiones de tienda por tenant, flujo de compra en BD, trazas, planificador LLM
Ver README.md.
"""

from __future__ import annotations
