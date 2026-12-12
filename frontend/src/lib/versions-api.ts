/* Historial de versiones de la configuracion del agente (agente, memoria, herramientas, voz y tope de gasto). */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type VersionSource = "baseline" | "agent" | "memory" | "tools" | "voice" | "budget" | "restore";

export type AgentVersionRow = {
  number: number;
  source: VersionSource | string;
  source_label: string;
  note: string | null;
  created_by: string | null;
  created_at: number;
  changed_sections: string[];
  change_count: number;
};

export type AgentVersionList = {
  agent_id: string;
  current_number: number | null;
  current_matches_latest: boolean;
  versions: AgentVersionRow[];
};

export type VersionChange = {
  section: string;
  section_label: string;
  field: string;
  before: unknown;
  after: unknown;
};

export type AgentVersionDetail = {
  number: number;
  source: string;
  source_label: string;
  note: string | null;
  created_by: string | null;
  created_at: number;
  snapshot: Record<string, Record<string, unknown>>;
  changes: VersionChange[];
  restore_changes: VersionChange[];
};

export type RestoreResult = {
  restored_from: number;
  new_number: number | null;
  applied: string[];
  failed: Array<{ section: string; section_label: string; error: string }>;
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
    headers: { Authorization: `Bearer ${accessToken}` },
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

const base = (agentId: string) => `/agents/${encodeURIComponent(agentId)}/versions`;

export function listAgentVersions(accessToken: string, agentId: string, scope: Scope): Promise<AgentVersionList> {
  return send(accessToken, `${base(agentId)}${query(scope)}`);
}

export function getAgentVersion(accessToken: string, agentId: string, scope: Scope, number: number): Promise<AgentVersionDetail> {
  return send(accessToken, `${base(agentId)}/${number}${query(scope)}`);
}

export function restoreAgentVersion(accessToken: string, agentId: string, scope: Scope, number: number): Promise<RestoreResult> {
  return send(accessToken, `${base(agentId)}/${number}/restore${query(scope)}`, { method: "POST" });
}
