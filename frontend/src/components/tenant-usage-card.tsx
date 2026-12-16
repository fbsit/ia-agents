"use client";

/* Fase 23: tarjeta "Uso" del tenant. Conteos reales del libro de eventos facturables (sin precios):
   turnos de chat, herramientas, ejecuciones de flujos, eventos de tienda y extracciones de memoria. */

import "./tenant-usage-card.css";
import { useEffect, useState } from "react";
import { type UsageEventType, type UsageSummary, getTenantUsage } from "@/lib/usage-api";
import { readSession } from "@/lib/session";

const ORDER: UsageEventType[] = [
  "chat_turn",
  "tool_read",
  "tool_write",
  "flow_execution",
  "commerce_cart",
  "commerce_checkout_link",
  "commerce_draft_order",
  "memory_extraction",
];
const nf = new Intl.NumberFormat("es-CL");

function isoDay(date: Date): string {
  return date.toISOString().slice(0, 10);
}

export function TenantUsageCard({ orgId, companyId, days, rangeLabel }: { orgId: string; companyId: string; days: number; rangeLabel: string }) {
  const [state, setState] = useState<{ key: string; data: UsageSummary | null; error: string } | null>(null);
  const [today] = useState(() => new Date());
  const to = isoDay(today);
  const from = isoDay(new Date(today.getTime() - Math.max(0, days - 1) * 86_400_000));
  const key = `${orgId}:${from}:${to}`;

  useEffect(() => {
    const token = readSession()?.accessToken;
    if (!token) return;
    let cancelled = false;
    getTenantUsage(token, { orgId, companyId }, from, to)
      .then((data) => !cancelled && setState({ key, data, error: "" }))
      .catch((exc: unknown) => !cancelled && setState({ key, data: null, error: exc instanceof Error ? exc.message : "No se pudo cargar el uso" }));
    return () => {
      cancelled = true;
    };
  }, [key, orgId, companyId, from, to]);

  const current = state?.key === key ? state : null;
  const data = current?.data ?? null;
  const total = data ? ORDER.reduce((sum, type) => sum + (data.totals[type] ?? 0), 0) : 0;
  const topAgents = data
    ? [...data.agents]
        .map((agent) => ({ ...agent, total: ORDER.reduce((sum, type) => sum + (agent[type] ?? 0), 0) }))
        .sort((a, b) => b.total - a.total)
        .slice(0, 3)
    : [];

  return (
    <section className="ds-panel tn-col-12 tu-card" aria-label="Uso del tenant" data-testid="tenant-usage" aria-busy={!current}>
      <header className="tu-head">
        <span className="tu-icon" aria-hidden="true"><i className="pi pi-chart-bar" /></span>
        <div className="tu-title">
          <h3>Uso</h3>
          <p className="ds-mono-muted">{rangeLabel} · {from} a {to} · conteos reales, sin precios</p>
        </div>
        {data ? <span className="tu-total">{nf.format(total)} eventos</span> : null}
      </header>
      {current?.error ? <p className="tu-error" role="alert">{current.error}</p> : null}
      {!current ? <p className="ds-mono-muted">Cargando uso…</p> : null}
      {data ? (
        <>
          <dl className="tu-grid">
            {ORDER.map((type) => (
              <div key={type} className={`tu-metric${(data.totals[type] ?? 0) > 0 ? " is-on" : ""}`}>
                <dt>{data.labels[type] ?? type}</dt>
                <dd>{nf.format(data.totals[type] ?? 0)}</dd>
              </div>
            ))}
          </dl>
          <p className="tu-foot ds-mono-muted">
            Tokens informados por el LLM: {nf.format(data.tokens.prompt)} de entrada · {nf.format(data.tokens.completion)} de salida
            {topAgents.length ? ` · Más uso: ${topAgents.map((agent) => `${agent.agent_name} (${nf.format(agent.total)})`).join(", ")}` : ""}
            {total === 0 ? " · Sin eventos registrados en el periodo." : ""}
          </p>
        </>
      ) : null}
    </section>
  );
}
