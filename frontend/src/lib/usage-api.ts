/* Fase 23: uso del tenant (libro de eventos facturables del AI Engine). Solo conteos reales, sin precios. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type UsageEventType =
  | "chat_turn"
  | "tool_read"
  | "tool_write"
  | "flow_execution"
  | "commerce_cart"
  | "commerce_checkout_link"
  | "commerce_draft_order"
  | "memory_extraction";

export type UsageSummary = {
  from: string;
  to: string;
  totals: Record<UsageEventType, number>;
  labels: Record<UsageEventType, string>;
  days: Array<{ day: string } & Partial<Record<UsageEventType, number>>>;
  agents: Array<{ agent_id: string; agent_name: string } & Partial<Record<UsageEventType, number>>>;
  tokens: { prompt: number; completion: number };
};

export async function getTenantUsage(accessToken: string, scope: { orgId: string; companyId: string }, from: string, to: string): Promise<UsageSummary> {
  const params = new URLSearchParams({ org_id: scope.orgId, company_id: scope.companyId, from, to });
  const response = await fetch(`${PLATFORM_API_BASE_URL}/usage?${params.toString()}`, {
    headers: { Authorization: `Bearer ${accessToken}` },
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
  return response.json() as Promise<UsageSummary>;
}
