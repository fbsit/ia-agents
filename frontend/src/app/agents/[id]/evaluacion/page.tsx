"use client";

import "./evaluacion.css";

import { useParams, useSearchParams } from "next/navigation";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AgentDetailHeader,
  formatShortDate,
  loadAgentOverview,
  type AgentOverview,
} from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  createRagEvalCase,
  deleteRagEvalCase,
  generateRagEvalCases,
  getRagEvalRun,
  listRagEvalCases,
  listRagEvalRuns,
  sampleRagEvalConversationCases,
  startRagEvalRun,
  updateRagEvalCase,
  type RagEvalCasePayload,
  type RagEvalMetricKey,
  type RagEvalOrigin,
  type RagEvalResultPayload,
  type RagEvalRunPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";

/* ---------- Constantes ---------- */

/** top_k por defecto del chat del agente (AgentChatRequestPayload.top_k = 4). */
const AGENT_DEFAULT_TOP_K = 4;
const TOP_K_OPTIONS = [2, 3, 4, 5, 6, 7, 8, 9, 10];
const MAX_CASES_PER_RUN = 20;
const GENERATE_COUNT = 5;
const SAMPLE_COUNT = 5;
const POLL_MS = 2500;
const DASH = "--";

type MetricMeta = {
  key: RagEvalMetricKey;
  label: string;
  /** Nombre canonico en ingles (terminologia RAGAS). */
  en: string;
  short: string;
  tone: "cyan" | "violet" | "emerald" | "amber";
  what: string;
  low: string;
};

const METRICS: MetricMeta[] = [
  {
    key: "faithfulness",
    label: "Fidelidad",
    en: "Faithfulness",
    short: "Fidelidad",
    tone: "cyan",
    what: "Qué parte de lo que afirma la respuesta está respaldada por los fragmentos recuperados.",
    low: "Si es baja, el agente inventa datos: refuerza la regla de responder solo con el contexto.",
  },
  {
    key: "answer_relevance",
    label: "Relevancia de respuesta",
    en: "Answer relevancy",
    short: "Relevancia",
    tone: "violet",
    what: "Qué tan directamente la respuesta contesta la pregunta; las respuestas evasivas puntúan 0.",
    low: "Si es baja, ajusta objetivo y tono del agente o agrega conocimiento que cubra esas preguntas.",
  },
  {
    key: "context_precision",
    label: "Precisión de contexto",
    en: "Context precision",
    short: "Precisión",
    tone: "emerald",
    what: "Si los fragmentos útiles aparecen primero entre los recuperados (ponderado por posición).",
    low: "Si es baja, hay ruido en la recuperación: reduce top_k o agrega reranking.",
  },
  {
    key: "context_recall",
    label: "Recall de contexto",
    en: "Context recall",
    short: "Recall",
    tone: "amber",
    what: "Cuánto de la respuesta esperada está cubierto por los fragmentos recuperados.",
    low: "Si es bajo, falta información: sube top_k o mejora el chunking y los documentos.",
  },
];

const ORIGIN_META: Record<RagEvalOrigin, { label: string; tag: string }> = {
  manual: { label: "Manual", tag: "ev-origin--manual" },
  generated: { label: "Generada", tag: "ev-origin--generated" },
  conversation: { label: "Conversación", tag: "ev-origin--conversation" },
};

type Tone = "ok" | "warn" | "danger" | "muted";

function scoreTone(score: number | null | undefined): Tone {
  if (score === null || score === undefined || !Number.isFinite(score)) {
    return "muted";
  }
  if (score >= 0.8) {
    return "ok";
  }
  if (score >= 0.6) {
    return "warn";
  }
  return "danger";
}

const TONE_LABEL: Record<Tone, string> = {
  ok: "Bueno",
  warn: "Regular",
  danger: "Bajo",
  muted: "Sin dato",
};

function pct(score: number | null | undefined, digits = 0): string {
  if (score === null || score === undefined || !Number.isFinite(score)) {
    return DASH;
  }
  return `${(score * 100).toFixed(digits)}%`;
}

const nf = new Intl.NumberFormat("es-CL");

function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return DASH;
  }
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) {
    return DASH;
  }
  return d.toLocaleString("es-CL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

/* ---------- Piezas visuales ---------- */

function ScorePill({ score, title }: { score: number | null | undefined; title?: string }) {
  const tone = scoreTone(score);
  return (
    <span className={`ev-pill ev-pill--${tone}`} title={title}>
      {pct(score)}
    </span>
  );
}

function TrendChart({ runs }: { runs: RagEvalRunPayload[] }) {
  const width = 640;
  const height = 180;
  const padX = 8;
  const padY = 12;
  const n = runs.length;
  const x = (i: number) => (n <= 1 ? width / 2 : padX + (i * (width - padX * 2)) / (n - 1));
  const y = (v: number) => padY + (1 - v) * (height - padY * 2);
  return (
    <div className="ev-trend">
      <svg className="ev-trend-svg" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label="Tendencia de métricas por corrida">
        {[0, 0.25, 0.5, 0.75, 1].map((v) => (
          <line key={v} x1={0} x2={width} y1={y(v)} y2={y(v)} className="ev-trend-grid" />
        ))}
        {METRICS.map((metric) => {
          const pts = runs
            .map((run, i) => ({ i, v: run.aggregates[metric.key] }))
            .filter((p): p is { i: number; v: number } => p.v !== null && p.v !== undefined);
          if (pts.length === 0) {
            return null;
          }
          return (
            <g key={metric.key} className={`ev-trend-series ev-trend-series--${metric.tone}`}>
              <polyline points={pts.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")} fill="none" vectorEffect="non-scaling-stroke" />
              {pts.map((p) => (
                <circle key={p.i} cx={x(p.i)} cy={y(p.v)} r={3} vectorEffect="non-scaling-stroke">
                  <title>{`${metric.label} · ${formatDateTime(runs[p.i].created_at)}: ${pct(p.v, 1)}`}</title>
                </circle>
              ))}
            </g>
          );
        })}
      </svg>
      <div className="ev-trend-axis" aria-hidden="true">
        {runs.map((run, i) => (
          <span key={run.run_id} style={{ left: `${(x(i) / width) * 100}%` }}>
            {formatDateTime(run.created_at)}
          </span>
        ))}
      </div>
      <ul className="ev-trend-legend">
        {METRICS.map((metric) => (
          <li key={metric.key}>
            <span className={`ev-swatch ev-swatch--${metric.tone}`} aria-hidden="true" />
            {metric.short}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ResultDetail({ result }: { result: RagEvalResultPayload }) {
  const precision = result.metrics.context_precision;
  const verdictByRank = new Map((precision?.details.verdicts ?? []).map((v) => [v.index, v]));
  const faith = result.metrics.faithfulness;
  const relevance = result.metrics.answer_relevance;
  const recall = result.metrics.context_recall;
  const unsupported = faith?.details.unsupported_claims ?? [];
  const missing = recall?.details.missing_statements ?? [];

  return (
    <div className="ev-detail">
      <div className="ev-detail-grid">
        <section className="ev-detail-block">
          <p className="ds-label">Respuesta del agente</p>
          <p className="ev-en" lang="en">Agent answer</p>
          <p className="ev-detail-text">{result.answer || "Sin respuesta"}</p>
          <p className="ev-detail-meta ds-mono-muted">
            {result.response_mode ? `modo ${result.response_mode} · ` : ""}
            {result.latency_ms !== null ? `${nf.format(result.latency_ms)} ms` : ""}
          </p>
        </section>
        <section className="ev-detail-block">
          <p className="ds-label">Respuesta esperada</p>
          <p className="ev-en" lang="en">Reference answer</p>
          <p className="ev-detail-text">{result.reference_answer || "Sin respuesta esperada (el recall no se calcula)."}</p>
        </section>
      </div>

      <section className="ev-detail-block">
        <p className="ds-label">
          Contextos recuperados ({result.contexts.length}){precision?.details.judged_against ? ` · relevancia juzgada contra la ${precision.details.judged_against.toLowerCase()}` : ""}
        </p>
        {result.contexts.length === 0 ? (
          <p className="ev-detail-text ev-dim">No se recuperaron fragmentos para esta pregunta.</p>
        ) : (
          <ol className="ev-contexts">
            {result.contexts.map((ctx) => {
              const verdict = verdictByRank.get(ctx.rank);
              const state = verdict === undefined ? "unknown" : verdict.relevant ? "relevant" : "irrelevant";
              return (
                <li key={ctx.rank} className={`ev-context ev-context--${state}`}>
                  <div className="ev-context-head">
                    <span className="ev-context-rank">#{ctx.rank}</span>
                    <span className="ev-context-source" title={ctx.source}>
                      {ctx.source || "fuente desconocida"}
                    </span>
                    <span className="ds-mono-muted">score {ctx.score.toFixed(3)}</span>
                    <span className={`ev-verdict ev-verdict--${state}`}>
                      {state === "relevant" ? "Relevante" : state === "irrelevant" ? "No relevante" : "Sin juicio"}
                    </span>
                  </div>
                  <p className="ev-context-text">{ctx.text}</p>
                  {verdict?.reason ? <p className="ev-context-reason">Juez: {verdict.reason}</p> : null}
                </li>
              );
            })}
          </ol>
        )}
      </section>

      <div className="ev-detail-grid">
        <section className="ev-detail-block">
          <p className="ds-label">Afirmaciones no respaldadas</p>
          <p className="ev-en" lang="en">Unsupported claims</p>
          {unsupported.length === 0 ? (
            <p className="ev-detail-text ev-dim">{faith?.score === null || faith === undefined ? faith?.reason || "Sin datos" : "Ninguna: todas las afirmaciones están en el contexto."}</p>
          ) : (
            <ul className="ev-bullets ev-bullets--danger">
              {unsupported.map((claim) => (
                <li key={claim}>{claim}</li>
              ))}
            </ul>
          )}
          {missing.length > 0 ? (
            <>
              <p className="ds-label ev-gap-top">Enunciados esperados no recuperados</p>
              <ul className="ev-bullets ev-bullets--warn">
                {missing.map((statement) => (
                  <li key={statement}>{statement}</li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
        <section className="ev-detail-block">
          <p className="ds-label">Razonamiento del juez</p>
          <p className="ev-en" lang="en">Judge reasoning</p>
          <dl className="ev-reasons">
            {METRICS.map((metric) => {
              const value = result.metrics[metric.key];
              return (
                <div key={metric.key}>
                  <dt>
                    {metric.short} <ScorePill score={value?.score} />
                  </dt>
                  <dd>{value?.reason || "Sin datos"}</dd>
                </div>
              );
            })}
          </dl>
          {relevance?.details.generated_questions && relevance.details.generated_questions.length > 0 ? (
            <>
              <p className="ds-label ev-gap-top">Preguntas derivadas de la respuesta</p>
              <ul className="ev-bullets">
                {relevance.details.generated_questions.map((item) => (
                  <li key={item.question}>
                    {item.question} <span className="ds-mono-muted">· similitud {item.similarity.toFixed(2)}</span>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
      </div>
    </div>
  );
}

/* ---------- Pagina ---------- */

type CaseDraft = { caseId: string | null; question: string; reference: string };

export default function AgentEvaluationPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;
  const query = useMemo(() => ({ companyId, orgId }), [companyId, orgId]);

  const [overview, setOverview] = useState<AgentOverview>({
    agent: null,
    widget: null,
    whatsapp: null,
    conversations: null,
    loading: true,
  });
  const [cases, setCases] = useState<RagEvalCasePayload[]>([]);
  const [runs, setRuns] = useState<RagEvalRunPayload[]>([]);
  const [activeRun, setActiveRun] = useState<RagEvalRunPayload | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [topK, setTopK] = useState(AGENT_DEFAULT_TOP_K);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<"" | "run" | "generate" | "sample" | "save" | "delete">("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState<CaseDraft | null>(null);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const pollRef = useRef<number | null>(null);

  const handleError = useCallback((exc: unknown, fallback: string) => {
    const message = exc instanceof Error ? exc.message : fallback;
    if (isAuthSessionError(message)) {
      clearSession();
      window.location.assign("/");
      return;
    }
    setError(message);
  }, []);

  const token = useCallback(() => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return null;
    }
    return session.accessToken;
  }, []);

  const loadRun = useCallback(
    async (runId: string) => {
      const access = token();
      if (!access) {
        return null;
      }
      const run = await getRagEvalRun(access, params.id, runId, query);
      setActiveRun(run);
      return run;
    },
    [params.id, query, token]
  );

  const refreshRuns = useCallback(async () => {
    const access = token();
    if (!access) {
      return [];
    }
    const rows = await listRagEvalRuns(access, params.id, query);
    setRuns(rows);
    return rows;
  }, [params.id, query, token]);

  /* Carga inicial */
  useEffect(() => {
    const load = async () => {
      const access = token();
      if (!access) {
        return;
      }
      setLoading(true);
      try {
        const [overviewData, caseRows, runRows] = await Promise.all([
          loadAgentOverview(access, params.id, query),
          listRagEvalCases(access, params.id, query),
          listRagEvalRuns(access, params.id, query),
        ]);
        setOverview({ ...overviewData, loading: false });
        setCases(caseRows);
        setRuns(runRows);
        const latest = runRows[0];
        if (latest) {
          setSelectedRunId(latest.run_id);
          setTopK(latest.top_k);
          const detail = await getRagEvalRun(access, params.id, latest.run_id, query);
          setActiveRun(detail);
        }
      } catch (exc) {
        handleError(exc, "No se pudo cargar la evaluación");
      } finally {
        setLoading(false);
      }
    };
    void load();
  }, [params.id, query, token, handleError]);

  /* Polling de la corrida en curso */
  const runningId = activeRun?.status === "running" ? activeRun.run_id : null;
  useEffect(() => {
    if (!runningId) {
      return;
    }
    const tick = async () => {
      try {
        const run = await loadRun(runningId);
        if (run && run.status !== "running") {
          await refreshRuns();
          setBusy("");
          if (run.status === "failed") {
            setError(run.error || "La corrida de evaluación falló.");
          } else {
            setNotice(`Evaluación completada: ${run.cases_done} casos evaluados.`);
          }
          return;
        }
      } catch (exc) {
        handleError(exc, "No se pudo consultar la corrida");
      }
      pollRef.current = window.setTimeout(tick, POLL_MS);
    };
    pollRef.current = window.setTimeout(tick, POLL_MS);
    return () => {
      if (pollRef.current) {
        window.clearTimeout(pollRef.current);
      }
    };
  }, [runningId, loadRun, refreshRuns, handleError]);

  /* ---------- Acciones ---------- */

  const runEvaluation = async () => {
    const access = token();
    if (!access) {
      return;
    }
    setError("");
    setNotice("");
    setBusy("run");
    try {
      const run = await startRagEvalRun(access, params.id, { top_k: topK }, query);
      setActiveRun(run);
      setSelectedRunId(run.run_id);
      setExpanded(new Set());
      await refreshRuns();
    } catch (exc) {
      setBusy("");
      handleError(exc, "No se pudo iniciar la evaluación");
    }
  };

  const selectRun = async (runId: string) => {
    setSelectedRunId(runId);
    setExpanded(new Set());
    try {
      await loadRun(runId);
    } catch (exc) {
      handleError(exc, "No se pudo cargar la corrida");
    }
  };

  const saveDraft = async () => {
    if (!draft) {
      return;
    }
    const access = token();
    if (!access) {
      return;
    }
    setError("");
    setBusy("save");
    try {
      const input = { question: draft.question.trim(), reference_answer: draft.reference.trim() || null };
      if (draft.caseId) {
        const updated = await updateRagEvalCase(access, params.id, draft.caseId, input, query);
        setCases((rows) => rows.map((row) => (row.case_id === updated.case_id ? updated : row)));
      } else {
        const created = await createRagEvalCase(access, params.id, input, query);
        setCases((rows) => [...rows, created]);
      }
      setDraft(null);
    } catch (exc) {
      handleError(exc, "No se pudo guardar el caso");
    } finally {
      setBusy("");
    }
  };

  const removeCase = async (row: RagEvalCasePayload) => {
    if (!window.confirm(`¿Eliminar el caso "${row.question.slice(0, 80)}"?`)) {
      return;
    }
    const access = token();
    if (!access) {
      return;
    }
    setError("");
    setBusy("delete");
    try {
      await deleteRagEvalCase(access, params.id, row.case_id, query);
      setCases((rows) => rows.filter((item) => item.case_id !== row.case_id));
      if (draft?.caseId === row.case_id) {
        setDraft(null);
      }
    } catch (exc) {
      handleError(exc, "No se pudo eliminar el caso");
    } finally {
      setBusy("");
    }
  };

  const addCases = async (mode: "generate" | "sample") => {
    const access = token();
    if (!access) {
      return;
    }
    setError("");
    setNotice("");
    setBusy(mode);
    try {
      const created =
        mode === "generate"
          ? await generateRagEvalCases(access, params.id, GENERATE_COUNT, query)
          : await sampleRagEvalConversationCases(access, params.id, SAMPLE_COUNT, query);
      setCases((rows) => [...rows, ...created]);
      setNotice(
        mode === "generate"
          ? `${created.length} ${created.length === 1 ? "caso generado" : "casos generados"} desde fragmentos reales del índice.`
          : `${created.length} ${created.length === 1 ? "pregunta real agregada" : "preguntas reales agregadas"} desde conversaciones.`
      );
    } catch (exc) {
      handleError(exc, "No se pudieron agregar casos");
    } finally {
      setBusy("");
    }
  };

  const toggleExpanded = (position: number) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(position)) {
        next.delete(position);
      } else {
        next.add(position);
      }
      return next;
    });
  };

  /* ---------- Derivados ---------- */

  const latestCompleted = useMemo(() => runs.find((run) => run.status === "completed") ?? null, [runs]);
  const shownRun = activeRun && activeRun.status === "completed" ? activeRun : latestCompleted;
  const trendRuns = useMemo(() => [...runs].filter((run) => run.status === "completed").reverse(), [runs]);
  const referenceCount = cases.filter((row) => row.reference_answer).length;
  const isRunning = activeRun?.status === "running";
  const progress = activeRun && activeRun.cases_total > 0 ? activeRun.cases_done / activeRun.cases_total : 0;
  const tooManyCases = cases.length > MAX_CASES_PER_RUN;
  const results = activeRun?.results ?? [];

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface ev-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} orgId={orgId} active="evaluacion" overview={overview} />

            {error ? (
              <div className="ds-alert ds-alert--danger ev-alert" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudo completar la operación</strong>
                  <span>{error}</span>
                </div>
                <button type="button" className="ev-alert-close" aria-label="Cerrar aviso" onClick={() => setError("")}>
                  <i className="pi pi-times" aria-hidden="true" />
                </button>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert ev-alert ev-alert--ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <span>{notice}</span>
                </div>
                <button type="button" className="ev-alert-close" aria-label="Cerrar aviso" onClick={() => setNotice("")}>
                  <i className="pi pi-times" aria-hidden="true" />
                </button>
              </div>
            ) : null}

            {/* ---------- Metricas ---------- */}
            <section className="ev-row" aria-label="Métricas RAG de la última evaluación">
              {METRICS.map((metric) => {
                const score = shownRun ? shownRun.aggregates[metric.key] : null;
                const tone = scoreTone(score);
                const recallMissing = metric.key === "context_recall" && shownRun && (score === null || score === undefined);
                return (
                  <article key={metric.key} className={`ds-metric-card ev-metric ev-metric--${tone} ds-col-3 ds-col-md-4`}>
                    <div className="ev-metric-top">
                      <div>
                        <p className="ds-label">{metric.label}</p>
                        <p className="ev-en" lang="en">{metric.en}</p>
                      </div>
                      {shownRun ? (
                        <span className={`ds-status ds-status--${tone}`}>
                          <span className="ds-status-dot" aria-hidden="true" />
                          {recallMissing ? "N/D" : TONE_LABEL[tone]}
                        </span>
                      ) : null}
                    </div>
                    <h3 className={`ev-metric-value ev-text--${tone}`}>{loading ? DASH : pct(score, 1)}</h3>
                    <div className="ev-meter" aria-hidden="true">
                      <span className={`ev-meter-fill ev-meter-fill--${tone}`} style={{ width: `${Math.max(0, Math.min(1, score ?? 0)) * 100}%` }} />
                    </div>
                    <p className="ev-metric-what">{metric.what}</p>
                    <p className="ev-metric-low">
                      {recallMissing ? "Requiere respuesta esperada: agrega casos con respuesta esperada para medirlo." : metric.low}
                    </p>
                    <small className="ds-mono-muted">
                      {!shownRun
                        ? loading
                          ? "Cargando"
                          : "Sin corridas completadas"
                        : metric.key === "context_recall"
                          ? `${shownRun.recall_cases} de ${shownRun.cases_total} casos con respuesta esperada`
                          : `${shownRun.cases_total} casos · ${formatShortDate(shownRun.created_at)}`}
                    </small>
                  </article>
                );
              })}
            </section>

            {/* ---------- Controles + tendencia ---------- */}
            <section className="ev-row">
              <section className="ds-panel ev-panel ds-col-4 ds-col-md-full" aria-label="Ejecutar evaluación">
                <header className="ev-panel-head">
                  <div>
                    <h2>Ejecutar evaluación</h2>
                    <p className="ev-en" lang="en">Run evaluation</p>
                    <p className="ev-hint">Corre el RAG real del agente sobre el dataset y lo juzga con el LLM del tenant.</p>
                  </div>
                </header>

                <label className="ev-field">
                  <span className="ds-label">Fragmentos a recuperar (top_k)</span>
                  <select
                    className="ev-select"
                    value={topK}
                    onChange={(event) => setTopK(Number(event.target.value))}
                    disabled={isRunning || busy === "run"}
                  >
                    {TOP_K_OPTIONS.map((value) => (
                      <option key={value} value={value}>
                        {value}
                        {value === AGENT_DEFAULT_TOP_K ? " (por defecto del agente)" : ""}
                      </option>
                    ))}
                  </select>
                </label>

                <dl className="ev-facts">
                  <div>
                    <dt>Casos</dt>
                    <dd>{nf.format(cases.length)}</dd>
                  </div>
                  <div>
                    <dt>Con referencia</dt>
                    <dd>{nf.format(referenceCount)}</dd>
                  </div>
                  <div>
                    <dt>Corridas</dt>
                    <dd>{nf.format(runs.length)}</dd>
                  </div>
                </dl>

                {tooManyCases ? (
                  <p className="ev-warn">
                    <i className="pi pi-info-circle" aria-hidden="true" /> Una corrida admite hasta {MAX_CASES_PER_RUN} casos; elimina casos para ejecutar.
                  </p>
                ) : null}

                <button
                  type="button"
                  className="ds-btn ds-btn--primary ev-btn ev-run-btn"
                  onClick={runEvaluation}
                  disabled={loading || isRunning || busy !== "" || cases.length === 0 || tooManyCases}
                >
                  <i className={`pi ${isRunning || busy === "run" ? "pi-spin pi-spinner" : "pi-play"}`} aria-hidden="true" />
                  {isRunning ? "Evaluando…" : "Ejecutar evaluación"}
                </button>

                {isRunning && activeRun ? (
                  <div className="ev-progress" role="progressbar" aria-valuemin={0} aria-valuemax={activeRun.cases_total} aria-valuenow={activeRun.cases_done}>
                    <div className="ev-progress-track">
                      <span className="ev-progress-fill" style={{ width: `${Math.max(4, progress * 100)}%` }} />
                    </div>
                    <span className="ds-mono-muted">
                      {activeRun.cases_done} de {activeRun.cases_total} casos · juez {activeRun.judge_model}
                    </span>
                  </div>
                ) : null}

                {shownRun ? (
                  <p className="ev-hint ev-run-meta">
                    Última: {formatDateTime(shownRun.created_at)} · top_k {shownRun.top_k} · juez {shownRun.judge_provider}/{shownRun.judge_model} ·{" "}
                    {nf.format(shownRun.prompt_tokens + shownRun.completion_tokens)} tokens del juez
                    {shownRun.avg_latency_ms !== null ? ` · ${nf.format(Math.round(shownRun.avg_latency_ms))} ms por respuesta` : ""}
                  </p>
                ) : cases.length === 0 && !loading ? (
                  <p className="ev-hint">Agrega casos al dataset para ejecutar la primera evaluación.</p>
                ) : null}
              </section>

              <section className="ds-panel ev-panel ds-col-8 ds-col-md-full" aria-label="Tendencia entre corridas">
                <header className="ev-panel-head">
                  <div>
                    <h2>Tendencia entre corridas</h2>
                    <p className="ev-en" lang="en">Trend across runs</p>
                    <p className="ev-hint">Promedio de cada métrica por corrida completada.</p>
                  </div>
                  {runs.length > 0 ? (
                    <select
                      className="ev-select ev-select--inline"
                      aria-label="Ver corrida"
                      value={selectedRunId ?? ""}
                      onChange={(event) => void selectRun(event.target.value)}
                    >
                      {runs.map((run) => (
                        <option key={run.run_id} value={run.run_id}>
                          {formatDateTime(run.created_at)} · top_k {run.top_k} ·{" "}
                          {run.status === "completed" ? "completada" : run.status === "running" ? "en curso" : "fallida"}
                        </option>
                      ))}
                    </select>
                  ) : null}
                </header>
                {trendRuns.length >= 2 ? (
                  <TrendChart runs={trendRuns.slice(-12)} />
                ) : (
                  <div className="ev-empty">
                    <i className="pi pi-chart-line" aria-hidden="true" />
                    <span>
                      {trendRuns.length === 1
                        ? "Hay 1 corrida completada. La tendencia aparece desde la segunda corrida."
                        : "La tendencia aparece cuando haya 2 o más corridas completadas."}
                    </span>
                  </div>
                )}
              </section>
            </section>

            {/* ---------- Dataset ---------- */}
            <section className="ev-row">
              <section className="ds-panel ev-panel ds-col-12" aria-label="Dataset de evaluación">
                <header className="ev-panel-head">
                  <div>
                    <h2>Dataset de evaluación</h2>
                    <p className="ev-en" lang="en">Evaluation dataset</p>
                    <p className="ev-hint">
                      Preguntas de prueba del agente. Con respuesta esperada se calcula además el recall de contexto.
                    </p>
                  </div>
                  <div className="ev-actions">
                    <button
                      type="button"
                      className="ds-btn ds-btn--secondary ev-btn"
                      onClick={() => setDraft({ caseId: null, question: "", reference: "" })}
                      disabled={busy !== "" || loading}
                    >
                      <i className="pi pi-plus" aria-hidden="true" /> Agregar caso
                    </button>
                    <button
                      type="button"
                      className="ds-btn ds-btn--outline ev-btn"
                      onClick={() => void addCases("generate")}
                      disabled={busy !== "" || loading}
                      title={`Genera ${GENERATE_COUNT} pares pregunta y respuesta esperada desde fragmentos reales del índice`}
                    >
                      <i className={`pi ${busy === "generate" ? "pi-spin pi-spinner" : "pi-sparkles"}`} aria-hidden="true" /> Generar desde conocimiento
                    </button>
                    <button
                      type="button"
                      className="ds-btn ds-btn--outline ev-btn"
                      onClick={() => void addCases("sample")}
                      disabled={busy !== "" || loading}
                      title={`Agrega hasta ${SAMPLE_COUNT} preguntas reales de usuarios (sin respuesta esperada)`}
                    >
                      <i className={`pi ${busy === "sample" ? "pi-spin pi-spinner" : "pi-comments"}`} aria-hidden="true" /> Agregar preguntas reales
                    </button>
                  </div>
                </header>

                {draft ? (
                  <form
                    className="ev-form"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void saveDraft();
                    }}
                  >
                    <label className="ev-field ev-form-q">
                      <span className="ds-label">Pregunta</span>
                      <textarea
                        className="ev-textarea"
                        rows={3}
                        value={draft.question}
                        maxLength={1000}
                        placeholder="Ej: ¿Dónde estudió Felipe?"
                        onChange={(event) => setDraft({ ...draft, question: event.target.value })}
                        autoFocus
                      />
                    </label>
                    <label className="ev-field ev-form-r">
                      <span className="ds-label">Respuesta esperada (opcional)</span>
                      <textarea
                        className="ev-textarea"
                        rows={3}
                        value={draft.reference}
                        maxLength={4000}
                        placeholder="Respuesta correcta según el conocimiento. Necesaria para medir el recall."
                        onChange={(event) => setDraft({ ...draft, reference: event.target.value })}
                      />
                    </label>
                    <div className="ev-form-actions">
                      <button type="button" className="ds-btn ds-btn--outline ev-btn" onClick={() => setDraft(null)} disabled={busy === "save"}>
                        Cancelar
                      </button>
                      <button type="submit" className="ds-btn ds-btn--primary ev-btn" disabled={busy === "save" || draft.question.trim().length < 5}>
                        <i className={`pi ${busy === "save" ? "pi-spin pi-spinner" : "pi-check"}`} aria-hidden="true" />
                        {draft.caseId ? "Guardar cambios" : "Agregar al dataset"}
                      </button>
                    </div>
                  </form>
                ) : null}

                {cases.length === 0 && !loading ? (
                  <div className="ev-empty">
                    <i className="pi pi-list-check" aria-hidden="true" />
                    <span>
                      El dataset está vacío. Agrega casos manualmente, genéralos desde el conocimiento del agente o toma preguntas reales de
                      sus conversaciones.
                    </span>
                  </div>
                ) : (
                  <div className="ev-table-wrap">
                    <table className="ev-table ev-table--dataset">
                      <thead>
                        <tr>
                          <th scope="col" className="ev-col-idx">#</th>
                          <th scope="col">Pregunta</th>
                          <th scope="col">Respuesta esperada</th>
                          <th scope="col" className="ev-col-origin">Origen</th>
                          <th scope="col" className="ev-col-actions">
                            <span className="ev-sr">Acciones</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {cases.map((row, index) => {
                          const origin = ORIGIN_META[row.origin] ?? ORIGIN_META.manual;
                          return (
                            <tr key={row.case_id} className={draft?.caseId === row.case_id ? "is-editing" : undefined}>
                              <td className="ev-col-idx ds-mono-muted">{String(index + 1).padStart(2, "0")}</td>
                              <td className="ev-cell-q">{row.question}</td>
                              <td className={row.reference_answer ? "ev-cell-ref" : "ev-cell-ref ev-dim"}>
                                {row.reference_answer || "Sin respuesta esperada"}
                              </td>
                              <td className="ev-col-origin">
                                <span className={`ev-origin ${origin.tag}`} title={row.source_ref ? `Fuente: ${row.source_ref}` : undefined}>
                                  {origin.label}
                                </span>
                              </td>
                              <td className="ev-col-actions">
                                <div className="ev-row-actions">
                                  <button
                                    type="button"
                                    className="ev-icon-btn"
                                    aria-label="Editar caso"
                                    title="Editar"
                                    onClick={() => setDraft({ caseId: row.case_id, question: row.question, reference: row.reference_answer ?? "" })}
                                    disabled={busy !== ""}
                                  >
                                    <i className="pi pi-pencil" aria-hidden="true" />
                                  </button>
                                  <button
                                    type="button"
                                    className="ev-icon-btn ev-icon-btn--danger"
                                    aria-label="Eliminar caso"
                                    title="Eliminar"
                                    onClick={() => void removeCase(row)}
                                    disabled={busy !== ""}
                                  >
                                    <i className="pi pi-trash" aria-hidden="true" />
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </section>

            {/* ---------- Resultados por caso ---------- */}
            <section className="ev-row">
              <section className="ds-panel ev-panel ds-col-12" aria-label="Resultados por caso">
                <header className="ev-panel-head">
                  <div>
                    <h2>Resultados por caso</h2>
                    <p className="ev-en" lang="en">Per-case results</p>
                    <p className="ev-hint">
                      {activeRun
                        ? `Corrida ${formatDateTime(activeRun.created_at)} · top_k ${activeRun.top_k} · ${activeRun.cases_done} de ${activeRun.cases_total} casos`
                        : "Ejecuta una evaluación para ver respuesta, contextos y veredictos del juez por pregunta."}
                    </p>
                  </div>
                  {activeRun ? (
                    <span className={`ds-status ds-status--${activeRun.status === "completed" ? "ok" : activeRun.status === "running" ? "warn" : "danger"}`}>
                      <span className="ds-status-dot" aria-hidden="true" />
                      {activeRun.status === "completed" ? "Completada" : activeRun.status === "running" ? "En curso" : "Fallida"}
                    </span>
                  ) : null}
                </header>

                {activeRun?.status === "failed" && activeRun.error ? (
                  <p className="ev-warn">
                    <i className="pi pi-exclamation-circle" aria-hidden="true" /> {activeRun.error}
                  </p>
                ) : null}

                {results.length === 0 ? (
                  <div className="ev-empty">
                    <i className="pi pi-table" aria-hidden="true" />
                    <span>{isRunning ? "Los resultados aparecen a medida que se evalúa cada caso." : "Sin resultados todavía."}</span>
                  </div>
                ) : (
                  <div className="ev-table-wrap">
                    <table className="ev-table ev-table--results">
                      <thead>
                        <tr>
                          <th scope="col" className="ev-col-expand">
                            <span className="ev-sr">Detalle</span>
                          </th>
                          <th scope="col">Pregunta</th>
                          {METRICS.map((metric) => (
                            <th key={metric.key} scope="col" className="ev-col-metric">
                              {metric.short}
                            </th>
                          ))}
                          <th scope="col" className="ev-col-num">Contextos</th>
                          <th scope="col" className="ev-col-num">Latencia</th>
                        </tr>
                      </thead>
                      <tbody>
                        {results.map((result) => {
                          const open = expanded.has(result.position);
                          return (
                            <Fragment key={result.position}>
                              <tr className={`ev-result-row${open ? " is-open" : ""}`} onClick={() => toggleExpanded(result.position)}>
                                <td className="ev-col-expand">
                                  <button
                                    type="button"
                                    className="ev-icon-btn"
                                    aria-expanded={open}
                                    aria-label={open ? "Ocultar detalle" : "Ver detalle"}
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      toggleExpanded(result.position);
                                    }}
                                  >
                                    <i className={`pi ${open ? "pi-chevron-down" : "pi-chevron-right"}`} aria-hidden="true" />
                                  </button>
                                </td>
                                <td className="ev-cell-q">
                                  {result.question}
                                  {result.origin ? (
                                    <span className={`ev-origin ev-origin--inline ${ORIGIN_META[result.origin]?.tag ?? ""}`}>
                                      {ORIGIN_META[result.origin]?.label ?? result.origin}
                                    </span>
                                  ) : null}
                                  {result.error ? <span className="ev-cell-error">{result.error}</span> : null}
                                </td>
                                {METRICS.map((metric) => {
                                  const value = result.metrics[metric.key];
                                  return (
                                    <td key={metric.key} className="ev-col-metric">
                                      {metric.key === "context_recall" && !result.reference_answer ? (
                                        <span className="ev-na" title="Requiere respuesta esperada">
                                          requiere respuesta esperada
                                        </span>
                                      ) : (
                                        <ScorePill score={value?.score} title={value?.reason} />
                                      )}
                                    </td>
                                  );
                                })}
                                <td className="ev-col-num ds-mono">{result.contexts.length}</td>
                                <td className="ev-col-num ds-mono">{result.latency_ms !== null ? `${nf.format(result.latency_ms)} ms` : DASH}</td>
                              </tr>
                              {open ? (
                                <tr className="ev-detail-row">
                                  <td colSpan={METRICS.length + 4}>
                                    <ResultDetail result={result} />
                                  </td>
                                </tr>
                              ) : null}
                            </Fragment>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </section>
          </section>
        </main>
      </div>
    </div>
  );
}
