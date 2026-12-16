"use client";

import "./tenants.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { CreateTenantDialog, type CreatedTenant } from "@/components/create-tenant-dialog";
import { agentModuleHref } from "@/components/agent-module-tabs";
import { listOrganizations } from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import {
  CONVERSATION_LIMIT,
  DAY,
  RANGES,
  clockLabel,
  computeAgentStats,
  initials,
  loadOrgData,
  nf,
  rangeMeta as getRangeMeta,
  shortId,
  summarizeOrg,
  tenantHealth,
  type OrgData,
  type RangeKey,
} from "@/lib/tenant-data";

/* =====================================================================
   Tenants: organizaciones del usuario (GET /orgs) con estadisticas
   reales por tenant (agentes, indice, conversaciones, catalogo).
   ===================================================================== */

const TONES = ["cyan", "violet", "emerald"] as const;

function KpiSkeleton() {
  return (
    <div className="tn-kpi-skel" aria-hidden="true">
      <span className="ds-skel ds-skel--title" />
      <span className="ds-skel ds-skel--line" />
      <span className="ds-skel ds-skel--line ds-skel--short" />
    </div>
  );
}

export default function TenantsPage() {
  const router = useRouter();
  const [orgs, setOrgs] = useState<OrgData[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [now, setNow] = useState(0);
  const [range, setRange] = useState<RangeKey>("7d");
  const [query, setQuery] = useState("");
  const [createOpen, setCreateOpen] = useState(false);

  const meta = getRangeMeta(range);

  const load = useCallback(
    async (silent: boolean) => {
      const session = readSession();
      if (!session) {
        router.replace("/");
        return;
      }
      if (!silent) {
        setLoading(true);
      }
      try {
        const organizations = await listOrganizations(session.accessToken);
        const token = session.accessToken;
        const data = await Promise.all(organizations.map((org) => loadOrgData(token, org)));
        setOrgs(data);
        setError("");
        setNow(Date.now());
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudieron cargar los tenants";
        if (isAuthSessionError(message)) {
          clearSession();
          router.replace("/");
          return;
        }
        // Error de red o del backend: se informa sin cerrar la sesion.
        setError(message);
      } finally {
        setLoading(false);
      }
    },
    [router]
  );

  useEffect(() => {
    const timer = window.setTimeout(() => void load(false), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const rangeStart = now - meta.days * DAY;

  const rows = useMemo(() => {
    return (orgs ?? []).map((o) => {
      const stats = o.agents.map((a) => computeAgentStats(a, rangeStart, now));
      const conversations = stats.reduce((acc, s) => acc + s.conversations, 0);
      const messages = stats.reduce((acc, s) => acc + s.messages, 0);
      const escalated = stats.reduce((acc, s) => acc + s.escalated, 0);
      const truncated = stats.some((s) => s.truncated);
      const summary = summarizeOrg(o);
      return { o, conversations, messages, escalated, truncated, summary, health: tenantHealth(o, summary, escalated) };
    });
  }, [orgs, rangeStart, now]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) {
      return rows;
    }
    return rows.filter((row) =>
      [row.o.org.name, row.o.org.org_id, row.o.org.company_id, row.o.org.role, ...row.o.agents.map((a) => a.agent.name)].some((v) =>
        v.toLowerCase().includes(q)
      )
    );
  }, [rows, query]);

  const totals = useMemo(() => {
    return {
      agents: rows.reduce((acc, r) => acc + r.o.agents.length, 0),
      indexedAgents: rows.reduce((acc, r) => acc + r.summary.indexedAgents, 0),
      conversations: rows.reduce((acc, r) => acc + r.conversations, 0),
      messages: rows.reduce((acc, r) => acc + r.messages, 0),
      escalated: rows.reduce((acc, r) => acc + r.escalated, 0),
      docsIndexed: rows.reduce((acc, r) => acc + r.summary.docsIndexed, 0),
      docsTotal: rows.reduce((acc, r) => acc + r.summary.docsTotal, 0),
      docsFailed: rows.reduce((acc, r) => acc + r.summary.docsFailed, 0),
      companies: new Set(rows.map((r) => r.o.org.company_id)).size,
      operational: rows.filter((r) => r.health.tone === "ok").length,
      truncated: rows.some((r) => r.truncated),
      roles: rows.reduce<Record<string, number>>((acc, r) => {
        acc[r.o.org.role] = (acc[r.o.org.role] ?? 0) + 1;
        return acc;
      }, {}),
    };
  }, [rows]);

  const handleCreated = (org: CreatedTenant) => {
    setCreateOpen(false);
    router.push(`/tenants/${org.org_id}`);
  };

  const showSkeleton = loading && !orgs;
  const count = orgs?.length ?? 0;
  const dash = "--";

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface tn-page" aria-busy={loading}>
          <div className="tn-grid">
            {/* ---------- Encabezado ---------- */}
            <header className="tn-header tn-col-12" aria-label="Tenants">
              <div className="tn-header-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Consola multi-tenant ·{" "}
                  {showSkeleton ? "sincronizando" : `${count} ${count === 1 ? "organización" : "organizaciones"}`}
                </p>
                <h1>Tenants</h1>
                <p>
                  Organizaciones a las que tienes acceso, con sus agentes, conocimiento indexado, actividad de
                  conversaciones y catálogo publicado. Abre un tenant para ver su detalle y auditoría.
                </p>
              </div>
              <div className="tn-header-controls">
                <div className="tn-seg" role="group" aria-label="Rango de actividad">
                  {RANGES.map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      className={item.key === range ? "is-active" : undefined}
                      aria-pressed={item.key === range}
                      onClick={() => setRange(item.key)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  className="ds-btn ds-btn--primary tn-btn"
                  aria-haspopup="dialog"
                  onClick={() => setCreateOpen(true)}
                >
                  <i className="pi pi-plus-circle" aria-hidden="true" />
                  Nuevo tenant
                </button>
              </div>
            </header>

            {error ? (
              <div className="ds-alert ds-alert--danger tn-col-12" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudieron cargar los tenants</strong>
                  <span>{error}</span>
                </div>
                <button type="button" className="ds-btn ds-btn--outline ds-btn--sm tn-alert-action" onClick={() => void load(false)}>
                  <i className="pi pi-refresh" aria-hidden="true" /> Reintentar
                </button>
              </div>
            ) : null}

            {/* ---------- KPIs (3/3/3/3) ---------- */}
            <article className="ds-metric-card tn-kpi tn-kpi--violet tn-col-3" aria-label="Organizaciones">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-building" aria-hidden="true" /> Organizaciones
                </p>
                {!showSkeleton ? <span className="tn-flag tn-flag--violet">{totals.companies} company_id</span> : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong>{count}</strong>
                    <span>{count === 1 ? "tenant" : "tenants"}</span>
                  </div>
                  <div className="tn-kpi-split">
                    {Object.entries(totals.roles).map(([role, n], i) => (
                      <span key={role}>
                        {i > 0 ? "· " : ""}Rol {role}: <b>{n}</b>
                      </span>
                    ))}
                  </div>
                  <div className="tn-kpi-foot tn-kpi-foot--row">
                    <span>
                      <i className="pi pi-check-circle" aria-hidden="true" /> Operativas
                    </span>
                    <b>
                      {totals.operational} / {count}
                    </b>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card tn-kpi tn-col-3" aria-label="Agentes">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-microchip-ai" aria-hidden="true" /> Agentes
                </p>
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong>{totals.agents}</strong>
                    <span>{totals.agents === 1 ? "agente" : "agentes"}</span>
                  </div>
                  <div className="tn-kpi-split">
                    <span>
                      Indexados: <b>{totals.indexedAgents}</b>
                    </span>
                  </div>
                  <div className="tn-kpi-foot tn-kpi-foot--row">
                    <span>
                      <i className="pi pi-sitemap" aria-hidden="true" /> Promedio por tenant
                    </span>
                    <b>{count > 0 ? (totals.agents / count).toFixed(1) : dash}</b>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card tn-kpi tn-col-3" aria-label="Conversaciones en el rango">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-comments" aria-hidden="true" /> Conversaciones · {meta.short}
                </p>
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong>{nf.format(totals.conversations)}</strong>
                    <span>conversaciones</span>
                  </div>
                  <div className="tn-kpi-split">
                    <span>
                      Mensajes: <b>{nf.format(totals.messages)}</b>
                    </span>
                  </div>
                  <div className="tn-kpi-foot tn-kpi-foot--row">
                    <span>
                      <i className="pi pi-user" aria-hidden="true" /> Escalados a humano
                    </span>
                    <b>{nf.format(totals.escalated)}</b>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card tn-kpi tn-kpi--emerald tn-col-3" aria-label="Conocimiento indexado">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-database" aria-hidden="true" /> Documentos indexados
                </p>
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong>{nf.format(totals.docsIndexed)}</strong>
                    <em>/ {nf.format(totals.docsTotal)}</em>
                  </div>
                  <div className="tn-track" aria-hidden="true">
                    <span
                      className="tn-track-fill"
                      style={{ width: `${totals.docsTotal > 0 ? (totals.docsIndexed / totals.docsTotal) * 100 : 0}%` }}
                    />
                  </div>
                  <div className="tn-kpi-foot tn-kpi-foot--row">
                    <span>
                      <i className="pi pi-exclamation-circle" aria-hidden="true" /> Fallidos
                    </span>
                    <b className={totals.docsFailed > 0 ? "tn-text--rose" : undefined}>{totals.docsFailed}</b>
                  </div>
                </>
              )}
            </article>

            {/* ---------- Barra de la lista ---------- */}
            <div className="tn-section-head tn-col-12">
              <div>
                <h2>
                  <i className="pi pi-building tn-head-icon" aria-hidden="true" /> Organizaciones
                </h2>
                <p className="ds-mono-muted">
                  {showSkeleton
                    ? "Cargando organizaciones..."
                    : `${filtered.length} de ${count} · actividad de ${meta.label.toLowerCase()}${
                        now ? ` · sincronizado ${clockLabel(now).slice(0, 8)}` : ""
                      }`}
                </p>
              </div>
              <div className="tn-tools">
                <label className="tn-search">
                  <i className="pi pi-search" aria-hidden="true" />
                  <span className="tn-sr">Buscar tenants</span>
                  <input
                    type="search"
                    placeholder="Buscar tenant, ID o agente..."
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="ds-btn ds-btn--outline tn-btn"
                  onClick={() => void load(true)}
                  disabled={loading}
                >
                  <i className={`pi pi-refresh${loading ? " pi-spin" : ""}`} aria-hidden="true" /> Actualizar
                </button>
              </div>
            </div>

            {/* ---------- Tarjetas de tenant (4/4/4) ---------- */}
            {showSkeleton
              ? [0, 1, 2].map((key) => (
                  <div key={key} className="tn-card tn-card--skeleton tn-col-4" aria-hidden="true">
                    <div className="tn-card-head">
                      <span className="ds-skel ds-skel--avatar" />
                      <span className="ds-skel ds-skel--title" />
                    </div>
                    <span className="ds-skel ds-skel--line" />
                    <span className="ds-skel ds-skel--line ds-skel--short" />
                  </div>
                ))
              : null}

            {!showSkeleton && filtered.length === 0 ? (
              <div className="tn-empty tn-col-12">
                <i className={`pi ${query ? "pi-filter-slash" : "pi-building"}`} aria-hidden="true" />
                <span>{query ? `Ningún tenant coincide con "${query}".` : "Aún no perteneces a ninguna organización."}</span>
                {!query ? (
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setCreateOpen(true)}>
                    Crear tenant
                  </button>
                ) : null}
              </div>
            ) : null}

            {!showSkeleton
              ? filtered.map((row, i) => {
                  const tone = TONES[i % TONES.length];
                  const { o, summary } = row;
                  const href = `/tenants/${o.org.org_id}`;
                  return (
                    <article key={o.org.org_id} className="tn-card tn-col-4" aria-label={o.org.name}>
                      <div className="tn-card-head">
                        <span className={`tn-avatar tn-avatar--${tone}`} aria-hidden="true">
                          {initials(o.org.name)}
                        </span>
                        <div className="tn-card-title">
                          <h3>
                            <Link href={href}>{o.org.name}</Link>
                          </h3>
                          <span className="ds-mono-muted" title={o.org.org_id}>
                            ID: {shortId(o.org.org_id)}
                          </span>
                        </div>
                        <span className={`ds-status ds-status--${row.health.tone}`} title={row.health.hint}>
                          <span className="ds-status-dot" aria-hidden="true" />
                          {row.health.label}
                        </span>
                      </div>

                      <div className="tn-card-chips">
                        <span className="tn-chip tn-chip--cyan" title="company_id">
                          <i className="pi pi-shield" aria-hidden="true" /> {o.org.company_id}
                        </span>
                        <span className="tn-chip tn-chip--violet" title="Tu rol en la organización">
                          <i className="pi pi-key" aria-hidden="true" /> {o.org.role}
                        </span>
                      </div>

                      <dl className="tn-cells tn-cells--rows">
                        <div>
                          <dt>Agentes</dt>
                          <dd>{o.agentsError ? dash : o.agents.length}</dd>
                        </div>
                        <div>
                          <dt>Conv. {meta.short}</dt>
                          <dd>{nf.format(row.conversations)}</dd>
                        </div>
                        <div>
                          <dt>Escalados</dt>
                          <dd className={row.escalated > 0 ? "tn-text--amber" : undefined}>{nf.format(row.escalated)}</dd>
                        </div>
                        <div>
                          <dt>Docs index.</dt>
                          <dd>
                            {summary.docsIndexed}
                            <small> / {summary.docsTotal}</small>
                          </dd>
                        </div>
                        <div>
                          <dt>Skills pub.</dt>
                          <dd>
                            {summary.skillsTotal === null ? (
                              dash
                            ) : (
                              <>
                                {summary.skillsPublished}
                                <small> / {summary.skillsTotal}</small>
                              </>
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt>Flows pub.</dt>
                          <dd>
                            {summary.flowsTotal === null ? (
                              dash
                            ) : (
                              <>
                                {summary.flowsPublished}
                                <small> / {summary.flowsTotal}</small>
                              </>
                            )}
                          </dd>
                        </div>
                      </dl>

                      <div className="tn-meter">
                        <div className="tn-meter-head">
                          <span>Cobertura del índice</span>
                          <b>{summary.coverage === null ? dash : `${Math.round(summary.coverage * 100)}%`}</b>
                        </div>
                        <div className="tn-track" aria-hidden="true">
                          <span className="tn-track-fill" style={{ width: `${(summary.coverage ?? 0) * 100}%` }} />
                        </div>
                      </div>

                      <footer className="tn-card-foot">
                        {o.agents.length > 0 ? (
                          <div className="tn-agent-chips">
                            {o.agents.slice(0, 2).map((a) => (
                              <Link
                                key={a.agent.agent_id}
                                href={agentModuleHref(a.agent.agent_id, "metrics", {
                                  companyId: a.agent.company_id,
                                  orgId: o.org.org_id,
                                })}
                                title={`Métricas de ${a.agent.name}`}
                              >
                                {a.agent.name}
                              </Link>
                            ))}
                            {o.agents.length > 2 ? <span className="ds-mono-muted">+{o.agents.length - 2}</span> : null}
                          </div>
                        ) : (
                          <span>{o.agentsError ? "Agentes no disponibles" : "Sin agentes"}</span>
                        )}
                        <span className="tn-link" aria-hidden="true">
                          Ver tenant <i className="pi pi-arrow-right" />
                        </span>
                      </footer>
                    </article>
                  );
                })
              : null}

            {!showSkeleton && totals.truncated ? (
              <p className="tn-note tn-col-12">
                <i className="pi pi-info-circle" aria-hidden="true" />
                Algunos agentes superan {CONVERSATION_LIMIT} conversaciones: los conteos usan las {CONVERSATION_LIMIT} más recientes por agente.
              </p>
            ) : null}
          </div>

          {createOpen ? <CreateTenantDialog onClose={() => setCreateOpen(false)} onCreated={handleCreated} /> : null}
        </main>
      </div>
    </div>
  );
}
