"""
Plantillas y mapeo de respuestas del proveedor generico (sin dependencias).

- Plantillas: "{{arguments.query}}", "{{tenant_id}}", "{{config.store_id}}". En la URL los valores se
  codifican; en el body JSON un string que es SOLO "{{x}}" conserva el tipo (numero, lista, objeto).
- Rutas de respuesta: "data.items[0].price", "$" (toda la respuesta). Un valor que empieza con "="
  es literal JSON ("=true", "=\"CLP\""). Un objeto {"from": "items", "map": {...}} mapea cada elemento.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.\[\]$-]+)\s*\}\}")
_SEGMENT = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


class MappingError(ValueError):
    pass


def lookup(data: Any, path: str) -> Any:
    path = (path or "").strip()
    if path in {"", "$"}:
        return data
    current = data
    for name, index in _SEGMENT.findall(path):
        if index:
            if not isinstance(current, list) or int(index) >= len(current):
                return None
            current = current[int(index)]
        else:
            if not isinstance(current, dict):
                return None
            current = current.get(name)
        if current is None:
            return None
    return current


def render_text(template: str, context: dict[str, Any], *, url: bool = False) -> str:
    def repl(match: re.Match[str]) -> str:
        value = lookup(context, match.group(1))
        if value is None:
            return ""
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return quote(text, safe="") if url else text

    return _PLACEHOLDER.sub(repl, template or "")


def render_value(template: Any, context: dict[str, Any]) -> Any:
    if isinstance(template, str):
        whole = _PLACEHOLDER.fullmatch(template.strip())
        if whole:
            return lookup(context, whole.group(1))
        return render_text(template, context)
    if isinstance(template, list):
        return [render_value(item, context) for item in template]
    if isinstance(template, dict):
        return {key: render_value(value, context) for key, value in template.items()}
    return template


def _assign(target: dict[str, Any], dotted: str, value: Any) -> None:
    parts = [part for part in dotted.split(".") if part]
    current = target
    for part in parts[:-1]:
        current = current.setdefault(part, {})
        if not isinstance(current, dict):
            raise MappingError(f"Ruta de salida en conflicto: {dotted}")
    if parts:
        current[parts[-1]] = value


def extract(spec: Any, data: Any) -> Any:
    if isinstance(spec, str):
        if spec.startswith("="):
            try:
                return json.loads(spec[1:])
            except ValueError as exc:
                raise MappingError(f"Literal JSON invalido: {spec}") from exc
        return lookup(data, spec)
    if isinstance(spec, dict) and "from" in spec:
        source = lookup(data, str(spec["from"]))
        items = source if isinstance(source, list) else []
        inner = spec.get("map") if isinstance(spec.get("map"), dict) else None
        return [map_response(inner, item) if inner else item for item in items]
    if isinstance(spec, dict):
        return map_response(spec, data)
    return spec


def map_response(mapping: dict[str, Any] | None, data: Any) -> dict[str, Any]:
    """{"ok": "=true", "data.products": {"from": "items", "map": {"name": "title"}}} -> dict canonico."""
    if not mapping:
        return data if isinstance(data, dict) else {"value": data}
    result: dict[str, Any] = {}
    for dotted, spec in mapping.items():
        _assign(result, dotted, extract(spec, data))
    return result


def validate_tool_mapping(name: str, mapping: Any) -> list[str]:
    errors = []
    if not isinstance(mapping, dict):
        return [f"{name}: debe ser un objeto"]
    if str(mapping.get("method", "GET")).upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        errors.append(f"{name}: metodo no soportado")
    if not str(mapping.get("path") or "").strip():
        errors.append(f"{name}: falta path")
    if mapping.get("response") is not None and not isinstance(mapping.get("response"), dict):
        errors.append(f"{name}: response debe ser un objeto")
    return errors
