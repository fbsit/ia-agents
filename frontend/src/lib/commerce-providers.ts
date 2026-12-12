/* Fase 25: identidad visual de cada proveedor de tienda, definida UNA vez en la consola (el motor expone la misma
   informacion en /commerce/providers y /commerce/providers/brands; si llega, la del motor manda). */

export type ProviderBrand = { key: string; label: string; color: string; icon: string; monogram: string };

export const PROVIDER_BRANDS: Record<string, ProviderBrand> = {
  clubhx: { key: "clubhx", label: "ClubHx", color: "#8B5CF6", icon: "pi-shopping-bag", monogram: "HX" },
  shopify: { key: "shopify", label: "Shopify", color: "#95BF47", icon: "pi-shopping-cart", monogram: "S" },
  generic_http: { key: "generic_http", label: "API genérica", color: "#06B6D4", icon: "pi-server", monogram: "API" },
  "": { key: "", label: "Sin proveedor", color: "#F59E0B", icon: "pi-exclamation-triangle", monogram: "!" },
};

export function providerBrand(key: string | null | undefined, fromEngine?: Partial<ProviderBrand> | null): ProviderBrand {
  const base = PROVIDER_BRANDS[key ?? ""] ?? { key: key ?? "", label: key ?? "Proveedor", color: "#64748B", icon: "pi-shopping-cart", monogram: "?" };
  return { ...base, ...(fromEngine ?? {}), key: key ?? "" } as ProviderBrand;
}

/** Proveedor de un flujo de compra a partir del marcador de su descripcion: [flujo-compra:shopify] -> "shopify"; [flujo-compra] -> "". */
export function providerFromDescription(description: string | null | undefined): string | null {
  const match = /\[flujo-compra(?::([a-z0-9_]+))?\]/.exec(description ?? "");
  if (!match) return null;
  return match[1] ?? "";
}

/** Estilo en linea con el color de marca (variable CSS --pv-color, la usan los estilos pv-*). */
export function brandStyle(brand: ProviderBrand): Record<string, string> {
  return { "--pv-color": brand.color };
}
