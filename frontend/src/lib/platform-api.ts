const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ??
  "http://localhost:8081";

export type LoginPayload = {
  user_id: string;
  email: string;
  memberships: Array<{ org_id: string; role: string }>;
  tokens: {
    access_token: string;
    refresh_token: string;
    token_type: "bearer";
  };
};

export type AuthTokensPayload = {
  access_token: string;
  refresh_token: string;
  token_type: "bearer";
};

export type OrganizationPayload = {
  org_id: string;
  name: string;
  company_id: string;
  role: string;
};

export type AgentPayload = {
  agent_id: string;
  org_id: string;
  company_id: string;
  name: string;
  objective: string;
  tone: string;
  description: string;
  rag_backend: string;
  generation_provider: "auto" | "openai" | "anthropic";
  use_openai_generation: boolean;
  openai_model: string;
  knowledge_dir: string;
  index_path: string;
  indexed_at: string | null;
  documents_count: number;
  clubhx_tenant_id?: string | null;
  clubhx_shop_domain?: string | null;
  clubhx_storefront_url?: string | null;
  commerce_enabled?: boolean;
};

export type AgentDocumentPayload = {
  document_id: string;
  agent_id: string;
  filename: string;
  size_bytes: number;
  status: "uploaded" | "indexed" | "failed";
  indexed_at: string | null;
  error_message: string | null;
  created_at: string;
  operational_section: string | null;
  learning_summary: string | null;
  summary_updated_at: string | null;
};

export type AgentIndexStatusPayload = {
  agent_id: string;
  has_index: boolean;
  indexed_at: string | null;
  documents_total: number;
  documents_indexed: number;
  documents_failed: number;
  documents_uploaded: number;
  last_error: string | null;
  latest_build?: AgentIndexBuildPayload | null;
};

export type AgentIndexBuildPayload = {
  build_id: string;
  agent_id: string;
  status: "queued" | "running" | "done" | "failed";
  backend: string | null;
  total_documents: number | null;
  total_chunks: number | null;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
};

/** El gateway todavia no expone el reindexado asincrono (version anterior de platform-api). */
export class IndexBuildsUnavailableError extends Error {}

export type AgentIndexPayload = {
  agent_id: string;
  backend: string;
  total_documents: number;
  total_chunks: number;
  companies: string[];
  index_path: string;
};

export type ConversationSummaryPayload = {
  session_id: string;
  channel: string;
  status: string;
  message_count: number;
  started_at: string;
  updated_at: string;
  visitor_id: string | null;
  external_user_id: string | null;
  authenticated_user_id: string | null;
  last_message_preview: string;
};

export type ConversationMessagePayload = {
  role: string;
  message_text: string;
  created_at: string;
  intent_label: string | null;
};

export type ConversationReplyResultPayload = {
  delivered: boolean;
  channel: string;
};

export type ConversationStatusPayload = {
  session_id: string;
  status: string;
};

export type AgentChatPayload = {
  agent_id: string;
  company_id: string;
  session_id: string;
  answer: string;
  sources: string[];
  intent_label?: string | null;
  route?: string | null;
  route_reason?: string | null;
  response_mode?: string | null;
  fallback_applied?: boolean;
  retrieval_min_score?: number | null;
  /** Fase 18: accion de escritura que espera confirmacion del usuario. */
  pending_action?: PendingActionPayload | null;
  tool_calls?: ToolCallPayload[] | null;
  /** Fase 19: bloques tipados para tarjetas (independientes del texto del LLM). */
  display_blocks?: DisplayBlockPayload[] | null;
  /** Fase 21: memoria por persona usada en el turno. */
  memory?: AgentChatMemoryPayload | null;
};

export type AgentChatMemoryPayload = {
  mode: "persistent" | "session" | "off";
  subject?: { kind: string; subject_id: string; verified: boolean; display_name?: string | null; kind_label?: string };
  used?: Array<{ id: string; type: string; topic: string; content: string; due_at?: number | null; importance?: number }>;
  new_from_previous?: unknown[];
  hint?: boolean;
  compaction?: { compacted_turns: number; tokens_before: number; tokens_after: number; has_summary: boolean };
};

export type DisplayBlockPayload = {
  type: "email_list" | "email" | "event_list" | "slot_list" | "file_list" | "file_text" | "rows" | "channel_list" | "user" | "action_result" | "artifact" | string;
  tool?: string;
  count?: number;
  items?: Array<Record<string, unknown>>;
  item?: Record<string, unknown>;
  header?: string[];
  ok?: boolean;
  action?: string;
  summary?: string;
  ids?: Record<string, string>;
  links?: Record<string, string>;
  /* Fase 20: totales reales, paginacion y triage de correos por categoria de Gmail. */
  total?: number | null;
  total_exact?: boolean;
  has_more?: boolean;
  offset?: number;
  summary_label?: string;
  groups?: Array<{ key: string; label: string; count: number; collapsed?: boolean; items: Array<Record<string, unknown>> }>;
  actions?: { read?: boolean; reply?: boolean; mark_read?: boolean; more?: boolean };
  /* Fase 24: resultado de una skill (type "artifact"): se genera en segundo plano y se abre por link. */
  skill?: string;
  artifact_id?: string;
  title?: string;
  status?: "pending" | "ready" | "failed" | string;
  url?: string;
  kind?: string;
};

export type PendingActionPayload = {
  action_id: string;
  tool: string;
  tool_label?: string | null;
  side_effect: "write";
  args: Record<string, unknown>;
  editable_fields: string[];
  preview: string;
  /** Motivos de riesgo: se propuso tras leer contenido externo con instrucciones sospechosas. */
  risk?: string[];
  expires_at: number;
  status?: string;
};

export type ToolCallPayload = {
  name: string;
  label?: string | null;
  side_effect?: string | null;
  status: string;
  duration_ms: number;
  error?: string | null;
  execution_id?: string | null;
};

export type AgentSetupStepPayload = {
  id: string;
  label: string;
  description: string;
  ready: boolean;
  href: string;
};

export type AgentSetupStatusPayload = {
  agent_id: string;
  company_id: string;
  agent_name: string;
  rag_backend: string;
  progress_percent: number;
  ready_to_publish: boolean;
  next_href: string | null;
  documents_total: number;
  documents_indexed: number;
  test_messages: number;
  steps: AgentSetupStepPayload[];
};

export type AgentWhatsAppConfigPayload = {
  agent_id: string;
  company_id: string;
  webhook_url: string;
  phone_number_id: string | null;
  business_account_id: string | null;
  verify_token: string | null;
  updated_at: string | null;
};

export type AgentWhatsAppValidationPayload = {
  agent_id: string;
  company_id: string;
  ready: boolean;
  has_phone_number_id: boolean;
  has_verify_token: boolean;
  server_has_access_token: boolean;
  company_map_ready: boolean;
  webhook_url: string;
  messages: string[];
};

export type AgentWidgetConfigPayload = {
  agent_id: string;
  widget_id: string;
  endpoint_url: string;
  widget_token: string;
  allowed_origins: string[];
  rate_limit_window_seconds: number;
  rate_limit_max_requests: number;
  snippet_html: string;
};

export type AgentFeedbackSummaryPayload = {
  company_id: string;
  agent_id: string;
  feedback_total: number;
  thumbs_up: number;
  thumbs_down: number;
  positive_rate: number;
  with_comment: number;
  with_expected_answer: number;
};

export type TenantLlmSettingsPayload = {
  company_id: string;
  generation_provider: "auto" | "openai" | "anthropic";
  openai_model: string;
  anthropic_model: string;
  has_openai_api_key: boolean;
  has_anthropic_api_key: boolean;
  openai_api_key_masked: string | null;
  anthropic_api_key_masked: string | null;
  openai_key_source: "tenant" | "env" | "none";
  anthropic_key_source: "tenant" | "env" | "none";
  updated_at: string;
};

export type SkillPayload = {
  skill_id: string;
  org_id: string;
  company_id: string;
  name: string;
  description: string;
  definition_json: string;
  status: "draft" | "published" | "archived";
  published_version: number | null;
};

export type FlowPayload = {
  flow_id: string;
  org_id: string;
  company_id: string;
  name: string;
  description: string;
  graph_json: string;
  status: "draft" | "published" | "archived";
  published_version: number | null;
};

export type PublishResultPayload = {
  id: string;
  type: "skill" | "flow";
  published_version: number;
  status: "published";
  /** Fase 16: avisos del registro de disparadores Gmail/Slack al publicar un flujo. */
  warnings?: string[];
};

export type FlowTraceEntryPayload = {
  node_id: string;
  name: string;
  type: string;
  status: "ok" | "error" | "skipped" | "blocked";
  started_at: string | null;
  duration_ms: number;
  input: unknown;
  output: unknown;
  error: string | null;
  attempts: number;
  attempt_errors?: string[];
  branch?: string | null;
  pinned?: boolean;
  reason?: string;
};

export type RuntimeExecuteResultPayload = {
  execution_id: string;
  type: "skill" | "flow";
  id: string;
  version: number;
  status: string;
  output: Record<string, unknown>;
  trace?: FlowTraceEntryPayload[];
  error?: string | null;
  order?: string[];
  pending_node_ids?: string[];
  started_at?: string | null;
  duration_ms?: number | null;
};

export type FlowDebugOptions = {
  stop_after_node_id?: string;
  pinned_outputs?: Record<string, unknown>;
};

export async function register(email: string, password: string): Promise<{ user_id: string; email: string }> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function login(email: string, password: string): Promise<LoginPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function me(accessToken: string): Promise<{ user_id: string; email: string }> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/me`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function refreshAuth(refreshToken: string): Promise<AuthTokensPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function createOrganization(
  accessToken: string,
  input: { organization_name: string; company_id?: string }
): Promise<{ org_id: string; company_id: string; name: string }> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/orgs`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function listOrganizations(accessToken: string): Promise<OrganizationPayload[]> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/orgs`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getTenantLlmSettings(
  accessToken: string,
  query?: { companyId?: string; orgId?: string }
): Promise<TenantLlmSettingsPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/settings/llm${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function updateTenantLlmSettings(
  accessToken: string,
  input: {
    company_id?: string;
    generation_provider?: "auto" | "openai" | "anthropic";
    openai_model?: string;
    anthropic_model?: string;
    openai_api_key?: string;
    anthropic_api_key?: string;
    clear_openai_api_key?: boolean;
    clear_anthropic_api_key?: boolean;
  }
): Promise<TenantLlmSettingsPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/settings/llm`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function listAgents(
  accessToken: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentPayload[]> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function createAgent(
  accessToken: string,
  input: {
    name: string;
    objective: string;
    tone: string;
    description: string;
    company_id?: string;
    org_id?: string;
    rag_backend: "auto" | "tfidf" | "dense_openai" | "hybrid";
    generation_provider: "auto" | "openai" | "anthropic";
    use_openai_generation: boolean;
    openai_model: string;
    clubhx_tenant_id?: string;
    clubhx_shop_domain?: string;
    clubhx_storefront_url?: string;
  }
): Promise<AgentPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export type AgentUpdateInput = Partial<Pick<AgentPayload,
  "name" | "objective" | "tone" | "description" | "rag_backend" | "generation_provider" | "use_openai_generation" | "openai_model">>;

/** Edita el agente (PATCH). Cada guardado deja una version en el historial del agente. */
export async function updateAgent(
  accessToken: string,
  agentId: string,
  input: AgentUpdateInput,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";
  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}${suffix}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify({ ...input, company_id: query?.companyId, org_id: query?.orgId }),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function deleteAgent(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<void> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}${suffix}`, {
    method: "DELETE",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }
}

export async function getAgentDocuments(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentDocumentPayload[]> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/documents${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function uploadAgentDocument(
  accessToken: string,
  agentId: string,
  file: File,
  input?: { companyId?: string; orgId?: string; operationalSection?: string }
): Promise<AgentDocumentPayload> {
  const params = new URLSearchParams();
  if (input?.companyId) {
    params.set("company_id", input.companyId);
  }
  if (input?.orgId) {
    params.set("org_id", input.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const formData = new FormData();
  formData.append("file", file);
  if (input?.operationalSection) {
    formData.append("operational_section", input.operationalSection);
  }

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/documents${suffix}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
    body: formData,
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function deleteAgentDocument(
  accessToken: string,
  agentId: string,
  documentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<{ status: string; document_id: string }> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/documents/${encodeURIComponent(documentId)}${suffix}`,
    {
      method: "DELETE",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    }
  );

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export type AgentIndexMapChunk = {
  id: string;
  source: string;
  position: number;
  preview: string;
  x: number;
  y: number;
  z: number;
  cluster: number;
  terms: string[];
};

export type AgentIndexMapCluster = {
  id: number;
  label: string;
  terms: string[];
  size: number;
};

export type AgentIndexMapEdge = {
  source: string;
  target: string;
  similarity: number;
};

export type AgentIndexMapPayload = {
  backend: string | null;
  total_chunks: number;
  dimensions: number;
  projection: string;
  chunks: AgentIndexMapChunk[];
  clusters: AgentIndexMapCluster[];
  edges: AgentIndexMapEdge[];
  reason?: string | null;
};

export async function getAgentIndexMap(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentIndexMapPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  let response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/index/map${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  // Respaldo en desarrollo: si el gateway aun no tiene la ruta (404), la consola la calcula localmente.
  if (response.status === 404) {
    response = await fetch(`/api/agents/${encodeURIComponent(agentId)}/index-map${suffix}`, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      cache: "no-store",
    });
  }

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getAgentIndexStatus(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentIndexStatusPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/index/status${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function rebuildAgentIndex(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentIndexPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/index/rebuild${suffix}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

function indexQuerySuffix(query?: { companyId?: string; orgId?: string }): string {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  return params.size > 0 ? `?${params.toString()}` : "";
}

/** Encola un reindexado (o devuelve el que ya esta en curso). Responde al instante: el indice se construye en la cola. */
export async function startAgentIndexBuild(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentIndexBuildPayload> {
  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/index/builds${indexQuerySuffix(query)}`,
    { method: "POST", headers: { Authorization: `Bearer ${accessToken}` } }
  );
  if (response.status === 404 || response.status === 405) {
    throw new IndexBuildsUnavailableError("Reindexado asincrono no disponible");
  }
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return response.json();
}

export async function getAgentIndexBuild(
  accessToken: string,
  agentId: string,
  buildId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentIndexBuildPayload> {
  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/index/builds/${encodeURIComponent(buildId)}${indexQuerySuffix(query)}`,
    { method: "GET", headers: { Authorization: `Bearer ${accessToken}` } }
  );
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return response.json();
}

/**
 * Reindexa sin el corte de 30 s del gateway: encola y consulta el estado hasta que termina.
 * Si el gateway es anterior (sin /index/builds), cae al reindexado sincrono.
 */
export async function rebuildAgentIndexAsync(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string },
  onProgress?: (build: AgentIndexBuildPayload) => void
): Promise<AgentIndexPayload> {
  let build: AgentIndexBuildPayload;
  try {
    build = await startAgentIndexBuild(accessToken, agentId, query);
  } catch (exc) {
    if (exc instanceof IndexBuildsUnavailableError) {
      return rebuildAgentIndex(accessToken, agentId, query);
    }
    throw exc;
  }
  const deadline = Date.now() + 30 * 60 * 1000;
  let delay = 1000;
  while (build.status === "queued" || build.status === "running") {
    onProgress?.(build);
    if (Date.now() > deadline) {
      throw new Error("El reindexado sigue en curso. Revisa el estado del índice en unos minutos.");
    }
    await new Promise((resolve) => setTimeout(resolve, delay));
    delay = Math.min(delay * 1.5, 5000);
    build = await getAgentIndexBuild(accessToken, agentId, build.build_id, query);
  }
  if (build.status === "failed") {
    throw new Error(build.error || "No se pudo reconstruir el índice");
  }
  return {
    agent_id: build.agent_id,
    backend: build.backend ?? "",
    total_documents: build.total_documents ?? 0,
    total_chunks: build.total_chunks ?? 0,
    companies: [],
    index_path: "",
  };
}

export async function listConversations(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string; status?: string; limit?: number }
): Promise<ConversationSummaryPayload[]> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  if (query?.status) {
    params.set("status", query.status);
  }
  if (query?.limit) {
    params.set("limit", String(query.limit));
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export function buildConversationsStreamUrl(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string; status?: string; limit?: number }
): string {
  const params = new URLSearchParams();
  params.set("access_token", accessToken);
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  if (query?.status) {
    params.set("status", query.status);
  }
  if (query?.limit) {
    params.set("limit", String(query.limit));
  }
  return `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/stream?${params.toString()}`;
}

export function buildConversationMessagesStreamUrl(
  accessToken: string,
  agentId: string,
  sessionId: string,
  query?: { companyId?: string; orgId?: string }
): string {
  const params = new URLSearchParams();
  params.set("access_token", accessToken);
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  return `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(
    sessionId
  )}/messages/stream?${params.toString()}`;
}

export async function getConversationMessages(
  accessToken: string,
  agentId: string,
  sessionId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<ConversationMessagePayload[]> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(sessionId)}/messages${suffix}`,
    {
      method: "GET",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    }
  );

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function sendHumanReply(
  accessToken: string,
  agentId: string,
  sessionId: string,
  input: { message: string; companyId?: string; orgId?: string }
): Promise<ConversationReplyResultPayload> {
  const params = new URLSearchParams();
  if (input.companyId) {
    params.set("company_id", input.companyId);
  }
  if (input.orgId) {
    params.set("org_id", input.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(sessionId)}/reply${suffix}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ message: input.message }),
    }
  );

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function takeoverConversation(
  accessToken: string,
  agentId: string,
  sessionId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<ConversationStatusPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(sessionId)}/takeover${suffix}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    }
  );

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function releaseConversation(
  accessToken: string,
  agentId: string,
  sessionId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<ConversationStatusPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(sessionId)}/release${suffix}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    }
  );

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function chatWithAgent(
  accessToken: string,
  agentId: string,
  input: {
    message: string;
    sessionId?: string;
    companyId?: string;
    orgId?: string;
    useOpenAiGeneration?: boolean;
    generationProvider?: "auto" | "openai" | "anthropic";
    generationModel?: string;
    channel?: string;
    topK?: number;
  }
): Promise<AgentChatPayload> {
  const params = new URLSearchParams();
  if (input.companyId) {
    params.set("company_id", input.companyId);
  }
  if (input.orgId) {
    params.set("org_id", input.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/chat${suffix}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify({
      message: input.message,
      top_k: input.topK ?? 4,
      session_id: input.sessionId,
      channel: input.channel,
      use_openai_generation: input.useOpenAiGeneration,
      generation_provider: input.generationProvider,
      generation_model: input.generationModel,
      company_id: input.companyId,
      org_id: input.orgId,
    }),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getAgentSetupStatus(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentSetupStatusPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/setup-status${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getAgentWhatsAppConfig(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentWhatsAppConfigPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/channels/whatsapp/config${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function updateAgentWhatsAppConfig(
  accessToken: string,
  agentId: string,
  input: {
    phone_number_id?: string;
    business_account_id?: string;
    verify_token?: string;
    company_id?: string;
    org_id?: string;
  }
): Promise<AgentWhatsAppConfigPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/channels/whatsapp/config`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function validateAgentWhatsAppConfig(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentWhatsAppValidationPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/channels/whatsapp/validate${suffix}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getAgentWidgetConfig(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<AgentWidgetConfigPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/widget-config${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function getAgentFeedbackSummary(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string; days?: number }
): Promise<AgentFeedbackSummaryPayload> {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  if (query?.days) {
    params.set("days", String(query.days));
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";

  const response = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/feedback/summary${suffix}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function listSkills(
  accessToken: string,
  query: { orgId: string; companyId: string }
): Promise<SkillPayload[]> {
  const params = new URLSearchParams({
    org_id: query.orgId,
    company_id: query.companyId,
  });

  const response = await fetch(`${PLATFORM_API_BASE_URL}/skills?${params.toString()}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function createSkill(
  accessToken: string,
  input: {
    org_id: string;
    company_id: string;
    name: string;
    description?: string;
    definition_json?: string;
    status?: "draft" | "published" | "archived";
  }
): Promise<SkillPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/skills`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function publishSkill(
  accessToken: string,
  skillId: string,
  input: { org_id: string; company_id: string }
): Promise<PublishResultPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/skills/${encodeURIComponent(skillId)}/publish`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function updateSkill(
  accessToken: string,
  skillId: string,
  input: {
    org_id: string;
    company_id: string;
    name?: string;
    description?: string;
    definition_json?: string;
    status?: "draft" | "published" | "archived";
  }
): Promise<SkillPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/skills/${encodeURIComponent(skillId)}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function executeSkill(
  accessToken: string,
  skillId: string,
  input: {
    org_id: string;
    company_id: string;
    input?: Record<string, unknown>;
  }
): Promise<RuntimeExecuteResultPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/skills/${encodeURIComponent(skillId)}/execute`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function listFlows(
  accessToken: string,
  query: { orgId: string; companyId: string }
): Promise<FlowPayload[]> {
  const params = new URLSearchParams({
    org_id: query.orgId,
    company_id: query.companyId,
  });

  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows?${params.toString()}`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function createFlow(
  accessToken: string,
  input: {
    org_id: string;
    company_id: string;
    name: string;
    description?: string;
    graph_json?: string;
    status?: "draft" | "published" | "archived";
  }
): Promise<FlowPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function publishFlow(
  accessToken: string,
  flowId: string,
  input: { org_id: string; company_id: string }
): Promise<PublishResultPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows/${encodeURIComponent(flowId)}/publish`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function updateFlow(
  accessToken: string,
  flowId: string,
  input: {
    org_id: string;
    company_id: string;
    name?: string;
    description?: string;
    graph_json?: string;
    status?: "draft" | "published" | "archived";
  }
): Promise<FlowPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows/${encodeURIComponent(flowId)}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

export async function executeFlow(
  accessToken: string,
  flowId: string,
  input: {
    org_id: string;
    company_id: string;
    input?: Record<string, unknown>;
  }
): Promise<RuntimeExecuteResultPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows/${encodeURIComponent(flowId)}/execute`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

/** Ejecuta un grafo inline (sin publicar) para depuracion: paso a paso, probar nodo, ejecutar todo. */
export async function debugFlow(
  accessToken: string,
  input: {
    org_id: string;
    company_id: string;
    graph: Record<string, unknown>;
    input?: Record<string, unknown>;
    options?: FlowDebugOptions;
    flow_id?: string;
  },
  signal?: AbortSignal
): Promise<RuntimeExecuteResultPayload> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}/flows/debug`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(input),
    signal,
  });

  if (!response.ok) {
    throw new Error(await extractError(response));
  }

  return response.json();
}

async function extractError(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: string };
    if (typeof payload.detail === "string" && payload.detail.trim().length > 0) {
      return payload.detail;
    }
  } catch {
    return `Request failed (${response.status})`;
  }
  return `Request failed (${response.status})`;
}

/* ---------- Evaluacion RAG (Faithfulness, Answer Relevance, Context Precision/Recall) ---------- */

export type RagEvalOrigin = "manual" | "generated" | "conversation";

export type RagEvalCasePayload = {
  case_id: string;
  question: string;
  reference_answer: string | null;
  origin: RagEvalOrigin;
  source_ref: string | null;
  created_at: string;
  updated_at: string;
};

export type RagEvalMetricKey = "faithfulness" | "answer_relevance" | "context_precision" | "context_recall";

export type RagEvalMetricResult = {
  score: number | null;
  reason: string;
  details: {
    claims?: Array<{ claim: string; supported: boolean; reason: string }>;
    unsupported_claims?: string[];
    generated_questions?: Array<{ question: string; similarity: number }>;
    noncommittal?: boolean;
    verdicts?: Array<{ index: number; source: string; relevant: boolean; reason: string }>;
    judged_against?: string;
    statements?: Array<{ statement: string; attributed: boolean; reason: string }>;
    missing_statements?: string[];
    error?: boolean;
  };
};

export type RagEvalContextPayload = {
  rank: number;
  source: string;
  score: number;
  text: string;
};

export type RagEvalResultPayload = {
  position: number;
  case_id: string | null;
  question: string;
  reference_answer: string | null;
  origin: RagEvalOrigin | null;
  answer: string | null;
  response_mode: string | null;
  contexts: RagEvalContextPayload[];
  metrics: Partial<Record<RagEvalMetricKey, RagEvalMetricResult>>;
  latency_ms: number | null;
  error: string | null;
};

export type RagEvalRunPayload = {
  run_id: string;
  company_id: string;
  agent_id: string;
  status: "running" | "completed" | "failed";
  created_at: string;
  finished_at: string | null;
  top_k: number;
  judge_provider: string | null;
  judge_model: string | null;
  embedding_method: string | null;
  rag_backend: string | null;
  cases_total: number;
  cases_done: number;
  aggregates: Record<RagEvalMetricKey, number | null>;
  recall_cases: number;
  avg_latency_ms: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  error: string | null;
  results?: RagEvalResultPayload[];
};

async function ragEvalRequest<T>(
  accessToken: string,
  agentId: string,
  path: string,
  init: { method?: string; body?: unknown; query?: { companyId?: string; orgId?: string }; extra?: Record<string, string> } = {}
): Promise<T> {
  const params = new URLSearchParams();
  if (init.query?.companyId) {
    params.set("company_id", init.query.companyId);
  }
  if (init.query?.orgId) {
    params.set("org_id", init.query.orgId);
  }
  for (const [key, value] of Object.entries(init.extra ?? {})) {
    params.set(key, value);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";
  const hasBody = init.body !== undefined;
  const response = await fetch(
    `${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(agentId)}/evaluation/${path}${suffix}`,
    {
      method: init.method ?? "GET",
      headers: {
        ...(hasBody ? { "Content-Type": "application/json" } : {}),
        Authorization: `Bearer ${accessToken}`,
      },
      body: hasBody ? JSON.stringify(init.body) : undefined,
      cache: "no-store",
    }
  );
  if (!response.ok) {
    throw new Error(await extractError(response));
  }
  return response.json();
}

export function listRagEvalCases(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalCasePayload[]> {
  return ragEvalRequest(accessToken, agentId, "dataset", { query });
}

export function createRagEvalCase(
  accessToken: string,
  agentId: string,
  input: { question: string; reference_answer?: string | null },
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalCasePayload> {
  return ragEvalRequest(accessToken, agentId, "dataset", { method: "POST", body: input, query });
}

export function updateRagEvalCase(
  accessToken: string,
  agentId: string,
  caseId: string,
  input: { question: string; reference_answer?: string | null },
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalCasePayload> {
  return ragEvalRequest(accessToken, agentId, `dataset/${encodeURIComponent(caseId)}`, { method: "PUT", body: input, query });
}

export function deleteRagEvalCase(
  accessToken: string,
  agentId: string,
  caseId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<{ status: string; case_id: string }> {
  return ragEvalRequest(accessToken, agentId, `dataset/${encodeURIComponent(caseId)}`, { method: "DELETE", query });
}

export function generateRagEvalCases(
  accessToken: string,
  agentId: string,
  count: number,
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalCasePayload[]> {
  return ragEvalRequest(accessToken, agentId, "dataset/generate", { method: "POST", body: { count }, query });
}

export function sampleRagEvalConversationCases(
  accessToken: string,
  agentId: string,
  count: number,
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalCasePayload[]> {
  return ragEvalRequest(accessToken, agentId, "dataset/sample-conversations", { method: "POST", body: { count }, query });
}

export function listRagEvalRuns(
  accessToken: string,
  agentId: string,
  query?: { companyId?: string; orgId?: string },
  limit = 30
): Promise<RagEvalRunPayload[]> {
  return ragEvalRequest(accessToken, agentId, "runs", { query, extra: { limit: String(limit) } });
}

export function startRagEvalRun(
  accessToken: string,
  agentId: string,
  input: { top_k: number; case_ids?: string[] },
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalRunPayload> {
  return ragEvalRequest(accessToken, agentId, "runs", { method: "POST", body: input, query });
}

export function getRagEvalRun(
  accessToken: string,
  agentId: string,
  runId: string,
  query?: { companyId?: string; orgId?: string }
): Promise<RagEvalRunPayload> {
  return ragEvalRequest(accessToken, agentId, `runs/${encodeURIComponent(runId)}`, { query });
}
