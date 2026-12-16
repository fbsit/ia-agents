"use client";

/* Fase 25: panel lateral para formularios largos (las tarjetas de Conexiones no se estiran). */

import "./connection-cards.css";
import { type ReactNode, useEffect } from "react";

export function SideDrawer({ open, title, subtitle, onClose, children, testId }: {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  testId?: string;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="cc-drawer-root" role="presentation">
      <button type="button" className="cc-drawer-backdrop" aria-label="Cerrar panel" onClick={onClose} />
      <aside className="cc-drawer" role="dialog" aria-modal="true" aria-label={title} data-testid={testId}>
        <header className="cc-drawer-head">
          <div>
            <h3>{title}</h3>
            {subtitle ? <p>{subtitle}</p> : null}
          </div>
          <button type="button" className="ds-btn ds-btn--outline ds-btn--sm" onClick={onClose} aria-label="Cerrar">
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        </header>
        <div className="cc-drawer-body">{children}</div>
      </aside>
    </div>
  );
}
