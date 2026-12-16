/* Biblioteca de conocimiento del agente: aportes de developers por MCP, clasificados por el agente. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type LibraryKind = { key: string; label: string };

export type LibraryEntryBrief = {
  entry_id: string;
  title: string;
  kind: string;
  kind_label: string;
  system: string;
  tags: string[];
  summary: string;
  authors: string[];
  version: number;
  updated_at: number;
};

export type LibraryEntry = {
  entry_id: string;
  title: string;
  kind: string;
  system: string | null;
  tags: string[];
  summary: string;
  body: string;
  status: "publicada" | "por_revisar" | "descartada";
  confidence: number;
  review_reasons: string[];
  authors: string[];
  merge_into: string | null;
  /** Titulo de la entrada que esta propone actualizar. */
  merge_into_title?: string | null;
  version: number;
  updated_at: number;
};

export type LibraryToken = {
  token_id: string;
  label: string;
  hint: string;
  created_at: number;
  last_used_at: number | null;
  revoked: boolean;
};

export type LibraryContribution = {
  contribution_id: string;
  entry_id: string | null;
  author: string;
  source: string;
  project: string | null;
  excerpt: string;
  action: string;
  created_at: number;
};

export type LibraryOverview = {
  settings: { enabled: boolean; review_threshold: number; agent_tools: boolean; mcp_library_only: boolean; updated_at: number | null };
  counts: Record<"publicada" | "por_revisar" | "descartada", number>;
  kinds: LibraryKind[];
  tokens: LibraryToken[];
  review: LibraryEntry[];
  entries: LibraryEntryBrief[];
  contributions: LibraryContribution[];
  mcp_url: string;
};

export type LibrarySubmitResult = {
  action: "publicada" | "por_revisar" | "actualizada" | "duplicado";
  message: string;
  entry: LibraryEntryBrief;
};

export type LibraryEdits = Partial<Pick<LibraryEntry, "title" | "kind" | "system" | "tags" | "summary" | "body">> & {
  /** Al aprobar: publicar aparte en vez de actualizar la entrada propuesta. */
  separate?: boolean;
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
      const payload = (await response.json()) as { detail?: string; message?: string };
      detail = payload.detail || payload.message || detail;
    } catch {
      // cuerpo no JSON
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

const base = (agentId: string) => `/agents/${encodeURIComponent(agentId)}/library`;

export function getLibrary(token: string, agentId: string, scope: Scope): Promise<LibraryOverview> {
  return send(token, `${base(agentId)}${query(scope)}`);
}

export function saveLibrarySettings(token: string, agentId: string, scope: Scope, settings: { enabled: boolean; review_threshold: number; agent_tools?: boolean; mcp_library_only?: boolean }) {
  return send<LibraryOverview["settings"]>(token, `${base(agentId)}/settings${query(scope)}`, { method: "PUT", body: JSON.stringify(settings) });
}

export function createLibraryToken(token: string, agentId: string, scope: Scope, label: string) {
  return send<LibraryToken & { token: string }>(token, `${base(agentId)}/tokens${query(scope)}`, { method: "POST", body: JSON.stringify({ label }) });
}

export function revokeLibraryToken(token: string, agentId: string, scope: Scope, tokenId: string) {
  return send<LibraryToken>(token, `${base(agentId)}/tokens/${encodeURIComponent(tokenId)}/revoke${query(scope)}`, { method: "POST", body: "{}" });
}

export function contributeToLibrary(token: string, agentId: string, scope: Scope, input: { text: string; project?: string; author?: string }) {
  return send<LibrarySubmitResult>(token, `${base(agentId)}/contributions${query(scope)}`, { method: "POST", body: JSON.stringify(input) });
}

export function getLibraryEntry(token: string, agentId: string, scope: Scope, entryId: string) {
  return send<LibraryEntry & { kind_label: string; contributions: LibraryContribution[] }>(
    token,
    `${base(agentId)}/entries/${encodeURIComponent(entryId)}${query(scope)}`
  );
}

export function libraryEntryAction(
  token: string,
  agentId: string,
  scope: Scope,
  entryId: string,
  action: "approve" | "update" | "discard",
  edits: LibraryEdits = {}
) {
  return send<LibraryEntry>(token, `${base(agentId)}/entries/${encodeURIComponent(entryId)}/${action}${query(scope)}`, {
    method: "POST",
    body: JSON.stringify(edits),
  });
}
