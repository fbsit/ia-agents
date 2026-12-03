"""Verificadores deterministas de la salida de una skill (`output.checks` en skill.json).

Cada verificador recibe el documento generado y devuelve hallazgos legibles. Si hay hallazgos, el
servicio le devuelve la lista al modelo para que corrija (`output.max_repairs`). Sumar uno = una
funcion aqui + su nombre en CHECKS; el manifiesto solo puede pedir nombres registrados.
"""

from __future__ import annotations

import html
import logging
import re
import unicodedata
from typing import Any, Callable

from .svg_geometry import check_source as svg_geometry
from .plan_conformance import check_plan_conformance
from .svg_geometry import attached, connectors, stroked_nodes

logger = logging.getLogger(__name__)

_VIEWBOX_RE = re.compile(r"<svg\b[^>]*\bviewBox\s*=\s*[\"']\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)", re.IGNORECASE)
_RECT_RE = re.compile(r"<rect\b([^>]*)>", re.IGNORECASE)
_TEXT_RE = re.compile(r"<text\b([^>]*)>", re.IGNORECASE)
_NUM_ATTR = r"\b{name}\s*=\s*[\"']([-\d.]+)[\"']"
_TRANSFORMED_GROUP_RE = re.compile(r"<g\b[^>]*\btransform\s*=", re.IGNORECASE)


def _num(attrs: str, name: str) -> float | None:
    match = re.search(_NUM_ATTR.format(name=re.escape(name)), attrs)
    return float(match.group(1)) if match else None


def svg_bounds(document: str) -> list[str]:
    """Nodos y textos fuera del viewBox del primer <svg> (se recortan al renderizar)."""
    match = _VIEWBOX_RE.search(document)
    if not match:
        return ["El <svg> principal no declara viewBox: agrega viewBox=\"0 0 ANCHO ALTO\"."]
    if _TRANSFORMED_GROUP_RE.search(document):
        return []  # con grupos transformados las coordenadas locales no son del lienzo: no se infiere nada
    min_x, min_y, width, height = (float(value) for value in match.groups())
    max_x, max_y = min_x + width, min_y + height
    findings: list[str] = []
    for attrs in _RECT_RE.findall(document):
        x, y, w, h = (_num(attrs, key) for key in ("x", "y", "width", "height"))
        if None in (x, y, w, h) or w < 20 or h < 8:  # type: ignore[operator]
            continue
        if x < min_x - 0.5 or y < min_y - 0.5 or x + w > max_x + 0.5 or y + h > max_y + 0.5:  # type: ignore[operator]
            findings.append(f"El rect en ({x:g},{y:g}) de {w:g}x{h:g} sale del viewBox {width:g}x{height:g}: agranda el viewBox o mueve el nodo.")
    for attrs in _TEXT_RE.findall(document):
        x, y = _num(attrs, "x"), _num(attrs, "y")
        if x is not None and y is not None and not (min_x <= x <= max_x and min_y <= y <= max_y):
            findings.append(f"Hay un texto en ({x:g},{y:g}) fuera del viewBox {width:g}x{height:g}.")
    return findings


MIN_NODE_GAP = 8.0  # separacion minima entre cajas conectadas (las bandas segmentadas sin flechas son intencionales)


def svg_node_spacing(document: str) -> list[str]:
    """Cajas conectadas por flechas (rect con borde >= 60x40) que se tocan o se superponen sin anidarse (zonas)."""
    nodes = stroked_nodes(document)
    ends = [(seg[0][1], seg[0][2]) for _, _, seg in connectors(document) if seg] +            [(seg[-1][3], seg[-1][4]) for _, _, seg in connectors(document) if seg]
    wired = {index for index, node in enumerate(nodes) if any(attached(px, py, node) for px, py in ends)}
    findings: list[str] = []
    for i, a in enumerate(nodes):
        for j in range(i + 1, len(nodes)):
            b = nodes[j]
            if i not in wired and j not in wired:
                continue  # sin flechas: puede ser una banda o tabla segmentada a proposito
            if _contains(a, b) or _contains(b, a):
                continue  # zona que contiene un nodo
            gap_x = max(b.x - a.right, a.x - b.right)
            gap_y = max(b.y - a.bottom, a.y - b.bottom)
            if gap_x < MIN_NODE_GAP and gap_y < MIN_NODE_GAP:
                how = "se superponen" if gap_x < 0 and gap_y < 0 else f"quedan a {max(gap_x, gap_y):g}px"
                findings.append(f"Las cajas {a} (linea {a.line}) y {b} (linea {b.line}) {how}: separalas al menos "
                                f"{MIN_NODE_GAP:g}px (mejor 48px si pasa una flecha entre ellas).")
    return findings


def _contains(outer: object, inner: object) -> bool:
    return (inner.x >= outer.x - 0.5 and inner.y >= outer.y - 0.5  # type: ignore[attr-defined]
            and inner.right <= outer.right + 0.5 and inner.bottom <= outer.bottom + 0.5)  # type: ignore[attr-defined]


_SVG_TEXT_RE = re.compile(r"<(text|tspan|title)\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
# Nombres propios / tecnicos: con mayuscula interna o inicial fuera de inicio de oracion, o con punto/digito (Next.js, S3).
_ENTITY_RE = re.compile(r"(?<![\w.])([A-Za-zÁÉÍÓÚÑáéíóúñ][\w]*(?:\.[A-Za-z]\w*)?)")
_STOPWORDS = {"el", "la", "los", "las", "un", "una", "y", "o", "de", "del", "en", "por", "para", "con", "sin", "que", "se", "al", "su",
              "sus", "es", "son", "como", "ambos", "elemento", "principal", "hace", "habla", "llama", "llegan", "solo", "directo"}


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def _entities(text: str) -> list[str]:
    found: list[str] = []
    for sentence in re.split(r"(?<=[.!?:;])\s+|\n+", text):
        for index, match in enumerate(_ENTITY_RE.finditer(sentence)):
            token = match.group(1).rstrip(".")
            if token.isupper() and not any(ch.isdigit() for ch in token):
                continue  # siglas (JWT, RAG, HMAC): suelen ir como subetiqueta; exigirlas recarga el diagrama
            technical = any(ch.isdigit() for ch in token) or "." in token or any(ch.isupper() for ch in token[1:])
            proper = token[:1].isupper() and index > 0
            if (technical or proper) and len(token) >= 2 and _fold(token) not in _STOPWORDS and token not in found:
                found.append(token)
    return found


def svg_coverage(document: str, args: dict[str, Any] | None = None) -> list[str]:
    """Nombres propios y tecnicos del pedido que no aparecen en ningun texto del diagrama."""
    title_free = [str(v) for k, v in (args or {}).items() if isinstance(v, str) and k not in {"titulo", "title", "tema", "tipo"}]
    request = "\n".join(title_free)
    if not request.strip():
        return []
    shown = _fold(" ".join(html.unescape(_TAG_RE.sub(" ", body)) for _, body in _SVG_TEXT_RE.findall(document)))
    missing = [token for token in _entities(request) if _fold(token) not in shown]
    if not missing:
        return []
    return [f"El pedido menciona y el diagrama no muestra: {', '.join(missing[:12])}. Agrega cada uno como nodo, dentro de una "
            "zona, o como subetiqueta del nodo que lo usa; no los omitas."]


CHECKS: dict[str, Callable[..., list[str]]] = {
    "svg_node_spacing": svg_node_spacing,
    "svg_geometry": svg_geometry,
    "svg_bounds": svg_bounds,
    "svg_coverage": svg_coverage,
    "plan_conformance": check_plan_conformance,
}
_NEEDS_ARGS = {"svg_coverage"}
MAX_FINDINGS = 15


# Peso de cada hallazgo al elegir el mejor intento: un error de contenido pesa mas que un detalle geometrico.
CHECK_WEIGHTS = {"plan_conformance": 5, "svg_coverage": 5, "svg_bounds": 3, "svg_node_spacing": 2, "svg_geometry": 1}


def run_checks_detailed(names: tuple[str, ...] | list[str], document: str,
                        args: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    """[(verificador, hallazgo)] sin duplicados, en el orden de `names`."""
    results: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in names:
        try:
            found = CHECKS[name](document, args) if name in _NEEDS_ARGS else CHECKS[name](document)
        except Exception:  # noqa: BLE001 - un verificador roto no bloquea la entrega ni dispara reparaciones
            logger.exception("skill_check_crashed check=%s", name)
            continue
        for item in found:
            if item not in seen:
                seen.add(item)
                results.append((name, item))
    return results


def findings_score(detailed: list[tuple[str, str]]) -> int:
    return sum(CHECK_WEIGHTS.get(name, 1) for name, _ in detailed)


def run_checks(names: tuple[str, ...] | list[str], document: str, args: dict[str, Any] | None = None) -> list[str]:
    """Hallazgos priorizados (los de mas peso primero), recortados a MAX_FINDINGS para el prompt de reparacion."""
    detailed = run_checks_detailed(names, document, args)
    detailed.sort(key=lambda item: -CHECK_WEIGHTS.get(item[0], 1))
    return [item for _, item in detailed][:MAX_FINDINGS]
