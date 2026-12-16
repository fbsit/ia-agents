"use client";

import "./biblioteca.css";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  contributeToLibrary,
  createLibraryToken,
  getLibrary,
  getLibraryEntry,
  type LibraryEdits,
  type LibraryEntry,
  libraryEntryAction,
  type LibraryOverview,
  revokeLibraryToken,
  saveLibrarySettings,
} from "@/lib/library-api";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

/* Biblioteca: los developers aportan por MCP desde su Claude Code; el agente clasifica, une con lo que ya existe y
   publica (entra al RAG como un documento más) o deja por revisar. Aquí se conecta, se revisa y se consulta. */

const ACTION_LABEL: Record<string, string> = {
  publicada: "publicada",
  por_revisar: "por revisar",
  actualizada: "actualizó una entrada",
  duplicado: "duplicado",
  aprobada: "aprobada",
  aprobada_fusion: "aprobada y fusionada",
  editada: "editada",
  descartada: "descartada",
};

function when(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("es-CL", { dateStyle: "short", timeStyle: "short" });
}

export default function AgentLibraryPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const [orgId, setOrgId] = useState<string | null>(searchParams.get("org_id"));
  const scope = useMemo(() => ({ companyId, orgId: orgId ?? undefined }), [companyId, orgId]);

  const [data, setData] = useState<LibraryOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [threshold, setThreshold] = useState(0.7);
  const [developer, setDeveloper] = useState("");
  const [newToken, setNewToken] = useState<{ label: string; token: string } | null>(null);
  const [text, setText] = useState("");
  const [project, setProject] = useState("");
  const [edits, setEdits] = useState<Record<string, LibraryEdits>>({});
  const [kindFilter, setKindFilter] = useState("");
  const [search, setSearch] = useState("");
  const [opened, setOpened] = useState<(LibraryEntry & { kind_label: string }) | null>(null);

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    try {
      const overview = await getLibrary(session.accessToken, params.id, { companyId });
      setData(overview);
      setThreshold(overview.settings.review_threshold);
      if (!orgId) {
        const orgs = await listOrganizations(session.accessToken);
        setOrgId(orgs.find((item) => item.company_id === companyId)?.org_id ?? null);
      }
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar la biblioteca");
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

  const toggle = (enabled: boolean) =>
    run("settings", async (token) => {
      await saveLibrarySettings(token, params.id, scope, { enabled, review_threshold: threshold });
      return enabled ? "Biblioteca activa: los developers ya pueden aportar." : "Biblioteca desactivada.";
    });

  const toggleAgentTools = (agentTools: boolean) =>
    run("settings", async (token) => {
      await saveLibrarySettings(token, params.id, scope, {
        enabled: data?.settings.enabled ?? false,
        review_threshold: data?.settings.review_threshold ?? threshold,
        agent_tools: agentTools,
      });
      return agentTools
        ? "El agente ya puede buscar en la biblioteca y proponer guardar lo que aprenda (con tu confirmación)."
        : "El agente ya no usa la biblioteca como herramienta; sigue entrando a su conocimiento.";
    });

  const toggleMcpLibraryOnly = (libraryOnly: boolean) =>
    run("settings", async (token) => {
      await saveLibrarySettings(token, params.id, scope, {
        enabled: data?.settings.enabled ?? false,
        review_threshold: data?.settings.review_threshold ?? threshold,
        mcp_library_only: libraryOnly,
      });
      return libraryOnly
        ? "Las preguntas por MCP ya solo usan la biblioteca; tus demás documentos quedan fuera."
        : "Las preguntas por MCP usan todo el conocimiento del agente.";
    });

  const saveThreshold = () =>
    run("settings", async (token) => {
      await saveLibrarySettings(token, params.id, scope, { enabled: data?.settings.enabled ?? false, review_threshold: threshold });
      return "Umbral guardado.";
    });

  const addDeveloper = () =>
    run("token", async (token) => {
      const created = await createLibraryToken(token, params.id, scope, developer.trim());
      setNewToken({ label: created.label, token: created.token });
      setDeveloper("");
    });

  const submit = () =>
    run("submit", async (token) => {
      const result = await contributeToLibrary(token, params.id, scope, {
        text,
        project: project.trim() || undefined,
        author: readSession()?.email || undefined,
      });
      setText("");
      return `“${result.entry.title}” (${result.entry.kind_label}): ${result.message}`;
    });

  const act = (entryId: string, action: "approve" | "discard", separate = false) =>
    run(`${action}:${entryId}`, async (token) => {
      await libraryEntryAction(token, params.id, scope, entryId, action, action === "approve" ? { ...edits[entryId], ...(separate ? { separate } : {}) } : {});
      if (opened?.entry_id === entryId) setOpened(null);
      return action === "approve" ? "Entrada publicada; el agente la incorpora al reindexar." : "Entrada descartada.";
    });

  const open = async (entryId: string) => {
    const session = readSession();
    if (!session) return;
    if (opened?.entry_id === entryId) {
      setOpened(null);
      return;
    }
    try {
      setOpened(await getLibraryEntry(session.accessToken, params.id, scope, entryId));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo abrir la entrada");
    }
  };

  const setEdit = (entryId: string, patch: LibraryEdits) => setEdits((current) => ({ ...current, [entryId]: { ...current[entryId], ...patch } }));

  const entries = useMemo(() => {
    const term = search.trim().toLowerCase();
    return (data?.entries ?? []).filter(
      (item) =>
        (!kindFilter || item.kind === kindFilter) &&
        (!term || `${item.title} ${item.summary} ${item.system} ${item.tags.join(" ")}`.toLowerCase().includes(term))
    );
  }, [data, kindFilter, search]);

  const command = (token: string) => `claude mcp add --transport http biblioteca ${data?.mcp_url ?? ""} --header "Authorization: Bearer ${token}"`;
  const activeTokens = (data?.tokens ?? []).filter((item) => !item.revoked);

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface bib-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="biblioteca" />

            <section className="ds-panel bib-hero" aria-label="Resumen de la biblioteca">
              <div className="bib-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Biblioteca
                </p>
                <h2>Biblioteca de conocimiento</h2>
                <p>
                  Cada developer aporta resúmenes, procesos, límites o decisiones <strong>desde su Claude Code</strong>. El agente los clasifica, los une con lo
                  que ya existe y los publica como documentos de su conocimiento. Lo dudoso queda aquí para revisar.
                </p>
              </div>
              <dl className="bib-stats">
                <div>
                  <dt>Estado</dt>
                  <dd className={data?.settings.enabled ? "is-on" : "is-off"}>{data ? (data.settings.enabled ? "Activa" : "Inactiva") : "—"}</dd>
                </div>
                <div>
                  <dt>Publicadas</dt>
                  <dd>{data?.counts.publicada ?? "—"}</dd>
                </div>
                <div>
                  <dt>Por revisar</dt>
                  <dd className={data?.counts.por_revisar ? "is-warn" : ""}>{data?.counts.por_revisar ?? "—"}</dd>
                </div>
                <div>
                  <dt>Developers</dt>
                  <dd>{data ? activeTokens.length : "—"}</dd>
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
              {/* ---------------------------------------------------------- ajustes + conexion */}
              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="bib-settings-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-settings-title">Funcionamiento</h3>
                      <p className="bib-sub">Lo que la bibliotecaria clasifique con menos seguridad que el umbral queda por revisar.</p>
                    </div>
                    <label className="bib-switch">
                      <input
                        type="checkbox"
                        role="switch"
                        checked={data?.settings.enabled ?? false}
                        disabled={!data || busy === "settings"}
                        onChange={(e) => void toggle(e.target.checked)}
                        data-testid="library-enabled"
                      />
                      <span>{data?.settings.enabled ? "Recibiendo aportes" : "Sin recibir aportes"}</span>
                    </label>
                  </header>
                  <div className="bib-row">
                    <label className="bib-slider">
                      <span className="ds-label">Publicar solo con seguridad ≥</span>
                      <input type="range" min={0.5} max={0.95} step={0.05} value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} />
                      <output className="ds-mono">{Math.round(threshold * 100)}%</output>
                    </label>
                    <button
                      type="button"
                      className="ds-btn bib-btn"
                      onClick={() => void saveThreshold()}
                      disabled={!data || busy === "settings" || threshold === data.settings.review_threshold}
                    >
                      <i className="pi pi-save" aria-hidden="true" /> Guardar
                    </button>
                  </div>
                  <div className="bib-row">
                    <label className="bib-switch">
                      <input
                        type="checkbox"
                        role="switch"
                        checked={data?.settings.agent_tools ?? false}
                        disabled={!data || !data.settings.enabled || busy === "settings"}
                        onChange={(e) => void toggleAgentTools(e.target.checked)}
                        data-testid="library-agent-tools"
                      />
                      <span>El agente consulta la biblioteca y propone guardar lo que aprende</span>
                    </label>
                  </div>
                  <p className="bib-sub">
                    Busca y lee entradas en cualquier canal. Guardar solo en voz y uso interno, y siempre con tu confirmación.
                  </p>
                  <div className="bib-row">
                    <label className="bib-switch">
                      <input
                        type="checkbox"
                        role="switch"
                        checked={data?.settings.mcp_library_only ?? false}
                        disabled={!data || !data.settings.enabled || busy === "settings"}
                        onChange={(e) => void toggleMcpLibraryOnly(e.target.checked)}
                        data-testid="library-mcp-only"
                      />
                      <span>Las preguntas de developers (MCP) solo usan la biblioteca</span>
                    </label>
                  </div>
                  <p className="bib-sub">
                    Actívalo si el agente también tiene documentos personales que no deben salir por MCP. Apagado, responde con todo su
                    conocimiento.
                  </p>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="bib-connect-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-connect-title">Conectar developers</h3>
                      <p className="bib-sub">Un acceso por persona: su nombre queda como autor de lo que aporte. El acceso se muestra una sola vez.</p>
                    </div>
                  </header>
                  <form
                    className="bib-row"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (developer.trim().length >= 2) void addDeveloper();
                    }}
                  >
                    <input className="bib-input" placeholder="Nombre del developer" value={developer} maxLength={80} onChange={(e) => setDeveloper(e.target.value)} />
                    <button type="submit" className="ds-btn ds-btn--primary bib-btn" disabled={developer.trim().length < 2 || busy === "token"}>
                      <i className={busy === "token" ? "pi pi-spin pi-spinner" : "pi pi-key"} aria-hidden="true" /> Crear acceso
                    </button>
                  </form>
                  {newToken ? (
                    <div className="bib-secret" role="status">
                      <p>
                        Acceso de <strong>{newToken.label}</strong>. Que lo ejecute en su terminal (no se vuelve a mostrar):
                      </p>
                      <pre className="ds-mono">{command(newToken.token)}</pre>
                      <div className="bib-actions">
                        <button type="button" className="ds-btn bib-btn" onClick={() => void navigator.clipboard.writeText(command(newToken.token))}>
                          <i className="pi pi-copy" aria-hidden="true" /> Copiar comando
                        </button>
                        <button type="button" className="ds-btn bib-btn" onClick={() => setNewToken(null)}>
                          Listo
                        </button>
                      </div>
                    </div>
                  ) : null}
                  <ul className="bib-list">
                    {(data?.tokens ?? []).map((item) => (
                      <li key={item.token_id} className={item.revoked ? "is-muted" : ""}>
                        <div>
                          <strong>{item.label}</strong> <span className="ds-mono-muted">{item.hint}</span>
                          <p className="bib-meta">
                            {item.revoked ? "Revocado" : `Último uso: ${when(item.last_used_at)}`} · creado {when(item.created_at)}
                          </p>
                        </div>
                        {!item.revoked ? (
                          <button
                            type="button"
                            className="ds-btn bib-btn bib-btn--danger"
                            disabled={busy === `revoke:${item.token_id}`}
                            onClick={() =>
                              void run(`revoke:${item.token_id}`, async (token) => {
                                await revokeLibraryToken(token, params.id, scope, item.token_id);
                                return `Acceso de ${item.label} revocado.`;
                              })
                            }
                          >
                            Revocar
                          </button>
                        ) : null}
                      </li>
                    ))}
                    {data && data.tokens.length === 0 ? <li className="bib-empty">Todavía no hay developers conectados.</li> : null}
                  </ul>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="bib-manual-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-manual-title">Aportar a mano</h3>
                      <p className="bib-sub">Pasa por la misma bibliotecaria que los aportes por MCP. Un tema por aporte.</p>
                    </div>
                  </header>
                  <textarea
                    className="bib-input"
                    rows={6}
                    maxLength={30000}
                    placeholder="Ej.: El proceso de imputación de rezagos valida primero el RUT… El límite es de 500 registros por lote."
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                  />
                  <div className="bib-row">
                    <input className="bib-input" placeholder="Proyecto o sistema (opcional)" value={project} maxLength={80} onChange={(e) => setProject(e.target.value)} />
                    <button type="button" className="ds-btn ds-btn--primary bib-btn" disabled={text.trim().length < 40 || busy === "submit"} onClick={() => void submit()}>
                      <i className={busy === "submit" ? "pi pi-spin pi-spinner" : "pi pi-send"} aria-hidden="true" /> {busy === "submit" ? "Clasificando…" : "Aportar"}
                    </button>
                  </div>
                </section>
              </div>

              {/* ---------------------------------------------------------- revision + catalogo */}
              <div className="bib-col">
                <section className="ds-panel bib-card" aria-labelledby="bib-review-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-review-title">Por revisar</h3>
                      <p className="bib-sub">Corrige el tipo o el título si hace falta y publica, o descarta.</p>
                    </div>
                  </header>
                  {(data?.review ?? []).length === 0 ? <p className="bib-empty">Nada pendiente.</p> : null}
                  {(data?.review ?? []).map((item) => {
                    const draft = { ...item, ...edits[item.entry_id] };
                    return (
                      <article key={item.entry_id} className="bib-review">
                        <div className="bib-review-fields">
                          <input className="bib-input bib-title-input" value={draft.title} maxLength={90} onChange={(e) => setEdit(item.entry_id, { title: e.target.value })} aria-label="Título" />
                          <select className="bib-input" value={draft.kind} onChange={(e) => setEdit(item.entry_id, { kind: e.target.value })} aria-label="Tipo">
                            {(data?.kinds ?? []).map((kind) => (
                              <option key={kind.key} value={kind.key}>
                                {kind.label}
                              </option>
                            ))}
                          </select>
                          <input
                            className="bib-input"
                            value={draft.system ?? ""}
                            placeholder="Sistema"
                            maxLength={80}
                            onChange={(e) => setEdit(item.entry_id, { system: e.target.value })}
                            aria-label="Sistema"
                          />
                        </div>
                        <p className="bib-summary">{item.summary}</p>
                        <ul className="bib-reasons">
                          {item.review_reasons.map((reason) => (
                            <li key={reason}>{reason}</li>
                          ))}
                          {item.merge_into && !item.review_reasons.some((reason) => reason.includes(item.merge_into_title ?? "\u0000")) ? (
                            <li>Propone actualizar «{item.merge_into_title ?? "otra entrada"}».</li>
                          ) : null}
                        </ul>
                        <details>
                          <summary>Ver texto completo · {item.authors.join(", ")} · seguridad {Math.round(item.confidence * 100)}%</summary>
                          <pre className="bib-body">{item.body}</pre>
                        </details>
                        <div className="bib-actions">
                          {item.merge_into ? (
                            <button
                              type="button"
                              className="ds-btn bib-btn"
                              disabled={busy !== null}
                              onClick={() => void act(item.entry_id, "approve", true)}
                              title="Publicar como una entrada nueva, sin tocar la existente"
                            >
                              <i className="pi pi-plus" aria-hidden="true" /> Publicar aparte
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="ds-btn ds-btn--primary bib-btn"
                            disabled={busy !== null}
                            onClick={() => void act(item.entry_id, "approve")}
                            data-testid="library-approve"
                          >
                            <i className="pi pi-check" aria-hidden="true" /> {item.merge_into ? "Actualizar esa entrada" : "Publicar"}
                          </button>
                          <button type="button" className="ds-btn bib-btn bib-btn--danger" disabled={busy !== null} onClick={() => void act(item.entry_id, "discard")}>
                            Descartar
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </section>

                <section className="ds-panel bib-card" aria-labelledby="bib-catalog-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-catalog-title">Catálogo</h3>
                      <p className="bib-sub">Lo publicado ya es parte del conocimiento del agente (aparece también en Conocimiento).</p>
                    </div>
                  </header>
                  <div className="bib-row">
                    <input className="bib-input" placeholder="Buscar…" value={search} onChange={(e) => setSearch(e.target.value)} />
                    <select className="bib-input bib-filter" value={kindFilter} onChange={(e) => setKindFilter(e.target.value)} aria-label="Filtrar por tipo">
                      <option value="">Todos los tipos</option>
                      {(data?.kinds ?? []).map((kind) => (
                        <option key={kind.key} value={kind.key}>
                          {kind.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <ul className="bib-list">
                    {entries.map((item) => (
                      <li key={item.entry_id} className="bib-entry">
                        <button type="button" className="bib-entry-head" onClick={() => void open(item.entry_id)} aria-expanded={opened?.entry_id === item.entry_id}>
                          <span className="bib-pill">{item.kind_label}</span>
                          <strong>{item.title}</strong>
                          <span className="bib-meta">
                            {item.system || "General"} · v{item.version} · {item.authors.join(", ")}
                          </span>
                        </button>
                        <p className="bib-summary">{item.summary}</p>
                        {opened?.entry_id === item.entry_id ? (
                          <div className="bib-detail">
                            <pre className="bib-body">{opened.body}</pre>
                            <div className="bib-actions">
                              <span className="ds-mono-muted">Actualizada {when(opened.updated_at)}</span>
                              <button
                                type="button"
                                className="ds-btn bib-btn bib-btn--danger"
                                disabled={busy !== null}
                                onClick={() => void act(item.entry_id, "discard")}
                              >
                                Quitar de la biblioteca
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </li>
                    ))}
                    {data && entries.length === 0 ? <li className="bib-empty">Sin entradas{search || kindFilter ? " con ese filtro" : " publicadas todavía"}.</li> : null}
                  </ul>
                </section>

                <section className="ds-panel bib-card" aria-labelledby="bib-log-title">
                  <header className="bib-card-head">
                    <div>
                      <h3 id="bib-log-title">Últimos aportes</h3>
                    </div>
                  </header>
                  <ul className="bib-list">
                    {(data?.contributions ?? []).map((item) => (
                      <li key={item.contribution_id}>
                        <div>
                          <strong>{item.author}</strong> <span className="bib-pill">{ACTION_LABEL[item.action] ?? item.action}</span>
                          <p className="bib-meta">
                            {when(item.created_at)} · {item.source}
                            {item.project ? ` · ${item.project}` : ""}
                          </p>
                          {item.excerpt ? <p className="bib-summary">{item.excerpt}</p> : null}
                        </div>
                      </li>
                    ))}
                    {data && data.contributions.length === 0 ? <li className="bib-empty">Sin aportes todavía.</li> : null}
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
