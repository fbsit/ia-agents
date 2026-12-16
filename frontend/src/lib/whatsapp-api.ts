/* Fase 24: WhatsApp Cloud API como conexion del tenant (Tenant > Conexiones > WhatsApp). */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type WhatsAppConnection = {
  connection_id: string;
  label: string;
  phone_number_id: string;
  business_account_id: string | null;
  display_phone: string | null;
  verify_token: string;
  api_version: string;
  public_base_url: string | null;
  agent_id: string | null;
  agent_name: string | null;
  secret_hints: Record<string, string>;
  has_access_token: boolean;
  has_app_secret: boolean;
  /** Numeros del dueno: le habla a su asistente (canal mobile), no como cliente. Requieren App Secret. */
  owner_numbers: string[];
  owner_mode: boolean;
  owner_only?: boolean;
  webhook_url: string;
  legacy_webhook_url: string | null;
  legacy_agent_id: string | null;
  source: "manual" | "migracion";
  company_id: string;
  org_id: string;
  created_at: number;
  updated_at: number;
  status: {
    configured: boolean;
    verified_at: number | null;
    last_inbound_at: number | null;
    last_signature: "valida" | "no_verificada" | "invalida" | null;
    last_send_at: number | null;
    last_send_error: string | null;
    last_test: { at: number | null; ok: boolean | null; detail: string | null };
  };
  warnings: string[];
  /** Entrega de los ultimos dias (bandeja de salida + acuses de Meta). */
  delivery?: {
    days: number;
    total: number;
    delivered: number;
    read: number;
    failed: number;
    retrying: number;
    unacknowledged: number;
    in_flight: number;
    delivery_rate: number | null;
  } | null;
};

export type WhatsAppConnectionsPayload = {
  items: WhatsAppConnection[];
  agents: Array<{ agent_id: string; name: string }>;
  defaults: { api_version: string; public_base_url: string };
};

type Scope = { orgId: string; companyId: string };

function query(scope: Scope): string {
  return `?${new URLSearchParams({ org_id: scope.orgId, company_id: scope.companyId }).toString()}`;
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

const base = (id: string) => `/connections/whatsapp/${encodeURIComponent(id)}`;

export const listWhatsAppConnections = (token: string, scope: Scope) => send<WhatsAppConnectionsPayload>(token, `/connections/whatsapp${query(scope)}`);
export const createWhatsAppConnection = (token: string, scope: Scope, body: Record<string, unknown>) =>
  send<WhatsAppConnection>(token, `/connections/whatsapp${query(scope)}`, { method: "POST", body: JSON.stringify(body) });
export const updateWhatsAppConnection = (token: string, scope: Scope, id: string, body: Record<string, unknown>) =>
  send<WhatsAppConnection>(token, `${base(id)}${query(scope)}`, { method: "PUT", body: JSON.stringify(body) });
export const deleteWhatsAppConnection = (token: string, scope: Scope, id: string) =>
  send<{ deleted: string }>(token, `${base(id)}${query(scope)}`, { method: "DELETE" });
export const testWhatsAppConnection = (token: string, scope: Scope, id: string) =>
  send<{ ok: boolean; detail: string; result: Record<string, unknown> }>(token, `${base(id)}/test${query(scope)}`, { method: "POST", body: "{}" });
export const sendWhatsAppTest = (token: string, scope: Scope, id: string, to: string, text: string) =>
  send<{ ok: boolean; message_id?: string; error?: string }>(token, `${base(id)}/send-test${query(scope)}`, {
    method: "POST",
    body: JSON.stringify({ to, text }),
  });
