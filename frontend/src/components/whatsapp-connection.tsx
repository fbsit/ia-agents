"use client";

/* Fase 24: Tenant > Conexiones > WhatsApp. WhatsApp Cloud API como conexion del tenant: numero, WABA, tokens
   (solo escritura, pistas enmascaradas), verify token, version de Graph API, URL publica (tunel), agente que
   responde, webhook por conexion (y la URL antigua por agente si viene migrada), estado y pruebas reales.
   Fase 25: una tarjeta por numero + tarjeta "Conectar"; formularios en panel lateral. */

import "./tenant-connections.css";
import "./whatsapp-connection.css";
import "./connection-cards.css";
import { useCallback, useEffect, useState } from "react";
import {
  type WhatsAppConnection,
  type WhatsAppConnectionsPayload,
  createWhatsAppConnection,
  deleteWhatsAppConnection,
  listWhatsAppConnections,
  sendWhatsAppTest,
  testWhatsAppConnection,
  updateWhatsAppConnection,
} from "@/lib/whatsapp-api";
import { readSession } from "@/lib/session";
import { SideDrawer } from "./side-drawer";

type Tenant = { org_id: string; company_id: string };
type Draft = {
  id: string | null;
  label: string;
  phone_number_id: string;
  business_account_id: string;
  display_phone: string;
  verify_token: string;
  api_version: string;
  public_base_url: string;
  agent_id: string;
  owner_numbers: string;
  owner_only: boolean;
  access_token: string;
  app_secret: string;
};

const SIGNATURE: Record<string, { tone: string; label: string }> = {
  valida: { tone: "is-ok", label: "Firma válida" },
  no_verificada: { tone: "is-warn", label: "Firma no verificada (falta App Secret)" },
  invalida: { tone: "is-error", label: "Firma inválida (rechazado)" },
};

function when(value: number | null | undefined): string {
  if (!value) return "nunca";
  return new Date(value * 1000).toLocaleString("es-CL", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function randomToken(): string {
  const bytes = new Uint8Array(18);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function CopyUrl({ label, value, badge }: { label: string; value: string; badge?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="wa-url">
      <span className="ds-label">
        {label} {badge ? <span className="wa-badge wa-badge--legacy">{badge}</span> : null}
      </span>
      <div className="wa-url-row">
        <code className="ds-mono" title={value}>{value}</code>
        <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => void navigator.clipboard?.writeText(value).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        })}>
          <i className={copied ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" /> {copied ? "Copiado" : "Copiar"}
        </button>
      </div>
    </div>
  );
}

function toDraft(item: WhatsAppConnection | null, defaults: WhatsAppConnectionsPayload["defaults"] | undefined): Draft {
  return {
    id: item?.connection_id ?? null,
    label: item?.label ?? "WhatsApp",
    phone_number_id: item?.phone_number_id ?? "",
    business_account_id: item?.business_account_id ?? "",
    display_phone: item?.display_phone ?? "",
    verify_token: item?.verify_token ?? randomToken(),
    api_version: item?.api_version ?? defaults?.api_version ?? "v23.0",
    public_base_url: item?.public_base_url ?? "",
    agent_id: item?.agent_id ?? "",
    owner_numbers: (item?.owner_numbers ?? []).join(", "),
    owner_only: item?.owner_only ?? false,
    access_token: "",
    app_secret: "",
  };
}

export function WhatsAppConnections({ org, canManage }: { org: Tenant; canManage: boolean }) {
  const scope = { orgId: org.org_id, companyId: org.company_id };
  const [data, setData] = useState<WhatsAppConnectionsPayload | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string; key: string } | null>(null);
  const [testTo, setTestTo] = useState("");
  const [sendFor, setSendFor] = useState<WhatsAppConnection | null>(null);

  const load = useCallback(async () => {
    const token = readSession()?.accessToken;
    if (!token) return;
    try {
      setData(await listWhatsAppConnections(token, { orgId: org.org_id, companyId: org.company_id }));
    } catch (exc) {
      setMessage({ ok: false, text: exc instanceof Error ? exc.message : "No se pudo cargar WhatsApp", key: "" });
    }
  }, [org.org_id, org.company_id]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const run = async (key: string, action: (token: string) => Promise<string>, target = "") => {
    const token = readSession()?.accessToken;
    if (!token) return;
    setBusy(key);
    try {
      setMessage({ ok: true, text: await action(token), key: target });
      await load();
    } catch (exc) {
      setMessage({ ok: false, text: exc instanceof Error ? exc.message : "Error", key: target });
    } finally {
      setBusy(null);
    }
  };

  const save = () =>
    draft &&
    run("save", async (token) => {
      const secrets: Record<string, string> = {};
      if (draft.access_token.trim()) secrets.access_token = draft.access_token.trim();
      if (draft.app_secret.trim()) secrets.app_secret = draft.app_secret.trim();
      const body = {
        label: draft.label, phone_number_id: draft.phone_number_id, business_account_id: draft.business_account_id, display_phone: draft.display_phone,
        verify_token: draft.verify_token, api_version: draft.api_version, public_base_url: draft.public_base_url, agent_id: draft.agent_id, owner_numbers: draft.owner_numbers, owner_only: draft.owner_only, secrets,
      };
      const saved = draft.id ? await updateWhatsAppConnection(token, scope, draft.id, body) : await createWhatsAppConnection(token, scope, body);
      setDraft(null);
      return `WhatsApp "${saved.label}" guardado.`;
    }, draft.id ?? "");

  const field = (key: Exclude<keyof Draft, "owner_only">, label: string, extra: { placeholder?: string; wide?: boolean; help?: string; mono?: boolean } = {}) =>
    draft ? (
      <div className={`tc-field${extra.wide ? " wa-wide" : ""}`}>
        <div className="tc-field-head"><label htmlFor={`wa-${key}`}>{label}</label></div>
        <input id={`wa-${key}`} className={`tc-input${extra.mono ? " ds-mono" : ""}`} spellCheck={false} value={draft[key] ?? ""}
          placeholder={extra.placeholder} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
        {extra.help ? <span className="tc-note">{extra.help}</span> : null}
      </div>
    ) : null;

  const secretField = (key: "access_token" | "app_secret", label: string, help: string) => {
    if (!draft) return null;
    const hint = data?.items.find((item) => item.connection_id === draft.id)?.secret_hints[key];
    return (
      <div className="tc-field">
        <div className="tc-field-head">
          <label htmlFor={`wa-${key}`}>{label}</label>
          {hint ? <span className="tc-saved"><i className="pi pi-lock" aria-hidden="true" /> guardado {hint}</span> : null}
        </div>
        <input id={`wa-${key}`} type="password" className="tc-input" autoComplete="new-password" spellCheck={false} value={draft[key]}
          placeholder={hint ? "Vacío = conservar el guardado" : "Pega el valor"} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
        <span className="tc-note">{help}</span>
      </div>
    );
  };

  const formDrawer = draft ? (
    <SideDrawer open onClose={() => setDraft(null)} title={draft.id ? "Editar número de WhatsApp" : "Conectar número de WhatsApp"}
      subtitle="El access token y el App Secret se guardan cifrados y no se vuelven a mostrar." testId="whatsapp-form">
      <div className="wa-fields">
        {field("label", "Nombre")}
        {field("phone_number_id", "Phone number ID *", { mono: true, placeholder: "1020021667083027", help: "Meta > WhatsApp > API Setup" })}
        {field("business_account_id", "WhatsApp Business Account ID (WABA)", { mono: true })}
        {field("display_phone", "Número visible", { placeholder: "+56 9 1234 5678" })}
        {secretField("access_token", "Access token", "Token permanente de un System User (whatsapp_business_messaging y whatsapp_business_management).")}
        {secretField("app_secret", "App Secret", "Meta app > Configuración > Básica > Clave secreta de la app. Verifica la firma de cada mensaje.")}
        <div className="tc-field wa-wide">
          <div className="tc-field-head"><label htmlFor="wa-verify_token">Verify token</label></div>
          <div className="wa-inline">
            <input id="wa-verify_token" className="tc-input ds-mono" spellCheck={false} value={draft.verify_token} onChange={(e) => setDraft({ ...draft, verify_token: e.target.value })} />
            <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDraft({ ...draft, verify_token: randomToken() })}>
              <i className="pi pi-refresh" aria-hidden="true" /> Generar
            </button>
          </div>
          <span className="tc-note">Se pega en Meta junto con la Webhook URL; no es secreto de envío.</span>
        </div>
        {field("api_version", "Versión de Graph API", { mono: true, placeholder: data?.defaults.api_version })}
        {field("public_base_url", "URL pública del motor (opcional)", { wide: true, placeholder: data?.defaults.public_base_url || "https://xxxx.trycloudflare.com",
          help: "Base pública que Meta puede alcanzar (dominio o túnel ngrok / trycloudflare). Vacío = la configurada en el servidor." })}
        {field("owner_numbers", "Números del dueño (opcional)", { wide: true, placeholder: "+56 9 1234 5678",
          help: "Desde estos números le hablas a tu asistente: sus herramientas, tu memoria, botones para aprobar y avisos al celular. "
            + "Los demás números siguen siendo clientes. Solo funciona con App Secret (Meta firma cada mensaje). Varios: sepáralos con coma." })}
        <label className="tc-field wa-wide wa-check">
          <span className="wa-inline">
            <input id="wa-owner_only" type="checkbox" checked={draft.owner_only} onChange={(e) => setDraft({ ...draft, owner_only: e.target.checked })} />
            <span>Solo el dueño (asistente personal)</span>
          </span>
          <span className="tc-note">Los mensajes de cualquier otro número se ignoran: el agente no responde ni guarda nada de ellos.</span>
        </label>
        <div className="tc-field">
          <div className="tc-field-head"><label htmlFor="wa-agent">Agente que responde</label></div>
          <select id="wa-agent" className="tc-input" value={draft.agent_id} onChange={(e) => setDraft({ ...draft, agent_id: e.target.value })}>
            <option value="">Ninguno (no responde)</option>
            {data?.agents.map((agent) => <option key={agent.agent_id} value={agent.agent_id}>{agent.name}</option>)}
          </select>
          <span className="tc-note">Un agente por número.</span>
        </div>
      </div>
      {message && !message.ok ? <p className="tc-msg tc-msg--error" role="alert">{message.text}</p> : null}
      <div className="cc-actions">
        <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy !== null || !draft.phone_number_id.trim()} onClick={() => void save()}>
          <i className="pi pi-save" aria-hidden="true" /> Guardar
        </button>
        <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDraft(null)}>Cancelar</button>
      </div>
    </SideDrawer>
  ) : null;

  const guide = (item: WhatsAppConnection | null) => (
    <details className="cc-guide">
      <summary>{item ? "Webhook y cómo configurarlo en Meta" : "Cómo configurarlo en Meta"}</summary>
      <div className="cc-guide-body">
        {item ? (
          <div className="wa-urls">
            <CopyUrl label="Webhook URL (nueva, por conexión)" value={item.webhook_url} />
            {item.legacy_webhook_url ? <CopyUrl label="Webhook URL heredada (por agente)" value={item.legacy_webhook_url} badge="en uso / heredada" /> : null}
            <CopyUrl label="Verify token (pégalo en Meta)" value={item.verify_token} />
          </div>
        ) : null}
        <ol>
          <li>En developers.facebook.com crea (o abre) una app de tipo Business y agrega el producto <code>WhatsApp</code>.</li>
          <li>En WhatsApp &gt; API Setup copia el <code>Phone number ID</code> y el <code>WhatsApp Business Account ID</code>.</li>
          <li>En Business Settings &gt; System users crea un usuario del sistema, asígnale la app y genera un token permanente con <code>whatsapp_business_messaging</code> y <code>whatsapp_business_management</code>.</li>
          <li>En la app: Configuración &gt; Básica &gt; Clave secreta de la app = App Secret (verifica la firma <code>X-Hub-Signature-256</code>).</li>
          <li>En WhatsApp &gt; Configuration &gt; Webhook pega la Webhook URL y el Verify token, pulsa Verificar y suscribe el campo <code>messages</code>.</li>
          <li>En modo desarrollo solo puedes escribir a los destinatarios de prueba (hasta 5) registrados en API Setup; en modo Live, a cualquier número.</li>
        </ol>
        <p>
          Ventana de 24 horas: el agente solo puede responder con texto libre dentro de las 24 h siguientes al último mensaje del cliente. Fuera de esa
          ventana Meta exige plantillas aprobadas, que esta plataforma todavía no envía.
        </p>
      </div>
    </details>
  );

  return (
    <>
      {data?.items.map((item) => {
        const signature = item.status.last_signature ? SIGNATURE[item.status.last_signature] : null;
        return (
          <section key={item.connection_id} className="cc-card cc-card--emerald" aria-label={`WhatsApp ${item.label}`} data-testid="whatsapp-number">
            <header className="cc-head">
              <span className="cc-logo wa-icon" aria-hidden="true"><i className="pi pi-whatsapp" /></span>
              <div>
                <h3>WhatsApp · {item.display_phone || item.phone_number_id}</h3>
                <p>{item.label} · Graph API {item.api_version}{item.source === "migracion" ? " · migrada desde la configuración del agente" : ""}</p>
              </div>
              <span className={`ds-status ds-status--${item.status.configured ? "ok" : "warn"}`}>
                <span className="ds-status-dot" aria-hidden="true" />
                {item.status.configured ? "Configurado" : "Incompleto"}
              </span>
            </header>
            <dl className="cc-facts">
              <div><dt>Agente que responde</dt><dd className={item.agent_id ? "is-ok" : "is-warn"}>{item.agent_name ?? (item.agent_id ? item.agent_id : "ninguno")}</dd></div>
              {item.owner_numbers?.length ? (
                <div>
                  <dt>Dueño (tu asistente)</dt>
                  <dd className={item.owner_mode ? "is-ok" : "is-warn"}>
                    {item.owner_numbers.map((n) => `+${n}`).join(", ")}
                    {item.owner_mode ? "" : " · falta el App Secret"}
                    {item.owner_only ? " · solo el dueño" : ""}
                  </dd>
                </div>
              ) : null}
              <div><dt>Verificado por Meta</dt><dd className={item.status.verified_at ? "is-ok" : "is-warn"}>{when(item.status.verified_at)}</dd></div>
              <div><dt>Último mensaje recibido</dt><dd>{when(item.status.last_inbound_at)}{signature ? <span className={signature.tone}> · {signature.label}</span> : null}</dd></div>
              <div><dt>Último envío</dt><dd className={item.status.last_send_error ? "is-error" : ""}>{item.status.last_send_error ? `Error: ${item.status.last_send_error}` : when(item.status.last_send_at)}</dd></div>
              {item.delivery && item.delivery.total > 0 ? (
                <div>
                  <dt>Entrega ({item.delivery.days} días)</dt>
                  <dd className={item.delivery.delivery_rate === null ? "" : item.delivery.delivery_rate >= 0.99 ? "is-ok" : "is-warn"}>
                    {item.delivery.delivery_rate === null ? "sin acuses todavía" : `${(item.delivery.delivery_rate * 100).toFixed(1)}% entregados`}
                    {` · ${item.delivery.total} enviados`}
                    {item.delivery.failed ? ` · ${item.delivery.failed} fallidos` : ""}
                    {item.delivery.retrying ? ` · ${item.delivery.retrying} reintentando` : ""}
                  </dd>
                </div>
              ) : null}
            </dl>
            <p className="tc-note">
              Tokens: {Object.entries(item.secret_hints).map(([name, hint]) => `${name === "access_token" ? "access token" : "App Secret"} ${hint}`).join(" · ") || "sin secretos guardados"}
              {item.status.last_test.at ? ` · Última prueba: ${item.status.last_test.ok ? "OK" : "falló"} (${item.status.last_test.detail})` : ""}
            </p>
            {item.warnings.length ? <ul className="wa-warnings">{item.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul> : null}
            {message && message.key === item.connection_id ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`} role="status">{message.text}</p> : null}
            {guide(item)}
            <div className="cc-actions cc-foot">
              <button type="button" className="ds-btn ds-btn--secondary ds-btn--sm" disabled={busy !== null}
                onClick={() => run(`test-${item.connection_id}`, async (token) => {
                  const result = await testWhatsAppConnection(token, scope, item.connection_id);
                  return `${result.ok ? "Conexión OK" : "La prueba falló"}: ${result.detail}`;
                }, item.connection_id)}>
                <i className={busy === `test-${item.connection_id}` ? "pi pi-spin pi-spinner" : "pi pi-bolt"} aria-hidden="true" /> Probar
              </button>
              <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setSendFor(item)}>
                <i className="pi pi-send" aria-hidden="true" /> Mensaje de prueba
              </button>
              {canManage ? (
                <>
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDraft(toDraft(item, data.defaults))}>
                    <i className="pi pi-pencil" aria-hidden="true" /> Editar
                  </button>
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" disabled={busy !== null}
                    onClick={() => window.confirm(`¿Desconectar ${item.label}? El agente dejará de responder este número.`) &&
                      run(`del-${item.connection_id}`, async (token) => { await deleteWhatsAppConnection(token, scope, item.connection_id); return "WhatsApp desconectado."; })}>
                    <i className="pi pi-trash" aria-hidden="true" /> Desconectar
                  </button>
                </>
              ) : null}
            </div>
          </section>
        );
      })}

      {data && (canManage || data.items.length === 0) ? (
        <section className="cc-card cc-card--emerald" aria-label="Conectar WhatsApp" data-testid="whatsapp-connections">
          <header className="cc-head">
            <span className="cc-logo wa-icon" aria-hidden="true"><i className="pi pi-whatsapp" /></span>
            <div>
              <h3>WhatsApp</h3>
              <p>WhatsApp Cloud API de Meta: el número del tenant, el agente que lo atiende y el webhook que recibe los mensajes.</p>
            </div>
            <span className={`ds-status ds-status--${data.items.length ? "ok" : "warn"}`}>
              <span className="ds-status-dot" aria-hidden="true" />
              {data.items.length ? `${data.items.length} número${data.items.length === 1 ? "" : "s"}` : "Sin configurar"}
            </span>
          </header>
          <dl className="cc-facts">
            <div><dt>Números conectados</dt><dd>{data.items.length}</dd></div>
            <div><dt>Agentes del tenant</dt><dd>{data.agents.length}</dd></div>
          </dl>
          {!canManage ? <p className="tc-note">Solo owner o admin del tenant pueden conectar números.</p> : null}
          {message && message.key === "" ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`} role="status">{message.text}</p> : null}
          {guide(null)}
          <div className="cc-actions cc-foot">
            {canManage ? (
              <button type="button" className="ds-btn ds-btn--secondary ds-btn--sm" onClick={() => setDraft(toDraft(null, data.defaults))}>
                <i className="pi pi-plus" aria-hidden="true" /> Conectar número de WhatsApp
              </button>
            ) : null}
          </div>
        </section>
      ) : null}

      {formDrawer}
      <SideDrawer open={sendFor !== null} onClose={() => setSendFor(null)} title="Enviar mensaje de prueba"
        subtitle="En modo desarrollo Meta solo entrega a los destinatarios de prueba registrados en la app.">
        <div className="tc-field">
          <div className="tc-field-head"><label htmlFor="wa-send-to">Número destino (formato internacional)</label></div>
          <input id="wa-send-to" className="tc-input ds-mono" placeholder="56912345678" value={testTo} onChange={(e) => setTestTo(e.target.value)} />
        </div>
        <div className="cc-actions">
          <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy !== null || !sendFor || testTo.trim().length < 8}
            onClick={() => sendFor && run(`send-${sendFor.connection_id}`, async (token) => {
              const result = await sendWhatsAppTest(token, scope, sendFor.connection_id, testTo, "Mensaje de prueba desde la plataforma.");
              if (!result.ok) throw new Error(result.error ?? "No se pudo enviar");
              setSendFor(null);
              return `Mensaje de prueba enviado (${result.message_id}).`;
            }, sendFor.connection_id)}>
            <i className="pi pi-send" aria-hidden="true" /> Enviar
          </button>
        </div>
      </SideDrawer>
    </>
  );
}
