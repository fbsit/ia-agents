"use client";

import "./deploy.css";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { WhatsAppAgentSummary } from "@/components/whatsapp-agent-summary";
import {
  getAgentWidgetConfig,
  getAgentWhatsAppConfig,
  validateAgentWhatsAppConfig,
  type AgentWidgetConfigPayload,
  type AgentWhatsAppConfigPayload,
  type AgentWhatsAppValidationPayload,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";

type DeployChannel = "web" | "whatsapp" | "telegram";
type Tone = "ok" | "warn" | "danger" | "muted";

const DASH = "—";

function urlHost(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    return new URL(value).host;
  } catch {
    return value;
  }
}

/* ---------- Piezas visuales ---------- */

function PulseRing({ value, size = 64, stroke = 5, done }: { value: number; size?: number; stroke?: number; done: boolean }) {
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  return (
    <span className="dp-ring-wrap" style={{ width: size, height: size }}>
      <svg
        className={`ds-ring ds-ring--cyan${done ? " dp-ring--ok" : ""}`}
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        aria-hidden="true"
      >
        <circle className="ds-ring-track" cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} fill="none" />
        <circle
          className="ds-ring-value"
          cx={size / 2}
          cy={size / 2}
          r={radius}
          strokeWidth={stroke}
          fill="none"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - safe / 100)}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <span className="dp-ring-label">{Math.round(safe)}%</span>
    </span>
  );
}

function StatusPill({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span className={`ds-status ds-status--${tone}`}>
      <span className="ds-status-dot" aria-hidden="true" />
      {label}
    </span>
  );
}

export default function AgentDeployPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;

  const [config, setConfig] = useState<AgentWhatsAppConfigPayload | null>(null);
  const [widgetConfig, setWidgetConfig] = useState<AgentWidgetConfigPayload | null>(null);
  const [validation, setValidation] = useState<AgentWhatsAppValidationPayload | null>(null);
  const [error, setError] = useState("");
  const [activeChannel, setActiveChannel] = useState<DeployChannel>("whatsapp");
  const [copied, setCopied] = useState<{ key: string; ok: boolean } | null>(null);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentOrigin = typeof window !== "undefined" ? window.location.origin : "";

  const loading = !config && !widgetConfig && !error;

  /* ---------- Estado derivado (solo datos reales) ---------- */
  const whatsAppSaved = Boolean(config?.phone_number_id && config?.verify_token);
  const webhookReady = Boolean(config?.webhook_url);
  const checks = [
    { key: "widget", label: "Widget webchat", ok: Boolean(widgetConfig) },
    { key: "credentials", label: "Credenciales WhatsApp", ok: whatsAppSaved },
    { key: "validated", label: "WhatsApp validado", ok: Boolean(validation?.ready) },
    { key: "webhook", label: "Webhook URL", ok: webhookReady },
  ];
  const passed = checks.filter((check) => check.ok).length;
  const pulse = (passed / checks.length) * 100;
  const allReady = passed === checks.length;
  const missing = checks.filter((check) => !check.ok).map((check) => check.label);
  const pulseText = loading
    ? "Cargando estado de canales"
    : allReady
      ? "Listo para producción"
      : `Falta: ${missing[0]}${missing.length > 1 ? ` (+${missing.length - 1})` : ""}`;

  const activeChannels = [widgetConfig ? "Webchat" : null, whatsAppSaved ? "WhatsApp" : null].filter(Boolean) as string[];

  const channelState: Record<DeployChannel, { tone: Tone; chip: string; bar: string }> = {
    web: widgetConfig
      ? { tone: "ok", chip: "Activo", bar: "Webchat operativo" }
      : { tone: "warn", chip: "Pendiente", bar: "Webchat sin configuración" },
    whatsapp: validation?.ready
      ? { tone: "ok", chip: "Activo", bar: "WhatsApp validado" }
      : validation
        ? { tone: "warn", chip: "Pendiente", bar: "WhatsApp con observaciones" }
        : whatsAppSaved
          ? { tone: "warn", chip: "Pendiente", bar: "WhatsApp sin validar" }
          : { tone: "warn", chip: "Pendiente", bar: "WhatsApp sin credenciales" },
    telegram: { tone: "muted", chip: "Próximamente", bar: "Telegram no disponible" },
  };

  const validationPill: { tone: Tone; label: string } = !validation
    ? { tone: "muted", label: "Sin validar" }
    : validation.ready
      ? { tone: "ok", label: "Validado" }
      : { tone: "warn", label: "Con observaciones" };


  const loadConfig = useCallback(async () => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    try {
      const [whatsAppData, widgetData] = await Promise.all([
        getAgentWhatsAppConfig(session.accessToken, params.id, { companyId }),
        getAgentWidgetConfig(session.accessToken, params.id, { companyId }),
      ]);
      setConfig(whatsAppData);
      setWidgetConfig(widgetData);
      // Fase 24: la configuracion se gestiona en la conexion del tenant; aqui solo se lee el reporte de validacion.
      setValidation(await validateAgentWhatsAppConfig(session.accessToken, params.id, { companyId }).catch(() => null));
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudo cargar configuracion de WhatsApp";
      if (isAuthSessionError(message)) {
        clearSession();
        window.location.assign("/");
        return;
      }
      setError(message);
    }
  }, [companyId, params.id]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadConfig(), 0);
    return () => window.clearTimeout(timer);
  }, [loadConfig]);

  useEffect(() => {
    return () => {
      if (copyTimer.current) clearTimeout(copyTimer.current);
    };
  }, []);

  /* ---------- Portapapeles (llamado directo desde el click) ---------- */
  const copyText = async (key: string, text: string) => {
    if (copyTimer.current) clearTimeout(copyTimer.current);
    try {
      await navigator.clipboard.writeText(text);
      setCopied({ key, ok: true });
    } catch {
      setCopied({ key, ok: false });
    }
    copyTimer.current = setTimeout(() => setCopied(null), 1800);
  };

  const copyIcon = (key: string) =>
    copied?.key === key ? (copied.ok ? "pi pi-check" : "pi pi-times") : "pi pi-copy";

  const copyLabel = (key: string, idle = "Copiar") =>
    copied?.key === key ? (copied.ok ? "Copiado" : "No se pudo copiar") : idle;

  const selectChannel = (channel: DeployChannel) => {
    setActiveChannel(channel);
    const target = document.getElementById(`dp-card-${channel}`);
    target?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };

  const widgetHref = widgetConfig
    ? `/widget-test.html?open=1&api_base_url=${encodeURIComponent(currentOrigin)}&widget_id=${encodeURIComponent(widgetConfig.widget_id)}&widget_token=${encodeURIComponent(widgetConfig.widget_token)}`
    : undefined;

  const channelTabs: { key: DeployChannel; label: string; icon: string }[] = [
    { key: "web", label: "Web", icon: "pi pi-globe" },
    { key: "whatsapp", label: "WhatsApp", icon: "pi pi-whatsapp" },
    { key: "telegram", label: "Telegram", icon: "pi pi-send" },
  ];


  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface dp-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="deploy" />

            {/* ---------- Hero ---------- */}
            <section className="ds-panel dp-hero" aria-label="Resumen de deploy del agente">
              <div className="dp-hero-main">
                <span className="dp-hero-icon" aria-hidden="true">
                  <i className="pi pi-sitemap" />
                </span>
                <div className="dp-hero-copy">
                  <h2>Canales y despliegue</h2>
                  <p>Configura los canales del agente, valida la integración de WhatsApp y comparte el widget webchat.</p>
                  <ul className="dp-checks" aria-label="Verificaciones de deploy">
                    {checks.map((check) => (
                      <li key={check.key} className={loading ? "is-loading" : check.ok ? "is-ok" : "is-pending"}>
                        <i className={loading ? "pi pi-circle" : check.ok ? "pi pi-check-circle" : "pi pi-circle"} aria-hidden="true" />
                        {check.label}
                        <span className="kb-sr-only">{loading ? "cargando" : check.ok ? "completo" : "pendiente"}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>

              <div className="dp-pulse" aria-label="Pulso de deploy">
                <PulseRing value={loading ? 0 : pulse} done={allReady} />
                <div className="dp-pulse-copy">
                  <span className="ds-label">Pulso de deploy</span>
                  <strong className="ds-mono">
                    {loading ? DASH : passed}
                    <small>/{checks.length} verificaciones</small>
                  </strong>
                  <span className={`dp-pulse-status dp-pulse-status--${loading ? "muted" : allReady ? "ok" : "warn"}`}>
                    <span className="dp-dot" aria-hidden="true" />
                    {pulseText}
                  </span>
                </div>
              </div>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>No se pudo completar la operación</strong>
                  <span>{error}</span>
                </div>
              </div>
            ) : null}

            {/* ---------- KPIs ---------- */}
            <section className="dp-kpis" aria-label="Indicadores de deploy">
              <article className="ds-metric-card dp-kpi ds-col-3 ds-col-md-4">
                <div className="dp-kpi-top">
                  <p className="ds-label">Canales activos</p>
                  <i className="pi pi-share-alt dp-kpi-icon dp-kpi-icon--cyan" aria-hidden="true" />
                </div>
                <h3 className="dp-kpi-value">
                  {loading ? DASH : activeChannels.length}
                  <span className="dp-kpi-unit"> de 2</span>
                </h3>
                <small>{loading ? "Cargando" : activeChannels.length ? activeChannels.join(" y ") + " configurado" + (activeChannels.length > 1 ? "s" : "") : "Ningún canal configurado"}</small>
              </article>

              <article className="ds-metric-card dp-kpi ds-col-3 ds-col-md-4">
                <div className="dp-kpi-top">
                  <p className="ds-label">Validación WhatsApp</p>
                  <i className="pi pi-verified dp-kpi-icon dp-kpi-icon--emerald" aria-hidden="true" />
                </div>
                <h3 className="dp-kpi-value">
                  <span className={`dp-dot dp-dot--${!validation ? "muted" : validation.ready ? "ok" : "warn"}`} aria-hidden="true" />
                  {!validation ? "Sin validar" : validation.ready ? "Listo" : "Pendiente"}
                </h3>
                <small>
                  {validation
                    ? `${validation.messages.length} ${validation.messages.length === 1 ? "mensaje" : "mensajes"} en la última validación`
                    : "Ejecuta “Validar canal” para comprobarlo"}
                </small>
              </article>

              <article className="ds-metric-card dp-kpi ds-col-3 ds-col-md-4">
                <div className="dp-kpi-top">
                  <p className="ds-label">Widget webchat</p>
                  <i className="pi pi-window-maximize dp-kpi-icon dp-kpi-icon--violet" aria-hidden="true" />
                </div>
                <h3 className="dp-kpi-value">
                  <span className={`dp-dot dp-dot--${loading ? "muted" : widgetConfig ? "ok" : "warn"}`} aria-hidden="true" />
                  {loading ? DASH : widgetConfig ? "Activo" : "Pendiente"}
                </h3>
                <small className="ds-mono">
                  {widgetConfig
                    ? `${widgetConfig.allowed_origins.length} ${widgetConfig.allowed_origins.length === 1 ? "origen" : "orígenes"} · ${widgetConfig.rate_limit_max_requests} req/${widgetConfig.rate_limit_window_seconds}s`
                    : loading
                      ? "Cargando"
                      : "Sin configuración de widget"}
                </small>
              </article>

              <article className="ds-metric-card dp-kpi ds-col-3 ds-col-md-4">
                <div className="dp-kpi-top">
                  <p className="ds-label">Webhook</p>
                  <i className="pi pi-link dp-kpi-icon dp-kpi-icon--amber" aria-hidden="true" />
                </div>
                <h3 className="dp-kpi-value">
                  <span className={`dp-dot dp-dot--${loading ? "muted" : webhookReady ? "ok" : "warn"}`} aria-hidden="true" />
                  {loading ? DASH : webhookReady ? "Configurado" : "Pendiente"}
                </h3>
                <small className="ds-mono dp-ellipsis" title={config?.webhook_url}>
                  {urlHost(config?.webhook_url) ?? (loading ? "Cargando" : "Sin URL de webhook")}
                </small>
              </article>
            </section>

            {/* ---------- Barra de canales ---------- */}
            <section className="ds-panel ds-toolbar-12 dp-bar" aria-label="Canales de deploy">
              <div className="ds-col-8 ds-col-md-full ds-toolbar-start dp-bar-start">
                <div className="pg-segmented dp-segmented" role="group" aria-label="Seleccionar canal">
                  {channelTabs.map((tab) => {
                    const state = channelState[tab.key];
                    const active = activeChannel === tab.key;
                    return (
                      <button
                        key={tab.key}
                        type="button"
                        className={active ? "is-active" : undefined}
                        aria-pressed={active}
                        aria-controls={`dp-card-${tab.key}`}
                        onClick={() => selectChannel(tab.key)}
                      >
                        <i className={tab.icon} aria-hidden="true" />
                        <span>{tab.label}</span>
                        <span className={`dp-chip dp-chip--${loading && tab.key !== "telegram" ? "muted" : state.tone}`}>
                          <span className="dp-chip-dot" aria-hidden="true" />
                          <span className="dp-chip-text">{loading && tab.key !== "telegram" ? "Cargando" : state.chip}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="ds-col-4 ds-col-md-full ds-toolbar-end dp-bar-end">
                <span className={`dp-bar-status dp-bar-status--${loading ? "muted" : channelState[activeChannel].tone}`} role="status">
                  <span className="dp-dot" aria-hidden="true" />
                  {loading ? "Cargando estado del canal" : channelState[activeChannel].bar}
                </span>
              </div>
            </section>

            {/* ---------- Fila principal 8 + 4 ---------- */}
            <div className="dp-row">
              <section
                id="dp-card-whatsapp"
                className={`ds-panel ds-col-8 ds-col-md-full dp-card dp-main${activeChannel === "whatsapp" ? " is-focused" : ""}`}
                aria-label="Parámetros WhatsApp Cloud API"
              >
                <header className="dp-card-head">
                  <span className="dp-card-icon dp-card-icon--emerald" aria-hidden="true">
                    <i className="pi pi-whatsapp" />
                  </span>
                  <div className="dp-card-title">
                    <h2>WhatsApp Cloud API</h2>
                    <p>El número, los tokens y el webhook ahora son una conexión del tenant; aquí ves cuál atiende este agente.</p>
                  </div>
                  <StatusPill tone={validationPill.tone} label={validationPill.label} />
                </header>

                {/* Fase 24: el numero es una conexion del tenant (Tenant > Conexiones > WhatsApp). */}
                <WhatsAppAgentSummary agentId={params.id} companyId={companyId} legacy={config} />
              </section>

              <div className="ds-col-4 ds-col-md-full dp-side">
                <section
                  id="dp-card-web"
                  className={`ds-panel dp-card dp-widget${activeChannel === "web" ? " is-focused" : ""}`}
                  aria-label="Widget Webchat"
                >
                  <header className="dp-card-head dp-card-head--compact">
                    <span className="dp-card-icon dp-card-icon--cyan" aria-hidden="true">
                      <i className="pi pi-code" />
                    </span>
                    <div className="dp-card-title">
                      <h2>Widget Webchat</h2>
                    </div>
                    <StatusPill
                      tone={loading ? "muted" : widgetConfig ? "ok" : "warn"}
                      label={loading ? "Cargando" : widgetConfig ? "Activo" : "Pendiente"}
                    />
                  </header>

                  {widgetConfig ? (
                    <>
                      <p className="dp-muted">Incrusta el chat del agente en cualquier sitio web con este snippet.</p>
                      <div className="dp-snippet">
                        <div className="dp-snippet-head">
                          <span className="ds-label">Snippet de integración</span>
                          <button type="button" className="dp-link-btn" onClick={() => void copyText("snippet", widgetConfig.snippet_html)}>
                            <i className={copyIcon("snippet")} aria-hidden="true" />
                            {copyLabel("snippet")}
                          </button>
                        </div>
                        <pre className="dp-code" tabIndex={0} aria-label="Snippet HTML del widget">
                          <code>{widgetConfig.snippet_html}</code>
                        </pre>
                      </div>

                      <dl className="dp-meta">
                        <div>
                          <dt>Endpoint</dt>
                          <dd className="dp-ellipsis" title={widgetConfig.endpoint_url}>{widgetConfig.endpoint_url}</dd>
                        </div>
                        <div>
                          <dt>Widget ID</dt>
                          <dd className="dp-ellipsis" title={widgetConfig.widget_id}>{widgetConfig.widget_id}</dd>
                        </div>
                        <div>
                          <dt>Orígenes</dt>
                          <dd className="dp-ellipsis" title={widgetConfig.allowed_origins.join(", ")}>
                            {widgetConfig.allowed_origins.length ? widgetConfig.allowed_origins.join(", ") : "Ninguno configurado"}
                          </dd>
                        </div>
                        <div>
                          <dt>Rate limit</dt>
                          <dd>
                            {widgetConfig.rate_limit_max_requests} req / {widgetConfig.rate_limit_window_seconds}s
                          </dd>
                        </div>
                      </dl>

                      <a className="ds-btn ds-btn--outline dp-btn dp-btn--block" href={widgetHref} target="_blank" rel="noopener noreferrer">
                        Abrir chat web
                        <i className="pi pi-external-link" aria-hidden="true" />
                      </a>
                    </>
                  ) : (
                    <p className="dp-muted">
                      {loading ? "Cargando configuración del widget." : "No hay configuración de widget disponible para este agente."}
                    </p>
                  )}
                </section>

                <section
                  id="dp-card-telegram"
                  className={`ds-panel dp-card dp-telegram${activeChannel === "telegram" ? " is-focused" : ""}`}
                  aria-label="Telegram"
                >
                  <header className="dp-card-head dp-card-head--compact">
                    <span className="dp-card-icon dp-card-icon--violet" aria-hidden="true">
                      <i className="pi pi-send" />
                    </span>
                    <div className="dp-card-title">
                      <h2>Telegram</h2>
                    </div>
                    <StatusPill tone="muted" label="Próximamente" />
                  </header>
                  <p className="dp-muted">
                    Este canal todavía no está habilitado en este entorno. Cuando esté disponible podrás conectar un bot de Telegram al
                    agente desde aquí.
                  </p>
                </section>
              </div>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
