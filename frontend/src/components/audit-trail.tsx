"use client";

import "./audit-trail.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AUDIT_ACTION_GROUPS,
  auditActionLabel,
  downloadAuditExport,
  formatMs,
  listAuditEvents,
  verifyAuditChain,
  type AuditEventPayload,
  type AuditFilters,
  type AuditVerifyPayload,
} from "@/lib/observability-api";
import { isAuthSessionError, readSession } from "@/lib/session";

/* =====================================================================
   Pista de auditoria real (GET /audit, /audit/verify, /audit/export).
   Cada fila es una accion registrada por el gateway y encadenada con
   SHA-256; el sello "Cadena SHA-256 verificada" sale de recalcular la
   cadena en el servidor, no de un texto fijo.
   ===================================================================== */

type WindowKey = "24h" | "7d" | "30d" | "all";

const WINDOWS: Array<{ key: WindowKey; label: string; ms: number | null }> = [
  { key: "24h", label: "Últimas 24h", ms: 86_400_000 },
  { key: "7d", label: "7 días", ms: 7 * 86_400_000 },
  { key: "30d", label: "30 días", ms: 30 * 86_400_000 },
  { key: "all", label: "Todo el historial", ms: null },
];

const PAGE_SIZE = 40;

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function stamp(ts: number, withDate: boolean): string {
  const d = new Date(ts);
  const time = `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
  return withDate ? `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)} ${time}` : time;
}

function relative(ts: number, now: number): string {
  const diff = Math.max(0, now - ts);
  if (diff < 60_000) {
    return `hace ${Math.max(1, Math.round(diff / 1000))} s`;
  }
  if (diff < 3_600_000) {
    return `hace ${Math.round(diff / 60_000)} min`;
  }
  if (diff < 86_400_000) {
    return `hace ${Math.round(diff / 3_600_000)} h`;
  }
  return `hace ${Math.round(diff / 86_400_000)} d`;
}

function tone(event: AuditEventPayload): string {
  if (event.outcome === "failure") {
    return "rose";
  }
  const group = event.action.split(".")[0];
  if (group === "agent" || group === "document" || group === "index") {
    return "cyan";
  }
  if (group === "flow" || group === "skill") {
    return "violet";
  }
  if (group === "conversation") {
    return "amber";
  }
  if (group === "evaluation") {
    return "emerald";
  }
  return "slate";
}

function tagLabel(action: string): string {
  const group = action.split(".")[0];
  const labels: Record<string, string> = {
    auth: "Sesión",
    agent: "Agente",
    document: "Documento",
    index: "Índice",
    conversation: "Operador",
    skill: "Skill",
    flow: "Flujo",
    evaluation: "Evaluación",
    org: "Organización",
    settings: "Ajustes",
    channel: "Canal",
    audit: "Auditoría",
    media: "Media",
  };
  return labels[group] ?? "Acción";
}

export type AuditTrailProps = {
  /** Alcance: una organizacion concreta o null para todas las del usuario. */
  orgId?: string | null;
  companyId?: string | null;
  /** id -> nombre (agentes, flujos, skills, organizaciones) para mostrar recursos legibles. */
  names?: Record<string, string>;
  defaultWindow?: WindowKey;
  /** Refresco automatico (ms). Muestra el boton Pausar. */
  pollMs?: number;
  title?: string;
  subtitle?: string;
  className?: string;
  maxHeight?: number;
  onAuthError?: (message: string) => void;
};

export function AuditTrail({
  orgId = null,
  companyId = null,
  names = {},
  defaultWindow = "7d",
  pollMs,
  title = "Pista de auditoría",
  subtitle = "Acciones registradas por el gateway: quién, qué, sobre qué recurso, resultado y latencia.",
  className = "",
  maxHeight,
  onAuthError,
}: AuditTrailProps) {
  const [items, setItems] = useState<AuditEventPayload[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [verify, setVerify] = useState<AuditVerifyPayload | null>(null);
  const [verifyState, setVerifyState] = useState<"idle" | "running" | "error">("idle");
  const [exporting, setExporting] = useState<"" | "jsonl" | "csv">("");
  const [notice, setNotice] = useState("");
  const [now, setNow] = useState(0);
  const [paused, setPaused] = useState(false);
  // Filtros (buscar y actor con debounce para no consultar en cada tecla).
  const [qInput, setQInput] = useState("");
  const [actorInput, setActorInput] = useState("");
  const [q, setQ] = useState("");
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState<"" | "success" | "failure">("");
  const [windowKey, setWindowKey] = useState<WindowKey>(defaultWindow);
  const pausedRef = useRef(false);
  const requestRef = useRef(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(qInput.trim());
      setActor(actorInput.trim());
    }, 350);
    return () => window.clearTimeout(timer);
  }, [qInput, actorInput]);

  const [tick, setTick] = useState(0);

  const baseFilters = useMemo<AuditFilters>(
    () => ({
      orgId,
      companyId,
      action: action || null,
      actor: actor || null,
      outcome: outcome || null,
      q: q || null,
    }),
    [orgId, companyId, action, actor, outcome, q]
  );

  /** Filtros con la ventana calculada al momento de consultar. */
  const currentFilters = useCallback((): AuditFilters => {
    const win = WINDOWS.find((item) => item.key === windowKey);
    return { ...baseFilters, from: win?.ms ? Date.now() - win.ms : null };
  }, [baseFilters, windowKey]);

  const handleError = useCallback(
    (exc: unknown, fallback: string) => {
      const message = exc instanceof Error ? exc.message : fallback;
      if (isAuthSessionError(message) && onAuthError) {
        onAuthError(message);
        return;
      }
      setError(message);
    },
    [onAuthError]
  );

  const load = useCallback(
    async (activeFilters: AuditFilters) => {
      const session = readSession();
      if (!session) {
        return;
      }
      const requestId = ++requestRef.current;
      try {
        const page = await listAuditEvents(session.accessToken, activeFilters, { limit: PAGE_SIZE });
        if (requestId !== requestRef.current) {
          return;
        }
        setItems(page.items);
        setCursor(page.next_cursor);
        setError("");
      } catch (exc) {
        if (requestId === requestRef.current) {
          handleError(exc, "No se pudo cargar la auditoría");
        }
      } finally {
        if (requestId === requestRef.current) {
          setLoading(false);
        }
      }
    },
    [handleError]
  );

  const runVerify = useCallback(async () => {
    const session = readSession();
    if (!session) {
      return;
    }
    setVerifyState("running");
    try {
      setVerify(await verifyAuditChain(session.accessToken, { orgId, companyId }));
      setVerifyState("idle");
    } catch (exc) {
      setVerifyState("error");
      handleError(exc, "No se pudo verificar la cadena");
    }
  }, [orgId, companyId, handleError]);

  // Carga al montar, al cambiar filtros y en cada refresco (tick).
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setNow(Date.now());
      void load(currentFilters());
    }, 0);
    return () => window.clearTimeout(timer);
  }, [currentFilters, load, tick]);

  // La verificacion recalcula toda la cadena: solo al montar, al cambiar de alcance y al refrescar.
  useEffect(() => {
    const timer = window.setTimeout(() => void runVerify(), 0);
    return () => window.clearTimeout(timer);
  }, [runVerify, tick]);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useEffect(() => {
    if (!pollMs) {
      return;
    }
    const poll = window.setInterval(() => {
      if (!pausedRef.current && document.visibilityState === "visible") {
        setTick((value) => value + 1);
      }
    }, pollMs);
    return () => window.clearInterval(poll);
  }, [pollMs]);

  const loadMore = async () => {
    const session = readSession();
    if (!session || !cursor) {
      return;
    }
    setLoadingMore(true);
    try {
      const page = await listAuditEvents(session.accessToken, currentFilters(), { limit: PAGE_SIZE, cursor });
      setItems((current) => [...current, ...page.items]);
      setCursor(page.next_cursor);
    } catch (exc) {
      handleError(exc, "No se pudieron cargar más eventos");
    } finally {
      setLoadingMore(false);
    }
  };

  const refresh = () => {
    setTick((value) => value + 1);
  };

  const exportLog = async (format: "jsonl" | "csv") => {
    const session = readSession();
    if (!session) {
      return;
    }
    setExporting(format);
    setNotice("");
    try {
      const rows = await downloadAuditExport(session.accessToken, currentFilters(), format);
      setNotice(`Log firmado descargado: ${rows} ${rows === 1 ? "evento" : "eventos"} con prev_hash y hash por fila.`);
      setTick((value) => value + 1);
    } catch (exc) {
      handleError(exc, "No se pudo descargar el log");
    } finally {
      setExporting("");
    }
  };

  const filtered = Boolean(q || actor || action || outcome);
  const resourceName = (event: AuditEventPayload): string | null => {
    if (!event.resource_id) {
      return null;
    }
    if (event.resource_type === "user") {
      return null;
    }
    return names[event.resource_id] ?? event.resource_id;
  };
  const showDate = windowKey !== "24h";
  const winLabel = WINDOWS.find((item) => item.key === windowKey)?.label.toLowerCase() ?? "";

  let badge: { tone: string; icon: string; text: string; title: string };
  if (verifyState === "running" && !verify) {
    badge = { tone: "muted", icon: "pi-spin pi-spinner", text: "Verificando cadena…", title: "Recalculando la cadena SHA-256 en el servidor" };
  } else if (verifyState === "error" || !verify) {
    badge = { tone: "warn", icon: "pi-exclamation-triangle", text: "Sin verificar", title: "No se pudo verificar la cadena" };
  } else if (verify.ok) {
    badge = {
      tone: "ok",
      icon: "pi-verified",
      text: verify.checked === 0 ? "Cadena vacía" : "Cadena SHA-256 verificada",
      title: `${verify.checked} eventos recalculados (${verify.in_scope} visibles para ti). Cabeza #${verify.head_id ?? "-"} ${verify.head_hash.slice(0, 16)}… · ${new Date(verify.verified_at).toLocaleString("es-CL")}`,
    };
  } else {
    badge = {
      tone: "danger",
      icon: "pi-times-circle",
      text: `Cadena rota en #${verify.first_broken_id}`,
      title: `Motivo: ${verify.reason}. Algún registro fue modificado o eliminado después de sellarse.`,
    };
  }

  return (
    <section className={`ds-panel at-panel ${className}`} aria-label={title}>
      <header className="at-head">
        <div className="at-title">
          <span className="at-icon" aria-hidden="true">
            <i className="pi pi-shield" />
          </span>
          <div>
            <h2>{title}</h2>
            <p className="ds-mono-muted">{subtitle}</p>
          </div>
        </div>
        <div className="at-tools">
          <button
            type="button"
            className={`at-badge at-badge--${badge.tone}`}
            title={`${badge.title}. Pulsa para volver a verificar.`}
            onClick={() => void runVerify()}
            disabled={verifyState === "running"}
          >
            <i className={`pi ${verifyState === "running" && verify ? "pi-spin pi-spinner" : badge.icon}`} aria-hidden="true" />
            {badge.text}
            {verify && verify.ok && verify.checked > 0 ? <small>{verify.checked}</small> : null}
          </button>
          {pollMs ? (
            <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" aria-pressed={paused} onClick={() => setPaused((v) => !v)}>
              <i className={`pi ${paused ? "pi-play" : "pi-pause"}`} aria-hidden="true" />
              {paused ? "Reanudar" : "Pausar"}
            </button>
          ) : null}
          <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={refresh} disabled={loading}>
            <i className="pi pi-refresh" aria-hidden="true" /> Actualizar
          </button>
          <div className="at-export" role="group" aria-label="Descargar log firmado">
            <button
              type="button"
              className="ds-btn ds-btn--outline ds-btn--sm"
              onClick={() => void exportLog("jsonl")}
              disabled={exporting !== ""}
              title="JSON Lines con prev_hash y hash por evento (verificable fuera de la plataforma)"
            >
              <i className={`pi ${exporting === "jsonl" ? "pi-spin pi-spinner" : "pi-download"}`} aria-hidden="true" /> Descargar log firmado
            </button>
            <button
              type="button"
              className="ds-btn ds-btn--outline ds-btn--sm at-export-alt"
              onClick={() => void exportLog("csv")}
              disabled={exporting !== ""}
              title="Mismo log en CSV"
            >
              {exporting === "csv" ? <i className="pi pi-spin pi-spinner" aria-hidden="true" /> : null} CSV
            </button>
          </div>
        </div>
      </header>

      <div className="at-filters">
        <label className="at-field at-field--search">
          <i className="pi pi-search" aria-hidden="true" />
          <span className="at-sr">Buscar en la auditoría</span>
          <input type="search" placeholder="Buscar acción, recurso o detalle..." value={qInput} onChange={(e) => setQInput(e.target.value)} />
        </label>
        <label className="at-field">
          <span className="at-field-label">Acción</span>
          <select value={action} onChange={(e) => setAction(e.target.value)}>
            {AUDIT_ACTION_GROUPS.map((item) => (
              <option key={item.key || "all"} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
          <i className="pi pi-chevron-down at-caret" aria-hidden="true" />
        </label>
        <label className="at-field">
          <span className="at-field-label">Actor</span>
          <input type="text" placeholder="email..." value={actorInput} onChange={(e) => setActorInput(e.target.value)} />
        </label>
        <label className="at-field">
          <span className="at-field-label">Resultado</span>
          <select value={outcome} onChange={(e) => setOutcome(e.target.value as "" | "success" | "failure")}>
            <option value="">Todos</option>
            <option value="success">Éxito</option>
            <option value="failure">Fallo</option>
          </select>
          <i className="pi pi-chevron-down at-caret" aria-hidden="true" />
        </label>
        <label className="at-field">
          <span className="at-field-label">Ventana</span>
          <select value={windowKey} onChange={(e) => setWindowKey(e.target.value as WindowKey)}>
            {WINDOWS.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
          <i className="pi pi-chevron-down at-caret" aria-hidden="true" />
        </label>
      </div>

      {error ? (
        <div className="ds-alert ds-alert--danger at-alert" role="alert">
          <i className="pi pi-exclamation-triangle" aria-hidden="true" />
          <div>
            <strong>No se pudo leer la auditoría</strong>
            <span>{error}</span>
          </div>
        </div>
      ) : null}
      {notice ? <p className="at-notice">{notice}</p> : null}

      {loading && items.length === 0 ? (
        <div className="at-log" aria-hidden="true">
          {[0, 1, 2].map((key) => (
            <div key={key} className="at-row">
              <span className="ds-skel ds-skel--line" />
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="at-empty">
          <i className="pi pi-history" aria-hidden="true" />
          <span>
            {filtered
              ? "Ningún evento coincide con los filtros."
              : `Sin eventos en ${winLabel} todavía. Aparecerán al usar la consola: iniciar sesión, crear agentes, subir documentos, publicar o ejecutar flujos.`}
          </span>
        </div>
      ) : (
        <ol className="at-log" style={maxHeight ? { maxHeight } : undefined} aria-live="polite">
          {items.map((event) => {
            const resource = resourceName(event);
            const orgName = event.org_id ? names[event.org_id] : null;
            return (
              <li key={event.id} className={`at-row${event.outcome === "failure" ? " is-failure" : ""}`}>
                <time className="at-time" dateTime={event.created_at_iso} title={new Date(event.created_at).toLocaleString("es-CL")}>
                  {stamp(event.created_at, showDate)}
                </time>
                <span className={`at-tag at-tag--${tone(event)}`}>{tagLabel(event.action)}</span>
                <p className="at-text" title={`${event.action}${event.detail ? ` · ${event.detail}` : ""}`}>
                  <b className="at-actor">{event.actor_email ?? event.actor_user_id ?? "Sistema"}</b>
                  <span className="at-action">{auditActionLabel(event.action)}</span>
                  {resource ? <span className="at-resource">{resource}</span> : null}
                  {event.detail ? <span className="at-detail">{event.detail}</span> : null}
                  {orgName && !orgId ? <span className="at-org">en {orgName}</span> : null}
                </p>
                <span className="at-meta">
                  <span className={`at-status${event.outcome === "failure" ? " is-failure" : ""}`}>{event.http_status ?? "--"}</span>
                  <span>{formatMs(event.latency_ms)}</span>
                  <span className="at-hash" title={`#${event.id} · hash ${event.hash}\nprev ${event.prev_hash}`}>
                    #{event.id} · {event.hash.slice(0, 8)}
                  </span>
                </span>
                <span className="at-rel">{now ? relative(event.created_at, now) : ""}</span>
              </li>
            );
          })}
        </ol>
      )}

      <footer className="at-foot">
        <span>
          {items.length} {items.length === 1 ? "evento" : "eventos"}
          {cursor ? " (hay más)" : ""} · registro en el gateway (audit_events), encadenado con SHA-256
        </span>
        <span className="at-foot-actions">
          {cursor ? (
            <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={() => void loadMore()} disabled={loadingMore}>
              <i className={`pi ${loadingMore ? "pi-spin pi-spinner" : "pi-angle-down"}`} aria-hidden="true" /> Cargar más
            </button>
          ) : null}
          {verify && verify.head_id ? (
            <span className="ds-mono" title={verify.head_hash}>
              Cabeza #{verify.head_id} · {verify.head_hash.slice(0, 12)}…
            </span>
          ) : null}
          {pollMs ? <span className="ds-mono">{paused ? "feed en pausa" : `refresco cada ${Math.round(pollMs / 1000)} s`}</span> : null}
        </span>
      </footer>
    </section>
  );
}
