"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { type StandardActionTemplate, listStandardActions } from "@/lib/agent-tools-api";
import { createFlow } from "@/lib/platform-api";
import { readSession } from "@/lib/session";
import { metaFor } from "./flow-model";
import "./flow-standard.css";
import { FLOW_TEMPLATES, templateGraphJson } from "./flow-templates";

type Org = { org_id: string; company_id: string; name: string };

type Props = {
  org: Org | null;
  onClose: () => void;
};

/** Galería de plantillas: crea un flujo en borrador y abre el editor. */
export function FlowTemplatesModal({ org, onClose }: Props) {
  const router = useRouter();
  const [creating, setCreating] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [standard, setStandard] = useState<StandardActionTemplate[]>([]);

  // Fase 19: acciones estandar (grafos generados por el motor, sin cuenta elegida).
  useEffect(() => {
    const session = readSession();
    if (!session || !org) {
      return undefined;
    }
    let cancelled = false;
    listStandardActions(session.accessToken, { orgId: org.org_id, companyId: org.company_id })
      .then((payload) => {
        if (!cancelled) {
          setStandard(payload.items);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [org]);

  const instantiateStandard = async (item: StandardActionTemplate) => {
    const session = readSession();
    if (!session || !org) {
      return;
    }
    setCreating(item.action);
    setError("");
    try {
      const created = await createFlow(session.accessToken, {
        org_id: org.org_id,
        company_id: org.company_id,
        name: `${item.name} (copia)`,
        description: item.description.replace(item.marker, "").trim(),
        graph_json: JSON.stringify(item.graph),
        status: "draft",
      });
      router.push(`/flows/${created.flow_id}?org=${encodeURIComponent(org.org_id)}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear el flujo");
      setCreating(null);
    }
  };

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  const instantiate = async (templateId: string) => {
    const session = readSession();
    const template = FLOW_TEMPLATES.find((item) => item.id === templateId);
    if (!session || !org || !template) {
      return;
    }
    setCreating(templateId);
    setError("");
    try {
      const created = await createFlow(session.accessToken, {
        org_id: org.org_id,
        company_id: org.company_id,
        name: template.name,
        description: template.description,
        graph_json: templateGraphJson(template),
        status: "draft",
      });
      router.push(`/flows/${created.flow_id}?org=${encodeURIComponent(org.org_id)}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear el flujo");
      setCreating(null);
    }
  };

  return (
    <div className="fi-overlay" role="presentation" onClick={onClose}>
      <section
        className="ds-panel fi-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="fi-templates-title"
        data-testid="flow-templates"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="fi-modal-head">
          <div>
            <p className="ds-kicker">
              <span className="ds-kicker-dot" aria-hidden="true" /> Plantillas · Google, Slack y herramientas
            </p>
            <h2 id="fi-templates-title">Empezar desde una plantilla</h2>
            <p className="fi-modal-sub">
              Se crea un flujo en borrador en {org ? <strong>{org.name}</strong> : "tu organización"}. Después elige en el inspector las conexiones, el agente y el canal
              marcados como pendientes.
            </p>
          </div>
          <button type="button" className="fl-icon-btn" onClick={onClose} aria-label="Cerrar plantillas">
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        </header>
        {error ? (
          <div className="ds-alert ds-alert--danger" role="alert">
            <i className="pi pi-exclamation-triangle" aria-hidden="true" />
            <div>
              <p>{error}</p>
            </div>
          </div>
        ) : null}
        {standard.length > 0 ? (
          <section className="fi-standard" aria-label="Acciones estándar">
            <span className="ds-label">Acciones estándar · Herramienta → Validar política → Acción → Respuesta estándar</span>
            <p className="fi-modal-sub">
              Se recomienda crearlas desde Agentes &gt; Herramientas (&quot;Crear todas las acciones estándar&quot;), que las publica con la cuenta del tenant y las mantiene
              actualizadas. Aquí puedes crear una copia editable.
            </p>
            <div className="fi-standard-grid">
              {standard.map((item) => (
                <article key={item.action} className="fi-standard-item" data-standard-action={item.action}>
                  <strong>{item.name}</strong>
                  <span className="ds-mono-muted">
                    {item.tool_name}
                    {item.flow_id ? " · ya existe en el tenant" : ""}
                  </span>
                  <button type="button" className="ds-btn ds-btn--outline ds-btn--sm fl-btn" disabled={!org || creating !== null} onClick={() => void instantiateStandard(item)}>
                    <i className={creating === item.action ? "pi pi-spin pi-spinner" : "pi pi-copy"} aria-hidden="true" /> Copia editable
                  </button>
                </article>
              ))}
            </div>
          </section>
        ) : null}
        <div className="fi-template-grid">
          {FLOW_TEMPLATES.map((template) => {
            const types = template.graph.nodes.map((node) => node.type);
            return (
              <article key={template.id} className="fi-template" data-template-id={template.id}>
                <h3>{template.name}</h3>
                <p>{template.description}</p>
                <ol className="fi-template-steps" aria-label="Nodos de la plantilla">
                  {types.map((type, index) => (
                    <li key={`${type}-${index}`} title={metaFor(type).label}>
                      <i className={`pi ${metaFor(type).icon} fi-tone--${metaFor(type).tone}`} aria-hidden="true" />
                      <span className="fi-sr">{metaFor(type).label}</span>
                    </li>
                  ))}
                </ol>
                <div className="fi-template-req">
                  <span className="ds-label">Pendiente al crear</span>
                  <span className="ds-mono-muted">{template.requirements.join(" · ")}</span>
                </div>
                <footer>
                  <span className="ds-mono-muted">
                    {template.graph.nodes.length} nodos · {template.graph.edges.length} conexiones
                  </span>
                  <button type="button" className="ds-btn ds-btn--primary fl-btn" disabled={!org || creating !== null} onClick={() => void instantiate(template.id)}>
                    <i className={creating === template.id ? "pi pi-spin pi-spinner" : "pi pi-plus"} aria-hidden="true" />
                    Usar plantilla
                  </button>
                </footer>
              </article>
            );
          })}
        </div>
      </section>
    </div>
  );
}
