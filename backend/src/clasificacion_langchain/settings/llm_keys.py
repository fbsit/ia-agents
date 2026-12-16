"""Politica de claves LLM: cuando se puede usar la clave de la plataforma (variables de entorno).

Cada tenant configura su propia clave en `/settings/llm`. La clave del entorno (`OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`) es de la plataforma: usarla para un tenant sin clave hace que ese tenant gaste de la
cuenta del operador. Por eso solo se usa si `LLM_PLATFORM_KEY_FALLBACK` lo permite:

- `false` (default) / vacio: nunca para tenants. El tenant sin clave cae a TF-IDF y respuestas extractivas.
- `true` / `*`: para todos (solo dev o una instalacion de un solo dueno).
- lista separada por comas de `company_id`: solo para esas empresas (p. ej. las propias del operador).

Fuera de un turno de tenant (CLI, scripts, tareas globales) la clave del entorno se usa como siempre.
Dentro de `tenant_scope(company_id)` las capas bajas (embeddings, generadores) que caen a la clave del
entorno pasan por `env_key()`, que respeta la politica aunque el llamador no haya pasado clave.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_ENV_VARS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
_TRUE = {"1", "true", "yes", "on", "*", "all"}
_FALSE = {"", "0", "false", "no", "off", "none"}

# None = fuera de un turno de tenant. Un str = company_id del turno en curso.
_tenant_company: ContextVar[str | None] = ContextVar("llm_tenant_company", default=None)
# True = el turno en curso no puede usar LLM generativo (tope de gasto alcanzado con accion "degrade").
_llm_paused: ContextVar[bool] = ContextVar("llm_paused", default=False)


def platform_key_allowed(company_id: str | None) -> bool:
    raw = os.getenv("LLM_PLATFORM_KEY_FALLBACK", "false").strip()
    lowered = raw.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    allowed = {item.strip() for item in raw.split(",") if item.strip()}
    return bool(company_id) and company_id in allowed


def platform_key(provider: str) -> str:
    """Clave del entorno sin aplicar politica (solo para decidir si existe, nunca para un tenant)."""
    return os.getenv(_ENV_VARS[provider], "").strip()


def env_key(provider: str) -> str:
    """Clave del entorno para las capas bajas: vacia si hay un turno de tenant que no la tiene permitida."""
    company_id = _tenant_company.get()
    if company_id is not None and not platform_key_allowed(company_id):
        return ""
    return platform_key(provider)


def resolve_api_key(provider: str, tenant_key: str | None, company_id: str | None) -> str | None:
    """Clave efectiva de un tenant: la suya, o la de la plataforma si la politica lo permite."""
    if tenant_key and tenant_key.strip():
        return tenant_key.strip()
    if platform_key_allowed(company_id):
        return platform_key(provider) or None
    return None


def key_source(provider: str, tenant_key: str | None, company_id: str | None) -> str:
    """'tenant' | 'env' | 'none', para mostrar en la consola de donde sale la clave."""
    if tenant_key and tenant_key.strip():
        return "tenant"
    if platform_key_allowed(company_id) and platform_key(provider):
        return "env"
    return "none"


@contextmanager
def tenant_scope(company_id: str | None) -> Iterator[None]:
    token = _tenant_company.set((company_id or "").strip())
    try:
        yield
    finally:
        _tenant_company.reset(token)


@contextmanager
def llm_paused(paused: bool = True) -> Iterator[None]:
    """Turno sin LLM generativo: las capas que lo respetan (commerce, clasificador de intencion) siguen sin el."""
    token = _llm_paused.set(bool(paused))
    try:
        yield
    finally:
        _llm_paused.reset(token)


def is_llm_paused() -> bool:
    return _llm_paused.get()
