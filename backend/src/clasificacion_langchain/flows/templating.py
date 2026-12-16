"""
Plantillas de variables del motor de flujos.

Sintaxis soportada dentro de ``{{ ... }}``:

- ``$node['Nombre'].output.ruta.a[0].campo``  (tambien ``$node["Nombre"]`` o el id del nodo)
- ``$input.ruta``      salida del nodo predecesor que activo al nodo actual
- ``$execution.input.ruta`` / ``$execution.id``

Si el string completo es una sola expresion, se devuelve el valor con su tipo
original (dict, list, numero...). Si la expresion esta embebida en texto, se
interpola como texto (JSON para valores no escalares, vacio para None).
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

TEMPLATE_PATTERN = re.compile(r"\{\{\s*(.+?)\s*\}\}")
_SEGMENT_PATTERN = re.compile(
    r"""\.\s*([A-Za-z_][A-Za-z0-9_\-]*)        # .campo
      |\[\s*'((?:[^'\\]|\\.)*)'\s*\]           # ['campo']
      |\[\s*"((?:[^"\\]|\\.)*)"\s*\]           # ["campo"]
      |\[\s*(-?\d+)\s*\]                       # [0]
    """,
    re.VERBOSE,
)
_ROOT_PATTERN = re.compile(r"^\$(node|input|execution)\b")


class TemplateError(ValueError):
    """Expresion de plantilla mal formada."""


class TemplateScope:
    def __init__(
        self,
        nodes_by_key: Mapping[str, Any],
        current_input: Any,
        execution: Mapping[str, Any],
    ) -> None:
        # nodes_by_key: nombre o id -> {"output": ..., "status": ...}
        self.nodes_by_key = nodes_by_key
        self.current_input = current_input
        self.execution = execution


def _parse_segments(rest: str, expression: str) -> list[str | int]:
    segments: list[str | int] = []
    position = 0
    rest = rest.strip()
    while position < len(rest):
        match = _SEGMENT_PATTERN.match(rest, position)
        if match is None:
            raise TemplateError(f"Expresion no valida: {expression}")
        if match.group(1) is not None:
            segments.append(match.group(1))
        elif match.group(2) is not None:
            segments.append(match.group(2).replace("\\'", "'"))
        elif match.group(3) is not None:
            segments.append(match.group(3).replace('\\"', '"'))
        else:
            segments.append(int(match.group(4)))
        position = match.end()
    return segments


def _walk(value: Any, segments: list[str | int]) -> Any:
    current = value
    for segment in segments:
        if current is None:
            return None
        if isinstance(segment, int):
            if isinstance(current, (list, tuple)) and -len(current) <= segment < len(current):
                current = current[segment]
            else:
                return None
            continue
        if isinstance(current, Mapping):
            current = current.get(segment)
        elif isinstance(current, (list, tuple)) and segment == "length":
            current = len(current)
        elif isinstance(current, str) and segment == "length":
            current = len(current)
        else:
            return None
    return current


def evaluate_expression(expression: str, scope: TemplateScope) -> Any:
    text = expression.strip()
    root_match = _ROOT_PATTERN.match(text)
    if root_match is None:
        raise TemplateError(f"Expresion no soportada: {expression}. Usa $node['Nombre'], $input o $execution")
    root = root_match.group(1)
    rest = text[root_match.end():]
    segments = _parse_segments(rest, expression)
    if root == "node":
        if not segments or not isinstance(segments[0], str):
            raise TemplateError(f"Falta el nombre del nodo en: {expression}")
        key = segments[0]
        if key not in scope.nodes_by_key:
            raise TemplateError(f"El nodo '{key}' no existe o todavia no se ejecuto")
        return _walk(scope.nodes_by_key[key], segments[1:])
    if root == "input":
        return _walk(scope.current_input, segments)
    return _walk(scope.execution, segments)


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def render_value(value: Any, scope: TemplateScope) -> Any:
    """Renderiza recursivamente strings con plantillas dentro de dicts/listas."""
    if isinstance(value, str):
        return render_string(value, scope)
    if isinstance(value, list):
        return [render_value(item, scope) for item in value]
    if isinstance(value, dict):
        return {key: render_value(item, scope) for key, item in value.items()}
    return value


def render_string(template: str, scope: TemplateScope) -> Any:
    matches = list(TEMPLATE_PATTERN.finditer(template))
    if not matches:
        return template
    if len(matches) == 1 and matches[0].span() == (0, len(template)):
        return evaluate_expression(matches[0].group(1), scope)
    return TEMPLATE_PATTERN.sub(lambda match: _to_text(evaluate_expression(match.group(1), scope)), template)


def referenced_node_keys(template: Any) -> set[str]:
    """Nombres/ids de nodo referenciados en una plantilla (para validacion)."""
    found: set[str] = set()
    if isinstance(template, str):
        for match in TEMPLATE_PATTERN.finditer(template):
            expression = match.group(1).strip()
            if not expression.startswith("$node"):
                continue
            try:
                segments = _parse_segments(expression[len("$node"):], expression)
            except TemplateError:
                continue
            if segments and isinstance(segments[0], str):
                found.add(segments[0])
    elif isinstance(template, list):
        for item in template:
            found |= referenced_node_keys(item)
    elif isinstance(template, dict):
        for item in template.values():
            found |= referenced_node_keys(item)
    return found


_SIMPLE_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def render_simple_placeholders(template: str, values: Mapping[str, Any]) -> str:
    """Plantillas de skills prompt: ``{{message}}`` -> valor del parametro."""
    return _SIMPLE_PLACEHOLDER.sub(lambda match: _to_text(values.get(match.group(1))), template)
