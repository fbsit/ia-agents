"""
Planes y cobro (billing/), via gateway firmado salvo el webhook de los proveedores de pago.

Tenant (/api/internal/ai/..., tenant resuelto por Spring):
- GET  /billing                      plan, estado, limites, uso del mes, planes y medios de pago disponibles, pagos
- POST /billing/checkout             {plan_key, currency, provider?, email?, success_url, cancel_url} -> url del proveedor
- POST /billing/cancel               cancela al final del periodo pagado

Webhook publico (firmado por el proveedor):
- POST /public/billing/webhooks/{provider}   stripe | mercadopago

Admin de la plataforma (Spring verifica PLATFORM_ADMIN_EMAILS y firma con company_id "__platform__"):
- GET  /platform/overview            empresas por estado, ingreso mensual recurrente por moneda, ultimos pagos y eventos
- GET  /platform/tenants             cada empresa con plan, estado, limites y uso
- PUT  /platform/tenants/{company_id}            {plan_key?, status?, limits_override?, note?, trial_end?}
- POST /platform/tenants/{company_id}/payments   pago manual {amount, currency, months, plan_key?, note?}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.billing import BillingError

from ..dependencies import get_runtime
from .internal import internal_context

router = APIRouter(prefix="/internal/ai", tags=["billing"])
public_router = APIRouter(prefix="/public/billing", tags=["billing-webhooks"])

PLATFORM_COMPANY = "__platform__"


class CheckoutPayload(BaseModel):
    plan_key: str
    currency: str = Field(min_length=3, max_length=3)
    provider: str | None = None
    email: str | None = None
    success_url: str
    cancel_url: str


class TenantUpdatePayload(BaseModel):
    plan_key: str | None = None
    status: str | None = None
    limits_override: dict[str, Any] | None = None
    note: str | None = None
    trial_end: float | None = None


class ManualPaymentPayload(BaseModel):
    amount: float
    currency: str = Field(min_length=3, max_length=3)
    months: int = 1
    plan_key: str | None = None
    note: str | None = None


def _billing(request: Request):
    service = getattr(get_runtime(request), "billing_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="El cobro no esta disponible en este motor")
    return service


def _forget(request: Request, company_id: str) -> None:
    guard = getattr(get_runtime(request), "tenant_guard", None)
    if guard is not None:
        guard.forget(company_id)


def _fail(exc: BillingError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/billing")
def billing_view(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    return _billing(request).view(context[0])


@router.post("/billing/checkout")
def billing_checkout(payload: CheckoutPayload, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    for url in (payload.success_url, payload.cancel_url):
        if not url.startswith(("https://", "http://")):
            raise HTTPException(status_code=400, detail="Las URL de retorno deben empezar con http(s)://")
    try:
        return _billing(request).checkout(company_id, org_id, plan_key=payload.plan_key, currency=payload.currency, email=payload.email,
                                          success_url=payload.success_url, cancel_url=payload.cancel_url, provider=payload.provider)
    except BillingError as exc:
        raise _fail(exc) from exc


@router.post("/billing/cancel")
def billing_cancel(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    try:
        result = _billing(request).cancel(context[0])
    except BillingError as exc:
        raise _fail(exc) from exc
    _forget(request, context[0])
    return result


@public_router.post("/webhooks/{provider}")
async def billing_webhook(provider: str, request: Request) -> dict:
    raw = await request.body()
    try:
        result = _billing(request).handle_webhook(provider, dict(request.headers), raw, dict(request.query_params))
    except BillingError as exc:
        raise _fail(exc) from exc
    for event in result.get("events") or []:
        if event.get("company_id"):
            _forget(request, event["company_id"])
    return result


# ------------------------------------------------------------------ admin de la plataforma
def _platform(context: tuple[str, str, str, str]) -> None:
    if context[0] != PLATFORM_COMPANY:
        raise HTTPException(status_code=403, detail="Solo para administradores de la plataforma")


def _company_ids(request: Request) -> list[str]:
    runtime = get_runtime(request)
    return sorted({agent.company_id for agent in runtime.agent_service.repository.list_all_agents()})


@router.get("/platform/overview")
def platform_overview(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    _platform(context)
    return _billing(request).overview(_company_ids(request))


@router.get("/platform/tenants")
def platform_tenants(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    _platform(context)
    service = _billing(request)
    return {"items": service.tenants(_company_ids(request)), "plans": [plan.public_view() for plan in service.plans.values()]}


@router.put("/platform/tenants/{company_id}")
def platform_update_tenant(company_id: str, payload: TenantUpdatePayload, request: Request,
                           context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    _platform(context)
    try:
        result = _billing(request).admin_update(company_id, payload.model_dump(exclude_unset=True))
    except BillingError as exc:
        raise _fail(exc) from exc
    _forget(request, company_id)
    return result


@router.post("/platform/tenants/{company_id}/payments")
def platform_manual_payment(company_id: str, payload: ManualPaymentPayload, request: Request,
                            context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    _platform(context)
    try:
        result = _billing(request).record_manual_payment(company_id, amount=payload.amount, currency=payload.currency, months=payload.months,
                                                         plan_key=payload.plan_key, note=payload.note)
    except BillingError as exc:
        raise _fail(exc) from exc
    _forget(request, company_id)
    return result
