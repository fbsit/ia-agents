"""
Definicion del "Flujo de compra" (fase 22). Es la configuracion de runtime del motor del checkout y
vive en la BD como un flujo publicado (nodos commerce.stage). Si no hay flujo, se usan estos defaults.

Cada etapa: enabled, order, required_slots, tool (canonico), guards, message (texto propio con
{respuesta} para incluir la respuesta del motor), channel_behavior (web/whatsapp) y default_value
(valor que se asume cuando la etapa esta apagada, p. ej. boleta).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from .capabilities import ProviderCapabilities

WORKFLOW_MARKER = "[flujo-compra]"
STAGE_NODE_TYPE = "commerce.stage"

# clave -> (etapa del motor, nombre visible, herramienta por defecto, slots, obligatoria)
STAGE_CATALOG: dict[str, dict[str, Any]] = {
    "discovery": {"engine_stage": "product_discovery", "label": "Descubrir productos", "tool": "get_product_availability",
                  "slots": ["product_quantity"], "mandatory": True},
    "cart": {"engine_stage": "cart_management", "label": "Carrito", "tool": "", "slots": ["quantity_or_action"], "mandatory": True},
    "auth": {"engine_stage": "checkout_auth", "label": "Autenticación (OTP)", "tool": "send_verification_code",
             "slots": ["otp_email", "otp_code"], "mandatory": False, "capability": "supports_otp_auth"},
    "shipping": {"engine_stage": "shipping_selection", "label": "Despacho", "tool": "get_shipping_options",
                 "slots": ["shipping_method", "pickup_location", "delivery_address"], "mandatory": False, "capability": "supports_shipping_quote"},
    "payment": {"engine_stage": "payment_selection", "label": "Pago", "tool": "get_payment_options", "slots": ["payment_method"],
                "mandatory": False, "capability": "supports_payment_options"},
    "document": {"engine_stage": "document_selection", "label": "Documento", "tool": "", "slots": ["document_type", "invoice_data",
                 "invoice_address"], "mandatory": False, "capability": "supports_documents"},
    "review": {"engine_stage": "order_review", "label": "Revisión", "tool": "create_order_draft", "slots": [], "mandatory": True},
    "order": {"engine_stage": "payment_execution", "label": "Crear orden / Link de pago", "tool": "create_payment_link", "slots": [],
              "mandatory": True},
    "post_sale": {"engine_stage": "post_sale_support", "label": "Postventa", "tool": "get_order_status", "slots": [], "mandatory": False,
                  "capability": "supports_order_status"},
    "handoff": {"engine_stage": "human_handoff", "label": "Derivar a humano", "tool": "", "slots": [], "mandatory": False},
}
STAGE_ORDER = ["discovery", "cart", "auth", "shipping", "payment", "document", "review", "order", "post_sale", "handoff"]
ENGINE_TO_STAGE = {meta["engine_stage"]: key for key, meta in STAGE_CATALOG.items()}
ENGINE_TO_STAGE.update({"browsing": "discovery", "completed": "post_sale"})
TOOL_TO_STAGE = {
    "get_product_availability": "discovery", "send_verification_code": "auth", "verify_verification_code": "auth",
    "get_shipping_options": "shipping", "get_payment_options": "payment", "create_order_draft": "review",
    "create_order": "order", "create_payment_link": "order", "get_order_status": "post_sale",
}
SLOT_TO_STAGE = {slot: key for key, meta in STAGE_CATALOG.items() for slot in meta["slots"]}
CHANNEL_BEHAVIORS = {"web": ("redirect_checkout_link", "payment_link_in_chat"), "whatsapp": ("payment_link_in_chat",)}
# Reglas configurables (las demas guardias del dominio son fijas: sin productos no hay pedido; sin numero
# de pedido no se consulta su estado).
GUARD_TOGGLES = {
    "require_auth": "Exigir autenticacion antes de crear la orden o el link de pago",
}
FIXED_GUARDS = [
    "No se crea orden ni link de pago sin productos confirmados",
    "No se consulta el estado de un pedido sin su numero",
]
# checkout_stage que devuelve el motor -> etapa del flujo (por prefijo)
PAYLOAD_STAGE_PREFIXES = [
    ("auth_", "auth"), ("otp_", "auth"), ("shipping_", "shipping"), ("pickup_", "shipping"), ("delivery_", "shipping"),
    ("payment_method", "payment"), ("document_", "document"), ("invoice_", "document"), ("order_summary", "review"),
    ("web_checkout", "order"), ("completed", "order"),
]
DEFAULT_VALUES = {"document": "boleta", "auth": ""}


@dataclass
class StageConfig:
    key: str
    enabled: bool = True
    order: int = 0
    required_slots: list[str] = field(default_factory=list)
    tool: str = ""
    guards: dict[str, bool] = field(default_factory=dict)
    message: str = ""
    channel_behavior: dict[str, str] = field(default_factory=dict)
    default_value: str = ""
    node_id: str = ""

    @property
    def label(self) -> str:
        return STAGE_CATALOG[self.key]["label"]

    @property
    def engine_stage(self) -> str:
        return STAGE_CATALOG[self.key]["engine_stage"]

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data["label"] = self.label
        data["engine_stage"] = self.engine_stage
        return data


@dataclass
class WorkflowDefinition:
    stages: dict[str, StageConfig]
    flow_id: str | None = None
    version: int = 0
    source: str = "defaults"  # defaults | db

    def stage(self, key: str) -> StageConfig:
        return self.stages[key]

    def ordered(self) -> list[StageConfig]:
        return sorted(self.stages.values(), key=lambda item: item.order)

    def for_engine_stage(self, engine_stage: str) -> StageConfig | None:
        key = ENGINE_TO_STAGE.get(str(engine_stage or ""))
        return self.stages.get(key) if key else None

    def for_tool(self, tool: str) -> StageConfig | None:
        for stage in self.stages.values():
            if stage.tool and stage.tool == tool:
                return stage
        key = TOOL_TO_STAGE.get(tool)
        return self.stages.get(key) if key else None

    def effective(self, capabilities: ProviderCapabilities) -> "WorkflowDefinition":
        """Aplica capacidades: una etapa que requiere una capacidad que el proveedor no tiene queda apagada."""
        stages = {}
        for key, stage in self.stages.items():
            capability = STAGE_CATALOG[key].get("capability")
            if capability and not getattr(capabilities, capability, False):
                stage = replace(stage, enabled=False, default_value=stage.default_value or DEFAULT_VALUES.get(key, ""))
            if key == "order":
                behavior = dict(stage.channel_behavior)
                if not capabilities.supports_shareable_cart and behavior.get("web") == "redirect_checkout_link":
                    behavior["web"] = "payment_link_in_chat"
                stage = replace(stage, channel_behavior=behavior)
            stages[key] = stage
        return WorkflowDefinition(stages=stages, flow_id=self.flow_id, version=self.version, source=self.source)

    def public(self) -> dict[str, Any]:
        return {"flow_id": self.flow_id, "version": self.version, "source": self.source, "stages": [stage.public() for stage in self.ordered()]}


def default_stage(key: str, order: int) -> StageConfig:
    meta = STAGE_CATALOG[key]
    guards = {"require_auth": True} if key == "order" else {}
    return StageConfig(
        key=key, enabled=True, order=order, required_slots=list(meta["slots"]), tool=meta["tool"], guards=guards,
        channel_behavior={"web": "redirect_checkout_link", "whatsapp": "payment_link_in_chat"} if key == "order" else {},
        default_value=DEFAULT_VALUES.get(key, ""),
    )


def default_workflow() -> WorkflowDefinition:
    return WorkflowDefinition(stages={key: default_stage(key, index) for index, key in enumerate(STAGE_ORDER)})


def clean_stage(key: str, raw: dict[str, Any], order: int, node_id: str = "") -> StageConfig:
    base = default_stage(key, order)
    from .types import STRUCTURED_TOOL_NAMES

    tool = str(raw.get("tool", base.tool) or "")
    behavior = raw.get("channel_behavior") if isinstance(raw.get("channel_behavior"), dict) else base.channel_behavior
    behavior = {channel: value for channel, value in behavior.items() if value in CHANNEL_BEHAVIORS.get(channel, ())}
    guards = raw.get("guards") if isinstance(raw.get("guards"), dict) else base.guards
    return StageConfig(
        key=key,
        enabled=bool(raw.get("enabled", True)),
        order=int(raw.get("order", order) or order),
        required_slots=[str(slot) for slot in raw.get("required_slots", base.required_slots) or [] if str(slot) in SLOT_TO_STAGE],
        tool=tool if tool in STRUCTURED_TOOL_NAMES else base.tool,
        guards={name: bool(value) for name, value in guards.items() if name in GUARD_TOGGLES},
        message=str(raw.get("message") or "")[:1000],
        channel_behavior=behavior or base.channel_behavior,
        default_value=str(raw.get("default_value", base.default_value) or "")[:60],
        node_id=node_id,
    )


def stage_for_payload(payload: dict[str, Any]) -> str | None:
    """Etapa del flujo en la que quedo la respuesta del motor."""
    checkout_stage = str(payload.get("checkout_stage") or "")
    for prefix, key in PAYLOAD_STAGE_PREFIXES:
        if checkout_stage.startswith(prefix):
            return key
    intent = str(payload.get("intent_label") or "")
    if intent in {"product_lookup", "product_discovery"} or payload.get("products"):
        return "discovery"
    if payload.get("cart_action") or payload.get("cart_actions") or intent.startswith("cart"):
        return "cart"
    if "handoff" in intent:
        return "handoff"
    if "order_status" in intent:
        return "post_sale"
    return None


def workflow_from_graph(graph: dict[str, Any], flow_id: str | None = None, version: int = 0) -> WorkflowDefinition:
    """Lee los nodos commerce.stage de un grafo publicado; las etapas que falten toman su default."""
    stages = {key: default_stage(key, index) for index, key in enumerate(STAGE_ORDER)}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or node.get("type") != STAGE_NODE_TYPE:
            continue
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        key = str(config.get("stage") or "")
        if key in STAGE_CATALOG:
            stages[key] = clean_stage(key, config, stages[key].order, str(node.get("id") or ""))
    return WorkflowDefinition(stages=stages, flow_id=flow_id, version=version, source="db")


def graph_provider(graph: dict[str, Any] | None) -> str:
    """Proveedor para el que se armo el flujo (config del disparador); "" = flujo generico."""
    for node in (graph or {}).get("nodes") or []:
        if isinstance(node, dict) and node.get("type") == "trigger.chat":
            return str((node.get("config") or {}).get("commerce_provider") or "")
    return ""


def is_commerce_graph(graph: dict[str, Any] | None) -> bool:
    return bool(graph) and any(isinstance(node, dict) and node.get("type") == STAGE_NODE_TYPE for node in graph.get("nodes") or [])


def validate_workflow(definition: WorkflowDefinition) -> list[str]:
    """Avisos al publicar: etapas obligatorias apagadas, apagados sin valor por defecto, etc."""
    warnings = []
    for stage in definition.ordered():
        meta = STAGE_CATALOG[stage.key]
        if not stage.enabled and meta["mandatory"]:
            warnings.append(f"La etapa '{stage.label}' es obligatoria: se mantiene activa aunque el flujo la apague")
        if not stage.enabled and stage.key == "document" and not stage.default_value:
            warnings.append(f"La etapa '{stage.label}' esta apagada sin valor por defecto: se usara '{DEFAULT_VALUES[stage.key]}'")
    return warnings


def enforce_mandatory(definition: WorkflowDefinition) -> WorkflowDefinition:
    stages = {key: (replace(stage, enabled=True) if STAGE_CATALOG[key]["mandatory"] else stage) for key, stage in definition.stages.items()}
    return WorkflowDefinition(stages=stages, flow_id=definition.flow_id, version=definition.version, source=definition.source)


def provider_marker(provider_key: str | None) -> str:
    return f"[flujo-compra:{provider_key}]" if provider_key else WORKFLOW_MARKER


def default_graph(provider_key: str | None = None, workflow: dict[str, Any] | None = None,
                  capabilities: ProviderCapabilities | None = None) -> dict[str, Any]:
    """
    Grafo visible del flujo de compra: Mensaje entrante -> etapas en orden -> Fin (+ Derivar a humano).
    Con un proveedor (fase 23) las etapas que su tienda no cubre quedan apagadas y rotuladas
    "gestionado por <proveedor>", y se aplican sus nombres y mensajes por etapa.
    """
    workflow = workflow or {}
    names = workflow.get("stage_names") or {}
    messages = workflow.get("messages") or {}
    behaviors = workflow.get("channel_behavior") or {}
    managed_by = workflow.get("managed_by") or ""
    trigger_config: dict[str, Any] = {"channel": "web"}
    if provider_key:
        trigger_config["commerce_provider"] = provider_key
    nodes: list[dict[str, Any]] = [{"id": "n_in", "type": "trigger.chat", "name": "Mensaje entrante", "position": {"x": 320, "y": 20},
                                    "config": trigger_config}]
    edges: list[dict[str, Any]] = []
    previous = "n_in"
    y = 140
    for index, key in enumerate(STAGE_ORDER):
        stage = default_stage(key, index)
        node_id = f"n_{key}"
        x = 620 if key == "handoff" else 320
        node_y = 140 if key == "handoff" else y
        config = {"stage": key, **{k: v for k, v in asdict(stage).items() if k not in {"key", "node_id"}}}
        name = names.get(key) or stage.label
        capability = STAGE_CATALOG[key].get("capability")
        if capabilities is not None and capability and not getattr(capabilities, capability, False):
            config["enabled"] = False
            if managed_by:
                name = f"{stage.label} · gestionado por {managed_by}"
        if messages.get(key):
            config["message"] = messages[key]
        if key == "order" and behaviors:
            config["channel_behavior"] = {**config["channel_behavior"], **behaviors}
        if key == "order" and capabilities is not None and not capabilities.supports_otp_auth:
            # Sin OTP en el proveedor (p. ej. Shopify identifica al cliente en su checkout): no se exige autenticacion en el chat.
            config["guards"] = {**config.get("guards", {}), "require_auth": False}
        nodes.append({"id": node_id, "type": STAGE_NODE_TYPE, "name": name, "position": {"x": x, "y": node_y}, "config": config})
        if key == "handoff":
            edges.append({"id": "e_in_handoff", "source": "n_in", "target": node_id})
            continue
        edges.append({"id": f"e_{previous}_{node_id}", "source": previous, "target": node_id})
        previous = node_id
        y += 120
    return {"nodes": nodes, "edges": edges}
