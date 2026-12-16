"""
Planes, suscripciones, cobro y limites por empresa (tenant = company_id).

- `BillingService`: vista del plan para la consola, checkout con el proveedor que corresponda a la moneda, webhooks de
  los proveedores (verificados e idempotentes) y operaciones del admin de la plataforma (cambiar plan, suspender,
  registrar un pago manual).
- `TenantGuard`: lo que el chat revisa antes de cada turno, antes del tope de gasto del agente: estado de la
  suscripcion, cuota mensual de turnos del plan y tasa de mensajes por empresa y por cliente final. Tambien el maximo
  de agentes al crear uno.

Una empresa sin suscripcion queda en BILLING_DEFAULT_PLAN ("interno" por defecto: sin cobro ni cuota, solo la
proteccion de tasa). Para operar como SaaS: BILLING_DEFAULT_PLAN=prueba (14 dias) y planes pagados por checkout.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .plans import LIMIT_KEYS, Plan, default_plan_key, load_plans
from .providers import BillingEvent, BillingProviderError, CheckoutRequest, PaymentProvider, currency_routes
from .store import STATUSES, BillingStore

logger = logging.getLogger(__name__)

DAY = 86400.0
END_USER_MESSAGE = "En este momento no podemos atender por este canal. Por favor, inténtalo más tarde."
END_USER_RATE_MESSAGE = "Estás enviando muchos mensajes seguidos. Espera un momento y vuelve a escribir."


class BillingError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class GuardDecision:
    allowed: bool
    reason: str = ""  # suspended | canceled | past_due | trial_expired | monthly_turns | tenant_rate | end_user_rate
    message: str = ""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default


def _month_start(now: float) -> str:
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-01")


class BillingService:
    def __init__(self, store: BillingStore, providers: dict[str, PaymentProvider], *, usage_counter: Callable[[str, str], int] | None = None,
                 agent_counter: Callable[[str], int] | None = None, org_lookup: Callable[[str], Any] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.providers = providers
        self.plans: dict[str, Plan] = load_plans()
        self.usage_counter = usage_counter  # (company_id, desde YYYY-MM-DD) -> turnos de chat
        self.agent_counter = agent_counter  # company_id -> agentes
        self.org_lookup = org_lookup  # company_id -> OrganizationRecord | None
        self.clock = clock

    # ------------------------------------------------------------ estado efectivo
    def plan(self, key: str | None) -> Plan:
        return self.plans.get(key or "") or self.plans.get(default_plan_key()) or self.plans["interno"]

    def subscription(self, company_id: str) -> dict[str, Any]:
        sub = self.store.get(company_id)
        if sub is not None:
            return sub
        plan = self.plan(default_plan_key())
        now = self.clock()
        return {"company_id": company_id, "plan_key": plan.key, "status": "trialing" if plan.trial_days else "active", "provider": None,
                "currency": None, "current_period_end": None, "trial_end": None, "cancel_at_period_end": False, "limits_override": {},
                "pending_plan_key": None, "note": None, "created_at": now, "updated_at": now, "implicit": True}

    def ensure_trial(self, company_id: str, org_id: str = "") -> dict[str, Any]:
        """Primera vez que se ve una empresa con plan de prueba por defecto: se fija la fecha de termino."""
        sub = self.store.get(company_id)
        if sub is not None:
            return sub
        plan = self.plan(default_plan_key())
        if not plan.trial_days:
            return self.subscription(company_id)
        return self.store.upsert(company_id, org_id=org_id or "", plan_key=plan.key, status="trialing",
                                 trial_end=self.clock() + plan.trial_days * DAY)

    def limits(self, sub: dict[str, Any]) -> dict[str, int | None]:
        base = dict(self.plan(sub.get("plan_key")).limits)
        for key, value in (sub.get("limits_override") or {}).items():
            if key in LIMIT_KEYS:
                base[key] = None if value is None else int(value)
        return base

    def effective_status(self, sub: dict[str, Any]) -> str:
        status = str(sub.get("status") or "active")
        now = self.clock()
        if status == "trialing" and sub.get("trial_end") and float(sub["trial_end"]) < now:
            return "trial_expired"
        grace = _env_float("BILLING_GRACE_DAYS", 3) * DAY
        period_end = sub.get("current_period_end")
        if status == "active" and sub.get("provider") == "manual" and period_end and float(period_end) + grace < now:
            return "past_due"  # pago manual vencido sin renovar
        if status == "active" and sub.get("cancel_at_period_end") and period_end and float(period_end) < now:
            return "canceled"
        return status

    def month_turns(self, company_id: str) -> int:
        if self.usage_counter is None:
            return 0
        try:
            return int(self.usage_counter(company_id, _month_start(self.clock())))
        except Exception as exc:  # noqa: BLE001 - sin libro de uso no se corta el servicio
            logger.warning("billing_usage_count_failed company_id=%s detail=%s", company_id, exc)
            return 0

    # ------------------------------------------------------------ consola del tenant
    def available_providers(self, currency: str) -> list[dict[str, str]]:
        return [{"key": p.key, "name": p.name} for p in self.providers.values() if p.available() and p.supports(currency)]

    def pick_provider(self, currency: str, requested: str | None = None) -> PaymentProvider:
        currency = currency.upper()
        if requested:
            provider = self.providers.get(requested)
            if provider is None or not provider.available() or not provider.supports(currency):
                raise BillingError(f"El medio de pago {requested} no esta disponible para {currency}")
            return provider
        for route_currency, key in currency_routes():
            provider = self.providers.get(key)
            if route_currency in {currency, "*"} and provider is not None and provider.available() and provider.supports(currency):
                return provider
        for provider in self.providers.values():
            if provider.key != "manual" and provider.available() and provider.supports(currency):
                return provider
        manual = self.providers.get("manual")
        if manual is not None and manual.available():
            return manual
        raise BillingError(f"No hay un medio de pago configurado para {currency}", 503)

    def view(self, company_id: str) -> dict[str, Any]:
        sub = self.subscription(company_id)
        plan = self.plan(sub.get("plan_key"))
        limits = self.limits(sub)
        currencies = sorted({currency for p in self.plans.values() if p.public for currency in p.prices})
        return {
            "subscription": {**sub, "effective_status": self.effective_status(sub)},
            "plan": plan.public_view(),
            "limits": limits,
            "usage": {"month": _month_start(self.clock())[:7], "turns": self.month_turns(company_id),
                      "agents": self.agent_counter(company_id) if self.agent_counter is not None else None},
            "plans": [p.public_view() for p in self.plans.values() if p.public],
            "currencies": currencies,
            "providers": {currency: self.available_providers(currency) for currency in currencies},
            "payments": self.store.payments(company_id, limit=12),
        }

    def checkout(self, company_id: str, org_id: str, *, plan_key: str, currency: str, email: str | None, success_url: str,
                 cancel_url: str, provider: str | None = None) -> dict[str, Any]:
        plan = self.plans.get(plan_key)
        if plan is None or not plan.public:
            raise BillingError("Plan no disponible")
        currency = (currency or "").upper()
        amount = plan.price(currency)
        if amount is None:
            raise BillingError(f"El plan {plan.name} no tiene precio en {currency}")
        chosen = self.pick_provider(currency, provider)
        try:
            result = chosen.create_checkout(CheckoutRequest(company_id=company_id, org_id=org_id, plan_key=plan.key, plan_name=plan.name,
                                                            amount=amount, currency=currency, email=email, success_url=success_url,
                                                            cancel_url=cancel_url))
        except BillingProviderError as exc:
            raise BillingError(str(exc), exc.status_code) from exc
        current = self.store.get(company_id)
        fields: dict[str, Any] = {"org_id": org_id, "pending_plan_key": plan.key, "currency": currency}
        if current is None or current.get("provider") in {None, chosen.key}:
            fields["provider"] = chosen.key
        if current is None:
            implicit = self.subscription(company_id)
            fields.update(plan_key=implicit["plan_key"], status=implicit["status"], trial_end=implicit.get("trial_end"))
        self.store.upsert(company_id, **fields)
        logger.info("billing_checkout company_id=%s plan=%s currency=%s provider=%s", company_id, plan.key, currency, chosen.key)
        return {"provider": chosen.key, "url": result.url, "reference": result.reference, "instructions": result.instructions,
                "plan_key": plan.key, "amount": amount, "currency": currency}

    def cancel(self, company_id: str) -> dict[str, Any]:
        sub = self.store.get(company_id)
        if sub is None or sub.get("status") not in {"active", "past_due", "trialing"}:
            raise BillingError("No hay una suscripcion activa para cancelar")
        provider = self.providers.get(sub.get("provider") or "")
        if provider is not None and sub.get("provider_subscription_id"):
            try:
                provider.cancel(sub["provider_subscription_id"])
            except BillingProviderError as exc:
                raise BillingError(str(exc), exc.status_code) from exc
        return self.store.upsert(company_id, cancel_at_period_end=True)

    # ------------------------------------------------------------ webhooks
    def handle_webhook(self, provider_key: str, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> dict[str, Any]:
        provider = self.providers.get(provider_key)
        if provider is None or not provider.available():
            raise BillingError("Proveedor de pago no configurado", 404)
        lowered = {key.lower(): value for key, value in headers.items()}
        if not provider.verify_webhook(lowered, raw, query):
            logger.warning("billing_webhook_bad_signature provider=%s", provider_key)
            raise BillingError("Firma del webhook invalida", 401)
        try:
            events = provider.parse_webhook(lowered, raw, query)
        except BillingProviderError as exc:
            raise BillingError(str(exc), 502) from exc
        applied = []
        for event in events:
            if not event.event_id:
                continue
            if not self.store.claim_event(provider_key, event.event_id, event.type, event.company_id):
                applied.append({"event_id": event.event_id, "status": "duplicate"})
                continue
            try:
                company_id = self._apply(provider_key, event)
            except Exception as exc:  # noqa: BLE001 - se libera para que el reintento del proveedor lo aplique
                self.store.release_event(provider_key, event.event_id)
                logger.warning("billing_event_failed provider=%s event_id=%s detail=%s", provider_key, event.event_id, exc)
                raise
            status = "applied" if company_id else ("ignored" if event.type == "ignored" else "unmatched")
            self.store.finish_event(provider_key, event.event_id, status, event.raw_type, company_id)
            applied.append({"event_id": event.event_id, "type": event.type, "status": status, "company_id": company_id})
        return {"received": len(events), "events": applied}

    def _apply(self, provider_key: str, event: BillingEvent) -> str | None:
        if event.type == "ignored":
            return None
        company_id = event.company_id
        current = self.store.get(company_id) if company_id else None
        if current is None and event.subscription_id:
            current = self.store.by_provider_subscription(provider_key, event.subscription_id)
            company_id = current["company_id"] if current else company_id
        if not company_id:
            logger.warning("billing_event_unmatched provider=%s type=%s subscription=%s", provider_key, event.type, event.subscription_id)
            return None
        current = current or self.subscription(company_id)
        fields: dict[str, Any] = {"provider": provider_key}
        if event.subscription_id:
            fields["provider_subscription_id"] = event.subscription_id
        if event.customer_id:
            fields["provider_customer_id"] = event.customer_id
        if event.period_end:
            fields["current_period_end"] = event.period_end
        plan_key = event.plan_key or current.get("pending_plan_key") or current.get("plan_key")
        if event.type in {"subscription_active", "payment_succeeded"}:
            fields.update(status="active", plan_key=plan_key if plan_key in self.plans else current.get("plan_key"), pending_plan_key=None,
                          trial_end=None)
            if "cancel_at_period_end" in event.extra:
                fields["cancel_at_period_end"] = event.extra["cancel_at_period_end"]
            if event.type == "payment_succeeded":
                self.store.add_payment(company_id=company_id, provider=provider_key, amount=event.amount or 0, currency=event.currency or "",
                                       status="succeeded", provider_ref=event.provider_ref, plan_key=fields["plan_key"], period_end=event.period_end)
        elif event.type == "payment_failed":
            fields["status"] = "past_due"
            self.store.add_payment(company_id=company_id, provider=provider_key, amount=event.amount or 0, currency=event.currency or "",
                                   status="failed", provider_ref=event.provider_ref, plan_key=plan_key)
            self._ops_event("billing_payment_failed", f"{company_id} via {provider_key}")
        elif event.type == "subscription_paused":
            fields.update(status="suspended", note="Pausada en el proveedor de pago")
        elif event.type == "subscription_canceled":
            fields.update(status="canceled", cancel_at_period_end=False)
        self.store.upsert(company_id, **fields)
        logger.info("billing_event_applied provider=%s company_id=%s type=%s", provider_key, company_id, event.type)
        return company_id

    @staticmethod
    def _ops_event(kind: str, detail: str) -> None:
        from clasificacion_langchain.operations.alerts import record_event

        record_event(kind, detail)

    # ------------------------------------------------------------ admin de la plataforma
    def tenants(self, company_ids: list[str]) -> list[dict[str, Any]]:
        known = {sub["company_id"]: sub for sub in self.store.list()}
        items = []
        for company_id in sorted(set(company_ids) | set(known)):
            sub = known.get(company_id) or self.subscription(company_id)
            org = self.org_lookup(company_id) if self.org_lookup is not None else None
            plan = self.plan(sub.get("plan_key"))
            items.append({
                "company_id": company_id, "name": getattr(org, "name", None) or company_id, "org_id": getattr(org, "org_id", None) or sub.get("org_id"),
                "plan_key": plan.key, "plan_name": plan.name, "status": self.effective_status(sub), "provider": sub.get("provider"),
                "currency": sub.get("currency"), "current_period_end": sub.get("current_period_end"), "trial_end": sub.get("trial_end"),
                "limits": self.limits(sub), "limits_override": sub.get("limits_override") or {}, "turns_month": self.month_turns(company_id),
                "agents": self.agent_counter(company_id) if self.agent_counter is not None else None, "note": sub.get("note"),
                "monthly_price": plan.price(sub.get("currency") or "") if sub.get("currency") else None,
            })
        return items

    def admin_update(self, company_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        if "plan_key" in payload:
            if payload["plan_key"] not in self.plans:
                raise BillingError("Plan desconocido")
            fields["plan_key"] = payload["plan_key"]
        if "status" in payload:
            if payload["status"] not in STATUSES:
                raise BillingError("Estado invalido")
            fields["status"] = payload["status"]
        if "limits_override" in payload:
            override = payload["limits_override"] or {}
            if not isinstance(override, dict) or any(key not in LIMIT_KEYS for key in override):
                raise BillingError("Limites invalidos")
            fields["limits_override"] = {key: (None if value in (None, "") else int(value)) for key, value in override.items()}
        if "note" in payload:
            fields["note"] = (str(payload["note"] or "").strip()[:300]) or None
        if "trial_end" in payload:
            fields["trial_end"] = float(payload["trial_end"]) if payload["trial_end"] else None
        if not fields:
            raise BillingError("Nada que actualizar")
        if self.store.get(company_id) is None:
            implicit = self.subscription(company_id)
            fields = {"plan_key": implicit["plan_key"], "status": implicit["status"], **fields}
        return self.store.upsert(company_id, **fields)

    def record_manual_payment(self, company_id: str, *, amount: float, currency: str, months: int = 1, plan_key: str | None = None,
                              note: str | None = None) -> dict[str, Any]:
        if amount <= 0 or months < 1 or months > 36:
            raise BillingError("Monto o meses invalidos")
        sub = self.store.get(company_id) or self.subscription(company_id)
        plan = plan_key or sub.get("pending_plan_key") or sub.get("plan_key")
        if plan not in self.plans:
            raise BillingError("Plan desconocido")
        start = max(self.clock(), float(sub.get("current_period_end") or 0))
        period_end = start + months * 30 * DAY
        self.store.add_payment(company_id=company_id, provider="manual", amount=amount, currency=currency, status="succeeded",
                               plan_key=plan, period_end=period_end, note=note)
        return self.store.upsert(company_id, plan_key=plan, status="active", provider="manual", currency=currency.upper(),
                                 current_period_end=period_end, pending_plan_key=None, trial_end=None, cancel_at_period_end=False)

    def overview(self, company_ids: list[str]) -> dict[str, Any]:
        tenants = self.tenants(company_ids)
        by_status: dict[str, int] = {}
        mrr: dict[str, float] = {}
        for item in tenants:
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1
            if item["status"] == "active" and item["monthly_price"] and item["currency"]:
                mrr[item["currency"]] = mrr.get(item["currency"], 0.0) + float(item["monthly_price"])
        return {"tenants": len(tenants), "by_status": by_status, "mrr": mrr,
                "turns_month": sum(item["turns_month"] for item in tenants), "payments": self.store.payments(limit=20),
                "events": self.store.events(limit=20)}


class RateLimiter:
    """Ventana fija por minuto. Con Redis (REDIS_URL) se comparte entre replicas; si no, por proceso."""

    def __init__(self, redis_client: Any = None, clock: Callable[[], float] = time.time) -> None:
        self.redis = redis_client
        self.clock = clock
        self._counts: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int | None) -> bool:
        """Registra un mensaje. False si ya supero el limite del minuto en curso."""
        if not limit:
            return True
        window = int(self.clock() // 60)
        if self.redis is not None:
            try:
                redis_key = f"ratelimit:{key}:{window}"
                count = int(self.redis.incr(redis_key))
                if count == 1:
                    self.redis.expire(redis_key, 120)
                return count <= limit
            except Exception as exc:  # noqa: BLE001 - sin Redis se cae al contador local
                logger.warning("rate_limit_redis_failed detail=%s", exc)
        with self._lock:
            current_window, count = self._counts.get(key, (window, 0))
            count = count + 1 if current_window == window else 1
            self._counts[key] = (window, count)
            if len(self._counts) > 50_000:
                self._counts = {k: v for k, v in self._counts.items() if v[0] == window}
        return count <= limit


class TenantGuard:
    """Lo que el chat revisa antes de responder. Nunca rompe el chat: ante un error deja pasar."""

    CACHE_SECONDS = 30.0

    def __init__(self, billing: BillingService, limiter: RateLimiter | None = None) -> None:
        self.billing = billing
        self.limiter = limiter or RateLimiter()
        self._cache: dict[str, tuple[float, dict[str, Any], int]] = {}
        self._lock = threading.Lock()

    def _state(self, company_id: str) -> tuple[dict[str, Any], int]:
        now = time.time()
        with self._lock:
            cached = self._cache.get(company_id)
        if cached and now - cached[0] < self.CACHE_SECONDS:
            return cached[1], cached[2]
        sub = self.billing.ensure_trial(company_id)
        turns = self.billing.month_turns(company_id)
        with self._lock:
            self._cache[company_id] = (now, sub, turns)
        return sub, turns

    def forget(self, company_id: str) -> None:
        with self._lock:
            self._cache.pop(company_id, None)

    def check_chat(self, company_id: str, end_user: str | None) -> GuardDecision:
        try:
            sub, turns = self._state(company_id)
            status = self.billing.effective_status(sub)
            grace = _env_float("BILLING_GRACE_DAYS", 3) * DAY
            if status in {"suspended", "canceled", "trial_expired"}:
                return GuardDecision(False, status, END_USER_MESSAGE)
            if status == "past_due":
                period_end = float(sub.get("current_period_end") or 0)
                if not period_end or period_end + grace < self.billing.clock():
                    return GuardDecision(False, "past_due", END_USER_MESSAGE)
            limits = self.billing.limits(sub)
            quota = limits.get("monthly_turns")
            if quota is not None and turns >= quota:
                return GuardDecision(False, "monthly_turns", END_USER_MESSAGE)
            if end_user and not self.limiter.hit(f"user:{company_id}:{end_user}", limits.get("end_user_per_minute")):
                return GuardDecision(False, "end_user_rate", END_USER_RATE_MESSAGE)
            if not self.limiter.hit(f"tenant:{company_id}", limits.get("tenant_per_minute")):
                return GuardDecision(False, "tenant_rate", END_USER_MESSAGE)
            if quota is not None:
                with self._lock:
                    cached = self._cache.get(company_id)
                    if cached:
                        self._cache[company_id] = (cached[0], cached[1], cached[2] + 1)  # cuenta local hasta refrescar
            return GuardDecision(True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tenant_guard_failed company_id=%s detail=%s", company_id, exc)
            return GuardDecision(True)

    def check_new_agent(self, company_id: str) -> None:
        sub = self.billing.subscription(company_id)
        maximum = self.billing.limits(sub).get("max_agents")
        if maximum is None or self.billing.agent_counter is None:
            return
        if self.billing.agent_counter(company_id) >= maximum:
            plan = self.billing.plan(sub.get("plan_key"))
            raise BillingError(f"Tu plan {plan.name} permite hasta {maximum} agente(s). Cambia de plan para crear otro.", 402)
