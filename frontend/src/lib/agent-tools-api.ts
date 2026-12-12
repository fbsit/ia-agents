/* Fase 18: herramientas del agente (flujos como herramienta + acciones de conectores del
   tenant) y confirmacion de acciones de escritura. Proxy por platform-api. */

import type { AgentChatPayload } from "@/lib/platform-api";
import type { ConnectionPayload } from "@/lib/connections-api";

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type ToolParamPayload = {
  name: string;
  type: "string" | "number" | "boolean" | "enum" | "list";
  required: boolean;
  description: string;
  enum: string[];
  multiline?: boolean;
};

export type ConnectorToolPayload = {
  type: string;
  tool_name: string;
  provider: "gmail" | "slack";
  family: "gmail" | "calendar" | "drive" | "sheets" | "slack";
  label: string;
  description: string;
  side_effect: "read" | "write";
  params: ToolParamPayload[];
  standard_tool_name?: string | null;
};

export type ToolLimits = {
  per_conversation?: number;
  per_day?: number;
  max_results?: number;
  allowed_recipients?: string[];
  max_recipients?: number;
  allowed_channels?: string[];
  max_attendees?: number;
  working_hours_only?: boolean;
  allowed_spreadsheets?: string[];
};

export type ToolOutput = { mode: "cards" | "template" | "free"; template?: string; max_items?: number };

export type ToolFlowPayload = {
  flow_id: string;
  flow_name: string | null;
  tool_name: string;
  description: string;
  side_effect: "read" | "write";
  fields: Array<{ name: string; type?: string; required?: boolean; description?: string }>;
  version: number;
  updated_at: number;
  action_tag?: string | null;
};

/** Fase 24: paquete de skill generico instalado en el motor (backend/skills/<key>). */
export type SkillPackagePayload = {
  key: string;
  version: string;
  name: string;
  summary: string;
  category: string;
  icon: string;
  tool_name: string;
  side_effect: "read";
  output_kind: "text" | "html_artifact";
  model_tier: "standard" | "high";
  params: ToolParamPayload[];
  upstream: { repo?: string; commit?: string; license?: string };
};

export type AgentToolsConfig = {
  flows: string[];
  connector_tools: string[];
  /** Fase 24: claves de skills habilitadas en el agente. */
  skills?: string[];
  connections: Partial<Record<"gmail" | "slack", string>>;
  /** Fase 19: accion de escritura -> flujo publicado que la realiza. */
  bindings: Record<string, string>;
  limits: Record<string, ToolLimits>;
  output: Record<string, ToolOutput>;
  unbound_writes?: string[];
  updated_at?: number | null;
  updated_by?: string | null;
};

export type AgentToolsPayload = {
  agent_id: string;
  config: AgentToolsConfig;
  active_tools: string[];
  llm: { available: boolean; provider: string | null; model: string | null };
  flows: ToolFlowPayload[];
  connector_tools: ConnectorToolPayload[];
  connections: ConnectionPayload[];
  skills?: SkillPackagePayload[];
  usage_today: Record<string, number>;
  limits_timezone: string;
};

export type StandardProvisionResult = {
  items: Array<{ action: string; tool_name: string; flow_id: string; name: string; outcome: "created" | "updated" | "unchanged"; published_version: number; warnings: string[] }>;
  skipped: Array<{ action: string; reason: string }>;
};

export type StandardActionTemplate = {
  action: string;
  provider: "gmail" | "slack";
  tool_name: string;
  name: string;
  description: string;
  marker: string;
  graph: { nodes: unknown[]; edges: unknown[] };
  flow_id?: string;
  flow_status?: string;
};

type Scope = { companyId?: string; orgId?: string };

function query(scope: Scope): string {
  const params = new URLSearchParams();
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

export function getAgentTools(accessToken: string, agentId: string, scope: Scope): Promise<AgentToolsPayload> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/tools${query(scope)}`);
}

export function saveAgentTools(accessToken: string, agentId: string, scope: Scope, config: AgentToolsConfig): Promise<AgentToolsPayload> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/tools${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify({
      flows: config.flows,
      connector_tools: config.connector_tools,
      skills: config.skills ?? [],
      connections: config.connections,
      bindings: config.bindings,
      limits: config.limits,
      output: config.output,
    }),
  });
}

export function resolveAgentAction(
  accessToken: string,
  agentId: string,
  actionId: string,
  decision: "confirm" | "cancel",
  scope: Scope,
  input: { sessionId: string; args?: Record<string, string> },
): Promise<AgentChatPayload> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/actions/${encodeURIComponent(actionId)}/${decision}${query(scope)}`, {
    method: "POST",
    body: JSON.stringify({ session_id: input.sessionId, ...(input.args ? { args: input.args } : {}) }),
  });
}

/** Fase 19: catalogo de acciones estandar (grafos sin cuenta) y su flujo en el tenant si existe. */
export function listStandardActions(accessToken: string, tenant: { orgId: string; companyId: string }): Promise<{ items: StandardActionTemplate[] }> {
  return send(accessToken, `/connections/standard-actions?org_id=${encodeURIComponent(tenant.orgId)}&company_id=${encodeURIComponent(tenant.companyId)}`);
}

/** Fase 19: crea o actualiza y publica (idempotente) los flujos de acciones estandar con la cuenta elegida. */
export function provisionStandardActions(
  accessToken: string,
  tenant: { orgId: string; companyId: string },
  connections: Partial<Record<"gmail" | "slack", string>>,
  actions?: string[],
): Promise<StandardProvisionResult> {
  return send(accessToken, "/connections/standard-actions", {
    method: "POST",
    body: JSON.stringify({ org_id: tenant.orgId, company_id: tenant.companyId, connections, ...(actions ? { actions } : {}) }),
  });
}
