"use client";

/* Configuracion de memoria agrupada en preguntas simples: como recuerda, que recuerda, de quien y como la usa.
   Lo que no aplica al modo elegido no se muestra; los numeros tecnicos quedan en "Avanzado". */

import type { ReactNode } from "react";
import { type MemoryConfig, type MemoryConfigView, widgetIdentitySnippet } from "@/lib/memory-api";

const MODES: Array<{ key: MemoryConfig["mode"]; label: string; hint: string; icon: string }> = [
  { key: "persistent", label: "Memoria eterna", hint: "Recuerda a cada persona entre conversaciones.", icon: "pi-history" },
  { key: "session", label: "Solo durante la conversación", hint: "Recuerda mientras dura el chat y después lo borra.", icon: "pi-clock" },
  { key: "off", label: "Apagada", hint: "No guarda nada sobre las personas.", icon: "pi-ban" },
];

const TYPE_HINTS: Record<string, string> = {
  perfil: "Nombre, trabajo, ciudad",
  preferencia: "Gustos y cómo prefiere que le hablen",
  relacion: "Familia, colegas, mascotas",
  evento: "Cumpleaños, viajes, citas con fecha",
  pendiente: "Cosas que quedó de hacer",
  decision: "Lo que eligió o acordó",
  hecho: "Otros datos que contó",
};

const PERSISTENT_RETENTION: Array<{ value: number | null; label: string }> = [
  { value: null, label: "Nunca (para siempre)" },
  { value: 30, label: "30 días" },
  { value: 90, label: "90 días" },
  { value: 180, label: "6 meses" },
  { value: 365, label: "1 año" },
];

const SESSION_RETENTION: Array<{ value: number | null; label: string }> = [
  { value: 1, label: "1 día" },
  { value: 7, label: "7 días" },
  { value: 30, label: "30 días" },
];

function numberOrNull(value: string): number | null {
  const parsed = Number(value);
  return value.trim() && Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : null;
}

function Step({ number, title, hint, children }: { number: number; title: string; hint: string; children: ReactNode }) {
  return (
    <section className="mm-step">
      <header className="mm-step-head">
        <span className="mm-step-num ds-mono">{number}</span>
        <div>
          <h3>{title}</h3>
          <p>{hint}</p>
        </div>
      </header>
      <div className="mm-step-body">{children}</div>
    </section>
  );
}

function Toggle({ checked, onChange, title, hint, disabled }: { checked: boolean; onChange: (value: boolean) => void; title: string; hint: string; disabled?: boolean }) {
  return (
    <label className={`mm-toggle${disabled ? " is-disabled" : ""}`}>
      <span className="mm-toggle-copy">
        <strong>{title}</strong>
        <span>{hint}</span>
      </span>
      <input type="checkbox" role="switch" className="mm-switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
    </label>
  );
}

function RetentionPicker({
  label,
  value,
  presets,
  onChange,
}: {
  label: string;
  value: number | null;
  presets: Array<{ value: number | null; label: string }>;
  onChange: (value: number | null) => void;
}) {
  const isCustom = !presets.some((preset) => preset.value === value);
  return (
    <div className="mm-retention">
      <label className="mm-field">
        <span>{label}</span>
        <select
          className="ht-input"
          value={isCustom ? "custom" : String(value)}
          onChange={(e) => {
            if (e.target.value === "custom") {
              onChange(60);
            } else {
              onChange(e.target.value === "null" ? null : Number(e.target.value));
            }
          }}
        >
          {presets.map((preset) => (
            <option key={String(preset.value)} value={String(preset.value)}>
              {preset.label}
            </option>
          ))}
          <option value="custom">Otro…</option>
        </select>
      </label>
      {isCustom ? (
        <label className="mm-field">
          <span>Días</span>
          <input className="ht-input" type="number" min={1} value={value ?? ""} onChange={(e) => onChange(numberOrNull(e.target.value))} />
        </label>
      ) : null}
    </div>
  );
}

function AdvancedField({ label, hint, children }: { label: string; hint: string; children: ReactNode }) {
  return (
    <label className="mm-field mm-adv-field">
      <span className="mm-adv-label">{label}</span>
      {children}
      <small>{hint}</small>
    </label>
  );
}

export function MemorySettings({
  agentId,
  view,
  draft,
  patch,
  dirty,
  saving,
  onSave,
  onDiscard,
  onRotate,
  secretOnce,
}: {
  agentId: string;
  view: MemoryConfigView;
  draft: MemoryConfig;
  patch: (changes: Partial<MemoryConfig>) => void;
  dirty: boolean;
  saving: boolean;
  onSave: () => void;
  onDiscard: () => void;
  onRotate: () => void;
  secretOnce: string | null;
}) {
  const toggleIn = (list: string[], key: string, on: boolean) => (on ? Array.from(new Set([...list, key])) : list.filter((item) => item !== key));
  const enabled = draft.mode !== "off";
  const sensitiveCount = draft.sensitive_allowed.filter((key) => key !== "credenciales").length;
  const identityNeedsSetup = draft.require_verified_identity && !view.identity.configured;

  return (
    <section className="ds-panel ht-panel mm-config" aria-label="Configuración de memoria" data-testid="memory-config">
      <div className="ht-panel-head">
        <span className="ds-label">Configuración de memoria</span>
        {dirty ? <span className="mm-badge mm-badge--warn">Cambios sin guardar</span> : null}
      </div>

      <Step number={1} title="¿Cómo recuerda el agente?" hint="Elige si el agente aprende de las personas que le hablan y por cuánto tiempo.">
        <div className="mm-modes" role="radiogroup" aria-label="Modo de memoria">
          {MODES.map((mode) => (
            <button
              key={mode.key}
              type="button"
              role="radio"
              aria-checked={draft.mode === mode.key}
              className={`mm-mode${draft.mode === mode.key ? " is-active" : ""}`}
              onClick={() => patch({ mode: mode.key })}
            >
              <i className={`pi ${mode.icon}`} aria-hidden="true" />
              <strong>{mode.label}</strong>
              <span>{mode.hint}</span>
            </button>
          ))}
        </div>
        {draft.mode === "persistent" ? (
          <RetentionPicker
            label="Olvidar lo aprendido después de"
            value={draft.retention_days_persistent}
            presets={PERSISTENT_RETENTION}
            onChange={(value) => patch({ retention_days_persistent: value })}
          />
        ) : null}
        {draft.mode === "session" ? (
          <RetentionPicker
            label="Borrar la memoria de la conversación después de"
            value={draft.retention_days_session}
            presets={SESSION_RETENTION}
            onChange={(value) => patch({ retention_days_session: value ?? 1 })}
          />
        ) : null}
      </Step>

      <div className={`mm-rest${enabled ? "" : " is-off"}`}>
        {!enabled ? (
          <p className="mm-off-note" role="note">
            <i className="pi pi-info-circle" aria-hidden="true" /> La memoria está apagada. Puedes dejar esto listo: se aplica cuando elijas “Memoria eterna” o “Solo durante la conversación”.
          </p>
        ) : null}
          <Step number={2} title="¿Qué recuerda?" hint="Marca los tipos de información que el agente puede guardar.">
            <div className="mm-types">
              {view.types.map((type) => {
                const on = draft.enabled_types.includes(type.key);
                return (
                  <label key={type.key} className={`mm-type-card${on ? " is-on" : ""}`}>
                    <input type="checkbox" checked={on} onChange={(e) => patch({ enabled_types: toggleIn(draft.enabled_types, type.key, e.target.checked) })} />
                    <span>
                      <strong>{type.label}</strong>
                      {TYPE_HINTS[type.key] ? <small>{TYPE_HINTS[type.key]}</small> : null}
                    </span>
                  </label>
                );
              })}
            </div>
            <details className="mm-disclosure mm-disclosure--warn">
              <summary>
                <i className="pi pi-shield" aria-hidden="true" />
                <span>Datos sensibles</span>
                <span className="mm-badge">{sensitiveCount === 0 ? "Ninguno permitido" : `${sensitiveCount} permitido${sensitiveCount === 1 ? "" : "s"}`}</span>
              </summary>
              <p className="mm-disclosure-hint">
                Por defecto el agente no guarda nada de esto. Habilita una categoría solo si tu caso lo necesita y tienes permiso de las personas. Las contraseñas y tokens no se guardan nunca.
              </p>
              <div className="mm-chips">
                {view.sensitive_categories.map((category) => {
                  const locked = category.key === "credenciales";
                  return (
                    <label key={category.key} className={`mm-chip-check${locked ? " is-locked" : ""}`} title={locked ? "Nunca se guardan" : undefined}>
                      <input
                        type="checkbox"
                        disabled={locked}
                        checked={!locked && draft.sensitive_allowed.includes(category.key)}
                        onChange={(e) => patch({ sensitive_allowed: toggleIn(draft.sensitive_allowed, category.key, e.target.checked) })}
                      />
                      <span>{category.label}</span>
                      {locked ? <i className="pi pi-lock" aria-hidden="true" /> : null}
                    </label>
                  );
                })}
              </div>
            </details>
          </Step>

          <Step number={3} title="¿De quién recuerda?" hint="Define a qué personas reconoce el agente y si lo aprendido se comparte.">
            <div className="mm-toggles">
              <Toggle
                checked={draft.allow_anonymous_persistent}
                onChange={(value) => patch({ allow_anonymous_persistent: value })}
                title="Recordar también a visitantes anónimos"
                hint={
                  draft.mode === "session"
                    ? "Solo aplica a la memoria eterna: con memoria de conversación todos se olvidan al terminar el chat."
                    : "Solo con memoria eterna. Se reconocen por una cookie del navegador; si la borran o cambian de equipo, el agente no los recuerda."
                }
                disabled={draft.mode === "session"}
              />
              <Toggle
                checked={draft.require_verified_identity}
                onChange={(value) => patch({ require_verified_identity: value })}
                title="Solo recordar a usuarios verificados por tu sitio"
                hint="Tu sitio web confirma quién es cada persona. Necesita la configuración técnica de más abajo."
              />
              <Toggle
                checked={draft.share_across_agents}
                onChange={(value) => patch({ share_across_agents: value })}
                title="Compartir lo aprendido con los otros agentes"
                hint="Los demás agentes de este tenant también ven lo que este agente sabe de cada persona."
              />
            </div>
            <details className="mm-disclosure" open={identityNeedsSetup || Boolean(secretOnce)} data-testid="memory-identity">
              <summary>
                <i className="pi pi-code" aria-hidden="true" />
                <span>Identidad verificada del widget (para desarrolladores)</span>
                <span className={`mm-badge${view.identity.configured ? " is-ok" : ""}`}>{view.identity.configured ? `Secreto ${view.identity.hint}` : "Sin configurar"}</span>
              </summary>
              {identityNeedsSetup ? (
                <p className="mm-disclosure-hint mm-hint-warn">
                  <i className="pi pi-exclamation-triangle" aria-hidden="true" /> Activaste “solo usuarios verificados” pero aún no hay secreto: genera uno y pásaselo a quien mantiene tu sitio.
                </p>
              ) : null}
              <p className="mm-disclosure-hint">
                Tu servidor calcula <code>user_hash</code> = HMAC-SHA256(secreto, <code>user_id</code>) y lo envía junto al widget. Sin un hash válido, la persona se trata como visitante anónimo.
              </p>
              <div className="mm-identity-actions">
                <button type="button" className="ds-btn ds-btn--secondary ds-btn--sm" onClick={onRotate}>
                  <i className="pi pi-refresh" aria-hidden="true" /> {view.identity.configured ? "Rotar secreto" : "Generar secreto"}
                </button>
              </div>
              {secretOnce ? (
                <div className="mm-secret" role="status">
                  <span>Copia el secreto ahora: no se volverá a mostrar.</span>
                  <code className="ds-mono">{secretOnce}</code>
                  <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" onClick={() => void navigator.clipboard?.writeText(secretOnce)}>
                    <i className="pi pi-copy" aria-hidden="true" /> Copiar
                  </button>
                </div>
              ) : null}
              <pre className="mm-snippet ds-mono">{widgetIdentitySnippet(agentId, view.identity.hint)}</pre>
            </details>
          </Step>

          <Step number={4} title="¿Cómo usa la memoria?" hint="Qué hace el agente con lo que sabe.">
            <div className="mm-toggles">
              <Toggle
                checked={draft.extraction}
                onChange={(value) => patch({ extraction: value })}
                title="Aprender automáticamente de cada conversación"
                hint="Después de cada mensaje el agente anota lo nuevo que supo. Si lo apagas, no aprende nada nuevo."
              />
              <Toggle
                checked={draft.memory_tools}
                onChange={(value) => patch({ memory_tools: value })}
                title="Dejar que el agente consulte su memoria"
                hint="Puede buscar recuerdos, revisar próximos eventos y olvidar algo cuando la persona se lo pide."
              />
              <Toggle
                checked={draft.show_widget_hint}
                onChange={(value) => patch({ show_widget_hint: value })}
                title="Avisar en el chat que la memoria está activa"
                hint="Muestra la etiqueta “Memoria activa” en el widget de tu sitio."
              />
            </div>
          </Step>

          <details className="mm-disclosure mm-advanced">
            <summary>
              <i className="pi pi-sliders-h" aria-hidden="true" />
              <span>Avanzado</span>
              <span className="mm-disclosure-sub">Límites y zona horaria. Los valores por defecto sirven para la mayoría de los casos.</span>
            </summary>
            <div className="mm-adv-grid">
              <AdvancedField label="Recuerdos que lee por mensaje" hint="Cuántos recuerdos relevantes ve el agente al responder. Por defecto 8.">
                <input className="ht-input" type="number" min={1} max={30} value={draft.top_k} onChange={(e) => patch({ top_k: numberOrNull(e.target.value) ?? 8 })} />
              </AdvancedField>
              <AdvancedField label="Espacio para recuerdos (tokens)" hint="Tope de texto de memoria por respuesta. Por defecto 600.">
                <input className="ht-input" type="number" min={100} value={draft.memory_token_budget} onChange={(e) => patch({ memory_token_budget: numberOrNull(e.target.value) ?? 600 })} />
              </AdvancedField>
              <AdvancedField label="Conversación reciente que lee (tokens)" hint="Cuánto del chat actual recibe tal cual. Por defecto 3000.">
                <input className="ht-input" type="number" min={500} value={draft.window_tokens} onChange={(e) => patch({ window_tokens: numberOrNull(e.target.value) ?? 3000 })} />
              </AdvancedField>
              <AdvancedField label="Anticipar eventos con (días)" hint="Fechas próximas que el agente tiene presentes. Por defecto 14.">
                <input className="ht-input" type="number" min={1} value={draft.upcoming_window_days} onChange={(e) => patch({ upcoming_window_days: numberOrNull(e.target.value) ?? 14 })} />
              </AdvancedField>
              <AdvancedField label="Máximo de recuerdos por persona" hint="Tope de recuerdos guardados de cada persona. Por defecto 500.">
                <input className="ht-input" type="number" min={10} value={draft.max_memories_per_subject} onChange={(e) => patch({ max_memories_per_subject: numberOrNull(e.target.value) ?? 500 })} />
              </AdvancedField>
              <AdvancedField label="Zona horaria" hint="Para entender fechas como “mañana” o “el viernes”.">
                <input className="ht-input" value={draft.timezone} onChange={(e) => patch({ timezone: e.target.value })} />
              </AdvancedField>
            </div>
          </details>
      </div>

      <div className={`mm-savebar${dirty ? " is-dirty" : ""}`}>
        <span className="mm-savebar-text">{dirty ? "Tienes cambios sin guardar." : "Todo guardado."}</span>
        {dirty ? (
          <button type="button" className="ds-btn ds-btn--ghost ds-btn--sm" disabled={saving} onClick={onDiscard}>
            Descartar
          </button>
        ) : null}
        <button type="button" className="ds-btn ds-btn--primary" disabled={saving || !dirty} onClick={onSave}>
          <i className={saving ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" /> Guardar configuración
        </button>
      </div>
    </section>
  );
}
