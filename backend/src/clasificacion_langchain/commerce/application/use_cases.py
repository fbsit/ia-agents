"""
Caso de uso principal: atender un mensaje de compra (antes estaba dentro de AgentService._resolve_commerce_answer).

Resuelve el proveedor del agente (conexion de tienda del tenant o compatibilidad ClubHx), carga el flujo de
compra publicado (o los defaults), aplica capacidades, ejecuta el motor y deja la traza en flow_executions.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from clasificacion_langchain.commerce.domain.workflow import WorkflowDefinition, default_workflow, enforce_mandatory, stage_for_payload
from clasificacion_langchain.commerce.infrastructure.provider_factory import ProviderFactory
from clasificacion_langchain.commerce.infrastructure.tracing import CommerceTrace, record_trace

from .workflow_engine import GuardedProvider, postprocess, prefill_fields

logger = logging.getLogger(__name__)


@dataclass
class CommerceTurn:
    payload: dict[str, Any] | None
    answer_text: str = ""
    workflow: WorkflowDefinition | None = None
    trace: dict[str, Any] | None = None
    source: str = "none"
    calls: list[dict[str, Any]] = field(default_factory=list)


class CommerceService:
    def __init__(self, *, factory: ProviderFactory, workflows: Any, execution_service: Any = None) -> None:
        self.factory = factory
        self.workflows = workflows
        self.execution_service = execution_service

    def workflow_for(self, agent: Any, provider: Any, flow_id: str | None) -> WorkflowDefinition:
        definition = None
        if self.workflows is not None:
            definition = self.workflows.get(company_id=agent.company_id, org_id=agent.org_id, flow_id=flow_id,
                                            provider_key=str(getattr(provider, "provider_key", "") or "") or None)
        definition = enforce_mandatory(definition or default_workflow())
        capabilities = provider.capabilities() if hasattr(provider, "capabilities") else None
        return definition.effective(capabilities) if capabilities is not None else definition

    def handle(self, *, agent_service: Any, agent: Any, message: str, company_id: str, session_id: str, channel: str, user_id: str,
               role_context: Any, simulate: bool = False, allow_writes: bool = False, transport: Any = None) -> CommerceTurn:
        from clasificacion_langchain.commerce.application import resolvers, routing
        from clasificacion_langchain.commerce.application.helpers import agent_summary_context, agent_workflow_state

        resolved = self.factory.resolve(agent, company_id, transport=transport)
        if resolved.provider is None:
            return CommerceTurn(None, source=resolved.source)
        workflow = self.workflow_for(agent, resolved.provider, (resolved.settings or {}).get("flow_id"))
        trace = CommerceTrace(workflow)
        summary = agent_service.get_session_summary(company_id, agent.agent_id, session_id)
        before = stage_for_payload({"checkout_stage": summary.checkout_stage}) or "discovery"
        fields = prefill_fields(workflow, summary)
        if fields:
            agent_service.update_session_summary(company_id=company_id, agent_id=agent.agent_id, session_id=session_id, **fields)
            if "customer_authenticated" in fields:
                trace.add(stage_key="auth", status="skipped", kind="stage",
                          reason="Etapa apagada en el flujo o sin capacidad del proveedor: se omite la autenticacion")
            if "invoice_type" in fields:
                trace.add(stage_key="document", status="skipped", kind="stage",
                          reason=f"Etapa apagada en el flujo o sin capacidad del proveedor: documento = {fields['invoice_type']}")
        guarded = GuardedProvider(resolved.provider, workflow, trace, simulate=simulate, allow_writes=allow_writes,
                                  usage_context={"company_id": agent.company_id, "org_id": agent.org_id, "agent_id": agent.agent_id,
                                                 "session_id": session_id})

        def bind(func: Any) -> Any:
            return partial(func, agent_service=agent_service) if "agent_service" in inspect.signature(func).parameters else func

        try:
            payload = routing.resolve_shared_commerce_payload(
                company_id=company_id, agent_id=agent.agent_id, user_id=user_id, session_id=session_id, message=message, channel=channel,
                clubhx_tools_client=guarded, intent_label=None,
                response_style_context=(
                    f"objective={role_context.objective}\ntone={role_context.tone}\nrules={role_context.system_rules}\n"
                    f"summary={agent_summary_context(company_id, agent.agent_id, session_id, agent_service)}"
                ),
                workflow_state=agent_workflow_state(company_id, agent.agent_id, session_id, agent_service),
                agent_service=agent_service,
                resolve_affirmative_followup=bind(resolvers.resolve_affirmative_workflow_followup),
                resolve_greeting_followup=bind(resolvers.resolve_greeting_workflow_followup),
                resolve_workflow_resume=bind(resolvers.resolve_workflow_resume_followup),
                legacy_preflight=bind(resolvers.legacy_checkout_preflight_response),
                resolve_checkout_followup=bind(resolvers.resolve_checkout_workflow_followup),
                update_memory=bind(resolvers.update_agent_memory_from_payload),
                fetch_addresses=bind(resolvers.fetch_saved_addresses_for_user),
                create_address=bind(resolvers.create_address_for_user),
                process_reminders=bind(resolvers.process_workflow_reminders_once),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent_commerce_router_failed agent_id=%s company_id=%s session_id=%s detail=%s", agent.agent_id, company_id, session_id, exc)
            trace.add(stage_key=before, status="error", kind="stage", error=str(exc)[:300])
            result = trace.result(output={"error": str(exc)[:300]}, status="failed")
            self._record(agent, workflow, result, message, session_id, simulate)
            return CommerceTurn(None, workflow=workflow, trace=result, source=resolved.source, calls=guarded.calls)
        if not isinstance(payload, dict):
            trace.add(stage_key=before, status="skipped", kind="stage", reason="El mensaje no es parte de una compra: responde el agente (RAG)")
            result = trace.result(output={"handled": False})
            self._record(agent, workflow, result, message, session_id, simulate)
            return CommerceTurn(None, workflow=workflow, trace=result, source=resolved.source, calls=guarded.calls)
        payload = postprocess(payload, workflow, channel, trace)
        after = payload.pop("_flow_stage", None) or before
        trace.add(stage_key=after, status="ok", kind="stage", input={"desde": before, "mensaje": message[:200]},
                  output={"etapa": after, "checkout_stage": payload.get("checkout_stage"), "respuesta": str(payload.get("answer") or "")[:400]})
        result = trace.result(output={"stage": after, "answer": str(payload.get("answer") or "")[:1000], "checkout_stage": payload.get("checkout_stage")})
        self._record(agent, workflow, result, message, session_id, simulate)
        return CommerceTurn(payload, workflow=workflow, trace=result, source=resolved.source, calls=guarded.calls)

    def _record(self, agent: Any, workflow: WorkflowDefinition, result: dict[str, Any], message: str, session_id: str, simulate: bool) -> None:
        try:
            record_trace(self.execution_service, agent=agent, flow_id=workflow.flow_id, version=workflow.version, result=result, message=message,
                         session_id=session_id, mode="commerce_debug" if simulate else "commerce")
        except Exception as exc:  # noqa: BLE001
            logger.warning("commerce_trace_record_failed detail=%s", exc)
