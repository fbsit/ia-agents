"use client";

/* Historial de versiones de la configuracion del agente. Cada guardado (agente, memoria, herramientas, voz,
   tope de gasto) deja una version; aqui se ve que cambio, quien y cuando, y se puede restaurar una anterior.
   Los documentos no se versionan (tienen su propio indice). */

import "../herramientas/herramientas.css";
import "./versiones.css";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AgentDetailHeader } from "@/components/agent-detail-header";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { readSession } from "@/lib/session";
import {
  type AgentVersionDetail,
  type AgentVersionList,
  type VersionChange,
  getAgentVersion,
  listAgentVersions,
  restoreAgentVersion,
} from "@/lib/versions-api";

const FIELD_LABELS: Record<string, Record<string, string>> = {
  agent: {
    name: "Nombre",
    objective: "Objetivo",
    tone: "Tono",
    description: "Descripción",
    rag_backend: "Búsqueda en documentos",
    generation_provider: "Proveedor del modelo",
    use_openai_generation: "Responder con IA",
    openai_model: "Modelo",
    clubhx_tenant_id: "Tienda ClubHx (tenant)",
    clubhx_shop_domain: "Dominio de la tienda",
    clubhx_storefront_url: "URL de la tienda",
  },
  budget: {
    enabled: "Tope activo",
    monthly_limit_usd: "Tope mensual (USD)",
    warn_percent: "Aviso al (%)",
    action: "Al llegar al tope",
    block_message: "Mensaje al detener",
  },
  tools: {
    flows: "Flujos",
    connector_tools: "Herramientas de conector",
    skills: "Skills",
    connections: "Cuentas conectadas",
    bindings: "Acciones enlazadas",
    limits: "Límites",
    output: "Formato de salida",
  },
};

const SOURCE_ICONS: Record<string, string> = {
  baseline: "pi-flag",
  agent: "pi-user-edit",
  memory: "pi-bookmark",
  tools: "pi-wrench",
  voice: "pi-microphone",
  budget: "pi-wallet",
  restore: "pi-replay",
};

function fieldLabel(change: VersionChange): string {
  return FIELD_LABELS[change.section]?.[change.field] ?? change.field.replace(/_/g, " ");
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Sí" : "No";
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  if (Array.isArray(value)) return value.length === 0 ? "(ninguno)" : value.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join(", ");
  const entries = Object.entries(value as Record<string, unknown>);
  return entries.length === 0 ? "(vacío)" : JSON.stringify(value);
}

function formatDate(ts: number): string {
  return new Intl.DateTimeFormat("es-CL", { dateStyle: "medium", timeStyle: "short" }).format(new Date(ts * 1000));
}

function author(createdBy: string | null): string {
  if (!createdBy) return "sistema";
  return createdBy.length > 16 ? `usuario ${createdBy.slice(0, 8)}` : createdBy;
}

function ChangeTable({ changes, beforeLabel, afterLabel }: { changes: VersionChange[]; beforeLabel: string; afterLabel: string }) {
  return (
    <div className="vv-table-wrap">
      <table className="vv-table">
        <thead>
          <tr>
            <th>Sección</th>
            <th>Campo</th>
            <th>{beforeLabel}</th>
            <th>{afterLabel}</th>
          </tr>
        </thead>
        <tbody>
          {changes.map((change) => (
            <tr key={`${change.section}.${change.field}`}>
              <td><span className="vv-section">{change.section_label}</span></td>
              <td>{fieldLabel(change)}</td>
              <td className="vv-before">{formatValue(change.before)}</td>
              <td className="vv-after">{formatValue(change.after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function AgentVersionsPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const companyId = searchParams.get("company_id") ?? undefined;
  const orgId = searchParams.get("org_id") ?? undefined;
  const scope = useMemo(() => ({ companyId, orgId }), [companyId, orgId]);

  const [list, setList] = useState<AgentVersionList | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<AgentVersionDetail | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async (keepSelection = false) => {
    const access = readSession()?.accessToken;
    if (!access) {
      router.replace("/");
      return;
    }
    setLoading(true);
    try {
      const payload = await listAgentVersions(access, params.id, scope);
      setList(payload);
      setSelected((current) => (keepSelection && current !== null ? current : payload.versions[0]?.number ?? null));
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo cargar el historial");
    } finally {
      setLoading(false);
    }
  }, [params.id, scope, router]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    if (selected === null) return;
    const access = readSession()?.accessToken;
    if (!access) return;
    let cancelled = false;
    getAgentVersion(access, params.id, scope, selected)
      .then((payload) => {
        if (!cancelled) {
          setDetail(payload);
          setConfirming(false);
        }
      })
      .catch((exc) => {
        if (!cancelled) setError(exc instanceof Error ? exc.message : "No se pudo cargar la versión");
      });
    return () => {
      cancelled = true;
    };
  }, [selected, params.id, scope]);

  const restore = async () => {
    const access = readSession()?.accessToken;
    if (!access || !detail) return;
    setRestoring(true);
    setNotice("");
    try {
      const result = await restoreAgentVersion(access, params.id, scope, detail.number);
      if (result.failed.length > 0) {
        setError(`Se restauró ${result.applied.join(", ") || "nada"}, pero no: ${result.failed.map((item) => `${item.section_label} (${item.error})`).join("; ")}`);
      } else {
        setError("");
      }
      setNotice(result.new_number ? `Configuración restaurada desde v${result.restored_from}: quedó como v${result.new_number}.` : `La configuración ya coincidía con v${result.restored_from}.`);
      setConfirming(false);
      setSelected(result.new_number ?? detail.number);
      await load(true);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo restaurar");
    } finally {
      setRestoring(false);
    }
  };

  const versions = list?.versions ?? [];
  const latest = versions[0]?.number ?? null;
  const isCurrent = detail !== null && detail.number === latest && detail.restore_changes.length === 0;

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main" aria-busy={loading}>
          <section className="agent-module-surface ds-grid-surface ht-surface">
            <AgentDetailHeader agentId={params.id} companyId={companyId} active="versiones" />

            <section className="ds-panel ht-hero" aria-label="Resumen de versiones">
              <div className="ht-hero-copy">
                <p className="ds-kicker">
                  <span className="ds-kicker-dot" aria-hidden="true" /> Agente · Versiones
                </p>
                <h2>Cada cambio queda guardado</h2>
                <p>
                  Cada vez que guardas el agente, su memoria, herramientas, voz o tope de gasto se crea una versión. Puedes ver qué cambió,
                  quién lo cambió y volver a una versión anterior. Los documentos no se versionan: tienen su propio índice.
                </p>
              </div>
              <dl className="ht-stats">
                <div>
                  <dt>Versión actual</dt>
                  <dd className="ds-mono">{latest ? `v${latest}` : "—"}</dd>
                </div>
                <div>
                  <dt>Versiones</dt>
                  <dd className="ds-mono">{versions.length}</dd>
                </div>
                <div>
                  <dt>Último cambio</dt>
                  <dd className="ds-mono">{versions[0] ? formatDate(versions[0].created_at) : "—"}</dd>
                </div>
              </dl>
            </section>

            {error ? (
              <div className="ds-alert ds-alert--danger" role="alert">
                <i className="pi pi-exclamation-triangle" aria-hidden="true" />
                <div>
                  <strong>Error</strong>
                  <p>{error}</p>
                </div>
              </div>
            ) : null}
            {notice ? (
              <div className="ds-alert ht-alert-ok" role="status">
                <i className="pi pi-check-circle" aria-hidden="true" />
                <div>
                  <p>{notice}</p>
                </div>
              </div>
            ) : null}
            {list && !list.current_matches_latest ? (
              <div className="ds-alert" role="status">
                <i className="pi pi-info-circle" aria-hidden="true" />
                <div>
                  <p>La configuración actual tiene cambios que no pasaron por la consola (por ejemplo, por la API o un despliegue). Se guardarán como versión en el próximo cambio.</p>
                </div>
              </div>
            ) : null}

            <div className="vv-layout">
              <section className="ds-panel vv-list" aria-label="Historial">
                <h3 className="vv-title">Historial</h3>
                {versions.length === 0 && !loading ? <p className="vv-empty">Todavía no hay versiones.</p> : null}
                <ol>
                  {versions.map((row) => (
                    <li key={row.number}>
                      <button
                        type="button"
                        className={`vv-row${row.number === selected ? " is-selected" : ""}`}
                        onClick={() => setSelected(row.number)}
                        aria-current={row.number === selected ? "true" : undefined}
                      >
                        <span className="vv-row-icon"><i className={`pi ${SOURCE_ICONS[row.source] ?? "pi-circle"}`} aria-hidden="true" /></span>
                        <span className="vv-row-body">
                          <span className="vv-row-head">
                            <strong className="ds-mono">v{row.number}</strong>
                            <span>{row.source_label}</span>
                            {row.number === latest ? <span className="vv-badge">actual</span> : null}
                          </span>
                          <span className="vv-row-meta">
                            {row.note ? `${row.note} · ` : ""}
                            {row.source === "baseline" ? "Configuración al activar el historial" : row.changed_sections.length > 0 ? `${row.change_count} cambio${row.change_count === 1 ? "" : "s"} en ${row.changed_sections.join(", ")}` : "Sin cambios"}
                          </span>
                          <span className="vv-row-meta ds-mono-muted">{formatDate(row.created_at)} · {author(row.created_by)}</span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ol>
              </section>

              <section className="ds-panel vv-detail" aria-label="Detalle de la versión">
                {!detail ? (
                  <p className="vv-empty">Elige una versión para ver qué cambió.</p>
                ) : (
                  <>
                    <header className="vv-detail-head">
                      <div>
                        <h3>v{detail.number} · {detail.source_label}</h3>
                        <p className="ds-mono-muted">{formatDate(detail.created_at)} · {author(detail.created_by)}{detail.note ? ` · ${detail.note}` : ""}</p>
                      </div>
                      {isCurrent ? (
                        <span className="vv-badge vv-badge--big">Configuración vigente</span>
                      ) : (
                        <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" onClick={() => setConfirming(true)} disabled={restoring || confirming}>
                          <i className="pi pi-replay" aria-hidden="true" /> Restaurar esta versión
                        </button>
                      )}
                    </header>

                    {confirming ? (
                      <div className="vv-confirm" role="alertdialog" aria-label="Confirmar restauración">
                        <p>
                          <strong>¿Restaurar v{detail.number}?</strong> {detail.restore_changes.length === 0
                            ? "La configuración actual ya es igual a esta versión."
                            : `Cambian ${detail.restore_changes.length} campo${detail.restore_changes.length === 1 ? "" : "s"} de la configuración actual. Se aplica de inmediato en todos los canales y queda como una versión nueva (puedes deshacerlo restaurando la actual).`}
                        </p>
                        {detail.restore_changes.length > 0 ? <ChangeTable changes={detail.restore_changes} beforeLabel="Ahora" afterLabel="Quedará" /> : null}
                        <div className="vv-confirm-actions">
                          <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => setConfirming(false)} disabled={restoring}>Cancelar</button>
                          <button type="button" className="ds-btn ds-btn--primary ds-btn--sm" onClick={() => void restore()} disabled={restoring}>
                            {restoring ? "Restaurando…" : "Sí, restaurar"}
                          </button>
                        </div>
                      </div>
                    ) : null}

                    <h4 className="vv-subtitle">Cambios en esta versión</h4>
                    {detail.source === "baseline" ? (
                      <p className="vv-empty">Es la primera foto de la configuración: no hay versión anterior con qué comparar.</p>
                    ) : detail.changes.length === 0 ? (
                      <p className="vv-empty">Sin cambios respecto de la versión anterior.</p>
                    ) : (
                      <ChangeTable changes={detail.changes} beforeLabel="Antes" afterLabel="Después" />
                    )}

                    {!isCurrent && !confirming && detail.restore_changes.length > 0 ? (
                      <>
                        <h4 className="vv-subtitle">Diferencias con la configuración actual</h4>
                        <ChangeTable changes={detail.restore_changes} beforeLabel="Ahora" afterLabel="En esta versión" />
                      </>
                    ) : null}
                  </>
                )}
              </section>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
