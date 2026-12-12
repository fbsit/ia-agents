"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { type AgentPayload, listAgents, listOrganizations, me } from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession } from "@/lib/session";

/* ---------- Piezas visuales (solo presentacion) ---------- */

function ProgressRing({
  value,
  size = 56,
  stroke = 5,
  tone = "cyan",
  label,
}: {
  value: number;
  size?: number;
  stroke?: number;
  tone?: "cyan" | "violet";
  label?: string;
}) {
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference * (1 - safe / 100);
  return (
    <svg
      className={`ds-ring ds-ring--${tone}`}
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      role="img"
      aria-label={label ?? `${safe} de 100`}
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
        strokeDashoffset={offset}
        transform={`rotate(-90 ${size / 2} ${size / 2})`}
      />
    </svg>
  );
}

function Sparkline({ values, tone = "cyan" }: { values: number[]; tone?: "cyan" | "violet" }) {
  const width = 96;
  const height = 32;
  // Arranca en 0 para que la serie muestre la acumulacion desde el origen.
  const series = [0, ...(values.length ? values : [0])];
  const max = Math.max(...series, 1);
  const step = width / (series.length - 1);
  const points = series.map((v, i) => [i * step, height - 3 - (v / max) * (height - 6)] as const);
  const line = points.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const area = `${line} L${width} ${height} L0 ${height} Z`;
  return (
    <svg className={`ds-spark ds-spark--${tone}`} width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <path className="ds-spark-area" d={area} />
      <path className="ds-spark-line" d={line} fill="none" />
    </svg>
  );
}

type AgentStatus = { tone: "ok" | "warn" | "muted"; label: string };

function agentStatus(agent: AgentPayload): AgentStatus {
  if (agent.indexed_at) {
    return { tone: "ok", label: "Indexado" };
  }
  if (agent.documents_count > 0) {
    return { tone: "warn", label: "Pendiente" };
  }
  return { tone: "muted", label: "Sin documentos" };
}

function agentInitials(name: string): string {
  const words = name.split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    return "AG";
  }
  if (words.length === 1) {
    return words[0].slice(0, 2).toUpperCase();
  }
  return `${words[0][0] ?? ""}${words[words.length - 1][0] ?? ""}`.toUpperCase();
}

export default function AgentsPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [agents, setAgents] = useState<AgentPayload[]>([]);

  useEffect(() => {
    const bootstrap = async () => {
      const session = readSession();
      if (!session) {
        router.replace("/");
        return;
      }

      setLoading(true);
      setError("");
      try {
        await me(session.accessToken);
        // Con varias organizaciones la API exige org_id/company_id: se consulta cada una y se unen.
        const organizations = await listOrganizations(session.accessToken);
        const perOrg = await Promise.all(
          organizations.map((org) =>
            listAgents(session.accessToken, { orgId: org.org_id, companyId: org.company_id }).catch(() => [] as AgentPayload[])
          )
        );
        const seen = new Set<string>();
        const loadedAgents = perOrg.flat().filter((agent) => {
          if (seen.has(agent.agent_id)) {
            return false;
          }
          seen.add(agent.agent_id);
          return true;
        });
        setAgents(loadedAgents);
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudieron cargar los agentes";
        if (isAuthSessionError(message)) {
          clearSession();
          router.replace("/");
          return;
        }
        setError(message);
      } finally {
        setLoading(false);
      }
    };

    void bootstrap();
  }, [router]);

  const totalDocs = agents.reduce((acc, item) => acc + item.documents_count, 0);
  const companiesTotal = new Set(agents.map((item) => item.company_id)).size;
  const avgDocumentsPerAgent = agents.length > 0 ? totalDocs / agents.length : 0;
  const coverageScore = Math.min(100, Math.round(avgDocumentsPerAgent * 14));
  const distributionScore = agents.length > 0 ? Math.min(100, Math.round((companiesTotal / agents.length) * 100)) : 0;
  const operationalPulse = Math.round(coverageScore * 0.55 + distributionScore * 0.45);

  // Series derivadas de los mismos datos para las visualizaciones (sin llamadas adicionales).
  const docsPerAgent = agents.map((item) => item.documents_count);
  const cumulativeDocs = docsPerAgent.reduce<number[]>((acc, v) => [...acc, (acc[acc.length - 1] ?? 0) + v], []);

  const highlights: Array<{
    label: string;
    value: string | number;
    detail: string;
    visual: React.ReactNode;
  }> = [
    {
      label: "Agentes activos",
      value: agents.length,
      detail: "Directorio total disponible",
      visual: <Sparkline values={docsPerAgent} />,
    },
    {
      label: "Companies conectadas",
      value: companiesTotal,
      detail: "Tenant contexts operativos",
      visual: <ProgressRing value={distributionScore} size={44} stroke={4} tone="violet" label={`Distribución ${distributionScore} de 100`} />,
    },
    {
      label: "Documentos indexados",
      value: totalDocs,
      detail: "Base de conocimiento acumulada",
      visual: <Sparkline values={cumulativeDocs} tone="violet" />,
    },
    {
      label: "Promedio docs/agente",
      value: avgDocumentsPerAgent.toFixed(1),
      detail: "Nivel de cobertura por asistente",
      visual: <ProgressRing value={coverageScore} size={44} stroke={4} label={`Cobertura ${coverageScore} de 100`} />,
    },
  ];

  const pad = (n: number) => String(n).padStart(2, "0");

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page" aria-busy={loading}>
          <section className="ds-page-header" aria-label="Resumen del módulo de agentes">
            <div className="ds-page-header-copy">
              <p className="ds-kicker">
                <span className="ds-kicker-dot" aria-hidden="true" /> Directorio · Agentes
              </p>
              <h1>Gestión de agentes por tenant</h1>
              <p>
                Concentra tus asistentes operativos: navega por company, revisa la cobertura documental y entra
                rápido al detalle de métricas.
              </p>
              <div className="ds-page-header-actions">
                <Link href="/agents/new" className="ds-btn ds-btn--primary">
                  <i className="pi pi-plus" aria-hidden="true" />
                  Crear agente
                </Link>
              </div>
            </div>

            <div className="ds-pulse-card" aria-label="Pulso operativo actual">
              <div className="ds-pulse-ring">
                <ProgressRing value={loading ? 0 : operationalPulse} size={104} stroke={7} label={`Pulso operativo ${operationalPulse} de 100`} />
                <div className="ds-pulse-ring-value">
                  <strong>{loading ? "--" : operationalPulse}</strong>
                  <small>/ 100</small>
                </div>
              </div>
              <div className="ds-pulse-copy">
                <span className="ds-label">Pulso operativo</span>
                <p>Cobertura documental y distribución por company.</p>
                <dl>
                  <div>
                    <dt>Cobertura</dt>
                    <dd>{loading ? "--" : coverageScore}</dd>
                  </div>
                  <div>
                    <dt>Distribución</dt>
                    <dd>{loading ? "--" : distributionScore}</dd>
                  </div>
                </dl>
              </div>
            </div>
          </section>

          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>No se pudo cargar el directorio</strong>
                <span>{error}</span>
              </div>
            </div>
          ) : null}

          <section className="ds-metric-grid" aria-label="Métricas del directorio de agentes">
            {highlights.map((item) => (
              <article className="ds-metric-card" key={item.label}>
                <div className="ds-metric-top">
                  <p className="ds-label">{item.label}</p>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value">{loading ? "--" : item.value}</h3>
                  <div className="ds-metric-visual">{loading ? null : item.visual}</div>
                </div>
                <small>{item.detail}</small>
              </article>
            ))}
          </section>

          <section className="ds-panel" aria-label="Detalle y acciones de agentes">
            <header className="ds-panel-head">
              <div>
                <h2>Directorio de agentes</h2>
                <p className="ds-mono-muted">
                  {loading ? "Cargando agentes…" : `${pad(agents.length)} agentes encontrados`}
                </p>
              </div>
            </header>

            {loading ? (
              <div className="ds-agent-grid" aria-label="Cargando agentes">
                {[0, 1, 2].map((key) => (
                  <div key={key} className="ds-agent-card ds-agent-card--skeleton" aria-hidden="true">
                    <span className="ds-skel ds-skel--avatar" />
                    <span className="ds-skel ds-skel--title" />
                    <span className="ds-skel ds-skel--line" />
                    <span className="ds-skel ds-skel--line ds-skel--short" />
                  </div>
                ))}
              </div>
            ) : null}

            {!loading && agents.length === 0 && error ? (
              <div className="ds-empty ds-empty--danger">
                <span className="ds-empty-icon" aria-hidden="true">
                  <i className="pi pi-wifi" />
                </span>
                <h4>Directorio no disponible</h4>
                <p>Revisa el mensaje anterior y vuelve a intentarlo. Tus agentes no se han modificado.</p>
              </div>
            ) : null}

            {!loading && agents.length === 0 && !error ? (
              <div className="ds-empty">
                <span className="ds-empty-icon" aria-hidden="true">
                  <i className="pi pi-microchip-ai" />
                </span>
                <h4>Todavía no hay agentes creados</h4>
                <p>Crea tu primer asistente, carga su base de conocimiento y despliégalo en minutos.</p>
                <Link href="/agents/new" className="ds-btn ds-btn--primary">
                  <i className="pi pi-plus" aria-hidden="true" />
                  Crear agente
                </Link>
              </div>
            ) : null}

            {!loading && agents.length > 0 ? (
              <section className="ds-agent-grid" aria-label="Listado de agentes">
                {agents.map((agent) => {
                  const status = agentStatus(agent);
                  return (
                    <article key={agent.agent_id} className="ds-agent-card">
                      <div className="ds-agent-card-head">
                        <span className="ds-agent-avatar" aria-hidden="true">
                          {agentInitials(agent.name)}
                        </span>
                        <span className={`ds-status ds-status--${status.tone}`}>
                          <span className="ds-status-dot" aria-hidden="true" />
                          {status.label}
                        </span>
                      </div>

                      <div className="ds-agent-card-title">
                        <h4>{agent.name}</h4>
                        <span className="ds-mono-muted" title={`Company: ${agent.company_id}`}>
                          {agent.company_id}
                        </span>
                      </div>

                      <dl className="ds-agent-meta">
                        <div>
                          <dt>Docs</dt>
                          <dd className="ds-mono">{pad(agent.documents_count)}</dd>
                        </div>
                        <div>
                          <dt>Backend RAG</dt>
                          <dd>
                            <span className="ds-tag ds-tag--violet">{agent.rag_backend}</span>
                          </dd>
                        </div>
                      </dl>

                      <div className="ds-agent-card-foot">
                        <span className="ds-agent-id" title={agent.agent_id}>
                          agt_{agent.agent_id.slice(0, 6)}
                        </span>
                        <Link
                          href={`/agents/${agent.agent_id}/metrics?company_id=${encodeURIComponent(agent.company_id)}`}
                          className="ds-btn ds-btn--outline ds-btn--sm"
                          aria-label={`Ver ${agent.name}`}
                        >
                          Ver
                          <i className="pi pi-arrow-right" aria-hidden="true" />
                        </Link>
                      </div>
                    </article>
                  );
                })}
              </section>
            ) : null}
          </section>
        </main>
      </div>
    </div>
  );
}
