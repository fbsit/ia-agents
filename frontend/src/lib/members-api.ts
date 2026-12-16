/* Miembros de la organizacion y roles (platform-api: /orgs/{orgId}/members). Roles: admin | operator. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type OrgRole = "admin" | "operator";

export type OrgMember = {
  user_id: string;
  email: string;
  role: OrgRole;
  created_at: string | null;
};

export const ROLE_LABELS: Record<OrgRole, string> = {
  admin: "Administrador",
  operator: "Operador",
};

export const ROLE_HINTS: Record<OrgRole, string> = {
  admin: "Configura agentes, documentos, canales, conectores, catálogo y miembros.",
  operator: "Consulta, prueba agentes, evalúa y deja feedback. No cambia configuración.",
};

async function errorText(response: Response): Promise<string> {
  try {
    const body = await response.json();
    const detail = body?.detail ?? body?.message ?? body?.error;
    if (typeof detail === "string" && detail.trim()) return detail;
  } catch {
    /* cuerpo no JSON */
  }
  if (response.status === 403) return "Necesitas rol de administrador para esta acción.";
  return `Error ${response.status}`;
}

async function call<T>(accessToken: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${accessToken}`,
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(await errorText(response));
  }
  return response.json() as Promise<T>;
}

const base = (orgId: string) => `/orgs/${encodeURIComponent(orgId)}/members`;

export function listMembers(accessToken: string, orgId: string): Promise<OrgMember[]> {
  return call(accessToken, base(orgId));
}

export function addMember(accessToken: string, orgId: string, email: string, role: OrgRole): Promise<OrgMember> {
  return call(accessToken, base(orgId), { method: "POST", body: JSON.stringify({ email, role }) });
}

export function updateMemberRole(accessToken: string, orgId: string, userId: string, role: OrgRole): Promise<OrgMember> {
  return call(accessToken, `${base(orgId)}/${encodeURIComponent(userId)}`, { method: "PATCH", body: JSON.stringify({ role }) });
}

export function removeMember(accessToken: string, orgId: string, userId: string): Promise<{ status: string }> {
  return call(accessToken, `${base(orgId)}/${encodeURIComponent(userId)}`, { method: "DELETE" });
}

/** Rol del usuario actual en la org (llega normalizado en GET /orgs). Cualquier otro valor se trata como operador. */
export function normalizeRole(role: string | null | undefined): OrgRole {
  const value = (role ?? "").trim().toLowerCase();
  return value === "admin" || value === "owner" ? "admin" : "operator";
}
