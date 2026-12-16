/* =====================================================================
   Datos multi-tenant compartidos (dashboard general y vistas /tenants).
   Todo sale de la Platform API: organizaciones, agentes por org
   (siempre con org_id + company_id), conversaciones, estado del indice,
   documentos, skills, flows y resumen de feedback. Nada se inventa:
   si una fuente falla, el campo queda en null y la UI lo indica.
   ===================================================================== */

import {
  getAgentDocuments,
  getAgentFeedbackSummary,
  getAgentIndexStatus,
  listAgents,
  listConversations,
  listFlows,
  listSkills,
  type AgentDocumentPayload,
  type AgentFeedbackSummaryPayload,
  type AgentIndexStatusPayload,
  type AgentPayload,
  type ConversationSummaryPayload,
  type FlowPayload,
  type OrganizationPayload,
  type SkillPayload,
} from "@/lib/platform-api";
import { getTenantTelemetry, type TelemetrySummaryPayload } from "@/lib/observability-api";
import { isAuthSessionError } from "@/lib/session";

export const HOUR = 3_600_000;
export const DAY = 86_400_000;
/** Tope que acepta el AI Engine en GET /agents/{id}/conversations. */
export const CONVERSATION_LIMIT = 200;

export type RangeKey = "24h" | "7d" | "30d";

export const RANGES: Array<{ key: RangeKey; label: string; short: string; days: number; buckets: number }> = [
  { key: "24h", label: "Últimas 24h", short: "24h", days: 1, buckets: 24 },
  { key: "7d", label: "7 días", short: "7d", days: 7, buckets: 7 },
  { key: "30d", label: "30 días", short: "30d", days: 30, buckets: 30 },
];

export function rangeMeta(key: RangeKey) {
  return RANGES.find((item) => item.key === key) ?? RANGES[0];
}

export type ChannelKey = "widget" | "whatsapp" | "api" | "otros";

export const CHANNELS: Record<ChannelKey, { label: string; tone: string }> = {
  widget: { label: "Web / widget", tone: "cyan" },
  whatsapp: { label: "WhatsApp", tone: "violet" },
  api: { label: "API", tone: "emerald" },
  otros: { label: "Otros", tone: "slate" },
};
export const CHANNEL_ORDER: ChannelKey[] = ["widget", "whatsapp", "api", "otros"];

export function channelKey(raw: string | null | undefined): ChannelKey {
  const value = (raw ?? "").toLowerCase();
  if (value === "web" || value.includes("widget")) {
    return "widget";
  }
  if (value.includes("whatsapp")) {
    return "whatsapp";
  }
  if (value === "api") {
    return "api";
  }
  return "otros";
}

export const ESCALATED = new Set(["needs_human", "human_active"]);

export type AgentData = {
  agent: AgentPayload;
  org: OrganizationPayload;
  conversations: ConversationSummaryPayload[] | null;
  index: AgentIndexStatusPayload | null;
  documents: AgentDocumentPayload[] | null;
};

export type OrgData = {
  org: OrganizationPayload;
  agents: AgentData[];
  agentsError: string | null;
  skills: SkillPayload[] | null;
  flows: FlowPayload[] | null;
};

export type EventKind = "conversation" | "escalation" | "takeover" | "closed" | "document" | "doc_error" | "index";
export type EventGroup = "todos" | "conversaciones" | "escalados" | "conocimiento";

export const EVENT_META: Record<EventKind, { tag: string; tone: string; group: EventGroup }> = {
  conversation: { tag: "Conversación", tone: "cyan", group: "conversaciones" },
  escalation: { tag: "Escalado", tone: "rose", group: "escalados" },
  takeover: { tag: "Takeover", tone: "amber", group: "escalados" },
  closed: { tag: "Cierre", tone: "slate", group: "conversaciones" },
  document: { tag: "Documento", tone: "violet", group: "conocimiento" },
  doc_error: { tag: "Error índice", tone: "rose", group: "conocimiento" },
  index: { tag: "Indexación", tone: "emerald", group: "conocimiento" },
};

export const EVENT_FILTERS: Array<{ key: EventGroup; label: string }> = [
  { key: "todos", label: "Todos los eventos" },
  { key: "conversaciones", label: "Conversaciones" },
  { key: "escalados", label: "Escalados a humano" },
  { key: "conocimiento", label: "Conocimiento e índice" },
];

export type FeedEvent = {
  id: string;
  ts: number;
  kind: EventKind;
  agent: string;
  agentId: string;
  org: string;
  orgId: string;
  text: string;
  detail?: string;
};

export type Health = { tone: "ok" | "warn" | "danger" | "muted"; label: string; hint: string };

export const nf = new Intl.NumberFormat("es-CL");

/* ---------- Utilidades de formato ---------- */

export function initials(name: string): string {
  const words = name.split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    return "--";
  }
  if (words.length === 1) {
    return words[0].slice(0, 2).toUpperCase();
  }
  return `${words[0][0] ?? ""}${words[words.length - 1][0] ?? ""}`.toUpperCase();
}

export function shortId(id: string): string {
  return id.replace(/-/g, "").slice(0, 8);
}

export function pct(value: number | null, digits = 1): string {
  return value === null || !Number.isFinite(value) ? "--" : `${(value * 100).toFixed(digits)}%`;
}

export function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function clockLabel(ts: number): string {
  const d = new Date(ts);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}.${String(d.getMilliseconds()).padStart(3, "0")}`;
}

export function dayLabel(ts: number): string {
  const d = new Date(ts);
  return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}`;
}

export function dateTimeLabel(ts: number): string {
  const d = new Date(ts);
  return `${dayLabel(ts)}/${d.getFullYear()} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

export function relativeLabel(ts: number, now: number): string {
  const diff = Math.max(0, now - ts);
  if (diff < 60_000) {
    return `hace ${Math.max(1, Math.round(diff / 1000))} s`;
  }
  if (diff < HOUR) {
    return `hace ${Math.round(diff / 60_000)} min`;
  }
  if (diff < DAY) {
    return `hace ${Math.round(diff / HOUR)} h`;
  }
  return `hace ${Math.round(diff / DAY)} d`;
}

export function parseTs(value: string | null | undefined): number {
  const ts = value ? Date.parse(value) : Number.NaN;
  return Number.isFinite(ts) ? ts : Number.NaN;
}

/** Motor de generacion configurado en el agente (configuracion, no trafico). */
export function generationLabel(agent: AgentPayload): string {
  if (!agent.use_openai_generation && agent.generation_provider === "auto") {
    return "Extractivo (sin LLM)";
  }
  if (agent.generation_provider === "anthropic") {
    return "Anthropic";
  }
  return agent.openai_model ? `OpenAI · ${agent.openai_model}` : "OpenAI";
}

export function csvCell(value: string | number): string {
  const text = String(value);
  return /[",\n;]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}

/* ---------- Carga ---------- */

/**
 * Carga una organizacion completa: agentes, skills y flows (con org_id + company_id) y, por
 * agente, conversaciones, estado del indice y documentos. Re-lanza los errores de sesion para
 * que la pagina decida si cerrarla; el resto de fallos parciales quedan en null.
 */
export async function loadOrgData(token: string, org: OrganizationPayload): Promise<OrgData> {
  const scope = { orgId: org.org_id, companyId: org.company_id };
  const [agentsRes, skillsRes, flowsRes] = await Promise.allSettled([
    listAgents(token, scope),
    listSkills(token, scope),
    listFlows(token, scope),
  ]);
  for (const res of [agentsRes, skillsRes, flowsRes]) {
    if (res.status === "rejected" && res.reason instanceof Error && isAuthSessionError(res.reason.message)) {
      throw res.reason;
    }
  }
  const agentList = agentsRes.status === "fulfilled" ? agentsRes.value : [];
  const agents = await Promise.all(
    agentList.map(async (agent): Promise<AgentData> => {
      const agentScope = { orgId: org.org_id, companyId: agent.company_id };
      const [convRes, indexRes, docsRes] = await Promise.allSettled([
        listConversations(token, agent.agent_id, { ...agentScope, limit: CONVERSATION_LIMIT }),
        getAgentIndexStatus(token, agent.agent_id, agentScope),
        getAgentDocuments(token, agent.agent_id, agentScope),
      ]);
      return {
        agent,
        org,
        conversations: convRes.status === "fulfilled" ? convRes.value : null,
        index: indexRes.status === "fulfilled" ? indexRes.value : null,
        documents: docsRes.status === "fulfilled" ? docsRes.value : null,
      };
    })
  );
  return {
    org,
    agents,
    agentsError: agentsRes.status === "rejected" ? errorMessage(agentsRes.reason, "No se pudieron cargar los agentes") : null,
    skills: skillsRes.status === "fulfilled" ? skillsRes.value : null,
    flows: flowsRes.status === "fulfilled" ? flowsRes.value : null,
  };
}

/** Feedback del rango (days = 1/7/30) por agente. Un fallo individual deja null para ese agente. */
export async function loadFeedbackByAgent(
  token: string,
  agents: AgentData[],
  days: number
): Promise<Record<string, AgentFeedbackSummaryPayload | null>> {
  const entries = await Promise.all(
    agents.map(async (a) => {
      try {
        const summary = await getAgentFeedbackSummary(token, a.agent.agent_id, {
          orgId: a.org.org_id,
          companyId: a.agent.company_id,
          days,
        });
        return [a.agent.agent_id, summary] as const;
      } catch {
        return [a.agent.agent_id, null] as const;
      }
    })
  );
  return Object.fromEntries(entries);
}

/* ---------- Derivados ---------- */

export type AgentStats = {
  item: AgentData;
  rows: ConversationSummaryPayload[];
  prevCount: number;
  prevComplete: boolean;
  truncated: boolean;
  conversations: number;
  messages: number;
  escalated: number;
  open: number;
  autonomy: number | null;
};

/** Conversaciones del rango [rangeStart, now] y del periodo anterior de igual duracion. */
export function computeAgentStats(item: AgentData, rangeStart: number, now: number): AgentStats {
  const windowMs = now - rangeStart;
  const all = item.conversations ?? [];
  const rows = all.filter((row) => {
    const ts = parseTs(row.started_at);
    return ts >= rangeStart && ts <= now;
  });
  const prevRows = all.filter((row) => {
    const ts = parseTs(row.started_at);
    return ts >= rangeStart - windowMs && ts < rangeStart;
  });
  const oldest = all.reduce((min, row) => Math.min(min, parseTs(row.started_at)), Number.POSITIVE_INFINITY);
  const truncated = all.length >= CONVERSATION_LIMIT;
  const escalated = rows.filter((row) => ESCALATED.has(row.status)).length;
  return {
    item,
    rows,
    prevCount: prevRows.length,
    // El periodo anterior solo es comparable si la muestra lo cubre completo.
    prevComplete: !truncated || oldest <= rangeStart - windowMs,
    truncated,
    conversations: rows.length,
    messages: rows.reduce((acc, row) => acc + row.message_count, 0),
    escalated,
    open: rows.filter((row) => row.status === "open").length,
    autonomy: rows.length > 0 ? 1 - escalated / rows.length : null,
  };
}

/** Conversaciones iniciadas por intervalo (hora o dia) dentro del rango. */
export function activityBuckets(rows: ConversationSummaryPayload[], rangeStart: number, now: number, buckets: number): number[] {
  const out = Array.from({ length: buckets }, () => 0);
  const bucketMs = (now - rangeStart) / buckets;
  for (const row of rows) {
    const idx = Math.min(buckets - 1, Math.floor((parseTs(row.started_at) - rangeStart) / bucketMs));
    if (idx >= 0) {
      out[idx] += 1;
    }
  }
  return out;
}

export type AgentIndexState = { tone: "ok" | "warn" | "danger" | "muted"; label: string; hint: string };

/** Estado del indice de un agente segun GET /index/status (o el agente si el estado no cargo). */
export function agentIndexState(a: AgentData): AgentIndexState {
  if (a.index?.last_error || (a.index?.documents_failed ?? 0) > 0) {
    return {
      tone: "danger",
      label: "Error",
      hint: a.index?.last_error ?? `${a.index?.documents_failed ?? 0} documentos fallidos`,
    };
  }
  const indexed = a.index ? a.index.has_index : Boolean(a.agent.indexed_at);
  if (indexed) {
    return { tone: "ok", label: "Indexado", hint: "Índice construido" };
  }
  return { tone: "warn", label: "Pendiente", hint: "El agente aún no tiene índice" };
}

export type OrgSummary = {
  docsTotal: number;
  docsIndexed: number;
  docsFailed: number;
  docsUploaded: number;
  coverage: number | null;
  indexErrors: number;
  missingIndex: number;
  indexedAgents: number;
  skillsPublished: number;
  skillsTotal: number | null;
  flowsPublished: number;
  flowsTotal: number | null;
  lastIndexedAt: number | null;
};

export function summarizeOrg(o: OrgData): OrgSummary {
  const docsTotal = o.agents.reduce((acc, a) => acc + (a.index?.documents_total ?? a.agent.documents_count), 0);
  const docsIndexed = o.agents.reduce((acc, a) => acc + (a.index?.documents_indexed ?? 0), 0);
  const docsFailed = o.agents.reduce((acc, a) => acc + (a.index?.documents_failed ?? 0), 0);
  const docsUploaded = o.agents.reduce((acc, a) => acc + (a.index?.documents_uploaded ?? 0), 0);
  const lastIndexed = o.agents.reduce((max, a) => {
    const ts = parseTs(a.index?.indexed_at ?? a.agent.indexed_at);
    return Number.isFinite(ts) ? Math.max(max, ts) : max;
  }, Number.NEGATIVE_INFINITY);
  return {
    docsTotal,
    docsIndexed,
    docsFailed,
    docsUploaded,
    coverage: docsTotal > 0 ? docsIndexed / docsTotal : null,
    indexErrors: o.agents.filter((a) => a.index?.last_error).length,
    missingIndex: o.agents.filter((a) => a.index && !a.index.has_index).length,
    indexedAgents: o.agents.filter((a) => a.index?.has_index ?? Boolean(a.agent.indexed_at)).length,
    skillsPublished: (o.skills ?? []).filter((s) => s.status === "published").length,
    skillsTotal: o.skills?.length ?? null,
    flowsPublished: (o.flows ?? []).filter((f) => f.status === "published").length,
    flowsTotal: o.flows?.length ?? null,
    lastIndexedAt: Number.isFinite(lastIndexed) ? lastIndexed : null,
  };
}

/** Salud operativa derivada (misma regla que el dashboard general). */
export function tenantHealth(o: OrgData, summary: OrgSummary, escalated: number): Health {
  if (o.agentsError) {
    return { tone: "danger", label: "Sin datos", hint: o.agentsError };
  }
  if (o.agents.length === 0) {
    return { tone: "muted", label: "Sin agentes", hint: "La organización aún no tiene agentes" };
  }
  if (summary.docsFailed > 0 || summary.indexErrors > 0) {
    return { tone: "danger", label: "Error de índice", hint: `${summary.docsFailed} documentos fallidos` };
  }
  if (escalated > 0) {
    return { tone: "warn", label: `${escalated} a humano`, hint: "Conversaciones escaladas en el rango" };
  }
  if (summary.missingIndex > 0) {
    return { tone: "warn", label: "Índice pendiente", hint: `${summary.missingIndex} agentes sin índice` };
  }
  return { tone: "ok", label: "Operativa", hint: "Agentes indexados y sin escalados en el rango" };
}

/**
 * Indice id -> nombre (organizaciones, agentes, skills y flows) para mostrar recursos legibles en la
 * pista de auditoria real (GET /audit devuelve ids).
 */
export function buildNameIndex(orgs: OrgData[]): Record<string, string> {
  const names: Record<string, string> = {};
  for (const o of orgs) {
    names[o.org.org_id] = o.org.name;
    for (const a of o.agents) {
      names[a.agent.agent_id] = a.agent.name;
    }
    for (const s of o.skills ?? []) {
      names[s.skill_id] = s.name;
    }
    for (const f of o.flows ?? []) {
      names[f.flow_id] = f.name;
    }
  }
  return names;
}

/**
 * Telemetria real del rango (GET /telemetry/summary): latencias p50/p95/p99, errores, tokens del
 * proveedor y mix de modelos usados. org null = todas las organizaciones del usuario.
 */
export async function loadTenantTelemetry(
  token: string,
  org: OrganizationPayload | null,
  range: { days: number; buckets: number }
): Promise<TelemetrySummaryPayload> {
  return getTenantTelemetry(token, org ? { orgId: org.org_id, companyId: org.company_id } : null, range);
}

/**
 * Actividad derivada de conversaciones y documentos (no es la auditoria firmada; esa sale de
 * GET /audit). Se conserva para vistas que muestran actividad de chat.
 * Eventos reales (orden cronologico descendente) de los agentes dados, dentro de [rangeStart, now]:
 * conversaciones iniciadas, cambios de estado (escalado, takeover, cierre), documentos cargados o
 * fallidos y reconstrucciones del indice.
 */
export function buildEvents(agents: AgentData[], rangeStart: number, now: number): FeedEvent[] {
  const list: FeedEvent[] = [];
  const inRange = (ts: number) => Number.isFinite(ts) && ts >= rangeStart && ts <= now + 60_000;
  for (const a of agents) {
    const base = { agent: a.agent.name, agentId: a.agent.agent_id, org: a.org.name, orgId: a.org.org_id };
    for (const row of a.conversations ?? []) {
      const started = parseTs(row.started_at);
      const updated = parseTs(row.updated_at);
      const channel = CHANNELS[channelKey(row.channel)].label;
      if (inRange(started)) {
        list.push({
          ...base,
          id: `c-${row.session_id}`,
          ts: started,
          kind: "conversation",
          text: `Nueva conversación vía ${channel}`,
          detail: `${row.message_count} ${row.message_count === 1 ? "mensaje" : "mensajes"}`,
        });
      }
      const statusKind: EventKind | null =
        row.status === "needs_human" ? "escalation" : row.status === "human_active" ? "takeover" : row.status === "closed" ? "closed" : null;
      if (statusKind && inRange(updated)) {
        list.push({
          ...base,
          id: `s-${row.session_id}`,
          ts: updated,
          kind: statusKind,
          text:
            statusKind === "escalation"
              ? `derivó una conversación a un humano (${channel})`
              : statusKind === "takeover"
                ? `conversación tomada por un operador (${channel})`
                : `conversación cerrada (${channel})`,
        });
      }
    }
    for (const doc of a.documents ?? []) {
      const created = parseTs(doc.created_at);
      if (inRange(created)) {
        list.push({
          ...base,
          id: `d-${doc.document_id}`,
          ts: created,
          kind: doc.status === "failed" ? "doc_error" : "document",
          text: doc.status === "failed" ? `falló la indexación de ${doc.filename}` : `documento ${doc.filename} cargado`,
          detail: doc.status === "failed" ? doc.error_message ?? undefined : undefined,
        });
      }
    }
    const indexedAt = parseTs(a.index?.indexed_at ?? a.agent.indexed_at);
    if (inRange(indexedAt)) {
      const docs = a.index?.documents_indexed ?? a.agent.documents_count;
      list.push({
        ...base,
        id: `i-${a.agent.agent_id}`,
        ts: indexedAt,
        kind: "index",
        text: `índice reconstruido`,
        detail: `${docs} ${docs === 1 ? "documento" : "documentos"} · backend ${a.agent.rag_backend}`,
      });
    }
  }
  return list.sort((x, y) => y.ts - x.ts);
}
