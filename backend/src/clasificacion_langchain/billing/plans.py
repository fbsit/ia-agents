"""
Catalogo de planes: precio por moneda y limites del tenant.

Los planes por defecto se pueden reemplazar con BILLING_PLANS_JSON (lista de objetos con las mismas claves) o con un
archivo en BILLING_PLANS_FILE. Un limite en None = sin limite. Los precios estan en la unidad de la moneda
(USD 49.0, CLP 45000); cada proveedor los convierte a su formato (Stripe usa centavos).

Limites:
  max_agents               agentes que puede tener la empresa
  monthly_turns            turnos de chat respondidos al mes (todas las conversaciones y canales)
  tenant_per_minute        mensajes por minuto de la empresa completa (proteccion contra abuso)
  end_user_per_minute      mensajes por minuto de un mismo cliente final (numero de WhatsApp, visitante del widget)
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

LIMIT_KEYS = ("max_agents", "monthly_turns", "tenant_per_minute", "end_user_per_minute")


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    description: str
    prices: dict[str, float] = field(default_factory=dict)  # moneda (ISO 4217) -> precio mensual
    limits: dict[str, int | None] = field(default_factory=dict)
    trial_days: int = 0
    public: bool = True  # se ofrece en la consola (los internos y a medida no)

    def price(self, currency: str) -> float | None:
        return self.prices.get(currency.upper())

    def public_view(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_PLANS: list[Plan] = [
    Plan("interno", "Interno", "Uso propio de la plataforma, sin cobro ni limites de plan.", {},
         {"max_agents": None, "monthly_turns": None, "tenant_per_minute": 600, "end_user_per_minute": 30}, public=False),
    Plan("prueba", "Prueba", "14 dias para probar un agente con tus documentos.", {},
         {"max_agents": 1, "monthly_turns": 300, "tenant_per_minute": 30, "end_user_per_minute": 10}, trial_days=14, public=False),
    Plan("inicial", "Inicial", "Un agente en web y WhatsApp para una pyme.", {"USD": 49.0, "CLP": 45000.0, "MXN": 890.0, "ARS": 49000.0},
         {"max_agents": 1, "monthly_turns": 2000, "tenant_per_minute": 60, "end_user_per_minute": 12}),
    Plan("crecimiento", "Crecimiento", "Varios agentes, conectores y flujos para un equipo.", {"USD": 149.0, "CLP": 139000.0, "MXN": 2690.0, "ARS": 149000.0},
         {"max_agents": 5, "monthly_turns": 10000, "tenant_per_minute": 180, "end_user_per_minute": 15}),
    Plan("escala", "Escala", "Alto volumen con prioridad de soporte.", {"USD": 449.0, "CLP": 419000.0, "MXN": 7990.0, "ARS": 449000.0},
         {"max_agents": 20, "monthly_turns": 50000, "tenant_per_minute": 600, "end_user_per_minute": 20}),
    Plan("empresa", "Empresa", "Contrato a medida, pago por transferencia o factura.", {},
         {"max_agents": None, "monthly_turns": None, "tenant_per_minute": 1200, "end_user_per_minute": 30}, public=False),
]


def _plan_from_dict(data: dict[str, Any]) -> Plan:
    limits = {key: (None if data.get("limits", {}).get(key) is None else int(data["limits"][key])) for key in LIMIT_KEYS}
    prices = {str(currency).upper(): float(value) for currency, value in (data.get("prices") or {}).items()}
    return Plan(key=str(data["key"]), name=str(data.get("name") or data["key"]), description=str(data.get("description") or ""),
                prices=prices, limits=limits, trial_days=int(data.get("trial_days") or 0), public=bool(data.get("public", True)))


def load_plans() -> dict[str, Plan]:
    raw = os.getenv("BILLING_PLANS_JSON", "").strip()
    path = os.getenv("BILLING_PLANS_FILE", "").strip()
    if not raw and path and Path(path).is_file():
        raw = Path(path).read_text(encoding="utf-8")
    plans = {plan.key: plan for plan in DEFAULT_PLANS}
    if raw:
        try:
            for item in json.loads(raw):
                plan = _plan_from_dict(item)
                plans[plan.key] = plan
        except (ValueError, KeyError, TypeError) as exc:
            logger.warning("billing_plans_invalid detail=%s; se usan los planes por defecto", exc)
    return plans


def default_plan_key() -> str:
    return os.getenv("BILLING_DEFAULT_PLAN", "interno").strip() or "interno"
