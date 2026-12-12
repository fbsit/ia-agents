"use client";

/* Fase 22: Tenant > Conexiones > Tienda. Proveedores del registro (ClubHx, API generica...) con su formulario
   dibujado desde el esquema del proveedor; secretos de solo escritura (pistas enmascaradas); "Probar conexion"
   hace una lectura barata y "Probar herramienta" llama a la tienda real (las que escriben piden confirmacion).
   Fase 23: guia de configuracion del proveedor (Shopify) y aviso del flujo de compra propio que se publica solo.
   Fase 25: una tarjeta por tienda (identidad del proveedor) + tarjeta "Agregar tienda"; formularios en panel lateral. */

import "./tenant-connections.css";
import "./store-connections.css";
import "./store-setup-guide.css";
import "./connection-cards.css";
import "./provider-badge.css";
import { type CSSProperties, useCallback, useEffect, useMemo, useState } from "react";
import {
  type ProviderField,
  type StoreConnection,
  type StoreProvider,
  type StoreProvidersPayload,
  createStore,
  deleteStore,
  listStoreProviders,
  listStores,
  migrateLegacyStore,
  testStore,
  testStoreTool,
  updateStore,
} from "@/lib/commerce-api";
import { PROVIDER_BRANDS, brandStyle, providerBrand } from "@/lib/commerce-providers";
import { readSession } from "@/lib/session";
import { ProviderBadge } from "./provider-badge";
import { SideDrawer } from "./side-drawer";

type Tenant = { org_id: string; company_id: string };
type Draft = { connectionId: string | null; providerKey: string; label: string; baseUrl: string; config: Record<string, string>; secrets: Record<string, string> };
const WRITE_TOOLS = new Set(["create_payment_link", "create_order", "create_order_draft", "send_verification_code", "verify_verification_code", "create_checkout_link", "send_whatsapp"]);

function fieldValue(field: ProviderField, value: unknown): string {
  if (value === undefined || value === null) {
    if (field.default === undefined || field.default === null) return "";
    return typeof field.default === "string" ? field.default : JSON.stringify(field.default, null, 2);
  }
  if (field.type === "json") return typeof value === "string" ? value : JSON.stringify(value, null, 2);
  if (field.type === "multiselect") return Array.isArray(value) ? value.join(",") : String(value);
  return String(value);
}

function emptyDraft(provider: StoreProvider, store?: StoreConnection): Draft {
  const config: Record<string, string> = {};
  provider.fields.filter((field) => !field.secret && field.name !== "base_url").forEach((field) => (config[field.name] = fieldValue(field, store?.config[field.name])));
  return { connectionId: store?.connection_id ?? null, providerKey: provider.key, label: store?.label ?? provider.label, baseUrl: store?.base_url ?? "", config, secrets: {} };
}

function payloadFrom(draft: Draft, provider: StoreProvider): Record<string, unknown> {
  const config: Record<string, unknown> = {};
  provider.fields.forEach((field) => {
    if (field.secret || field.name === "base_url") return;
    const raw = draft.config[field.name] ?? "";
    config[field.name] = field.type === "multiselect" ? raw.split(",").filter(Boolean) : raw;
  });
  return { provider_key: draft.providerKey, label: draft.label, base_url: draft.baseUrl, config, secrets: draft.secrets };
}

export function StoreConnections({ org, canManage }: { org: Tenant; canManage: boolean }) {
  const scope = useMemo(() => ({ orgId: org.org_id, companyId: org.company_id }), [org.org_id, org.company_id]);
  const [catalog, setCatalog] = useState<StoreProvidersPayload | null>(null);
  const [stores, setStores] = useState<StoreConnection[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string; key: string } | null>(null);
  const [toolTest, setToolTest] = useState<{ storeId: string; tool: string; args: string; result: string } | null>(null);

  const load = useCallback(async () => {
    const token = readSession()?.accessToken;
    if (!token) return;
    try {
      const [providers, list] = await Promise.all([listStoreProviders(token, scope), listStores(token, scope)]);
      setCatalog(providers);
      setStores(list.items);
    } catch (exc) {
      setMessage({ ok: false, text: exc instanceof Error ? exc.message : "No se pudieron cargar las tiendas", key: "" });
    }
  }, [scope]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const providerOf = (key: string) => catalog?.providers.find((item) => item.key === key);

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
      const provider = providerOf(draft.providerKey);
      if (!provider) return "";
      const body = payloadFrom(draft, provider);
      const saved = draft.connectionId ? await updateStore(token, scope, draft.connectionId, body) : await createStore(token, scope, body);
      setDraft(null);
      if (saved.status !== "active") return `Tienda guardada como incompleta: falta ${saved.missing.join(", ")}.`;
      const created = saved.workflow_provisioning?.items.filter((item) => item.outcome === "created") ?? [];
      const warnings = saved.workflow_provisioning?.warnings ?? [];
      const flowNote = created.length ? ` Se publicó el flujo "${created.map((item) => item.name).join('", "')}" para esta tienda.` : "";
      return `Tienda "${saved.label}" guardada.${flowNote}${warnings.length ? ` Aviso: ${warnings.join(" ")}` : ""}`;
    }, draft.connectionId ?? "");

  const runToolTest = (store: StoreConnection) =>
    toolTest &&
    run(`tool-${store.connection_id}`, async (token) => {
      let args: Record<string, unknown> = {};
      try {
        args = JSON.parse(toolTest.args || "{}");
      } catch {
        throw new Error("Los argumentos no son JSON válido");
      }
      const write = WRITE_TOOLS.has(toolTest.tool);
      if (write && !window.confirm(`${toolTest.tool} escribe en la tienda real. ¿Ejecutar la prueba?`)) return "Prueba cancelada";
      const result = await testStoreTool(token, scope, store.connection_id, toolTest.tool, args, write);
      setToolTest({ ...toolTest, result: JSON.stringify(result, null, 2) });
      return result.ok ? `${toolTest.tool}: respondió en ${result.duration_ms} ms` : `${toolTest.tool}: ${result.error}`;
    }, store.connection_id);

  const renderField = (field: ProviderField) => {
    if (!draft) return null;
    if (field.name === "base_url") {
      return (
        <label key={field.name} className="tc-field sc-field">
          <span className="tc-field-head">{field.label}{field.required ? " *" : ""}</span>
          <input className="tc-input" value={draft.baseUrl} placeholder={field.placeholder} onChange={(e) => setDraft({ ...draft, baseUrl: e.target.value })} />
        </label>
      );
    }
    if (field.secret) {
      const hint = stores.find((item) => item.connection_id === draft.connectionId)?.secret_hints[field.name];
      return (
        <label key={field.name} className="tc-field sc-field">
          <span className="tc-field-head">
            {field.label}
            {field.required ? " *" : ""} {hint ? <span className="tc-saved">guardado {hint}</span> : null}
          </span>
          <input className="tc-input" type="password" autoComplete="new-password" placeholder={hint ? "Dejar vacío para conservar" : ""}
            value={draft.secrets[field.name] ?? ""} onChange={(e) => setDraft({ ...draft, secrets: { ...draft.secrets, [field.name]: e.target.value } })} />
          {field.help ? <span className="tc-note">{field.help}</span> : null}
        </label>
      );
    }
    const value = draft.config[field.name] ?? "";
    const set = (next: string) => setDraft({ ...draft, config: { ...draft.config, [field.name]: next } });
    if (field.type === "json") {
      return (
        <label key={field.name} className="tc-field sc-field sc-field--wide">
          <span className="tc-field-head">{field.label}{field.required ? " *" : ""}</span>
          <textarea className="tc-input sc-json ds-mono" rows={12} value={value} onChange={(e) => set(e.target.value)} spellCheck={false} />
          {field.help ? <span className="tc-note">{field.help}</span> : null}
        </label>
      );
    }
    if (field.type === "select") {
      return (
        <label key={field.name} className="tc-field sc-field">
          <span className="tc-field-head">{field.label}</span>
          <select className="tc-input" value={value} onChange={(e) => set(e.target.value)}>
            {field.options.map((option) => (
              <option key={option} value={option}>{option}</option>
            ))}
          </select>
          {field.help ? <span className="tc-note">{field.help}</span> : null}
        </label>
      );
    }
    if (field.type === "multiselect") {
      const selected = new Set(value.split(",").filter(Boolean));
      return (
        <fieldset key={field.name} className="tc-field sc-field sc-field--wide">
          <span className="tc-field-head">{field.label}</span>
          <div className="sc-chips">
            {field.options.map((option) => (
              <label key={option} className="sc-chip">
                <input type="checkbox" checked={selected.has(option)} onChange={(e) => {
                  const next = new Set(selected);
                  if (e.target.checked) next.add(option); else next.delete(option);
                  set(Array.from(next).join(","));
                }} />
                {catalog?.capabilities[option] ?? option}
              </label>
            ))}
          </div>
        </fieldset>
      );
    }
    return (
      <label key={field.name} className="tc-field sc-field">
        <span className="tc-field-head">{field.label}{field.required ? " *" : ""}</span>
        <input className="tc-input" value={value} placeholder={field.placeholder} onChange={(e) => set(e.target.value)} />
        {field.help ? <span className="tc-note">{field.help}</span> : null}
      </label>
    );
  };

  const brandOf = (key: string) => providerBrand(key, providerOf(key)?.brand ? { ...providerOf(key)?.brand, label: PROVIDER_BRANDS[key]?.label ?? providerOf(key)?.label } : null);
  const draftProvider = draft ? providerOf(draft.providerKey) : undefined;
  const toolStore = toolTest ? stores.find((item) => item.connection_id === toolTest.storeId) : undefined;
  const toolsOf = (store: StoreConnection) => providerOf(store.provider_key)?.key === "generic_http"
    ? Object.keys((store.config.tool_mappings as Record<string, unknown>) ?? {})
    : (catalog?.tools ?? []).filter((tool) => tool !== "send_whatsapp");

  return (
    <>
      {stores.map((store) => {
        const provider = providerOf(store.provider_key);
        const brand = brandOf(store.provider_key);
        const guideSteps = provider?.setup_guide ?? [];
        return (
          <section key={store.connection_id} className="cc-card pv-accent-top" style={brandStyle(brand) as CSSProperties} aria-label={`Tienda ${store.label}`}
            data-testid="store-card">
            <header className="cc-head">
              <span className="cc-logo cc-logo--brand" aria-hidden="true">{brand.monogram}</span>
              <div>
                <h3>Tienda · {store.label}</h3>
                <p><ProviderBadge brand={brand} size="sm" /> {store.base_url || String(store.config.shop_domain ?? "") || "sin URL"}</p>
              </div>
              <span className={`ds-status ds-status--${store.status === "active" ? "ok" : "warn"}`}>
                <span className="ds-status-dot" aria-hidden="true" />
                {store.status === "active" ? "Activa" : "Incompleta"}
              </span>
            </header>
            <dl className="cc-facts">
              <div><dt>Última prueba</dt><dd className={store.last_test.at ? (store.last_test.ok ? "is-ok" : "is-error") : "is-warn"}>
                {store.last_test.at ? `${store.last_test.ok ? "OK" : "Falló"} · ${store.last_test.detail ?? ""}` : "Sin probar"}</dd></div>
              <div><dt>Secretos</dt><dd>{Object.entries(store.secret_hints).map(([name, hint]) => `${name}: ${hint}`).join(" · ") || "Sin secretos guardados"}</dd></div>
            </dl>
            {store.missing.length ? <p className="tc-msg tc-msg--error">Falta: {store.missing.join(", ")}</p> : null}
            <div className="sc-chips">
              {Object.entries(store.capabilities).map(([key, on]) => (
                <span key={key} className={`sc-cap${on ? " is-on" : ""}`}>{on ? "✓" : "–"} {catalog?.capabilities[key] ?? key}</span>
              ))}
            </div>
            {message && message.key === store.connection_id ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`} role="status">{message.text}</p> : null}
            {guideSteps.length ? (
              <details className="cc-guide">
                <summary>Cómo configurarla</summary>
                <div className="cc-guide-body"><ol>{guideSteps.map((step) => <li key={step}>{step}</li>)}</ol></div>
              </details>
            ) : null}
            <div className="cc-actions cc-foot">
              <button type="button" className="ds-btn ds-btn--secondary ds-btn--sm" disabled={busy !== null || store.status !== "active"}
                onClick={() => run(`test-${store.connection_id}`, async (token) => { const r = await testStore(token, scope, store.connection_id); return `${r.ok ? "Conexión OK" : "La prueba falló"}: ${r.detail}`; }, store.connection_id)}>
                <i className={busy === `test-${store.connection_id}` ? "pi pi-spin pi-spinner" : "pi pi-bolt"} aria-hidden="true" /> Probar
              </button>
              {provider?.supports_tool_test ? (
                <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" disabled={store.status !== "active"}
                  onClick={() => setToolTest({ storeId: store.connection_id, tool: toolsOf(store)[0] ?? "get_product_availability", args: '{"query": "cafe", "limit": 3}', result: "" })}>
                  <i className="pi pi-wrench" aria-hidden="true" /> Probar herramienta
                </button>
              ) : null}
              {canManage ? (
                <>
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => provider && setDraft(emptyDraft(provider, store))}>
                    <i className="pi pi-pencil" aria-hidden="true" /> Editar
                  </button>
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm"
                    onClick={() => window.confirm(`¿Eliminar la tienda "${store.label}"? Los agentes que la usan quedan sin tienda.`) &&
                      run(`del-${store.connection_id}`, async (token) => { await deleteStore(token, scope, store.connection_id); return "Tienda eliminada"; })}>
                    <i className="pi pi-trash" aria-hidden="true" /> Desconectar
                  </button>
                </>
              ) : null}
            </div>
          </section>
        );
      })}

      {catalog && (canManage || stores.length === 0) ? (
        <section className="cc-card cc-add" aria-label="Agregar tienda" data-testid="store-connections">
          <span className="cc-logo" aria-hidden="true"><i className="pi pi-shopping-cart" /></span>
          <div>
            <h3 className="cc-add-title">Agregar tienda</h3>
            <p className="tc-note">El agente busca productos, arma el carrito y genera el pago con la tienda del tenant. Cada proveedor trae su flujo de compra.</p>
          </div>
          {message && message.key === "" ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`} role="status">{message.text}</p> : null}
          {canManage ? (
            <div className="cc-add-buttons">
              {catalog.providers.map((provider) => {
                const brand = brandOf(provider.key);
                return (
                  <button key={provider.key} type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDraft(emptyDraft(provider))}>
                    <ProviderBadge brand={{ ...brand, label: provider.label }} size="sm" />
                  </button>
                );
              })}
              <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" disabled={busy !== null}
                onClick={() => run("migrate", async (token) => {
                  const result = await migrateLegacyStore(token, scope);
                  if (result.outcome === "nothing_to_migrate") return "No hay configuración antigua de ClubHx (CLUBHX_*) para migrar.";
                  const store = result.connection;
                  return `${result.outcome === "created" ? "Tienda creada" : "Tienda actualizada"} desde la configuración antigua${store?.missing.length ? `; falta: ${store.missing.join(", ")}` : ""}.`;
                })}>
                <i className="pi pi-download" aria-hidden="true" /> Migrar configuración ClubHx
              </button>
            </div>
          ) : <p className="tc-note">Solo owner o admin del tenant pueden agregar tiendas.</p>}
        </section>
      ) : null}

      <SideDrawer open={draft !== null} onClose={() => setDraft(null)} testId="store-form"
        title={`${draft?.connectionId ? "Editar tienda" : "Nueva tienda"} · ${draftProvider?.label ?? ""}`} subtitle={draftProvider?.description}>
        {draft ? (
          <>
            <label className="tc-field sc-field">
              <span className="tc-field-head">Nombre</span>
              <input className="tc-input" value={draft.label} onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
            </label>
            {(draftProvider?.setup_guide ?? []).length ? (
              <div className="ssg-guide" data-testid="store-setup-guide">
                <span className="ssg-guide-head"><i className="pi pi-info-circle" aria-hidden="true" /> Cómo configurarla</span>
                <ol className="ssg-steps">
                  {draftProvider?.setup_guide?.map((step) => (
                    <li key={step}>{step.split(/(\b[a-z]+(?:_[a-z]+)+\b)/).map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part))}</li>
                  ))}
                </ol>
                {draftProvider?.has_workflow ? (
                  <p className="ssg-flow-note">Al guardar la tienda activa se crea y publica su flujo de compra propio; los agentes que usen esta tienda lo toman automáticamente.</p>
                ) : null}
              </div>
            ) : null}
            <div className="sc-fields">{draftProvider?.fields.map(renderField)}</div>
            {message && !message.ok && message.key === (draft.connectionId ?? "") ? <p className="tc-msg tc-msg--error" role="alert">{message.text}</p> : null}
            <div className="cc-actions">
              <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy !== null} onClick={() => void save()}>
                <i className="pi pi-save" aria-hidden="true" /> Guardar tienda
              </button>
              <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => setDraft(null)}>Cancelar</button>
            </div>
          </>
        ) : null}
      </SideDrawer>

      <SideDrawer open={toolTest !== null} onClose={() => setToolTest(null)} title={`Probar herramienta · ${toolStore?.label ?? ""}`}
        subtitle="Llama a la tienda real; las herramientas que escriben piden confirmación." testId="tool-test">
        {toolTest && toolStore ? (
          <div className="sc-tooltest">
            <select className="tc-input" value={toolTest.tool} onChange={(e) => setToolTest({ ...toolTest, tool: e.target.value })}>
              {toolsOf(toolStore).map((tool) => (
                <option key={tool} value={tool}>{tool}{WRITE_TOOLS.has(tool) ? " (escribe)" : ""}</option>
              ))}
            </select>
            <textarea className="tc-input sc-json ds-mono" rows={3} value={toolTest.args} onChange={(e) => setToolTest({ ...toolTest, args: e.target.value })} />
            <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" disabled={busy !== null} onClick={() => void runToolTest(toolStore)}>Probar</button>
            {message && message.key === toolStore.connection_id ? <p className={`tc-msg ${message.ok ? "tc-msg--ok" : "tc-msg--error"}`}>{message.text}</p> : null}
            {toolTest.result ? <pre className="sc-result ds-mono">{toolTest.result}</pre> : null}
          </div>
        ) : null}
      </SideDrawer>
    </>
  );
}
