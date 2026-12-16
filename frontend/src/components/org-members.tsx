"use client";

/* Pestaña "Miembros" del tenant: lista, agregar por email (usuario ya registrado), cambiar rol y quitar.
   Solo un administrador ve los controles; el backend igual valida (403) y nunca deja la org sin admin (409). */

import "./org-members.css";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import {
  type OrgMember,
  type OrgRole,
  ROLE_HINTS,
  ROLE_LABELS,
  addMember,
  listMembers,
  normalizeRole,
  removeMember,
  updateMemberRole,
} from "@/lib/members-api";
import { readSession } from "@/lib/session";

const ROLES: OrgRole[] = ["admin", "operator"];

function message(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback;
}

export function OrgMembers({ orgId, myRole, myEmail }: { orgId: string; myRole: string | null | undefined; myEmail: string }) {
  const isAdmin = normalizeRole(myRole) === "admin";
  const [members, setMembers] = useState<OrgMember[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<OrgRole>("operator");

  const load = useCallback(async () => {
    const token = readSession()?.accessToken;
    if (!token) return;
    try {
      setMembers(await listMembers(token, orgId));
      setError("");
    } catch (exc) {
      setError(message(exc, "No se pudieron cargar los miembros"));
    }
  }, [orgId]);

  useEffect(() => {
    // Carga inicial desde el sistema externo (platform-api).
    void load();
  }, [load]);

  const run = async (key: string, action: (token: string) => Promise<unknown>, ok: string) => {
    const token = readSession()?.accessToken;
    if (!token) return;
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await action(token);
      setNotice(ok);
      await load();
    } catch (exc) {
      setError(message(exc, "No se pudo completar la acción"));
    } finally {
      setBusy(null);
      setConfirmRemove(null);
    }
  };

  const onAdd = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = email.trim().toLowerCase();
    if (!value) return;
    void run("add", (token) => addMember(token, orgId, value, role), `${value} ahora es ${ROLE_LABELS[role].toLowerCase()}.`).then(() =>
      setEmail("")
    );
  };

  const admins = (members ?? []).filter((item) => item.role === "admin").length;

  return (
    <section className="ds-panel tn-panel tn-col-12 om" aria-label="Miembros">
      <div className="ds-panel-head">
        <h2>
          <i className="pi pi-users" aria-hidden="true" /> Miembros
        </h2>
        <span className="ds-mono-muted">{members ? `${members.length} · ${admins} admin` : ""}</span>
      </div>

      <ul className="om-roles">
        {ROLES.map((item) => (
          <li key={item}>
            <span className={`ds-tag om-role om-role--${item}`}>{ROLE_LABELS[item]}</span>
            <span>{ROLE_HINTS[item]}</span>
          </li>
        ))}
      </ul>

      {error ? (
        <div className="ds-alert ds-alert--danger" role="alert">
          <i className="pi pi-exclamation-triangle" aria-hidden="true" />
          <div>
            <span>{error}</span>
          </div>
        </div>
      ) : null}
      {notice ? (
        <p className="om-notice" role="status">
          <i className="pi pi-check" aria-hidden="true" /> {notice}
        </p>
      ) : null}

      {isAdmin ? (
        <form className="om-add" onSubmit={onAdd}>
          <label className="om-field">
            <span>Email de la persona</span>
            <input
              type="email"
              required
              autoComplete="off"
              placeholder="persona@empresa.cl"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <label className="om-field om-field--role">
            <span>Rol</span>
            <select value={role} onChange={(event) => setRole(event.target.value as OrgRole)}>
              {ROLES.map((item) => (
                <option key={item} value={item}>
                  {ROLE_LABELS[item]}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className="ds-btn ds-btn--primary" disabled={busy === "add"}>
            <i className={busy === "add" ? "pi pi-spin pi-spinner" : "pi pi-user-plus"} aria-hidden="true" />
            Agregar
          </button>
          <p className="om-help">La persona tiene que haberse registrado antes en la consola.</p>
        </form>
      ) : (
        <p className="om-help">Solo un administrador puede agregar miembros o cambiar roles.</p>
      )}

      {members === null && !error ? <p className="om-help">Cargando miembros…</p> : null}
      {members && members.length > 0 ? (
        <ul className="om-list">
          {members.map((member) => {
            const self = member.email.toLowerCase() === myEmail.toLowerCase();
            const lastAdmin = member.role === "admin" && admins <= 1;
            return (
              <li key={member.user_id} className="om-row">
                <div className="om-who">
                  <strong>{member.email}</strong>
                  {self ? <span className="ds-mono-muted">tú</span> : null}
                </div>
                {isAdmin ? (
                  <select
                    aria-label={`Rol de ${member.email}`}
                    value={member.role}
                    disabled={busy !== null || lastAdmin}
                    title={lastAdmin ? "La organización necesita al menos un administrador" : undefined}
                    onChange={(event) => {
                      const next = event.target.value as OrgRole;
                      void run(member.user_id, (token) => updateMemberRole(token, orgId, member.user_id, next),
                        `${member.email} ahora es ${ROLE_LABELS[next].toLowerCase()}.`);
                    }}
                  >
                    {ROLES.map((item) => (
                      <option key={item} value={item}>
                        {ROLE_LABELS[item]}
                      </option>
                    ))}
                  </select>
                ) : (
                  <span className={`ds-tag om-role om-role--${member.role}`}>{ROLE_LABELS[member.role] ?? member.role}</span>
                )}
                {isAdmin ? (
                  confirmRemove === member.user_id ? (
                    <span className="om-confirm">
                      <button
                        type="button"
                        className="ds-btn ds-btn--sm om-danger"
                        disabled={busy !== null}
                        onClick={() => void run(member.user_id, (token) => removeMember(token, orgId, member.user_id), `${member.email} ya no es miembro.`)}
                      >
                        Quitar
                      </button>
                      <button type="button" className="ds-btn ds-btn--sm ds-btn--outline" onClick={() => setConfirmRemove(null)}>
                        Cancelar
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="ds-btn ds-btn--sm ds-btn--outline"
                      disabled={busy !== null || lastAdmin}
                      title={lastAdmin ? "La organización necesita al menos un administrador" : undefined}
                      onClick={() => setConfirmRemove(member.user_id)}
                    >
                      <i className="pi pi-user-minus" aria-hidden="true" />
                      Quitar
                    </button>
                  )
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
