/* Fase 22: comercio por proveedor — tiendas del tenant, flujo de compra y comercio del agente. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type ProviderField = {
  name: string;
  label: string;
  type: "text" | "url" | "secret" | "uuid" | "number" | "select" | "json" | "multiselect";
  required: boolean;
  help: string;
  options: string[];
  default: unknown;
  placeholder: string;
  secret: boolean;
};

export type StoreProvider = {
  key: string;
  label: string;
  description: string;
  docs: string;
  supports_tool_test: boolean;
  fields: ProviderField[];
  /* Fase 23: pasos de configuracion (Shopify) y si el proveedor trae su propio flujo de compra. */
  setup_guide?: string[];
  has_workflow?: boolean;
  /* Fase 25: identidad visual del proveedor. */
  brand?: { color: string; icon: string; monogram: string };
};

export type WorkflowProvisioning = {
  items: Array<{ provider_key: string; name: string; flow_id: string; outcome: "created" | "existing"; published_version: number | null; warnings?: string[] }>;
  warnings: string[];
};

export type StoreProvidersPayload = { providers: StoreProvider[]; capabilities: Record<string, string>; tools: string[] };

export type StoreConnection = {
  connection_id: string;
  provider_key: string;
  provider_label: string;
  label: string;
  base_url: string;
  config: Record<string, unknown>;
  secret_hints: Record<string, string>;
  status: "active" | "incompleta";
  missing: string[];
  source: string;
  updated_at: number;
  last_test: { at: number | null; ok: boolean | null; detail: string | null };
  capabilities: Record<string, boolean>;
  workflow_provisioning?: WorkflowProvisioning;
};

export type StageView = {
  key: string;
  label: string;
  engine_stage: string;
  enabled: boolean;
  order: number;
  required_slots: string[];
  tool: string;
  guards: Record<string, boolean>;
  message: string;
  channel_behavior: Record<string, string>;
  default_value: string;
  node_id: string;
};

export type AgentCommerceView = {
  settings: { enabled: boolean; connection_id: string | null; flow_id: string | null };
  source: "connection" | "legacy_env" | "none" | "disabled" | "incomplete";
  connection: StoreConnection | null;
  capabilities: Record<string, boolean> | null;
  workflow: { flow_id: string | null; version: number; source: string; stages: StageView[] } | null;
  warnings: string[];
  connections: StoreConnection[];
  workflows: Array<{ flow_id: string; version: number; flow_name: string | null; updated_at: number; provider_key?: string }>;
  workflow_binding?: "explicito" | "automatico" | "por_defecto";
};

/* Fase 23: flujos de compra del tenant (menu "Flujos de compra"). */
export type CommerceWorkflowItem = {
  flow_id: string;
  name: string;
  status: string;
  published_version: number | null;
  provider_key: string | null;
  provider_label: string | null;
  org_id: string;
  company_id: string;
  connections: Array<{ connection_id: string; label: string; provider_key: string; provider_label: string; status: string }>;
  agents: Array<{ agent_id: string; agent_name: string; mode: "explicito" | "automatico"; connection: { connection_id: string; label: string } | null }>;
  description?: string;
};

export type DefaultWorkflowPayload = {
  name: string;
  description: string;
  marker: string;
  graph: { nodes: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> };
  catalog: Record<string, { label: string; mandatory: boolean; capability: string | null; slots: string[] }>;
  guards: Record<string, string>;
  fixed_guards: string[];
  channel_behaviors: Record<string, string[]>;
};

export type SimulationResult = {
  handled: boolean;
  source: string;
  answer: string;
  redirect_to: string | null;
  checkout_stage: string | null;
  products: Array<Record<string, unknown>> | null;
  trace: Array<{ node_id: string; name: string; status: string; duration_ms: number; input: unknown; output: unknown; error: string | null; reason: string | null }>;
  execution_id: string | null;
  calls: Array<{ tool: string; status: string; reason?: string }>;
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

export const listStoreProviders = (token: string, scope: Scope) => send<StoreProvidersPayload>(token, `/commerce/providers${query(scope)}`);
export const listStores = (token: string, scope: Scope) => send<{ items: StoreConnection[] }>(token, `/connections/stores${query(scope)}`);
export const createStore = (token: string, scope: Scope, body: Record<string, unknown>) =>
  send<StoreConnection>(token, `/connections/stores${query(scope)}`, { method: "POST", body: JSON.stringify(body) });
export const updateStore = (token: string, scope: Scope, id: string, body: Record<string, unknown>) =>
  send<StoreConnection>(token, `/connections/stores/${encodeURIComponent(id)}${query(scope)}`, { method: "PUT", body: JSON.stringify(body) });
export const deleteStore = (token: string, scope: Scope, id: string) =>
  send<{ deleted: string }>(token, `/connections/stores/${encodeURIComponent(id)}${query(scope)}`, { method: "DELETE" });
export const testStore = (token: string, scope: Scope, id: string) =>
  send<{ ok: boolean; detail: string }>(token, `/connections/stores/${encodeURIComponent(id)}/test${query(scope)}`, { method: "POST", body: "{}" });
export const testStoreTool = (token: string, scope: Scope, id: string, tool: string, args: Record<string, unknown>, confirmWrite = false) =>
  send<{ ok: boolean; duration_ms: number; result?: unknown; error?: string }>(token, `/connections/stores/${encodeURIComponent(id)}/test-tool${query(scope)}`, {
    method: "POST",
    body: JSON.stringify({ tool, arguments: args, confirm_write: confirmWrite }),
  });
export const migrateLegacyStore = (token: string, scope: Scope) =>
  send<{ outcome: string; connection: StoreConnection | null; missing?: string[] }>(token, `/connections/stores/migrate-legacy${query(scope)}`, {
    method: "POST",
    body: "{}",
  });
export const getDefaultWorkflow = (token: string, scope: Scope) => send<DefaultWorkflowPayload>(token, `/commerce/workflow/default-graph${query(scope)}`);
export const getAgentCommerce = (token: string, agentId: string, scope: Scope) =>
  send<AgentCommerceView>(token, `/agents/${encodeURIComponent(agentId)}/commerce${query(scope)}`);
export const saveAgentCommerce = (token: string, agentId: string, scope: Scope, body: { enabled: boolean; connection_id: string | null; flow_id: string | null }) =>
  send<AgentCommerceView>(token, `/agents/${encodeURIComponent(agentId)}/commerce${query(scope)}`, { method: "PUT", body: JSON.stringify(body) });
export const simulateCommerce = (token: string, agentId: string, scope: Scope, body: { message: string; session_id: string; channel: string; allow_writes: boolean }) =>
  send<SimulationResult>(token, `/agents/${encodeURIComponent(agentId)}/commerce/simulate${query(scope)}`, { method: "POST", body: JSON.stringify(body) });
export const listCommerceWorkflows = (token: string, scope: Scope) =>
  send<{ items: CommerceWorkflowItem[]; provider_labels: Record<string, string>; brands?: Record<string, { key: string; label: string; color: string; icon: string; monogram: string }> }>(
    token,
    `/commerce/workflows${query(scope)}`,
  );
