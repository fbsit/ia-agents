"""
Aplica el flujo de compra (definicion en BD + capacidades del proveedor) alrededor del motor del checkout,
sin tocar sus reglas internas:

1. prefill: etapas apagadas o sin capacidad dejan su valor por defecto en el estado (autenticacion
   omitida, documento = boleta) para que el motor no las pida.
2. GuardedProvider: envuelve al proveedor; una herramienta de una etapa apagada se bloquea; en simulacion
   las herramientas que escriben se bloquean salvo confirmacion; cada llamada queda en la traza.
3. postprocess: si el motor igual quedo en una etapa apagada (documento) avanza a la siguiente; aplica el
   mensaje propio de la etapa y el comportamiento por canal (link de pago en el chat vs redireccion).
"""

from __future__ import annotations

import time
from typing import Any

from clasificacion_langchain.commerce.domain.workflow import WorkflowDefinition, stage_for_payload
from clasificacion_langchain.commerce.infrastructure.tracing import CommerceTrace

SKIP_TEXT = {"shipping": "El despacho se calcula al pagar.", "payment": "El pago se realiza en el checkout de la tienda."}
WRITE_TOOLS = {"create_payment_link", "create_order", "create_order_draft", "send_verification_code", "verify_verification_code"}


def _summarize(value: Any, limit: int = 600) -> Any:
    import json

    text = json.dumps(value, ensure_ascii=False, default=str)
    return value if len(text) <= limit else text[:limit] + "...[recortado]"


def _usage_events(tool: str, data: dict[str, Any]) -> list[tuple[str, str]]:
    """(tipo de evento, referencia idempotente) que deja en el libro de uso una escritura exitosa en la tienda."""
    events: list[tuple[str, str]] = []
    cart = str(data.get("cart_id") or "")
    link = str(data.get("payment_url") or data.get("checkout_url") or data.get("public_url") or data.get("invoice_url") or "")
    if tool == "create_order_draft" and data.get("mode") != "checkout":
        reference = str(data.get("draft_order_id") or data.get("order_reference") or data.get("order_id") or "")
        if reference:
            events.append(("commerce_draft_order", reference))
    if cart:
        events.append(("commerce_cart", cart))
    if link:
        events.append(("commerce_checkout_link", link))
    return events


class GuardedProvider:
    def __init__(self, inner: Any, workflow: WorkflowDefinition, trace: CommerceTrace, *, simulate: bool = False, allow_writes: bool = False,
                 usage_context: dict[str, Any] | None = None) -> None:
        self._inner = inner
        self._workflow = workflow
        self._trace = trace
        self._simulate = simulate
        self._allow_writes = allow_writes
        self._usage = usage_context or {}
        self.calls: list[dict[str, Any]] = []

    def _record_usage(self, tool: str, data: Any) -> None:
        """Fase 23: carrito creado, link de checkout entregado y borrador de pedido van al libro de uso (idempotentes)."""
        if not self._usage.get("company_id") or not isinstance(data, dict):
            return
        from clasificacion_langchain.usage import record as record_usage

        session = str(self._usage.get("session_id") or "")
        for event_type, reference in _usage_events(tool, data):
            scope = f":{session}" if event_type == "commerce_checkout_link" else ""
            record_usage(company_id=self._usage["company_id"], org_id=self._usage.get("org_id") or "", agent_id=self._usage.get("agent_id"),
                         event_type=event_type, idempotency_key=f"{event_type}:{self._usage['company_id']}:{reference}{scope}"[:300],
                         meta={"tool": tool, "provider": getattr(self._inner, "provider_key", ""), "simulate": self._simulate})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _blocked(self, stage_key: str | None, tool: str, reason: str, message: str, arguments: Any) -> dict[str, Any]:
        self._trace.add(stage_key=stage_key, status="blocked", kind=f"herramienta {tool}", input=_summarize(arguments), error=message, reason=reason)
        self.calls.append({"tool": tool, "status": "blocked", "reason": reason})
        return {"ok": False, "error": reason, "message": message, "data": {}}

    def execute_canonical(self, *, tenant_id: str, tool: str, channel: str, user_id: str | None, arguments: dict[str, Any]) -> dict[str, Any]:
        stage = self._workflow.for_tool(tool)
        stage_key = stage.key if stage else None
        if stage is not None and not stage.enabled:
            return self._blocked(stage_key, tool, "stage_disabled", f"La etapa '{stage.label}' esta desactivada en el flujo de compra", arguments)
        if self._simulate and tool in WRITE_TOOLS and not self._allow_writes:
            return self._blocked(stage_key, tool, "write_not_confirmed", "Simulacion: la herramienta escribe en la tienda y no se confirmo", arguments)
        started = time.perf_counter()
        try:
            result = self._inner.execute_canonical(tenant_id=tenant_id, tool=tool, channel=channel, user_id=user_id, arguments=arguments)
        except Exception as exc:
            self._trace.add(stage_key=stage_key, status="error", kind=f"herramienta {tool}", input=_summarize(arguments), error=str(exc)[:300],
                            duration_ms=int((time.perf_counter() - started) * 1000))
            self.calls.append({"tool": tool, "status": "error"})
            raise
        ok = not (isinstance(result, dict) and result.get("ok") is False)
        self._trace.add(stage_key=stage_key, status="ok" if ok else "error", kind=f"herramienta {tool}", input=_summarize(arguments),
                        output=_summarize(result), error=None if ok else str((result or {}).get("message") or (result or {}).get("error") or "")[:300],
                        duration_ms=int((time.perf_counter() - started) * 1000))
        self.calls.append({"tool": tool, "status": "ok" if ok else "error"})
        if ok and tool in {"create_payment_link", "create_order_draft", "create_order"}:
            self._record_usage(tool, (result or {}).get("data") if isinstance((result or {}).get("data"), dict) else result)
        return result

    def create_shopping_list(self, **kwargs: Any) -> dict[str, Any]:
        if self._simulate and not self._allow_writes:
            return self._blocked("order", "create_checkout_link", "write_not_confirmed", "Simulacion: no se creo el link de checkout", kwargs)
        started = time.perf_counter()
        result = self._inner.create_shopping_list(**kwargs)
        self._trace.add(stage_key="order", status="ok", kind="link de checkout", input=_summarize(kwargs), output=_summarize(result),
                        duration_ms=int((time.perf_counter() - started) * 1000))
        self._record_usage("create_checkout_link", result)
        return result

    def contracts(self) -> dict[str, Any]:
        return self._inner.contracts()


def prefill_fields(workflow: WorkflowDefinition, summary: Any) -> dict[str, Any]:
    """Campos del estado que el flujo fija antes del turno (etapas apagadas)."""
    fields: dict[str, Any] = {}
    auth = workflow.stages["auth"]
    order = workflow.stages["order"]
    if (not auth.enabled or not order.guards.get("require_auth", True)) and not getattr(summary, "customer_authenticated", False):
        fields["customer_authenticated"] = True
    document = workflow.stages["document"]
    if not document.enabled and not str(getattr(summary, "invoice_type", "") or "").strip():
        fields["invoice_type"] = document.default_value or "boleta"
    return fields


def postprocess(payload: dict[str, Any], workflow: WorkflowDefinition, channel: str, trace: CommerceTrace) -> dict[str, Any]:
    stage_key = stage_for_payload(payload)
    document = workflow.stages["document"]
    if stage_key == "document" and not document.enabled:
        kind = document.default_value or "boleta"
        payload = {**payload, "answer": f"Se emite {kind}. Si esta correcto, confirmamelo y te genero el siguiente paso.",
                   "intent_label": "invoice_summary_ready", "checkout_stage": "order_summary_pending", "pending_next_step": "order_confirmation",
                   "workflow_action": {"type": "invoice_summary_ready", "invoice_type": kind}}
        trace.add(stage_key="document", status="skipped", kind="stage", reason=f"Etapa apagada: se asume {kind}")
        stage_key = "review"
    if stage_key in SKIP_TEXT and not workflow.stages[stage_key].enabled:
        # Fase 23: despacho / pago apagados (p. ej. Shopify: los resuelve su checkout) -> se avanza a la revision.
        skipped = workflow.stages[stage_key]
        note = skipped.message.replace("{respuesta}", "").strip() or SKIP_TEXT[stage_key]
        payload = {**payload, "answer": f"{note} Si esta todo correcto, confirmamelo y te genero el link para pagar.",
                   "intent_label": "order_summary_ready", "checkout_stage": "order_summary_pending", "pending_next_step": "order_confirmation",
                   "workflow_action": {"type": "order_summary_ready", "skipped_stage": stage_key}}
        trace.add(stage_key=stage_key, status="skipped", kind="stage", reason=f"Etapa apagada: {note}")
        stage_key = "review"
    stage = workflow.stages.get(stage_key or "")
    if stage is not None and stage.message.strip():
        original = str(payload.get("answer") or "")
        payload = {**payload, "answer": stage.message.replace("{respuesta}", original).strip()}
    order = workflow.stages["order"]
    redirect = str(payload.get("redirect_to") or "").strip()
    kind = "whatsapp" if "whatsapp" in str(channel or "") else "web"
    if redirect and order.channel_behavior.get(kind) == "payment_link_in_chat":
        payload = {**payload, "answer": f"{payload.get('answer') or ''}\n\nLink de pago: {redirect}".strip(), "redirect_to": None}
    return {**payload, "_flow_stage": stage_key}
