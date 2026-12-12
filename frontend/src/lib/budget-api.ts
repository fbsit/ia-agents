/* Tope de gasto mensual por agente (ajustes + gasto del mes). */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type BudgetAction = "degrade" | "block";

export type BudgetSettings = {
  enabled: boolean;
  monthly_limit_usd: number;
  warn_percent: number;
  action: BudgetAction;
  block_message: string;
};

export type BudgetStatus = {
  settings: BudgetSettings;
  month: string;
  state: "ok" | "warning" | "limit";
  percent: number;
  measured: boolean;
  spent_usd: number;
  turns: number;
  llm_turns: number;
  unpriced_turns: number;
  unpriced_models: string[];
  prompt_tokens: number;
  completion_tokens: number;
  /** Gasto de los turnos de chat. */
  chat_spent_usd?: number;
  /** Gasto fuera del chat por origen: reindex, evaluation, memory, skills. */
  other_spent_usd?: Record<string, number>;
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

export function getAgentBudget(accessToken: string, agentId: string, scope: Scope): Promise<BudgetStatus> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/budget${query(scope)}`);
}

export function saveAgentBudget(accessToken: string, agentId: string, scope: Scope, settings: BudgetSettings): Promise<BudgetStatus> {
  return send(accessToken, `/agents/${encodeURIComponent(agentId)}/budget${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify(settings),
  });
}
