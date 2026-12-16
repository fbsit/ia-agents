/* Tareas largas del agente en segundo plano: plan que apruebas, presupuesto y pasos por tarea, resultado como borrador. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type TaskStatus =
  | "planificando"
  | "esperando_aprobacion"
  | "en_cola"
  | "ejecutando"
  | "terminada"
  | "incompleta"
  | "propuso"
  | "fallida"
  | "rechazada"
  | "cancelada"
  | "vencida";

export type AgentTask = {
  task_id: string;
  title: string;
  request: string;
  status: TaskStatus;
  plan: string | null;
  budget_usd: number;
  max_steps: number;
  spent_usd: number;
  plan_spent_usd: number;
  total_spent_usd: number;
  steps_used: number;
  result: string | null;
  stop_reason: string | null;
  stop_label: string | null;
  library_entry_id: string | null;
  action_id: string | null;
  detail: string | null;
  created_by: string | null;
  created_at: number;
  plan_expires_at: number | null;
  started_at: number | null;
  finished_at: number | null;
  /** local = Claude Code en el PC del dueno (su cuenta, sin API); api = clave del tenant (respaldo). */
  executor: "local" | "api";
  local_cost_usd: number;
};

export type TasksOverview = {
  tasks: AgentTask[];
  limits: {
    default_steps: number;
    max_steps: number;
    default_budget_usd: number;
    max_budget_usd: number;
    timeout_minutes: number;
    max_active: number;
    max_per_day: number;
  };
  executor: { mode: "auto" | "local" | "api"; pc_ready: boolean };
  proposals_paused: boolean;
};

export type TaskInput = { request: string; title?: string; budget_usd?: number; max_steps?: number };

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

const base = (agentId: string) => `/agents/${encodeURIComponent(agentId)}/tasks`;

export function getTasks(token: string, agentId: string, scope: Scope): Promise<TasksOverview> {
  return send(token, `${base(agentId)}${query(scope)}`);
}

export function createTask(token: string, agentId: string, scope: Scope, input: TaskInput) {
  return send<AgentTask>(token, `${base(agentId)}${query(scope)}`, { method: "POST", body: JSON.stringify(input) });
}

export function approveTask(token: string, agentId: string, scope: Scope, taskId: string, limits: { budget_usd?: number; max_steps?: number }) {
  return send<AgentTask>(token, `${base(agentId)}/${encodeURIComponent(taskId)}/approve${query(scope)}`, {
    method: "POST",
    body: JSON.stringify(limits),
  });
}

export function decideTask(token: string, agentId: string, scope: Scope, taskId: string, decision: "reject" | "cancel") {
  return send<AgentTask>(token, `${base(agentId)}/${encodeURIComponent(taskId)}/${decision}${query(scope)}`, { method: "POST", body: "{}" });
}
