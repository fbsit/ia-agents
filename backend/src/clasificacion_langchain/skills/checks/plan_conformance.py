"""Conformidad plan ↔ dibujo: las flechas dibujadas deben ser las conexiones del `<!-- PLAN -->`.

El generador escribe un plan (nodos con coordenadas y conexiones) antes de dibujar. Los modelos medianos
suelen planificar bien y dibujar mal (una flecha que sale del nodo vecino). Este verificador mapea cada
extremo de flecha a la caja que toca y compara los pares con los del plan. Sin plan legible no opina.
"""

from __future__ import annotations

import re

from .svg_geometry import attached, connectors, stroked_nodes

_PLAN_RE = re.compile(r"<!--\s*PLAN\b(.*?)-->", re.IGNORECASE | re.DOTALL)
_NODE_RE = re.compile(r"^\s*([\w-]+)\s*\|\s*([^|]+?)\s*\|\s*[^|]*\|\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)")
_EDGE_RE = re.compile(r"^\s*([\w-]+)\s*(?:→|->|=>)\s*([\w-]+)\s*(?:\|\s*([^|]*))?")
COORD_TOLERANCE = 6.0
ATTACH_TOLERANCE = 6.0


def _parse_plan(document: str) -> tuple[dict[str, tuple[str, float, float, float, float]], set[frozenset[str]]] | None:
    match = _PLAN_RE.search(document)
    if not match:
        return None
    nodes: dict[str, tuple[str, float, float, float, float]] = {}
    edges: set[frozenset[str]] = set()
    section = ""
    for raw in match.group(1).splitlines():
        line = raw.strip()
        head = line.split(":", 1)[0].strip().lower()
        if head in {"nodos", "conexiones", "zonas", "direccion", "dirección"}:
            section = head
            line = line.split(":", 1)[1] if ":" in line else ""
        if section == "nodos" and (node := _NODE_RE.match(line)):
            ident, name, x, y, w, h = node.groups()
            nodes[ident] = (name.strip(), float(x), float(y), float(w), float(h))
        elif section == "conexiones" and (edge := _EDGE_RE.match(line)):
            if edge.group(1) != edge.group(2):
                edges.add(frozenset((edge.group(1), edge.group(2))))
    if len(nodes) < 2 or not edges:
        return None
    return nodes, edges


def check_plan_conformance(document: str) -> list[str]:
    parsed = _parse_plan(document)
    if parsed is None:
        return []
    plan_nodes, plan_edges = parsed
    drawn = stroked_nodes(document)
    # caja dibujada -> id del plan, por coordenadas (el plan las declara)
    owner: dict[int, str] = {}
    for index, rect in enumerate(drawn):
        for ident, (_, x, y, w, h) in plan_nodes.items():
            if (abs(rect.x - x) <= COORD_TOLERANCE and abs(rect.y - y) <= COORD_TOLERANCE
                    and abs(rect.w - w) <= COORD_TOLERANCE and abs(rect.h - h) <= COORD_TOLERANCE):
                owner[index] = ident
                break
    if len(set(owner.values())) < max(2, len(plan_nodes) // 2):
        # Las cajas no siguen las coordenadas del plan: avisa una vez y no infiere conexiones.
        return ["Las cajas dibujadas no usan las coordenadas declaradas en el PLAN: dibuja cada nodo exactamente en su x,y,ancho,alto."]

    def node_at(px: float, py: float) -> str | None:
        hits = [owner[i] for i, rect in enumerate(drawn) if i in owner and _near(px, py, rect)]
        return hits[0] if len(hits) == 1 else None

    drawn_edges: set[frozenset[str]] = set()
    for _, _, segments in connectors(document):
        if not segments:
            continue
        start = node_at(segments[0][1], segments[0][2])
        end = node_at(segments[-1][3], segments[-1][4])
        if start and end and start != end:
            drawn_edges.add(frozenset((start, end)))

    def label(pair: frozenset[str]) -> str:
        a, b = sorted(pair)
        return f"{plan_nodes[a][0]} ({a}) ↔ {plan_nodes[b][0]} ({b})"

    findings = [f"La conexion planificada {label(pair)} no esta dibujada como flecha entre esas dos cajas."
                for pair in sorted(plan_edges - drawn_edges, key=sorted) if all(n in plan_nodes for n in pair)]
    findings += [f"Hay una flecha {label(pair)} que no esta en el PLAN: quitala o corrige su origen/destino."
                 for pair in sorted(drawn_edges - plan_edges, key=sorted)]
    return findings


def _near(px: float, py: float, rect: object) -> bool:
    if attached(px, py, rect):  # type: ignore[arg-type]
        return True
    dx = max(rect.x - px, 0.0, px - rect.right)  # type: ignore[attr-defined]
    dy = max(rect.y - py, 0.0, py - rect.bottom)  # type: ignore[attr-defined]
    return max(dx, dy) <= ATTACH_TOLERANCE
