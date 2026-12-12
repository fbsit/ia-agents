"use client";

/* Fase 24: Agente > Deploy > WhatsApp. El numero ahora es una conexion del tenant (Tenant > Conexiones > WhatsApp):
   aqui solo se resume cual atiende este agente y se muestra, en solo lectura, la configuracion antigua por agente. */

import "./tenant-connections.css";
import "./whatsapp-connection.css";
import Link from "next/link";
import { useEffect, useState } from "react";
import { type WhatsAppConnection, listWhatsAppConnections } from "@/lib/whatsapp-api";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

type Legacy = { phone_number_id: string | null; business_account_id: string | null; webhook_url?: string | null; updated_at?: string | null } | null;

export function WhatsAppAgentSummary({ agentId, companyId, legacy }: { agentId: string; companyId?: string; legacy: Legacy }) {
  const [state, setState] = useState<{ orgId: string | null; connection: WhatsAppConnection | null; error: string } | null>(null);

  useEffect(() => {
    const token = readSession()?.accessToken;
    if (!token) return;
    let cancelled = false;
    const load = async () => {
      try {
        const orgs = await listOrganizations(token);
        const org = orgs.find((item) => item.company_id === companyId) ?? null;
        if (!org) {
          if (!cancelled) setState({ orgId: null, connection: null, error: "" });
          return;
        }
        const payload = await listWhatsAppConnections(token, { orgId: org.org_id, companyId: org.company_id });
        if (!cancelled) setState({ orgId: org.org_id, connection: payload.items.find((item) => item.agent_id === agentId) ?? null, error: "" });
      } catch (exc) {
        if (!cancelled) setState({ orgId: null, connection: null, error: exc instanceof Error ? exc.message : "No se pudo cargar WhatsApp" });
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [agentId, companyId]);

  const connection = state?.connection ?? null;
  const href = state?.orgId ? `/tenants/${encodeURIComponent(state.orgId)}?tab=conexiones` : "/tenants";

  return (
    <div className="dp-form" data-testid="whatsapp-agent-summary">
      {state?.error ? <p className="tc-msg tc-msg--error">{state.error}</p> : null}
      {!state ? <p className="dp-muted">Cargando conexión de WhatsApp…</p> : null}
      {state && connection ? (
        <dl className="wa-status">
          <div><dt>Número</dt><dd className="is-ok">{connection.display_phone || connection.phone_number_id}</dd></div>
          <div><dt>Conexión</dt><dd>{connection.label}</dd></div>
          <div><dt>Verificado por Meta</dt><dd className={connection.status.verified_at ? "is-ok" : "is-warn"}>{connection.status.verified_at ? "Sí" : "Aún no"}</dd></div>
          <div><dt>Access token</dt><dd className={connection.has_access_token ? "is-ok" : "is-warn"}>{connection.has_access_token ? "Guardado" : "Falta"}</dd></div>
        </dl>
      ) : null}
      {state && !connection ? (
        <p className="dp-muted">Este agente no responde ningún número de WhatsApp. Conecta el número del tenant y elige este agente en Conexiones.</p>
      ) : null}
      <div className="tc-actions">
        <Link className="ds-btn ds-btn--outline dp-btn" href={href}>
          <i className="pi pi-whatsapp" aria-hidden="true" /> {connection ? "Gestionar en Conexiones del tenant" : "Conectar en Conexiones del tenant"}
        </Link>
      </div>
      {legacy?.phone_number_id ? (
        <div className="wa-urls">
          <span className="ds-label">Configuración antigua por agente (solo lectura)</span>
          <p className="dp-muted">
            Phone Number ID {legacy.phone_number_id}
            {legacy.business_account_id ? ` · WABA ${legacy.business_account_id}` : ""}
            {legacy.webhook_url ? ` · Webhook heredado: ${legacy.webhook_url}` : ""}. Sigue funcionando mientras Meta apunte a esa URL.
          </p>
        </div>
      ) : null}
    </div>
  );
}
