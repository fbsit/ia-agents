"use client";

/* Fase 21: memoria por persona del agente. Configuracion (modo, retencion, tipos, politica de datos
   sensibles, identidad verificada del widget), personas con memoria y detalle por persona
   (memorias por tipo y topico, historial, proximos eventos, editar, olvidar, exportar, olvidar todo). */

import "../herramientas/herramientas.css";
import "./memoria.css";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  type MemoryConfig,
  type MemoryConfigView,
  type MemoryItem,
  type MemorySubjectDetail,
  type MemorySubjectRow,
  editMemoryItem,
  exportMemorySubject,
  forgetMemoryItem,
  forgetMemorySubject,
  getMemoryConfig,
  getMemorySubject,
  listMemorySubjects,
  rotateIdentitySecret,
  saveMemoryConfig,
} from "@/lib/memory-api";
import { readSession } from "@/lib/session";
import { KnowledgeMap } from "@/components/knowledge-map";
import { memoryToMap } from "@/lib/memory-map";
import "../knowledge/knowledge-map.css";
import { MemorySettings } from "./memory-settings";

const MODES: Array<{ key: MemoryConfig["mode"]; label: string; hint: string; icon: string }> = [
  { key: "persistent", label: "Memoria eterna", hint: "Aprende de cada persona a lo largo del tiempo (con la retención que definas).", icon: "pi-history" },
  { key: "session", label: "Solo durante la conversación", hint: "Recuerda solo durante la conversación; se borra al cerrar la sesión.", icon: "pi-clock" },
  { key: "off", label: "Apagada", hint: "El agente no guarda nada sobre las personas.", icon: "pi-ban" },
];
const ACTION_LABELS: Record<string, string> = {
  ADD: "Nueva",
  UPDATE: "Actualizada",
  REINFORCE: "Reforzada",
  SUPERSEDE: "Reemplazada",
  FORGET: "Olvidada",
  EXPIRE: "Expirada",
};

function formatDate(ts: number | null | undefined, tz?: string): string {
  if (!ts) {
    return "—";
  }
  return new Intl.DateTimeFormat("es-CL", { dateStyle: "short", timeStyle: "short", timeZone: tz }).format(new Date(ts * 1000));
}

function relative(ts: number | null | undefined): string {
  if (!ts) {
    return "—";
  }
  const diff = Date.now() / 1000 - ts;
  if (diff < 60) return "ahora";
  if (diff < 3600) return `hace ${Math.floor(diff / 60)} min`;
  if (diff < 86400) return `hace ${Math.floor(diff / 3600)} h`;
  return `hace ${Math.floor(diff / 86400)} d`;
}

function dots(value: number): string {
  return "●".repeat(Math.max(0, Math.min(5, value))) + "○".repeat(Math.max(0, 5 - value));
}

function subjectName(row: MemorySubjectRow): string {
  if (row.display_name || row.email) {
    return (row.display_name || row.email) as string;
  }
  return row.subject_kind === "console" ? `Usuario de consola ${row.subject_id.slice(0, 8)}` : row.subject_id;
}

export default function AgentMemoryPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;
  const scope = useMemo(() => ({ companyId, orgId }), [companyId, orgId]);

  const [view, setView] = useState<MemoryConfigView | null>(null);
  const [draft, setDraft] = useState<MemoryConfig | null>(null);
  const [subjects, setSubjects] = useState<MemorySubjectRow[]>([]);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<{ kind: string; id: string } | null>(null);
  const [detail, setDetail] = useState<MemorySubjectDetail | null>(null);
  const [secretOnce, setSecretOnce] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<{ content: string; importance: number; due_date: string }>({ content: "", importance: 3, due_date: "" });
  const [forgetAllOpen, setForgetAllOpen] = useState(false);
  const [deleteTranscripts, setDeleteTranscripts] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [memoryView, setMemoryView] = useState<"list" | "graph">("list");
  const [focusTopic, setFocusTopic] = useState<string | null>(null);

  const token = () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return null;
    }
    return session.accessToken;
  };

  const loadSubjects = useCallback(async (q = "") => {
    const access = readSession()?.accessToken;
    if (!access) return;
    const payload = await listMemorySubjects(access, params.id, scope, q);
    setSubjects(payload.subjects);
  }, [params.id, scope]);

  const load = useCallback(async () => {
    const access = readSession()?.accessToken;
    if (!access) {
      router.replace("/");
      return;
    }
    setLoading(true);
    try {
      const config = await getMemoryConfig(access, params.id, scope);
      setView(config);
      setDraft(config.config);
      await loadSubjects();
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar la memoria");
    } finally {
      setLoading(false);
    }
  }, [params.id, scope, router, loadSubjects]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const loadDetail = useCallback(async (kind: string, id: string) => {
    const access = readSession()?.accessToken;
    if (!access) return;
    try {
      setDetail(await getMemorySubject(access, params.id, scope, kind, id));
      setError("");
    } catch (exc) {
      setDetail(null);
      setError(exc instanceof Error ? exc.message : "No se pudo cargar la persona");
    }
  }, [params.id, scope]);

  useEffect(() => {
    if (!selected) return;
    const timer = window.setTimeout(() => void loadDetail(selected.kind, selected.id), 0);
    return () => window.clearTimeout(timer);
  }, [selected, loadDetail]);

  const patch = (changes: Partial<MemoryConfig>) => setDraft((current) => (current ? { ...current, ...changes } : current));
  const dirty = useMemo(() => Boolean(draft && view && JSON.stringify(draft) !== JSON.stringify(view.config)), [draft, view]);

  const save = async () => {
    const access = token();
    if (!access || !draft) return;
    setSaving(true);
    try {
      const saved = await saveMemoryConfig(access, params.id, scope, draft);
      setView(saved);
      setDraft(saved.config);
      setNotice("Configuración de memoria guardada.");
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar");
    } finally {
      setSaving(false);
    }
  };

  const rotate = async () => {
    const access = token();
    if (!access) return;
    if (view?.identity.configured && !window.confirm("Al rotar, los user_hash calculados con el secreto anterior dejan de ser válidos. ¿Continuar?")) {
      return;
    }
    try {
      const rotated = await rotateIdentitySecret(access, params.id, scope);
      setView(rotated);
      setSecretOnce(rotated.identity.secret_once ?? null);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo rotar el secreto");
    }
  };

  const startEdit = (item: MemoryItem) => {
    setEditing(item.id);
    setEditDraft({ content: item.content, importance: item.importance, due_date: String(item.value?.date ?? "") });
  };

  const saveEdit = async (item: MemoryItem) => {
    const access = token();
    if (!access || !selected) return;
    try {
      const changes: Parameters<typeof editMemoryItem>[4] = { content: editDraft.content, importance: editDraft.importance };
      if (item.type === "evento" || item.type === "pendiente") {
        changes.due_date = editDraft.due_date || null;
      }
      await editMemoryItem(access, params.id, scope, item.id, changes);
      setEditing(null);
      await loadDetail(selected.kind, selected.id);
      setNotice("Memoria actualizada.");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo editar");
    }
  };

  const forgetOne = async (item: MemoryItem) => {
    const access = token();
    if (!access || !selected || !window.confirm(`¿Olvidar "${item.content}"? El contenido se borra.`)) return;
    try {
      await forgetMemoryItem(access, params.id, scope, item.id);
      await loadDetail(selected.kind, selected.id);
      await loadSubjects(query);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo olvidar");
    }
  };

  const exportJson = async () => {
    const access = token();
    if (!access || !selected) return;
    const payload = await exportMemorySubject(access, params.id, scope, selected.kind, selected.id);
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `memoria-${selected.kind}-${selected.id}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const forgetAll = async () => {
    const access = token();
    if (!access || !selected) return;
    try {
      const result = await forgetMemorySubject(access, params.id, scope, selected.kind, selected.id, deleteTranscripts);
      setNotice(`Persona olvidada: ${result.deleted_memories} memorias, ${result.deleted_summaries} resúmenes${deleteTranscripts ? `, ${result.deleted_transcripts} conversaciones` : ""}.`);
      setForgetAllOpen(false);
      setSelected(null);
      setDetail(null);
      await loadSubjects(query);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo olvidar a la persona");
    }
  };

  const tz = detail?.timezone ?? draft?.timezone;
  const conversationHref = (sessionId: string) =>
    `/agents/${params.id}/conversaciones?${new URLSearchParams({ ...(companyId ? { company_id: companyId } : {}), ...(orgId ? { org_id: orgId } : {}), session: sessionId }).toString()}`;
  const activeMode = MODES.find((mode) => mode.key === (view?.config.mode ?? "off"));

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface ht-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="memoria" />

            <section className="ds-panel ht-hero" aria-label="Resumen de memoria">
              <div className="ht-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Memoria
                </p>
                <h2>Cada persona, su propia memoria</h2>
                <p>
                  El agente aprende de quien le habla: gustos, datos de su vida, fechas importantes. Se guarda por persona dentro de <strong>este tenant</strong>,
                  aparte de la documentación (que sigue siendo la fuente sobre el negocio). Las personas pueden pedir “¿qué sabes de mí?” u “olvida …”.
                </p>
              </div>
              <dl className="ht-stats">
                <div>
                  <dt>Modo</dt>
                  <dd className="ds-mono" data-testid="memory-mode">{activeMode?.label ?? "—"}</dd>
                </div>
                <div>
                  <dt>Personas</dt>
                  <dd className="ds-mono">{subjects.length}</dd>
                </div>
                <div>
                  <dt>Memorias</dt>
                  <dd className="ds-mono">{subjects.reduce((sum, row) => sum + row.memories, 0)}</dd>
                </div>
              </dl>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>Error</strong>
                  <p>{error}</p>
                </div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert ht-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <p>{notice}</p>
                </div>
              </div>
            ) : null}

            {draft && view ? (
              <MemorySettings
                agentId={params.id}
                view={view}
                draft={draft}
                patch={patch}
                dirty={dirty}
                saving={saving}
                onSave={() => void save()}
                onDiscard={() => setDraft(view.config)}
                onRotate={() => void rotate()}
                secretOnce={secretOnce}
              />
            ) : null}

            <div className="mm-grid">
              <section className="ds-panel ht-panel mm-col-4 mm-subjects" aria-label="Personas" data-testid="memory-subjects">
                <div className="ht-panel-head">
                  <span className="ds-label">Personas ({subjects.length})</span>
                </div>
                <input
                  className="ht-input"
                  placeholder="Buscar por id, nombre o correo"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    void loadSubjects(e.target.value);
                  }}
                />
                {subjects.length === 0 ? <p className="mm-empty">Aún no hay personas con memoria para este agente.</p> : null}
                <ul className="mm-subject-list">
                  {subjects.map((row) => {
                    const active = selected?.kind === row.subject_kind && selected?.id === row.subject_id;
                    return (
                      <li key={`${row.subject_kind}:${row.subject_id}`}>
                        <button type="button" className={`mm-subject${active ? " is-active" : ""}`} onClick={() => setSelected({ kind: row.subject_kind, id: row.subject_id })}>
                          <span className="mm-subject-name">
                            {subjectName(row)}
                            {row.verified ? <i className="pi pi-verified mm-verified" title="Identidad verificada" aria-label="Identidad verificada" /> : null}
                          </span>
                          <span className="mm-subject-meta">
                            <span className="mm-kind">{row.kind_label}</span>
                            <span>{row.memories} memorias</span>
                            <span>{relative(row.last_seen)}</span>
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </section>

              <section className="ds-panel ht-panel mm-col-8 mm-detail" aria-label="Detalle de la persona" data-testid="memory-detail">
                {!detail ? (
                  <p className="mm-empty">Elige una persona para ver lo que el agente recuerda de ella.</p>
                ) : (
                  <>
                    <header className="mm-detail-head">
                      <div>
                        <h3>
                          {subjectName(detail.subject)}
                          {detail.subject.verified ? <span className="mm-badge is-ok">Verificada</span> : <span className="mm-badge">No verificada</span>}
                        </h3>
                        <p className="ds-mono-muted">
                          {detail.subject.kind_label} · {detail.subject.subject_id} · vista por última vez {formatDate(detail.subject.last_seen, tz)}
                        </p>
                      </div>
                      <div className="mm-detail-actions">
                        <button type="button" className="ds-btn ds-btn--secondary ds-btn--sm" onClick={() => void exportJson()}>
                          <i className="pi pi-download" aria-hidden="true" /> Exportar JSON
                        </button>
                        <button type="button" className="ds-btn ds-btn--danger ds-btn--sm" onClick={() => setForgetAllOpen(true)}>
                          <i className="pi pi-trash" aria-hidden="true" /> Olvidar todo
                        </button>
                      </div>
                    </header>

                    {forgetAllOpen ? (
                      <div className="mm-danger" role="alertdialog" aria-label="Olvidar a la persona">
                        <strong>Derecho al olvido</strong>
                        <p>Se borran todas sus memorias, el historial y los resúmenes de sus conversaciones. No se puede deshacer.</p>
                        <label className="mm-check">
                          <input type="checkbox" checked={deleteTranscripts} onChange={(e) => setDeleteTranscripts(e.target.checked)} />
                          <span>Borrar también las transcripciones de sus conversaciones</span>
                        </label>
                        <div className="mm-danger-actions">
                          <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => setForgetAllOpen(false)}>
                            Cancelar
                          </button>
                          <button type="button" className="ds-btn ds-btn--danger ds-btn--sm" onClick={() => void forgetAll()}>
                            Olvidar definitivamente
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {detail.upcoming.length ? (
                      <div className="mm-upcoming" data-testid="memory-upcoming">
                        <span className="ds-label">Próximos eventos y pendientes</span>
                        <ul>
                          {detail.upcoming.map((item) => (
                            <li key={item.id}>
                              <i className="pi pi-calendar" aria-hidden="true" />
                              <strong className="ds-mono">{item.due_label}</strong>
                              <span>{item.content}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}

                    {detail.groups.length === 0 ? <p className="mm-empty">No hay memorias activas.</p> : (
                      <div className="km-seg mm-view" role="group" aria-label="Cómo ver los recuerdos">
                        <button type="button" aria-pressed={memoryView === "list"} onClick={() => setMemoryView("list")}>
                          <i className="pi pi-list" aria-hidden="true" /> Lista
                        </button>
                        <button type="button" aria-pressed={memoryView === "graph"} onClick={() => setMemoryView("graph")}>
                          <i className="pi pi-share-alt" aria-hidden="true" /> Grafo por tópico
                        </button>
                      </div>
                    )}
                    {memoryView === "graph" && detail.groups.length ? (
                      <KnowledgeMap
                        data={memoryToMap(detail.items)}
                        loading={false}
                        error=""
                        onRetry={() => undefined}
                        highlightSource={focusTopic}
                        onFocusSource={setFocusTopic}
                        title="Mapa de memoria"
                        subtitle="Lo que el agente recuerda de esta persona, agrupado por tópico. Los enlaces unen recuerdos del mismo tema o que nombran a la misma persona."
                        itemLabel="Recuerdos"
                      />
                    ) : null}
                    {memoryView === "list" && detail.groups.map((group) => (
                      <section key={group.type} className="mm-type" aria-label={group.label}>
                        <h4>
                          {group.label} <span className="mm-count">{group.count}</span>
                        </h4>
                        {group.topics.map((topic) => (
                          <div key={topic.topic} className="mm-topic">
                            <span className="mm-topic-name ds-mono">{topic.topic}</span>
                            {topic.items.map((brief) => {
                              const item = detail.items.find((full) => full.id === brief.id) ?? brief;
                              return (
                                <article key={item.id} className="mm-item" data-testid="memory-item">
                                  {editing === item.id ? (
                                    <div className="mm-edit">
                                      <textarea className="ht-input mm-textarea" value={editDraft.content} onChange={(e) => setEditDraft({ ...editDraft, content: e.target.value })} />
                                      <div className="mm-edit-row">
                                        <label className="mm-field">
                                          <span>Importancia</span>
                                          <select className="ht-input" value={editDraft.importance} onChange={(e) => setEditDraft({ ...editDraft, importance: Number(e.target.value) })}>
                                            {[1, 2, 3, 4, 5].map((n) => (
                                              <option key={n} value={n}>
                                                {n}
                                              </option>
                                            ))}
                                          </select>
                                        </label>
                                        {item.type === "evento" || item.type === "pendiente" ? (
                                          <label className="mm-field">
                                            <span>Fecha</span>
                                            <input className="ht-input" type="date" value={editDraft.due_date} onChange={(e) => setEditDraft({ ...editDraft, due_date: e.target.value })} />
                                          </label>
                                        ) : null}
                                        <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" onClick={() => void saveEdit(item)}>
                                          Guardar
                                        </button>
                                        <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => setEditing(null)}>
                                          Cancelar
                                        </button>
                                      </div>
                                    </div>
                                  ) : (
                                    <>
                                      <p className="mm-content">{item.content}</p>
                                      <div className="mm-meta">
                                        <span title="Importancia">{dots(item.importance)}</span>
                                        <span>confianza {Math.round(item.confidence * 100)}%</span>
                                        <span>refuerzos {item.reinforcement_count}</span>
                                        {item.due_label ? <span className="ds-mono">{item.due_label}</span> : null}
                                        <span className="mm-kind">{item.scope === "session" ? "sesión" : "eterna"}</span>
                                      </div>
                                      {item.source_quote ? <blockquote className="mm-quote">“{item.source_quote}”</blockquote> : null}
                                      <div className="mm-item-actions">
                                        {item.source_conversation_id ? (
                                          <Link href={conversationHref(item.source_conversation_id)} className="mm-link">
                                            <i className="pi pi-comments" aria-hidden="true" /> Ver conversación
                                          </Link>
                                        ) : null}
                                        <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => startEdit(item)}>
                                          <i className="pi pi-pencil" aria-hidden="true" /> Editar
                                        </button>
                                        <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => void forgetOne(item)}>
                                          <i className="pi pi-eye-slash" aria-hidden="true" /> Olvidar
                                        </button>
                                      </div>
                                    </>
                                  )}
                                </article>
                              );
                            })}
                          </div>
                        ))}
                      </section>
                    ))}

                    <section className="mm-history" aria-label="Historial">
                      <h4>Historial</h4>
                      <ol>
                        {detail.history.slice(0, 30).map((row) => (
                          <li key={row.id}>
                            <span className={`mm-action mm-action--${row.action.toLowerCase()}`}>{ACTION_LABELS[row.action] ?? row.action}</span>
                            <span className="mm-history-text">{String((row.after?.content as string | undefined) ?? (row.before?.content as string | undefined) ?? row.after?.status ?? "")}</span>
                            <span className="ds-mono-muted">
                              {row.actor.startsWith("console") ? "consola" : row.actor === "user" ? "la persona" : "sistema"} · {formatDate(row.created_at, tz)}
                            </span>
                          </li>
                        ))}
                      </ol>
                    </section>
                  </>
                )}
              </section>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
