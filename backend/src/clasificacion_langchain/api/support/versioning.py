"""Guardados de configuracion con historial de versiones (agents/versions.py), si el motor lo tiene."""

from __future__ import annotations

from typing import Any, Callable


def tracked(runtime: Any, agent: Any, source: str, user_id: str | None, fn: Callable[[], Any]) -> Any:
    service = getattr(runtime, "version_service", None)
    if service is None:
        return fn()
    return service.track(agent, source, user_id, fn)
