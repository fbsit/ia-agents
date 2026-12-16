import Link from "next/link";

export type ModuleKey = "metrics" | "knowledge" | "evaluacion" | "conversaciones" | "playground" | "herramientas" | "voz" | "memoria" | "biblioteca" | "rutinas" | "tareas" | "setup" | "versiones" | "deploy";

type AgentModuleTabsProps = {
  agentId: string;
  companyId?: string;
  orgId?: string;
  active: ModuleKey;
  /** Contadores reales por pestaña. Si no se informa, la pestaña no muestra contador. */
  counters?: Partial<Record<ModuleKey, string | number | null | undefined>>;
};

const MODULES: Array<{ key: ModuleKey; label: string; icon: string; href: string }> = [
  { key: "metrics", label: "Métricas", icon: "pi pi-chart-line", href: "metrics" },
  { key: "knowledge", label: "Conocimiento", icon: "pi pi-book", href: "knowledge" },
  { key: "evaluacion", label: "Evaluación RAG", icon: "pi pi-check-square", href: "evaluacion" },
  { key: "conversaciones", label: "Conversaciones", icon: "pi pi-comments", href: "conversaciones" },
  { key: "playground", label: "Probar (Playground)", icon: "pi pi-desktop", href: "playground" },
  { key: "herramientas", label: "Herramientas", icon: "pi pi-wrench", href: "herramientas" },
  { key: "voz", label: "Voz", icon: "pi pi-microphone", href: "voz" },
  { key: "memoria", label: "Memoria", icon: "pi pi-bookmark", href: "memoria" },
  { key: "biblioteca", label: "Biblioteca", icon: "pi pi-book", href: "biblioteca" },
  { key: "rutinas", label: "Rutinas", icon: "pi pi-clock", href: "rutinas" },
  { key: "tareas", label: "Tareas", icon: "pi pi-briefcase", href: "tareas" },
  { key: "setup", label: "Setup y configuración", icon: "pi pi-sliders-h", href: "setup" },
  { key: "versiones", label: "Versiones", icon: "pi pi-history", href: "versiones" },
  { key: "deploy", label: "Deploy", icon: "pi pi-cloud-upload", href: "deploy" },
];

export function agentModuleHref(
  agentId: string,
  module: ModuleKey,
  query?: { companyId?: string; orgId?: string }
): string {
  const params = new URLSearchParams();
  if (query?.companyId) {
    params.set("company_id", query.companyId);
  }
  if (query?.orgId) {
    params.set("org_id", query.orgId);
  }
  const suffix = params.size > 0 ? `?${params.toString()}` : "";
  return `/agents/${agentId}/${module}${suffix}`;
}

export function AgentModuleTabs({ agentId, companyId, orgId, active, counters }: AgentModuleTabsProps) {
  return (
    <nav className="ds-agent-tabs" aria-label="Módulos del agente">
      {MODULES.map((item) => {
        const isActive = item.key === active;
        const counter = counters?.[item.key];
        const hasCounter = counter !== undefined && counter !== null && counter !== "";
        return (
          <Link
            key={item.key}
            href={agentModuleHref(agentId, item.key, { companyId, orgId })}
            className={`ds-agent-tab${isActive ? " is-active" : ""}`}
            aria-current={isActive ? "page" : undefined}
          >
            <i className={item.icon} aria-hidden="true" />
            <span>{item.label}</span>
            {isActive ? <span className="ds-agent-tab-dot" aria-hidden="true" /> : null}
            {hasCounter ? <span className="ds-agent-tab-count">{counter}</span> : null}
          </Link>
        );
      })}
    </nav>
  );
}
