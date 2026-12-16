"""
Proveedores de pago detras de una misma interfaz (`PaymentProvider`).

Cada adaptador sabe tres cosas: crear el checkout de una suscripcion mensual, verificar la firma de su webhook y
traducir sus eventos a `BillingEvent` (activada, pago exitoso, pago fallido, pausada, cancelada). El resto
(planes, estado, limites, idempotencia) es comun y vive en billing/service.py. Sumar un proveedor (Flow, Webpay,
PayPal, Paddle...) es escribir otro adaptador y registrarlo en `build_providers()`.

- Stripe:       tarjetas internacionales y suscripciones (Checkout + webhooks firmados con Stripe-Signature).
                STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET.
- Mercado Pago: Latinoamerica (CLP, ARS, MXN, BRL, COP, PEN, UYU) con suscripciones `preapproval` y webhooks firmados con
                x-signature. MERCADOPAGO_ACCESS_TOKEN, MERCADOPAGO_WEBHOOK_SECRET, MERCADOPAGO_CURRENCIES (las de la cuenta).
- Manual:       transferencia o factura (planes a medida): la suscripcion queda pendiente y el admin de la plataforma
                registra el pago. BILLING_MANUAL_ENABLED, BILLING_MANUAL_INSTRUCTIONS.

Las llamadas usan httpx directo (sin SDK), con transporte inyectable para pruebas.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

# Monedas sin decimales en Stripe: el monto va en unidades, no en centavos.
ZERO_DECIMAL = {"BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA", "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF"}


class BillingProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class CheckoutRequest:
    company_id: str
    org_id: str
    plan_key: str
    plan_name: str
    amount: float
    currency: str
    email: str | None
    success_url: str
    cancel_url: str


@dataclass
class CheckoutResult:
    provider: str
    url: str | None
    reference: str | None = None  # id de la sesion / suscripcion del proveedor
    instructions: str | None = None


@dataclass
class BillingEvent:
    event_id: str
    type: str  # subscription_active | payment_succeeded | payment_failed | subscription_paused | subscription_canceled | ignored
    company_id: str | None = None
    plan_key: str | None = None
    subscription_id: str | None = None
    customer_id: str | None = None
    amount: float | None = None
    currency: str | None = None
    period_end: float | None = None
    provider_ref: str | None = None
    raw_type: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class PaymentProvider(Protocol):
    key: str
    name: str

    def available(self) -> bool: ...
    def supports(self, currency: str) -> bool: ...
    def create_checkout(self, request: CheckoutRequest) -> CheckoutResult: ...
    def verify_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> bool: ...
    def parse_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> list[BillingEvent]: ...
    def cancel(self, subscription_id: str) -> None: ...


def _client(transport: Any, timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=transport) if transport is not None else httpx.Client(timeout=timeout)


def _iso_ts(value: Any) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ===================================================================== Stripe
class StripeProvider:
    key = "stripe"
    name = "Stripe (tarjeta internacional)"
    API = "https://api.stripe.com/v1"

    def __init__(self, secret_key: str | None = None, webhook_secret: str | None = None, transport: Any = None,
                 tolerance_seconds: int = 300) -> None:
        self.secret_key = (secret_key if secret_key is not None else os.getenv("STRIPE_SECRET_KEY", "")).strip()
        self.webhook_secret = (webhook_secret if webhook_secret is not None else os.getenv("STRIPE_WEBHOOK_SECRET", "")).strip()
        self.transport = transport
        self.tolerance_seconds = tolerance_seconds

    def available(self) -> bool:
        return bool(self.secret_key and self.webhook_secret)

    def supports(self, currency: str) -> bool:
        return bool(currency)

    def _request(self, method: str, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with _client(self.transport) as client:
                response = client.request(method, f"{self.API}{path}", data=data, auth=(self.secret_key, ""))
        except httpx.HTTPError as exc:
            raise BillingProviderError(f"No se pudo conectar con Stripe ({type(exc).__name__})") from exc
        payload = response.json() if response.content else {}
        if response.status_code >= 400:
            message = ((payload.get("error") or {}).get("message") if isinstance(payload, dict) else None) or response.text[:200]
            raise BillingProviderError(f"Stripe respondio {response.status_code}: {message}")
        return payload

    @staticmethod
    def unit_amount(amount: float, currency: str) -> int:
        return int(round(amount)) if currency.upper() in ZERO_DECIMAL else int(round(amount * 100))

    def create_checkout(self, request: CheckoutRequest) -> CheckoutResult:
        currency = request.currency.lower()
        data: dict[str, Any] = {
            "mode": "subscription",
            "success_url": request.success_url,
            "cancel_url": request.cancel_url,
            "client_reference_id": request.company_id,
            "line_items[0][quantity]": 1,
            "line_items[0][price_data][currency]": currency,
            "line_items[0][price_data][unit_amount]": self.unit_amount(request.amount, request.currency),
            "line_items[0][price_data][recurring][interval]": "month",
            "line_items[0][price_data][product_data][name]": f"Plan {request.plan_name}",
            "metadata[company_id]": request.company_id,
            "metadata[plan_key]": request.plan_key,
            "subscription_data[metadata][company_id]": request.company_id,
            "subscription_data[metadata][plan_key]": request.plan_key,
        }
        if request.email:
            data["customer_email"] = request.email
        session = self._request("POST", "/checkout/sessions", data)
        return CheckoutResult(provider=self.key, url=session.get("url"), reference=session.get("id"))

    def verify_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> bool:
        header = headers.get("stripe-signature") or ""
        parts: dict[str, list[str]] = {}
        for item in header.split(","):
            name, _, value = item.strip().partition("=")
            parts.setdefault(name, []).append(value)
        timestamp = (parts.get("t") or [""])[0]
        if not self.webhook_secret or not timestamp.isdigit() or abs(time.time() - int(timestamp)) > self.tolerance_seconds:
            return False
        expected = hmac.new(self.webhook_secret.encode(), f"{timestamp}.".encode() + raw, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, candidate) for candidate in parts.get("v1", []))

    @staticmethod
    def _metadata(obj: dict[str, Any]) -> dict[str, Any]:
        meta = dict(obj.get("metadata") or {})
        details = obj.get("subscription_details") or ((obj.get("parent") or {}).get("subscription_details")) or {}
        meta.update({k: v for k, v in (details.get("metadata") or {}).items() if v})
        for line in ((obj.get("lines") or {}).get("data") or [])[:1]:
            meta.update({k: v for k, v in (line.get("metadata") or {}).items() if v and k not in meta})
        return meta

    def parse_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> list[BillingEvent]:
        event = json.loads(raw or b"{}")
        kind = str(event.get("type") or "")
        obj = ((event.get("data") or {}).get("object")) or {}
        meta = self._metadata(obj)
        base = {"event_id": str(event.get("id") or ""), "raw_type": kind, "company_id": meta.get("company_id"), "plan_key": meta.get("plan_key")}
        if kind == "checkout.session.completed":
            return [BillingEvent(type="subscription_active", subscription_id=obj.get("subscription"), customer_id=obj.get("customer"),
                                 **{**base, "company_id": base["company_id"] or obj.get("client_reference_id")})]
        subscription = obj.get("subscription") or (((obj.get("parent") or {}).get("subscription_details") or {}).get("subscription"))
        if kind in {"invoice.paid", "invoice.payment_succeeded"}:
            lines = (obj.get("lines") or {}).get("data") or []
            period_end = (lines[0].get("period") or {}).get("end") if lines else obj.get("period_end")
            currency = str(obj.get("currency") or "").upper()
            amount = float(obj.get("amount_paid") or 0)
            amount = amount if currency in ZERO_DECIMAL else amount / 100
            return [BillingEvent(type="payment_succeeded", subscription_id=subscription, customer_id=obj.get("customer"), amount=amount,
                                 currency=currency, period_end=float(period_end) if period_end else None, provider_ref=obj.get("id"), **base)]
        if kind == "invoice.payment_failed":
            return [BillingEvent(type="payment_failed", subscription_id=subscription, customer_id=obj.get("customer"), provider_ref=obj.get("id"), **base)]
        if kind == "customer.subscription.deleted":
            return [BillingEvent(type="subscription_canceled", subscription_id=obj.get("id"), customer_id=obj.get("customer"), **base)]
        if kind == "customer.subscription.updated":
            status = str(obj.get("status") or "")
            items = (obj.get("items") or {}).get("data") or []
            period_end = obj.get("current_period_end") or (items[0].get("current_period_end") if items else None)
            mapped = {"active": "subscription_active", "trialing": "subscription_active", "past_due": "payment_failed",
                      "unpaid": "payment_failed", "paused": "subscription_paused", "canceled": "subscription_canceled"}.get(status, "ignored")
            return [BillingEvent(type=mapped, subscription_id=obj.get("id"), customer_id=obj.get("customer"),
                                 period_end=float(period_end) if period_end else None,
                                 extra={"cancel_at_period_end": bool(obj.get("cancel_at_period_end"))}, **base)]
        return [BillingEvent(type="ignored", **base)]

    def cancel(self, subscription_id: str) -> None:
        self._request("POST", f"/subscriptions/{subscription_id}", {"cancel_at_period_end": "true"})


# ================================================================ Mercado Pago
class MercadoPagoProvider:
    key = "mercadopago"
    name = "Mercado Pago"
    API = "https://api.mercadopago.com"

    def __init__(self, access_token: str | None = None, webhook_secret: str | None = None, currencies: str | None = None,
                 transport: Any = None) -> None:
        self.access_token = (access_token if access_token is not None else os.getenv("MERCADOPAGO_ACCESS_TOKEN", "")).strip()
        self.webhook_secret = (webhook_secret if webhook_secret is not None else os.getenv("MERCADOPAGO_WEBHOOK_SECRET", "")).strip()
        raw = currencies if currencies is not None else os.getenv("MERCADOPAGO_CURRENCIES", "CLP")
        self.currencies = {item.strip().upper() for item in raw.split(",") if item.strip()}
        self.transport = transport

    def available(self) -> bool:
        return bool(self.access_token and self.webhook_secret)

    def supports(self, currency: str) -> bool:
        return currency.upper() in self.currencies

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with _client(self.transport) as client:
                response = client.request(method, f"{self.API}{path}", json=body, headers={"Authorization": f"Bearer {self.access_token}"})
        except httpx.HTTPError as exc:
            raise BillingProviderError(f"No se pudo conectar con Mercado Pago ({type(exc).__name__})") from exc
        payload = response.json() if response.content else {}
        if response.status_code >= 400:
            message = payload.get("message") if isinstance(payload, dict) else None
            raise BillingProviderError(f"Mercado Pago respondio {response.status_code}: {message or response.text[:200]}")
        return payload

    def create_checkout(self, request: CheckoutRequest) -> CheckoutResult:
        if not request.email:
            raise BillingProviderError("Mercado Pago necesita el correo de quien paga", 400)
        body = {
            "reason": f"Plan {request.plan_name}",
            "external_reference": f"{request.company_id}|{request.plan_key}",
            "payer_email": request.email,
            "back_url": request.success_url,
            "status": "pending",
            "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": request.amount,
                               "currency_id": request.currency.upper()},
        }
        result = self._request("POST", "/preapproval", body)
        return CheckoutResult(provider=self.key, url=result.get("init_point"), reference=result.get("id"))

    @staticmethod
    def _data_id(raw: bytes, query: dict[str, str]) -> tuple[str, str]:
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        data_id = str(query.get("data.id") or ((body.get("data") or {}).get("id") if isinstance(body, dict) else "") or "")
        kind = str(query.get("type") or (body.get("type") if isinstance(body, dict) else "") or "")
        return data_id, kind

    def verify_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> bool:
        signature = headers.get("x-signature") or ""
        parts = dict(item.strip().split("=", 1) for item in signature.split(",") if "=" in item)
        ts, v1 = parts.get("ts", ""), parts.get("v1", "")
        data_id, _ = self._data_id(raw, query)
        if not self.webhook_secret or not ts or not v1 or not data_id:
            return False
        data_id = data_id.lower() if data_id.isalnum() else data_id
        manifest = f"id:{data_id};request-id:{headers.get('x-request-id', '')};ts:{ts};"
        expected = hmac.new(self.webhook_secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, v1)

    @staticmethod
    def _reference(value: Any) -> tuple[str | None, str | None]:
        company, _, plan = str(value or "").partition("|")
        return (company or None), (plan or None)

    def parse_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> list[BillingEvent]:
        data_id, kind = self._data_id(raw, query)
        if kind == "subscription_preapproval":
            sub = self._request("GET", f"/preapproval/{data_id}")
            company, plan = self._reference(sub.get("external_reference"))
            status = str(sub.get("status") or "")
            mapped = {"authorized": "subscription_active", "paused": "subscription_paused", "cancelled": "subscription_canceled"}.get(status, "ignored")
            return [BillingEvent(event_id=f"preapproval:{data_id}:{status}:{sub.get('last_modified', '')}", type=mapped, company_id=company,
                                 plan_key=plan, subscription_id=str(sub.get("id") or data_id), customer_id=str(sub.get("payer_id") or "") or None,
                                 period_end=_iso_ts(sub.get("next_payment_date")), raw_type=f"{kind}:{status}")]
        if kind == "subscription_authorized_payment":
            payment = self._request("GET", f"/authorized_payments/{data_id}")
            preapproval_id = str(payment.get("preapproval_id") or "")
            status = str(((payment.get("payment") or {}).get("status")) or payment.get("status") or "")
            company, plan = self._reference(payment.get("external_reference"))
            mapped = "payment_succeeded" if status in {"approved", "processed"} else "payment_failed" if status in {"rejected", "cancelled"} else "ignored"
            return [BillingEvent(event_id=f"authorized_payment:{data_id}:{status}", type=mapped, company_id=company, plan_key=plan,
                                 subscription_id=preapproval_id or None, amount=float(payment.get("transaction_amount") or 0) or None,
                                 currency=str(payment.get("currency_id") or "").upper() or None, provider_ref=str(data_id),
                                 period_end=_iso_ts(payment.get("next_retry_date") or payment.get("debit_date")), raw_type=f"{kind}:{status}")]
        return [BillingEvent(event_id=f"{kind or 'evento'}:{data_id}", type="ignored", raw_type=kind)]

    def cancel(self, subscription_id: str) -> None:
        self._request("PUT", f"/preapproval/{subscription_id}", {"status": "cancelled"})


# ===================================================================== Manual
class ManualProvider:
    key = "manual"
    name = "Transferencia o factura"

    def __init__(self, enabled: bool | None = None, instructions: str | None = None) -> None:
        flag = os.getenv("BILLING_MANUAL_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}
        self.enabled = flag if enabled is None else enabled
        self.instructions = instructions or os.getenv("BILLING_MANUAL_INSTRUCTIONS", "").strip() or (
            "Te enviaremos los datos de transferencia y la factura al correo de tu cuenta. El plan se activa al confirmar el pago.")

    def available(self) -> bool:
        return self.enabled

    def supports(self, currency: str) -> bool:
        return True

    def create_checkout(self, request: CheckoutRequest) -> CheckoutResult:
        return CheckoutResult(provider=self.key, url=None, instructions=self.instructions)

    def verify_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> bool:
        return False  # sin webhook: el pago lo registra el admin de la plataforma

    def parse_webhook(self, headers: dict[str, str], raw: bytes, query: dict[str, str]) -> list[BillingEvent]:
        return []

    def cancel(self, subscription_id: str) -> None:
        return None


def build_providers(transport: Any = None) -> dict[str, PaymentProvider]:
    providers: list[PaymentProvider] = [StripeProvider(transport=transport), MercadoPagoProvider(transport=transport), ManualProvider()]
    return {provider.key: provider for provider in providers}


def currency_routes() -> list[tuple[str, str]]:
    """BILLING_CURRENCY_ROUTES="CLP:mercadopago,ARS:mercadopago,*:stripe" -> [(moneda o *, proveedor)] en orden."""
    raw = os.getenv("BILLING_CURRENCY_ROUTES", "CLP:mercadopago,ARS:mercadopago,MXN:mercadopago,BRL:mercadopago,COP:mercadopago,PEN:mercadopago,*:stripe")
    routes: list[tuple[str, str]] = []
    for item in raw.split(","):
        currency, _, provider = item.strip().partition(":")
        if currency and provider:
            routes.append((currency.strip().upper(), provider.strip().lower()))
    return routes
