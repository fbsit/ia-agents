"use client";

/* Fase 22: "Simular conversación" del flujo de compra: turnos reales contra la tienda del agente
   (solo lectura salvo que se confirmen las escrituras) con la traza por etapa. */

import "./flow-commerce.css";
import { useState } from "react";
import { type SimulationResult, simulateCommerce } from "@/lib/commerce-api";
import type { AgentPayload } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

type Turn = { message: string; result: SimulationResult | null; error?: string };

export function CommerceSimulator({ agents, orgId, companyId, onSelectNode, onClose }: {
  agents: AgentPayload[];
  orgId: string | null;
  companyId: string | null;
  onSelectNode: (nodeId: string) => void;
  onClose: () => void;
}) {
  const [agentId, setAgentId] = useState(agents[0]?.agent_id ?? "");
  const [message, setMessage] = useState("");
  const [allowWrites, setAllowWrites] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [sessionId, setSessionId] = useState(() => `dbg-${Date.now().toString(36)}`);

  const send = async () => {
    const token = readSession()?.accessToken;
    const text = message.trim();
    if (!token || !text || !agentId) return;
    if (allowWrites && !window.confirm("Las escrituras están permitidas: este turno puede crear órdenes o links de pago reales. ¿Continuar?")) return;
    setBusy(true);
    setMessage("");
    try {
      const result = await simulateCommerce(token, agentId, { orgId: orgId ?? undefined, companyId: companyId ?? undefined }, {
        message: text, session_id: sessionId, channel: "widget_public", allow_writes: allowWrites,
      });
      setTurns((current) => [...current, { message: text, result }]);
    } catch (exc) {
      setTurns((current) => [...current, { message: text, result: null, error: exc instanceof Error ? exc.message : "Error" }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ds-panel fcs-root" aria-label="Simular conversación de compra" data-testid="commerce-simulator">
      <header className="fcs-head">
        <strong>Simular conversación</strong>
        <span className="fcs-note">Llamadas reales a la tienda del agente; las herramientas que escriben se bloquean salvo que lo permitas.</span>
        <button type="button" className="fl-icon-btn fl-icon-btn--sm" onClick={onClose} aria-label="Cerrar simulación">
          <i className="pi pi-times" aria-hidden="true" />
        </button>
      </header>
      <div className="fcs-controls">
        <select className="fl-input" value={agentId} onChange={(event) => setAgentId(event.target.value)} aria-label="Agente">
          {agents.map((agent) => (
            <option key={agent.agent_id} value={agent.agent_id}>{agent.name}</option>
          ))}
        </select>
        <label className="fcs-check">
          <input type="checkbox" checked={allowWrites} onChange={(event) => setAllowWrites(event.target.checked)} /> Permitir escrituras
        </label>
        <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => { setTurns([]); setSessionId(`dbg-${Date.now().toString(36)}`); }}>
          Nueva sesión
        </button>
      </div>
      <div className="fcs-log">
        {turns.length === 0 ? <p className="fcs-note">Escribe como cliente, por ejemplo “¿tienen café de grano?”.</p> : null}
        {turns.map((turn, index) => (
          <article key={index} className="fcs-turn">
            <p className="fcs-user">{turn.message}</p>
            {turn.error ? <p className="fcs-error">{turn.error}</p> : null}
            {turn.result ? (
              <>
                <p className="fcs-bot">{turn.result.handled ? turn.result.answer : "No es parte de una compra: respondería el agente (RAG)."}</p>
                {turn.result.redirect_to ? <p className="fcs-note">Redirección: {turn.result.redirect_to}</p> : null}
                <ol className="fcs-trace">
                  {turn.result.trace.map((entry, i) => (
                    <li key={i}>
                      <button type="button" className={`fcs-step is-${entry.status}`} onClick={() => onSelectNode(entry.node_id)}>
                        <span className="fcs-step-name">{entry.name}</span>
                        <span className="fcs-step-status">{entry.status}{entry.duration_ms ? ` · ${entry.duration_ms} ms` : ""}</span>
                        {entry.error || entry.reason ? <span className="fcs-step-detail">{entry.error || entry.reason}</span> : null}
                      </button>
                    </li>
                  ))}
                </ol>
              </>
            ) : null}
          </article>
        ))}
      </div>
      <form className="fcs-form" onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <input className="fl-input" value={message} placeholder="Mensaje del cliente" onChange={(event) => setMessage(event.target.value)} />
        <button type="submit" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy || !message.trim() || !agentId}>
          <i className={busy ? "pi pi-spin pi-spinner" : "pi pi-send"} aria-hidden="true" /> Enviar
        </button>
      </form>
    </section>
  );
}
