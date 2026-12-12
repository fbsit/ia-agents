"use client";

/* Conexiones del tenant (fase 17): credenciales OAuth propias por tenant (Gmail / Slack),
   WhatsApp Cloud API (fase 24) y tiendas (fase 22),
   URLs para configurar el proveedor y cuentas conectadas. Los secretos son de solo
   escritura: la API devuelve solo pistas enmascaradas. */

import "./tenant-connections.css";
import "./connection-cards.css";
import { useCallback, useEffect, useState } from "react";
import {
  type ConnectionPayload,
  type ConnectionProvider,
  type ConnectionsPagePayload,
  type ConnectionTestPayload,
  type ConnectorAppInput,
  GOOGLE_FAMILIES,
  authorizeConnection,
  deleteConnection,
  deleteConnectorApp,
  listConnections,
  listConnectorApps,
  saveConnectorApp,
  testConnection,
} from "@/lib/connections-api";
import { readSession } from "@/lib/session";
import { SideDrawer } from "./side-drawer";
import { StoreConnections } from "./store-connections";
import { WhatsAppConnections } from "./whatsapp-connection";

type Tenant = { org_id: string; company_id: string; name: string };

type Props = {
  org: Tenant;
  callback?: { ok: string | null; error: string | null; provider: string | null };
};

const META: Record<ConnectionProvider, { title: string; icon: string; tone: string; subtitle: string }> = {
  gmail: {
    title: "Google Workspace",
    icon: "pi-google",
    tone: "rose",
    subtitle: "Gmail, Calendar, Drive y Sheets con la misma app OAuth del tenant; permisos que se amplían cuando hacen falta.",
  },
  slack: { title: "Slack", icon: "pi-comments", tone: "violet", subtitle: "Publicar y responder en hilos; disparar flujos con menciones, mensajes de canal o directos." },
};

const ACCOUNT_STATUS: Record<ConnectionPayload["status"], { tone: string; label: string }> = {
  active: { tone: "ok", label: "Activa" },
  error: { tone: "danger", label: "Con error" },
  revoked: { tone: "muted", label: "Revocada" },
};

function formatEpoch(value: number | null | undefined): string {
  if (!value) {
    return "nunca";
  }
  return new Date(value * 1000).toLocaleString("es-CL", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function shortScope(scope: string): string {
  return scope.replace("https://www.googleapis.com/auth/", "");
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="tc-copy">
      <span className="ds-label">{label}</span>
      <div className="tc-copy-row">
        <code className="ds-mono">{value}</code>
        <button
          type="button"
          className="ds-btn ds-btn--outline ds-btn--sm"
          onClick={() => {
            void navigator.clipboard?.writeText(value).then(() => {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1500);
            });
          }}
        >
          <i className={copied ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" /> {copied ? "Copiado" : "Copiar"}
        </button>
      </div>
    </div>
  );
}

function SecretField({
  id,
  label,
  hint,
  value,
  onChange,
  disabled,
  optional,
}: {
  id: string;
  label: string;
  hint: string | null;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  optional?: boolean;
}) {
  return (
    <div className="tc-field">
      <div className="tc-field-head">
        <label htmlFor={id}>
          {label}
          {optional ? <span className="tc-optional"> (opcional)</span> : null}
        </label>
        {hint ? (
          <span className="tc-saved" data-testid={`${id}-saved`}>
            <i className="pi pi-lock" aria-hidden="true" /> guardado {hint}
          </span>
        ) : null}
      </div>
      <input
        id={id}
        type="password"
        className="tc-input"
        autoComplete="new-password"
        spellCheck={false}
        value={value}
        disabled={disabled}
        placeholder={hint ? "Vacío = conservar el guardado; escribe uno nuevo para rotarlo" : "Pega el valor"}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

function ProviderCard({
  provider,
  data,
  canManage,
  onReload,
  tenant,
}: {
  provider: ConnectionProvider;
  data: ConnectionsPagePayload;
  canManage: boolean;
  onReload: () => Promise<void>;
  tenant: { orgId: string; companyId: string };
}) {
  const meta = META[provider];
  const status = data.providers[provider];
  const app = status.app;
  const source = status.source ?? (status.configured ? "env" : "none");
  const accounts = data.items.filter((item) => item.provider === provider);
  const [draft, setDraft] = useState<ConnectorAppInput>({ client_id: app?.client_id ?? "" });
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [tests, setTests] = useState<Record<string, ConnectionTestPayload>>({});
  const [drawerOpen, setDrawerOpen] = useState(false);

  const sourceBadge =
    source === "tenant"
      ? { tone: "ok", label: "App propia del tenant" }
      : source === "env"
        ? { tone: "muted", label: "Credencial global de la plataforma" }
        : { tone: "warn", label: "Sin configurar" };

  const redirect = provider === "gmail" ? data.urls?.gmail_redirect_uri : data.urls?.slack_redirect_uri;
  const fieldId = (key: string) => `tc-${provider}-${key}`;

  const save = async (extra: ConnectorAppInput = {}) => {
    const session = readSession();
    if (!session) {
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      const payload: ConnectorAppInput = { ...draft, ...extra };
      const result = await saveConnectorApp(session.accessToken, provider, tenant, payload);
      setDraft({ client_id: result.client_id ?? "" });
      setMessage({ tone: "ok", text: ["Credenciales guardadas (cifradas en el AI Engine).", ...(result.warnings ?? [])].join(" ") });
      await onReload();
    } catch (exc) {
      setMessage({ tone: "error", text: exc instanceof Error ? exc.message : "No se pudo guardar" });
    } finally {
      setSaving(false);
    }
  };

  const removeApp = async () => {
    const session = readSession();
    if (!session || !window.confirm(`¿Eliminar las credenciales de ${meta.title} de este tenant?`)) {
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      await deleteConnectorApp(session.accessToken, provider, tenant);
      setDraft({ client_id: "" });
      setMessage({ tone: "ok", text: "Credenciales eliminadas." });
      await onReload();
    } catch (exc) {
      setMessage({ tone: "error", text: exc instanceof Error ? exc.message : "No se pudo eliminar" });
    } finally {
      setSaving(false);
    }
  };

  const connect = async (scopeSet?: "gmail" | "workspace") => {
    const session = readSession();
    if (!session) {
      return;
    }
    setConnecting(true);
    setMessage(null);
    try {
      const result = await authorizeConnection(session.accessToken, provider, tenant, scopeSet);
      window.location.assign(result.authorization_url);
    } catch (exc) {
      setMessage({ tone: "error", text: exc instanceof Error ? exc.message : "No se pudo iniciar la autorización" });
      setConnecting(false);
    }
  };

  const runTest = async (account: ConnectionPayload) => {
    const session = readSession();
    if (!session) {
      return;
    }
    setBusyId(account.connection_id);
    try {
      const result = await testConnection(session.accessToken, account.connection_id, tenant);
      setTests((current) => ({ ...current, [account.connection_id]: result }));
      await onReload();
    } catch (exc) {
      setTests((current) => ({ ...current, [account.connection_id]: { ok: false, connection_id: account.connection_id, error: exc instanceof Error ? exc.message : "Error", latency_ms: 0 } }));
    } finally {
      setBusyId(null);
    }
  };

  const disconnect = async (account: ConnectionPayload) => {
    const session = readSession();
    const warning = account.trigger_count > 0 ? ` ${account.trigger_count} disparador(es) de flujos publicados dejarán de funcionar.` : "";
    if (!session || !window.confirm(`¿Desconectar ${account.account_label}? Se revocará el acceso en el proveedor.${warning}`)) {
      return;
    }
    setBusyId(account.connection_id);
    try {
      const result = await deleteConnection(session.accessToken, account.connection_id, tenant);
      setMessage({
        tone: "ok",
        text: result.provider_revoked
          ? `${account.account_label} desconectada y revocada en el proveedor.`
          : `${account.account_label} desconectada localmente (el proveedor no confirmó la revocación).`,
      });
      await onReload();
    } catch (exc) {
      setMessage({ tone: "error", text: exc instanceof Error ? exc.message : "No se pudo desconectar" });
    } finally {
      setBusyId(null);
    }
  };

  const hasNewValues = Object.entries(draft).some(([key, value]) => (key === "client_id" ? (value ?? "") !== (app?.client_id ?? "") : Boolean(value)));

  return (
    <section className={`cc-card cc-card--${meta.tone}`} aria-label={`Conexión ${meta.title}`} data-provider={provider} data-testid="connection-card">
      <header className="cc-head">
        <span className={`cc-logo tc-icon--${meta.tone}`} aria-hidden="true">
          <i className={`pi ${meta.icon}`} />
        </span>
        <div>
          <h3>{meta.title}</h3>
          <p>{meta.subtitle}</p>
        </div>
        <span className={`ds-status ds-status--${sourceBadge.tone}`} data-testid={`${provider}-source`}>
          <span className="ds-status-dot" aria-hidden="true" />
          {sourceBadge.label}
        </span>
      </header>

      <dl className="cc-facts">
        <div><dt>Credenciales OAuth</dt><dd className={source === "none" ? "is-warn" : "is-ok"}>{source === "tenant" ? "App propia" : source === "env" ? "Global de la plataforma" : "Sin configurar"}</dd></div>
        <div><dt>Cuentas conectadas</dt><dd>{accounts.length}</dd></div>
      </dl>
      {message ? (
        <p className={`tc-msg tc-msg--${message.tone}`} role={message.tone === "error" ? "alert" : "status"}>
          {message.text}
        </p>
      ) : null}

        {accounts.length === 0 ? (
          <p className="tc-note">Aún no hay cuentas de {meta.title} conectadas en este tenant.</p>
        ) : (
          <ul className="cc-list">
            {accounts.map((account) => {
              const state = ACCOUNT_STATUS[account.status];
              const result = tests[account.connection_id];
              return (
                <li key={account.connection_id}>
                  <div className="tc-account-main">
                    <strong>{account.account_label || account.connection_id}</strong>
                    <span className={`ds-status ds-status--${state.tone}`}>
                      <span className="ds-status-dot" aria-hidden="true" />
                      {state.label}
                    </span>
                  </div>
                  <dl className="tc-account-meta">
                    <div>
                      <dt>Último uso</dt>
                      <dd className="ds-mono">{formatEpoch(account.last_used_at)}</dd>
                    </div>
                    <div>
                      <dt>App</dt>
                      <dd className="ds-mono">{account.oauth_source === "tenant" ? "propia" : "global"}</dd>
                    </div>
                    <div>
                      <dt>Disparadores activos</dt>
                      <dd className="ds-mono">{account.trigger_count}</dd>
                    </div>
                  </dl>
                  {provider === "gmail" ? (
                    <div className="tc-scopes" aria-label="Permisos de Google Workspace">
                      {GOOGLE_FAMILIES.map((family) => {
                        const granted = family.scopes.some((scope) => account.scopes.includes(scope));
                        return (
                          <span key={family.key} className="tc-scope ds-mono" title={granted ? "Permiso concedido" : "Sin permiso: usa Ampliar permisos"}>
                            <i className={granted ? "pi pi-check" : "pi pi-minus"} aria-hidden="true" /> {family.label}
                          </span>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="tc-scopes">
                      {account.scopes.map((scope) => (
                        <span key={scope} className="tc-scope ds-mono">
                          {shortScope(scope)}
                        </span>
                      ))}
                    </div>
                  )}
                  {account.last_error ? <p className="tc-msg tc-msg--error">{account.last_error}</p> : null}
                  {result ? (
                    <p className={`tc-msg tc-msg--${result.ok ? "ok" : "error"}`}>
                      {result.ok ? `Conexión verificada en ${result.latency_ms} ms` : result.error}
                    </p>
                  ) : null}
                  <div className="tc-actions">
                    <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" disabled={busyId === account.connection_id} onClick={() => void runTest(account)}>
                      <i className="pi pi-check-circle" aria-hidden="true" /> Probar
                    </button>
                    {provider === "gmail" && GOOGLE_FAMILIES.some((family) => !family.scopes.some((scope) => account.scopes.includes(scope))) ? (
                      <button
                        type="button"
                        className="ds-btn ds-btn--outline ds-btn--sm"
                        disabled={!status.configured || connecting}
                        title="Vuelve a autorizar con Google agregando Calendar, Drive y Sheets (conserva los permisos actuales)"
                        onClick={() => void connect("workspace")}
                      >
                        <i className="pi pi-plus-circle" aria-hidden="true" /> Ampliar permisos
                      </button>
                    ) : null}
                    <button type="button" className="ds-btn ds-btn--outline ds-btn--sm tc-danger" disabled={busyId === account.connection_id} onClick={() => void disconnect(account)}>
                      <i className="pi pi-times-circle" aria-hidden="true" /> Desconectar
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}

      <details className="cc-guide">
        <summary>Cómo configurarla</summary>
        <div className="cc-guide-body">
        <CopyField label="Redirect URI (OAuth)" value={redirect ?? `http://localhost:8081/connections/oauth/${provider}/callback`} />
        {provider === "slack" && data.urls?.slack_events_url ? (
          <CopyField label={source === "tenant" ? "Request URL de eventos (propia de este tenant)" : "Request URL de eventos (global)"} value={data.urls.slack_events_url} />
        ) : null}
        {provider === "gmail" && data.urls?.gmail_push_url ? (
          <CopyField label={source === "tenant" ? "Endpoint push Pub/Sub (propio de este tenant)" : "Endpoint push Pub/Sub (global)"} value={data.urls.gmail_push_url} />
        ) : null}
          {provider === "gmail" ? (
            <ol>
              <li>En Google Cloud Console crea un proyecto y habilita la Gmail API.</li>
              <li>
                Configura la pantalla de consentimiento OAuth con los scopes <code>{status.scopes.map(shortScope).join(", ")}</code> (en modo prueba agrega tus
                cuentas como usuarios de prueba).
              </li>
              <li>Crea un ID de cliente OAuth de tipo Aplicación web con la Redirect URI de arriba.</li>
              <li>Pega aquí el Client ID y el Client Secret y guarda.</li>
              <li>Opcional (push): crea un tema Pub/Sub, da permiso de publicación a gmail-api-push@system.gserviceaccount.com y una suscripción push al endpoint de arriba con tu token.</li>
            </ol>
          ) : (
            <ol>
              <li>En api.slack.com/apps crea una app (From scratch).</li>
              <li>
                En OAuth &amp; Permissions agrega los Bot Token Scopes <code>{status.scopes.join(", ")}</code> y la Redirect URI de arriba (Slack exige HTTPS: en
                local usa un túnel hacia :8081 y OAUTH_REDIRECT_BASE).
              </li>
              <li>En Basic Information copia Client ID, Client Secret y Signing Secret y guárdalos aquí.</li>
              <li>
                En Event Subscriptions pega la Request URL de arriba (debe ser pública: túnel hacia :8080) y suscribe <code>app_mention</code>, <code>message.channels</code>,{" "}
                <code>message.groups</code>, <code>message.im</code>.
              </li>
            </ol>
          )}
        </div>
      </details>

      <div className="cc-actions cc-foot">
        <button
          type="button"
          className="ds-btn ds-btn--secondary ds-btn--sm"
          disabled={!status.configured || connecting}
          title={status.configured ? `Autorizar una cuenta de ${meta.title}` : "Guarda primero las credenciales OAuth del tenant"}
          onClick={() => void connect(provider === "gmail" ? "workspace" : undefined)}
          data-testid={`${provider}-connect`}
        >
          <i className={connecting ? "pi pi-spin pi-spinner" : "pi pi-link"} aria-hidden="true" /> Conectar cuenta
        </button>
        <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDrawerOpen(true)}>
          <i className="pi pi-key" aria-hidden="true" /> {canManage ? "Editar credenciales" : "Ver credenciales"}
        </button>
      </div>

      <SideDrawer open={drawerOpen} onClose={() => setDrawerOpen(false)} title={`Credenciales OAuth · ${meta.title}`}
        subtitle={app?.has_tenant_app && app.updated_at ? `Actualizadas ${formatEpoch(app.updated_at)}` : "Los secretos se guardan cifrados y no se vuelven a mostrar."}>
        {source === "env" ? (
          <p className="tc-note">
            Este tenant usa la credencial global de la plataforma (variables de entorno del AI Engine). Guarda una app propia para usar credenciales individuales.
          </p>
        ) : null}
        {!canManage ? <p className="tc-note">Solo owner o admin del tenant pueden modificar las credenciales.</p> : null}
        <div className="tc-form">
          <div className="tc-field">
            <div className="tc-field-head">
              <label htmlFor={fieldId("client-id")}>Client ID</label>
            </div>
            <input
              id={fieldId("client-id")}
              className="tc-input ds-mono"
              spellCheck={false}
              value={draft.client_id ?? ""}
              disabled={!canManage || saving}
              placeholder={provider === "gmail" ? "123456-abc.apps.googleusercontent.com" : "1234567890.1234567890"}
              onChange={(event) => setDraft((current) => ({ ...current, client_id: event.target.value }))}
            />
          </div>
          <SecretField
            id={fieldId("client-secret")}
            label="Client Secret"
            hint={app?.client_secret_hint ?? null}
            value={draft.client_secret ?? ""}
            disabled={!canManage || saving}
            onChange={(value) => setDraft((current) => ({ ...current, client_secret: value }))}
          />
          {provider === "slack" ? (
            <SecretField
              id={fieldId("signing-secret")}
              label="Signing Secret (eventos)"
              hint={app?.signing_secret_hint ?? null}
              value={draft.signing_secret ?? ""}
              disabled={!canManage || saving}
              onChange={(value) => setDraft((current) => ({ ...current, signing_secret: value }))}
            />
          ) : (
            <>
              <div className="tc-field">
                <div className="tc-field-head">
                  <label htmlFor={fieldId("topic")}>
                    Tema Pub/Sub<span className="tc-optional"> (opcional, push)</span>
                  </label>
                </div>
                <input
                  id={fieldId("topic")}
                  className="tc-input ds-mono"
                  spellCheck={false}
                  value={draft.pubsub_topic ?? ""}
                  disabled={!canManage || saving}
                  placeholder={app?.pubsub_topic ?? "projects/<proyecto>/topics/<tema>"}
                  onChange={(event) => setDraft((current) => ({ ...current, pubsub_topic: event.target.value }))}
                />
              </div>
              <SecretField
                id={fieldId("push-token")}
                label="Token de push"
                optional
                hint={app?.push_token_hint ?? null}
                value={draft.push_token ?? ""}
                disabled={!canManage || saving}
                onChange={(value) => setDraft((current) => ({ ...current, push_token: value }))}
              />
            </>
          )}
        </div>
        <div className="tc-actions">
          <button type="button" className="ds-btn ds-btn--primary tc-btn" disabled={!canManage || saving || !hasNewValues} onClick={() => void save()}>
            <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" />
            {app?.has_tenant_app ? "Guardar / rotar" : "Guardar credenciales"}
          </button>
          {app?.has_tenant_app ? (
            <>
              <button
                type="button"
                className="ds-btn ds-btn--outline tc-btn"
                disabled={!canManage || saving}
                title="Genera una URL de eventos nueva e invalida la anterior"
                onClick={() => void save({ rotate_app_key: true })}
              >
                <i className="pi pi-refresh" aria-hidden="true" /> Rotar URL
              </button>
              <button type="button" className="ds-btn ds-btn--outline tc-btn tc-danger" disabled={!canManage || saving} onClick={() => void removeApp()}>
                <i className="pi pi-trash" aria-hidden="true" /> Eliminar
              </button>
            </>
          ) : null}
        </div>
        {message ? (
          <p className={`tc-msg tc-msg--${message.tone}`} role={message.tone === "error" ? "alert" : "status"}>
            {message.text}
          </p>
        ) : null}
      </SideDrawer>
    </section>
  );
}

export function TenantConnections({ org, callback }: Props) {
  const [data, setData] = useState<ConnectionsPagePayload | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [error, setError] = useState("");
  const tenant = { orgId: org.org_id, companyId: org.company_id };

  const load = useCallback(async () => {
    const session = readSession();
    if (!session) {
      return;
    }
    try {
      const target = { orgId: org.org_id, companyId: org.company_id };
      const [page, apps] = await Promise.all([listConnections(session.accessToken, target), listConnectorApps(session.accessToken, target)]);
      setData({ ...page, urls: { ...page.urls, ...apps.urls } as ConnectionsPagePayload["urls"] });
      setCanManage(apps.can_manage);
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar las conexiones");
    }
  }, [org.org_id, org.company_id]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const providerLabel = callback?.provider === "slack" ? "Slack" : "Gmail";

  return (
    <section className="tn-col-12 tc-root" aria-label="Conexiones del tenant" data-testid="tenant-connections">
      <div className="tc-intro">
        <p>
          Cada conexión del tenant es una tarjeta: apps OAuth de Google Workspace y Slack con sus cuentas, números de WhatsApp y tiendas. Los secretos se
          guardan cifrados en el AI Engine y nunca se vuelven a mostrar; los formularios se abren en un panel lateral.
        </p>
      </div>
      {callback?.ok ? (
        <div className="ds-alert tc-alert-ok" role="status">
          <i className="pi pi-check-circle" aria-hidden="true" />
          <div>
            <strong>Cuenta conectada</strong>
            <p>
              {providerLabel}: {callback.ok}. Ya puedes usarla en los nodos y disparadores del editor de flujos.
            </p>
          </div>
        </div>
      ) : null}
      {callback?.error ? (
        <div className="ds-alert ds-alert--danger" role="alert">
          <i className="pi pi-exclamation-triangle" aria-hidden="true" />
          <div>
            <strong>No se completó la conexión de {providerLabel}</strong>
            <p>{callback.error}</p>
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
      {data ? (
        <div className="tc-grid cc-grid" data-testid="connection-cards">
          {(["gmail", "slack"] as const).map((provider) => (
            <ProviderCard
              key={`${provider}-${data.providers[provider].app?.updated_at ?? 0}`}
              provider={provider}
              data={data}
              canManage={canManage}
              onReload={load}
              tenant={tenant}
            />
          ))}
          <WhatsAppConnections org={org} canManage={canManage} />
          <StoreConnections org={org} canManage={canManage} />
        </div>
      ) : !error ? (
        <div className="tc-grid" aria-hidden="true">
          {[0, 1].map((key) => (
            <div key={key} className="tc-card">
              <span className="ds-skel ds-skel--title" />
              <span className="ds-skel ds-skel--line" />
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}
