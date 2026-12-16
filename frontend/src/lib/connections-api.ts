/* =====================================================================
   Conexiones nativas por tenant (fase 16): Gmail y Slack via OAuth.
   Spring (platform-api) firma el state y redirige; el AI Engine canjea el
   codigo y guarda los tokens cifrados. Esta API nunca devuelve tokens.
   ===================================================================== */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type ConnectionProvider = "gmail" | "slack";

export type ConnectionPayload = {
  connection_id: string;
  org_id: string;
  company_id: string;
  provider: ConnectionProvider;
  account_label: string;
  account_email: string | null;
  team_id: string | null;
  team_name: string | null;
  bot_user_id: string | null;
  scopes: string[];
  expires_at: number | null;
  status: "active" | "error" | "revoked";
  last_error: string | null;
  created_by: string | null;
  created_at: number;
  updated_at: number;
  last_used_at: number | null;
  gmail_watch_expiration: number | null;
  has_refresh_token: boolean;
  trigger_count: number;
  /** tenant = autorizada con la app propia del tenant; env = credencial global. */
  oauth_source?: "tenant" | "env" | null;
};

/** App OAuth propia del tenant: nunca trae secretos, solo pistas enmascaradas ("…a3f9"). */
export type ConnectorAppPayload = {
  provider: ConnectionProvider;
  has_tenant_app: boolean;
  env_available: boolean;
  client_id: string | null;
  client_secret_hint: string | null;
  signing_secret_hint: string | null;
  pubsub_topic: string | null;
  push_token_hint: string | null;
  app_key: string | null;
  updated_at: number | null;
  updated_by: string | null;
  warnings?: string[];
};

export type ProviderStatusPayload = {
  provider: ConnectionProvider;
  configured: boolean;
  /** tenant = app propia; env = credencial global de la plataforma; none = sin configurar. */
  source?: "tenant" | "env" | "none";
  app?: ConnectorAppPayload;
  app_key?: string | null;
  missing_env?: string[];
  push_path?: string;
  missing: string[];
  scopes: string[];
  callback_path: string;
  push_enabled?: boolean;
  push_topic?: string | null;
  push_token_configured?: boolean;
  poll_seconds?: number;
  events_configured?: boolean;
  events_path?: string;
};

export type ConnectionsPagePayload = {
  items: ConnectionPayload[];
  providers: Record<ConnectionProvider, ProviderStatusPayload>;
  urls?: { gmail_redirect_uri: string; slack_redirect_uri: string; console_base_url: string; slack_events_url?: string; gmail_push_url?: string };
};

export type ConnectorAppsPayload = {
  providers: Record<ConnectionProvider, ProviderStatusPayload>;
  urls?: ConnectionsPagePayload["urls"];
  can_manage: boolean;
};

export type ConnectorAppInput = {
  client_id?: string;
  client_secret?: string;
  signing_secret?: string;
  pubsub_topic?: string;
  push_token?: string;
  rotate_app_key?: boolean;
};

export type ConnectionTestPayload = {
  ok: boolean;
  connection_id: string;
  detail?: Record<string, unknown>;
  error?: string;
  latency_ms: number;
};

export type SlackChannelPayload = {
  id: string;
  name: string;
  is_private: boolean;
  is_member: boolean;
  num_members?: number | null;
};

type Tenant = { orgId: string; companyId: string };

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

async function send<T>(accessToken: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${PLATFORM_API_BASE_URL}${path}`, {
    ...init,
    headers: { Authorization: `Bearer ${accessToken}`, ...(init.body ? { "Content-Type": "application/json" } : {}), ...(init.headers ?? {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(await errorDetail(response));
  }
  return response.json() as Promise<T>;
}

function tenantQuery(tenant: Tenant): string {
  return `org_id=${encodeURIComponent(tenant.orgId)}&company_id=${encodeURIComponent(tenant.companyId)}`;
}

export function listConnections(accessToken: string, tenant: Tenant): Promise<ConnectionsPagePayload> {
  return send(accessToken, `/connections?${tenantQuery(tenant)}`);
}

export function authorizeConnection(
  accessToken: string,
  provider: ConnectionProvider,
  tenant: Tenant,
  scopeSet?: "gmail" | "workspace",
): Promise<{ provider: string; authorization_url: string; redirect_uri: string; expires_in: number }> {
  return send(accessToken, `/connections/${provider}/authorize`, {
    method: "POST",
    body: JSON.stringify({ org_id: tenant.orgId, company_id: tenant.companyId, ...(scopeSet ? { scope_set: scopeSet } : {}) }),
  });
}

/** Fase 18: familias de Google Workspace concedidas por la conexion (scopes incrementales). */
export const GOOGLE_FAMILIES: Array<{ key: string; label: string; scopes: string[] }> = [
  { key: "gmail", label: "Gmail", scopes: ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.modify"] },
  { key: "calendar", label: "Calendar", scopes: ["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"] },
  { key: "drive", label: "Drive", scopes: ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file"] },
  { key: "sheets", label: "Sheets", scopes: ["https://www.googleapis.com/auth/spreadsheets"] },
];

export function testConnection(accessToken: string, connectionId: string, tenant: Tenant): Promise<ConnectionTestPayload> {
  return send(accessToken, `/connections/${encodeURIComponent(connectionId)}/test`, {
    method: "POST",
    body: JSON.stringify({ org_id: tenant.orgId, company_id: tenant.companyId }),
  });
}

export function deleteConnection(
  accessToken: string,
  connectionId: string,
  tenant: Tenant,
): Promise<{ connection_id: string; status: string; provider_revoked: boolean; provider_error: string | null; affected_triggers: number }> {
  return send(accessToken, `/connections/${encodeURIComponent(connectionId)}?${tenantQuery(tenant)}`, { method: "DELETE" });
}

export async function listSlackChannels(accessToken: string, connectionId: string, tenant: Tenant): Promise<SlackChannelPayload[]> {
  const payload = await send<{ channels: SlackChannelPayload[] }>(
    accessToken,
    `/connections/${encodeURIComponent(connectionId)}/slack/channels?${tenantQuery(tenant)}`,
  );
  return payload.channels ?? [];
}

export function listConnectorApps(accessToken: string, tenant: Tenant): Promise<ConnectorAppsPayload> {
  return send(accessToken, `/connections/apps?${tenantQuery(tenant)}`);
}

/** Crea o rota la app OAuth del tenant. Los secretos son de solo escritura: vacío = conservar el guardado. */
export function saveConnectorApp(accessToken: string, provider: ConnectionProvider, tenant: Tenant, input: ConnectorAppInput): Promise<ConnectorAppPayload> {
  return send(accessToken, `/connections/apps/${provider}`, {
    method: "PUT",
    body: JSON.stringify({ org_id: tenant.orgId, company_id: tenant.companyId, ...input }),
  });
}

export function deleteConnectorApp(accessToken: string, provider: ConnectionProvider, tenant: Tenant): Promise<{ provider: string; deleted: boolean }> {
  return send(accessToken, `/connections/apps/${provider}?${tenantQuery(tenant)}`, { method: "DELETE" });
}

export function tenantConnectionsHref(orgId: string | null | undefined): string {
  return orgId ? `/tenants/${encodeURIComponent(orgId)}?tab=conexiones` : "/tenants";
}
