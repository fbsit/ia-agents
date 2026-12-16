"use client";

import "./flows.css";
import "./flow-integrations.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { createFlow, listFlows, listOrganizations, type FlowPayload } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import { metaFor, parseGraph, serializeGraph } from "./flow-model";
import { FlowTemplatesModal } from "./flow-templates-modal";

type Org = { org_id: string; company_id: string; name: string };

const STATUS_META: Record<FlowPayload["status"], { tone: string; label: string }> = {
  published: { tone: "ok", label: "Publicado" },
  draft: { tone: "warn", label: "Borrador" },
  archived: { tone: "muted", label: "Archivado" },
};

/* Grafo inicial de un flujo nuevo: solo el disparador de chat. */
const STARTER_GRAPH = serializeGraph({
  nodes: [{ id: "n_trigger", type: "trigger.chat", name: "Mensaje de chat", position: { x: 80, y: 160 }, config: { channel: "web" } }],
  edges: [],
});

export default function FlowsPage() {
  const router = useRouter();
  const [organizations, setOrganizations] = useState<Org[]>([]);
  const [org, setOrg] = useState<Org | null>(null);
  const [flows, setFlows] = useState<FlowPayload[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [query, setQuery] = useState("");
  const [templatesOpen, setTemplatesOpen] = useState(false);

  const load = async (accessToken: string, target: Org) => {
    setLoading(true);
    setError("");
    try {
      setFlows(await listFlows(accessToken, { orgId: target.org_id, companyId: target.company_id }));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudieron cargar los flujos");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    const bootstrap = async () => {
      try {
        const orgs = await listOrganizations(session.accessToken);
        if (orgs.length === 0) {
          router.replace("/onboarding");
          return;
        }
        setOrganizations(orgs);
        setOrg(orgs[0]);
        await load(session.accessToken, orgs[0]);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudo inicializar Flows");
        setLoading(false);
      }
    };
    void bootstrap();
  }, [router]);

  const changeOrg = (value: string) => {
    const session = readSession();
    const match = organizations.find((item) => `${item.org_id}::${item.company_id}` === value);
    if (!session || !match) {
      return;
    }
    setOrg(match);
    void load(session.accessToken, match);
  };

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    const session = readSession();
    if (!session || !org || !name.trim()) {
      return;
    }
    setCreating(true);
    setError("");
    try {
      const created = await createFlow(session.accessToken, {
        org_id: org.org_id,
        company_id: org.company_id,
        name: name.trim(),
        description: description.trim(),
        graph_json: STARTER_GRAPH,
        status: "draft",
      });
      router.push(`/flows/${created.flow_id}?org=${encodeURIComponent(org.org_id)}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear el flujo");
      setCreating(false);
    }
  };

  const needle = query.trim().toLowerCase();
  const visible = flows.filter((flow) => !needle || `${flow.name} ${flow.description}`.toLowerCase().includes(needle));
  const published = flows.filter((flow) => flow.status === "published").length;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface fl-list-page" aria-busy={loading}>
          <section className="fl-list-header" aria-label="Resumen de flujos">
            <div className="fl-list-copy">
              <p className="ds-kicker">
                <span className="ds-kicker-dot" aria-hidden="true" /> Orquestación · Flows
              </p>
              <h1>Flujos de agentes</h1>
              <p>
                Diseña flujos visuales que combinan disparadores, agentes RAG, skills publicadas y guardrails, y depúralos paso a paso con
                ejecuciones reales de {org ? <strong>{org.name}</strong> : "tu organización"}.
              </p>
            </div>
            <label className="fl-org-select">
              <span className="ds-label">Organización</span>
              <select className="fl-input" value={org ? `${org.org_id}::${org.company_id}` : ""} onChange={(event) => changeOrg(event.target.value)}>
                {organizations.map((item) => (
                  <option key={item.org_id} value={`${item.org_id}::${item.company_id}`}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
          </section>

          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>Error en flows</strong>
                <p>{error}</p>
              </div>
            </div>
          ) : null}

          <div className="ds-grid-12 fl-list-layout">
            <section className="ds-col-8 ds-col-md-full fl-list-main" aria-label="Flujos de la organización">
              <div className="fl-list-tools">
                <label className="fl-search">
                  <i className="pi pi-search" aria-hidden="true" />
                  <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Buscar flujo…" aria-label="Buscar flujo" />
                </label>
                <span className="fi-list-actions">
                  <span className="ds-mono-muted">
                    {flows.length} flujo{flows.length === 1 ? "" : "s"} · {published} publicado{published === 1 ? "" : "s"}
                  </span>
                  <button type="button" className="ds-btn ds-btn--outline fl-btn" onClick={() => setTemplatesOpen(true)} disabled={!org}>
                    <i className="pi pi-clone" aria-hidden="true" />
                    Plantillas
                  </button>
                </span>
              </div>
              {loading ? (
                <div className="fl-flow-grid">
                  {[0, 1].map((key) => (
                    <div key={key} className="ds-panel fl-flow-card" aria-hidden="true">
                      <span className="ds-skel ds-skel--title" />
                      <span className="ds-skel ds-skel--line" />
                    </div>
                  ))}
                </div>
              ) : visible.length === 0 ? (
                <div className="ds-panel fl-empty">
                  <i className="pi pi-sitemap" aria-hidden="true" />
                  <p>{flows.length === 0 ? "Esta organización aún no tiene flujos. Crea el primero." : "Sin coincidencias."}</p>
                </div>
              ) : (
                <div className="fl-flow-grid">
                  {visible.map((flow) => {
                    const { graph } = parseGraph(flow.graph_json);
                    const status = STATUS_META[flow.status];
                    const types = Array.from(new Set(graph.nodes.map((node) => node.type)));
                    return (
                      <Link
                        key={flow.flow_id}
                        href={`/flows/${flow.flow_id}?org=${encodeURIComponent(flow.org_id)}`}
                        className="ds-panel fl-flow-card"
                        data-flow-name={flow.name}
                      >
                        <header>
                          <span className="fl-flow-icon" aria-hidden="true">
                            <i className="pi pi-sitemap" />
                          </span>
                          <div className="fl-flow-title">
                            <strong>{flow.name}</strong>
                            <span className="ds-mono-muted">
                              {flow.published_version ? `v${flow.published_version}` : "sin versión"} · {flow.flow_id.slice(0, 8)}
                            </span>
                          </div>
                          <span className={`ds-status ds-status--${status.tone}`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {status.label}
                          </span>
                        </header>
                        <p>{flow.description || "Sin descripción"}</p>
                        <footer>
                          <span className="ds-mono">
                            {graph.nodes.length} nodos · {graph.edges.length} conexiones
                          </span>
                          <span className="fl-flow-types">
                            {types.slice(0, 5).map((type) => (
                              <i key={type} className={`pi ${metaFor(type).icon}`} title={metaFor(type).label} aria-label={metaFor(type).label} />
                            ))}
                          </span>
                          <span className="fl-link-btn">
                            Abrir editor <i className="pi pi-arrow-right" aria-hidden="true" />
                          </span>
                        </footer>
                      </Link>
                    );
                  })}
                </div>
              )}
            </section>

            <aside className="ds-col-4 ds-col-md-full ds-panel fl-create" aria-label="Crear flujo">
              <header className="fl-insp-head">
                <span className="fl-insp-icon fl-insp-icon--cyan" aria-hidden="true">
                  <i className="pi pi-plus" />
                </span>
                <div className="fl-insp-title">
                  <h2>Nuevo flujo</h2>
                  <p className="ds-mono-muted">Empieza con un disparador de chat</p>
                </div>
              </header>
              <form className="fl-create-form" onSubmit={handleCreate}>
                <div className="fl-field">
                  <label className="fl-field-label" htmlFor="flow-name">
                    Nombre
                  </label>
                  <input id="flow-name" className="fl-input" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} placeholder="Atención postventa" />
                </div>
                <div className="fl-field">
                  <label className="fl-field-label" htmlFor="flow-description">
                    Descripción
                  </label>
                  <textarea
                    id="flow-description"
                    className="fl-input"
                    rows={3}
                    value={description}
                    maxLength={500}
                    onChange={(event) => setDescription(event.target.value)}
                    placeholder="Qué resuelve este flujo"
                  />
                </div>
                <button type="submit" className="ds-btn ds-btn--primary fl-btn" disabled={creating || !name.trim() || !org}>
                  <i className={creating ? "pi pi-spin pi-spinner" : "pi pi-plus"} aria-hidden="true" />
                  Crear y abrir editor
                </button>
              </form>
            </aside>
          </div>
          {templatesOpen ? <FlowTemplatesModal org={org} onClose={() => setTemplatesOpen(false)} /> : null}
        </main>
      </div>
    </div>
  );
}
