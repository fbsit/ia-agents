/* Fase 25: insignia del proveedor de tienda (color + icono/monograma + nombre), igual en toda la consola. */

import "./provider-badge.css";
import type { CSSProperties } from "react";
import { type ProviderBrand, brandStyle } from "@/lib/commerce-providers";

export function ProviderBadge({ brand, size = "md", warning }: { brand: ProviderBrand; size?: "sm" | "md"; warning?: string }) {
  return (
    <span className={`pv-badge pv-badge--${size}${brand.key ? "" : " pv-badge--none"}`} style={brandStyle(brand) as CSSProperties} data-provider={brand.key || "none"}>
      <span className="pv-mono" aria-hidden="true">{brand.monogram}</span>
      {brand.label}
      {warning ? <span className="pv-warn">· {warning}</span> : null}
    </span>
  );
}
