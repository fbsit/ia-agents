"use client";

import type { RuntimeExecuteResultPayload } from "@/lib/platform-api";
import { STATUS_LABEL, formatMs, metaFor } from "./flow-model";

export type DebugMode = "idle" | "running" | "stepping";

type Props = {
  inputText: string;
  onInputChange: (value: string) => void;
  inputError: string | null;
  /** Aclaracion sobre la entrada (p. ej. forma editable del evento de un disparador Gmail/Slack). */
  inputHint?: string | null;
  mode: DebugMode;
  busy: boolean;
  result: RuntimeExecuteResultPayload | null;
  resultLabel: string | null;
  canStepNext: boolean;
  published: boolean;
  onRunAll: () => void;
  onStepStart: () => void;
  onStepNext: () => void;
  onStop: () => void;
  onRunPublished: () => void;
  onSelectNode: (nodeId: string) => void;
  nameOf: (nodeId: string) => string;
  onClose: () => void;
};

export function statusTone(status: string): "ok" | "danger" | "warn" | "muted" | "cyan" {
  if (status === "ok" || status === "completed") {
    return "ok";
  }
  if (status === "error" || status === "failed") {
    return "danger";
  }
  if (status === "blocked" || status === "handoff") {
    return "warn";
  }
  if (status === "paused") {
    return "cyan";
  }
  return "muted";
}

export function FlowDebugPanel({
  inputText,
  onInputChange,
  inputError,
  inputHint,
  mode,
  busy,
  result,
  resultLabel,
  canStepNext,
  published,
  onRunAll,
  onStepStart,
  onStepNext,
  onStop,
  onRunPublished,
  onSelectNode,
  nameOf,
  onClose,
}: Props) {
  const executed = result?.trace?.filter((entry) => entry.status !== "skipped") ?? [];
  const executedMs = executed.reduce((sum, entry) => sum + (entry.pinned ? 0 : entry.duration_ms || 0), 0);
  return (
    <section className="fl-debug" aria-label="Depuración del flujo" data-testid="flow-debug">
      <header className="fl-debug-head">
        <span className="fl-debug-title">
          <i className="pi pi-wrench" aria-hidden="true" />
          Depurar flujo
        </span>
        {result ? (
          <span className={`ds-status ds-status--${statusTone(result.status) === "cyan" ? "muted" : statusTone(result.status)} fl-run-status fl-run-status--${result.status}`} data-testid="debug-status">
            <span className="ds-status-dot" aria-hidden="true" />
            {STATUS_LABEL[result.status] ?? result.status}
          </span>
        ) : null}
        {resultLabel ? <span className="ds-mono-muted fl-debug-meta">{resultLabel}</span> : null}
        <button type="button" className="fl-icon-btn fl-debug-close" onClick={onClose} aria-label="Cerrar depuración">
          <i className="pi pi-times" aria-hidden="true" />
        </button>
      </header>

      <div className="fl-debug-body">
        <div className="fl-debug-input">
          <label className="ds-label" htmlFor="fl-debug-payload">
            Entrada (JSON)
          </label>
          <textarea
            id="fl-debug-payload"
            className={`fl-input fl-input--code${inputError ? " is-invalid" : ""}`}
            value={inputText}
            spellCheck={false}
            onChange={(event) => onInputChange(event.target.value)}
          />
          {inputHint ? <p className="fl-hint" data-testid="debug-input-hint">{inputHint}</p> : null}
          {inputError ? <p className="fl-hint fl-hint--warn">{inputError}</p> : null}
          <div className="fl-debug-actions">
            <button type="button" className="ds-btn ds-btn--primary fl-btn" onClick={onRunAll} disabled={busy || mode === "stepping"}>
              <i className={busy && mode === "running" ? "pi pi-spin pi-spinner" : "pi pi-play"} aria-hidden="true" />
              Ejecutar todo
            </button>
            {mode === "stepping" ? (
              <button type="button" className="ds-btn ds-btn--secondary fl-btn" onClick={onStepNext} disabled={busy || !canStepNext}>
                <i className={busy ? "pi pi-spin pi-spinner" : "pi pi-step-forward"} aria-hidden="true" />
                Siguiente paso
              </button>
            ) : (
              <button type="button" className="ds-btn ds-btn--secondary fl-btn" onClick={onStepStart} disabled={busy}>
                <i className="pi pi-step-forward-alt" aria-hidden="true" />
                Paso a paso
              </button>
            )}
            <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={onStop} disabled={!busy && mode !== "stepping"}>
              <i className="pi pi-stop" aria-hidden="true" />
              Detener
            </button>
            <button
              type="button"
              className="ds-btn ds-btn--outline fl-btn"
              onClick={onRunPublished}
              disabled={busy || mode === "stepping" || !published}
              title={published ? "Ejecuta la última versión publicada (POST /flows/{id}/execute)" : "Publica el flujo para ejecutar su versión publicada"}
            >
              <i className="pi pi-cloud" aria-hidden="true" />
              Versión publicada
            </button>
          </div>
        </div>

        <div className="fl-debug-trace">
          <div className="fl-section-head">
            <span className="ds-label">Traza</span>
            {result ? (
              <span className="ds-mono-muted">
                {executed.length} ejecutado{executed.length === 1 ? "" : "s"} · {formatMs(executedMs)}
                {result.pending_node_ids && result.pending_node_ids.length > 0 ? ` · ${result.pending_node_ids.length} pendiente(s)` : ""}
              </span>
            ) : null}
          </div>
          {!result ? (
            <p className="fl-hint">
              {busy ? "Ejecutando…" : "Ejecuta el flujo completo o paso a paso. Cada paso fija las salidas anteriores y solo ejecuta el siguiente nodo."}
            </p>
          ) : (
            <ol className="fl-trace" data-testid="debug-trace">
              {result.trace?.map((entry, index) => {
                const meta = metaFor(entry.type);
                return (
                  <li key={`${entry.node_id}-${index}`}>
                    <button type="button" className={`fl-trace-row is-${entry.status}`} onClick={() => onSelectNode(entry.node_id)}>
                      <span className="fl-trace-dot" aria-hidden="true" />
                      <i className={`pi ${meta.icon}`} aria-hidden="true" />
                      <span className="fl-trace-name">{entry.name}</span>
                      <span className="fl-trace-status">{STATUS_LABEL[entry.status] ?? entry.status}</span>
                      <span className="fl-trace-ms ds-mono">
                        {entry.status === "skipped" ? "—" : entry.pinned ? "fijado" : formatMs(entry.duration_ms)}
                        {entry.attempts > 1 ? ` · ${entry.attempts}x` : ""}
                      </span>
                    </button>
                    {entry.error ? <p className="fl-trace-error">{entry.error}</p> : null}
                  </li>
                );
              })}
              {result.pending_node_ids?.map((nodeId) => (
                <li key={`pending-${nodeId}`}>
                  <button type="button" className="fl-trace-row is-pending" onClick={() => onSelectNode(nodeId)}>
                    <span className="fl-trace-dot" aria-hidden="true" />
                    <i className="pi pi-clock" aria-hidden="true" />
                    <span className="fl-trace-name">{nameOf(nodeId)}</span>
                    <span className="fl-trace-status">Pendiente</span>
                    <span className="fl-trace-ms ds-mono">—</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
          {result?.error && result.status !== "paused" ? <p className="fl-trace-error fl-trace-error--final">{result.error}</p> : null}
        </div>
      </div>
    </section>
  );
}
