"use client";

import "./herramientas.css";
import "./herramientas-acciones.css";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { CommercePanel } from "@/components/commerce-panel";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  type AgentToolsConfig,
  type AgentToolsPayload,
  type ConnectorToolPayload,
  type ToolLimits,
  type ToolOutput,
  getAgentTools,
  provisionStandardActions,
  saveAgentTools,
} from "@/lib/agent-tools-api";
import { tenantConnectionsHref } from "@/lib/connections-api";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

/* Principio (fase 19): herramientas sueltas para CONSULTAR, flujos para ACTUAR. */

const FAMILY_META: Record<ConnectorToolPayload["family"], { label: string; icon: string; scopes: string[] }> = {
  gmail: { label: "Gmail", icon: "pi-envelope", scopes: ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.modify"] },
  calendar: { label: "Google Calendar", icon: "pi-calendar", scopes: ["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"] },
  drive: { label: "Google Drive", icon: "pi-folder", scopes: ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file"] },
  sheets: { label: "Google Sheets", icon: "pi-table", scopes: ["https://www.googleapis.com/auth/spreadsheets"] },
  slack: { label: "Slack", icon: "pi-comments", scopes: [] },
};
const PROVIDER_LABEL = { gmail: "Google Workspace", slack: "Slack" } as const;
const LIST_TOOLS = new Set(["gmail.search", "google.calendar.list_events", "google.calendar.find_free_slots", "google.drive.search_files", "google.sheets.read_range", "google.sheets.find_rows", "slack.list_channels"]);
const DEFAULT_TEMPLATES: Record<string, string> = {
  "gmail.search": "• {from_name} — {subject} ({date_relative}): {snippet}",
  "google.calendar.list_events": "• {title}: {start_label}",
  "google.calendar.find_free_slots": "• {start_label} a {end_label}",
  "google.drive.search_files": "• {name} ({modified_relative}) {link}",
  "google.sheets.read_range": "• {row}",
  "google.sheets.find_rows": "• {row}",
  "slack.list_channels": "• #{name}",
};

type Expanded = Record<string, boolean>;

function numberOrUndefined(value: string): number | undefined {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : undefined;
}

function listText(value: string[] | undefined): string {
  return (value ?? []).join(", ");
}

function parseList(value: string): string[] | undefined {
  const items = value.split(/[,\n]/).map((item) => item.trim()).filter(Boolean);
  return items.length ? items : undefined;
}

export default function AgentToolsPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const [data, setData] = useState<AgentToolsPayload | null>(null);
  const [draft, setDraft] = useState<AgentToolsConfig>({ flows: [], connector_tools: [], connections: {}, bindings: {}, limits: {}, output: {} });
  const [orgId, setOrgId] = useState<string | null>(searchParams.get("org_id"));
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [provisioning, setProvisioning] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Expanded>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const applyPayload = (payload: AgentToolsPayload) => {
    setData(payload);
    setDraft({
      flows: payload.config.flows,
      connector_tools: payload.config.connector_tools,
      skills: payload.config.skills ?? [],
      connections: payload.config.connections,
      bindings: payload.config.bindings ?? {},
      limits: payload.config.limits ?? {},
      output: payload.config.output ?? {},
    });
  };

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    setLoading(true);
    try {
      const payload = await getAgentTools(session.accessToken, params.id, { companyId });
      applyPayload(payload);
      if (!orgId) {
        const orgs = await listOrganizations(session.accessToken);
        setOrgId(orgs.find((item) => item.company_id === companyId)?.org_id ?? payload.connections[0]?.org_id ?? null);
      }
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar las herramientas");
    } finally {
      setLoading(false);
    }
  }, [params.id, companyId, orgId, router]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const save = async (next: AgentToolsConfig = draft, message = "Herramientas guardadas") => {
    const session = readSession();
    if (!session) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      const payload = await saveAgentTools(session.accessToken, params.id, { companyId }, next);
      applyPayload(payload);
      setNotice(`${message}: ${payload.active_tools.length} activa(s).`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar");
    } finally {
      setSaving(false);
    }
  };

  const tools = useMemo(() => data?.connector_tools ?? [], [data]);
  const reads = tools.filter((tool) => tool.side_effect === "read");
  const writes = tools.filter((tool) => tool.side_effect === "write");
  const families = (list: ConnectorToolPayload[]) => {
    const result = new Map<ConnectorToolPayload["family"], ConnectorToolPayload[]>();
    list.forEach((tool) => result.set(tool.family, [...(result.get(tool.family) ?? []), tool]));
    return Array.from(result.entries());
  };
  const accounts = (provider: "gmail" | "slack") => (data?.connections ?? []).filter((item) => item.provider === provider && item.status !== "revoked");
  const selectedScopes = (provider: "gmail" | "slack") => new Set((data?.connections ?? []).find((item) => item.connection_id === draft.connections[provider])?.scopes ?? []);
  const compatibleFlows = (type: string) => (data?.flows ?? []).filter((flow) => flow.action_tag === type && flow.side_effect === "write");
  const freeFlows = (data?.flows ?? []).filter((flow) => !flow.action_tag);
  const flowHref = (flowId: string) => `/flows/${flowId}${orgId ? `?org=${encodeURIComponent(orgId)}` : ""}`;

  const setLimit = (key: string, patch: Partial<ToolLimits>) =>
    setDraft((current) => ({ ...current, limits: { ...current.limits, [key]: { ...(current.limits[key] ?? {}), ...patch } } }));
  const setOutput = (key: string, patch: Partial<ToolOutput>) =>
    setDraft((current) => ({ ...current, output: { ...current.output, [key]: { ...(current.output[key] ?? { mode: "cards" }), ...patch } as ToolOutput } }));
  const toggleRead = (type: string, on: boolean) =>
    setDraft((current) => ({ ...current, connector_tools: on ? Array.from(new Set([...current.connector_tools, type])) : current.connector_tools.filter((item) => item !== type) }));
  const setBinding = (type: string, flowId: string) =>
    setDraft((current) => {
      const bindings = { ...current.bindings };
      if (flowId) {
        bindings[type] = flowId;
      } else {
        delete bindings[type];
      }
      return { ...current, bindings };
    });

  const provision = async (actions?: string[]) => {
    const session = readSession();
    if (!session || !orgId || !companyId) {
      setError("No se pudo determinar el tenant del agente");
      return;
    }
    setProvisioning(actions?.[0] ?? "all");
    setError("");
    try {
      const result = await provisionStandardActions(session.accessToken, { orgId, companyId }, draft.connections, actions);
      const refreshed = await getAgentTools(session.accessToken, params.id, { companyId });
      setData(refreshed);
      const bindings = { ...draft.bindings };
      result.items.forEach((item) => {
        bindings[item.action] = item.flow_id;
      });
      const counts = result.items.reduce((acc, item) => ({ ...acc, [item.outcome]: (acc[item.outcome] ?? 0) + 1 }), {} as Record<string, number>);
      const warnings = result.items.flatMap((item) => item.warnings);
      await save({ ...draft, bindings }, `Acciones estándar: ${counts.created ?? 0} creadas, ${counts.updated ?? 0} actualizadas, ${counts.unchanged ?? 0} sin cambios${result.skipped.length ? `, ${result.skipped.length} omitidas (sin cuenta)` : ""}${warnings.length ? ` · ${warnings.join(" · ")}` : ""}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron crear las acciones estándar");
    } finally {
      setProvisioning(null);
    }
  };

  const usage = (key: string) => {
    const used = data?.usage_today?.[key] ?? 0;
    const limit = draft.limits[key]?.per_day;
    return (
      <span className="ha-usage ds-mono" title={`Uso de hoy (zona ${data?.limits_timezone ?? "America/Santiago"})`}>
        hoy {used}
        {limit ? `/${limit}` : ""}
      </span>
    );
  };

  const limitsPanel = (key: string, kind: "read" | "write") => {
    const limits = draft.limits[key] ?? {};
    const output = draft.output[key];
    return (
      <div className="ha-panel" data-testid={`limits-${key}`}>
        <div className="ha-fields">
          <label className="ha-field">
            <span>Máx. por conversación</span>
            <input className="ht-input" type="number" min={0} value={limits.per_conversation ?? ""} onChange={(e) => setLimit(key, { per_conversation: numberOrUndefined(e.target.value) })} />
          </label>
          <label className="ha-field">
            <span>Máx. por día</span>
            <input className="ht-input" type="number" min={0} value={limits.per_day ?? ""} onChange={(e) => setLimit(key, { per_day: numberOrUndefined(e.target.value) })} />
          </label>
          {kind === "read" && !key.startsWith("skill:") && key !== "slack.get_user" && key !== "gmail.get" && key !== "google.drive.get_file_text" ? (
            <label className="ha-field">
              <span>Máx. resultados</span>
              <input className="ht-input" type="number" min={0} value={limits.max_results ?? ""} onChange={(e) => setLimit(key, { max_results: numberOrUndefined(e.target.value) })} />
            </label>
          ) : null}
          {key === "gmail.send" || key === "gmail.reply" ? (
            <>
              <label className="ha-field ha-field--wide">
                <span>Destinatarios permitidos (dominios @empresa.cl o correos; vacío = cualquiera)</span>
                <input className="ht-input" defaultValue={listText(limits.allowed_recipients)} onBlur={(e) => setLimit(key, { allowed_recipients: parseList(e.target.value) })} />
              </label>
              <label className="ha-field">
                <span>Máx. destinatarios</span>
                <input className="ht-input" type="number" min={0} value={limits.max_recipients ?? ""} onChange={(e) => setLimit(key, { max_recipients: numberOrUndefined(e.target.value) })} />
              </label>
            </>
          ) : null}
          {key === "slack.post_message" || key === "slack.reply_thread" ? (
            <label className="ha-field ha-field--wide">
              <span>Canales permitidos (ids o nombres; vacío = cualquiera)</span>
              <input className="ht-input" defaultValue={listText(limits.allowed_channels)} onBlur={(e) => setLimit(key, { allowed_channels: parseList(e.target.value) })} />
            </label>
          ) : null}
          {key === "google.calendar.create_event" ? (
            <>
              <label className="ha-field">
                <span>Máx. asistentes</span>
                <input className="ht-input" type="number" min={0} value={limits.max_attendees ?? ""} onChange={(e) => setLimit(key, { max_attendees: numberOrUndefined(e.target.value) })} />
              </label>
              <label className="ha-check">
                <input type="checkbox" checked={limits.working_hours_only === true} onChange={(e) => setLimit(key, { working_hours_only: e.target.checked || undefined })} />
                Solo horario laboral (lun-vie 09:00-18:00)
              </label>
            </>
          ) : null}
          {key.startsWith("google.sheets.") ? (
            <label className="ha-field ha-field--wide">
              <span>Planillas permitidas (spreadsheet_id; vacío = cualquiera)</span>
              <input className="ht-input" defaultValue={listText(limits.allowed_spreadsheets)} onBlur={(e) => setLimit(key, { allowed_spreadsheets: parseList(e.target.value) })} />
            </label>
          ) : null}
        </div>
        {kind === "read" && LIST_TOOLS.has(key) ? (
          <div className="ha-fields">
            <label className="ha-field">
              <span>Formato de salida</span>
              <select className="ht-input" value={output?.mode ?? "cards"} onChange={(e) => setOutput(key, { mode: e.target.value as ToolOutput["mode"] })}>
                <option value="cards">Tarjetas</option>
                <option value="template">Texto con plantilla</option>
                <option value="free">Libre (decide el LLM)</option>
              </select>
            </label>
            <label className="ha-field">
              <span>Máx. ítems</span>
              <input className="ht-input" type="number" min={1} max={50} value={output?.max_items ?? ""} placeholder="5" onChange={(e) => setOutput(key, { max_items: numberOrUndefined(e.target.value) })} />
            </label>
            {output?.mode === "template" ? (
              <label className="ha-field ha-field--wide">
                <span>Plantilla (campos entre llaves)</span>
                <input className="ht-input ds-mono" value={output.template ?? DEFAULT_TEMPLATES[key] ?? ""} onChange={(e) => setOutput(key, { template: e.target.value })} />
              </label>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  };

  const enabledSkills = draft.skills ?? [];
  const enabledCount = draft.connector_tools.length + Object.keys(draft.bindings).length + draft.flows.length + enabledSkills.length;
  const toggleSkill = (key: string, on: boolean) =>
    setDraft((current) => {
      const skills = current.skills ?? [];
      return { ...current, skills: on ? Array.from(new Set([...skills, key])) : skills.filter((item) => item !== key) };
    });
  const unbound = data?.config.unbound_writes ?? [];

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface ht-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="herramientas" />

            <section className="ds-panel ht-hero" aria-label="Resumen de herramientas">
              <div className="ht-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Herramientas
                </p>
                <h2>Consultas sueltas, acciones vía flujo</h2>
                <p>
                  Las <strong>consultas</strong> (buscar correos, ver agenda, leer archivos) se usan directo. Las <strong>acciones</strong> que escriben (enviar,
                  agendar, publicar, registrar) solo corren mediante un flujo publicado del tenant, siempre con confirmación del usuario, límites y cuentas de{" "}
                  <strong>este tenant</strong>.
                </p>
              </div>
              <dl className="ht-stats">
                <div>
                  <dt>Habilitadas</dt>
                  <dd className="ds-mono">{enabledCount}</dd>
                </div>
                <div>
                  <dt>Acciones</dt>
                  <dd className="ds-mono">{Object.keys(draft.bindings).length}</dd>
                </div>
                <div>
                  <dt>LLM</dt>
                  <dd className="ds-mono">{data ? (data.llm.available ? data.llm.provider ?? "sí" : "no") : "—"}</dd>
                </div>
              </dl>
            </section>

            {data && !data.llm.available ? (
              <div className="ds-alert ht-alert-warn" role="status" data-testid="tools-llm-warning">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>Sin proveedor LLM: las herramientas no se usarán</strong>
                  <p>
                    Configura una API key de OpenAI o Anthropic en <Link href="/configuracion">Configuración</Link>. Mientras tanto el agente responde en modo extractivo.
                  </p>
                </div>
              </div>
            ) : null}
            {unbound.length ? (
              <div className="ds-alert ht-alert-warn" role="status">
                <i className="pi pi-link" aria-hidden="true" />
                <div>
                  <strong>Requiere flujo asociado</strong>
                  <p>Estas acciones estaban habilitadas sueltas y quedaron apagadas hasta asociarles un flujo: {unbound.join(", ")}.</p>
                </div>
              </div>
            ) : null}
            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <p>{error}</p>
                </div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert ht-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <p>{notice}</p>
                </div>
              </div>
            ) : null}

            <CommercePanel agentId={params.id} companyId={companyId} orgId={orgId} />

            <section className="ds-panel ha-accounts" aria-label="Cuentas del tenant">
              {(["gmail", "slack"] as const).map((provider) => (
                <label key={provider} className="ht-account">
                  <span className="ht-sub">Cuenta de {PROVIDER_LABEL[provider]} (del tenant)</span>
                  <select
                    className="ht-input"
                    value={draft.connections[provider] ?? ""}
                    onChange={(event) => setDraft((current) => ({ ...current, connections: { ...current.connections, [provider]: event.target.value || undefined } }))}
                  >
                    <option value="">{accounts(provider).length === 0 ? "Sin cuentas conectadas" : "Elegir cuenta"}</option>
                    {accounts(provider).map((item) => (
                      <option key={item.connection_id} value={item.connection_id}>
                        {item.account_label}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
              <div className="ha-accounts-actions">
                <Link href={tenantConnectionsHref(orgId)} className="ht-link">
                  Cuentas del tenant
                </Link>
                <button
                  type="button"
                  className="ds-btn ds-btn--secondary ht-btn"
                  disabled={provisioning !== null || (!draft.connections.gmail && !draft.connections.slack)}
                  title="Crea o actualiza y publica un flujo estándar por cada acción de escritura con la cuenta elegida, y los asocia a este agente"
                  onClick={() => void provision()}
                  data-testid="provision-all"
                >
                  <i className={provisioning === "all" ? "pi pi-spin pi-spinner" : "pi pi-bolt"} aria-hidden="true" /> Crear todas las acciones estándar
                </button>
              </div>
            </section>

            <div className="ht-grid">
              <section className="ds-panel ht-panel ha-col-12" aria-label="Acciones vía flujo" data-testid="write-actions">
                <header className="ht-panel-head">
                  <span className="ds-label">Acciones (escriben) · vía flujo publicado · confirmación obligatoria</span>
                </header>
                {families(writes).map(([family, list]) => {
                  const meta = FAMILY_META[family];
                  return (
                    <div key={family} className="ht-family">
                      <div className="ht-family-head">
                        <i className={`pi ${meta.icon}`} aria-hidden="true" />
                        <strong>{meta.label}</strong>
                      </div>
                      <ul className="ht-list ht-list--compact">
                        {list.map((tool) => {
                          const bound = draft.bindings[tool.type];
                          const options = compatibleFlows(tool.type);
                          const boundFlow = options.find((flow) => flow.flow_id === bound);
                          return (
                            <li key={tool.type} className="ha-row" data-action={tool.type}>
                              <div className="ha-row-main">
                                <span className="ha-name">
                                  <strong>{tool.label}</strong>
                                  <span className="ht-sub">{boundFlow ? `herramienta ${boundFlow.tool_name}` : "Sin flujo: el agente no puede ejecutarla"}</span>
                                </span>
                                <select className="ht-input ha-bind" aria-label={`Flujo para ${tool.label}`} value={bound ?? ""} onChange={(e) => setBinding(tool.type, e.target.value)}>
                                  <option value="">{options.length ? "Sin asociar (deshabilitada)" : "No hay flujos compatibles"}</option>
                                  {options.map((flow) => (
                                    <option key={flow.flow_id} value={flow.flow_id}>
                                      {flow.flow_name ?? flow.tool_name} · v{flow.version}
                                    </option>
                                  ))}
                                </select>
                                {boundFlow ? (
                                  <Link className="ht-link" href={flowHref(boundFlow.flow_id)}>
                                    Abrir flujo
                                  </Link>
                                ) : (
                                  <button
                                    type="button"
                                    className="ds-btn ds-btn--outline ds-btn--sm ht-btn"
                                    disabled={provisioning !== null || !draft.connections[tool.provider]}
                                    title={draft.connections[tool.provider] ? "Crea y publica el flujo estándar de esta acción" : `Elige la cuenta de ${PROVIDER_LABEL[tool.provider]}`}
                                    onClick={() => void provision([tool.type])}
                                  >
                                    <i className={provisioning === tool.type ? "pi pi-spin pi-spinner" : "pi pi-plus"} aria-hidden="true" /> Crear flujo estándar
                                  </button>
                                )}
                                {usage(tool.type)}
                                <button type="button" className="ha-expand" aria-expanded={!!expanded[tool.type]} onClick={() => setExpanded((c) => ({ ...c, [tool.type]: !c[tool.type] }))}>
                                  Límites <i className={`pi ${expanded[tool.type] ? "pi-chevron-up" : "pi-chevron-down"}`} aria-hidden="true" />
                                </button>
                              </div>
                              {expanded[tool.type] ? limitsPanel(tool.type, "write") : null}
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  );
                })}
              </section>

              <section className="ds-panel ht-panel ha-col-12" aria-label="Consultas" data-testid="read-tools">
                <header className="ht-panel-head">
                  <span className="ds-label">Consultas (leen) · herramientas sueltas</span>
                </header>
                {families(reads).map(([family, list]) => {
                  const meta = FAMILY_META[family];
                  const provider = list[0].provider;
                  const account = draft.connections[provider];
                  const scopes = selectedScopes(provider);
                  const missingScope = provider === "gmail" && account && meta.scopes.length > 0 && !meta.scopes.some((scope) => scopes.has(scope));
                  return (
                    <div key={family} className="ht-family">
                      <div className="ht-family-head">
                        <i className={`pi ${meta.icon}`} aria-hidden="true" />
                        <strong>{meta.label}</strong>
                        {!account ? <span className="ht-sub">Elige la cuenta de {PROVIDER_LABEL[provider]} para habilitar</span> : null}
                        {missingScope ? (
                          <span className="ht-warn">
                            Sin permiso de {meta.label}: <Link href={tenantConnectionsHref(orgId)}>Ampliar permisos</Link>
                          </span>
                        ) : null}
                      </div>
                      <ul className="ht-list ht-list--compact">
                        {list.map((tool) => (
                          <li key={tool.type} className="ha-row" data-tool={tool.type}>
                            <div className="ha-row-main">
                              <label className="ht-check ha-name">
                                <input
                                  type="checkbox"
                                  disabled={!account && !draft.connector_tools.includes(tool.type)}
                                  checked={draft.connector_tools.includes(tool.type)}
                                  onChange={(e) => toggleRead(tool.type, e.target.checked)}
                                />
                                <span>
                                  <strong>{tool.label}</strong>
                                  <span className="ht-sub">{tool.description}</span>
                                </span>
                              </label>
                              <span className="ha-format ds-mono">
                                {LIST_TOOLS.has(tool.type) ? { cards: "tarjetas", template: "plantilla", free: "libre" }[draft.output[tool.type]?.mode ?? "cards"] : ""}
                              </span>
                              {usage(tool.type)}
                              <button type="button" className="ha-expand" aria-expanded={!!expanded[tool.type]} onClick={() => setExpanded((c) => ({ ...c, [tool.type]: !c[tool.type] }))}>
                                Límites y formato <i className={`pi ${expanded[tool.type] ? "pi-chevron-up" : "pi-chevron-down"}`} aria-hidden="true" />
                              </button>
                            </div>
                            {expanded[tool.type] ? limitsPanel(tool.type, "read") : null}
                          </li>
                        ))}
                      </ul>
                    </div>
                  );
                })}
              </section>

              <section className="ds-panel ht-panel ha-col-12" aria-label="Skills" data-testid="skill-packages">
                <header className="ht-panel-head">
                  <span className="ds-label">Skills · capacidades genéricas del motor</span>
                </header>
                {(data?.skills ?? []).length === 0 ? <p className="ht-empty">No hay skills instaladas en el motor (backend/skills).</p> : null}
                <ul className="ht-list ht-list--compact">
                  {(data?.skills ?? []).map((skill) => {
                    const key = `skill:${skill.key}`;
                    return (
                      <li key={skill.key} className="ha-row" data-skill={skill.key}>
                        <div className="ha-row-main">
                          <label className="ht-check ha-name">
                            <input type="checkbox" checked={enabledSkills.includes(skill.key)} onChange={(e) => toggleSkill(skill.key, e.target.checked)} />
                            <span>
                              <strong>
                                <i className={`pi ${skill.icon}`} aria-hidden="true" /> {skill.name}
                              </strong>
                              <span className="ht-sub">{skill.summary}</span>
                              <span className="ht-sub ds-mono">
                                herramienta {skill.tool_name} · v{skill.version}
                                {skill.model_tier === "high" ? " · modelo avanzado" : ""}
                                {skill.upstream?.license ? ` · ${skill.upstream.license}` : ""}
                              </span>
                            </span>
                          </label>
                          <span className="ht-badge ht-badge--read">{skill.output_kind === "html_artifact" ? "Genera link" : "Lectura"}</span>
                          {usage(key)}
                          <button type="button" className="ha-expand" aria-expanded={!!expanded[key]} onClick={() => setExpanded((c) => ({ ...c, [key]: !c[key] }))}>
                            Límites <i className={`pi ${expanded[key] ? "pi-chevron-up" : "pi-chevron-down"}`} aria-hidden="true" />
                          </button>
                        </div>
                        {expanded[key] ? limitsPanel(key, "read") : null}
                      </li>
                    );
                  })}
                </ul>
              </section>

              <section className="ds-panel ht-panel ha-col-12" aria-label="Otros flujos como herramienta">
                <header className="ht-panel-head">
                  <span className="ds-label">Otros flujos como herramienta</span>
                  <Link href="/flows" className="ht-link">
                    Crear en Flows
                  </Link>
                </header>
                {freeFlows.length === 0 ? <p className="ht-empty">No hay otros flujos publicados con el disparador Herramienta del agente.</p> : null}
                <ul className="ht-list ht-list--compact">
                  {freeFlows.map((flow) => (
                    <li key={flow.flow_id} className="ha-row">
                      <div className="ha-row-main">
                        <label className="ht-check ha-name">
                          <input
                            type="checkbox"
                            checked={draft.flows.includes(flow.flow_id)}
                            onChange={(e) =>
                              setDraft((current) => ({
                                ...current,
                                flows: e.target.checked ? Array.from(new Set([...current.flows, flow.flow_id])) : current.flows.filter((id) => id !== flow.flow_id),
                              }))
                            }
                          />
                          <span>
                            <strong className="ds-mono">{flow.tool_name}</strong>
                            <span className="ht-sub">{flow.description}</span>
                          </span>
                        </label>
                        <span className={`ht-badge ${flow.side_effect === "write" ? "ht-badge--write" : "ht-badge--read"}`}>{flow.side_effect === "write" ? "Escritura · confirma" : "Lectura"}</span>
                        {usage(`flow:${flow.flow_id}`)}
                        <Link className="ht-link" href={flowHref(flow.flow_id)}>
                          Abrir
                        </Link>
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            </div>

            <footer className="ds-panel ht-savebar">
              <span className="ds-mono-muted">
                {data?.config.updated_at ? `Última actualización ${new Date(data.config.updated_at * 1000).toLocaleString("es-CL")}` : "Sin configuración guardada"} · contadores diarios
                en {data?.limits_timezone ?? "America/Santiago"}
              </span>
              <button type="button" className="ds-btn ds-btn--primary ht-btn" disabled={saving} onClick={() => void save()}>
                <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" /> Guardar herramientas
              </button>
            </footer>
          </section>
        </main>
      </div>
    </div>
  );
}
