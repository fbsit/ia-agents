/* Rutinas programadas del agente (corren solas, solo leen y dejan avisos) y avisos al dueño. */

const PLATFORM_API_BASE_URL =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";

export type RoutineSchedule = { kind: "daily"; time: string; days: number[] } | { kind: "interval"; hours: number };

export type Routine = {
  routine_id: string;
  name: string;
  prompt: string;
  schedule: RoutineSchedule;
  schedule_label: string;
  timezone: string;
  active_from: string;
  active_to: string;
  enabled: boolean;
  can_propose: boolean;
  /** Leer correo y agenda en el Chrome del PC: "" sin pedir, "pedido" (aviso enviado), "si", "no". */
  browser_access: "" | "pedido" | "si" | "no";
  next_run_at: number | null;
  last_run_at: number | null;
  last_status: string | null;
  last_detail: string | null;
};

export type RoutineNotification = {
  notification_id: string;
  routine_id: string | null;
  title: string;
  body: string;
  status: "nueva" | "leida";
  desktop_delivered_at: number | null;
  created_at: number;
};

export type RoutineRun = {
  run_id: string;
  routine_id: string;
  trigger: string;
  status: string;
  detail: string | null;
  started_at: number;
  finished_at: number | null;
};

export type Proposal = {
  action_id: string;
  origin: "rutina" | "conversacion" | "tarea";
  routine_id: string | null;
  tool: string;
  tool_label: string | null;
  preview: string;
  risk: string[];
  status: "pendiente" | "aprobada" | "rechazada" | "fallida" | "vencida";
  result: string | null;
  created_at: number;
  expires_at: number;
  decided_at: number | null;
};

export type Breaker = { paused: boolean; reason: string | null; consecutive_rejections: number; limit_consecutive: number; limit_daily: number };

export type RoutinesOverview = {
  routines: Routine[];
  notifications: RoutineNotification[];
  runs: RoutineRun[];
  limits: { max_routines: number; max_runs_per_day: number; min_interval_hours: number };
  default_timezone: string;
  agent_tools: boolean;
  browser_read: boolean;
  proposals: Proposal[];
  breaker: Breaker;
};

export type RoutineInput = Partial<Pick<Routine, "name" | "prompt" | "schedule" | "timezone" | "active_from" | "active_to" | "enabled" | "can_propose">> & {
  browser_access?: "" | "si" | "no";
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

const base = (agentId: string) => `/agents/${encodeURIComponent(agentId)}`;

export function getRoutines(token: string, agentId: string, scope: Scope): Promise<RoutinesOverview> {
  return send(token, `${base(agentId)}/routines${query(scope)}`);
}

export function createRoutine(token: string, agentId: string, scope: Scope, input: RoutineInput) {
  return send<Routine>(token, `${base(agentId)}/routines${query(scope)}`, { method: "POST", body: JSON.stringify(input) });
}

export function updateRoutine(token: string, agentId: string, scope: Scope, routineId: string, input: RoutineInput) {
  return send<Routine>(token, `${base(agentId)}/routines/${encodeURIComponent(routineId)}${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function deleteRoutine(token: string, agentId: string, scope: Scope, routineId: string) {
  return send<{ deleted: boolean }>(token, `${base(agentId)}/routines/${encodeURIComponent(routineId)}${query(scope)}`, { method: "DELETE" });
}

export function runRoutine(token: string, agentId: string, scope: Scope, routineId: string) {
  return send<{ queued: boolean }>(token, `${base(agentId)}/routines/${encodeURIComponent(routineId)}/run${query(scope)}`, {
    method: "POST",
    body: "{}",
  });
}

export function markNotificationRead(token: string, agentId: string, scope: Scope, notificationId: string) {
  return send<{ read: boolean }>(token, `${base(agentId)}/notifications/${encodeURIComponent(notificationId)}/read${query(scope)}`, {
    method: "POST",
    body: "{}",
  });
}

export function saveRoutineSettings(token: string, agentId: string, scope: Scope, agentTools: boolean) {
  return send<{ agent_tools: boolean }>(token, `${base(agentId)}/routines/settings${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify({ agent_tools: agentTools }),
  });
}

/** Las rutinas leen correo y agenda en el Chrome del PC (solo lectura; cada rutina se autoriza aparte). */
export function saveRoutineBrowserRead(token: string, agentId: string, scope: Scope, enabled: boolean) {
  return send<{ browser_read: boolean }>(token, `${base(agentId)}/routines/settings${query(scope)}`, {
    method: "PUT",
    body: JSON.stringify({ browser_read: enabled }),
  });
}

export function decideProposal(token: string, agentId: string, scope: Scope, actionId: string, decision: "approve" | "reject") {
  return send<{ status: string; answer: string }>(token, `${base(agentId)}/proposals/${encodeURIComponent(actionId)}/${decision}${query(scope)}`, {
    method: "POST",
    body: "{}",
  });
}

export function resumeProposals(token: string, agentId: string, scope: Scope) {
  return send<Breaker>(token, `${base(agentId)}/routines/proposals/resume${query(scope)}`, { method: "POST", body: "{}" });
}
