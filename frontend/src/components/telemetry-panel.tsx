"use client";

import "./telemetry-panel.css";
import { formatMs, modelLabel, type TelemetrySummaryPayload } from "@/lib/observability-api";

/* =====================================================================
   Rendimiento e inferencia REAL: latencia p50/p95/p99 medida en el
   servidor por turno, tasa de error, tokens que informo el proveedor y
   mix de modelos efectivamente usados. Sin datos -> estado vacio honesto.
   ===================================================================== */

const nf = new Intl.NumberFormat("es-CL");
const MIX_TONES = ["cyan", "violet", "emerald", "amber", "slate"];

function Spark({ values, tone = "cyan", label }: { values: Array<number | null>; tone?: string; label: string }) {
  const width = 160;
  const height = 40;
  const clean = values.map((v) => (v === null || !Number.isFinite(v) ? 0 : v));
  const series = clean.length > 1 ? clean : [0, ...clean, 0];
  const max = Math.max(...series, 1);
  const step = width / (series.length - 1);
  const points = series.map((v, i) => [i * step, height - 3 - (v / max) * (height - 8)] as const);
  const line = points.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  return (
    <svg className={`tl-spark tl-spark--${tone}`} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={label}>
      <path className="tl-spark-area" d={`${line} L${width} ${height} L0 ${height} Z`} />
      <path className="tl-spark-line" d={line} fill="none" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function pct(value: number | null): string {
  return value === null || !Number.isFinite(value) ? "--" : `${(value * 100).toFixed(1)}%`;
}

export type TelemetryPanelProps = {
  data: TelemetrySummaryPayload | null;
  loading: boolean;
  error?: string;
  title?: string;
  rangeLabel: string;
  className?: string;
  /** agent_id -> nombre: si se pasa y hay desglose, muestra la tabla por agente. */
  agentNames?: Record<string, string>;
  emptyHint?: string;
};

export function TelemetryPanel({
  data,
  loading,
  error,
  title = "Rendimiento e inferencia",
  rangeLabel,
  className = "",
  agentNames,
  emptyHint = "Sin datos todavía: aparecerán al usar el agente (widget, playground, API, WhatsApp o flujos).",
}: TelemetryPanelProps) {
  const empty = !loading && !error && (!data || data.count === 0);
  const mixTotal = data ? data.model_mix.reduce((acc, item) => acc + item.count, 0) : 0;
  // Agrupa el mix por proveedor+modelo (la ruta va como detalle).
  const mix = new Map<string, { label: string; count: number; routes: Set<string> }>();
  for (const item of data?.model_mix ?? []) {
    const label = modelLabel(item.provider, item.model);
    const entry = mix.get(label) ?? { label, count: 0, routes: new Set<string>() };
    entry.count += item.count;
    if (item.route) {
      entry.routes.add(item.route);
    }
    mix.set(label, entry);
  }
  const mixRows = [...mix.values()].sort((a, b) => b.count - a.count);
  const tokensKnown = data !== null && data.tokens.turns_with_usage > 0;
  const allExtractive = data !== null && data.count > 0 && data.llm_turns === 0;
  const byAgent = agentNames && data?.by_agent ? data.by_agent.slice(0, 6) : [];

  return (
    <section className={`ds-panel tl-panel ${className}`} aria-label={title}>
      <header className="tl-head">
        <div className="tl-title">
          <span className="tl-icon" aria-hidden="true">
            <i className="pi pi-gauge" />
          </span>
          <div>
            <h2>{title}</h2>
            <p className="ds-mono-muted">Medido en el servidor en cada turno de chat · {rangeLabel}</p>
          </div>
        </div>
        {data && data.count > 0 ? (
          <span className="tl-chip">
            <span className="tl-dot" aria-hidden="true" /> {nf.format(data.count)} {data.count === 1 ? "turno" : "turnos"} medidos
          </span>
        ) : null}
      </header>

      {error ? (
        <div className="tl-empty tl-empty--error">
          <i className="pi pi-exclamation-circle" aria-hidden="true" />
          <span>No se pudo leer la telemetría: {error}</span>
        </div>
      ) : loading && !data ? (
        <div className="tl-grid" aria-hidden="true">
          {[0, 1, 2, 3].map((key) => (
            <div key={key} className="tl-tile">
              <span className="ds-skel ds-skel--title" />
              <span className="ds-skel ds-skel--line" />
            </div>
          ))}
        </div>
      ) : empty || !data ? (
        <div className="tl-empty">
          <i className="pi pi-chart-line" aria-hidden="true" />
          <span>{emptyHint}</span>
        </div>
      ) : (
        <>
          <div className="tl-grid">
            <article className="tl-tile">
              <span className="ds-label">Latencia de respuesta</span>
              <div className="tl-value">
                <strong>{formatMs(data.latency_ms.p50)}</strong>
                <span>p50</span>
              </div>
              <dl className="tl-cells">
                <div>
                  <dt>p95</dt>
                  <dd>{formatMs(data.latency_ms.p95)}</dd>
                </div>
                <div>
                  <dt>p99</dt>
                  <dd>{formatMs(data.latency_ms.p99)}</dd>
                </div>
                <div>
                  <dt>máx</dt>
                  <dd>{formatMs(data.latency_ms.max)}</dd>
                </div>
              </dl>
              <Spark values={data.series.map((b) => b.p95_ms)} label="Latencia p95 por intervalo" />
              <small className="tl-foot">
                Retrieval p50 {formatMs(data.retrieval_ms.p50)} ·{" "}
                {data.generation_ms.samples > 0 ? `generación LLM p50 ${formatMs(data.generation_ms.p50)}` : "sin generación LLM"}
              </small>
            </article>

            <article className="tl-tile">
              <span className="ds-label">Turnos y errores</span>
              <div className="tl-value">
                <strong>{nf.format(data.count)}</strong>
                <span>turnos</span>
              </div>
              <dl className="tl-cells">
                <div>
                  <dt>Errores</dt>
                  <dd className={data.errors > 0 ? "tl-text--rose" : "tl-text--emerald"}>{nf.format(data.errors)}</dd>
                </div>
                <div>
                  <dt>Tasa error</dt>
                  <dd className={data.errors > 0 ? "tl-text--rose" : undefined}>{pct(data.error_rate)}</dd>
                </div>
                <div>
                  <dt>Fuentes/resp.</dt>
                  <dd>{data.avg_sources === null ? "--" : data.avg_sources.toFixed(1)}</dd>
                </div>
              </dl>
              <Spark values={data.series.map((b) => b.count)} tone="violet" label="Turnos por intervalo" />
              <small className="tl-foot">
                {data.channels.map((c) => `${c.channel} ${c.count}`).join(" · ")}
              </small>
            </article>

            <article className="tl-tile">
              <span className="ds-label">Tokens del proveedor</span>
              {tokensKnown ? (
                <>
                  <div className="tl-value">
                    <strong>{nf.format((data.tokens.prompt ?? 0) + (data.tokens.completion ?? 0))}</strong>
                    <span>tokens</span>
                  </div>
                  <dl className="tl-cells tl-cells--2">
                    <div>
                      <dt>Entrada</dt>
                      <dd>{nf.format(data.tokens.prompt ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>Salida</dt>
                      <dd>{nf.format(data.tokens.completion ?? 0)}</dd>
                    </div>
                  </dl>
                  <Spark values={data.series.map((b) => b.prompt_tokens + b.completion_tokens)} tone="emerald" label="Tokens por intervalo" />
                  <small className="tl-foot">
                    {data.tokens.turns_with_usage} de {data.llm_turns} turnos con LLM informaron usage
                  </small>
                </>
              ) : (
                <>
                  <div className="tl-value">
                    <strong className="tl-muted">--</strong>
                    <span>{allExtractive ? "sin LLM (extractivo)" : "sin usage informado"}</span>
                  </div>
                  <p className="tl-note">
                    {allExtractive
                      ? "Ninguna respuesta del rango usó un modelo de lenguaje: el agente respondió en modo extractivo (RAG sin LLM), así que no hay tokens que contar."
                      : "El proveedor no devolvió el campo usage en estas respuestas; no se estiman tokens."}
                  </p>
                </>
              )}
              <small className="tl-foot">
                {data.cost
                  ? `Costo ${data.cost.currency} ${data.cost.total.toFixed(4)} · ${data.cost.priced_turns} turnos con precio${data.cost.unpriced_llm_turns ? `, ${data.cost.unpriced_llm_turns} sin precio` : ""}`
                  : "Costo: sin tabla de precios (LLM_PRICE_<MODELO>_IN/OUT)"}
              </small>
            </article>

            <article className="tl-tile">
              <span className="ds-label">Mix de modelos (uso real)</span>
              <div className="tl-stack" role="img" aria-label="Distribución de turnos por modelo">
                {mixRows.map((row, i) => (
                  <span
                    key={row.label}
                    className={`tl-fill--${MIX_TONES[i % MIX_TONES.length]}`}
                    style={{ width: `${(row.count / Math.max(mixTotal, 1)) * 100}%` }}
                    title={`${row.label}: ${row.count}`}
                  />
                ))}
              </div>
              <ul className="tl-legend">
                {mixRows.map((row, i) => (
                  <li key={row.label}>
                    <span className={`tl-swatch tl-fill--${MIX_TONES[i % MIX_TONES.length]}`} aria-hidden="true" />
                    <span className="tl-legend-label" title={[...row.routes].join(", ")}>
                      {row.label}
                    </span>
                    <b>
                      {Math.round((row.count / Math.max(mixTotal, 1)) * 100)}% <small>({nf.format(row.count)})</small>
                    </b>
                  </li>
                ))}
              </ul>
              <small className="tl-foot">
                Rutas: {data.routes.slice(0, 3).map((r) => `${r.route} ${r.count}`).join(" · ")}
              </small>
            </article>
          </div>

          {byAgent.length > 0 ? (
            <div className="tl-agents">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Agente</th>
                    <th scope="col">Turnos</th>
                    <th scope="col">p50</th>
                    <th scope="col">p95</th>
                    <th scope="col">Errores</th>
                    <th scope="col">Con LLM</th>
                    <th scope="col">Tokens</th>
                  </tr>
                </thead>
                <tbody>
                  {byAgent.map((row) => (
                    <tr key={row.agent_id}>
                      <td>{agentNames?.[row.agent_id] ?? row.agent_id}</td>
                      <td>{nf.format(row.count)}</td>
                      <td>{formatMs(row.p50_ms)}</td>
                      <td>{formatMs(row.p95_ms)}</td>
                      <td className={row.errors > 0 ? "tl-text--rose" : undefined}>
                        {row.errors} <small>({pct(row.error_rate)})</small>
                      </td>
                      <td>{row.llm_turns > 0 ? nf.format(row.llm_turns) : <small>extractivo</small>}</td>
                      <td>{row.llm_turns > 0 ? nf.format(row.prompt_tokens + row.completion_tokens) : "--"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
