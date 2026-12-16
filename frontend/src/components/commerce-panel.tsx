"use client";

/* Fase 22: comercio del agente (Herramientas > Comercio): tienda del tenant, flujo de compra, capacidades y etapas efectivas. */

import "./store-connections.css";
import "./commerce-panel.css";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { type AgentCommerceView, getAgentCommerce, saveAgentCommerce } from "@/lib/commerce-api";
import { type FlowPayload, listFlows } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import { providerBrand } from "@/lib/commerce-providers";
import { ProviderBadge } from "./provider-badge";

const SOURCE_LABEL: Record<AgentCommerceView["source"], string> = {
  connection: "Conexión de tienda del tenant",
  legacy_env: "Configuración antigua (CLUBHX_*)",
  none: "Sin tienda",
  disabled: "Comercio desactivado",
  incomplete: "Conexión incompleta",
};
const CAP_LABEL: Record<string, string> = {
  supports_otp_auth: "OTP",
  supports_payment_link: "Link de pago",
  supports_shareable_cart: "Carrito compartible",
  supports_order_status: "Estado de pedidos",
  supports_documents: "Boleta / factura",
  supports_whatsapp_send: "WhatsApp",
  supports_payment_options: "Medios de pago en el chat",
  supports_shipping_quote: "Cotización de despacho",
};

export function CommercePanel({ agentId, companyId, orgId }: { agentId: string; companyId?: string; orgId: string | null }) {
  const [view, setView] = useState<AgentCommerceView | null>(null);
  const [flows, setFlows] = useState<FlowPayload[]>([]);
  const [draft, setDraft] = useState<{ enabled: boolean; connection_id: string | null; flow_id: string | null }>({ enabled: true, connection_id: null, flow_id: null });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const scope = { companyId, orgId: orgId ?? undefined };

  const load = useCallback(async () => {
    const token = readSession()?.accessToken;
    if (!token || !orgId || !companyId) return;
    try {
      const [payload, flowList] = await Promise.all([getAgentCommerce(token, agentId, { companyId, orgId }), listFlows(token, { orgId, companyId })]);
      setView(payload);
      setDraft(payload.settings);
      setFlows(flowList);
    } catch (exc) {
      setMessage({ ok: false, text: exc instanceof Error ? exc.message : "No se pudo cargar el comercio" });
    }
  }, [agentId, companyId, orgId]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  // Fase 23: tambien los flujos propios de un proveedor ([flujo-compra:shopify]).
  const commerceFlows = flows.filter((flow) => flow.description.includes("[flujo-compra"));
  const effectiveFlowId = draft.flow_id ?? view?.workflow?.flow_id ?? null;
  const effectiveFlow = view?.workflows.find((flow) => flow.flow_id === view?.workflow?.flow_id);

  const save = async (next = draft) => {
    const token = readSession()?.accessToken;
    if (!token) return;
    setBusy(true);
    try {
      const saved = await saveAgentCommerce(token, agentId, scope, next);
      setView(saved);
      setDraft(saved.settings);
      setMessage({ ok: true, text: "Comercio del agente guardado." });
    } catch (exc) {
      setMessage({ ok: false, text: exc instanceof Error ? exc.message : "No se pudo guardar" });
    } finally {
      setBusy(false);
    }
  };

  const flowHref = (flowId: string) => `/flows/${flowId}${orgId ? `?org=${encodeURIComponent(orgId)}` : ""}`;

  return (
    <section className="ds-panel ht-panel ha-col-12 cp-root" aria-label="Comercio" data-testid="commerce-panel">
      <div className="ht-panel-head">
        <span className="ds-label">Comercio · tienda y flujo de compra</span>
        {view?.connection ? <ProviderBadge brand={providerBrand(view.connection.provider_key)} size="sm" /> : null}
        {view ? <span className={`sc-status${view.source === "connection" ? " is-ok" : " is-warn"}`}>{SOURCE_LABEL[view.source]}</span> : null}
      </div>
      {message ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`} role="status">{message.text}</p> : null}
      {view ? (
        <>
          <div className="cp-grid">
            <label className="cp-field">
              <span>Tienda del tenant</span>
              <select className="ht-input" value={draft.connection_id ?? ""} onChange={(e) => setDraft({ ...draft, connection_id: e.target.value || null })}>
                <option value="">{view.source === "legacy_env" ? "Configuración antigua (CLUBHX_*)" : "Sin tienda"}</option>
                {view.connections.map((store) => (
                  <option key={store.connection_id} value={store.connection_id}>
                    {store.label} · {store.provider_label}{store.status !== "active" ? " (incompleta)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="cp-field">
              <span>Flujo de compra</span>
              <select className="ht-input" value={draft.flow_id ?? ""} onChange={(e) => setDraft({ ...draft, flow_id: e.target.value || null })}>
                <option value="">Automático (flujo del proveedor de la tienda o el genérico)</option>
                {view.workflows.map((flow) => (
                  <option key={flow.flow_id} value={flow.flow_id}>{flow.flow_name ?? flow.flow_id} · v{flow.version}</option>
                ))}
              </select>
            </label>
            <label className="cp-check">
              <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />
              <span>Comercio activo en el chat</span>
            </label>
            <div className="cp-actions">
              <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy} onClick={() => void save()}>
                <i className="pi pi-save" aria-hidden="true" /> Guardar
              </button>
              {commerceFlows.length ? (
                <Link className="ds-btn ds-btn--outline ds-btn--sm" href={flowHref(effectiveFlowId ?? commerceFlows[0].flow_id)}>
                  <i className="pi pi-sitemap" aria-hidden="true" /> Abrir flujo de compra
                </Link>
              ) : (
                <span className="tc-msg">Este tenant no tiene un flujo de compra publicado.</span>
              )}
            </div>
          </div>
          {view.workflow ? (
            <p className="tc-note" data-testid="commerce-effective-flow">
              Flujo en uso: <strong>{effectiveFlow?.flow_name ?? (view.workflow.flow_id ? view.workflow.flow_id : "etapas por defecto")}</strong>{" "}
              {effectiveFlow ? <ProviderBadge brand={providerBrand(effectiveFlow.provider_key ?? "")} size="sm" warning={effectiveFlow.provider_key ? undefined : "Asigna una tienda"} /> : null}
              {view.workflow.flow_id ? ` · v${view.workflow.version}` : ""}
              {view.workflow_binding === "automatico" ? " · vinculado automáticamente por la tienda" : view.workflow_binding === "explicito" ? " · elegido para este agente" : ""}
            </p>
          ) : null}
          {view.warnings.map((warning) => (
            <p key={warning} className="tc-msg tc-msg--error">{warning}</p>
          ))}
          {view.capabilities ? (
            <div className="sc-chips" aria-label="Capacidades de la tienda">
              {Object.entries(view.capabilities).map(([key, on]) => (
                <span key={key} className={`sc-cap${on ? " is-on" : ""}`}>{on ? "✓" : "–"} {CAP_LABEL[key] ?? key}</span>
              ))}
            </div>
          ) : null}
          {view.workflow ? (
            <ol className="cp-stages" aria-label="Etapas efectivas">
              {view.workflow.stages.map((stage) => (
                <li key={stage.key} className={stage.enabled ? "is-on" : "is-off"}>
                  <span className="cp-stage-name">{stage.label}</span>
                  <span className="cp-stage-meta">
                    {stage.enabled ? (stage.tool || "sin herramienta") : `apagada${stage.default_value ? ` · ${stage.default_value}` : ""}`}
                    {stage.message ? " · mensaje propio" : ""}
                  </span>
                </li>
              ))}
            </ol>
          ) : null}
        </>
      ) : !orgId ? (
        <p className="tc-note">No se pudo determinar el tenant del agente.</p>
      ) : null}
    </section>
  );
}
