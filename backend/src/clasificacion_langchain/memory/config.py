"""Configuracion de memoria por agente (fase 21)."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

MEMORY_TYPES = ["perfil", "preferencia", "relacion", "evento", "pendiente", "decision", "hecho"]
TYPE_LABELS = {
    "perfil": "Perfil",
    "preferencia": "Preferencias",
    "relacion": "Relaciones",
    "evento": "Eventos",
    "pendiente": "Pendientes",
    "decision": "Decisiones",
    "hecho": "Hechos",
}
MODES = ("persistent", "session", "off")
SENSITIVE_CATEGORIES = {
    "salud": "Salud",
    "religion": "Religión",
    "politica": "Opinión política",
    "orientacion_sexual": "Orientación sexual",
    "cuentas_financieras": "Números de cuentas o tarjetas",
    "credenciales": "Contraseñas y tokens",
    "documentos_identidad": "Documentos de identidad (RUT, pasaporte)",
}
# Nunca se habilitan, aunque la configuracion lo pida.
NEVER_STORE = {"credenciales"}


def default_timezone() -> str:
    return os.getenv("MEMORY_TIMEZONE") or os.getenv("TOOL_LIMITS_TIMEZONE") or "America/Santiago"


@dataclass
class MemoryConfig:
    mode: str = "off"  # persistent | session | off
    retention_days_persistent: int | None = None  # None = para siempre
    retention_days_session: int | None = 1
    allow_anonymous_persistent: bool = False
    enabled_types: list[str] = field(default_factory=lambda: list(MEMORY_TYPES))
    max_memories_per_subject: int = 500
    sensitive_allowed: list[str] = field(default_factory=list)
    extraction: bool = True
    upcoming_window_days: int = 14
    top_k: int = 8
    memory_token_budget: int = 600
    window_tokens: int = 3000
    share_across_agents: bool = False
    require_verified_identity: bool = False
    memory_tools: bool = True
    show_widget_hint: bool = False
    timezone: str = field(default_factory=default_timezone)

    @property
    def enabled(self) -> bool:
        return self.mode in {"persistent", "session"}

    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone)
        except Exception:  # noqa: BLE001
            return ZoneInfo("America/Santiago")

    def public(self) -> dict[str, Any]:
        return asdict(self)


def _int(value: Any, default: int | None, low: int, high: int, allow_none: bool = False) -> int | None:
    if value in (None, "") and allow_none:
        return None
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def clean_config(raw: Any) -> MemoryConfig:
    base = MemoryConfig()
    if not isinstance(raw, dict):
        return base
    mode = str(raw.get("mode") or base.mode)
    types = [str(item) for item in raw.get("enabled_types") or MEMORY_TYPES if str(item) in MEMORY_TYPES] if "enabled_types" in raw else list(MEMORY_TYPES)
    sensitive = [str(item) for item in raw.get("sensitive_allowed") or [] if str(item) in SENSITIVE_CATEGORIES and str(item) not in NEVER_STORE]
    timezone = str(raw.get("timezone") or base.timezone)
    try:
        ZoneInfo(timezone)
    except Exception:  # noqa: BLE001
        timezone = base.timezone
    return MemoryConfig(
        mode=mode if mode in MODES else "off",
        retention_days_persistent=_int(raw.get("retention_days_persistent"), None, 1, 36500, allow_none=True),
        retention_days_session=_int(raw.get("retention_days_session", 1), 1, 1, 365, allow_none=True),
        allow_anonymous_persistent=bool(raw.get("allow_anonymous_persistent", False)),
        enabled_types=types,
        max_memories_per_subject=_int(raw.get("max_memories_per_subject"), 500, 10, 5000) or 500,
        sensitive_allowed=sensitive,
        extraction=bool(raw.get("extraction", True)),
        upcoming_window_days=_int(raw.get("upcoming_window_days"), 14, 1, 365) or 14,
        top_k=_int(raw.get("top_k"), 8, 1, 30) or 8,
        memory_token_budget=_int(raw.get("memory_token_budget"), 600, 100, 4000) or 600,
        window_tokens=_int(raw.get("window_tokens"), 3000, 500, 32000) or 3000,
        share_across_agents=bool(raw.get("share_across_agents", False)),
        require_verified_identity=bool(raw.get("require_verified_identity", False)),
        memory_tools=bool(raw.get("memory_tools", True)),
        show_widget_hint=bool(raw.get("show_widget_hint", False)),
        timezone=timezone,
    )
