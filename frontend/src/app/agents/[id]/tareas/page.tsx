"use client";

import "../biblioteca/biblioteca.css";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { listOrganizations } from "@/lib/platform-api";
import { approveTask, createTask, decideTask, getTasks, type AgentTask, type TasksOverview } from "@/lib/tasks-api";
import { readSession } from "@/lib/session";

/* Tareas: encargos largos que el agente hace en segundo plano. Primero propone un plan; con tu aprobación (y un
   presupuesto y tope de pasos) investiga solo con lecturas y deja un BORRADOR. Las escrituras quedan en la bandeja. */

const STATUS_LABEL: Record<string, string> = {
  planificando: "preparando el plan",
  esperando_aprobacion: "plan por aprobar",
  en_cola: "en cola",
  ejecutando: "trabajando",
  terminada: "borrador listo",
  incompleta: "borrador incompleto",
  propuso: "borrador + propuesta",
  fallida: "falló",
  rechazada: "plan rechazado",
  cancelada: "cancelada",
  vencida: "plan vencido",
};
const MOVING = new Set(["planificando", "en_cola", "ejecutando"]);

function when(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("es-CL", { dateStyle: "short", timeStyle: "short" });
}

function usd(value: number | null | undefined): string {
  return `${(value ?? 0).toFixed(3)} USD`;
}

type Limits = { budget: string; steps: string };

export default function AgentTasksPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const [orgId, setOrgId] = useState<string | null>(searchParams.get("org_id"));
  const scope = useMemo(() => ({ companyId, orgId: orgId ?? undefined }), [companyId, orgId]);

  const [data, setData] = useState<TasksOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [request, setRequest] = useState("");
  const [title, setTitle] = useState("");
  const [budget, setBudget] = useState("");
  const [steps, setSteps] = useState("");
  const [overrides, setOverrides] = useState<Record<string, Limits>>({});
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    try {
      setData(await getTasks(session.accessToken, params.id, { companyId, orgId: orgId ?? undefined }));
      if (!orgId) {
        const orgs = await listOrganizations(session.accessToken);
        setOrgId(orgs.find((item) => item.company_id === companyId)?.org_id ?? null);
      }
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar las tareas");
    } finally {
      setLoading(false);
    }
  }, [params.id, companyId, orgId, router]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  // Mientras haya tareas en movimiento, refresca cada 5 s (el plan y la ejecución corren en segundo plano).
  const moving = (data?.tasks ?? []).some((task) => MOVING.has(task.status));
  useEffect(() => {
    if (!moving) return;
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [moving, load]);

  const run = async (key: string, fn: (token: string) => Promise<string | void>) => {
    const session = readSession();
    if (!session) return;
    setBusy(key);
    setError("");
    setNotice("");
    try {
      const message = await fn(session.accessToken);
      if (message) setNotice(message);
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo completar la acción");
    } finally {
      setBusy(null);
    }
  };

  const number = (value: string): number | undefined => (value.trim() === "" ? undefined : Number(value));

  const submit = () =>
    run("create", async (token) => {
      await createTask(token, params.id, scope, {
        request: request.trim(),
        title: title.trim() || undefined,
        budget_usd: number(budget),
        max_steps: number(steps),
      });
      setRequest("");
      setTitle("");
      return "Encargo recibido. El agente está preparando el plan; aparece aquí en unos segundos.";
    });

  const limitsFor = (task: AgentTask): Limits => overrides[task.task_id] ?? { budget: String(task.budget_usd), steps: String(task.max_steps) };
  const setLimits = (task: AgentTask, patch: Partial<Limits>) =>
    setOverrides((current) => ({ ...current, [task.task_id]: { ...limitsFor(task), ...patch } }));

  const tasks = data?.tasks ?? [];
  const waiting = tasks.filter((task) => task.status === "esperando_aprobacion").length;
  const monthSpent = tasks.reduce((sum, task) => sum + (task.total_spent_usd ?? 0), 0);
  const canSubmit = request.trim().length >= 15;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface bib-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="tareas" />

            <section className="ds-panel bib-hero" aria-label="Resumen de tareas">
              <div className="bib-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Tareas
                </p>
                <h2>Tareas en segundo plano</h2>
                <p>
                  Encárgale trabajos de varios pasos (“investiga tres proveedores de backups y déjame una comparación”). Primero te muestra un{" "}
                  <strong>plan</strong>; cuando lo apruebas, trabaja solo con <strong>lecturas</strong>, dentro del presupuesto y los pasos que
                  elijas, y te deja un <strong>borrador</strong> para revisar. Si algo requiere enviar o modificar, queda como propuesta en la bandeja.
                </p>
              </div>
              <dl className="bib-stats">
                <div>
                  <dt>Tareas</dt>
                  <dd>{data ? tasks.length : "—"}</dd>
                </div>
                <div>
                  <dt>Planes por aprobar</dt>
                  <dd className={waiting ? "is-warn" : ""}>{data ? waiting : "—"}</dd>
                </div>
                <div>
                  <dt>En curso</dt>
                  <dd className="is-on">{data ? tasks.filter((task) => MOVING.has(task.status)).length : "—"}</dd>
                </div>
                <div>
                  <dt>Gasto (recientes)</dt>
                  <dd>{data ? `${monthSpent.toFixed(2)} USD` : "—"}</dd>
                </div>
              </dl>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <p>{error}</p>
                </div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert bib-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <p>{notice}</p>
                </div>
              </div>
            ) : null}
            {data?.proposals_paused ? (
              <div className="ds-alert ds-alert--danger" role="status">
                <i className="pi pi-pause" aria-hidden="true" />
                <div>
                  <p>Las propuestas automáticas están pausadas (Agente → Rutinas): las tareas solo leen y no dejan propuestas.</p>
                </div>
              </div>
            ) : null}

            <div className="bib-grid">
              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="task-form-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="task-form-title">Nuevo encargo</h3>
                      <p className="bib-sub">
                        También se lo puedes pedir por voz si el agente programa rutinas por conversación. Hasta {data?.limits.max_active ?? "—"} en
                        curso y {data?.limits.max_per_day ?? "—"} por día; cada ejecución corta a los {data?.limits.timeout_minutes ?? "—"} minutos.
                      </p>
                      <p className="bib-sub">
                        {data?.executor.mode === "api"
                          ? "Las tareas se hacen con la API del tenant."
                          : data?.executor.pc_ready
                            ? "Tu PC está en línea: Jarvis las hace con Claude Code en tu PC (tu cuenta, sin gasto de API)."
                            : data?.executor.mode === "local"
                              ? "Las tareas esperan a tu PC: abre Jarvis en el escritorio."
                              : "Tu PC no está en línea: Jarvis las hará con la API hasta que abras Jarvis en el escritorio."}
                      </p>
                    </div>
                  </header>
                  <input
                    className="bib-input"
                    placeholder="Título (opcional)"
                    value={title}
                    maxLength={100}
                    onChange={(e) => setTitle(e.target.value)}
                  />
                  <textarea
                    className="bib-input"
                    rows={5}
                    placeholder="Qué hay que hacer y qué entregar (ej. Revisa los correos de Cuprum de esta semana y prepara un borrador de respuesta para cada uno)"
                    value={request}
                    maxLength={4000}
                    onChange={(e) => setRequest(e.target.value)}
                  />
                  <div className="bib-row">
                    <span className="ds-label">Presupuesto (USD)</span>
                    <input
                      className="bib-input"
                      type="number"
                      min={0.01}
                      step={0.05}
                      max={data?.limits.max_budget_usd}
                      placeholder={data ? String(data.limits.default_budget_usd) : ""}
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                    />
                    <span className="ds-label">Pasos</span>
                    <input
                      className="bib-input"
                      type="number"
                      min={1}
                      max={data?.limits.max_steps}
                      placeholder={data ? String(data.limits.default_steps) : ""}
                      value={steps}
                      onChange={(e) => setSteps(e.target.value)}
                    />
                  </div>
                  <div className="bib-actions">
                    <button type="button" className="ds-btn ds-btn--primary bib-btn" disabled={!canSubmit || busy === "create"} onClick={() => void submit()}>
                      <i className="pi pi-send" aria-hidden="true" /> Encargar
                    </button>
                  </div>
                </section>
              </div>

              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="task-list-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="task-list-title">Encargos</h3>
                      <p className="bib-sub">Aprueba el plan para que empiece. Puedes ajustar presupuesto y pasos antes de aprobar.</p>
                    </div>
                  </header>
                  {tasks.length === 0 ? <p className="bib-empty">Todavía no hay tareas.</p> : null}
                  <ul className="bib-list">
                    {tasks.map((task) => {
                      const limits = limitsFor(task);
                      const expanded = open === task.task_id;
                      return (
                        <li key={task.task_id} className={["rechazada", "cancelada", "vencida"].includes(task.status) ? "is-muted" : ""}>
                          <div className="bib-entry-head">
                            <strong>{task.title}</strong>
                            <span className="bib-pill">{STATUS_LABEL[task.status] ?? task.status}</span>
                            {task.library_entry_id ? <span className="bib-pill">en la biblioteca, por revisar</span> : null}
                          </div>
                          <p className="bib-summary">{task.request}</p>
                          {task.plan && (task.status === "esperando_aprobacion" || expanded) ? <p className="bib-body">{task.plan}</p> : null}
                          <p className="bib-meta">
                            {when(task.created_at)} ·{" "}
                            {task.executor === "local"
                              ? "en tu PC con Claude Code, sin gasto de API"
                              : `${usd(task.total_spent_usd)} de ${task.budget_usd.toFixed(2)} USD`}{" "}
                            · {task.steps_used}/{task.max_steps} pasos
                            {task.stop_label ? ` · ${task.stop_label}` : ""}
                            {task.status === "esperando_aprobacion" ? ` · vence ${when(task.plan_expires_at)}` : ""}
                            {task.detail && ["fallida", "vencida", "terminada", "incompleta", "propuso"].includes(task.status) ? ` · ${task.detail}` : ""}
                          </p>
                          {task.status === "propuso" ? (
                            <p className="bib-meta">Dejó una propuesta en la bandeja de Agente → Rutinas; no se ejecuta sin tu aprobación.</p>
                          ) : null}
                          {task.result && expanded ? <p className="bib-body">{task.result}</p> : null}

                          {task.status === "esperando_aprobacion" ? (
                            <>
                              <div className="bib-row">
                                <span className="ds-label">Presupuesto (USD)</span>
                                <input
                                  className="bib-input"
                                  type="number"
                                  min={0.01}
                                  step={0.05}
                                  max={data?.limits.max_budget_usd}
                                  value={limits.budget}
                                  onChange={(e) => setLimits(task, { budget: e.target.value })}
                                />
                                <span className="ds-label">Pasos</span>
                                <input
                                  className="bib-input"
                                  type="number"
                                  min={1}
                                  max={data?.limits.max_steps}
                                  value={limits.steps}
                                  onChange={(e) => setLimits(task, { steps: e.target.value })}
                                />
                              </div>
                              <div className="bib-actions">
                                <button
                                  type="button"
                                  className="ds-btn ds-btn--primary bib-btn"
                                  disabled={busy !== null}
                                  onClick={() =>
                                    void run(`approve:${task.task_id}`, async (token) => {
                                      await approveTask(token, params.id, scope, task.task_id, {
                                        budget_usd: number(limits.budget),
                                        max_steps: number(limits.steps),
                                      });
                                      return "Plan aprobado: la tarea está en marcha. Te aviso cuando el borrador esté listo.";
                                    })
                                  }
                                >
                                  <i className="pi pi-check" aria-hidden="true" /> Aprobar plan
                                </button>
                                <button
                                  type="button"
                                  className="ds-btn bib-btn bib-btn--danger"
                                  disabled={busy !== null}
                                  onClick={() =>
                                    void run(`reject:${task.task_id}`, async (token) => {
                                      await decideTask(token, params.id, scope, task.task_id, "reject");
                                      return "Plan rechazado.";
                                    })
                                  }
                                >
                                  Rechazar
                                </button>
                              </div>
                            </>
                          ) : (
                            <div className="bib-actions">
                              {task.result || task.plan ? (
                                <button type="button" className="ds-btn bib-btn" onClick={() => setOpen(expanded ? null : task.task_id)}>
                                  {expanded ? "Ocultar" : task.result ? "Ver borrador" : "Ver plan"}
                                </button>
                              ) : null}
                              {["planificando", "en_cola"].includes(task.status) ? (
                                <button
                                  type="button"
                                  className="ds-btn bib-btn bib-btn--danger"
                                  disabled={busy !== null}
                                  onClick={() =>
                                    void run(`cancel:${task.task_id}`, async (token) => {
                                      await decideTask(token, params.id, scope, task.task_id, "cancel");
                                      return "Tarea cancelada.";
                                    })
                                  }
                                >
                                  Cancelar
                                </button>
                              ) : null}
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </section>
              </div>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
