/* =====================================================================
   Observabilidad real (fase 15): pista de auditoria firmada (Spring,
   tabla audit_events con cadena SHA-256), telemetria por turno de chat
   (AI Engine, chat_turn_telemetry) e historial persistente de flujos.
   Nada se estima: si el backend no tiene el dato, llega null.
   ===================================================================== */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

async function errorDetail(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: string };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
  } catch {
    // cuerpo no JSON
  }
  return `Request failed (${response.status})`;
}

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && String(value) !== "") {
      search.set(key, String(value));
    }
  }
  return search.size > 0 ? `?${search.toString()}` : "";
}

async function getJson<T>(accessToken: string, path: string): Promise<T> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}${path}`, {
    method: "GET",
    headers: { Authorization: `Bearer ${accessToken}` },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(await errorDetail(response));
  }
  return response.json() as Promise<T>;
}

/* ---------- Auditoria ---------- */

export type AuditEventPayload = {
  id: number;
  created_at: number;
  created_at_iso: string;
  actor_user_id: string | null;
  actor_email: string | null;
  org_id: string | null;
  company_id: string | null;
  action: string;
  resource_type: string | null;
  resource_id: string | null;
  http_status: number | null;
  outcome: "success" | "failure";
  ip: string | null;
  user_agent: string | null;
  latency_ms: number | null;
  detail: string | null;
  prev_hash: string;
  hash: string;
};

export type AuditPagePayload = {
  items: AuditEventPayload[];
  next_cursor: string | null;
  org_id: string | null;
  company_id: string | null;
  head: { id: number | null; hash: string; created_at: number | null };
};

export type AuditVerifyPayload = {
  ok: boolean;
  algorithm: string;
  checked: number;
  in_scope: number;
  last_in_scope_id: number | null;
  first_broken_id: number | null;
  reason: string | null;
  head_id: number | null;
  head_hash: string;
  verified_at: string;
  org_id: string | null;
};

export type AuditFilters = {
  orgId?: string | null;
  companyId?: string | null;
  from?: number | null;
  to?: number | null;
  action?: string | null;
  actor?: string | null;
  outcome?: "success" | "failure" | null;
  q?: string | null;
};

function auditParams(filters: AuditFilters) {
  return {
    org_id: filters.orgId,
    company_id: filters.companyId,
    from: filters.from,
    to: filters.to,
    action: filters.action,
    actor: filters.actor,
    outcome: filters.outcome,
    q: filters.q,
  };
}

export function listAuditEvents(
  accessToken: string,
  filters: AuditFilters,
  page?: { limit?: number; cursor?: string | null }
): Promise<AuditPagePayload> {
  return getJson(accessToken, `/audit${query({ ...auditParams(filters), limit: page?.limit ?? 50, cursor: page?.cursor })}`);
}

export function verifyAuditChain(accessToken: string, scope: { orgId?: string | null; companyId?: string | null }): Promise<AuditVerifyPayload> {
  return getJson(accessToken, `/audit/verify${query({ org_id: scope.orgId, company_id: scope.companyId })}`);
}

/** Descarga el log firmado (incluye prev_hash y hash por fila) como archivo. */
export async function downloadAuditExport(accessToken: string, filters: AuditFilters, format: "jsonl" | "csv"): Promise<number> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/audit/export${query({ ...auditParams(filters), format })}`, {
    method: "GET",
    headers: { Authorization: `Bearer ${accessToken}` },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(await errorDetail(response));
  }
  const blob = await response.blob();
  const text = await blob.text();
  const rows = format === "jsonl" ? text.split("\n").filter(Boolean).length : Math.max(0, text.split("\n").filter(Boolean).length - 1);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const d = new Date();
  const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  link.href = url;
  link.download = `auditoria-${filters.companyId ?? "todas"}-${stamp}.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return rows;
}

/* ---------- Telemetria ---------- */

export type LatencyBlock = {
  p50: number | null;
  p95: number | null;
  p99: number | null;
  avg: number | null;
  max: number | null;
  samples: number;
};

export type TelemetryBucket = {
  start_ms: number;
  count: number;
  errors: number;
  llm_turns: number;
  prompt_tokens: number;
  completion_tokens: number;
  p50_ms: number | null;
  p95_ms: number | null;
};

export type TelemetrySummaryPayload = {
  company_id: string;
  org_id: string | null;
  agent_id: string | null;
  enabled: boolean;
  since_ms: number;
  until_ms: number;
  bucket_ms: number;
  count: number;
  errors: number;
  error_rate: number | null;
  latency_ms: LatencyBlock;
  retrieval_ms: LatencyBlock;
  generation_ms: LatencyBlock;
  llm_turns: number;
  extractive_turns: number;
  tokens: { prompt: number | null; completion: number | null; turns_with_usage: number };
  avg_sources: number | null;
  model_mix: Array<{ provider: string | null; model: string | null; route: string | null; count: number }>;
  channels: Array<{ channel: string; count: number }>;
  routes: Array<{ route: string; count: number }>;
  series: TelemetryBucket[];
  cost: null | { currency: string; total: number; priced_turns: number; unpriced_llm_turns: number };
  by_agent?: Array<{
    agent_id: string;
    count: number;
    errors: number;
    error_rate: number | null;
    p50_ms: number | null;
    p95_ms: number | null;
    prompt_tokens: number;
    completion_tokens: number;
    llm_turns: number;
  }>;
};

export type TelemetryWindow = { days?: number; from?: number; to?: number; buckets?: number };

/** scope null = todas las organizaciones del usuario (el gateway valida cada membresia). */
export function getTenantTelemetry(
  accessToken: string,
  scope: { orgId: string; companyId: string } | null,
  window: TelemetryWindow
): Promise<TelemetrySummaryPayload> {
  return getJson(
    accessToken,
    `/telemetry/summary${query({ org_id: scope?.orgId, company_id: scope?.companyId, days: window.days, from: window.from, to: window.to, buckets: window.buckets })}`
  );
}

export function getAgentTelemetry(
  accessToken: string,
  agentId: string,
  scope: { orgId?: string; companyId?: string },
  window: TelemetryWindow
): Promise<TelemetrySummaryPayload> {
  return getJson(
    accessToken,
    `/agents/${encodeURIComponent(agentId)}/telemetry/summary${query({
      org_id: scope.orgId,
      company_id: scope.companyId,
      days: window.days,
      from: window.from,
      to: window.to,
      buckets: window.buckets,
    })}`
  );
}

/* ---------- Historial de flujos ---------- */

export type FlowExecutionSummaryPayload = {
  execution_id: string;
  flow_id: string;
  version: number;
  version_label: string;
  mode: "execute" | "debug" | "trigger";
  /** Fase 16: manual | trigger:gmail | trigger:slack. */
  origin?: string;
  status: string;
  duration_ms: number | null;
  started_at: string | null;
  created_at_ms: number;
  actor_user_id: string | null;
  actor_email: string | null;
  stop_after_node_id: string | null;
  node_count: number;
  error: string | null;
};

export type FlowExecutionListPayload = {
  flow_id: string;
  items: FlowExecutionSummaryPayload[];
  persisted: boolean;
  next_before_ms: number | null;
};

export type FlowExecutionDetailPayload = FlowExecutionSummaryPayload & {
  type: string;
  id: string;
  input: Record<string, unknown> | null;
  output: Record<string, unknown>;
  order: string[];
  pending_node_ids: string[];
  trace: Array<Record<string, unknown>>;
  trace_truncated: boolean;
};

export function listFlowExecutions(
  accessToken: string,
  flowId: string,
  scope: { orgId: string; companyId: string },
  limit = 30
): Promise<FlowExecutionListPayload> {
  return getJson(
    accessToken,
    `/flows/${encodeURIComponent(flowId)}/executions${query({ org_id: scope.orgId, company_id: scope.companyId, limit })}`
  );
}

export function getFlowExecution(
  accessToken: string,
  flowId: string,
  executionId: string,
  scope: { orgId: string; companyId: string }
): Promise<FlowExecutionDetailPayload> {
  return getJson(
    accessToken,
    `/flows/${encodeURIComponent(flowId)}/executions/${encodeURIComponent(executionId)}${query({ org_id: scope.orgId, company_id: scope.companyId })}`
  );
}

/* ---------- Etiquetas compartidas ---------- */

/** Etiqueta en espanol de una accion de auditoria (cae al codigo si no hay traduccion). */
export const AUDIT_ACTION_LABELS: Record<string, string> = {
  "auth.login": "Inicio de sesión",
  "auth.login_failed": "Inicio de sesión fallido",
  "auth.logout": "Cierre de sesión",
  "auth.logout_failed": "Cierre de sesión fallido",
  "auth.refresh": "Renovación de sesión",
  "auth.refresh_failed": "Renovación de sesión fallida",
  "auth.register": "Registro de cuenta",
  "auth.register_failed": "Registro fallido",
  "org.create": "Organización creada",
  "settings.llm.update": "Configuración LLM actualizada",
  "agent.create": "Agente creado",
  "agent.update": "Agente actualizado",
  "agent.delete": "Agente eliminado",
  "agent.chat": "Chat desde la consola",
  "document.upload": "Documento cargado",
  "document.delete": "Documento eliminado",
  "index.rebuild": "Índice reconstruido",
  "channel.whatsapp.update": "WhatsApp configurado",
  "channel.whatsapp.validate": "WhatsApp validado",
  "conversation.reply": "Respuesta humana enviada",
  "conversation.takeover": "Conversación tomada por operador",
  "conversation.release": "Conversación devuelta al agente",
  "evaluation.case.create": "Caso de evaluación creado",
  "evaluation.case.update": "Caso de evaluación editado",
  "evaluation.case.delete": "Caso de evaluación eliminado",
  "evaluation.dataset.generate": "Dataset de evaluación generado",
  "evaluation.dataset.sample": "Casos tomados de conversaciones",
  "evaluation.run": "Evaluación RAG ejecutada",
  "media.transcribe": "Audio transcrito",
  "skill.create": "Skill creada",
  "skill.update": "Skill editada",
  "skill.publish": "Skill publicada",
  "skill.execute": "Skill ejecutada",
  "flow.create": "Flujo creado",
  "flow.update": "Flujo guardado",
  "flow.publish": "Flujo publicado",
  "flow.execute": "Flujo ejecutado",
  "flow.debug": "Flujo depurado",
  "audit.export": "Log de auditoría descargado",
};

export const AUDIT_ACTION_GROUPS: Array<{ key: string; label: string }> = [
  { key: "", label: "Todas las acciones" },
  { key: "auth.", label: "Autenticación" },
  { key: "agent.", label: "Agentes" },
  { key: "document.", label: "Documentos" },
  { key: "index.", label: "Índice" },
  { key: "conversation.", label: "Conversaciones (operador)" },
  { key: "skill.", label: "Skills" },
  { key: "flow.", label: "Flujos" },
  { key: "evaluation.", label: "Evaluación RAG" },
  { key: "org.", label: "Organizaciones" },
  { key: "settings.", label: "Configuración" },
  { key: "channel.", label: "Canales" },
  { key: "audit.", label: "Auditoría" },
];

export function auditActionLabel(action: string): string {
  return AUDIT_ACTION_LABELS[action] ?? action;
}

/** Proveedor/modelo legible para el mix: null = respuesta extractiva sin LLM. */
export function modelLabel(provider: string | null, model: string | null): string {
  if (!provider) {
    return "Sin LLM (extractivo)";
  }
  const name = provider === "openai" ? "OpenAI" : provider === "anthropic" ? "Anthropic" : provider;
  return model ? `${name} · ${model}` : name;
}

export function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "--";
  }
  if (value >= 10_000) {
    return `${(value / 1000).toFixed(1)} s`;
  }
  if (value >= 1000) {
    return `${(value / 1000).toFixed(2)} s`;
  }
  return `${Math.round(value)} ms`;
}
