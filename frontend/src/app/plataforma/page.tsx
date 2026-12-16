"use client";

/* Panel de la plataforma (solo PLATFORM_ADMIN_EMAILS): todas las empresas con plan, estado, uso y limites;
   cambiar plan o estado, ajustar limites y registrar pagos por transferencia o factura. */

import "../agents/[id]/herramientas/herramientas.css";
import "../configuracion/plan/plan.css";
import "./plataforma.css";
import { useCallback, useEffect, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  type Plan,
  type PlanLimits,
  type PlatformOverview,
  type PlatformTenant,
  PROVIDER_LABELS,
  STATUS_LABELS,
  formatDay,
  formatMoney,
  getPlatformMe,
  getPlatformOverview,
  getPlatformTenants,
  recordPlatformPayment,
  updatePlatformTenant,
} from "@/lib/billing-api";
import { readSession } from "@/lib/session";

const nf = new Intl.NumberFormat("es-CL");
const EDITABLE_STATUSES = ["active", "trialing", "past_due", "suspended", "canceled"];
const LIMIT_LABELS: Record<keyof PlanLimits, string> = {
  max_agents: "Agentes",
  monthly_turns: "Respuestas al mes",
  tenant_per_minute: "Mensajes por minuto (empresa)",
  end_user_per_minute: "Mensajes por minuto (cliente)",
};

type Draft = {
  plan_key: string;
  status: string;
  note: string;
  limits: Record<keyof PlanLimits, string>;
  amount: string;
  currency: string;
  months: string;
};

function draftFor(tenant: PlatformTenant): Draft {
  const override = tenant.limits_override ?? {};
  return {
    plan_key: tenant.plan_key,
    status: EDITABLE_STATUSES.includes(tenant.status) ? tenant.status : "active",
    note: tenant.note ?? "",
    limits: Object.fromEntries((Object.keys(LIMIT_LABELS) as Array<keyof PlanLimits>).map((key) => [key, key in override ? String(override[key] ?? "") : ""])) as Draft["limits"],
    amount: "",
    currency: tenant.currency ?? "USD",
    months: "1",
  };
}

export default function PlataformaPage() {
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [overview, setOverview] = useState<PlatformOverview | null>(null);
  const [tenants, setTenants] = useState<PlatformTenant[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    const access = readSession()?.accessToken;
    if (!access) return;
    try {
      const [summary, list] = await Promise.all([getPlatformOverview(access), getPlatformTenants(access)]);
      setOverview(summary);
      setTenants(list.items);
      setPlans(list.plans);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar la plataforma");
    }
  }, []);

  useEffect(() => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    getPlatformMe(session.accessToken)
      .then((me) => {
        setAllowed(me.platform_admin);
        if (me.platform_admin) void load();
      })
      .catch(() => setAllowed(false));
  }, [load]);

  const select = (tenant: PlatformTenant) => {
    if (open === tenant.company_id) {
      setOpen(null);
      return;
    }
    setOpen(tenant.company_id);
    setDraft(draftFor(tenant));
    setNotice("");
  };

  const save = async (tenant: PlatformTenant) => {
    const access = readSession()?.accessToken;
    if (!access || !draft) return;
    setBusy(true);
    setError("");
    try {
      const limits = Object.fromEntries(
        Object.entries(draft.limits).filter(([, value]) => value.trim() !== "").map(([key, value]) => [key, value.trim().toLowerCase() === "sin" ? null : Number(value)]),
      ) as Partial<PlanLimits>;
      await updatePlatformTenant(access, tenant.company_id, { plan_key: draft.plan_key, status: draft.status, note: draft.note || null, limits_override: limits });
      setNotice(`${tenant.name}: cambios guardados.`);
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar");
    } finally {
      setBusy(false);
    }
  };

  const pay = async (tenant: PlatformTenant) => {
    const access = readSession()?.accessToken;
    if (!access || !draft) return;
    setBusy(true);
    setError("");
    try {
      await recordPlatformPayment(access, tenant.company_id, {
        amount: Number(draft.amount), currency: draft.currency.toUpperCase(), months: Number(draft.months) || 1, plan_key: draft.plan_key,
      });
      setNotice(`${tenant.name}: pago registrado, plan activo.`);
      setDraft({ ...draft, amount: "" });
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo registrar el pago");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={allowed === null}>
          <section className="agent-module-surface ds-grid-surface ht-surface">
            <section className="ds-panel ht-hero" aria-label="Resumen de la plataforma">
              <div className="ht-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Plataforma
                </p>
                <h2>Empresas, planes y pagos</h2>
                <p>Todas las empresas de la plataforma con su plan, estado y uso del mes. Desde aquí cambias planes, suspendes cuentas, ajustas límites y registras pagos por transferencia.</p>
              </div>
              <dl className="ht-stats">
                <div><dt>Empresas</dt><dd className="ds-mono">{overview ? nf.format(overview.tenants) : "—"}</dd></div>
                <div><dt>Ingreso mensual</dt><dd className="ds-mono">{overview && Object.keys(overview.mrr).length ? Object.entries(overview.mrr).map(([currency, value]) => formatMoney(value, currency)).join(" · ") : "—"}</dd></div>
                <div><dt>Respuestas del mes</dt><dd className="ds-mono">{overview ? nf.format(overview.turns_month) : "—"}</dd></div>
              </dl>
            </section>

            {allowed === false ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-lock" aria-hidden="true" />
                <div><p>Esta sección es solo para administradores de la plataforma (PLATFORM_ADMIN_EMAILS).</p></div>
              </div>
            ) : null}
            {error ? <div className="ds-alert ds-alert--danger" role="alert"><i className="pi pi-exclamation-triangle" aria-hidden="true" /><div><p>{error}</p></div></div> : null}
            {notice ? <div className="ds-alert ht-alert-ok" role="status"><i className="pi pi-check-circle" aria-hidden="true" /><div><p>{notice}</p></div></div> : null}

            {overview && Object.keys(overview.by_status).length ? (
              <div className="pf-chips" aria-label="Empresas por estado">
                {Object.entries(overview.by_status).map(([status, count]) => (
                  <span key={status} className={`pf-chip pl-status is-${status}`}>{STATUS_LABELS[status] ?? status}: {count}</span>
                ))}
              </div>
            ) : null}

            {allowed ? (
              <section className="ds-panel" aria-label="Empresas">
                <table className="pl-table pf-table">
                  <thead>
                    <tr><th>Empresa</th><th>Plan</th><th>Estado</th><th>Respuestas del mes</th><th>Agentes</th><th>Vence</th><th /></tr>
                  </thead>
                  <tbody>
                    {tenants.map((tenant) => (
                      <TenantRow key={tenant.company_id} tenant={tenant} open={open === tenant.company_id} onToggle={() => select(tenant)}>
                        {open === tenant.company_id && draft ? (
                          <div className="pf-editor">
                            <div className="pf-editor-grid">
                              <label className="pl-field"><span>Plan</span>
                                <select value={draft.plan_key} onChange={(event) => setDraft({ ...draft, plan_key: event.target.value })}>
                                  {plans.map((plan) => <option key={plan.key} value={plan.key}>{plan.name}{plan.public ? "" : " (interno)"}</option>)}
                                </select>
                              </label>
                              <label className="pl-field"><span>Estado</span>
                                <select value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value })}>
                                  {EDITABLE_STATUSES.map((status) => <option key={status} value={status}>{STATUS_LABELS[status]}</option>)}
                                </select>
                              </label>
                              {(Object.keys(LIMIT_LABELS) as Array<keyof PlanLimits>).map((key) => (
                                <label key={key} className="pl-field"><span>{LIMIT_LABELS[key]}</span>
                                  <input value={draft.limits[key]} placeholder={tenant.limits[key] === null ? "del plan: sin límite" : `del plan: ${tenant.limits[key]}`}
                                         onChange={(event) => setDraft({ ...draft, limits: { ...draft.limits, [key]: event.target.value } })} />
                                </label>
                              ))}
                              <label className="pl-field pf-wide"><span>Nota interna</span>
                                <input value={draft.note} onChange={(event) => setDraft({ ...draft, note: event.target.value })} />
                              </label>
                            </div>
                            <p className="pl-muted">Límites vacíos = los del plan. Escribe &quot;sin&quot; para quitar el límite.</p>
                            <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy} onClick={() => void save(tenant)}>Guardar cambios</button>
                            <div className="pf-payment">
                              <strong>Registrar pago por transferencia o factura</strong>
                              <div className="pf-editor-grid">
                                <label className="pl-field"><span>Monto</span><input inputMode="decimal" value={draft.amount} onChange={(event) => setDraft({ ...draft, amount: event.target.value })} /></label>
                                <label className="pl-field"><span>Moneda</span><input value={draft.currency} maxLength={3} onChange={(event) => setDraft({ ...draft, currency: event.target.value })} /></label>
                                <label className="pl-field"><span>Meses</span><input inputMode="numeric" value={draft.months} onChange={(event) => setDraft({ ...draft, months: event.target.value })} /></label>
                              </div>
                              <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" disabled={busy || !(Number(draft.amount) > 0)} onClick={() => void pay(tenant)}>Registrar pago</button>
                            </div>
                          </div>
                        ) : null}
                      </TenantRow>
                    ))}
                  </tbody>
                </table>
              </section>
            ) : null}

            {overview && overview.events.length > 0 ? (
              <section className="ds-panel" aria-label="Eventos de pago">
                <h3>Últimos avisos de los medios de pago</h3>
                <table className="pl-table">
                  <thead><tr><th>Fecha</th><th>Medio</th><th>Evento</th><th>Empresa</th><th>Resultado</th></tr></thead>
                  <tbody>
                    {overview.events.map((event) => (
                      <tr key={event.event_key}>
                        <td>{formatDay(event.received_at)}</td>
                        <td>{PROVIDER_LABELS[event.provider] ?? event.provider}</td>
                        <td className="ds-mono">{event.detail ?? event.event_type}</td>
                        <td>{event.company_id ?? "—"}</td>
                        <td className={event.status === "applied" ? "is-ok" : event.status === "unmatched" ? "is-error" : ""}>{event.status}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            ) : null}
          </section>
        </main>
      </div>
    </div>
  );
}

function TenantRow({ tenant, open, onToggle, children }: { tenant: PlatformTenant; open: boolean; onToggle: () => void; children: React.ReactNode }) {
  const quota = tenant.limits.monthly_turns;
  return (
    <>
      <tr className={open ? "is-open" : ""}>
        <td><strong>{tenant.name}</strong><br /><span className="pl-muted ds-mono">{tenant.company_id}</span></td>
        <td>{tenant.plan_name}{tenant.provider ? <><br /><span className="pl-muted">{PROVIDER_LABELS[tenant.provider] ?? tenant.provider}</span></> : null}</td>
        <td className={`pl-status is-${tenant.status}`}>{STATUS_LABELS[tenant.status] ?? tenant.status}</td>
        <td className="ds-mono">{nf.format(tenant.turns_month)}{quota !== null ? ` / ${nf.format(quota)}` : ""}</td>
        <td className="ds-mono">{tenant.agents ?? "—"}{tenant.limits.max_agents !== null ? ` / ${tenant.limits.max_agents}` : ""}</td>
        <td>{formatDay(tenant.status === "trialing" ? tenant.trial_end : tenant.current_period_end)}</td>
        <td><button type="button" className="pl-link" onClick={onToggle}>{open ? "Cerrar" : "Gestionar"}</button></td>
      </tr>
      {open ? (
        <tr className="pf-editor-row"><td colSpan={7}>{children}</td></tr>
      ) : null}
    </>
  );
}
