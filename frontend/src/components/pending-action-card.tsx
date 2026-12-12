"use client";

/* Fase 18: tarjeta de confirmacion de una accion de escritura del agente (human-in-the-loop). */

import "./pending-action-card.css";
import { useState } from "react";
import type { PendingActionPayload, ToolCallPayload } from "@/lib/platform-api";

type Props = {
  action: PendingActionPayload;
  resolved?: "confirm" | "cancel" | null;
  onResolve: (decision: "confirm" | "cancel", edits: Record<string, string> | undefined) => Promise<void>;
};

export function PendingActionCard({ action, resolved = null, onResolve }: Props) {
  const [busy, setBusy] = useState<"confirm" | "cancel" | null>(null);
  const [editing, setEditing] = useState(false);
  const [edits, setEdits] = useState<Record<string, string>>(() =>
    Object.fromEntries(action.editable_fields.map((name) => [name, typeof action.args[name] === "string" ? (action.args[name] as string) : ""])),
  );
  const [error, setError] = useState("");
  const expires = new Date(action.expires_at * 1000);
  const risk = action.risk ?? [];
  // El motor antepone el aviso a la vista previa (para canales de texto); aqui se muestra aparte.
  const preview = risk.length > 0 && action.preview.startsWith("⚠") ? action.preview.split("\n").slice(1).join("\n") : action.preview;

  const run = async (decision: "confirm" | "cancel") => {
    setBusy(decision);
    setError("");
    try {
      const changed = Object.fromEntries(Object.entries(edits).filter(([name, value]) => value !== action.args[name]));
      await onResolve(decision, decision === "confirm" && editing && Object.keys(changed).length > 0 ? changed : undefined);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo procesar la acción");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className={`pa-card${resolved ? " is-resolved" : ""}`} aria-label="Acción pendiente de confirmación" data-testid="pending-action">
      <header className="pa-head">
        <i className="pi pi-lock" aria-hidden="true" />
        <strong>{resolved === "confirm" ? "Acción confirmada" : resolved === "cancel" ? "Acción cancelada" : "Confirma antes de ejecutar"}</strong>
        <span className="pa-tool ds-mono">{action.tool}</span>
      </header>
      {risk.length > 0 ? (
        <div className="pa-risk" role="alert">
          <i className="pi pi-exclamation-triangle" aria-hidden="true" />
          <div>
            <strong>Revisa antes de confirmar</strong>
            <ul>
              {risk.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
      <pre className="pa-preview">{preview}</pre>
      {editing && !resolved ? (
        <div className="pa-edits">
          {action.editable_fields.map((name) => (
            <label key={name} className="pa-field">
              <span className="ds-mono">{name}</span>
              <textarea rows={name === "body" || name === "description" || name === "content" ? 3 : 1} value={edits[name] ?? ""} onChange={(event) => setEdits((current) => ({ ...current, [name]: event.target.value }))} />
            </label>
          ))}
        </div>
      ) : null}
      {!resolved ? (
        <footer className="pa-actions">
          <button type="button" className="ds-btn ds-btn--primary ds-btn--sm pa-btn" disabled={busy !== null} onClick={() => void run("confirm")}>
            <i className={busy === "confirm" ? "pi pi-spin pi-spinner" : "pi pi-check"} aria-hidden="true" /> Confirmar
          </button>
          <button type="button" className="ds-btn ds-btn--outline ds-btn--sm pa-btn" disabled={busy !== null} onClick={() => void run("cancel")}>
            <i className={busy === "cancel" ? "pi pi-spin pi-spinner" : "pi pi-times"} aria-hidden="true" /> Cancelar
          </button>
          {action.editable_fields.length > 0 ? (
            <button type="button" className="pa-link" onClick={() => setEditing((value) => !value)} disabled={busy !== null}>
              {editing ? "Descartar cambios" : "Editar textos"}
            </button>
          ) : null}
          <span className="pa-expires ds-mono-muted">vence {expires.toLocaleTimeString("es-CL", { hour: "2-digit", minute: "2-digit" })}</span>
        </footer>
      ) : null}
      {error ? <p className="pa-error" role="alert">{error}</p> : null}
    </section>
  );
}

export function ToolCallsStrip({ calls }: { calls: ToolCallPayload[] }) {
  if (calls.length === 0) {
    return null;
  }
  return (
    <div className="pa-calls" aria-label="Herramientas usadas">
      {calls.map((call, index) => (
        <span key={`${call.name}-${index}`} className={`pa-call pa-call--${call.status}`} title={call.error ?? undefined}>
          <i className="pi pi-wrench" aria-hidden="true" /> {call.label ?? call.name} · {call.status === "pending_confirmation" ? "espera confirmación" : call.status}
          {call.duration_ms ? ` · ${call.duration_ms} ms` : ""}
        </span>
      ))}
    </div>
  );
}
