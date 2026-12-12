"use client";

import "../tenants.css";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { agentModuleHref, type ModuleKey } from "@/components/agent-module-tabs";
import { AuditTrail } from "@/components/audit-trail";
import { TelemetryPanel } from "@/components/telemetry-panel";
import { OrgMembers } from "@/components/org-members";
import { TenantConnections } from "@/components/tenant-connections";
import { TenantUsageCard } from "@/components/tenant-usage-card";
import type { TelemetrySummaryPayload } from "@/lib/observability-api";
import { listOrganizations, type AgentFeedbackSummaryPayload } from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import {
  CONVERSATION_LIMIT,
  DAY,
  RANGES,
  activityBuckets,
  agentIndexState,
  buildNameIndex,
  clockLabel,
  computeAgentStats,
  dateTimeLabel,
  dayLabel,
  generationLabel,
  initials,
  loadFeedbackByAgent,
  loadOrgData,
  loadTenantTelemetry,
  nf,
  pad2,
  pct,
  rangeMeta as getRangeMeta,
  shortId,
  summarizeOrg,
  tenantHealth,
  type AgentData,
  type OrgData,
  type RangeKey,
} from "@/lib/tenant-data";

/* =====================================================================
   Detalle de tenant. Datos reales de la Platform API para una
   organizacion: agentes (org_id + company_id), indice, documentos,
   conversaciones, feedback, skills y flows. Sin cifras de ejemplo.
   ===================================================================== */

type TabKey = "overview" | "agents" | "catalog" | "audit" | "conexiones" | "miembros";

const TAB_KEYS: TabKey[] = ["overview", "agents", "catalog", "audit", "conexiones", "miembros"];

const TONES = ["cyan", "violet", "emerald"] as const;

const AGENT_LINKS: Array<{ module: ModuleKey; label: string; icon: string }> = [
  { module: "metrics", label: "Métricas", icon: "pi-chart-line" },
  { module: "knowledge", label: "Conocimiento", icon: "pi-book" },
  { module: "playground", label: "Playground", icon: "pi-desktop" },
  { module: "evaluacion", label: "Evaluación RAG", icon: "pi-check-square" },
];

const STATUS_LABEL: Record<string, { label: string; tone: "ok" | "warn" | "muted" }> = {
  published: { label: "Publicado", tone: "ok" },
  draft: { label: "Borrador", tone: "warn" },
  archived: { label: "Archivado", tone: "muted" },
};

function Sparkline({ values }: { values: number[] }) {
  const width = 120;
  const height = 36;
  const series = values.length > 1 ? values : [0, ...values, 0];
  const max = Math.max(...series, 1);
  const step = width / (series.length - 1);
  const points = series.map((v, i) => [i * step, height - 3 - (v / max) * (height - 8)] as const);
  const line = points.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const area = `${line} L${width} ${height} L0 ${height} Z`;
  return (
    <svg
      className="ds-spark ds-spark--cyan tn-spark"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <path className="ds-spark-area" d={area} />
      <path className="ds-spark-line" d={line} fill="none" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function KpiSkeleton() {
  return (
    <div className="tn-kpi-skel" aria-hidden="true">
      <span className="ds-skel ds-skel--title" />
      <span className="ds-skel ds-skel--line" />
      <span className="ds-skel ds-skel--line ds-skel--short" />
    </div>
  );
}

export default function TenantDetailPage() {
  const params = useParams<{ orgId: string }>();
  const orgId = params.orgId;
  const router = useRouter();
  const searchParams = useSearchParams();
  const [data, setData] = useState<OrgData | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(0);
  const [email, setEmail] = useState("");
  const [range, setRange] = useState<RangeKey>("7d");
  // ?tab=conexiones (lo usa el callback OAuth y el editor de flujos).
  const [tab, setTab] = useState<TabKey>(() => {
    const requested = searchParams.get("tab");
    return TAB_KEYS.includes(requested as TabKey) ? (requested as TabKey) : "overview";
  });
  const [feedback, setFeedback] = useState<{ days: number; byAgent: Record<string, AgentFeedbackSummaryPayload | null> } | null>(null);
  const [telemetry, setTelemetry] = useState<{ key: string; data: TelemetrySummaryPayload | null; error: string } | null>(null);

  const meta = getRangeMeta(range);

  const load = useCallback(
    async (silent: boolean) => {
      const session = readSession();
      if (!session) {
        router.replace("/");
        return;
      }
      setEmail(session.email);
      if (silent) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      try {
        const organizations = await listOrganizations(session.accessToken);
        const org = organizations.find((item) => item.org_id === orgId);
        if (!org) {
          setNotFound(true);
          setData(null);
          return;
        }
        const loaded = await loadOrgData(session.accessToken, org);
        setNotFound(false);
        setData(loaded);
        setError("");
        setNow(Date.now());
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudo cargar el tenant";
        if (isAuthSessionError(message)) {
          clearSession();
          router.replace("/");
          return;
        }
        // Error de red o del backend: se informa sin cerrar la sesion.
        setError(message);
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [router, orgId]
  );

  useEffect(() => {
    const timer = window.setTimeout(() => void load(false), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  /* Feedback del rango por agente (GET /agents/{id}/feedback/summary?days=). */
  const agentKey = useMemo(() => (data?.agents ?? []).map((a) => a.agent.agent_id).join(","), [data]);
  useEffect(() => {
    const session = readSession();
    if (!session || !data || !agentKey) {
      return;
    }
    let cancelled = false;
    const days = meta.days;
    void loadFeedbackByAgent(session.accessToken, data.agents, days).then((byAgent) => {
      if (!cancelled) {
        setFeedback({ days, byAgent });
      }
    });
    return () => {
      cancelled = true;
    };
    // data cambia en cada refresco; agentKey evita recargas si los agentes no cambian.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentKey, meta.days]);

  /* Telemetria real del tenant en el rango (latencias, errores, tokens y mix de modelos). */
  const telemetryKey = data ? `${data.org.org_id}|${meta.key}` : "";
  useEffect(() => {
    const session = readSession();
    if (!session || !data || !telemetryKey) {
      return;
    }
    let cancelled = false;
    loadTenantTelemetry(session.accessToken, data.org, { days: meta.days, buckets: meta.buckets }).then(
      (summary) => {
        if (!cancelled) {
          setTelemetry({ key: telemetryKey, data: summary, error: "" });
        }
      },
      (exc: unknown) => {
        if (!cancelled) {
          setTelemetry({ key: telemetryKey, data: null, error: exc instanceof Error ? exc.message : "sin respuesta" });
        }
      }
    );
    return () => {
      cancelled = true;
    };
    // now cambia en cada "Actualizar": la telemetria se refresca junto con el resto.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [telemetryKey, now]);

  /* ---------- Derivados ---------- */

  const agents = useMemo(() => data?.agents ?? [], [data]);
  const rangeStart = now - meta.days * DAY;
  const feedbackReady = feedback !== null && feedback.days === meta.days;

  const stats = useMemo(() => agents.map((a) => computeAgentStats(a, rangeStart, now)), [agents, rangeStart, now]);
  const summary = useMemo(() => (data ? summarizeOrg(data) : null), [data]);

  const totals = useMemo(() => {
    const conversations = stats.reduce((acc, s) => acc + s.conversations, 0);
    const messages = stats.reduce((acc, s) => acc + s.messages, 0);
    const escalated = stats.reduce((acc, s) => acc + s.escalated, 0);
    const open = stats.reduce((acc, s) => acc + s.open, 0);
    const prev = stats.reduce((acc, s) => acc + s.prevCount, 0);
    const prevComplete = stats.every((s) => s.prevComplete);
    const buckets = activityBuckets(
      stats.flatMap((s) => s.rows),
      rangeStart,
      now,
      meta.buckets
    );
    let up = 0;
    let down = 0;
    let comments = 0;
    if (feedbackReady) {
      for (const a of agents) {
        const fb = feedback?.byAgent[a.agent.agent_id];
        if (fb) {
          up += fb.thumbs_up;
          down += fb.thumbs_down;
          comments += fb.with_comment;
        }
      }
    }
    return {
      conversations,
      messages,
      escalated,
      open,
      delta: prevComplete && prev > 0 ? (conversations - prev) / prev : null,
      buckets,
      truncated: stats.some((s) => s.truncated),
      convFailed: agents.filter((a) => a.conversations === null).length,
      up,
      down,
      comments,
      feedbackTotal: up + down,
      autonomy: conversations > 0 ? 1 - escalated / conversations : null,
      ragBackends: [...new Set(agents.map((a) => a.agent.rag_backend))],
    };
  }, [stats, agents, rangeStart, now, meta.buckets, feedback, feedbackReady]);

  const health = data && summary ? tenantHealth(data, summary, totals.escalated) : null;

  /* Nombres legibles para la auditoria real (GET /audit devuelve ids) y la telemetria por agente */
  const names = useMemo(() => (data ? buildNameIndex([data]) : {}), [data]);
  const telemetryReady = telemetry !== null && telemetry.key === telemetryKey;

  const skills = data?.skills ?? null;
  const flows = data?.flows ?? null;
  const catalogCount = (skills?.length ?? 0) + (flows?.length ?? 0);

  /* ---------- Render ---------- */

  const dash = "--";
  const showSkeleton = loading && !data;
  const org = data?.org ?? null;
  const newAgentHref = org
    ? `/agents/new?company_id=${encodeURIComponent(org.company_id)}&org_id=${encodeURIComponent(org.org_id)}`
    : "/agents/new";
  const bucketLabels =
    meta.key === "24h" ? [`${pad2(new Date(rangeStart).getHours())}:00`, "ahora"] : [dayLabel(rangeStart), "hoy"];

  const tabs: Array<{ key: TabKey; label: string; icon: string; count?: number }> = [
    { key: "overview", label: "Visión general", icon: "pi-th-large" },
    { key: "agents", label: "Agentes asignados", icon: "pi-microchip-ai", count: agents.length },
    { key: "catalog", label: "Catálogo", icon: "pi-bolt", count: catalogCount },
    { key: "audit", label: "Auditoría", icon: "pi-history" },
    { key: "conexiones", label: "Conexiones", icon: "pi-link" },
    { key: "miembros", label: "Miembros", icon: "pi-users" },
  ];

  const renderAgentCard = (a: AgentData, i: number) => {
    const s = stats.find((item) => item.item.agent.agent_id === a.agent.agent_id);
    const state = agentIndexState(a);
    const fb = feedbackReady ? feedback?.byAgent[a.agent.agent_id] ?? null : null;
    const query = { companyId: a.agent.company_id, orgId: a.org.org_id };
    const description = a.agent.description.trim();
    const objective = a.agent.objective.trim();
    return (
      <article key={a.agent.agent_id} className="tn-agent tn-col-4" aria-label={a.agent.name}>
        <div className="tn-agent-head">
          <span className={`tn-avatar tn-avatar--${TONES[i % TONES.length]}`} aria-hidden="true">
            {initials(a.agent.name)}
          </span>
          <div className="tn-agent-title">
            <h3>
              <Link href={agentModuleHref(a.agent.agent_id, "metrics", query)}>{a.agent.name}</Link>
            </h3>
            <span className="ds-mono-muted" title={`RAG ${a.agent.rag_backend} · ${generationLabel(a.agent)}`}>
              RAG {a.agent.rag_backend} · {generationLabel(a.agent)}
            </span>
          </div>
          <span className={`ds-status ds-status--${state.tone}`} title={state.hint}>
            <span className="ds-status-dot" aria-hidden="true" />
            {state.label}
          </span>
        </div>
        {description ? <p className="tn-agent-desc">{description}</p> : null}
        {objective ? (
          <p className="tn-agent-objective">
            <b>Objetivo:</b> {objective}
          </p>
        ) : null}
        <dl className="tn-cells tn-cells--2">
          <div>
            <dt>Conversaciones · {meta.short}</dt>
            <dd>{a.conversations === null ? dash : nf.format(s?.conversations ?? 0)}</dd>
          </div>
          <div>
            <dt>Feedback + · {meta.short}</dt>
            <dd className={fb && fb.feedback_total > 0 ? "tn-text--emerald" : undefined}>
              {!feedbackReady ? (
                dash
              ) : fb && fb.feedback_total > 0 ? (
                <>
                  {pct(fb.positive_rate)}
                  <small>
                    {" "}
                    ({fb.thumbs_up}/{fb.feedback_total})
                  </small>
                </>
              ) : fb ? (
                <small>Sin valoraciones</small>
              ) : (
                dash
              )}
            </dd>
          </div>
        </dl>
        <nav className="tn-agent-foot" aria-label={`Módulos de ${a.agent.name}`}>
          {AGENT_LINKS.map((link) => (
            <Link key={link.module} href={agentModuleHref(a.agent.agent_id, link.module, query)}>
              <i className={`pi ${link.icon}`} aria-hidden="true" />
              {link.label}
            </Link>
          ))}
        </nav>
      </article>
    );
  };

  const agentsSection = (withAddCard: boolean) => (
    <>
      <div className="tn-section-head tn-col-12">
        <div>
          <h2>
            <i className="pi pi-microchip-ai tn-head-icon" aria-hidden="true" /> Agentes desplegados en {org?.name ?? "el tenant"}
          </h2>
          <p className="ds-mono-muted">
            Estado del índice, motor configurado y actividad de {meta.label.toLowerCase()} por agente.
          </p>
        </div>
        <Link href="/agents" className="tn-link">
          Directorio de agentes <i className="pi pi-external-link" aria-hidden="true" />
        </Link>
      </div>
      {showSkeleton
        ? [0, 1, 2].map((key) => (
            <div key={key} className="tn-agent tn-col-4" aria-hidden="true">
              <div className="tn-agent-head">
                <span className="ds-skel ds-skel--avatar" />
                <span className="ds-skel ds-skel--title" />
              </div>
              <span className="ds-skel ds-skel--line" />
              <span className="ds-skel ds-skel--line ds-skel--short" />
            </div>
          ))
        : null}
      {!showSkeleton && data?.agentsError ? (
        <div className="ds-alert ds-alert--danger tn-col-12" role="alert">
          <i className="pi pi-exclamation-triangle" aria-hidden="true" />
          <div>
            <strong>No se pudieron cargar los agentes</strong>
            <span>{data.agentsError}</span>
          </div>
        </div>
      ) : null}
      {!showSkeleton && !data?.agentsError && agents.length === 0 ? (
        <div className="tn-empty tn-col-12">
          <i className="pi pi-microchip-ai" aria-hidden="true" />
          <span>Este tenant aún no tiene agentes.</span>
          <Link href={newAgentHref} className="ds-btn ds-btn--outline ds-btn--sm">
            Asignar nuevo agente
          </Link>
        </div>
      ) : null}
      {!showSkeleton ? agents.map((a, i) => renderAgentCard(a, i)) : null}
      {!showSkeleton && withAddCard && agents.length > 0 ? (
        <Link href={newAgentHref} className="tn-agent tn-agent--add tn-col-4">
          <i className="pi pi-plus" aria-hidden="true" />
          <strong>Asignar nuevo agente</strong>
          <span>Abre el asistente de creación con company_id {org?.company_id} ya seleccionado.</span>
        </Link>
      ) : null}
    </>
  );

  const auditPanel = (compact: boolean) => (
    <AuditTrail
      key={compact ? "audit-compact" : "audit-full"}
      className="tn-col-12"
      orgId={orgId}
      companyId={org?.company_id ?? null}
      names={names}
      defaultWindow="7d"
      maxHeight={compact ? 320 : undefined}
      subtitle={`Acciones firmadas en el gateway para ${org?.name ?? "este tenant"}: quién, qué, sobre qué recurso, resultado y latencia.`}
      onAuthError={() => {
        clearSession();
        router.replace("/");
      }}
    />
  );

  const catalogPanel = (kind: "skills" | "flows") => {
    const items =
      kind === "skills"
        ? skills?.map((s) => ({ id: s.skill_id, name: s.name, description: s.description, status: s.status, version: s.published_version }))
        : flows?.map((f) => ({ id: f.flow_id, name: f.name, description: f.description, status: f.status, version: f.published_version }));
    const published = (items ?? []).filter((item) => item.status === "published").length;
    return (
      <section className="ds-panel tn-panel tn-col-6" aria-label={kind === "skills" ? "Skills" : "Flows"}>
        <header className="tn-section-head">
          <div>
            <h2>
              <i className={`pi ${kind === "skills" ? "pi-bolt" : "pi-sitemap"} tn-head-icon`} aria-hidden="true" />
              {kind === "skills" ? "Skills" : "Flows"}
            </h2>
            <p className="ds-mono-muted">
              {items === undefined || items === null
                ? "No disponible"
                : `${published} publicados de ${items.length}`}
            </p>
          </div>
          <Link href={kind === "skills" ? "/skills" : "/flows"} className="tn-link">
            Abrir {kind === "skills" ? "Skills" : "Flows"} <i className="pi pi-external-link" aria-hidden="true" />
          </Link>
        </header>
        {showSkeleton ? (
          <span className="ds-skel ds-skel--line" />
        ) : items === undefined || items === null ? (
          <div className="tn-empty">
            <i className="pi pi-exclamation-circle" aria-hidden="true" />
            <span>No se pudo cargar el catálogo de {kind}.</span>
          </div>
        ) : items.length === 0 ? (
          <div className="tn-empty">
            <i className={`pi ${kind === "skills" ? "pi-bolt" : "pi-sitemap"}`} aria-hidden="true" />
            <span>Este tenant no tiene {kind} todavía.</span>
          </div>
        ) : (
          <ul className="tn-list">
            {items.map((item) => {
              const st = STATUS_LABEL[item.status] ?? { label: item.status, tone: "muted" as const };
              return (
                <li key={item.id} className="tn-list-row">
                  <strong title={item.name}>{item.name}</strong>
                  <span className={`ds-status ds-status--${st.tone}`}>
                    <span className="ds-status-dot" aria-hidden="true" />
                    {st.label}
                    {item.version !== null ? ` · v${item.version}` : ""}
                  </span>
                  {item.description ? <p>{item.description}</p> : null}
                  <span className="ds-mono-muted">ID {shortId(item.id)}</span>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    );
  };

  if (notFound) {
    return (
      <div className="console-shell">
        <div className="console-app-layout">
          <ConsoleSideNav />
          <main className="console-main dashboard-main agents-main ds-page ds-grid-surface tn-page">
            <div className="tn-grid">
              <nav className="tn-crumbs-row tn-col-12" aria-label="Ruta">
                <ol className="tn-crumbs">
                  <li>
                    <Link href="/dashboard">Consola</Link>
                  </li>
                  <li>
                    <Link href="/tenants">Tenants</Link>
                  </li>
                  <li>
                    <strong>{shortId(orgId)}</strong>
                  </li>
                </ol>
              </nav>
              <div className="tn-empty tn-col-12">
                <i className="pi pi-building" aria-hidden="true" />
                <span>No encontramos este tenant entre tus organizaciones.</span>
                <Link href="/tenants" className="ds-btn ds-btn--outline ds-btn--sm">
                  Volver a tenants
                </Link>
              </div>
            </div>
          </main>
        </div>
      </div>
    );
  }

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface tn-page" aria-busy={loading}>
          <div className="tn-grid">
            {/* ---------- Migas ---------- */}
            <nav className="tn-crumbs-row tn-col-12" aria-label="Ruta">
              <ol className="tn-crumbs">
                <li>
                  <Link href="/dashboard">Consola</Link>
                </li>
                <li>
                  <Link href="/tenants">Tenants</Link>
                </li>
                <li>
                  <strong>{org?.name ?? "Cargando..."}</strong>
                  <span className="tn-chip tn-chip--cyan" title={orgId}>
                    {shortId(orgId)}
                  </span>
                </li>
              </ol>
              <div className="tn-crumbs-meta">
                {now ? <span className="ds-mono-muted">Sincronizado {clockLabel(now).slice(0, 8)}</span> : null}
                <button
                  type="button"
                  className="ds-btn ds-btn--outline ds-btn--sm"
                  onClick={() => void load(true)}
                  disabled={refreshing || loading}
                >
                  <i className={`pi pi-refresh${refreshing ? " pi-spin" : ""}`} aria-hidden="true" /> Actualizar
                </button>
              </div>
            </nav>

            {error ? (
              <div className="ds-alert ds-alert--danger tn-col-12" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudo actualizar el tenant</strong>
                  <span>{error}</span>
                </div>
                <button type="button" className="ds-btn ds-btn--outline ds-btn--sm tn-alert-action" onClick={() => void load(false)}>
                  <i className="pi pi-refresh" aria-hidden="true" /> Reintentar
                </button>
              </div>
            ) : null}

            {/* ---------- Hero ---------- */}
            <section className="tn-hero tn-col-12" aria-label="Resumen del tenant">
              <div className="tn-hero-main">
                <span className="tn-hero-icon" aria-hidden="true">
                  <i className="pi pi-building" />
                </span>
                <div className="tn-hero-copy">
                  {showSkeleton ? (
                    <>
                      <span className="ds-skel ds-skel--title" />
                      <span className="ds-skel ds-skel--line ds-skel--short" />
                    </>
                  ) : (
                    <>
                      <h1>{org?.name}</h1>
                      <div className="tn-hero-chips">
                        <span className="tn-chip tn-chip--violet" title="Tu rol en la organización">
                          <i className="pi pi-key" aria-hidden="true" /> {org?.role}
                        </span>
                        <span className="tn-chip tn-chip--cyan" title="company_id">
                          <i className="pi pi-shield" aria-hidden="true" /> {org?.company_id}
                        </span>
                        {health ? (
                          <span className={`ds-status ds-status--${health.tone}`} title={health.hint}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {health.label}
                          </span>
                        ) : null}
                      </div>
                      <p className="tn-hero-summary">
                        <b>{agents.length}</b> {agents.length === 1 ? "agente" : "agentes"} ·{" "}
                        <b>{summary?.docsTotal ?? 0}</b> documentos de conocimiento ·{" "}
                        <b>{summary?.skillsPublished ?? 0}</b> skills y <b>{summary?.flowsPublished ?? 0}</b> flows publicados
                        {totals.ragBackends.length > 0 ? (
                          <>
                            {" "}
                            · RAG <b>{totals.ragBackends.join(" / ")}</b>
                          </>
                        ) : null}
                      </p>
                    </>
                  )}
                </div>
              </div>
              <div className="tn-hero-actions">
                <Link href={`/dashboard?org=${encodeURIComponent(orgId)}`} className="ds-btn ds-btn--outline tn-btn">
                  <i className="pi pi-chart-bar" aria-hidden="true" /> Ver en dashboard
                </Link>
                <Link href={newAgentHref} className="ds-btn ds-btn--primary tn-btn" aria-disabled={!org}>
                  <i className="pi pi-plus" aria-hidden="true" /> Asignar nuevo agente
                </Link>
              </div>
              <dl className="tn-hero-meta">
                <div>
                  <dt>ID de tenant</dt>
                  <dd title={orgId}>
                    <span>{orgId}</span>
                  </dd>
                </div>
                <div>
                  <dt>company_id</dt>
                  <dd>
                    <span>{org?.company_id ?? dash}</span>
                  </dd>
                </div>
                <div>
                  <dt>Tu acceso</dt>
                  <dd title={email}>
                    <span className="ds-status-dot" aria-hidden="true" />
                    <span>
                      {email || "sesión actual"} ({org?.role ?? dash})
                    </span>
                  </dd>
                </div>
                <div>
                  <dt>Última indexación</dt>
                  <dd>
                    <span>{summary?.lastIndexedAt ? dateTimeLabel(summary.lastIndexedAt) : "Sin índice"}</span>
                  </dd>
                </div>
              </dl>
            </section>

            {/* ---------- KPIs (4/4/4) ---------- */}
            <article className="ds-metric-card tn-kpi tn-col-4" aria-label="Actividad">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-comments" aria-hidden="true" /> Actividad · {meta.short}
                </p>
                {!showSkeleton && totals.delta !== null ? (
                  <span className={`tn-flag ${totals.delta >= 0 ? "is-up" : "is-down"}`} title="Frente al periodo anterior de igual duración">
                    <i className={`pi ${totals.delta >= 0 ? "pi-arrow-up-right" : "pi-arrow-down-right"}`} aria-hidden="true" />
                    {totals.delta >= 0 ? "+" : ""}
                    {(totals.delta * 100).toFixed(1)}%
                  </span>
                ) : null}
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
                    <span className="tn-dot-sep" aria-hidden="true" />
                    <span>
                      Abiertas: <b>{nf.format(totals.open)}</b>
                    </span>
                  </div>
                  <div className="tn-kpi-foot tn-spark-wrap">
                    <Sparkline values={totals.buckets} />
                    <div className="tn-spark-axis" aria-hidden="true">
                      <span>{bucketLabels[0]}</span>
                      <span>{bucketLabels[1]}</span>
                    </div>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card tn-kpi tn-kpi--violet tn-col-4" aria-label="Conocimiento">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-database" aria-hidden="true" /> Conocimiento
                </p>
                {!showSkeleton && summary ? (
                  <span className="tn-flag tn-flag--violet">
                    {summary.coverage === null ? "Sin documentos" : `${Math.round(summary.coverage * 100)}% indexado`}
                  </span>
                ) : null}
              </div>
              {showSkeleton || !summary ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong>{nf.format(summary.docsIndexed)}</strong>
                    <em>/ {nf.format(summary.docsTotal)}</em>
                    <span>documentos indexados</span>
                  </div>
                  <div className="tn-track" aria-hidden="true">
                    <span className="tn-track-fill" style={{ width: `${(summary.coverage ?? 0) * 100}%` }} />
                  </div>
                  <dl className="tn-cells">
                    <div>
                      <dt>Fallidos</dt>
                      <dd className={summary.docsFailed > 0 ? "tn-text--rose" : undefined}>{summary.docsFailed}</dd>
                    </div>
                    <div>
                      <dt>Pendientes</dt>
                      <dd>{summary.docsUploaded}</dd>
                    </div>
                    <div>
                      <dt>Agentes index.</dt>
                      <dd>
                        {summary.indexedAgents}
                        <small> / {agents.length}</small>
                      </dd>
                    </div>
                  </dl>
                </>
              )}
            </article>

            <article className="ds-metric-card tn-kpi tn-kpi--emerald tn-col-4" aria-label="Calidad">
              <div className="tn-kpi-top">
                <p className="ds-label">
                  <i className="pi pi-verified" aria-hidden="true" /> Calidad · {meta.short}
                </p>
                {!showSkeleton && totals.autonomy !== null ? (
                  <span className="tn-flag is-up">Autonomía {pct(totals.autonomy)}</span>
                ) : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="tn-kpi-value">
                    <strong className={totals.feedbackTotal > 0 ? "tn-text--emerald" : undefined}>
                      {feedbackReady ? (totals.feedbackTotal > 0 ? pct(totals.up / totals.feedbackTotal) : dash) : dash}
                    </strong>
                    <span>
                      {!feedbackReady
                        ? "cargando valoraciones..."
                        : totals.feedbackTotal > 0
                          ? "feedback positivo"
                          : "sin valoraciones en el rango"}
                    </span>
                  </div>
                  <dl className="tn-cells">
                    <div>
                      <dt>Positivas</dt>
                      <dd>{feedbackReady ? totals.up : dash}</dd>
                    </div>
                    <div>
                      <dt>Negativas</dt>
                      <dd>{feedbackReady ? totals.down : dash}</dd>
                    </div>
                    <div>
                      <dt>Escalados</dt>
                      <dd className={totals.escalated > 0 ? "tn-text--amber" : undefined}>{nf.format(totals.escalated)}</dd>
                    </div>
                  </dl>
                  <div className="tn-kpi-foot tn-kpi-foot--row">
                    <span>
                      <i className="pi pi-comment" aria-hidden="true" /> Con comentario
                    </span>
                    <b>{feedbackReady ? totals.comments : dash}</b>
                  </div>
                </>
              )}
            </article>

            {!showSkeleton && (totals.truncated || totals.convFailed > 0) ? (
              <p className="tn-note tn-col-12">
                <i className="pi pi-info-circle" aria-hidden="true" />
                {totals.truncated
                  ? `Algunos agentes superan ${CONVERSATION_LIMIT} conversaciones: los conteos usan las ${CONVERSATION_LIMIT} más recientes por agente. `
                  : ""}
                {totals.convFailed > 0 ? `${totals.convFailed} agentes no devolvieron conversaciones.` : ""}
              </p>
            ) : null}

            {/* ---------- Rendimiento e inferencia (telemetria real) ---------- */}
            <TelemetryPanel
              className="tn-col-12"
              data={telemetryReady ? telemetry?.data ?? null : null}
              loading={!telemetryReady}
              error={telemetryReady ? telemetry?.error : undefined}
              rangeLabel={meta.label.toLowerCase()}
              agentNames={agents.length > 1 ? names : undefined}
              emptyHint={`Sin datos todavía en ${meta.label.toLowerCase()}: aparecerán al usar los agentes de este tenant.`}
            />

            {/* ---------- Pestanas ---------- */}
            <div className="tn-tabbar tn-col-12">
              <div className="tn-tabs" role="tablist" aria-label="Secciones del tenant">
                {tabs.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    role="tab"
                    id={`tn-tab-${item.key}`}
                    aria-selected={tab === item.key}
                    className={`tn-tab${tab === item.key ? " is-active" : ""}`}
                    onClick={() => setTab(item.key)}
                  >
                    <i className={`pi ${item.icon}`} aria-hidden="true" />
                    {item.label}
                    {item.count !== undefined && !showSkeleton ? <span className="tn-tab-count">{item.count}</span> : null}
                  </button>
                ))}
              </div>
              <div className="tn-seg" role="group" aria-label="Rango de métricas">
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
            </div>

            {tab === "overview" ? (
              <>
                {org ? <TenantUsageCard orgId={org.org_id} companyId={org.company_id} days={meta.days} rangeLabel={meta.label} /> : null}
                {agentsSection(false)}
                {auditPanel(true)}
              </>
            ) : null}
            {tab === "agents" ? agentsSection(true) : null}
            {tab === "catalog" ? (
              <>
                {catalogPanel("skills")}
                {catalogPanel("flows")}
              </>
            ) : null}
            {tab === "audit" ? auditPanel(false) : null}
            {tab === "conexiones" && org ? (
              <TenantConnections
                org={{ org_id: org.org_id, company_id: org.company_id, name: org.name }}
                callback={{ ok: searchParams.get("ok"), error: searchParams.get("error"), provider: searchParams.get("provider") }}
              />
            ) : null}
            {tab === "miembros" && org ? <OrgMembers orgId={org.org_id} myRole={org.role} myEmail={email} /> : null}
          </div>
        </main>
      </div>
    </div>
  );
}
