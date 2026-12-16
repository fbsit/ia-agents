"use client";

/* Tope de gasto mensual del agente: gasto del mes, aviso en % y que hacer al llegar al tope. */

import { useCallback, useEffect, useMemo, useState } from "react";
import { type BudgetSettings, type BudgetStatus, getAgentBudget, saveAgentBudget } from "@/lib/budget-api";
import { readSession } from "@/lib/session";
import "../herramientas/herramientas.css";
import "./budget.css";

const usd = new Intl.NumberFormat("es-CL", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const usdSmall = new Intl.NumberFormat("es-CL", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
const money = (value: number) => (value > 0 && value < 1 ? usdSmall : usd).format(value);
const nf = new Intl.NumberFormat("es-CL");

const SPEND_SOURCES: Record<string, string> = {
  reindex: "Reindexado",
  evaluation: "Evaluaciones",
  memory: "Memoria",
  skills: "Skills",
};

const ACTIONS: Array<{ key: BudgetSettings["action"]; title: string; hint: string; icon: string }> = [
  {
    key: "degrade",
    title: "Responder sin IA",
    hint: "Sigue contestando con tus documentos, sin modelo de lenguaje ni herramientas: respuestas más simples y sin costo.",
    icon: "pi-shield",
  },
  {
    key: "block",
    title: "Detener el agente",
    hint: "Contesta siempre el mensaje de abajo hasta el próximo mes o hasta que subas el tope.",
    icon: "pi-pause-circle",
  },
];

function monthLabel(month: string): string {
  const [year, value] = month.split("-").map(Number);
  if (!year || !value) return month;
  return new Intl.DateTimeFormat("es-CL", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year, value - 1, 1)));
}

export function BudgetPanel({ agentId, companyId, orgId }: { agentId: string; companyId?: string; orgId?: string }) {
  const scope = useMemo(() => ({ companyId, orgId }), [companyId, orgId]);
  const [status, setStatus] = useState<BudgetStatus | null>(null);
  const [draft, setDraft] = useState<BudgetSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    const access = readSession()?.accessToken;
    if (!access) return;
    try {
      const data = await getAgentBudget(access, agentId, scope);
      setStatus(data);
      setDraft(data.settings);
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar el tope de gasto");
    }
  }, [agentId, scope]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const dirty = Boolean(status && draft && JSON.stringify(draft) !== JSON.stringify(status.settings));
  const patch = (changes: Partial<BudgetSettings>) => {
    setNotice("");
    setDraft((current) => (current ? { ...current, ...changes } : current));
  };

  const save = async () => {
    const access = readSession()?.accessToken;
    if (!access || !draft) return;
    setSaving(true);
    try {
      const data = await saveAgentBudget(access, agentId, scope, draft);
      setStatus(data);
      setDraft(data.settings);
      setNotice("Tope de gasto guardado.");
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar el tope de gasto");
    } finally {
      setSaving(false);
    }
  };

  if (!status || !draft) {
    return (
      <section className="ds-panel bg-panel" aria-label="Tope de gasto mensual" aria-busy={!error}>
        <div className="bg-head">
          <h2>Tope de gasto mensual</h2>
        </div>
        {error ? <p className="bg-error" role="alert">{error}</p> : <p className="bg-muted">Cargando…</p>}
      </section>
    );
  }

  const otherSpend = Object.entries(status.other_spent_usd ?? {}).filter(([, value]) => value > 0);
  const limit = draft.monthly_limit_usd > 0 ? draft.monthly_limit_usd : status.settings.monthly_limit_usd;
  const percent = limit > 0 ? (status.spent_usd / limit) * 100 : 0;
  const state = !draft.enabled ? "off" : percent >= 100 ? "limit" : percent >= draft.warn_percent ? "warning" : "ok";
  const badge = {
    off: { text: "Sin tope", cls: "" },
    ok: { text: "Dentro del tope", cls: " is-ok" },
    warning: { text: `Aviso: ${Math.round(percent)}% usado`, cls: " is-warn" },
    limit: { text: draft.action === "block" ? "Tope alcanzado: agente detenido" : "Tope alcanzado: responde sin IA", cls: " is-limit" },
  }[state];

  return (
    <section className="ds-panel bg-panel" aria-label="Tope de gasto mensual" data-testid="budget-panel">
      <div className="bg-head">
        <div>
          <h2>Tope de gasto mensual</h2>
          <p>Limita lo que este agente puede gastar en el modelo de lenguaje cada mes.</p>
        </div>
        <span className={`bg-badge${badge.cls}`}>{badge.text}</span>
      </div>

      <div className="bg-usage">
        <div className="bg-usage-row">
          <span>
            Gasto de {monthLabel(status.month)}: <strong className="ds-mono">{money(status.spent_usd)}</strong>
            {draft.enabled ? (
              <>
                {" "}de <strong className="ds-mono">{usd.format(limit)}</strong>
              </>
            ) : null}
          </span>
          <span className="bg-muted ds-mono">
            {nf.format(status.llm_turns)} respuestas con IA · {nf.format(status.prompt_tokens + status.completion_tokens)} tokens
          </span>
        </div>
        {draft.enabled ? (
          <div className={`bg-meter is-${state}`} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.round(percent))}
               aria-label="Porcentaje del tope usado">
            <span className="bg-meter-fill" style={{ width: `${Math.min(100, percent)}%` }} />
            <span className="bg-meter-mark" style={{ left: `${draft.warn_percent}%` }} title={`Aviso al ${draft.warn_percent}%`} />
          </div>
        ) : null}
        {otherSpend.length > 0 ? (
          <p className="bg-muted">
            Chat {money(status.chat_spent_usd ?? 0)}
            {otherSpend.map(([source, value]) => (
              <span key={source}> · {SPEND_SOURCES[source] ?? source} {money(value)}</span>
            ))}
          </p>
        ) : null}
        {status.unpriced_turns > 0 ? (
          <p className="bg-warn-text">
            <i className="pi pi-exclamation-triangle" aria-hidden="true" /> {nf.format(status.unpriced_turns)} respuestas usaron un modelo sin precio conocido (
            {status.unpriced_models.join(", ")}) y no suman al gasto. Configura su precio con <code>LLM_PRICE_&lt;MODELO&gt;_IN/_OUT</code>.
          </p>
        ) : null}
        {!status.measured ? <p className="bg-warn-text">La telemetría de turnos está apagada en el motor: no se puede medir el gasto.</p> : null}
      </div>

      <label className="bg-toggle">
        <span>
          <strong>Activar tope mensual</strong>
          <small>Al llegar al tope el agente deja de usar el modelo de lenguaje hasta el próximo mes.</small>
        </span>
        <input type="checkbox" role="switch" className="bg-switch" checked={draft.enabled} onChange={(e) => patch({ enabled: e.target.checked })} />
      </label>

      <div className={`bg-body${draft.enabled ? "" : " is-off"}`}>
        <div className="bg-fields">
          <label className="bg-field">
            <span>Tope mensual (USD)</span>
            <input className="ht-input" type="number" min={1} step={1} value={draft.monthly_limit_usd || ""}
                   onChange={(e) => patch({ monthly_limit_usd: Number(e.target.value) || 0 })} />
          </label>
          <label className="bg-field">
            <span>Avisar al (% del tope)</span>
            <input className="ht-input" type="number" min={1} max={99} value={draft.warn_percent || ""}
                   onChange={(e) => patch({ warn_percent: Math.round(Number(e.target.value)) || 0 })} />
            <small>Queda registrado en las alertas del motor.</small>
          </label>
        </div>

        <fieldset className="bg-actions">
          <legend>Al llegar al 100%</legend>
          {ACTIONS.map((item) => (
            <label key={item.key} className={`bg-action${draft.action === item.key ? " is-active" : ""}`}>
              <input type="radio" name="budget-action" checked={draft.action === item.key} onChange={() => patch({ action: item.key })} />
              <i className={`pi ${item.icon}`} aria-hidden="true" />
              <span>
                <strong>
                  {item.title}
                  {item.key === "degrade" ? <em> · recomendado</em> : null}
                </strong>
                <small>{item.hint}</small>
              </span>
            </label>
          ))}
        </fieldset>

        {draft.action === "block" ? (
          <label className="bg-field">
            <span>Mensaje cuando el agente está detenido</span>
            <textarea className="ht-input bg-textarea" maxLength={500} value={draft.block_message} onChange={(e) => patch({ block_message: e.target.value })} />
          </label>
        ) : null}

        <p className="bg-muted bg-note">
          Cuenta las respuestas de chat del agente en todos los canales, según el precio de cada modelo. No incluye reindexados, evaluaciones ni
          flujos que no pasan por el agente. El conteo se reinicia el día 1 de cada mes (UTC).
        </p>
      </div>

      {error ? <p className="bg-error" role="alert">{error}</p> : null}
      <div className="bg-savebar">
        <span className={dirty ? "bg-dirty" : "bg-muted"}>{dirty ? "Tienes cambios sin guardar." : notice || "Todo guardado."}</span>
        {dirty ? (
          <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" disabled={saving} onClick={() => setDraft(status.settings)}>
            Descartar
          </button>
        ) : null}
        <button type="button" className="ds-btn ds-btn--primary" disabled={saving || !dirty} onClick={() => void save()}>
          <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" /> Guardar tope
        </button>
      </div>
    </section>
  );
}
