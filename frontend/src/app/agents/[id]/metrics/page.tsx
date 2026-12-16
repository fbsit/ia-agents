"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { type CSSProperties, useEffect, useMemo, useState } from "react";
import {
  AgentDetailHeader,
  formatShortDate,
  isWhatsAppLive,
  isWidgetLive,
  loadAgentOverview,
  type AgentOverview,
} from "@/components/agent-detail-header";
import { agentModuleHref } from "@/components/agent-module-tabs";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { TelemetryPanel } from "@/components/telemetry-panel";
import { getAgentTelemetry, type TelemetrySummaryPayload } from "@/lib/observability-api";
import {
  getAgentDocuments,
  getAgentFeedbackSummary,
  getAgentSetupStatus,
  getConversationMessages,
  type AgentDocumentPayload,
  type AgentFeedbackSummaryPayload,
  type AgentSetupStatusPayload,
  type ConversationMessagePayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";

/* ---------- Constantes ---------- */

const FEEDBACK_DAYS = 30;
/** Conversaciones mas recientes de las que se leen mensajes para analizar intenciones. */
const INTENT_SAMPLE_SIZE = 20;

type RangeKey = "12h" | "24h" | "7d" | "30d";

const RANGES: Array<{ key: RangeKey; label: string; buckets: number; bucketMs: number; caption: string }> = [
  { key: "12h", label: "12h", buckets: 12, bucketMs: 3_600_000, caption: "últimas 12 horas, por hora" },
  { key: "24h", label: "24h", buckets: 24, bucketMs: 3_600_000, caption: "últimas 24 horas, por hora" },
  { key: "7d", label: "7d", buckets: 7, bucketMs: 86_400_000, caption: "últimos 7 días, por día" },
  { key: "30d", label: "30d", buckets: 30, bucketMs: 86_400_000, caption: "últimos 30 días, por día" },
];

type ChannelKey = "widget" | "whatsapp" | "api" | "otros";

const CHANNEL_META: Record<ChannelKey, { label: string; tone: string }> = {
  widget: { label: "Web widget", tone: "cyan" },
  whatsapp: { label: "WhatsApp", tone: "emerald" },
  api: { label: "API", tone: "violet" },
  otros: { label: "Otros", tone: "slate" },
};

const CHANNEL_ORDER: ChannelKey[] = ["widget", "whatsapp", "api", "otros"];

function channelKey(raw: string | null | undefined): ChannelKey {
  const value = (raw ?? "").toLowerCase();
  if (value === "widget" || value === "web" || value.includes("widget")) {
    return "widget";
  }
  if (value.includes("whatsapp")) {
    return "whatsapp";
  }
  if (value === "api") {
    return "api";
  }
  return "otros";
}

function intentLabel(raw: string): string {
  const value = raw.trim();
  if (!value || value.toLowerCase() === "unknown") {
    return "Sin clasificar";
  }
  return value.replace(/[_-]+/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function fileIcon(filename: string): string {
  const ext = filename.split(".").pop()?.toLowerCase() ?? "";
  if (ext === "pdf") {
    return "pi pi-file-pdf";
  }
  if (ext === "doc" || ext === "docx") {
    return "pi pi-file-word";
  }
  if (ext === "xls" || ext === "xlsx" || ext === "csv") {
    return "pi pi-file-excel";
  }
  if (ext === "md" || ext === "json" || ext === "html") {
    return "pi pi-code";
  }
  return "pi pi-file";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const DOC_STATUS: Record<AgentDocumentPayload["status"], { tone: string; label: string }> = {
  indexed: { tone: "ok", label: "Indexado" },
  uploaded: { tone: "warn", label: "Pendiente" },
  failed: { tone: "danger", label: "Error" },
};

const nf = new Intl.NumberFormat("es-CL");

/* ---------- Piezas visuales ---------- */

function ProgressRing({ value, size = 48, stroke = 4, tone = "cyan", label }: {
  value: number;
  size?: number;
  stroke?: number;
  tone?: "cyan" | "violet";
  label: string;
}) {
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  return (
    <svg className={`ds-ring ds-ring--${tone}`} width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label}>
      <circle className="ds-ring-track" cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} fill="none" />
      <circle
        className="ds-ring-value"
        cx={size / 2}
        cy={size / 2}
        r={radius}
        strokeWidth={stroke}
        fill="none"
        strokeLinecap="round"
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - safe / 100)}
        transform={`rotate(-90 ${size / 2} ${size / 2})`}
      />
    </svg>
  );
}

function MiniBars({ values }: { values: number[] }) {
  const max = Math.max(...values, 1);
  return (
    <div className="am-minibars" aria-hidden="true">
      {values.map((v, i) => (
        <span
          key={i}
          className={v === max && v > 0 ? "is-peak" : undefined}
          style={{ height: `${Math.max(8, (v / max) * 100)}%` }}
        />
      ))}
    </div>
  );
}

function Stars({ value }: { value: number }) {
  return (
    <span className="am-stars" role="img" aria-label={`${value.toFixed(1)} de 5 estrellas`}>
      {[0, 1, 2, 3, 4].map((i) => {
        const fill = Math.max(0, Math.min(1, value - i));
        const icon = fill >= 0.75 ? "pi-star-fill" : fill >= 0.25 ? "pi-star-half-fill" : "pi-star";
        return <i key={i} className={`pi ${icon}`} aria-hidden="true" />;
      })}
    </span>
  );
}

/* ---------- Pagina ---------- */

export default function AgentMetricsPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;

  const [setup, setSetup] = useState<AgentSetupStatusPayload | null>(null);
  const [feedback, setFeedback] = useState<AgentFeedbackSummaryPayload | null>(null);
  const [overview, setOverview] = useState<AgentOverview>({
    agent: null,
    widget: null,
    whatsapp: null,
    conversations: null,
    loading: true,
  });
  const [documents, setDocuments] = useState<AgentDocumentPayload[] | null>(null);
  const [sampleMessages, setSampleMessages] = useState<ConversationMessagePayload[][] | null>(null);
  const [now, setNow] = useState(0);
  const [range, setRange] = useState<RangeKey>("24h");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [telemetry, setTelemetry] = useState<{ key: string; data: TelemetrySummaryPayload | null; error: string } | null>(null);

  useEffect(() => {
    const load = async () => {
      const session = readSession();
      if (!session) {
        window.location.assign("/");
        return;
      }

      setLoading(true);
      try {
        const [setupData, feedbackData, overviewData, documentsRes] = await Promise.all([
          getAgentSetupStatus(session.accessToken, params.id, { companyId }),
          getAgentFeedbackSummary(session.accessToken, params.id, { companyId, days: FEEDBACK_DAYS }),
          loadAgentOverview(session.accessToken, params.id, { companyId, orgId }),
          getAgentDocuments(session.accessToken, params.id, { companyId }).then(
            (rows) => rows,
            () => null
          ),
        ]);
        setSetup(setupData);
        setFeedback(feedbackData);
        setOverview({ ...overviewData, loading: false });
        setDocuments(documentsRes);
        setNow(Date.now());

        // Mensajes de las conversaciones mas recientes (en paralelo y acotado) para leer intent_label.
        const latest = [...(overviewData.conversations ?? [])]
          .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
          .slice(0, INTENT_SAMPLE_SIZE);
        const messages = await Promise.allSettled(
          latest.map((row) => getConversationMessages(session.accessToken, params.id, row.session_id, { companyId }))
        );
        setSampleMessages(messages.flatMap((res) => (res.status === "fulfilled" ? [res.value] : [])));
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudieron cargar metricas";
        if (isAuthSessionError(message)) {
          clearSession();
          window.location.assign("/");
          return;
        }
        setError(message);
      } finally {
        setLoading(false);
      }
    };

    void load();
  }, [params.id, companyId, orgId]);

  const rangeMeta = RANGES.find((item) => item.key === range) ?? RANGES[1];

  /* Telemetria real del agente en el mismo rango del grafico (latencia, errores, tokens, modelos). */
  const telemetryKey = now ? `${params.id}|${range}|${now}` : "";
  useEffect(() => {
    const session = readSession();
    if (!session || !telemetryKey) {
      return;
    }
    let cancelled = false;
    const meta = RANGES.find((item) => item.key === range) ?? RANGES[1];
    const to = Date.now();
    getAgentTelemetry(session.accessToken, params.id, { companyId, orgId }, { from: to - meta.buckets * meta.bucketMs, to, buckets: meta.buckets }).then(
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
  }, [telemetryKey, params.id, companyId, orgId, range]);
  const telemetryReady = telemetry !== null && telemetry.key === telemetryKey;
  const conversations = useMemo(() => overview.conversations ?? [], [overview.conversations]);

  /* Serie temporal: mensajes por canal, agrupados por inicio de conversacion. */
  const timeline = useMemo(() => {
    const { buckets, bucketMs } = rangeMeta;
    // Alinea el ultimo bucket a la hora/dia en curso.
    const alignedEnd = bucketMs === 3_600_000
      ? Math.floor(now / bucketMs) * bucketMs + bucketMs
      : (() => {
          const d = new Date(now);
          d.setHours(24, 0, 0, 0);
          return d.getTime();
        })();
    const start = alignedEnd - buckets * bucketMs;
    const rows = Array.from({ length: buckets }, (_, i) => ({
      start: start + i * bucketMs,
      total: 0,
      conversations: 0,
      byChannel: { widget: 0, whatsapp: 0, api: 0, otros: 0 } as Record<ChannelKey, number>,
    }));
    const channelTotals: Record<ChannelKey, { messages: number; conversations: number }> = {
      widget: { messages: 0, conversations: 0 },
      whatsapp: { messages: 0, conversations: 0 },
      api: { messages: 0, conversations: 0 },
      otros: { messages: 0, conversations: 0 },
    };
    let totalMessages = 0;
    let totalConversations = 0;
    for (const row of conversations) {
      const ts = Date.parse(row.started_at);
      if (!Number.isFinite(ts) || ts < start || ts >= alignedEnd) {
        continue;
      }
      const idx = Math.floor((ts - start) / bucketMs);
      const key = channelKey(row.channel);
      rows[idx].total += row.message_count;
      rows[idx].conversations += 1;
      rows[idx].byChannel[key] += row.message_count;
      channelTotals[key].messages += row.message_count;
      channelTotals[key].conversations += 1;
      totalMessages += row.message_count;
      totalConversations += 1;
    }
    const peakIndex = rows.reduce((best, row, i) => (row.total > rows[best].total ? i : best), 0);
    return { rows, channelTotals, totalMessages, totalConversations, peakIndex };
  }, [conversations, now, rangeMeta]);

  const allChannelCounts = useMemo(() => {
    const counts: Record<ChannelKey, number> = { widget: 0, whatsapp: 0, api: 0, otros: 0 };
    for (const row of conversations) {
      counts[channelKey(row.channel)] += 1;
    }
    return counts;
  }, [conversations]);

  /* Intenciones: intent_label real de las respuestas del agente en la muestra. */
  const intents = useMemo(() => {
    if (!sampleMessages) {
      return null;
    }
    const map = new Map<string, { responses: number; sessions: number }>();
    let responses = 0;
    for (const thread of sampleMessages) {
      const seen = new Set<string>();
      for (const msg of thread) {
        if (msg.intent_label === null || msg.intent_label === undefined) {
          continue;
        }
        const label = intentLabel(msg.intent_label);
        const entry = map.get(label) ?? { responses: 0, sessions: 0 };
        entry.responses += 1;
        if (!seen.has(label)) {
          entry.sessions += 1;
          seen.add(label);
        }
        map.set(label, entry);
        responses += 1;
      }
    }
    const rows = [...map.entries()]
      .map(([label, value]) => ({ label, ...value, pct: responses ? value.responses / responses : 0 }))
      .sort((a, b) => b.responses - a.responses);
    return { rows, responses, sampled: sampleMessages.length };
  }, [sampleMessages]);

  const feedbackTotal = feedback?.feedback_total ?? 0;
  const positiveRate = feedback?.positive_rate ?? 0;
  const stars = Math.round(positiveRate * 5 * 10) / 10;
  const widgetLive = isWidgetLive(overview.widget);
  const whatsappLive = isWhatsAppLive(overview.whatsapp);
  const activeChannels = Number(widgetLive) + Number(whatsappLive);
  const docsIndexed = setup?.documents_indexed ?? 0;
  const docsTotal = setup?.documents_total ?? 0;
  const docsPct = docsTotal > 0 ? Math.round((docsIndexed / docsTotal) * 100) : 0;
  const nextStep = setup?.steps.find((step) => !step.ready);
  const query = { companyId, orgId };
  const dash = "--";

  const chartMax = Math.max(...timeline.rows.map((row) => row.total), 1);
  const peak = timeline.rows[timeline.peakIndex];
  // Ancla la etiqueta del pico para que no se salga del panel en los extremos.
  const peakPct = ((timeline.peakIndex + 0.5) / timeline.rows.length) * 100;
  const peakStyle: CSSProperties =
    peakPct > 75
      ? { right: `${Math.max(0, 100 - peakPct - 1)}%`, transform: "none" }
      : peakPct < 25
        ? { left: `${Math.max(0, peakPct - 1)}%`, transform: "none" }
        : { left: `${peakPct}%` };
  const labelEvery = Math.max(1, Math.ceil(timeline.rows.length / 6));
  const bucketLabel = (ts: number) => {
    // Hora local: sin la hora del navegador (now = 0 en el render del servidor, que corre en UTC) no se pinta,
    // o el texto del servidor y el del navegador difieren y React falla al hidratar (#418).
    if (!now) {
      return "";
    }
    const d = new Date(ts);
    return rangeMeta.bucketMs === 3_600_000
      ? `${String(d.getHours()).padStart(2, "0")}:00`
      : `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}`;
  };
  const otherChannels = CHANNEL_ORDER.filter((key) => key !== "widget" && key !== "whatsapp" && allChannelCounts[key] > 0);

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface am-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} orgId={orgId} active="metrics" overview={overview} />

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudieron cargar las métricas</strong>
                  <span>{error}</span>
                </div>
              </div>
            ) : null}

            {/* KPIs */}
            <section className="ds-metric-grid am-kpis" aria-label="Indicadores del agente">
              <article className="ds-metric-card">
                <div className="am-kpi-top">
                  <p className="ds-label">Conversaciones · {rangeMeta.label}</p>
                  <span className="ds-mono-muted">{nf.format(timeline.totalMessages)} msjs</span>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value">{loading ? dash : nf.format(timeline.totalConversations)}</h3>
                  {!loading ? <MiniBars values={timeline.rows.map((row) => row.conversations)} /> : null}
                </div>
                <small>
                  {loading ? "Cargando…" : `${nf.format(conversations.length)} registradas en total`}
                </small>
              </article>

              <article className="ds-metric-card">
                <div className="am-kpi-top">
                  <p className="ds-label">Feedback positivo</p>
                  <span className="ds-tag ds-tag--violet">{FEEDBACK_DAYS}d</span>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value am-value--emerald">
                    {loading || feedbackTotal === 0 ? dash : `${(positiveRate * 100).toFixed(1)}%`}
                  </h3>
                  <span className="ds-mono-muted">{feedbackTotal > 0 ? `${nf.format(feedbackTotal)} valoraciones` : "Sin valoraciones"}</span>
                </div>
                <div
                  className="am-split"
                  role="img"
                  aria-label={`${feedback?.thumbs_up ?? 0} positivos, ${feedback?.thumbs_down ?? 0} negativos`}
                >
                  <span className="am-split-up" style={{ width: `${feedbackTotal ? ((feedback?.thumbs_up ?? 0) / feedbackTotal) * 100 : 0}%` }} />
                  <span className="am-split-down" style={{ width: `${feedbackTotal ? ((feedback?.thumbs_down ?? 0) / feedbackTotal) * 100 : 0}%` }} />
                </div>
                <div className="am-split-legend ds-mono-muted">
                  <span>
                    <i className="pi pi-thumbs-up" aria-hidden="true" /> {feedback?.thumbs_up ?? 0}
                  </span>
                  <span>
                    <i className="pi pi-thumbs-down" aria-hidden="true" /> {feedback?.thumbs_down ?? 0}
                  </span>
                </div>
              </article>

              <article className="ds-metric-card">
                <div className="am-kpi-top">
                  <p className="ds-label">Documentos indexados</p>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value">
                    {loading ? dash : docsIndexed}
                    <span className="am-value-unit"> / {loading ? dash : docsTotal}</span>
                  </h3>
                  {!loading ? <ProgressRing value={docsPct} tone="violet" label={`Cobertura de indexación ${docsPct}%`} /> : null}
                </div>
                <small>{loading ? "Cargando…" : `${docsPct}% de la base de conocimiento indexada`}</small>
              </article>

              <article className="ds-metric-card">
                <div className="am-kpi-top">
                  <p className="ds-label">Progreso de setup</p>
                  {setup ? (
                    <span className={`ds-status ds-status--${setup.ready_to_publish ? "ok" : "warn"}`}>
                      <span className="ds-status-dot" aria-hidden="true" />
                      {setup.ready_to_publish ? "Publicable" : "En curso"}
                    </span>
                  ) : null}
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value am-value--cyan">{loading ? dash : `${setup?.progress_percent ?? 0}%`}</h3>
                  {!loading ? <ProgressRing value={setup?.progress_percent ?? 0} label={`Setup ${setup?.progress_percent ?? 0}%`} /> : null}
                </div>
                <small>
                  {loading
                    ? "Cargando…"
                    : nextStep
                      ? `Siguiente paso: ${nextStep.label}`
                      : `${setup?.test_messages ?? 0} mensajes de prueba registrados`}
                </small>
              </article>
            </section>

            <section className="am-layout">
              <div className="am-col">
                {/* Rendimiento e inferencia: telemetria real por turno */}
                <TelemetryPanel
                  className="tl-panel--narrow"
                  data={telemetryReady ? telemetry?.data ?? null : null}
                  loading={!telemetryReady}
                  error={telemetryReady ? telemetry?.error : undefined}
                  rangeLabel={rangeMeta.caption}
                  emptyHint={`Sin datos todavía en ${rangeMeta.caption.split(",")[0]}: aparecerán al usar el agente (widget, playground, API, WhatsApp o flujos).`}
                />

                {/* Flujo de interacciones */}
                <section className="ds-panel am-panel" aria-label="Flujo de interacciones">
                  <header className="am-panel-head">
                    <div>
                      <h2>Flujo de interacciones</h2>
                      <p className="ds-mono-muted">Mensajes por canal · {rangeMeta.caption}</p>
                    </div>
                    <div className="am-range" role="group" aria-label="Rango de tiempo">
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
                  </header>

                  <div className="am-chart">
                    {!loading && timeline.totalMessages === 0 ? (
                      <div className="am-chart-empty">
                        <i className="pi pi-chart-bar" aria-hidden="true" />
                        <span>Sin conversaciones iniciadas en este rango.</span>
                      </div>
                    ) : null}
                    {!loading && timeline.totalMessages > 0 ? (
                      <span
                        className="am-chart-peak"
                        style={peakStyle}
                      >
                        <span className="am-chart-peak-dot" aria-hidden="true" />
                        Pico: {nf.format(peak.total)} msjs ({bucketLabel(peak.start)})
                      </span>
                    ) : null}
                    <svg
                      className="am-chart-svg"
                      viewBox={`0 0 ${timeline.rows.length * 10} 100`}
                      preserveAspectRatio="none"
                      role="img"
                      aria-label={`Mensajes por canal, ${rangeMeta.caption}`}
                    >
                      {[25, 50, 75].map((y) => (
                        <line key={y} x1="0" x2={timeline.rows.length * 10} y1={y} y2={y} className="am-chart-grid" />
                      ))}
                      {timeline.rows.map((row, i) => {
                        let offset = 100;
                        return (
                          <g key={row.start}>
                            <rect x={i * 10 + 1.5} y={0} width={7} height={100} className="am-chart-slot" />
                            {CHANNEL_ORDER.map((key) => {
                              const value = row.byChannel[key];
                              if (!value) {
                                return null;
                              }
                              const h = (value / chartMax) * 86;
                              offset -= h;
                              return (
                                <rect
                                  key={key}
                                  x={i * 10 + 1.5}
                                  y={offset}
                                  width={7}
                                  height={h}
                                  className={`am-bar am-bar--${CHANNEL_META[key].tone}`}
                                >
                                  <title>{`${bucketLabel(row.start)} · ${CHANNEL_META[key].label}: ${value} mensajes`}</title>
                                </rect>
                              );
                            })}
                          </g>
                        );
                      })}
                    </svg>
                  </div>
                  <div className="am-chart-axis" aria-hidden="true">
                    {timeline.rows.map((row, i) => (
                      <span key={row.start}>{i % labelEvery === 0 || i === timeline.rows.length - 1 ? bucketLabel(row.start) : ""}</span>
                    ))}
                  </div>

                  <footer className="am-chart-legend">
                    <ul>
                      {CHANNEL_ORDER.filter((key) => key !== "otros" || timeline.channelTotals.otros.messages > 0).map((key) => (
                        <li key={key}>
                          <span className={`am-swatch am-swatch--${CHANNEL_META[key].tone}`} aria-hidden="true" />
                          {CHANNEL_META[key].label}
                          <strong className="ds-mono">{nf.format(timeline.channelTotals[key].messages)}</strong>
                        </li>
                      ))}
                    </ul>
                    <p className="ds-mono-muted">
                      Total del periodo: <strong>{nf.format(timeline.totalMessages)} msjs</strong> ·{" "}
                      {nf.format(timeline.totalConversations)} conv.
                    </p>
                  </footer>
                </section>

                {/* Intenciones */}
                <section className="ds-panel am-panel" aria-label="Distribución de intenciones de usuario">
                  <header className="am-panel-head">
                    <div>
                      <h2>Distribución de intenciones de usuario</h2>
                      <p className="ds-mono-muted">
                        {intents
                          ? `intent_label del motor · últimas ${intents.sampled} conversaciones (${intents.responses} respuestas)`
                          : "Clasificación registrada por el motor en cada respuesta"}
                      </p>
                    </div>
                    {intents && intents.rows.length > 0 ? (
                      <span className="ds-tag am-tag-muted">
                        {intents.rows.length} {intents.rows.length === 1 ? "categoría" : "categorías"}
                      </span>
                    ) : null}
                  </header>

                  {loading || !intents ? (
                    <div className="am-list">
                      {[0, 1].map((key) => (
                        <div key={key} className="am-intent" aria-hidden="true">
                          <span className="ds-skel ds-skel--title" />
                          <span className="ds-skel ds-skel--line" />
                        </div>
                      ))}
                    </div>
                  ) : intents.rows.length === 0 ? (
                    <div className="am-empty-inline">
                      <i className="pi pi-sitemap" aria-hidden="true" />
                      <span>Aún no hay respuestas con intención registrada.</span>
                    </div>
                  ) : (
                    <ol className="am-list">
                      {intents.rows.map((row, i) => {
                        const tone = ["cyan", "violet", "emerald", "slate"][Math.min(i, 3)];
                        return (
                          <li key={row.label} className="am-intent">
                            <div className="am-intent-head">
                              <h3>
                                <span className={`am-intent-idx am-text--${tone}`}>{String(i + 1).padStart(2, "0")}.</span> {row.label}
                              </h3>
                              <span className="ds-mono">
                                {nf.format(row.responses)} resp <strong className={`am-text--${tone}`}>{Math.round(row.pct * 100)}%</strong>
                              </span>
                            </div>
                            <div className="am-track">
                              <span className={`am-track-fill am-bar-bg--${tone}`} style={{ width: `${row.pct * 100}%` }} />
                            </div>
                            <div className="am-intent-foot ds-mono-muted">
                              <span>
                                Presente en {row.sessions} de {intents.sampled} conversaciones
                              </span>
                            </div>
                          </li>
                        );
                      })}
                    </ol>
                  )}
                  {intents && intents.rows.length > 0 && intents.rows.every((row) => row.label === "Sin clasificar") ? (
                    <p className="am-note">
                      <i className="pi pi-info-circle" aria-hidden="true" /> El motor aún no asigna intenciones a las respuestas de este agente;
                      la distribución se completará cuando el clasificador registre etiquetas.
                    </p>
                  ) : null}
                </section>
              </div>

              <aside className="am-col">
                {/* Canales */}
                <section className="ds-panel am-panel" aria-label="Canales conectados">
                  <header className="am-panel-head am-panel-head--inline">
                    <h2>Canales conectados</h2>
                    <span className="ds-mono am-text--cyan">
                      {loading ? dash : `${activeChannels} ${activeChannels === 1 ? "activo" : "activos"}`}
                    </span>
                  </header>

                  <div className="am-list">
                    <article className="am-channel">
                      <div className="am-channel-head">
                        <h3>
                          <span className={`am-dot am-dot--${whatsappLive ? "ok" : "warn"}`} aria-hidden="true" />
                          WhatsApp Business API
                        </h3>
                        <span className={`am-live ${whatsappLive ? "is-live" : "is-pending"}`}>{whatsappLive ? "LIVE" : "Pendiente"}</span>
                      </div>
                      <p className="ds-mono-muted">
                        {overview.whatsapp?.phone_number_id
                          ? `phone_number_id ${overview.whatsapp.phone_number_id}`
                          : "Sin phone_number_id configurado"}
                      </p>
                      <div className="am-channel-foot">
                        <span>
                          {overview.whatsapp?.updated_at ? `Actualizado ${formatShortDate(overview.whatsapp.updated_at)}` : "Meta Cloud API"}
                        </span>
                        <strong className="ds-mono">{nf.format(allChannelCounts.whatsapp)} conv.</strong>
                      </div>
                    </article>

                    <article className="am-channel">
                      <div className="am-channel-head">
                        <h3>
                          <span className={`am-dot am-dot--${widgetLive ? "ok" : "warn"}`} aria-hidden="true" />
                          Webchat widget
                        </h3>
                        <span className={`am-live ${widgetLive ? "is-live" : "is-pending"}`}>{widgetLive ? "LIVE" : "Pendiente"}</span>
                      </div>
                      <p className="ds-mono-muted" title={overview.widget?.allowed_origins.join(", ")}>
                        {overview.widget
                          ? `Orígenes: ${overview.widget.allowed_origins.join(", ") || "ninguno"}`
                          : "Sin configuración de widget"}
                      </p>
                      <div className="am-channel-foot">
                        <span>
                          {overview.widget
                            ? `Límite ${overview.widget.rate_limit_max_requests} req / ${overview.widget.rate_limit_window_seconds}s`
                            : "Snippet embebible"}
                        </span>
                        <strong className="ds-mono">{nf.format(allChannelCounts.widget)} conv.</strong>
                      </div>
                    </article>

                    {otherChannels.length > 0 ? (
                      <div className="am-channel am-channel--compact">
                        {otherChannels.map((key) => (
                          <div key={key} className="am-channel-foot">
                            <span>
                              <span className={`am-swatch am-swatch--${CHANNEL_META[key].tone}`} aria-hidden="true" /> Canal {CHANNEL_META[key].label}
                            </span>
                            <strong className="ds-mono">{nf.format(allChannelCounts[key])} conv.</strong>
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </div>
                </section>

                {/* Fuentes */}
                <section className="ds-panel am-panel" aria-label="Fuentes de conocimiento">
                  <header className="am-panel-head am-panel-head--inline">
                    <h2>Fuentes de conocimiento</h2>
                    <span className="ds-mono-muted">{documents ? `${documents.length} ${documents.length === 1 ? "doc" : "docs"}` : ""}</span>
                  </header>

                  {documents && documents.length === 0 ? (
                    <div className="am-empty-inline">
                      <i className="pi pi-book" aria-hidden="true" />
                      <span>El agente todavía no tiene documentos cargados.</span>
                    </div>
                  ) : null}

                  <ul className="am-list">
                    {(documents ?? []).slice(0, 5).map((doc) => {
                      const meta = DOC_STATUS[doc.status];
                      return (
                        <li key={doc.document_id} className="am-source">
                          <span className="am-source-icon" aria-hidden="true">
                            <i className={fileIcon(doc.filename)} />
                          </span>
                          <div className="am-source-copy">
                            <strong title={doc.filename}>{doc.filename}</strong>
                            <span className="ds-mono-muted">
                              {formatBytes(doc.size_bytes)} ·{" "}
                              {doc.indexed_at ? `Indexado ${formatShortDate(doc.indexed_at)}` : `Subido ${formatShortDate(doc.created_at)}`}
                            </span>
                          </div>
                          <span className={`ds-status ds-status--${meta.tone}`}>{meta.label}</span>
                        </li>
                      );
                    })}
                  </ul>

                  {documents && documents.length > 0 ? (
                    <p className="am-note">
                      <i className="pi pi-info-circle" aria-hidden="true" /> Sin citas registradas aún: las conversaciones guardadas no incluyen
                      la fuente usada en cada respuesta.
                    </p>
                  ) : null}

                  <Link href={agentModuleHref(params.id, "knowledge", query)} className="am-link">
                    {documents && documents.length > 0
                      ? `Ver ${documents.length === 1 ? "la fuente" : `las ${documents.length} fuentes`} de conocimiento`
                      : "Ir a Conocimiento"}
                    <i className="pi pi-arrow-right" aria-hidden="true" />
                  </Link>
                </section>

                {/* Calidad */}
                <section className="ds-panel am-panel am-quality" aria-label="Calidad de respuesta">
                  <header className="am-panel-head am-panel-head--inline">
                    <p className="ds-label am-quality-title">
                      <i className="pi pi-verified" aria-hidden="true" /> Calidad de respuesta
                    </p>
                    <span className="ds-mono-muted">Feedback · {FEEDBACK_DAYS}d</span>
                  </header>

                  {!loading && feedbackTotal === 0 ? (
                    <div className="am-empty-inline">
                      <i className="pi pi-star" aria-hidden="true" />
                      <span>Sin feedback en los últimos {FEEDBACK_DAYS} días.</span>
                    </div>
                  ) : null}

                  {feedbackTotal > 0 ? (
                    <>
                      <p className="am-quality-copy">
                        Calidad evaluada por feedback de usuarios: <strong>{stars.toFixed(1)} / 5.0</strong> estrellas.
                      </p>
                      <div className="am-quality-stars">
                        <Stars value={stars} />
                        <span className="ds-mono-muted">({(positiveRate * 100).toFixed(1)}% satisfacción neta)</span>
                      </div>
                      <dl className="am-quality-grid">
                        <div>
                          <dt>Positivos</dt>
                          <dd className="am-text--emerald">{nf.format(feedback?.thumbs_up ?? 0)}</dd>
                        </div>
                        <div>
                          <dt>Negativos</dt>
                          <dd className="am-text--rose">{nf.format(feedback?.thumbs_down ?? 0)}</dd>
                        </div>
                        <div>
                          <dt>Comentarios</dt>
                          <dd>{nf.format(feedback?.with_comment ?? 0)}</dd>
                        </div>
                      </dl>
                      <p className="am-quality-foot ds-mono-muted">
                        {feedback?.with_expected_answer
                          ? `${feedback.with_expected_answer} valoraciones incluyen respuesta esperada para corregir.`
                          : "Ninguna valoración incluye respuesta esperada todavía."}
                      </p>
                    </>
                  ) : null}
                </section>
              </aside>
            </section>
          </section>
        </main>
      </div>
    </div>
  );
}
