"use client";

import { Card } from "primereact/card";
import { Message } from "primereact/message";
import { useParams, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { getAgentSetupStatus, type AgentSetupStatusPayload } from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";
import { AgentProfilePanel } from "./agent-profile-panel";
import { BudgetPanel } from "./budget-panel";

export default function AgentSetupPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;

  const [status, setStatus] = useState<AgentSetupStatusPayload | null>(null);
  const [error, setError] = useState("");

  const pulse = status?.progress_percent ?? 0;
  const highlights = [
    {
      label: "Progreso",
      value: `${status?.progress_percent ?? 0}%`,
      detail: "Checklist de setup",
    },
    {
      label: "Backend activo",
      value: status?.rag_backend ?? "--",
      detail: "Modo de retrieval configurado",
    },
    {
      label: "Documentos",
      value: status ? `${status.documents_indexed}/${status.documents_total}` : "0/0",
      detail: "Indice operativo",
    },
    {
      label: "Ready to publish",
      value: status?.ready_to_publish ? "si" : "no",
      detail: "Salida a produccion",
    },
  ];

  useEffect(() => {
    const load = async () => {
      const session = readSession();
      if (!session) {
        window.location.assign("/");
        return;
      }

      try {
        const data = await getAgentSetupStatus(session.accessToken, params.id, { companyId });
        setStatus(data);
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudo cargar setup status";
        if (isAuthSessionError(message)) {
          clearSession();
          window.location.assign("/");
          return;
        }
        setError(message);
      }
    };

    void load();
  }, [params.id, companyId]);

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main">
          <section className="agent-module-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="setup" />

            <section className="agent-section-intro" aria-label="Resumen de setup del agente">
              <div>
                <h2>Estado de preparación para producción</h2>
                <p>
                  Este modulo concentra readiness tecnico del agente para evitar deploy con gaps de conocimiento o testeo.
                </p>
              </div>

              <div className="agent-section-chip" aria-label="Pulso de setup">
                <span>Pulso de setup</span>
                <strong>{pulse}</strong>
                <small>/ 100</small>
              </div>
            </section>

            <section className="dashboard-kpi-grid" aria-label="Metricas de setup">
              {highlights.map((item) => (
                <article className="dashboard-kpi-card" key={item.label}>
                  <p>{item.label}</p>
                  <h3>{item.value}</h3>
                  <small>{item.detail}</small>
                </article>
              ))}
            </section>

            {error ? <Message severity="error" text={error} /> : null}

            {status ? (
              <Card className="console-card agent-card" title={status.agent_name} subTitle={`Progreso: ${status.progress_percent}%`}>
                <p>backend: {status.rag_backend}</p>
                <p>
                  documentos: {status.documents_indexed}/{status.documents_total}
                </p>
                <p>pruebas registradas: {status.test_messages}</p>
                <p>listo para publicar: {status.ready_to_publish ? "si" : "no"}</p>
              </Card>
            ) : null}

            <section className="agents-grid">
              {status?.steps.map((step) => (
                <Card
                  key={step.id}
                  className="console-card agent-card"
                  title={step.label}
                  subTitle={step.ready ? "completo" : "pendiente"}
                >
                  <p>{step.description}</p>
                  <p className="agent-meta">ruta sugerida: {step.href}</p>
                </Card>
              ))}
            </section>

            <AgentProfilePanel agentId={params.id} companyId={companyId} orgId={orgId} />
            <BudgetPanel agentId={params.id} companyId={companyId} orgId={orgId} />
          </section>
        </main>
      </div>
    </div>
  );
}
