"use client";

import "./dashboard.css";
import "./observability.css";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AuditTrail } from "@/components/audit-trail";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { CreateTenantDialog } from "@/components/create-tenant-dialog";
import { TelemetryPanel } from "@/components/telemetry-panel";
import type { TelemetrySummaryPayload } from "@/lib/observability-api";
import {
  getAgentFeedbackSummary,
  listOrganizations,
  type AgentFeedbackSummaryPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import {
  CHANNEL_ORDER,
  CHANNELS,
  CONVERSATION_LIMIT,
  DAY,
  ESCALATED,
  RANGES,
  buildNameIndex,
  channelKey,
  csvCell,
  dayLabel,
  generationLabel,
  initials,
  loadOrgData,
  loadTenantTelemetry,
  nf,
  pad2,
  parseTs,
  pct,
  shortId,
  summarizeOrg,
  tenantHealth,
  type ChannelKey,
  type OrgData,
  type RangeKey,
} from "@/lib/tenant-data";

/* =====================================================================
   Dashboard general multi-tenant. Todo lo que se muestra sale de la
   Platform API (orgs, agentes, conversaciones, feedback, indice, docs,
   skills y flows). No hay cifras de ejemplo: si un dato no existe, la
   seccion lo indica en vez de inventarlo.
   ===================================================================== */

/** Refresco de datos y del feed de auditoria (este ultimo se pausa desde el panel). */
const POLL_MS = 30_000;
const TOP_AGENTS = 5;

/* ---------- Piezas visuales ---------- */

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
    <svg className="ds-spark ds-spark--cyan db-spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <path className="ds-spark-area" d={area} />
      <path className="ds-spark-line" d={line} fill="none" />
    </svg>
  );
}

function KpiSkeleton() {
  return (
    <div className="db-kpi-skel" aria-hidden="true">
      <span className="ds-skel ds-skel--title" />
      <span className="ds-skel ds-skel--line" />
      <span className="ds-skel ds-skel--line ds-skel--short" />
    </div>
  );
}

/* ---------- Pagina ---------- */

export default function DashboardPage() {
  const router = useRouter();
  const [orgs, setOrgs] = useState<OrgData[] | null>(null);
  const [feedback, setFeedback] = useState<{ days: number; byAgent: Record<string, AgentFeedbackSummaryPayload | null> } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [now, setNow] = useState(0);
  const [lastSync, setLastSync] = useState(0);
  const [range, setRange] = useState<RangeKey>("24h");
  const [tenant, setTenant] = useState("all");
  const [tableQuery, setTableQuery] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [telemetry, setTelemetry] = useState<{ key: string; data: TelemetrySummaryPayload | null; error: string } | null>(null);
  const searchParams = useSearchParams();
  const orgParam = searchParams.get("org");
  const orgParamRef = useRef<string | null>(orgParam);

  const rangeMeta = RANGES.find((item) => item.key === range) ?? RANGES[0];

  const handleAuthFailure = useCallback(
    (message: string): boolean => {
      if (isAuthSessionError(message)) {
        clearSession();
        router.replace("/");
        return true;
      }
      return false;
    },
    [router]
  );

  /* Carga completa: orgs -> (agentes, skills, flows) por org -> (conversaciones, indice, docs) por agente.
     Siempre con org_id + company_id: GET /agents sin filtro falla para usuarios con varias orgs. */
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
        if (organizations.length === 0) {
          router.replace("/onboarding");
          return;
        }
        const token = session.accessToken;
        const data = await Promise.all(organizations.map((org) => loadOrgData(token, org)));
        setOrgs(data);
        // ?org=<org_id> (p. ej. desde /tenants/[orgId]): acota el dashboard a ese tenant una vez.
        const requested = orgParamRef.current;
        if (requested) {
          orgParamRef.current = null;
          if (data.some((o) => o.org.org_id === requested)) {
            setTenant(requested);
          }
        }
        setError("");
        const stamp = Date.now();
        setNow(stamp);
        setLastSync(stamp);
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudo cargar el dashboard";
        if (handleAuthFailure(message)) {
          return;
        }
        // Error de red o del backend: se informa sin cerrar la sesion.
        setError(message);
      } finally {
        setLoading(false);
      }
    },
    [router, handleAuthFailure]
  );

  useEffect(() => {
    const timer = window.setTimeout(() => void load(false), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  // Refresco periodico de datos (la pista de auditoria tiene su propio refresco y pausa).
  useEffect(() => {
    const poll = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void load(true);
      }
    }, POLL_MS);
    const tick = window.setInterval(() => setNow(Date.now()), 10_000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [load]);

  /* Feedback del rango (days=1/7/30) por agente. */
  const agentKeys = useMemo(
    () => (orgs ?? []).flatMap((o) => o.agents.map((a) => `${o.org.org_id}|${a.agent.company_id}|${a.agent.agent_id}`)).join(","),
    [orgs]
  );

  useEffect(() => {
    const session = readSession();
    if (!session || !agentKeys) {
      return;
    }
    let cancelled = false;
    const days = rangeMeta.days;
    void Promise.all(
      agentKeys.split(",").map(async (key) => {
        const [orgId, companyId, agentId] = key.split("|");
        try {
          const summary = await getAgentFeedbackSummary(session.accessToken, agentId, { orgId, companyId, days });
          return [agentId, summary] as const;
        } catch {
          return [agentId, null] as const;
        }
      })
    ).then((entries) => {
      if (!cancelled) {
        setFeedback({ days, byAgent: Object.fromEntries(entries) });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [agentKeys, rangeMeta.days]);

  /* Telemetria real del rango y del alcance (tenant o todas las organizaciones). */
  const telemetryKey = orgs ? `${tenant}|${rangeMeta.key}` : "";
  useEffect(() => {
    const session = readSession();
    if (!session || !orgs || !telemetryKey) {
      return;
    }
    let cancelled = false;
    const org = tenant === "all" ? null : orgs.find((o) => o.org.org_id === tenant)?.org ?? null;
    loadTenantTelemetry(session.accessToken, org, { days: rangeMeta.days, buckets: rangeMeta.buckets }).then(
      (data) => {
        if (!cancelled) {
          setTelemetry({ key: telemetryKey, data, error: "" });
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
    // lastSync: se refresca junto con el resto de datos del dashboard.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [telemetryKey, lastSync]);

  /* ---------- Derivados ---------- */

  const allOrgs = useMemo(() => orgs ?? [], [orgs]);
  const scopedOrgs = useMemo(
    () => (tenant === "all" ? allOrgs : allOrgs.filter((o) => o.org.org_id === tenant)),
    [allOrgs, tenant]
  );
  const scopedAgents = useMemo(() => scopedOrgs.flatMap((o) => o.agents), [scopedOrgs]);

  const windowMs = rangeMeta.days * DAY;
  const rangeStart = now - windowMs;
  const feedbackReady = feedback !== null && feedback.days === rangeMeta.days;

  const agentStats = useMemo(() => {
    return scopedAgents.map((item) => {
      const rows = (item.conversations ?? []).filter((row) => {
        const ts = parseTs(row.started_at);
        return ts >= rangeStart && ts <= now;
      });
      const prevRows = (item.conversations ?? []).filter((row) => {
        const ts = parseTs(row.started_at);
        return ts >= rangeStart - windowMs && ts < rangeStart;
      });
      const oldest = (item.conversations ?? []).reduce((min, row) => Math.min(min, parseTs(row.started_at)), Number.POSITIVE_INFINITY);
      const truncated = (item.conversations?.length ?? 0) >= CONVERSATION_LIMIT;
      const messages = rows.reduce((acc, row) => acc + row.message_count, 0);
      const escalated = rows.filter((row) => ESCALATED.has(row.status)).length;
      const fb = feedbackReady ? feedback?.byAgent[item.agent.agent_id] ?? null : null;
      return {
        item,
        rows,
        prevCount: prevRows.length,
        // El periodo anterior solo es comparable si la muestra lo cubre completo.
        prevComplete: !truncated || oldest <= rangeStart - windowMs,
        truncated,
        conversations: rows.length,
        messages,
        escalated,
        autonomy: rows.length > 0 ? 1 - escalated / rows.length : null,
        feedback: fb,
      };
    });
  }, [scopedAgents, rangeStart, now, windowMs, feedback, feedbackReady]);

  const totals = useMemo(() => {
    const conversations = agentStats.reduce((acc, s) => acc + s.conversations, 0);
    const messages = agentStats.reduce((acc, s) => acc + s.messages, 0);
    const escalated = agentStats.reduce((acc, s) => acc + s.escalated, 0);
    const prev = agentStats.reduce((acc, s) => acc + s.prevCount, 0);
    const prevComplete = agentStats.every((s) => s.prevComplete);
    const truncated = agentStats.some((s) => s.truncated);
    const convFailed = agentStats.filter((s) => s.item.conversations === null).length;
    const open = agentStats.reduce((acc, s) => acc + s.rows.filter((r) => r.status === "open").length, 0);
    const channelConv: Record<ChannelKey, number> = { widget: 0, whatsapp: 0, api: 0, otros: 0 };
    const channelMsg: Record<ChannelKey, number> = { widget: 0, whatsapp: 0, api: 0, otros: 0 };
    const buckets = Array.from({ length: rangeMeta.buckets }, () => 0);
    const bucketMs = windowMs / rangeMeta.buckets;
    for (const s of agentStats) {
      for (const row of s.rows) {
        const key = channelKey(row.channel);
        channelConv[key] += 1;
        channelMsg[key] += row.message_count;
        const idx = Math.min(rangeMeta.buckets - 1, Math.floor((parseTs(row.started_at) - rangeStart) / bucketMs));
        if (idx >= 0) {
          buckets[idx] += 1;
        }
      }
    }
    let up = 0;
    let down = 0;
    let comments = 0;
    let fbAgents = 0;
    for (const s of agentStats) {
      if (s.feedback) {
        up += s.feedback.thumbs_up;
        down += s.feedback.thumbs_down;
        comments += s.feedback.with_comment;
        fbAgents += 1;
      }
    }
    const docsTotal = scopedAgents.reduce((acc, a) => acc + (a.index?.documents_total ?? a.agent.documents_count), 0);
    const docsIndexed = scopedAgents.reduce((acc, a) => acc + (a.index?.documents_indexed ?? 0), 0);
    const docsFailed = scopedAgents.reduce((acc, a) => acc + (a.index?.documents_failed ?? 0), 0);
    const indexedAgents = scopedAgents.filter((a) => a.index?.has_index ?? Boolean(a.agent.indexed_at)).length;
    const activeAgents = agentStats.filter((s) => s.conversations > 0).length;
    const skillsPublished = scopedOrgs.reduce((acc, o) => acc + (o.skills ?? []).filter((s) => s.status === "published").length, 0);
    const flowsPublished = scopedOrgs.reduce((acc, o) => acc + (o.flows ?? []).filter((f) => f.status === "published").length, 0);
    const ragBackends = [...new Set(scopedAgents.map((a) => a.agent.rag_backend))];
    const engines = new Map<string, number>();
    for (const a of scopedAgents) {
      const label = generationLabel(a.agent);
      engines.set(label, (engines.get(label) ?? 0) + 1);
    }
    return {
      conversations,
      messages,
      escalated,
      prev,
      prevComplete,
      truncated,
      convFailed,
      open,
      channelConv,
      channelMsg,
      buckets,
      feedbackTotal: up + down,
      up,
      down,
      comments,
      fbAgents,
      docsTotal,
      docsIndexed,
      docsFailed,
      indexedAgents,
      activeAgents,
      skillsPublished,
      flowsPublished,
      ragBackends,
      engines: [...engines.entries()].sort((a, b) => b[1] - a[1]),
    };
  }, [agentStats, scopedAgents, scopedOrgs, rangeMeta.buckets, windowMs, rangeStart]);

  const delta = totals.prevComplete && totals.prev > 0 ? (totals.conversations - totals.prev) / totals.prev : null;
  const autonomy = totals.conversations > 0 ? 1 - totals.escalated / totals.conversations : null;
  const positiveRate = totals.feedbackTotal > 0 ? totals.up / totals.feedbackTotal : null;

  /* Tabla de tenants */
  const tenantRows = useMemo(() => {
    return scopedOrgs.map((o) => {
      const stats = agentStats.filter((s) => s.item.org.org_id === o.org.org_id);
      const conversations = stats.reduce((acc, s) => acc + s.conversations, 0);
      const messages = stats.reduce((acc, s) => acc + s.messages, 0);
      const escalated = stats.reduce((acc, s) => acc + s.escalated, 0);
      const summary = summarizeOrg(o);
      return {
        o,
        conversations,
        messages,
        docsTotal: summary.docsTotal,
        docsIndexed: summary.docsIndexed,
        coverage: summary.coverage,
        skillsPublished: summary.skillsPublished,
        skillsTotal: summary.skillsTotal,
        flowsPublished: summary.flowsPublished,
        flowsTotal: summary.flowsTotal,
        health: tenantHealth(o, summary, escalated),
      };
    });
  }, [scopedOrgs, agentStats]);

  const filteredTenantRows = useMemo(() => {
    const q = tableQuery.trim().toLowerCase();
    if (!q) {
      return tenantRows;
    }
    return tenantRows.filter((row) =>
      [row.o.org.name, row.o.org.org_id, row.o.org.company_id, ...row.o.agents.map((a) => a.agent.name)].some((v) =>
        v.toLowerCase().includes(q)
      )
    );
  }, [tenantRows, tableQuery]);

  const topAgents = useMemo(
    () =>
      [...agentStats]
        .sort((a, b) => b.conversations - a.conversations || b.messages - a.messages || a.item.agent.name.localeCompare(b.item.agent.name))
        .slice(0, TOP_AGENTS),
    [agentStats]
  );

  /* Nombres legibles para la pista de auditoria y la tabla de telemetria por agente */
  const names = useMemo(() => buildNameIndex(allOrgs), [allOrgs]);
  const telemetryReady = telemetry !== null && telemetry.key === telemetryKey;

  /* ---------- Acciones ---------- */

  const exportCsv = () => {
    const header = [
      "organizacion",
      "org_id",
      "company_id",
      "rol",
      "agentes",
      `conversaciones_${rangeMeta.short}`,
      `mensajes_${rangeMeta.short}`,
      "docs_indexados",
      "docs_total",
      "skills_publicadas",
      "flows_publicados",
      "salud",
    ];
    const lines = filteredTenantRows.map((row) =>
      [
        row.o.org.name,
        row.o.org.org_id,
        row.o.org.company_id,
        row.o.org.role,
        row.o.agents.map((a) => a.agent.name).join(" | "),
        row.conversations,
        row.messages,
        row.docsIndexed,
        row.docsTotal,
        row.skillsPublished,
        row.flowsPublished,
        row.health.label,
      ]
        .map(csvCell)
        .join(",")
    );
    const csv = `﻿${[header.join(","), ...lines].join("\n")}\n`;
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const d = new Date();
    link.href = url;
    link.download = `tenants-${rangeMeta.short}-${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleCreated = (org: { org_id: string }) => {
    setCreateOpen(false);
    setTenant(org.org_id);
    void load(true);
  };

  /* ---------- Render ---------- */

  const dash = "--";
  const showSkeleton = loading && !orgs;
  const tenantCount = allOrgs.length;
  const scopeLabel = tenant === "all" ? "todas las organizaciones" : scopedOrgs[0]?.org.name ?? "la organización";
  const channelTotal = CHANNEL_ORDER.reduce((acc, key) => acc + totals.channelConv[key], 0);
  const bucketLabels =
    rangeMeta.key === "24h"
      ? [`${pad2(new Date(rangeStart).getHours())}:00`, "ahora"]
      : [dayLabel(rangeStart), "hoy"];
  const roleCounts = scopedOrgs.reduce<Record<string, number>>((acc, o) => {
    acc[o.org.role] = (acc[o.org.role] ?? 0) + 1;
    return acc;
  }, {});
  const companies = new Set(scopedOrgs.map((o) => o.org.company_id)).size;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface db-page" aria-busy={loading}>
          <div className="db-grid">
            {/* ---------- Encabezado ---------- */}
            <header className="db-header db-col-12" aria-label="Resumen general">
              <div className="db-header-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Consola multi-tenant ·{" "}
                  {showSkeleton ? "sincronizando" : `${tenantCount} ${tenantCount === 1 ? "organización" : "organizaciones"}`}
                </p>
                <h1>Dashboard general &amp; control multi‑tenant</h1>
                <p>
                  Actividad real de conversaciones, calidad percibida, estado del índice de conocimiento y catálogo
                  publicado de {tenant === "all" ? "tus organizaciones" : <strong>{scopeLabel}</strong>}.
                </p>
              </div>
              <div className="db-header-controls">
                <div className="db-tabs" role="group" aria-label="Rango de tiempo">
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
                <div className="db-header-actions">
                  <label className="db-select">
                    <i className="pi pi-building" aria-hidden="true" />
                    <span className="db-sr">Filtrar por organización</span>
                    <select value={tenant} onChange={(event) => setTenant(event.target.value)} disabled={showSkeleton}>
                      <option value="all">Todos los tenants ({tenantCount})</option>
                      {allOrgs.map((o) => (
                        <option key={o.org.org_id} value={o.org.org_id}>
                          {o.org.name}
                        </option>
                      ))}
                    </select>
                    <i className="pi pi-chevron-down db-select-caret" aria-hidden="true" />
                  </label>
                  <button
                    type="button"
                    className="ds-btn ds-btn--primary db-btn"
                    aria-haspopup="dialog"
                    onClick={() => setCreateOpen(true)}
                  >
                    <i className="pi pi-plus-circle" aria-hidden="true" />
                    Nuevo tenant / workspace
                  </button>
                </div>
              </div>
            </header>

            {error ? (
              <div className="ds-alert ds-alert--danger db-col-12" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudo actualizar el dashboard</strong>
                  <span>{error}</span>
                </div>
                <button type="button" className="ds-btn ds-btn--outline ds-btn--sm db-alert-action" onClick={() => void load(false)}>
                  <i className="pi pi-refresh" aria-hidden="true" /> Reintentar
                </button>
              </div>
            ) : null}

            {/* ---------- KPIs ---------- */}
            <article className="ds-metric-card db-kpi db-col-3" aria-label="Conversaciones en el rango">
              <div className="db-kpi-top">
                <p className="ds-label">Conversaciones · {rangeMeta.short}</p>
                {delta !== null ? (
                  <span className={`db-delta ${delta >= 0 ? "is-up" : "is-down"}`} title="Frente al periodo anterior de igual duración">
                    <i className={`pi ${delta >= 0 ? "pi-arrow-up-right" : "pi-arrow-down-right"}`} aria-hidden="true" />
                    {delta >= 0 ? "+" : ""}
                    {(delta * 100).toFixed(1)}%
                  </span>
                ) : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="db-kpi-value">
                    <strong>{nf.format(totals.conversations)}</strong>
                    <span>conversaciones</span>
                  </div>
                  <div className="db-kpi-split">
                    <span>
                      Abiertas: <b>{nf.format(totals.open)}</b>
                    </span>
                    <span className="db-dot-sep" aria-hidden="true" />
                    <span>
                      A humano: <b>{nf.format(totals.escalated)}</b>
                    </span>
                  </div>
                  <div className="db-kpi-foot">
                    <div className="db-spark-wrap">
                      <Sparkline values={totals.buckets} />
                      <div className="db-spark-axis" aria-hidden="true">
                        <span>{bucketLabels[0]}</span>
                        <span>{bucketLabels[1]}</span>
                      </div>
                    </div>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card db-kpi db-col-3" aria-label="Mensajes procesados">
              <div className="db-kpi-top">
                <p className="ds-label">Mensajes procesados</p>
                {!showSkeleton && autonomy !== null ? (
                  <span className="db-flag db-flag--ok">
                    <span className="ds-status-dot" aria-hidden="true" /> Autonomía {pct(autonomy)}
                  </span>
                ) : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="db-kpi-value">
                    <strong>{nf.format(totals.messages)}</strong>
                    <span>mensajes</span>
                  </div>
                  <dl className="db-cells">
                    {(["widget", "whatsapp", "api"] as ChannelKey[]).map((key) => (
                      <div key={key}>
                        <dt>{key === "widget" ? "Web" : CHANNELS[key].label}</dt>
                        <dd>{nf.format(totals.channelMsg[key])}</dd>
                      </div>
                    ))}
                  </dl>
                  <div className="db-kpi-foot db-kpi-foot--row">
                    <span>
                      <i className="pi pi-comments" aria-hidden="true" /> Promedio por conversación
                    </span>
                    <b className="ds-mono">{totals.conversations > 0 ? (totals.messages / totals.conversations).toFixed(1) : dash}</b>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card db-kpi db-kpi--violet db-col-3" aria-label="Tenants corporativos">
              <div className="db-kpi-top">
                <p className="ds-label">Tenants corporativos</p>
                {!showSkeleton ? <span className="ds-tag ds-tag--violet db-tag-plain">{companies} company_id</span> : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="db-kpi-value">
                    <strong>{scopedOrgs.length}</strong>
                    <span>{tenant === "all" ? (scopedOrgs.length === 1 ? "organización" : "organizaciones") : `de ${tenantCount} organizaciones`}</span>
                  </div>
                  <div className="db-kpi-split">
                    {Object.entries(roleCounts).map(([role, count], i) => (
                      <span key={role} className="db-split-item">
                        {i > 0 ? <span className="db-dot-sep" aria-hidden="true" /> : null}
                        Rol {role}: <b>{count}</b>
                      </span>
                    ))}
                  </div>
                  <div className="db-kpi-foot db-kpi-foot--row">
                    <div className="db-avatars" aria-label="Organizaciones">
                      {scopedOrgs.slice(0, 3).map((o, i) => (
                        <span key={o.org.org_id} className={`db-avatar db-avatar--${["cyan", "violet", "emerald"][i % 3]}`} title={o.org.name}>
                          {initials(o.org.name)}
                        </span>
                      ))}
                      {scopedOrgs.length > 3 ? <span className="db-avatar db-avatar--more">+{scopedOrgs.length - 3}</span> : null}
                    </div>
                    <span className="db-foot-note">
                      <i className="pi pi-shield" aria-hidden="true" /> Datos aislados por company_id
                    </span>
                  </div>
                </>
              )}
            </article>

            <article className="ds-metric-card db-kpi db-col-3" aria-label="Agentes desplegados">
              <div className="db-kpi-top">
                <p className="ds-label">Agentes desplegados</p>
                {!showSkeleton ? (
                  <span className="db-flag db-flag--ok">
                    <span className="ds-status-dot" aria-hidden="true" /> {totals.indexedAgents} indexados
                  </span>
                ) : null}
              </div>
              {showSkeleton ? (
                <KpiSkeleton />
              ) : (
                <>
                  <div className="db-kpi-value">
                    <strong>{scopedAgents.length}</strong>
                    <span>{scopedAgents.length === 1 ? "agente" : "agentes"}</span>
                  </div>
                  <div className="db-kpi-split">
                    <span>
                      Con actividad: <b>{totals.activeAgents}</b>
                    </span>
                    <span className="db-dot-sep" aria-hidden="true" />
                    <span>
                      Docs: <b>{nf.format(totals.docsTotal)}</b>
                    </span>
                  </div>
                  <div className="db-kpi-foot db-kpi-foot--row">
                    <span>
                      <i className="pi pi-bolt" aria-hidden="true" /> Skills publicadas <b className="ds-mono">{totals.skillsPublished}</b>
                    </span>
                    <span>
                      Flows <b className="ds-mono">{totals.flowsPublished}</b>
                    </span>
                  </div>
                </>
              )}
            </article>

            {!showSkeleton && (totals.truncated || totals.convFailed > 0) ? (
              <p className="db-note db-col-12">
                <i className="pi pi-info-circle" aria-hidden="true" />
                {totals.truncated
                  ? `Algunos agentes superan ${CONVERSATION_LIMIT} conversaciones: los conteos usan las ${CONVERSATION_LIMIT} más recientes por agente. `
                  : ""}
                {totals.convFailed > 0 ? `${totals.convFailed} agentes no devolvieron conversaciones.` : ""}
              </p>
            ) : null}

            {/* ---------- Rendimiento e inferencia (telemetria real por turno) ---------- */}
            <TelemetryPanel
              className="db-col-12"
              data={telemetryReady ? telemetry?.data ?? null : null}
              loading={!telemetryReady}
              error={telemetryReady ? telemetry?.error : undefined}
              rangeLabel={`${rangeMeta.label.toLowerCase()} · ${scopeLabel}`}
              agentNames={names}
              emptyHint={`Sin datos todavía en ${rangeMeta.label.toLowerCase()}: aparecerán al usar los agentes (widget, playground, API, WhatsApp o flujos).`}
            />

            {/* ---------- Tabla de tenants ---------- */}
            <section className="ds-panel db-panel db-col-12" aria-label="Distribución y salud de tenants">
              <header className="db-panel-head">
                <div>
                  <h2>
                    <i className="pi pi-building db-head-icon" aria-hidden="true" /> Distribución y salud de tenants
                  </h2>
                  <p className="ds-mono-muted">
                    Organizaciones, agentes asignados, actividad del rango e indexación del conocimiento.
                  </p>
                </div>
                <div className="db-panel-tools">
                  <label className="db-search">
                    <i className="pi pi-search" aria-hidden="true" />
                    <span className="db-sr">Filtrar tenants</span>
                    <input
                      type="search"
                      placeholder="Filtrar por tenant, ID o agente..."
                      value={tableQuery}
                      onChange={(event) => setTableQuery(event.target.value)}
                    />
                  </label>
                  <button
                    type="button"
                    className="ds-btn ds-btn--outline db-icon-btn"
                    onClick={exportCsv}
                    disabled={showSkeleton || filteredTenantRows.length === 0}
                    title="Exportar CSV"
                    aria-label="Exportar tabla de tenants a CSV"
                  >
                    <i className="pi pi-download" aria-hidden="true" />
                  </button>
                </div>
              </header>

              <div className="db-table-wrap">
                <table className="db-table">
                  <thead>
                    <tr>
                      <th scope="col">Organización / tenant</th>
                      <th scope="col">Rol</th>
                      <th scope="col">Agentes asignados</th>
                      <th scope="col">Actividad ({rangeMeta.short})</th>
                      <th scope="col">Indexación</th>
                      <th scope="col">Catálogo</th>
                      <th scope="col">Salud operativa</th>
                    </tr>
                  </thead>
                  <tbody>
                    {showSkeleton
                      ? [0, 1].map((key) => (
                          <tr key={key} aria-hidden="true">
                            {[0, 1, 2, 3, 4, 5, 6].map((c) => (
                              <td key={c}>
                                <span className="ds-skel ds-skel--line" />
                              </td>
                            ))}
                          </tr>
                        ))
                      : null}
                    {!showSkeleton && filteredTenantRows.length === 0 ? (
                      <tr>
                        <td colSpan={7}>
                          <div className="db-empty-inline">
                            <i className="pi pi-filter-slash" aria-hidden="true" />
                            {tableQuery ? `Ningún tenant coincide con "${tableQuery}".` : "No hay organizaciones para mostrar."}
                          </div>
                        </td>
                      </tr>
                    ) : null}
                    {!showSkeleton
                      ? filteredTenantRows.map((row, i) => {
                          const tone = ["cyan", "violet", "emerald"][i % 3];
                          const agents = row.o.agents;
                          return (
                            <tr key={row.o.org.org_id}>
                              <td>
                                <div className="db-org">
                                  <span className={`db-avatar db-avatar--lg db-avatar--${tone}`} aria-hidden="true">
                                    {initials(row.o.org.name)}
                                  </span>
                                  <div>
                                    <strong>{row.o.org.name}</strong>
                                    <span className="ds-mono-muted" title={row.o.org.org_id}>
                                      ID: {shortId(row.o.org.org_id)} · {row.o.org.company_id}
                                    </span>
                                  </div>
                                </div>
                              </td>
                              <td>
                                <span className="ds-tag ds-tag--violet">
                                  <i className="pi pi-key" aria-hidden="true" /> {row.o.org.role}
                                </span>
                              </td>
                              <td>
                                {agents.length === 0 ? (
                                  <span className="ds-mono-muted">{row.o.agentsError ? "No disponible" : "Sin agentes"}</span>
                                ) : (
                                  <div className="db-chips">
                                    {agents.slice(0, 2).map((a) => (
                                      <Link
                                        key={a.agent.agent_id}
                                        className="db-chip"
                                        href={`/agents/${a.agent.agent_id}/metrics?company_id=${encodeURIComponent(a.agent.company_id)}`}
                                        title={a.agent.name}
                                      >
                                        {a.agent.name}
                                      </Link>
                                    ))}
                                    {agents.length > 2 ? <span className="db-chip-more">+{agents.length - 2}</span> : null}
                                  </div>
                                )}
                              </td>
                              <td>
                                <div className="db-usage">
                                  <strong>{nf.format(row.conversations)} conv.</strong>
                                  <span className="ds-mono-muted">{nf.format(row.messages)} mensajes</span>
                                </div>
                              </td>
                              <td>
                                <div className="db-meter">
                                  <div className="db-meter-head">
                                    <strong>{row.coverage === null ? dash : `${Math.round(row.coverage * 100)}%`}</strong>
                                    <span className="ds-mono-muted">
                                      {row.docsIndexed}/{row.docsTotal} docs
                                    </span>
                                  </div>
                                  <div className="db-track">
                                    <span
                                      className={`db-track-fill db-fill--${tone}`}
                                      style={{ width: `${(row.coverage ?? 0) * 100}%` }}
                                    />
                                  </div>
                                </div>
                              </td>
                              <td>
                                <div className="db-usage">
                                  <span>
                                    Skills <b>{row.skillsTotal === null ? dash : `${row.skillsPublished}/${row.skillsTotal}`}</b>
                                  </span>
                                  <span>
                                    Flows <b>{row.flowsTotal === null ? dash : `${row.flowsPublished}/${row.flowsTotal}`}</b>
                                  </span>
                                </div>
                              </td>
                              <td>
                                <span className={`ds-status ds-status--${row.health.tone}`} title={row.health.hint}>
                                  <span className="ds-status-dot" aria-hidden="true" />
                                  {row.health.label}
                                </span>
                              </td>
                            </tr>
                          );
                        })
                      : null}
                  </tbody>
                </table>
              </div>
            </section>

            {/* ---------- Top agentes ---------- */}
            <section className="ds-panel db-panel db-col-7" aria-label="Top agentes por actividad y calidad">
              <header className="db-panel-head db-panel-head--inline">
                <h2>
                  <i className="pi pi-microchip-ai db-head-icon" aria-hidden="true" /> Top agentes por actividad y calidad
                </h2>
                <span className="ds-mono-muted">Ranking por conversaciones · {rangeMeta.short}</span>
              </header>

              {showSkeleton ? (
                <div className="db-rank">
                  {[0, 1, 2].map((key) => (
                    <div key={key} className="db-rank-row" aria-hidden="true">
                      <span className="ds-skel ds-skel--avatar" />
                      <span className="ds-skel ds-skel--line" />
                    </div>
                  ))}
                </div>
              ) : topAgents.length === 0 ? (
                <div className="db-empty-inline">
                  <i className="pi pi-microchip-ai" aria-hidden="true" />
                  <span>No hay agentes en {scopeLabel}.</span>
                  <Link href="/agents/new" className="ds-btn ds-btn--outline ds-btn--sm">
                    Crear agente
                  </Link>
                </div>
              ) : (
                <ol className="db-rank">
                  {topAgents.map((s, i) => {
                    const tone = ["cyan", "violet", "emerald"][i % 3];
                    const fbRate = s.feedback && s.feedback.feedback_total > 0 ? s.feedback.positive_rate : null;
                    return (
                      <li key={s.item.agent.agent_id} className="db-rank-row">
                        <span className={`db-avatar db-avatar--lg db-avatar--${tone}`} aria-hidden="true">
                          {initials(s.item.agent.name)}
                        </span>
                        <div className="db-rank-id">
                          <div className="db-rank-name">
                            <Link
                              href={`/agents/${s.item.agent.agent_id}/metrics?company_id=${encodeURIComponent(s.item.agent.company_id)}`}
                            >
                              {s.item.agent.name}
                            </Link>
                            <span className={`db-pill db-pill--${tone}`}>{s.item.org.name}</span>
                          </div>
                          <span className="ds-mono-muted">
                            RAG {s.item.agent.rag_backend} · {generationLabel(s.item.agent)}
                          </span>
                        </div>
                        <dl className="db-rank-stats">
                          <div>
                            <dt>Conversaciones</dt>
                            <dd>{nf.format(s.conversations)}</dd>
                          </div>
                          <div>
                            <dt>Mensajes</dt>
                            <dd>{nf.format(s.messages)}</dd>
                          </div>
                          <div>
                            <dt>Feedback +</dt>
                            <dd>{feedbackReady ? pct(fbRate) : dash}</dd>
                          </div>
                          <div>
                            <dt>Autonomía</dt>
                            <dd className={s.autonomy !== null ? "db-text--emerald" : undefined}>{pct(s.autonomy)}</dd>
                          </div>
                        </dl>
                      </li>
                    );
                  })}
                </ol>
              )}

              {!showSkeleton && topAgents.length > 0 ? (
                <div className="db-activity" aria-label="Conversaciones iniciadas por intervalo">
                  <div className="db-activity-head">
                    <span className="ds-label">Conversaciones por {rangeMeta.key === "24h" ? "hora" : "día"}</span>
                    <span className="ds-mono-muted">
                      pico {nf.format(Math.max(...totals.buckets, 0))}
                    </span>
                  </div>
                  <div className="db-activity-bars">
                    {totals.buckets.map((value, i) => (
                      <span
                        key={i}
                        className={value > 0 ? "has-value" : undefined}
                        style={{ height: `${(value / Math.max(...totals.buckets, 1)) * 100}%` }}
                        title={`${value} conversaciones`}
                      />
                    ))}
                  </div>
                  <div className="db-spark-axis" aria-hidden="true">
                    <span>{bucketLabels[0]}</span>
                    <span>{bucketLabels[1]}</span>
                  </div>
                </div>
              ) : null}

              <footer className="db-panel-foot">
                <span>
                  Tasa de escalado a humano global:{" "}
                  <b>{totals.conversations > 0 ? pct(totals.escalated / totals.conversations) : dash}</b>
                </span>
                <Link href="/agents" className="db-link">
                  Ver directorio de {scopedAgents.length} {scopedAgents.length === 1 ? "agente" : "agentes"}
                  <i className="pi pi-external-link" aria-hidden="true" />
                </Link>
              </footer>
            </section>

            {/* ---------- Columna derecha ---------- */}
            <div className="db-col-5 db-stack">
              <section className="ds-panel db-panel" aria-label="Mix de canales y motores">
                <header className="db-panel-head db-panel-head--inline">
                  <h2>
                    <i className="pi pi-sitemap db-head-icon" aria-hidden="true" /> Mix de canales e inferencia
                  </h2>
                  <span className="ds-mono-muted">{rangeMeta.short}</span>
                </header>
                {showSkeleton ? (
                  <span className="ds-skel ds-skel--line" />
                ) : channelTotal === 0 ? (
                  <div className="db-empty-inline">
                    <i className="pi pi-chart-bar" aria-hidden="true" />
                    <span>Sin conversaciones en este rango.</span>
                  </div>
                ) : (
                  <>
                    <div className="db-stack-bar" role="img" aria-label="Distribución de conversaciones por canal">
                      {CHANNEL_ORDER.filter((key) => totals.channelConv[key] > 0).map((key) => (
                        <span
                          key={key}
                          className={`db-fill--${CHANNELS[key].tone}`}
                          style={{ width: `${(totals.channelConv[key] / channelTotal) * 100}%` }}
                          title={`${CHANNELS[key].label}: ${totals.channelConv[key]}`}
                        />
                      ))}
                    </div>
                    <ul className="db-legend">
                      {CHANNEL_ORDER.filter((key) => key !== "otros" || totals.channelConv.otros > 0).map((key) => (
                        <li key={key}>
                          <span className={`db-swatch db-fill--${CHANNELS[key].tone}`} aria-hidden="true" />
                          {CHANNELS[key].label}
                          <b>
                            {Math.round((totals.channelConv[key] / channelTotal) * 100)}%
                            <small> ({nf.format(totals.channelConv[key])})</small>
                          </b>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
                {!showSkeleton && telemetryReady && telemetry?.data && telemetry.data.count > 0 ? (
                  <p className="ds-mono-muted db-usage-real">
                    Uso real {rangeMeta.short}: {nf.format(telemetry.data.llm_turns)} turnos con LLM ·{" "}
                    {nf.format(telemetry.data.extractive_turns)} sin LLM (extractivo)
                  </p>
                ) : null}
                {!showSkeleton && totals.engines.length > 0 ? (
                  <div className="db-engines">
                    <span className="ds-label">Motor de generación configurado</span>
                    <ul>
                      {totals.engines.map(([label, count]) => (
                        <li key={label}>
                          <span>{label}</span>
                          <b className="ds-mono">
                            {count} {count === 1 ? "agente" : "agentes"}
                          </b>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </section>

              <section className="ds-panel db-panel" aria-label="Resiliencia y calidad RAG">
                <header className="db-panel-head db-panel-head--inline">
                  <h2>
                    <i className="pi pi-verified db-head-icon db-text--emerald" aria-hidden="true" /> Resiliencia &amp; calidad RAG
                  </h2>
                  {!showSkeleton ? (
                    <span className={`ds-status ds-status--${totals.docsFailed > 0 ? "danger" : "ok"}`}>
                      <span className="ds-status-dot" aria-hidden="true" />
                      {totals.docsFailed > 0 ? "Con errores" : "Índice sano"}
                    </span>
                  ) : null}
                </header>
                <div className="db-tiles">
                  <div className="db-tile">
                    <span className="ds-label">Feedback positivo</span>
                    <strong className="db-text--emerald">{feedbackReady ? pct(positiveRate) : dash}</strong>
                    <small>
                      {!feedbackReady
                        ? "Cargando valoraciones..."
                        : totals.feedbackTotal > 0
                          ? `${totals.up} de ${totals.feedbackTotal} valoraciones · ${rangeMeta.short}`
                          : `Sin valoraciones · ${rangeMeta.short}`}
                    </small>
                  </div>
                  <div className="db-tile">
                    <span className="ds-label">Documentos indexados</span>
                    <strong>
                      {showSkeleton ? dash : totals.docsIndexed}
                      <em> / {showSkeleton ? dash : totals.docsTotal}</em>
                    </strong>
                    <small className={totals.docsFailed > 0 ? "db-text--rose" : "db-text--emerald"}>
                      {totals.docsFailed > 0 ? `${totals.docsFailed} con error de indexación` : "0 fallidos"}
                    </small>
                  </div>
                </div>
                <footer className="db-panel-foot">
                  <span>
                    <i className="pi pi-user" aria-hidden="true" /> {nf.format(totals.escalated)} escalados a humano · {rangeMeta.short}
                  </span>
                  <span className="db-text--cyan ds-mono">
                    {totals.ragBackends.length > 0 ? `RAG ${totals.ragBackends.join(" / ")}` : ""}
                  </span>
                </footer>
              </section>
            </div>

            {/* ---------- Pista de auditoria real (GET /audit, cadena SHA-256) ---------- */}
            <AuditTrail
              className="db-col-12"
              orgId={tenant === "all" ? null : tenant}
              names={names}
              pollMs={POLL_MS}
              defaultWindow="7d"
              title="Streaming de eventos & auditoría"
              subtitle={`Acciones firmadas en el gateway para ${scopeLabel}: sesión, agentes, documentos, índice, skills, flujos y operadores.`}
              onAuthError={handleAuthFailure}
            />
          </div>

          {createOpen ? <CreateTenantDialog onClose={() => setCreateOpen(false)} onCreated={handleCreated} /> : null}
        </main>
      </div>
    </div>
  );
}
