"""Planes, cobro multi-proveedor (Stripe, Mercado Pago, manual), webhooks firmados e idempotentes y limites por empresa."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import httpx  # noqa: E402
import pytest  # noqa: E402

from clasificacion_langchain.billing import BillingError, BillingService, BillingStore, RateLimiter, TenantGuard  # noqa: E402
from clasificacion_langchain.billing.plans import load_plans  # noqa: E402
from clasificacion_langchain.billing.providers import ManualProvider, MercadoPagoProvider, StripeProvider  # noqa: E402

DAY = 86400.0


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class Api:
    """Stripe y Mercado Pago simulados."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.resources: dict[str, dict] = {}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "api.stripe.com" and path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"id": "cs_123", "url": "https://checkout.stripe.com/c/cs_123"})
        if request.url.host == "api.stripe.com" and path.startswith("/v1/subscriptions/"):
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "cancel_at_period_end": True})
        if request.url.host == "api.mercadopago.com" and path == "/preapproval" and request.method == "POST":
            return httpx.Response(201, json={"id": "pre_9", "init_point": "https://www.mercadopago.cl/subscriptions/checkout?preapproval_id=pre_9"})
        if request.url.host == "api.mercadopago.com" and path in self.resources:
            return httpx.Response(200, json=self.resources[path])
        return httpx.Response(404, json={"message": "no existe"})


def _service(tmp: Path, clock: Clock, api: Api, *, turns: int = 0, agents: int = 0, mp_currencies: str = "CLP") -> BillingService:
    providers = {
        "stripe": StripeProvider("sk_test", "whsec_test", transport=api.transport()),
        "mercadopago": MercadoPagoProvider("mp_token", "mp_secret", mp_currencies, transport=api.transport()),
        "manual": ManualProvider(True, "Transfiere a la cuenta 123"),
    }
    return BillingService(BillingStore(tmp / "db.sqlite", clock=clock), providers, usage_counter=lambda company, day: turns,
                          agent_counter=lambda company: agents, clock=clock)


@pytest.fixture()
def ctx():
    tmp = Path(tempfile.gettempdir()) / f"billing_{uuid4().hex}"
    tmp.mkdir()
    clock = Clock()
    api = Api()
    return tmp, clock, api


def _stripe_signed(body: dict, secret: str = "whsec_test", at: float | None = None) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    ts = str(int(at or time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"Stripe-Signature": f"t={ts},v1={sig}"}


def test_plans_catalog_and_override(monkeypatch) -> None:
    plans = load_plans()
    assert {"interno", "prueba", "inicial", "crecimiento", "escala", "empresa"} <= set(plans)
    assert plans["inicial"].price("clp") == 45000.0 and plans["interno"].public is False
    monkeypatch.setenv("BILLING_PLANS_JSON", json.dumps([{"key": "inicial", "name": "Inicial 2", "prices": {"usd": 59},
                                                          "limits": {"max_agents": 2, "monthly_turns": 3000}}]))
    plans = load_plans()
    assert plans["inicial"].name == "Inicial 2" and plans["inicial"].prices == {"USD": 59.0} and plans["inicial"].limits["tenant_per_minute"] is None


def test_default_plan_keeps_existing_tenants_running(ctx) -> None:
    tmp, clock, api = ctx
    guard = TenantGuard(_service(tmp, clock, api, turns=10**6))
    assert guard.check_chat("acme", "5691").allowed  # interno: sin cuota mensual
    assert guard.billing.view("acme")["subscription"]["plan_key"] == "interno"


def test_trial_expires_and_blocks(ctx, monkeypatch) -> None:
    monkeypatch.setenv("BILLING_DEFAULT_PLAN", "prueba")
    tmp, clock, api = ctx
    guard = TenantGuard(_service(tmp, clock, api))
    assert guard.check_chat("acme", "u1").allowed
    sub = guard.billing.store.get("acme")
    assert sub["status"] == "trialing" and sub["trial_end"] == pytest.approx(clock.now + 14 * DAY)
    clock.now += 15 * DAY
    guard.forget("acme")
    decision = guard.check_chat("acme", "u1")
    assert not decision.allowed and decision.reason == "trial_expired" and "inténtalo más tarde" in decision.message


def test_monthly_quota_and_rate_limits(ctx, monkeypatch) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api, turns=2000)
    service.admin_update("acme", {"plan_key": "inicial", "status": "active"})
    guard = TenantGuard(service, RateLimiter(clock=clock))
    assert guard.check_chat("acme", "u1").reason == "monthly_turns"
    service.admin_update("acme", {"limits_override": {"monthly_turns": None, "end_user_per_minute": 2, "tenant_per_minute": 3}})
    guard.forget("acme")
    assert guard.check_chat("acme", "u1").allowed and guard.check_chat("acme", "u1").allowed
    blocked = guard.check_chat("acme", "u1")
    assert blocked.reason == "end_user_rate" and "muchos mensajes" in blocked.message
    assert guard.check_chat("acme", "u2").allowed  # 3er mensaje de la empresa en el minuto
    assert guard.check_chat("acme", "u3").reason == "tenant_rate"
    clock.now += 61
    assert guard.check_chat("acme", "u1").allowed


def test_max_agents(ctx) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api, agents=1)
    service.admin_update("acme", {"plan_key": "inicial"})
    with pytest.raises(BillingError) as exc:
        TenantGuard(service).check_new_agent("acme")
    assert "hasta 1 agente" in str(exc.value)


def test_provider_routing_by_currency(ctx) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api)
    assert service.pick_provider("CLP").key == "mercadopago"
    assert service.pick_provider("USD").key == "stripe"
    assert service.pick_provider("MXN").key == "stripe"  # la cuenta de Mercado Pago es de Chile (solo CLP)
    service.providers["stripe"].secret_key = ""
    assert service.pick_provider("USD").key == "manual"
    with pytest.raises(BillingError):
        service.pick_provider("USD", "mercadopago")


def test_stripe_checkout_webhooks_and_idempotency(ctx) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api)
    out = service.checkout("acme", "org-1", plan_key="crecimiento", currency="USD", email="dueno@acme.cl",
                           success_url="https://app/ok", cancel_url="https://app/no")
    assert out["provider"] == "stripe" and out["url"].startswith("https://checkout.stripe.com")
    form = parse_qs(api.requests[-1].content.decode())
    assert form["line_items[0][price_data][unit_amount]"] == ["14900"] and form["metadata[company_id]"] == ["acme"]
    assert form["subscription_data[metadata][plan_key]"] == ["crecimiento"] and form["mode"] == ["subscription"]
    assert service.view("acme")["subscription"]["plan_key"] == "interno"  # hasta que pague sigue en su plan

    completed = {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {
        "client_reference_id": "acme", "subscription": "sub_1", "customer": "cus_1", "metadata": {"company_id": "acme", "plan_key": "crecimiento"}}}}
    raw, headers = _stripe_signed(completed)
    assert service.handle_webhook("stripe", headers, raw, {})["events"][0]["status"] == "applied"
    sub = service.store.get("acme")
    assert sub["status"] == "active" and sub["plan_key"] == "crecimiento" and sub["provider_subscription_id"] == "sub_1"
    assert service.handle_webhook("stripe", headers, raw, {})["events"][0]["status"] == "duplicate"

    period_end = int(clock.now + 30 * DAY)
    paid = {"id": "evt_2", "type": "invoice.paid", "data": {"object": {"id": "in_1", "subscription": "sub_1", "customer": "cus_1",
            "amount_paid": 14900, "currency": "usd", "lines": {"data": [{"period": {"end": period_end}}]}}}}
    raw, headers = _stripe_signed(paid)
    service.handle_webhook("stripe", headers, raw, {})
    payment = service.store.payments("acme")[0]
    assert payment["amount"] == 149.0 and payment["currency"] == "USD" and payment["status"] == "succeeded"
    assert service.store.get("acme")["current_period_end"] == period_end

    failed = {"id": "evt_3", "type": "invoice.payment_failed", "data": {"object": {"id": "in_2", "subscription": "sub_1"}}}
    raw, headers = _stripe_signed(failed)
    service.handle_webhook("stripe", headers, raw, {})
    guard = TenantGuard(service)
    assert service.store.get("acme")["status"] == "past_due" and guard.check_chat("acme", "u").allowed  # periodo de gracia
    clock.now = period_end + 4 * DAY
    guard.forget("acme")
    assert guard.check_chat("acme", "u").reason == "past_due"

    with pytest.raises(BillingError) as bad:
        service.handle_webhook("stripe", {"Stripe-Signature": "t=1,v1=abc"}, raw, {})
    assert bad.value.status_code == 401
    raw_old, headers_old = _stripe_signed({"id": "evt_9", "type": "invoice.paid"}, at=time.time() - 3600)
    with pytest.raises(BillingError):
        service.handle_webhook("stripe", headers_old, raw_old, {})  # firma vieja: posible repeticion


def test_stripe_zero_decimal_currency() -> None:
    assert StripeProvider.unit_amount(45000, "CLP") == 45000 and StripeProvider.unit_amount(49.0, "USD") == 4900


def _mp_signed(data_id: str, secret: str = "mp_secret") -> dict:
    ts = str(int(time.time()))
    manifest = f"id:{data_id};request-id:req-1;ts:{ts};"
    return {"x-signature": f"ts={ts},v1={hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()}", "x-request-id": "req-1"}


def test_mercadopago_subscription_flow(ctx) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api)
    with pytest.raises(BillingError):
        service.checkout("acme", "org-1", plan_key="inicial", currency="CLP", email=None, success_url="https://a", cancel_url="https://b")
    out = service.checkout("acme", "org-1", plan_key="inicial", currency="CLP", email="dueno@acme.cl", success_url="https://a", cancel_url="https://b")
    body = json.loads(api.requests[-1].content)
    assert out["provider"] == "mercadopago" and "preapproval_id=pre_9" in out["url"]
    assert body["auto_recurring"] == {"frequency": 1, "frequency_type": "months", "transaction_amount": 45000.0, "currency_id": "CLP"}
    assert body["external_reference"] == "acme|inicial" and body["payer_email"] == "dueno@acme.cl"

    api.resources["/preapproval/pre_9"] = {"id": "pre_9", "status": "authorized", "external_reference": "acme|inicial",
                                           "next_payment_date": "2027-01-12T10:00:00.000-03:00", "last_modified": "x1"}
    raw = json.dumps({"type": "subscription_preapproval", "action": "updated", "data": {"id": "pre_9"}}).encode()
    result = service.handle_webhook("mercadopago", _mp_signed("pre_9"), raw, {})
    assert result["events"][0]["status"] == "applied"
    sub = service.store.get("acme")
    assert sub["status"] == "active" and sub["plan_key"] == "inicial" and sub["current_period_end"] > clock.now

    api.resources["/authorized_payments/777"] = {"id": 777, "preapproval_id": "pre_9", "transaction_amount": 45000, "currency_id": "CLP",
                                                 "payment": {"status": "approved"}, "external_reference": "acme|inicial"}
    raw = json.dumps({"type": "subscription_authorized_payment", "data": {"id": "777"}}).encode()
    service.handle_webhook("mercadopago", _mp_signed("777"), raw, {})
    assert service.store.payments("acme")[0]["amount"] == 45000.0
    with pytest.raises(BillingError) as bad:
        service.handle_webhook("mercadopago", _mp_signed("777", secret="otro"), raw, {})
    assert bad.value.status_code == 401

    service.cancel("acme")
    assert json.loads(api.requests[-1].content) == {"status": "cancelled"} and service.store.get("acme")["cancel_at_period_end"]


def test_manual_payment_and_admin_overview(ctx) -> None:
    tmp, clock, api = ctx
    service = _service(tmp, clock, api)
    out = service.checkout("acme", "org-1", plan_key="escala", currency="USD", email=None, success_url="https://a", cancel_url="https://b",
                           provider="manual")
    assert out["url"] is None and "cuenta 123" in out["instructions"]
    service.record_manual_payment("acme", amount=449, currency="USD", months=1)
    sub = service.store.get("acme")
    assert sub["plan_key"] == "escala" and sub["status"] == "active" and sub["current_period_end"] == pytest.approx(clock.now + 30 * DAY)
    overview = service.overview(["acme", "otra"])
    assert overview["tenants"] == 2 and overview["mrr"] == {"USD": 449.0} and overview["by_status"]["active"] == 2
    clock.now += 34 * DAY  # vencio el mes pagado y la gracia
    assert service.effective_status(service.store.get("acme")) == "past_due"
    with pytest.raises(BillingError):
        service.admin_update("acme", {"plan_key": "no-existe"})


def test_routes_tenant_view_and_platform_guard(monkeypatch) -> None:
    from test_fase15_observability import _load_app, _setup_agent, _tmp_db

    client = _load_app(monkeypatch, _tmp_db())
    _headers, internal, agent_id, _org = _setup_agent(client)
    view = client.get("/internal/ai/billing", headers=internal).json()
    assert view["subscription"]["plan_key"] == "interno" and any(plan["key"] == "inicial" for plan in view["plans"])
    assert client.get("/internal/ai/platform/overview", headers=internal).status_code == 403
    platform = {**internal, "X-Company-Id": "__platform__"}
    tenants = client.get("/internal/ai/platform/tenants", headers=platform).json()["items"]
    assert [item["company_id"] for item in tenants] == ["org-f15"] and tenants[0]["name"] == "Org F15"
    assert client.put("/internal/ai/platform/tenants/org-f15", headers=platform, json={"status": "suspended"}).status_code == 200
    reply = client.post(f"/internal/ai/agents/{agent_id}/chat", headers=internal, json={"message": "hola", "session_id": "s1"}).json()
    assert reply["route"] == "tenant_limit" and reply["route_reason"] == "suspended"
    assert client.post("/public/billing/webhooks/stripe", content=b"{}").status_code == 404  # sin credenciales: no configurado
