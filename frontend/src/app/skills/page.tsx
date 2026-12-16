"use client";

import "./skills.css";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { SkillCreateModal, type SkillCreateResult } from "@/components/skill-create-modal";
import {
  executeSkill,
  listOrganizations,
  listSkills,
  publishSkill,
  type SkillPayload,
  updateSkill,
} from "@/lib/platform-api";
import { readSession } from "@/lib/session";

/* ---------- Utilidades de presentacion (solo leen campos reales del payload) ---------- */

type StatusFilter = "all" | "published" | "draft" | "archived";
type ViewMode = "grid" | "list";

const STATUS_META: Record<SkillPayload["status"], { tone: "ok" | "warn" | "muted"; label: string }> = {
  published: { tone: "ok", label: "Publicada" },
  draft: { tone: "warn", label: "Borrador" },
  archived: { tone: "muted", label: "Archivada" },
};

function parseDefinition(raw: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function prettyJson(raw: string): string {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2);
  } catch {
    return raw;
  }
}

function definitionType(def: Record<string, unknown> | null): string | null {
  return def && typeof def.type === "string" && def.type.trim() ? def.type.trim() : null;
}

function definitionBadges(def: Record<string, unknown> | null): Array<{ icon: string; label: string }> {
  if (!def) {
    return [];
  }
  const badges: Array<{ icon: string; label: string }> = [];
  if (typeof def.method === "string") {
    badges.push({ icon: "pi pi-arrow-right-arrow-left", label: def.method.toUpperCase() });
  }
  const rawUrl = typeof def.url === "string" ? def.url : typeof def.endpoint === "string" ? def.endpoint : null;
  if (rawUrl) {
    try {
      badges.push({ icon: "pi pi-globe", label: new URL(rawUrl).host });
    } catch {
      badges.push({ icon: "pi pi-globe", label: rawUrl });
    }
  }
  if (typeof def.model === "string") {
    badges.push({ icon: "pi pi-microchip-ai", label: def.model });
  }
  if (typeof def.template === "string") {
    badges.push({ icon: "pi pi-align-left", label: "Plantilla" });
  }
  return badges;
}

/** Lista corta para la tarjeta: funciones declaradas, parametros del esquema o claves de la definicion. */
function definitionPreview(def: Record<string, unknown> | null): { title: string; items: string[] } {
  if (!def) {
    return { title: "Definición", items: [] };
  }
  if (Array.isArray(def.functions)) {
    const names = def.functions
      .map((fn) => (typeof fn === "string" ? fn : fn && typeof fn === "object" && "name" in fn ? String((fn as { name: unknown }).name) : ""))
      .filter(Boolean)
      .map((name) => `${name}()`);
    return { title: "Funciones declaradas", items: names };
  }
  for (const key of ["input_schema", "parameters"]) {
    const schema = def[key];
    if (schema && typeof schema === "object" && "properties" in schema) {
      const props = (schema as { properties: unknown }).properties;
      if (props && typeof props === "object") {
        return { title: "Parámetros de entrada", items: Object.keys(props) };
      }
    }
  }
  return { title: "Claves de la definición", items: Object.keys(def) };
}

function shortId(id: string): string {
  return `skl_${id.replace(/-/g, "").slice(0, 8)}`;
}

function ProgressRing({ value, size = 44, stroke = 4, label }: { value: number; size?: number; stroke?: number; label: string }) {
  const safe = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  return (
    <svg className="ds-ring ds-ring--cyan" width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label}>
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
        strokeDashoffset={circumference * (1 - safe / 100)}
        transform={`rotate(-90 ${size / 2} ${size / 2})`}
      />
    </svg>
  );
}

export default function SkillsPage() {
  const router = useRouter();
  const [skills, setSkills] = useState<SkillPayload[]>([]);
  const [organizations, setOrganizations] = useState<Array<{ org_id: string; company_id: string; name: string }>>([]);
  const [selectedOrgId, setSelectedOrgId] = useState("");
  const [selectedCompanyId, setSelectedCompanyId] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newName, setNewName] = useState("skill-base");
  const [newDescription, setNewDescription] = useState("Skill inicial para catalogo");
  const [newDefinition, setNewDefinition] = useState('{"type":"prompt","template":"Responde de forma clara"}');
  const [editingSkillId, setEditingSkillId] = useState<string | null>(null);
  const [isEditMode, setIsEditMode] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [executePayloadBySkill, setExecutePayloadBySkill] = useState<Record<string, string>>({});
  const [executionBySkill, setExecutionBySkill] = useState<Record<string, string>>({});

  // Estado solo de interfaz (filtros, vista, seleccion del inspector).
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [viewMode, setViewMode] = useState<ViewMode>("grid");
  const [selectedSkillId, setSelectedSkillId] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const inspectorRef = useRef<HTMLElement | null>(null);

  const reloadSkills = async (accessToken: string, orgId: string, companyId: string) => {
    const rows = await listSkills(accessToken, { orgId, companyId });
    setSkills(rows);
  };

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
        const orgs = await listOrganizations(session.accessToken);
        if (orgs.length === 0) {
          router.replace("/onboarding");
          return;
        }

        setOrganizations(orgs);
        const first = orgs[0];
        setSelectedOrgId(first.org_id);
        setSelectedCompanyId(first.company_id);
        await reloadSkills(session.accessToken, first.org_id, first.company_id);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudo inicializar Skills");
      } finally {
        setLoading(false);
      }
    };

    void bootstrap();
  }, [router]);

  const publishedTotal = skills.filter((item) => item.status === "published").length;
  const draftTotal = skills.filter((item) => item.status === "draft").length;
  const archivedTotal = skills.filter((item) => item.status === "archived").length;
  const activeOrg = organizations.find(
    (item) => item.org_id === selectedOrgId && item.company_id === selectedCompanyId,
  );

  const handleOrgChange = async (value: string) => {
    const match = organizations.find((item) => `${item.org_id}::${item.company_id}` === value);
    if (!match) {
      return;
    }
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    setSelectedOrgId(match.org_id);
    setSelectedCompanyId(match.company_id);
    setError("");
    setNotice("");
    setLoading(true);
    try {
      await reloadSkills(session.accessToken, match.org_id, match.company_id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar skills de la organizacion seleccionada");
    } finally {
      setLoading(false);
    }
  };

  const resetForm = () => {
    setEditingSkillId(null);
    setNewName("skill-base");
    setNewDescription("Skill inicial para catalogo");
    setNewDefinition('{"type":"prompt","template":"Responde de forma clara"}');
  };

  const startEditSkill = (skill: SkillPayload) => {
    setIsEditMode(true);
    setEditingSkillId(skill.skill_id);
    setNewName(skill.name);
    setNewDescription(skill.description);
    setNewDefinition(skill.definition_json);
  };

  const leaveEditMode = () => {
    setNotice("");
    setError("");
    setIsEditMode(false);
    resetForm();
  };

  const handleSave = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    if (!selectedOrgId || !selectedCompanyId) {
      setError("Selecciona una organizacion valida");
      return;
    }
    if (!editingSkillId) {
      return;
    }

    setSaving(true);
    setError("");
    setNotice("");
    try {
      await updateSkill(session.accessToken, editingSkillId, {
        org_id: selectedOrgId,
        company_id: selectedCompanyId,
        name: newName,
        description: newDescription,
        definition_json: newDefinition,
      });
      await reloadSkills(session.accessToken, selectedOrgId, selectedCompanyId);
      setNotice("Skill actualizada");
      setIsEditMode(false);
      resetForm();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo guardar la skill");
    } finally {
      setSaving(false);
    }
  };

  const handlePublish = async (skill: SkillPayload) => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }

    setActionBusyId(`publish:${skill.skill_id}`);
    setError("");
    setNotice("");
    try {
      const published = await publishSkill(session.accessToken, skill.skill_id, {
        org_id: skill.org_id,
        company_id: skill.company_id,
      });
      await reloadSkills(session.accessToken, skill.org_id, skill.company_id);
      setNotice(`Skill publicada en version ${published.published_version}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo publicar la skill");
    } finally {
      setActionBusyId(null);
    }
  };

  const handleExecute = async (skill: SkillPayload) => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }

    let parsedInput: Record<string, unknown> = {};
    const rawPayload = executePayloadBySkill[skill.skill_id] ?? '{"message":"hola"}';
    try {
      parsedInput = JSON.parse(rawPayload) as Record<string, unknown>;
    } catch {
      setError(`Payload JSON invalido para ${skill.name}`);
      return;
    }

    setActionBusyId(`execute:${skill.skill_id}`);
    setError("");
    setNotice("");
    try {
      const result = await executeSkill(session.accessToken, skill.skill_id, {
        org_id: skill.org_id,
        company_id: skill.company_id,
        input: parsedInput,
      });
      setExecutionBySkill((prev) => ({
        ...prev,
        [skill.skill_id]: JSON.stringify(result.output),
      }));
      setNotice(`Skill ejecutada (status: ${result.status})`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo ejecutar la skill");
    } finally {
      setActionBusyId(null);
    }
  };

  /* ---------- Derivados de interfaz ---------- */

  const definitionById = new Map(skills.map((skill) => [skill.skill_id, parseDefinition(skill.definition_json)]));
  const typeCounts = skills.reduce<Record<string, number>>((acc, skill) => {
    const key = definitionType(definitionById.get(skill.skill_id) ?? null) ?? "sin_tipo";
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
  const typeOptions = Object.keys(typeCounts).sort();
  const distinctTypes = typeOptions.filter((key) => key !== "sin_tipo").length;
  const executedInSession = Object.keys(executionBySkill).filter((id) => skills.some((s) => s.skill_id === id)).length;
  const publishedRatio = skills.length > 0 ? Math.round((publishedTotal / skills.length) * 100) : 0;

  const normalizedQuery = query.trim().toLowerCase();
  const filteredByTypeAndQuery = skills.filter((skill) => {
    const type = definitionType(definitionById.get(skill.skill_id) ?? null) ?? "sin_tipo";
    if (typeFilter !== "all" && type !== typeFilter) {
      return false;
    }
    if (!normalizedQuery) {
      return true;
    }
    return [skill.name, skill.description, skill.skill_id, skill.definition_json].some((field) =>
      (field ?? "").toLowerCase().includes(normalizedQuery),
    );
  });
  const visibleSkills = filteredByTypeAndQuery.filter((skill) => statusFilter === "all" || skill.status === statusFilter);

  const statusChips: Array<{ key: StatusFilter; label: string; count: number; tone: string }> = [
    { key: "all", label: "Todas", count: filteredByTypeAndQuery.length, tone: "cyan" },
    { key: "published", label: "Publicadas", count: filteredByTypeAndQuery.filter((s) => s.status === "published").length, tone: "ok" },
    { key: "draft", label: "Borradores", count: filteredByTypeAndQuery.filter((s) => s.status === "draft").length, tone: "warn" },
  ];
  if (archivedTotal > 0) {
    statusChips.push({
      key: "archived",
      label: "Archivadas",
      count: filteredByTypeAndQuery.filter((s) => s.status === "archived").length,
      tone: "muted",
    });
  }

  const selectedSkill = skills.find((skill) => skill.skill_id === selectedSkillId) ?? null;
  const formDefinitionValid = parseDefinition(newDefinition) !== null;

  const focusInspector = () => {
    if (typeof window !== "undefined" && window.matchMedia("(max-width: 1279px)").matches) {
      window.requestAnimationFrame(() => inspectorRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
    }
  };

  const selectSkill = (skill: SkillPayload) => {
    setSelectedSkillId(skill.skill_id);
    setCopied(false);
    if (isEditMode) {
      setIsEditMode(false);
      resetForm();
    }
    focusInspector();
  };

  const openCreate = () => {
    setCreateOpen(true);
  };

  const handleCreated = async ({ skill, publishedVersion, publishError }: SkillCreateResult) => {
    setCreateOpen(false);
    setIsEditMode(false);
    resetForm();
    setSelectedSkillId(skill.skill_id);
    setCopied(false);
    setError("");
    setNotice("");
    const session = readSession();
    if (session) {
      try {
        await reloadSkills(session.accessToken, skill.org_id, skill.company_id);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : "No se pudo recargar el catálogo");
      }
    }
    if (publishError) {
      setError(`La skill se creó en borrador, pero no se pudo publicar: ${publishError}`);
    } else {
      setNotice(publishedVersion ? `Skill creada y publicada en version ${publishedVersion}` : "Skill creada en estado draft");
    }
    focusInspector();
  };

  const openEdit = (skill: SkillPayload) => {
    setSelectedSkillId(skill.skill_id);
    startEditSkill(skill);
    focusInspector();
  };

  const runSkill = (skill: SkillPayload) => {
    setSelectedSkillId(skill.skill_id);
    if (isEditMode) {
      setIsEditMode(false);
      resetForm();
    }
    void handleExecute(skill);
  };

  const handleCopy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("No se pudo copiar al portapapeles");
    }
  };

  const orgValue = selectedOrgId && selectedCompanyId ? `${selectedOrgId}::${selectedCompanyId}` : "";
  const pad = (n: number) => String(n).padStart(2, "0");

  const registryStatus = loading
    ? { tone: "muted", label: "Sincronizando registro" }
    : error && skills.length === 0
      ? { tone: "danger", label: "Registro no disponible" }
      : { tone: "ok", label: "Registro en línea" };

  const kpis: Array<{ label: string; value: string | number; detail: string; visual?: React.ReactNode }> = [
    {
      label: "Skills registradas",
      value: skills.length,
      detail: distinctTypes > 0 ? `${distinctTypes} ${distinctTypes === 1 ? "tipo" : "tipos"} de definición` : "Sin tipo declarado en definiciones",
    },
    {
      label: "Publicadas",
      value: publishedTotal,
      detail: `${publishedRatio}% del catálogo publicado`,
      visual: <ProgressRing value={publishedRatio} label={`${publishedRatio}% publicadas`} />,
    },
    {
      label: "Borradores",
      value: draftTotal,
      detail: draftTotal > 0 ? "Pendientes de publicar" : "Sin borradores pendientes",
    },
    {
      label: "Ejecutadas en esta sesión",
      value: executedInSession,
      detail: "Con salida obtenida en esta página",
    },
  ];

  /* ---------- Bloques del inspector ---------- */

  const renderForm = () => (
    <form className="sk-form" onSubmit={handleSave}>
      <header className="sk-insp-head">
        <span className="sk-insp-icon" aria-hidden="true">
          <i className="pi pi-pencil" />
        </span>
        <div className="sk-insp-title">
          <h2>Editar skill</h2>
          <p className="ds-mono-muted">{editingSkillId ? shortId(editingSkillId) : ""}</p>
        </div>
      </header>

      <div className="sk-field">
        <label htmlFor="skill-name">Nombre</label>
        <input id="skill-name" className="sk-input" value={newName} onChange={(event) => setNewName(event.target.value)} />
      </div>

      <div className="sk-field">
        <label htmlFor="skill-description">Descripción</label>
        <input
          id="skill-description"
          className="sk-input"
          value={newDescription}
          onChange={(event) => setNewDescription(event.target.value)}
        />
      </div>

      <div className="sk-field">
        <div className="sk-field-row">
          <label htmlFor="skill-definition">Definición JSON</label>
          <span className={`sk-json-flag ${formDefinitionValid ? "is-ok" : "is-bad"}`}>
            <i className={formDefinitionValid ? "pi pi-check-circle" : "pi pi-exclamation-circle"} aria-hidden="true" />
            {formDefinitionValid ? "JSON válido" : "JSON no válido"}
          </span>
        </div>
        <textarea
          id="skill-definition"
          className="sk-input sk-code-input"
          value={newDefinition}
          spellCheck={false}
          onChange={(event) => setNewDefinition(event.target.value)}
        />
      </div>

      <div className="sk-form-actions">
        <button type="button" className="ds-btn ds-btn--outline sk-btn" onClick={leaveEditMode}>
          Cancelar
        </button>
        <button type="submit" className="ds-btn ds-btn--primary sk-btn" disabled={saving}>
          <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-check"} aria-hidden="true" />
          Guardar skill
        </button>
      </div>
    </form>
  );

  const renderDetail = (skill: SkillPayload) => {
    const status = STATUS_META[skill.status];
    const definitionText = prettyJson(skill.definition_json);
    const output = executionBySkill[skill.skill_id];
    const executeBusy = actionBusyId === `execute:${skill.skill_id}`;
    const publishBusy = actionBusyId === `publish:${skill.skill_id}`;
    return (
      <div className="sk-detail">
        <header className="sk-insp-head">
          <span className="sk-insp-icon" aria-hidden="true">
            <i className="pi pi-bolt" />
          </span>
          <div className="sk-insp-title">
            <h2 title={skill.name}>{skill.name}</h2>
            <p className="ds-mono-muted" title={skill.skill_id}>
              {shortId(skill.skill_id)} · {skill.published_version ? `v${skill.published_version}` : "sin versión"}
            </p>
          </div>
          <span className={`ds-status ds-status--${status.tone}`}>
            <span className="ds-status-dot" aria-hidden="true" />
            {status.label}
          </span>
        </header>

        <p className="sk-insp-desc">{skill.description || "Sin descripción"}</p>

        <div className="sk-insp-actions">
          <button type="button" className="ds-btn ds-btn--outline sk-btn" onClick={() => openEdit(skill)}>
            <i className="pi pi-pencil" aria-hidden="true" />
            Editar
          </button>
          <button
            type="button"
            className="ds-btn ds-btn--secondary sk-btn"
            disabled={skill.status === "published" || publishBusy}
            onClick={() => void handlePublish(skill)}
          >
            <i className={publishBusy ? "pi pi-spin pi-spinner" : "pi pi-upload"} aria-hidden="true" />
            {skill.status === "published" ? "Publicada" : "Publicar"}
          </button>
        </div>

        <section className="sk-insp-section" aria-label="Definición de la skill">
          <div className="sk-section-head">
            <span className="ds-label">Definición JSON</span>
            <button type="button" className="sk-link-btn" onClick={() => void handleCopy(definitionText)}>
              <i className={copied ? "pi pi-check" : "pi pi-copy"} aria-hidden="true" />
              {copied ? "Copiado" : "Copiar"}
            </button>
          </div>
          <pre className="sk-code">{definitionText}</pre>
        </section>

        <section className="sk-insp-section" aria-label="Ejecutar skill">
          <div className="sk-section-head">
            <label className="ds-label" htmlFor={`skill-exec-${skill.skill_id}`}>
              Entrada de ejecución (JSON)
            </label>
          </div>
          <textarea
            id={`skill-exec-${skill.skill_id}`}
            className="sk-input sk-code-input sk-code-input--sm"
            spellCheck={false}
            value={executePayloadBySkill[skill.skill_id] ?? '{"message":"hola"}'}
            onChange={(event) =>
              setExecutePayloadBySkill((prev) => ({
                ...prev,
                [skill.skill_id]: event.target.value,
              }))
            }
          />
          {skill.status !== "published" ? (
            <p className="sk-hint">
              <i className="pi pi-info-circle" aria-hidden="true" /> La plataforma solo ejecuta skills publicadas.
            </p>
          ) : null}
          <button
            type="button"
            className="ds-btn ds-btn--primary sk-btn sk-btn--block"
            disabled={executeBusy}
            onClick={() => void handleExecute(skill)}
          >
            <i className={executeBusy ? "pi pi-spin pi-spinner" : "pi pi-play"} aria-hidden="true" />
            Ejecutar
          </button>
          {output ? (
            <>
              <span className="ds-label">Salida</span>
              <pre className="sk-code sk-code--output">{prettyJson(output)}</pre>
            </>
          ) : null}
        </section>

        <section className="sk-insp-section sk-insp-note" aria-label="Vinculación a agentes">
          <span className="ds-label">Vincular a agentes</span>
          <p>La API actual no expone la asignación de skills a agentes, por eso no se muestra aquí.</p>
        </section>
      </div>
    );
  };

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main dashboard-main agents-main ds-page ds-grid-surface sk-page" aria-busy={loading}>
          {/* ---------- Encabezado ---------- */}
          <section className="sk-header" aria-label="Resumen de la biblioteca de skills">
            <div className="sk-header-copy">
              <p className="ds-kicker">
                <span className="ds-kicker-dot" aria-hidden="true" /> Catálogo · Skills
              </p>
              <div className="sk-title-row">
                <h1>Biblioteca de skills</h1>
                <span className={`ds-status ds-status--${registryStatus.tone}`}>
                  <span className="ds-status-dot" aria-hidden="true" />
                  {registryStatus.label}
                </span>
              </div>
              <p>
                Define, versiona y prueba capacidades modulares con su contrato JSON antes de publicarlas para los
                agentes de {activeOrg ? <strong>{activeOrg.name}</strong> : "tu organización"}.
              </p>
            </div>
            <div className="sk-header-actions">
              <button
                type="button"
                className="ds-btn ds-btn--outline sk-btn"
                disabled={loading || !orgValue}
                onClick={() => void handleOrgChange(orgValue)}
              >
                <i className="pi pi-refresh" aria-hidden="true" />
                Recargar catálogo
              </button>
              <button
                type="button"
                className="ds-btn ds-btn--primary sk-btn"
                aria-haspopup="dialog"
                disabled={!orgValue}
                onClick={openCreate}
              >
                <i className="pi pi-plus" aria-hidden="true" />
                Crear nueva skill
              </button>
            </div>
          </section>

          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>Error en skills</strong>
                <span>{error}</span>
              </div>
            </div>
          ) : null}
          {notice ? (
            <div className="ds-alert sk-alert--ok" role="status">
              <i className="pi pi-check-circle" aria-hidden="true" />
              <div>
                <strong>Listo</strong>
                <span>{notice}</span>
              </div>
            </div>
          ) : null}

          {/* ---------- KPIs ---------- */}
          <section className="ds-metric-grid sk-kpis" aria-label="Métricas de la biblioteca de skills">
            {kpis.map((item) => (
              <article className="ds-metric-card" key={item.label}>
                <div className="ds-metric-top">
                  <p className="ds-label">{item.label}</p>
                </div>
                <div className="ds-metric-body">
                  <h3 className="ds-metric-value">{loading ? "--" : item.value}</h3>
                  {item.visual && !loading ? <div className="ds-metric-visual">{item.visual}</div> : null}
                </div>
                <small>{loading ? "Cargando…" : item.detail}</small>
              </article>
            ))}
          </section>

          {/* ---------- Barra de filtros (mismas pistas que la fila inferior) ---------- */}
          <section className="ds-panel ds-toolbar-12 sk-toolbar" aria-label="Filtros de skills">
            <label className="ds-col-5 ds-col-md-full ds-toolbar-start sk-search">
              <i className="pi pi-search" aria-hidden="true" />
              <span className="sk-sr">Buscar skills</span>
              <input
                type="search"
                value={query}
                placeholder="Buscar por nombre, descripción, id o definición"
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>

            <label className="ds-col-3 ds-col-md-3 sk-select">
              <span className="sk-select-label">Org</span>
              <select
                id="skills-org-scope"
                aria-label="Organización activa"
                value={orgValue}
                onChange={(event) => void handleOrgChange(event.target.value)}
              >
                {organizations.map((item) => (
                  <option key={`${item.org_id}::${item.company_id}`} value={`${item.org_id}::${item.company_id}`}>
                    {item.name} ({item.company_id})
                  </option>
                ))}
              </select>
              <i className="pi pi-chevron-down" aria-hidden="true" />
            </label>

            <label className="ds-col-2 sk-col-md-3 sk-select">
              <span className="sk-select-label">Tipo</span>
              <select aria-label="Filtrar por tipo de definición" value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
                <option value="all">Todos</option>
                {typeOptions.map((key) => (
                  <option key={key} value={key}>
                    {key === "sin_tipo" ? "Sin tipo" : key} ({typeCounts[key]})
                  </option>
                ))}
              </select>
              <i className="pi pi-chevron-down" aria-hidden="true" />
            </label>

            <div className="ds-col-2 sk-col-md-2 ds-toolbar-end sk-view">
              <div className="pg-segmented sk-segmented" role="group" aria-label="Modo de vista">
                <button
                  type="button"
                  aria-pressed={viewMode === "grid"}
                  aria-label="Vista en cuadrícula"
                  title="Vista en cuadrícula"
                  className={viewMode === "grid" ? "is-active" : undefined}
                  onClick={() => setViewMode("grid")}
                >
                  <i className="pi pi-th-large" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-pressed={viewMode === "list"}
                  aria-label="Vista en lista"
                  title="Vista en lista"
                  className={viewMode === "list" ? "is-active" : undefined}
                  onClick={() => setViewMode("list")}
                >
                  <i className="pi pi-list" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="ds-col-12 ds-col-md-full ds-toolbar-start ds-toolbar-end sk-chips-row">
              <div className="sk-chips" role="group" aria-label="Filtrar por estado">
                {statusChips.map((chip) => {
                  const active = statusFilter === chip.key;
                  return (
                    <button
                      key={chip.key}
                      type="button"
                      aria-pressed={active}
                      className={`sk-chip sk-chip--${chip.tone}${active ? " is-active" : ""}`}
                      onClick={() => setStatusFilter(chip.key)}
                    >
                      {chip.label}
                      <span className="sk-chip-count">{loading ? "--" : chip.count}</span>
                    </button>
                  );
                })}
              </div>
              <span className="ds-mono-muted sk-result-count">
                {loading ? "Cargando skills…" : `${pad(visibleSkills.length)} de ${pad(skills.length)} skills`}
              </span>
            </div>
          </section>

          {/* ---------- Fila principal: tarjetas (8) + inspector (4) ---------- */}
          <div className="ds-grid-12 sk-layout">
            <section className="ds-col-8 ds-col-md-full sk-catalog" aria-label="Listado de skills">
              {loading ? (
                <div className={`sk-cards sk-cards--${viewMode}`} aria-label="Cargando skills">
                  {[0, 1, 2, 3].map((key) => (
                    <div key={key} className="sk-card sk-card--skeleton" aria-hidden="true">
                      <span className="ds-skel ds-skel--title" />
                      <span className="ds-skel ds-skel--line" />
                      <span className="ds-skel ds-skel--line ds-skel--short" />
                      <span className="ds-skel ds-skel--line" />
                    </div>
                  ))}
                </div>
              ) : null}

              {!loading && skills.length === 0 && error ? (
                <div className="ds-panel ds-empty ds-empty--danger">
                  <span className="ds-empty-icon" aria-hidden="true">
                    <i className="pi pi-wifi" />
                  </span>
                  <h4>Catálogo no disponible</h4>
                  <p>Revisa el mensaje anterior y vuelve a intentarlo. Tus skills no se han modificado.</p>
                </div>
              ) : null}

              {!loading && skills.length === 0 && !error ? (
                <div className="ds-panel ds-empty">
                  <span className="ds-empty-icon" aria-hidden="true">
                    <i className="pi pi-bolt" />
                  </span>
                  <h4>Sin skills en esta organización</h4>
                  <p>Crea la primera skill para publicar versiones y probar su ejecución con payloads reales.</p>
                  <button type="button" className="ds-btn ds-btn--primary sk-btn" aria-haspopup="dialog" disabled={!orgValue} onClick={openCreate}>
                    <i className="pi pi-plus" aria-hidden="true" />
                    Crear primera skill
                  </button>
                </div>
              ) : null}

              {!loading && skills.length > 0 && visibleSkills.length === 0 ? (
                <div className="ds-panel ds-empty">
                  <span className="ds-empty-icon" aria-hidden="true">
                    <i className="pi pi-filter-slash" />
                  </span>
                  <h4>Ninguna skill coincide con los filtros</h4>
                  <p>Ajusta la búsqueda, el tipo o el estado para ver más resultados.</p>
                  <button
                    type="button"
                    className="ds-btn ds-btn--outline sk-btn"
                    onClick={() => {
                      setQuery("");
                      setTypeFilter("all");
                      setStatusFilter("all");
                    }}
                  >
                    Limpiar filtros
                  </button>
                </div>
              ) : null}

              {!loading && visibleSkills.length > 0 ? (
                <div className={`sk-cards sk-cards--${viewMode}`}>
                  {visibleSkills.map((skill) => {
                    const def = definitionById.get(skill.skill_id) ?? null;
                    const type = definitionType(def);
                    const status = STATUS_META[skill.status];
                    const badges = definitionBadges(def);
                    const preview = definitionPreview(def);
                    const shown = preview.items.slice(0, 3);
                    const rest = preview.items.length - shown.length;
                    const selected = selectedSkillId === skill.skill_id;
                    const publishBusy = actionBusyId === `publish:${skill.skill_id}`;
                    const executeBusy = actionBusyId === `execute:${skill.skill_id}`;
                    return (
                      <article key={skill.skill_id} className={`sk-card${selected ? " is-selected" : ""}`}>
                        <div className="sk-card-head">
                          <span className="sk-card-icon" aria-hidden="true">
                            <i className="pi pi-bolt" />
                          </span>
                          <div className="sk-card-title">
                            <h3 title={skill.name}>{skill.name}</h3>
                            <p className="sk-card-meta">
                              <span title={skill.skill_id}>{shortId(skill.skill_id)}</span>
                              <span aria-hidden="true">·</span>
                              <span>{skill.published_version ? `v${skill.published_version}` : "sin versión"}</span>
                            </p>
                          </div>
                          <span className={`ds-status ds-status--${status.tone}`}>
                            <span className="ds-status-dot" aria-hidden="true" />
                            {status.label}
                          </span>
                        </div>

                        <p className="sk-card-desc">{skill.description || "Sin descripción"}</p>

                        <div className="sk-badges">
                          <span className={`ds-tag ${type ? "ds-tag--violet" : "sk-tag--muted"}`}>{type ?? "sin tipo"}</span>
                          {badges.map((badge) => (
                            <span key={badge.label} className="ds-tag sk-tag--muted" title={badge.label}>
                              <i className={badge.icon} aria-hidden="true" />
                              {badge.label}
                            </span>
                          ))}
                          {def === null ? <span className="ds-tag sk-tag--danger">JSON no válido</span> : null}
                        </div>

                        <div className="sk-defbox">
                          <span className="sk-defbox-title">
                            {preview.title} ({preview.items.length})
                          </span>
                          {shown.length > 0 ? (
                            <ul>
                              {shown.map((item) => (
                                <li key={item}>{item}</li>
                              ))}
                              {rest > 0 ? <li className="sk-defbox-more">+{rest} más</li> : null}
                            </ul>
                          ) : (
                            <span className="sk-defbox-empty">Definición vacía</span>
                          )}
                        </div>

                        <div className="sk-card-foot">
                          <button
                            type="button"
                            className="ds-btn ds-btn--outline ds-btn--sm sk-btn-sm"
                            aria-pressed={selected}
                            onClick={() => selectSkill(skill)}
                          >
                            <i className="pi pi-sliders-h" aria-hidden="true" />
                            Configurar
                          </button>
                          <div className="sk-card-foot-end">
                            {skill.status !== "published" ? (
                              <button
                                type="button"
                                className="ds-btn ds-btn--secondary ds-btn--sm sk-btn-sm"
                                disabled={publishBusy}
                                onClick={() => void handlePublish(skill)}
                              >
                                <i className={publishBusy ? "pi pi-spin pi-spinner" : "pi pi-upload"} aria-hidden="true" />
                                Publicar
                              </button>
                            ) : null}
                            <button
                              type="button"
                              className="ds-btn ds-btn--outline ds-btn--sm sk-btn-sm sk-icon-btn"
                              aria-label={`Ejecutar ${skill.name}`}
                              title="Ejecutar con la entrada del inspector"
                              disabled={executeBusy}
                              onClick={() => runSkill(skill)}
                            >
                              <i className={executeBusy ? "pi pi-spin pi-spinner" : "pi pi-play"} aria-hidden="true" />
                            </button>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              ) : null}
            </section>

            <aside
              ref={inspectorRef}
              className="ds-panel ds-col-4 ds-col-md-full sk-inspector"
              aria-label="Inspector de skill"
            >
              <header className="sk-inspector-bar">
                <h2>
                  <span className={`sk-live-dot${selectedSkill || isEditMode ? " is-on" : ""}`} aria-hidden="true" />
                  Inspector de skill
                </h2>
                <span className="ds-mono-muted">{isEditMode ? "Edición" : selectedSkill ? "Detalle" : "Sin selección"}</span>
              </header>

              {isEditMode && editingSkillId ? renderForm() : null}
              {!isEditMode && selectedSkill ? renderDetail(selectedSkill) : null}
              {!isEditMode && !selectedSkill ? (
                <div className="sk-insp-empty">
                  <span className="ds-empty-icon" aria-hidden="true">
                    <i className="pi pi-sliders-h" />
                  </span>
                  <h4>Selecciona una skill</h4>
                  <p>Pulsa “Configurar” en una tarjeta para ver su definición, publicarla o ejecutarla.</p>
                  <button type="button" className="ds-btn ds-btn--outline sk-btn" aria-haspopup="dialog" disabled={!orgValue} onClick={openCreate}>
                    <i className="pi pi-plus" aria-hidden="true" />
                    Crear nueva skill
                  </button>
                </div>
              ) : null}
            </aside>
          </div>
        </main>
      </div>
      {createOpen ? (
        <SkillCreateModal
          orgId={selectedOrgId}
          companyId={selectedCompanyId}
          orgLabel={activeOrg ? `${activeOrg.name} · ${activeOrg.company_id}` : undefined}
          catalogTypes={typeOptions}
          onClose={() => setCreateOpen(false)}
          onCreated={handleCreated}
        />
      ) : null}
    </div>
  );
}
