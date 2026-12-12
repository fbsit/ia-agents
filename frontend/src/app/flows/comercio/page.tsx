"use client";

/* Fase 23: "Flujos de compra" — flujos de compra de todos los tenants del usuario, con proveedor, estado,
   version, tiendas que lo usan y agentes vinculados. No se crean desde aqui: el flujo generico ya existe y
   el de cada proveedor (p. ej. Shopify) se publica solo al conectar su tienda en Tenant > Conexiones > Tienda.
   Fase 25: secciones por proveedor (identidad visual del registro), un flujo por proveedor. */

import "../flows.css";
import "./commerce-flows.css";
import "./flow-providers.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type CSSProperties, useEffect, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { type CommerceWorkflowItem, listCommerceWorkflows } from "@/lib/commerce-api";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import { ProviderBadge } from "@/components/provider-badge";
import { type ProviderBrand, brandStyle, providerBrand, providerFromDescription } from "@/lib/commerce-providers";

type Org = { org_id: string; company_id: string; name: string };
type TenantFlows = { org: Org; items: CommerceWorkflowItem[]; labels: Record<string, string>; brands: Record<string, Partial<ProviderBrand>>; error: string };

const STATUS_META: Record<string, { tone: string; label: string }> = {
  published: { tone: "ok", label: "Publicado" },
  draft: { tone: "warn", label: "Borrador" },
  archived: { tone: "muted", label: "Archivado" },
};
export default function CommerceFlowsPage() {
  const router = useRouter();
  const [tenants, setTenants] = useState<TenantFlows[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    const load = async () => {
      try {
        const orgs = await listOrganizations(session.accessToken);
        const results = await Promise.all(
          orgs.map(async (org): Promise<TenantFlows> => {
            try {
              const payload = await listCommerceWorkflows(session.accessToken, { orgId: org.org_id, companyId: org.company_id });
              return { org, items: payload.items, labels: payload.provider_labels ?? {}, brands: payload.brands ?? {}, error: "" };
            } catch (exc) {
              return { org, items: [], labels: {}, brands: {}, error: exc instanceof Error ? exc.message : "No se pudieron cargar los flujos" };
            }
          }),
        );
        setTenants(results);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudieron cargar los tenants");
      } finally {
        setLoading(false);
      }
    };
    void load();
  }, [router]);

  const total = tenants.reduce((sum, tenant) => sum + tenant.items.length, 0);
  // Fase 25: una seccion por proveedor (identidad visual del registro); "Sin proveedor" al final.
  const groupMap = new Map<string, { brand: ProviderBrand; rows: Array<{ tenant: TenantFlows; item: CommerceWorkflowItem }> }>();
  for (const tenant of tenants) {
    for (const item of tenant.items) {
      const key = item.provider_key ?? providerFromDescription(item.description) ?? "";
      const entry = groupMap.get(key) ?? { brand: providerBrand(key, tenant.brands[key] ?? null), rows: [] };
      entry.rows.push({ tenant, item });
      groupMap.set(key, entry);
    }
  }
  const order = ["clubhx", "shopify", "generic_http"];
  const groups = Array.from(groupMap.entries())
    .sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : (order.indexOf(a) + 99) % 100 - (order.indexOf(b) + 99) % 100))
    .map(([, value]) => value);

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface fl-list-page cf-page" aria-busy={loading}>
          <section className="fl-list-header" aria-label="Resumen de flujos de compra">
            <div className="fl-list-copy">
              <p className="ds-kicker">
                <span className="ds-kicker-dot" aria-hidden="true" /> Orquestación · Flujos de compra
              </p>
              <h1>Flujos de compra</h1>
              <p>
                Etapas del checkout conversacional de cada tenant. El flujo de cada proveedor de tienda (por ejemplo Shopify) se publica solo al
                conectar la tienda en <strong>Tenant &gt; Conexiones &gt; Tienda</strong>, y los agentes que usan esa tienda lo toman automáticamente.
              </p>
            </div>
            <span className="ds-mono-muted cf-total">{loading ? "Cargando…" : `${total} flujo${total === 1 ? "" : "s"} en ${tenants.length} tenant${tenants.length === 1 ? "" : "s"}`}</span>
          </section>

          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>Error en flujos de compra</strong>
                <p>{error}</p>
              </div>
            </div>
          ) : null}

          {loading ? (
            <div className="ds-grid-12 cf-grid">
              {[0, 1].map((key) => (
                <div key={key} className="ds-panel cf-card ds-col-6 ds-col-md-full" aria-hidden="true">
                  <span className="ds-skel ds-skel--title" />
                  <span className="ds-skel ds-skel--line" />
                </div>
              ))}
            </div>
          ) : (
            <>
              {groups.map((group) => (
                <section key={group.brand.key || "none"} className="cf-provider-section pv-accent" style={brandStyle(group.brand) as CSSProperties}
                  aria-label={`Flujos de compra ${group.brand.label}`} data-testid="commerce-flows-provider" data-provider={group.brand.key || "none"}>
                  <header className="cf-provider-head">
                    <span className="cf-provider-logo" aria-hidden="true">{group.brand.monogram}</span>
                    <h2>{group.brand.key ? group.brand.label : "Sin proveedor"}</h2>
                    <span className="ds-mono-muted">{group.rows.length} flujo{group.rows.length === 1 ? "" : "s"}</span>
                    {!group.brand.key ? <span className="cf-provider-warn">Asigna una tienda del tenant para que el flujo tome un proveedor</span> : null}
                  </header>
                  <div className="ds-grid-12 cf-grid">
                    {group.rows.map(({ tenant, item }) => {
                      const status = STATUS_META[item.status] ?? { tone: "muted", label: item.status };
                      return (
                        <article key={item.flow_id} className="ds-panel cf-card pv-accent ds-col-6 ds-col-md-full" style={brandStyle(group.brand) as CSSProperties}
                          data-testid="commerce-flow-card" data-flow-name={item.name}>
                          <header className="cf-card-head">
                            <span className="fl-flow-icon" aria-hidden="true"><i className={`pi ${group.brand.icon}`} /></span>
                            <div className="cf-card-title">
                              <strong>{item.name}</strong>
                              <span className="ds-mono-muted">{tenant.org.name} · {item.published_version ? `v${item.published_version}` : "sin versión publicada"} · {item.flow_id.slice(0, 8)}</span>
                            </div>
                            <span className={`ds-status ds-status--${status.tone}`}>
                              <span className="ds-status-dot" aria-hidden="true" />
                              {status.label}
                            </span>
                          </header>
                          <div className="cf-badges">
                            <ProviderBadge brand={group.brand} size="sm" warning={group.brand.key ? undefined : "Asigna una tienda"} />
                          </div>
                          <dl className="cf-facts">
                            <div>
                              <dt>Tiendas</dt>
                              <dd>
                                {item.connections.length
                                  ? item.connections.map((connection) => (
                                      <span key={connection.connection_id} className="cf-chip">
                                        {connection.label}
                                        <span className="ds-mono-muted"> · {connection.provider_label}{connection.status === "active" ? "" : " (incompleta)"}</span>
                                      </span>
                                    ))
                                  : <span className="ds-mono-muted">Ninguna tienda la usa</span>}
                              </dd>
                            </div>
                            <div>
                              <dt>Agentes</dt>
                              <dd>
                                {item.agents.length
                                  ? item.agents.map((agent) => (
                                      <Link key={agent.agent_id} className="cf-chip cf-chip--link"
                                        href={`/agents/${encodeURIComponent(agent.agent_id)}/herramientas?company_id=${encodeURIComponent(item.company_id)}`}>
                                        {agent.agent_name}
                                        <span className="ds-mono-muted"> · {agent.mode === "explicito" ? "elegido" : "automático"}</span>
                                      </Link>
                                    ))
                                  : <span className="ds-mono-muted">Ningún agente vinculado</span>}
                              </dd>
                            </div>
                          </dl>
                          <footer className="cf-card-foot">
                            <Link className="cf-tenant-link" href={`/tenants/${encodeURIComponent(item.org_id)}?tab=conexiones`}>Tiendas del tenant</Link>
                            <Link className="fl-link-btn" href={`/flows/${encodeURIComponent(item.flow_id)}?org=${encodeURIComponent(item.org_id)}`}>
                              Abrir editor <i className="pi pi-arrow-right" aria-hidden="true" />
                            </Link>
                          </footer>
                        </article>
                      );
                    })}
                  </div>
                </section>
              ))}
              {tenants.filter((tenant) => tenant.error || tenant.items.length === 0).map((tenant) => (
                <div key={tenant.org.org_id} className="ds-panel cf-empty" data-testid="commerce-flows-tenant">
                  <i className="pi pi-shopping-cart" aria-hidden="true" />
                  <p>
                    <strong>{tenant.org.name}</strong>:{" "}
                    {tenant.error || "aún no tiene flujos de compra. Conecta una tienda en Conexiones: cada proveedor publica su propio flujo automáticamente."}{" "}
                    <Link className="cf-tenant-link" href={`/tenants/${encodeURIComponent(tenant.org.org_id)}?tab=conexiones`}>Tiendas del tenant</Link>
                  </p>
                </div>
              ))}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
