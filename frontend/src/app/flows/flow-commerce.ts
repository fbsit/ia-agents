/* Fase 22: catalogo de etapas del flujo de compra (espejo de commerce/domain/workflow.py para el inspector). */

export const COMMERCE_STAGES: Record<string, { label: string; mandatory: boolean; slots: string[]; capability?: string }> = {
  discovery: { label: "Descubrir productos", mandatory: true, slots: ["product_quantity"] },
  cart: { label: "Carrito", mandatory: true, slots: ["quantity_or_action"] },
  auth: { label: "Autenticación (OTP)", mandatory: false, slots: ["otp_email", "otp_code"], capability: "supports_otp_auth" },
  /* Fase 23: despacho y pago dependen de capacidades (Shopify los resuelve en su checkout). */
  shipping: { label: "Despacho", mandatory: false, slots: ["shipping_method", "pickup_location", "delivery_address"], capability: "supports_shipping_quote" },
  payment: { label: "Pago", mandatory: false, slots: ["payment_method"], capability: "supports_payment_options" },
  document: { label: "Documento", mandatory: false, slots: ["document_type", "invoice_data", "invoice_address"], capability: "supports_documents" },
  review: { label: "Revisión", mandatory: true, slots: [] },
  order: { label: "Crear orden / Link de pago", mandatory: true, slots: [] },
  post_sale: { label: "Postventa", mandatory: false, slots: [], capability: "supports_order_status" },
  handoff: { label: "Derivar a humano", mandatory: false, slots: [] },
};

export const COMMERCE_TOOLS = [
  "",
  "get_product_availability",
  "get_order_status",
  "get_shipping_options",
  "get_payment_options",
  "create_payment_link",
  "create_order",
  "create_order_draft",
  "send_verification_code",
  "verify_verification_code",
];

export const FIXED_GUARDS = ["No se crea orden ni link de pago sin productos confirmados", "No se consulta el estado de un pedido sin su número"];

export function isCommerceGraph(graph: { nodes: Array<{ type: string }> }): boolean {
  return graph.nodes.some((node) => node.type === "commerce.stage");
}
