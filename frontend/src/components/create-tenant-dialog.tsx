"use client";

import "./create-tenant-dialog.css";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { createOrganization } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

export type CreatedTenant = { org_id: string; company_id: string; name: string };

/** Alta de organizacion / workspace (POST /orgs). */
export function CreateTenantDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (org: CreatedTenant) => void;
}) {
  const [name, setName] = useState("");
  const [companyId, setCompanyId] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const session = readSession();
    if (!session || !name.trim()) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      const org = await createOrganization(session.accessToken, {
        organization_name: name.trim(),
        company_id: companyId.trim() || undefined,
      });
      onCreated(org);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear la organización");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="tn-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="tn-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="tn-create-title"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="tn-modal-head">
          <div>
            <p className="ds-kicker">
              <span className="ds-kicker-dot" aria-hidden="true" /> Nuevo tenant
            </p>
            <h2 id="tn-create-title">Crear organización / workspace</h2>
          </div>
          <button type="button" className="ds-btn ds-btn--outline tn-modal-icon-btn" onClick={onClose} aria-label="Cerrar">
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        </header>
        <form className="tn-form" onSubmit={submit}>
          <label className="tn-field">
            <span className="ds-label">Nombre de la organización</span>
            <input ref={inputRef} value={name} onChange={(event) => setName(event.target.value)} required maxLength={120} />
          </label>
          <label className="tn-field">
            <span className="ds-label">company_id (opcional)</span>
            <input
              value={companyId}
              onChange={(event) => setCompanyId(event.target.value)}
              placeholder="se genera desde el nombre si lo dejas vacío"
              maxLength={80}
            />
          </label>
          {error ? (
            <div className="ds-alert ds-alert--danger" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>No se pudo crear</strong>
                <span>{error}</span>
              </div>
            </div>
          ) : null}
          <div className="tn-form-actions">
            <button type="button" className="ds-btn ds-btn--outline tn-modal-btn" onClick={onClose}>
              Cancelar
            </button>
            <button type="submit" className="ds-btn ds-btn--primary tn-modal-btn" disabled={saving || !name.trim()}>
              <i className={`pi ${saving ? "pi-spin pi-spinner" : "pi-check"}`} aria-hidden="true" />
              {saving ? "Creando..." : "Crear organización"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
