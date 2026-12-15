"use client";

import "../biblioteca/biblioteca.css";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { listOrganizations } from "@/lib/platform-api";
import {
  createRoutine,
  decideProposal,
  deleteRoutine,
  getRoutines,
  markNotificationRead,
  type RoutineInput,
  type RoutineSchedule,
  type RoutinesOverview,
  resumeProposals,
  runRoutine,
  saveRoutineBrowserRead,
  saveRoutineSettings,
  updateRoutine,
} from "@/lib/routines-api";
import { readSession } from "@/lib/session";

/* Rutinas: instrucciones que el agente corre solo en un horario. Leen (correo, agenda, memoria, biblioteca) y dejan un
   aviso. Si se les permite, PROPONEN una acción que queda en la bandeja: nada se ejecuta sin el botón de aprobar. */

const DAY_LABELS = ["Lu", "Ma", "Mi", "Ju", "Vi", "Sá", "Do"];
const STATUS_LABEL: Record<string, string> = {
  avisada: "dejó un aviso",
  propuso: "propuso una acción",
  sin_novedad: "sin novedad",
  omitida: "omitida",
  error: "error",
  corriendo: "corriendo",
};

function when(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("es-CL", { dateStyle: "short", timeStyle: "short" });
}

type Draft = {
  name: string;
  prompt: string;
  kind: "daily" | "interval";
  time: string;
  days: number[];
  hours: number;
  from: string;
  to: string;
  propose: boolean;
};
const EMPTY: Draft = { name: "", prompt: "", kind: "daily", time: "08:30", days: [0, 1, 2, 3, 4], hours: 2, from: "", to: "", propose: false };
const PROPOSAL_STATUS: Record<string, string> = {
  pendiente: "por aprobar",
  aprobada: "aprobada",
  rechazada: "rechazada",
  fallida: "no se pudo ejecutar",
  vencida: "vencida",
};

export default function AgentRoutinesPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const [orgId, setOrgId] = useState<string | null>(searchParams.get("org_id"));
  const scope = useMemo(() => ({ companyId, orgId: orgId ?? undefined }), [companyId, orgId]);

  const [data, setData] = useState<RoutinesOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    try {
      setData(await getRoutines(session.accessToken, params.id, { companyId, orgId: orgId ?? undefined }));
      if (!orgId) {
        const orgs = await listOrganizations(session.accessToken);
        setOrgId(orgs.find((item) => item.company_id === companyId)?.org_id ?? null);
      }
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar las rutinas");
    } finally {
      setLoading(false);
    }
  }, [params.id, companyId, orgId, router]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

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

  const input = (): RoutineInput => {
    const schedule: RoutineSchedule =
      draft.kind === "daily" ? { kind: "daily", time: draft.time, days: draft.days } : { kind: "interval", hours: draft.hours };
    return {
      name: draft.name.trim(),
      prompt: draft.prompt.trim(),
      schedule,
      active_from: draft.from,
      active_to: draft.to,
      can_propose: draft.propose,
    };
  };

  const save = () =>
    run("save", async (token) => {
      if (editing) {
        await updateRoutine(token, params.id, scope, editing, input());
      } else {
        await createRoutine(token, params.id, scope, input());
      }
      setDraft(EMPTY);
      setEditing(null);
      return editing ? "Rutina actualizada." : "Rutina programada.";
    });

  const edit = (routineId: string) => {
    const routine = data?.routines.find((item) => item.routine_id === routineId);
    if (!routine) return;
    setEditing(routineId);
    setDraft({
      name: routine.name,
      prompt: routine.prompt,
      kind: routine.schedule.kind,
      time: routine.schedule.kind === "daily" ? routine.schedule.time : "08:30",
      days: routine.schedule.kind === "daily" ? routine.schedule.days : EMPTY.days,
      hours: routine.schedule.kind === "interval" ? routine.schedule.hours : 2,
      from: routine.active_from,
      to: routine.active_to,
      propose: routine.can_propose,
    });
  };

  const toggleDay = (day: number) =>
    setDraft((current) => ({
      ...current,
      days: current.days.includes(day) ? current.days.filter((item) => item !== day) : [...current.days, day].sort(),
    }));

  const unread = (data?.notifications ?? []).filter((item) => item.status === "nueva").length;
  const pendingProposals = (data?.proposals ?? []).filter((item) => item.status === "pendiente");
  const canSave = draft.name.trim().length >= 2 && draft.prompt.trim().length >= 8 && (draft.kind === "interval" || draft.days.length > 0);

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface bib-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="rutinas" />

            <section className="ds-panel bib-hero" aria-label="Resumen de rutinas">
              <div className="bib-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Rutinas
                </p>
                <h2>Rutinas programadas</h2>
                <p>
                  El agente revisa solo lo que le pidas, en el horario que elijas, y te deja un aviso. Las rutinas <strong>leen</strong> (correo,
                  agenda, memoria, biblioteca) y, si se lo permites, <strong>proponen</strong> una acción que queda en la bandeja: nada se envía ni
                  se modifica sin tu aprobación.
                </p>
              </div>
              <dl className="bib-stats">
                <div>
                  <dt>Rutinas</dt>
                  <dd>{data ? data.routines.length : "—"}</dd>
                </div>
                <div>
                  <dt>Activas</dt>
                  <dd className="is-on">{data ? data.routines.filter((item) => item.enabled).length : "—"}</dd>
                </div>
                <div>
                  <dt>Avisos nuevos</dt>
                  <dd className={unread ? "is-warn" : ""}>{data ? unread : "—"}</dd>
                </div>
                <div>
                  <dt>Por aprobar</dt>
                  <dd className={pendingProposals.length ? "is-warn" : ""}>{data ? pendingProposals.length : "—"}</dd>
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

            <div className="bib-grid">
              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="rut-form-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="rut-form-title">{editing ? "Editar rutina" : "Nueva rutina"}</h3>
                      <p className="bib-sub">También puedes pedírsela al agente por voz: “todos los días a las 8 resume mi correo”.</p>
                    </div>
                  </header>
                  <label className="bib-switch">
                    <input
                      type="checkbox"
                      role="switch"
                      checked={data?.agent_tools ?? false}
                      disabled={!data || busy === "settings"}
                      onChange={(e) =>
                        void run("settings", async (token) => {
                          await saveRoutineSettings(token, params.id, scope, e.target.checked);
                          return e.target.checked
                            ? "El agente ya puede programar rutinas y leerte los avisos cuando se lo pidas (por voz o uso interno, con tu confirmación)."
                            : "El agente ya no programa rutinas por conversación.";
                        })
                      }
                    />
                    <span>El agente programa rutinas, encarga tareas y lee avisos por conversación</span>
                  </label>
                  <label className="bib-switch">
                    <input
                      type="checkbox"
                      role="switch"
                      checked={data?.browser_read ?? false}
                      disabled={!data || busy === "browser"}
                      onChange={(e) =>
                        void run("browser", async (token) => {
                          await saveRoutineBrowserRead(token, params.id, scope, e.target.checked);
                          return e.target.checked
                            ? "Las rutinas pueden leer tu correo y agenda en el Chrome de tu PC (solo lectura). Cada rutina te pide autorización una vez."
                            : "Las rutinas ya no usan tu Chrome.";
                        })
                      }
                    />
                    <span>Las rutinas leen correo y agenda en el Chrome del PC (solo lectura, cada una con tu autorización)</span>
                  </label>
                  <input
                    className="bib-input"
                    placeholder="Nombre (ej. Resumen de la mañana)"
                    value={draft.name}
                    maxLength={80}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  />
                  <textarea
                    className="bib-input"
                    rows={4}
                    placeholder="Qué revisar y qué avisar (ej. Resume los correos importantes de ayer y mi agenda de hoy)"
                    value={draft.prompt}
                    maxLength={2000}
                    onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
                  />
                  <div className="bib-row">
                    <label className="bib-switch">
                      <input type="radio" checked={draft.kind === "daily"} onChange={() => setDraft({ ...draft, kind: "daily" })} />
                      <span>Hora fija</span>
                    </label>
                    <label className="bib-switch">
                      <input type="radio" checked={draft.kind === "interval"} onChange={() => setDraft({ ...draft, kind: "interval" })} />
                      <span>Cada cierto tiempo</span>
                    </label>
                  </div>
                  {draft.kind === "daily" ? (
                    <div className="bib-row">
                      <input className="bib-input" type="time" value={draft.time} onChange={(e) => setDraft({ ...draft, time: e.target.value })} />
                      {DAY_LABELS.map((label, day) => (
                        <label key={label} className="bib-switch">
                          <input type="checkbox" checked={draft.days.includes(day)} onChange={() => toggleDay(day)} />
                          <span>{label}</span>
                        </label>
                      ))}
                    </div>
                  ) : (
                    <div className="bib-row">
                      <span className="ds-label">Cada</span>
                      <input
                        className="bib-input"
                        type="number"
                        min={1}
                        max={24}
                        value={draft.hours}
                        onChange={(e) => setDraft({ ...draft, hours: Number(e.target.value) })}
                      />
                      <span className="ds-label">horas, entre</span>
                      <input className="bib-input" type="time" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} />
                      <span className="ds-label">y</span>
                      <input className="bib-input" type="time" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} />
                    </div>
                  )}
                  <label className="bib-switch">
                    <input type="checkbox" checked={draft.propose} onChange={(e) => setDraft({ ...draft, propose: e.target.checked })} />
                    <span>Puede proponer acciones (quedan en la bandeja; nada se ejecuta sin tu aprobación)</span>
                  </label>
                  <div className="bib-actions">
                    <button type="button" className="ds-btn ds-btn--primary bib-btn" disabled={!canSave || busy === "save"} onClick={() => void save()}>
                      <i className="pi pi-check" aria-hidden="true" /> {editing ? "Guardar cambios" : "Programar"}
                    </button>
                    {editing ? (
                      <button
                        type="button"
                        className="ds-btn bib-btn"
                        onClick={() => {
                          setEditing(null);
                          setDraft(EMPTY);
                        }}
                      >
                        Cancelar
                      </button>
                    ) : null}
                  </div>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="rut-list-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="rut-list-title">Programadas</h3>
                      <p className="bib-sub">Máximo {data?.limits.max_routines ?? "—"} rutinas; el intervalo mínimo es 1 hora.</p>
                    </div>
                  </header>
                  {(data?.routines ?? []).length === 0 ? <p className="bib-empty">Todavía no hay rutinas.</p> : null}
                  <ul className="bib-list">
                    {(data?.routines ?? []).map((routine) => (
                      <li key={routine.routine_id}>
                        <div className="bib-entry-head">
                          <strong>{routine.name}</strong>
                          <span className="bib-pill">{routine.enabled ? routine.schedule_label : "pausada"}</span>
                          {routine.can_propose ? <span className="bib-pill">propone</span> : null}
                          {routine.browser_access === "si" ? <span className="bib-pill">lee en Chrome</span> : null}
                          {routine.browser_access === "pedido" ? <span className="bib-pill">esperando autorización</span> : null}
                        </div>
                        <p className="bib-summary">{routine.prompt}</p>
                        <p className="bib-meta">
                          Próxima: {routine.enabled ? when(routine.next_run_at) : "—"} · Última: {when(routine.last_run_at)}
                          {routine.last_status ? ` (${STATUS_LABEL[routine.last_status] ?? routine.last_status})` : ""}
                        </p>
                        <div className="bib-actions">
                          <button
                            type="button"
                            className="ds-btn bib-btn"
                            disabled={busy !== null}
                            onClick={() =>
                              void run(`run:${routine.routine_id}`, async (token) => {
                                await runRoutine(token, params.id, scope, routine.routine_id);
                                return "Corriendo ahora; el aviso aparece en unos segundos (recarga si no lo ves).";
                              })
                            }
                          >
                            <i className="pi pi-play" aria-hidden="true" /> Probar ahora
                          </button>
                          <button
                            type="button"
                            className="ds-btn bib-btn"
                            disabled={busy !== null}
                            onClick={() =>
                              void run(`toggle:${routine.routine_id}`, async (token) => {
                                await updateRoutine(token, params.id, scope, routine.routine_id, { enabled: !routine.enabled });
                                return routine.enabled ? "Rutina pausada." : "Rutina activa.";
                              })
                            }
                          >
                            {routine.enabled ? "Pausar" : "Activar"}
                          </button>
                          {data?.browser_read ? (
                            <button
                              type="button"
                              className="ds-btn bib-btn"
                              disabled={busy !== null}
                              onClick={() =>
                                void run(`browser:${routine.routine_id}`, async (token) => {
                                  const allow = routine.browser_access !== "si";
                                  await updateRoutine(token, params.id, scope, routine.routine_id, { browser_access: allow ? "si" : "no" });
                                  return allow ? "Esta rutina puede leer tu correo y agenda en tu Chrome." : "Esta rutina ya no usa tu Chrome.";
                                })
                              }
                            >
                              {routine.browser_access === "si" ? "Quitar Chrome" : "Autorizar Chrome"}
                            </button>
                          ) : null}
                          <button type="button" className="ds-btn bib-btn" disabled={busy !== null} onClick={() => edit(routine.routine_id)}>
                            Editar
                          </button>
                          <button
                            type="button"
                            className="ds-btn bib-btn bib-btn--danger"
                            disabled={busy !== null}
                            onClick={() =>
                              void run(`del:${routine.routine_id}`, async (token) => {
                                await deleteRoutine(token, params.id, scope, routine.routine_id);
                                return "Rutina eliminada.";
                              })
                            }
                          >
                            Eliminar
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </section>
              </div>

              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="rut-inbox-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="rut-inbox-title">Bandeja de aprobaciones</h3>
                      <p className="bib-sub">
                        Acciones propuestas por rutinas, tareas o acciones sensibles del chat. Se ejecutan una sola vez y solo con este botón; vencen en 24
                        horas.
                      </p>
                    </div>
                  </header>
                  {data?.breaker.paused ? (
                    <div className="ds-alert ds-alert--danger" role="alert">
                      <i className="pi pi-pause" aria-hidden="true" />
                      <div>
                        <p>Propuestas automáticas pausadas: {data.breaker.reason}. Las rutinas siguen avisando.</p>
                        <button
                          type="button"
                          className="ds-btn bib-btn"
                          disabled={busy !== null}
                          onClick={() =>
                            void run("resume", async (token) => {
                              await resumeProposals(token, params.id, scope);
                              return "Propuestas reanudadas.";
                            })
                          }
                        >
                          Reanudar propuestas
                        </button>
                      </div>
                    </div>
                  ) : null}
                  {(data?.proposals ?? []).length === 0 ? <p className="bib-empty">Nada por aprobar.</p> : null}
                  <ul className="bib-list">
                    {(data?.proposals ?? []).map((item) => (
                      <li key={item.action_id}>
                        <div className="bib-entry-head">
                          <strong>{item.tool_label ?? item.tool}</strong>
                          <span className="bib-pill">{PROPOSAL_STATUS[item.status] ?? item.status}</span>
                          <span className="bib-pill">{item.origin === "conversacion" ? "conversación" : item.origin}</span>
                        </div>
                        <p className="bib-body">{item.preview}</p>
                        {item.risk.length ? <p className="bib-meta">{item.risk.join(" ")}</p> : null}
                        <p className="bib-meta">
                          {when(item.created_at)}
                          {item.status === "pendiente" ? ` · vence ${when(item.expires_at)}` : item.result ? ` · ${item.result.slice(0, 200)}` : ""}
                        </p>
                        {item.status === "pendiente" ? (
                          <div className="bib-actions">
                            <button
                              type="button"
                              className="ds-btn ds-btn--primary bib-btn"
                              disabled={busy !== null}
                              onClick={() =>
                                void run(`approve:${item.action_id}`, async (token) => {
                                  const result = await decideProposal(token, params.id, scope, item.action_id, "approve");
                                  return result.answer || "Acción aprobada y ejecutada.";
                                })
                              }
                            >
                              <i className="pi pi-check" aria-hidden="true" /> Aprobar
                            </button>
                            <button
                              type="button"
                              className="ds-btn bib-btn bib-btn--danger"
                              disabled={busy !== null}
                              onClick={() =>
                                void run(`reject:${item.action_id}`, async (token) => {
                                  await decideProposal(token, params.id, scope, item.action_id, "reject");
                                  return "Propuesta rechazada.";
                                })
                              }
                            >
                              Rechazar
                            </button>
                          </div>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="rut-notices-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="rut-notices-title">Avisos</h3>
                      <p className="bib-sub">Lo que encontraron las rutinas. El escritorio de Jarvis también los lee en voz alta.</p>
                    </div>
                  </header>
                  {(data?.notifications ?? []).length === 0 ? <p className="bib-empty">Sin avisos todavía.</p> : null}
                  <ul className="bib-list">
                    {(data?.notifications ?? []).map((item) => (
                      <li key={item.notification_id}>
                        <div className="bib-entry-head">
                          <strong>{item.title}</strong>
                          <span className="bib-pill">{item.status === "nueva" ? "nuevo" : "leído"}</span>
                        </div>
                        <p className="bib-body">{item.body}</p>
                        <p className="bib-meta">
                          {when(item.created_at)}
                          {item.desktop_delivered_at ? " · entregado al escritorio" : ""}
                        </p>
                        {item.status === "nueva" ? (
                          <div className="bib-actions">
                            <button
                              type="button"
                              className="ds-btn bib-btn"
                              disabled={busy !== null}
                              onClick={() =>
                                void run(`read:${item.notification_id}`, async (token) => {
                                  await markNotificationRead(token, params.id, scope, item.notification_id);
                                })
                              }
                            >
                              Marcar como leído
                            </button>
                          </div>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="rut-runs-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="rut-runs-title">Últimas corridas</h3>
                    </div>
                  </header>
                  {(data?.runs ?? []).length === 0 ? <p className="bib-empty">Sin corridas todavía.</p> : null}
                  <ul className="bib-list">
                    {(data?.runs ?? []).map((item) => (
                      <li key={item.run_id}>
                        <p className="bib-meta">
                          {when(item.started_at)} · {data?.routines.find((r) => r.routine_id === item.routine_id)?.name ?? "rutina eliminada"} ·{" "}
                          {STATUS_LABEL[item.status] ?? item.status}
                          {item.trigger === "manual" ? " (prueba)" : ""}
                          {item.status === "error" && item.detail ? `: ${item.detail}` : ""}
                        </p>
                      </li>
                    ))}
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
