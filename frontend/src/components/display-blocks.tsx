"use client";

/* Fase 19: tarjetas a partir de los bloques tipados que devuelve el servidor
   (independientes del texto del LLM): correos, eventos, horarios, archivos, filas,
   canales, usuarios y resultado de acciones estandar. */

import "./display-blocks.css";
import "./display-blocks-triage.css";
import { useState } from "react";
import type { DisplayBlockPayload } from "@/lib/platform-api";

type Props = {
  blocks: DisplayBlockPayload[];
  /** Acciones de las tarjetas: enviar un mensaje al agente (sendNow) o prellenar el campo. */
  onFollowUp?: (text: string, sendNow: boolean) => void;
};

function s(value: unknown): string {
  return value === undefined || value === null ? "" : String(value);
}

function items(block: DisplayBlockPayload): Array<Record<string, unknown>> {
  if (Array.isArray(block.items)) {
    return block.items;
  }
  return block.item ? [block.item] : [];
}

type EmailGroup = { key: string; label: string; count: number; collapsed?: boolean; items: Array<Record<string, unknown>> };
type FollowUp = (text: string, sendNow: boolean) => void;

const GROUP_ICONS: Record<string, string> = {
  importante: "pi-star",
  personal: "pi-user",
  notificaciones: "pi-bell",
  foros: "pi-comments",
  social: "pi-users",
  promociones: "pi-tag",
  sin_categoria: "pi-inbox",
};

/* Fase 20: tarjeta de correo con remitente separado (nombre / direccion), categoria de Gmail y acciones reales. */
function EmailCard({ item, actions, onFollowUp }: { item: Record<string, unknown>; actions: DisplayBlockPayload["actions"]; onFollowUp?: FollowUp }) {
  const can = actions ?? { read: true, reply: true };
  const badges = Array.isArray(item.badges) ? item.badges.map(String) : [];
  const name = s(item.from_name) || s(item.from);
  const address = s(item.from_email);
  return (
    <article className={`db-card db-card--email${item.unread ? " is-unread" : ""}`} data-testid="email-card">
      <header className="db-head">
        <i className="pi pi-envelope" aria-hidden="true" />
        <strong title={s(item.from)}>{name}</strong>
        <span className="db-time" title={s(item.date)}>
          {s(item.date_relative)}
        </span>
      </header>
      {address && address !== name ? <span className="dbt-address ds-mono-muted">{address}</span> : null}
      <p className="db-title">
        {item.has_attachments ? <i className="pi pi-paperclip dbt-clip" aria-label="Con adjuntos" /> : null}
        {s(item.subject)}
      </p>
      <p className="db-text">{s(item.snippet) || s(item.body_text).slice(0, 240)}</p>
      {badges.length ? (
        <div className="dbt-badges">
          {badges.map((badge) => (
            <span key={badge} className="dbt-badge">
              {badge}
            </span>
          ))}
        </div>
      ) : null}
      {onFollowUp ? (
        <footer className="db-actions">
          {can.read !== false ? (
            <button type="button" className="db-btn" onClick={() => onFollowUp(`Lee el correo con message_id ${s(item.message_id)}`, true)}>
              <i className="pi pi-eye" aria-hidden="true" /> Leer
            </button>
          ) : null}
          {can.reply !== false ? (
            <button
              type="button"
              className="db-btn"
              onClick={() => onFollowUp(`Responde el correo "${s(item.subject)}" (message_id ${s(item.message_id)}): `, false)}
            >
              <i className="pi pi-reply" aria-hidden="true" /> Responder
            </button>
          ) : null}
          {can.mark_read && item.unread ? (
            <button
              type="button"
              className="db-btn"
              title="Pasa por el flujo enlazado de etiquetar correo y pide confirmación"
              onClick={() => onFollowUp(`Marca como leído el correo con message_id ${s(item.message_id)}`, true)}
            >
              <i className="pi pi-check" aria-hidden="true" /> Marcar leído
            </button>
          ) : null}
        </footer>
      ) : null}
    </article>
  );
}

function MoreButton({ label, text, onFollowUp }: { label: string; text: string; onFollowUp?: FollowUp }) {
  const [used, setUsed] = useState(false);
  if (!onFollowUp) {
    return null;
  }
  return (
    <button
      type="button"
      className="db-btn dbt-more"
      disabled={used}
      onClick={() => {
        setUsed(true);
        onFollowUp(text, true);
      }}
    >
      <i className="pi pi-angle-down" aria-hidden="true" /> {label}
    </button>
  );
}

function EmailTriage({ block, onFollowUp }: { block: DisplayBlockPayload; onFollowUp?: FollowUp }) {
  const groups: EmailGroup[] = Array.isArray(block.groups) && block.groups.length
    ? (block.groups as EmailGroup[])
    : [{ key: "todos", label: "Correos", count: items(block).length, items: items(block) }];
  return (
    <section className="db-group dbt-triage" aria-label="Correos" data-testid="email-triage">
      <header className="dbt-header">
        <i className="pi pi-inbox" aria-hidden="true" />
        <strong>{block.summary_label ?? `${items(block).length} correos`}</strong>
        {block.total_exact === false && block.total != null ? <span className="dbt-approx">total aproximado de Gmail</span> : null}
      </header>
      {groups.map((group) => (
        <details key={group.key} className={`dbt-cat dbt-cat--${group.key}`} open={!group.collapsed}>
          <summary className="dbt-cat-head">
            <i className={`pi ${GROUP_ICONS[group.key] ?? "pi-inbox"}`} aria-hidden="true" />
            <span>{group.label}</span>
            <span className="dbt-count">{group.count}</span>
          </summary>
          <div className="db-grid">
            {group.items.map((item, i) => (
              <EmailCard key={`${s(item.message_id)}-${i}`} item={item} actions={block.actions} onFollowUp={onFollowUp} />
            ))}
          </div>
        </details>
      ))}
      {block.has_more && block.actions?.more !== false ? (
        <MoreButton label="Ver más" text="Muéstrame los siguientes correos" onFollowUp={onFollowUp} />
      ) : null}
    </section>
  );
}

function ExternalLink({ href, label }: { href: string; label: string }) {
  return (
    <a className="db-link" href={href} target="_blank" rel="noopener noreferrer">
      <i className="pi pi-external-link" aria-hidden="true" /> {label}
    </a>
  );
}

export function DisplayBlocks({ blocks, onFollowUp }: Props) {
  return (
    <div className="db-root" data-testid="display-blocks">
      {blocks.map((block, index) => {
        if (block.type === "action_result") {
          return (
            <article key={index} className={`db-card db-card--action ${block.ok ? "is-ok" : "is-fail"}`}>
              <header className="db-head">
                <i className={`pi ${block.ok ? "pi-check-circle" : "pi-times-circle"}`} aria-hidden="true" />
                <strong>{block.ok ? "Acción realizada" : "Acción fallida"}</strong>
                <span className="db-tag ds-mono">{s(block.action)}</span>
              </header>
              <p className="db-text">{s(block.summary)}</p>
              <div className="db-meta">
                {Object.entries(block.ids ?? {}).map(([key, value]) => (
                  <span key={key} className="db-chip ds-mono">
                    {key}: {value}
                  </span>
                ))}
                {Object.entries(block.links ?? {}).map(([key, value]) => (
                  <ExternalLink key={key} href={value} label={`Abrir ${key}`} />
                ))}
              </div>
            </article>
          );
        }
        if (block.type === "artifact") {
          // Fase 24: resultado de una skill (p. ej. diagrama). Se genera en segundo plano: el link muestra el avance.
          const url = s(block.url);
          return (
            <article key={index} className="db-card db-card--artifact" data-testid="artifact-block">
              <header className="db-head">
                <i className="pi pi-sitemap" aria-hidden="true" />
                <strong>{s(block.title) || "Resultado generado"}</strong>
                <span className="db-tag ds-mono">{block.status === "pending" ? "generando" : s(block.status)}</span>
              </header>
              <p className="db-text">{block.status === "pending" ? "Se está generando (≈1 minuto). El link se actualiza solo." : "Listo para abrir."}</p>
              {url.startsWith("http") ? (
                <div className="db-meta">
                  <ExternalLink href={url} label="Abrir" />
                </div>
              ) : null}
            </article>
          );
        }
        if (block.type === "email_list") {
          return <EmailTriage key={index} block={block} onFollowUp={onFollowUp} />;
        }
        if (block.type === "memory_list") {
          // Fase 21: "¿que sabes de mi?" agrupado por tipo y topico.
          const groups = (block.groups ?? []) as unknown as Array<{ type: string; label: string; count: number; topics: Array<{ topic: string; items: Array<Record<string, unknown>> }> }>;
          return (
            <section key={index} className="db-group" aria-label="Lo que recuerdo de ti" data-testid="memory-list">
              <span className="db-group-head ds-mono-muted">Memoria · {block.summary_label ?? `${block.count ?? 0} recuerdos`}</span>
              <div className="db-grid">
                {groups.map((group) => (
                  <article key={group.type} className="db-card">
                    <header className="db-head">
                      <i className="pi pi-bookmark" aria-hidden="true" />
                      <strong>{group.label}</strong>
                      <span className="db-time">{group.count}</span>
                    </header>
                    {group.topics.map((topic) => (
                      <div key={topic.topic}>
                        <p className="db-sub ds-mono">{topic.topic}</p>
                        {topic.items.map((item) => (
                          <p key={s(item.id)} className="db-text">
                            {s(item.content)}
                            {item.due_label ? ` (${s(item.due_label)})` : ""}
                          </p>
                        ))}
                      </div>
                    ))}
                  </article>
                ))}
              </div>
            </section>
          );
        }
        const rows = items(block);
        return (
          <section key={index} className="db-group" aria-label={`Resultados de ${s(block.tool)}`}>
            <span className="db-group-head ds-mono-muted">
              {s(block.tool)} · {block.summary_label ?? `${block.count ?? rows.length} resultado${(block.count ?? rows.length) === 1 ? "" : "s"}`}
            </span>
            {block.type === "rows" && block.header?.length ? (
              <div className="db-table-wrap">
                <table className="db-table">
                  <thead>
                    <tr>
                      {block.header.map((cell, i) => (
                        <th key={i}>{cell}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, i) => (
                      <tr key={i}>
                        {(Array.isArray(row.cells) ? row.cells : []).map((cell, j) => (
                          <td key={j}>{s(cell)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="db-grid">
                {rows.map((item, i) => {
                  if (block.type === "email") {
                    return <EmailCard key={i} item={item} actions={{ read: false, reply: true }} onFollowUp={onFollowUp} />;
                  }
                  if (block.type === "event_list" || block.type === "slot_list") {
                    return (
                      <article key={i} className="db-card db-card--event">
                        <header className="db-head">
                          <i className={`pi ${block.type === "slot_list" ? "pi-clock" : "pi-calendar"}`} aria-hidden="true" />
                          <strong>{s(item.title) || "Horario libre"}</strong>
                        </header>
                        <p className="db-text">
                          {s(item.start_label)} {item.end_label ? `a ${s(item.end_label)}` : ""}
                        </p>
                        {Array.isArray(item.attendees) && item.attendees.length ? <p className="db-sub">{item.attendees.map(String).join(", ")}</p> : null}
                        {item.html_link ? <ExternalLink href={s(item.html_link)} label="Ver en Calendar" /> : null}
                      </article>
                    );
                  }
                  if (block.type === "file_list" || block.type === "file_text") {
                    return (
                      <article key={i} className="db-card db-card--file">
                        <header className="db-head">
                          <i className="pi pi-file" aria-hidden="true" />
                          <strong>{s(item.name)}</strong>
                          <span className="db-time">{s(item.modified_relative)}</span>
                        </header>
                        {item.excerpt ? <p className="db-text">{s(item.excerpt).slice(0, 400)}</p> : <p className="db-sub">{s(item.mime_type)}</p>}
                        {item.link ? <ExternalLink href={s(item.link)} label="Abrir en Drive" /> : null}
                      </article>
                    );
                  }
                  return (
                    <article key={i} className="db-card">
                      <p className="db-text">{s(item.row) || s(item.name ? `#${s(item.name)}` : "") || s(item.real_name) || JSON.stringify(item)}</p>
                    </article>
                  );
                })}
              </div>
            )}
            {block.has_more ? <MoreButton label="Ver más" text="Muéstrame los siguientes resultados" onFollowUp={onFollowUp} /> : null}
          </section>
        );
      })}
    </div>
  );
}
