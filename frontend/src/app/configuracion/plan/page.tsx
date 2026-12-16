"use client";

/* Plan y facturacion de la empresa: plan vigente y uso del mes, planes por moneda, contratar con el medio de pago
   que corresponda (Stripe, Mercado Pago o transferencia) y pagos registrados. Contratar o cancelar requiere rol admin. */

import "../../agents/[id]/herramientas/herramientas.css";
import "./plan.css";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  type BillingView,
  type CheckoutResult,
  type Plan,
  PROVIDER_LABELS,
  STATUS_LABELS,
  cancelSubscription,
  formatDay,
  formatMoney,
  getBilling,
  startCheckout,
} from "@/lib/billing-api";
import { type OrganizationPayload, listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

const nf = new Intl.NumberFormat("es-CL");

function limitText(value: number | null, unit: string): string {
  return value === null ? `Sin límite de ${unit}` : `${nf.format(value)} ${unit}`;
}

function Meter({ label, used, limit }: { label: string; used: number; limit: number | null }) {
  const percent = limit ? Math.min(100, (used / limit) * 100) : 0;
  const tone = !limit ? "ok" : percent >= 100 ? "limit" : percent >= 80 ? "warning" : "ok";
  return (
    <div className="pl-meter">
      <div className="pl-meter-row">
        <span>{label}</span>
        <span className="ds-mono">
          {nf.format(used)}
          {limit !== null ? ` de ${nf.format(limit)}` : " · sin límite"}
        </span>
      </div>
      {limit !== null ? (
        <div className={`pl-meter-bar is-${tone}`} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)} aria-label={label}>
          <span style={{ width: `${percent}%` }} />
        </div>
      ) : null}
    </div>
  );
}

export default function PlanPage() {
  const search = useSearchParams();
  const [orgs, setOrgs] = useState<OrganizationPayload[]>([]);
  const [companyId, setCompanyId] = useState(search.get("company_id") ?? "");
  const [view, setView] = useState<BillingView | null>(null);
  const [currency, setCurrency] = useState("");
  const [provider, setProvider] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(search.get("pago") === "ok" ? "Recibimos tu pago. El plan se activa en cuanto el medio de pago lo confirme (unos segundos)." : "");
  const [instructions, setInstructions] = useState<CheckoutResult | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);

  const org = useMemo(() => orgs.find((item) => item.company_id === companyId) ?? null, [orgs, companyId]);
  const scope = useMemo(() => ({ companyId: companyId || undefined, orgId: org?.org_id }), [companyId, org]);
  const isAdmin = org?.role === "admin";

  const load = useCallback(async () => {
    const access = readSession()?.accessToken;
    if (!access || !companyId) return;
    try {
      const payload = await getBilling(access, scope);
      setView(payload);
      setCurrency((current) => current || payload.subscription.currency || (payload.currencies.includes("CLP") ? "CLP" : payload.currencies[0] || "USD"));
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar el plan");
    }
  }, [companyId, scope]);

  useEffect(() => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }
    setEmail((current) => current || session.email || "");
    listOrganizations(session.accessToken)
      .then((items) => {
        setOrgs(items);
        setCompanyId((current) => current || items[0]?.company_id || "");
      })
      .catch((exc: unknown) => setError(exc instanceof Error ? exc.message : "No se pudieron cargar tus organizaciones"));
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const providers = view?.providers[currency] ?? [];
  const chosenProvider = providers.some((item) => item.key === provider) ? provider : providers[0]?.key ?? "";

  const contract = async (plan: Plan) => {
    const access = readSession()?.accessToken;
    if (!access) return;
    setBusy(plan.key);
    setError("");
    setInstructions(null);
    try {
      const back = `${window.location.origin}/configuracion/plan?company_id=${encodeURIComponent(companyId)}`;
      const result = await startCheckout(access, scope, {
        plan_key: plan.key, currency, provider: chosenProvider || undefined, email: email || undefined,
        success_url: `${back}&pago=ok`, cancel_url: back,
      });
      if (result.url) {
        window.location.assign(result.url);
        return;
      }
      setInstructions(result);
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo iniciar el pago");
    } finally {
      setBusy(null);
    }
  };

  const cancel = async () => {
    const access = readSession()?.accessToken;
    if (!access) return;
    setBusy("cancel");
    try {
      await cancelSubscription(access, scope);
      setNotice("Tu suscripción se cancelará al final del periodo pagado.");
      setConfirmCancel(false);
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cancelar");
    } finally {
      setBusy(null);
    }
  };

  const sub = view?.subscription;
  const status = sub?.effective_status ?? "";
  const canCancel = sub && !sub.implicit && sub.provider && ["active", "past_due"].includes(sub.status) && !sub.cancel_at_period_end;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={!view}>
          <section className="agent-module-surface ds-grid-surface ht-surface">
            <section className="ds-panel ht-hero" aria-label="Plan actual">
              <div className="ht-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Empresa · Plan y facturación
                </p>
                <h2>{view ? `Plan ${view.plan.name}` : "Plan"}</h2>
                <p>{view?.plan.description ?? "Cargando tu plan…"}</p>
                {orgs.length > 1 ? (
                  <label className="pl-org">
                    <span>Empresa</span>
                    <select value={companyId} onChange={(event) => { setCompanyId(event.target.value); setView(null); setCurrency(""); }}>
                      {orgs.map((item) => (
                        <option key={item.company_id} value={item.company_id}>{item.name}</option>
                      ))}
                    </select>
                  </label>
                ) : null}
              </div>
              <dl className="ht-stats">
                <div>
                  <dt>Estado</dt>
                  <dd className={`pl-status is-${status}`}>{STATUS_LABELS[status] ?? status ?? "—"}</dd>
                </div>
                <div>
                  <dt>{sub?.trial_end && status === "trialing" ? "Prueba hasta" : sub?.cancel_at_period_end ? "Termina el" : "Próximo cobro"}</dt>
                  <dd className="ds-mono">{formatDay(sub?.trial_end && status === "trialing" ? sub.trial_end : sub?.current_period_end ?? null)}</dd>
                </div>
                <div>
                  <dt>Medio de pago</dt>
                  <dd>{sub?.provider ? PROVIDER_LABELS[sub.provider] ?? sub.provider : "—"}</dd>
                </div>
              </dl>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div><p>{error}</p></div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert ht-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div><p>{notice}</p></div>
              </div>
            ) : null}
            {instructions ? (
              <div className="ds-alert" role="status">
                <i className="pi pi-info-circle" aria-hidden="true" />
                <div>
                  <strong>Pago por {PROVIDER_LABELS[instructions.provider] ?? instructions.provider}: {formatMoney(instructions.amount, instructions.currency)} al mes</strong>
                  <p>{instructions.instructions}</p>
                </div>
              </div>
            ) : null}
            {status === "past_due" || status === "trial_expired" || status === "suspended" ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-lock" aria-hidden="true" />
                <div>
                  <p>
                    {status === "trial_expired" ? "Tu prueba terminó: los agentes dejaron de responder. Elige un plan para seguir." : status === "past_due"
                      ? "Hay un pago pendiente. Si no se regulariza en unos días, los agentes dejan de responder."
                      : "La cuenta está suspendida: los agentes no responden. Escríbenos para reactivarla."}
                  </p>
                </div>
              </div>
            ) : null}

            {view ? (
              <section className="ds-panel pl-usage" aria-label="Uso del mes">
                <h3>Uso de {view.usage.month}</h3>
                <Meter label="Respuestas de los agentes" used={view.usage.turns} limit={view.limits.monthly_turns} />
                <Meter label="Agentes" used={view.usage.agents ?? 0} limit={view.limits.max_agents} />
                <p className="pl-muted">
                  Protección contra abuso: hasta {limitText(view.limits.end_user_per_minute, "mensajes por minuto")} de un mismo cliente y{" "}
                  {limitText(view.limits.tenant_per_minute, "mensajes por minuto")} en total.
                </p>
              </section>
            ) : null}

            {view ? (
              <section className="ds-panel pl-plans" aria-label="Planes">
                <div className="pl-plans-head">
                  <h3>Planes</h3>
                  <div className="pl-controls">
                    <div className="pl-currency" role="group" aria-label="Moneda">
                      {view.currencies.map((item) => (
                        <button key={item} type="button" className={item === currency ? "is-active" : ""} onClick={() => setCurrency(item)}>{item}</button>
                      ))}
                    </div>
                    {providers.length > 1 ? (
                      <label className="pl-field">
                        <span>Pagar con</span>
                        <select value={chosenProvider} onChange={(event) => setProvider(event.target.value)}>
                          {providers.map((item) => <option key={item.key} value={item.key}>{PROVIDER_LABELS[item.key] ?? item.name}</option>)}
                        </select>
                      </label>
                    ) : null}
                    <label className="pl-field">
                      <span>Correo de facturación</span>
                      <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} placeholder="tu@empresa.cl" />
                    </label>
                  </div>
                </div>
                {providers.length === 0 ? <p className="pl-muted">No hay un medio de pago configurado para {currency}. Elige otra moneda.</p> : null}
                <div className="pl-grid">
                  {view.plans.map((plan) => {
                    const price = plan.prices[currency];
                    const current = plan.key === view.subscription.plan_key && status === "active";
                    const pending = plan.key === view.subscription.pending_plan_key;
                    return (
                      <article key={plan.key} className={`pl-card${current ? " is-current" : ""}`}>
                        <header>
                          <h4>{plan.name}</h4>
                          {current ? <span className="pl-badge">Plan actual</span> : pending ? <span className="pl-badge is-pending">Pago pendiente</span> : null}
                        </header>
                        <p className="pl-price">
                          {price !== undefined ? <><strong>{formatMoney(price, currency)}</strong> <span>/ mes</span></> : <span className="pl-muted">Sin precio en {currency}</span>}
                        </p>
                        <p className="pl-desc">{plan.description}</p>
                        <ul>
                          <li>{plan.limits.max_agents === null ? "Agentes ilimitados" : `${plan.limits.max_agents} agente${plan.limits.max_agents === 1 ? "" : "s"}`}</li>
                          <li>{limitText(plan.limits.monthly_turns, "respuestas al mes")}</li>
                          <li>Web, WhatsApp, voz, memoria y herramientas</li>
                        </ul>
                        <button
                          type="button"
                          className="ds-btn ds-btn--primary ds-btn--sm"
                          disabled={current || price === undefined || !chosenProvider || busy !== null || !isAdmin}
                          title={!isAdmin ? "Solo un administrador de la empresa puede contratar" : undefined}
                          onClick={() => void contract(plan)}
                        >
                          <i className={busy === plan.key ? "pi pi-spin pi-spinner" : "pi pi-credit-card"} aria-hidden="true" />
                          {current ? "Contratado" : "Contratar"}
                        </button>
                      </article>
                    );
                  })}
                </div>
                <p className="pl-muted">¿Necesitas más agentes, volumen o pago por factura? Escríbenos y armamos un plan Empresa.</p>
              </section>
            ) : null}

            {view && view.payments.length > 0 ? (
              <section className="ds-panel" aria-label="Pagos">
                <h3>Pagos</h3>
                <table className="pl-table">
                  <thead>
                    <tr><th>Fecha</th><th>Monto</th><th>Medio</th><th>Estado</th><th>Cubre hasta</th></tr>
                  </thead>
                  <tbody>
                    {view.payments.map((payment) => (
                      <tr key={payment.payment_id}>
                        <td>{formatDay(payment.created_at)}</td>
                        <td className="ds-mono">{formatMoney(payment.amount, payment.currency || "USD")}</td>
                        <td>{PROVIDER_LABELS[payment.provider] ?? payment.provider}</td>
                        <td className={payment.status === "succeeded" ? "is-ok" : "is-error"}>{payment.status === "succeeded" ? "Pagado" : "Rechazado"}</td>
                        <td>{formatDay(payment.period_end)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            ) : null}

            {canCancel && isAdmin ? (
              <section className="ds-panel pl-cancel" aria-label="Cancelar suscripción">
                {confirmCancel ? (
                  <>
                    <p>Tu plan sigue activo hasta {formatDay(sub?.current_period_end ?? null)} y no se volverá a cobrar. ¿Confirmas?</p>
                    <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => void cancel()} disabled={busy !== null}>Sí, cancelar</button>
                    <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => setConfirmCancel(false)}>No</button>
                  </>
                ) : (
                  <button type="button" className="pl-link" onClick={() => setConfirmCancel(true)}>Cancelar suscripción</button>
                )}
              </section>
            ) : null}
          </section>
        </main>
      </div>
    </div>
  );
}
