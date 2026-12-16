/* Plan y facturacion de la empresa, y panel de la plataforma (solo administradores de la plataforma). */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type PlanLimits = {
  max_agents: number | null;
  monthly_turns: number | null;
  tenant_per_minute: number | null;
  end_user_per_minute: number | null;
};

export type Plan = {
  key: string;
  name: string;
  description: string;
  prices: Record<string, number>;
  limits: PlanLimits;
  trial_days: number;
  public: boolean;
};

export type Subscription = {
  company_id: string;
  plan_key: string;
  status: string;
  effective_status: string;
  provider: string | null;
  currency: string | null;
  current_period_end: number | null;
  trial_end: number | null;
  cancel_at_period_end: boolean;
  pending_plan_key: string | null;
  implicit?: boolean;
};

export type Payment = {
  payment_id: string;
  provider: string;
  amount: number;
  currency: string;
  status: string;
  plan_key: string | null;
  period_end: number | null;
  note: string | null;
  created_at: number;
};

export type BillingView = {
  subscription: Subscription;
  plan: Plan;
  limits: PlanLimits;
  usage: { month: string; turns: number; agents: number | null };
  plans: Plan[];
  currencies: string[];
  providers: Record<string, Array<{ key: string; name: string }>>;
  payments: Payment[];
};

export type CheckoutResult = {
  provider: string;
  url: string | null;
  reference: string | null;
  instructions: string | null;
  plan_key: string;
  amount: number;
  currency: string;
};

export type PlatformTenant = {
  company_id: string;
  name: string;
  org_id: string | null;
  plan_key: string;
  plan_name: string;
  status: string;
  provider: string | null;
  currency: string | null;
  current_period_end: number | null;
  trial_end: number | null;
  limits: PlanLimits;
  limits_override: Partial<PlanLimits>;
  turns_month: number;
  agents: number | null;
  note: string | null;
  monthly_price: number | null;
};

export type PlatformOverview = {
  tenants: number;
  by_status: Record<string, number>;
  mrr: Record<string, number>;
  turns_month: number;
  payments: Array<Payment & { company_id: string }>;
  events: Array<{ event_key: string; provider: string; event_type: string; company_id: string | null; status: string; detail: string | null; received_at: number }>;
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

export function getBilling(accessToken: string, scope: Scope): Promise<BillingView> {
  return send(accessToken, `/billing${query(scope)}`);
}

export function startCheckout(
  accessToken: string,
  scope: Scope,
  body: { plan_key: string; currency: string; provider?: string; email?: string; success_url: string; cancel_url: string },
): Promise<CheckoutResult> {
  return send(accessToken, `/billing/checkout${query(scope)}`, { method: "POST", body: JSON.stringify(body) });
}

export function cancelSubscription(accessToken: string, scope: Scope): Promise<Subscription> {
  return send(accessToken, `/billing/cancel${query(scope)}`, { method: "POST" });
}

export function getPlatformMe(accessToken: string): Promise<{ platform_admin: boolean }> {
  return send(accessToken, "/platform/me");
}

export function getPlatformOverview(accessToken: string): Promise<PlatformOverview> {
  return send(accessToken, "/platform/overview");
}

export function getPlatformTenants(accessToken: string): Promise<{ items: PlatformTenant[]; plans: Plan[] }> {
  return send(accessToken, "/platform/tenants");
}

export function updatePlatformTenant(
  accessToken: string,
  companyId: string,
  body: { plan_key?: string; status?: string; limits_override?: Partial<PlanLimits>; note?: string | null },
): Promise<unknown> {
  return send(accessToken, `/platform/tenants/${encodeURIComponent(companyId)}`, { method: "PUT", body: JSON.stringify(body) });
}

export function recordPlatformPayment(
  accessToken: string,
  companyId: string,
  body: { amount: number; currency: string; months: number; plan_key?: string; note?: string },
): Promise<unknown> {
  return send(accessToken, `/platform/tenants/${encodeURIComponent(companyId)}/payments`, { method: "POST", body: JSON.stringify(body) });
}

export const STATUS_LABELS: Record<string, string> = {
  trialing: "En prueba",
  active: "Activa",
  past_due: "Pago atrasado",
  canceled: "Cancelada",
  suspended: "Suspendida",
  pending: "Pendiente de pago",
  trial_expired: "Prueba vencida",
};

export const PROVIDER_LABELS: Record<string, string> = {
  stripe: "Stripe",
  mercadopago: "Mercado Pago",
  manual: "Transferencia o factura",
};

export function formatMoney(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat("es-CL", { style: "currency", currency, maximumFractionDigits: currency === "CLP" ? 0 : 2 }).format(amount);
  } catch {
    return `${amount} ${currency}`;
  }
}

export function formatDay(ts: number | null): string {
  return ts ? new Intl.DateTimeFormat("es-CL", { dateStyle: "medium" }).format(new Date(ts * 1000)) : "—";
}
