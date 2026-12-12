/* Fase 21: memoria por persona del agente (configuracion, personas, memorias, derecho al olvido). */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type MemoryMode = "persistent" | "session" | "off";

export type MemoryConfig = {
  mode: MemoryMode;
  retention_days_persistent: number | null;
  retention_days_session: number | null;
  allow_anonymous_persistent: boolean;
  enabled_types: string[];
  max_memories_per_subject: number;
  sensitive_allowed: string[];
  extraction: boolean;
  upcoming_window_days: number;
  top_k: number;
  memory_token_budget: number;
  window_tokens: number;
  share_across_agents: boolean;
  require_verified_identity: boolean;
  memory_tools: boolean;
  show_widget_hint: boolean;
  timezone: string;
};

export type MemoryConfigView = {
  config: MemoryConfig;
  identity: { configured: boolean; hint: string | null; rotated_at: number | null; secret_once?: string };
  types: Array<{ key: string; label: string }>;
  sensitive_categories: Array<{ key: string; label: string }>;
  updated_at: number | null;
};

export type MemorySubjectRow = {
  subject_kind: string;
  subject_id: string;
  kind_label: string;
  verified: boolean;
  display_name: string | null;
  email: string | null;
  first_seen: number;
  last_seen: number;
  memories: number;
};

export type MemoryItem = {
  id: string;
  type: string;
  topic: string;
  content: string;
  importance: number;
  confidence: number;
  reinforcement_count: number;
  due_at: number | null;
  due_label?: string;
  status: string;
  scope: string;
  value: Record<string, unknown>;
  agent_id?: string;
  session_id?: string | null;
  supersedes_id?: string | null;
  source_conversation_id?: string | null;
  source_quote?: string | null;
  created_at?: number;
  updated_at?: number;
  last_used_at?: number | null;
  expires_at?: number | null;
};

export type MemoryGroup = { type: string; label: string; count: number; topics: Array<{ topic: string; items: MemoryItem[] }> };

export type MemoryHistoryRow = {
  id: number;
  memory_id: string;
  action: string;
  actor: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  created_at: number;
};

export type MemorySubjectDetail = {
  subject: MemorySubjectRow;
  groups: MemoryGroup[];
  items: MemoryItem[];
  upcoming: MemoryItem[];
  history: MemoryHistoryRow[];
  sessions: Array<{ agent_id: string; session_id: string; channel: string | null; mode: string; started_at: number; last_seen: number; ended_at: number | null }>;
  timezone: string;
};

export type MemoryExtraction = {
  results: Array<{ action: string; memory: Partial<MemoryItem> | null; replaced?: Partial<MemoryItem>; candidate?: string }>;
  omitted: string[];
  at: number | null;
  message?: string;
};

export type ConversationSummary = {
  session_id: string;
  summary: {
    objetivo: string;
    decisiones: string[];
    datos_exactos: string[];
    pendientes: string[];
    acciones_realizadas: string[];
    contexto: string;
  } | null;
  version?: number;
  covered_turns?: number;
  tokens_before?: number;
  tokens_after?: number;
  updated_at?: number;
};

type Scope = { companyId?: string; orgId?: string };

function query(scope: Scope, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams(extra);
  if (scope.companyId) params.set("company_id", scope.companyId);
  if (scope.orgId) params.set("org_id", scope.orgId);
  return params.size > 0 ? `?${params.toString()}` : "";
}

async function send<T>(accessToken: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}${path}`, {
    ...init,
    headers: { Authorization: `Bearer ${accessToken}`, ...(init.body ? { "Content-Type": "application/json" } : {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const payload = (await response.json()) as { detail?: string };
      if (payload.detail) detail = payload.detail;
    } catch {
      // cuerpo no JSON
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

const base = (agentId: string) => `/agents/${encodeURIComponent(agentId)}/memory`;
const subjectPath = (agentId: string, kind: string, subjectId: string) =>
  `${base(agentId)}/subjects/${encodeURIComponent(kind)}/${encodeURIComponent(subjectId)}`;

export function getMemoryConfig(token: string, agentId: string, scope: Scope): Promise<MemoryConfigView> {
  return send(token, `${base(agentId)}/config${query(scope)}`);
}

export function saveMemoryConfig(token: string, agentId: string, scope: Scope, config: MemoryConfig): Promise<MemoryConfigView> {
  return send(token, `${base(agentId)}/config${query(scope)}`, { method: "PUT", body: JSON.stringify({ config }) });
}

export function rotateIdentitySecret(token: string, agentId: string, scope: Scope): Promise<MemoryConfigView> {
  return send(token, `${base(agentId)}/identity-secret/rotate${query(scope)}`, { method: "POST", body: "{}" });
}

export function listMemorySubjects(token: string, agentId: string, scope: Scope, q = ""): Promise<{ subjects: MemorySubjectRow[]; mode: MemoryMode }> {
  return send(token, `${base(agentId)}/subjects${query(scope, q ? { q } : {})}`);
}

export function getMemorySubject(token: string, agentId: string, scope: Scope, kind: string, subjectId: string): Promise<MemorySubjectDetail> {
  return send(token, `${subjectPath(agentId, kind, subjectId)}${query(scope)}`);
}

export function exportMemorySubject(token: string, agentId: string, scope: Scope, kind: string, subjectId: string): Promise<Record<string, unknown>> {
  return send(token, `${subjectPath(agentId, kind, subjectId)}/export${query(scope)}`);
}

export function forgetMemorySubject(
  token: string,
  agentId: string,
  scope: Scope,
  kind: string,
  subjectId: string,
  deleteTranscripts: boolean
): Promise<{ deleted_memories: number; deleted_summaries: number; deleted_transcripts: number }> {
  return send(token, `${subjectPath(agentId, kind, subjectId)}/forget-all${query(scope)}`, {
    method: "POST",
    body: JSON.stringify({ delete_transcripts: deleteTranscripts }),
  });
}

export function editMemoryItem(
  token: string,
  agentId: string,
  scope: Scope,
  itemId: string,
  changes: Partial<{ content: string; type: string; topic: string; importance: number; due_date: string | null; due_time: string | null }>
): Promise<MemoryItem> {
  return send(token, `${base(agentId)}/items/${encodeURIComponent(itemId)}${query(scope)}`, { method: "POST", body: JSON.stringify(changes) });
}

export function forgetMemoryItem(token: string, agentId: string, scope: Scope, itemId: string): Promise<{ forgotten: string }> {
  return send(token, `${base(agentId)}/items/${encodeURIComponent(itemId)}/forget${query(scope)}`, { method: "POST", body: "{}" });
}

export function getSessionExtraction(token: string, agentId: string, scope: Scope, sessionId: string): Promise<MemoryExtraction> {
  return send(token, `${base(agentId)}/sessions/${encodeURIComponent(sessionId)}/extraction${query(scope)}`);
}

export function endMemorySession(token: string, agentId: string, scope: Scope, sessionId: string): Promise<{ deleted_memories: number }> {
  return send(token, `${base(agentId)}/sessions/${encodeURIComponent(sessionId)}/end${query(scope)}`, { method: "POST", body: "{}" });
}

export function getConversationSummary(token: string, agentId: string, scope: Scope, sessionId: string): Promise<ConversationSummary> {
  return send(token, `/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(sessionId)}/summary${query(scope)}`);
}

export function widgetIdentitySnippet(widgetId: string, secretHint: string | null): string {
  return [
    "<!-- 1) En tu servidor (nunca en el navegador): user_hash = HMAC-SHA256(secreto de identidad, user_id) en hexadecimal -->",
    "<!--    Node:   crypto.createHmac('sha256', SECRETO).update(userId).digest('hex') -->",
    "<!--    Python: hmac.new(SECRETO.encode(), user_id.encode(), hashlib.sha256).hexdigest() -->",
    "<!-- 2) Antes del snippet del widget: -->",
    "<script>",
    "  window.NORTHLINE_WIDGET_USER = {",
    '    user_id: "ID_ESTABLE_DEL_USUARIO",',
    '    user_hash: "HASH_CALCULADO_EN_EL_SERVIDOR",',
    '    email: "persona@empresa.cl",',
    '    name: "Nombre Apellido"',
    "  };",
    "</script>",
    `<!-- 3) Snippet del widget ${widgetId} (Deploy). Secreto actual: ${secretHint ?? "sin configurar"} -->`,
  ].join("\n");
}
