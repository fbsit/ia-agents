"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { agentModuleHref, type ModuleKey } from "@/components/agent-module-tabs";
import {
  getAgentWhatsAppConfig,
  getAgentWidgetConfig,
  listAgents,
  listConversations,
  type AgentPayload,
  type AgentWhatsAppConfigPayload,
  type AgentWidgetConfigPayload,
  type ConversationSummaryPayload,
} from "@/lib/platform-api";
import { readSession } from "@/lib/session";

/* ---------- Datos compartidos del detalle de agente ---------- */

/** Limite maximo aceptado por el endpoint de conversaciones. */
export const CONVERSATIONS_FETCH_LIMIT = 200;

export type AgentOverview = {
  agent: AgentPayload | null;
  widget: AgentWidgetConfigPayload | null;
  whatsapp: AgentWhatsAppConfigPayload | null;
  conversations: ConversationSummaryPayload[] | null;
  loading: boolean;
};

const EMPTY_OVERVIEW: AgentOverview = {
  agent: null,
  widget: null,
  whatsapp: null,
  conversations: null,
  loading: true,
};

function settledValue<T>(result: PromiseSettledResult<T>): T | null {
  return result.status === "fulfilled" ? result.value : null;
}

/**
 * Carga la informacion basica del agente usando solo funciones existentes de platform-api.
 * Los errores se ignoran a proposito: cada pagina mantiene su propio manejo de sesion/errores.
 */
export async function loadAgentOverview(
  accessToken: string,
  agentId: string,
  query: { companyId?: string; orgId?: string }
): Promise<Omit<AgentOverview, "loading">> {
  const [agentsRes, widgetRes, whatsappRes, conversationsRes] = await Promise.allSettled([
    listAgents(accessToken, query),
    getAgentWidgetConfig(accessToken, agentId, query),
    getAgentWhatsAppConfig(accessToken, agentId, query),
    listConversations(accessToken, agentId, { ...query, limit: CONVERSATIONS_FETCH_LIMIT }),
  ]);
  const agents = settledValue(agentsRes);
  return {
    agent: agents?.find((item) => item.agent_id === agentId) ?? null,
    widget: settledValue(widgetRes),
    whatsapp: settledValue(whatsappRes),
    conversations: settledValue(conversationsRes),
  };
}

function useAgentOverview(agentId: string, companyId: string | undefined, orgId: string | undefined, enabled: boolean) {
  const [overview, setOverview] = useState<AgentOverview>(EMPTY_OVERVIEW);

  useEffect(() => {
    if (!enabled) {
      return;
    }
    let cancelled = false;
    const load = async () => {
      const session = readSession();
      if (!session) {
        return;
      }
      const data = await loadAgentOverview(session.accessToken, agentId, { companyId, orgId });
      if (!cancelled) {
        setOverview({ ...data, loading: false });
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [agentId, companyId, orgId, enabled]);

  return overview;
}

/* ---------- Derivaciones (solo a partir de datos reales) ---------- */

export type StatusTone = "ok" | "warn" | "muted" | "danger";

export function agentDetailStatus(agent: AgentPayload | null): { tone: StatusTone; label: string } {
  if (!agent) {
    return { tone: "muted", label: "Cargando" };
  }
  if (agent.indexed_at) {
    return { tone: "ok", label: "Indexado y operativo" };
  }
  if (agent.documents_count > 0) {
    return { tone: "warn", label: "Indexación pendiente" };
  }
  return { tone: "muted", label: "Sin documentos" };
}

export function isWidgetLive(widget: AgentWidgetConfigPayload | null): boolean {
  return Boolean(widget?.widget_token) && (widget?.allowed_origins.length ?? 0) > 0;
}

export function isWhatsAppLive(whatsapp: AgentWhatsAppConfigPayload | null): boolean {
  return Boolean(whatsapp?.phone_number_id) && Boolean(whatsapp?.verify_token);
}

export function formatShortDate(value: string | null | undefined): string {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "--";
  }
  return date.toLocaleDateString("es-CL", { day: "2-digit", month: "short", year: "numeric" });
}

/* ---------- Componente ---------- */

type AgentDetailHeaderProps = {
  agentId: string;
  companyId?: string;
  orgId?: string;
  active: ModuleKey;
  /** Si la pagina ya cargo los datos, se reutilizan y el header no vuelve a pedirlos. */
  overview?: AgentOverview;
};

function formatRelative(value: string | null | undefined): string {
  if (!value) {
    return "--";
  }
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) {
    return "--";
  }
  const minutes = Math.max(0, Math.round((Date.now() - time) / 60000));
  if (minutes < 1) {
    return "ahora";
  }
  if (minutes < 60) {
    return `hace ${minutes} min`;
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return `hace ${hours} h`;
  }
  const days = Math.round(hours / 24);
  if (days < 30) {
    return `hace ${days} d`;
  }
  return formatShortDate(value);
}

function lastActivity(conversations: ConversationSummaryPayload[] | null): string | null {
  if (!conversations?.length) {
    return null;
  }
  return conversations.reduce((latest, item) => (item.updated_at > latest ? item.updated_at : latest), conversations[0].updated_at);
}

export function AgentDetailHeader({ agentId, companyId, orgId, active, overview: provided }: AgentDetailHeaderProps) {
  const fetched = useAgentOverview(agentId, companyId, orgId, provided === undefined);
  const overview = provided ?? fetched;
  const { agent, widget, whatsapp, conversations, loading } = overview;

  const status = agentDetailStatus(agent);
  const widgetLive = isWidgetLive(widget);
  const whatsappLive = isWhatsAppLive(whatsapp);
  const channelsLive = Number(widgetLive) + Number(whatsappLive);
  const query = { companyId: companyId ?? agent?.company_id, orgId };
  const conversationsLabel =
    conversations === null
      ? loading
        ? "…"
        : "--"
      : conversations.length >= CONVERSATIONS_FETCH_LIMIT
        ? `${CONVERSATIONS_FETCH_LIMIT}+`
        : String(conversations.length);

  return (
    <section className="ds-agent-hero" aria-label="Resumen del agente">
      <div className="ds-agent-hero-main">
        <div className="ds-agent-hero-avatar" aria-hidden="true">
          <i className="pi pi-microchip-ai" />
          <span className={`ds-agent-hero-avatar-dot ds-agent-hero-avatar-dot--${status.tone}`} />
        </div>

        <div className="ds-agent-hero-copy">
          <div className="ds-agent-hero-title">
            <h1>{agent?.name ?? (loading ? "Cargando agente…" : "Agente")}</h1>
            <span className={`ds-status ds-status--${status.tone}`}>
              <span className="ds-status-dot" aria-hidden="true" />
              {status.label}
            </span>
          </div>
          {agent?.description || agent?.objective ? (
            <p className="ds-agent-hero-desc" title={agent.description || agent.objective}>
              {agent.description || agent.objective}
            </p>
          ) : null}
          <dl className="ds-agent-hero-meta">
            <div>
              <dt>ID</dt>
              <dd title={agentId}>agt_{agentId.slice(0, 6)}</dd>
            </div>
            {agent ? (
              <>
                <div>
                  <dt>Indexado</dt>
                  <dd>{agent.indexed_at ? formatShortDate(agent.indexed_at) : "Sin indexar"}</dd>
                </div>
                <div>
                  <dt>RAG</dt>
                  <dd>{agent.rag_backend}</dd>
                </div>
                <div>
                  <dt>Modelo</dt>
                  <dd>
                    {agent.openai_model}
                    <span className="ds-agent-hero-meta-dim"> · {agent.generation_provider}</span>
                  </dd>
                </div>
              </>
            ) : null}
          </dl>
        </div>
      </div>

      {active === "deploy" ? (
        <div className="ds-agent-hero-actions">
          <Link href={agentModuleHref(agentId, "playground", query)} className="ds-btn ds-btn--secondary">
            <i className="pi pi-desktop" aria-hidden="true" />
            Probar en Playground
          </Link>
        </div>
      ) : (
        <dl className="ds-agent-hero-stats" aria-label="Indicadores del agente">
          <div>
            <dt>Documentos</dt>
            <dd>{agent ? agent.documents_count : "…"}</dd>
          </div>
          <div>
            <dt>Conversaciones</dt>
            <dd>{conversationsLabel}</dd>
          </div>
          <div>
            <dt>Última actividad</dt>
            <dd>{conversations === null && loading ? "…" : formatRelative(lastActivity(conversations))}</dd>
          </div>
          <div>
            <dt>Canales</dt>
            <dd className="ds-agent-hero-channels">
              {channelsLive === 0 ? (
                <span className="ds-agent-hero-meta-dim">Sin publicar</span>
              ) : (
                <>
                  {widgetLive ? <i className="pi pi-globe" title="Web widget activo" aria-label="Web widget activo" /> : null}
                  {whatsappLive ? <i className="pi pi-whatsapp" title="WhatsApp activo" aria-label="WhatsApp activo" /> : null}
                </>
              )}
            </dd>
          </div>
        </dl>
      )}
    </section>
  );
}
