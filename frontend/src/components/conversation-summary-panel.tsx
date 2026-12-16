"use client";

/* Fase 21: resumen compacto (versionado) de una conversacion larga: lo que se pliega fuera de la ventana reciente. */

import "@/app/agents/[id]/memoria/memoria.css";
import { useEffect, useState } from "react";
import { type ConversationSummary, getConversationSummary } from "@/lib/memory-api";
import { readSession } from "@/lib/session";

export function ConversationSummaryPanel({ agentId, sessionId, companyId }: { agentId: string; sessionId: string | null; companyId?: string }) {
  const [data, setData] = useState<ConversationSummary | null>(null);

  useEffect(() => {
    const session = readSession();
    if (!session || !sessionId) {
      return;
    }
    let cancelled = false;
    getConversationSummary(session.accessToken, agentId, { companyId }, sessionId)
      .then((payload) => {
        if (!cancelled) setData(payload);
      })
      .catch(() => {
        if (!cancelled) setData(null);
      });
    return () => {
      cancelled = true;
    };
  }, [agentId, sessionId, companyId]);

  const summary = sessionId && data?.session_id === sessionId ? data.summary : null;
  return (
    <section className="ds-panel cv-side-panel" aria-label="Resumen compacto" data-testid="conversation-summary">
      <header className="pg-panel-head">
        <h2>
          <i className="pi pi-align-left" aria-hidden="true" /> Resumen compacto
        </h2>
      </header>
      {!summary ? (
        <p className="am-note">
          <i className="pi pi-info-circle" aria-hidden="true" />
          {sessionId ? "Esta conversación aún cabe completa en la ventana del modelo: no hay resumen." : "Sin conversación seleccionada."}
        </p>
      ) : (
        <div className="cvs-summary">
          <dl>
            {summary.objetivo ? (
              <>
                <dt>Objetivo</dt>
                <dd>{summary.objetivo}</dd>
              </>
            ) : null}
            {([
              ["Decisiones", summary.decisiones],
              ["Datos exactos", summary.datos_exactos],
              ["Pendientes", summary.pendientes],
              ["Acciones realizadas", summary.acciones_realizadas],
            ] as Array<[string, string[]]>)
              .filter(([, values]) => values?.length)
              .map(([label, values]) => (
                <div key={label} style={{ display: "contents" }}>
                  <dt>{label}</dt>
                  <dd>{values.join(" · ")}</dd>
                </div>
              ))}
            {summary.contexto ? (
              <>
                <dt>Contexto</dt>
                <dd>{summary.contexto}</dd>
              </>
            ) : null}
          </dl>
          <span className="ds-mono-muted">
            versión {data?.version} · {data?.covered_turns} turnos resumidos · {data?.tokens_before} → {data?.tokens_after} tokens aprox.
          </span>
        </div>
      )}
    </section>
  );
}
