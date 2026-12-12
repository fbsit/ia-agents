"""
Compactacion de conversaciones largas (fase 21).

Reemplaza la ventana fija de N turnos: los turnos recientes entran completos hasta
un presupuesto de tokens; los mas antiguos se pliegan INCREMENTALMENTE en un
resumen estructurado y versionado:

  {objetivo, decisiones[], datos_exactos[], pendientes[], acciones_realizadas[], contexto}

- datos_exactos es de solo-agregar y se llena tambien con extraccion deterministica
  (correos, URLs, ids, fechas, montos, telefonos): nunca se parafrasea.
- Las herramientas se representan por referencia (nombre, estado, execution_id), no
  con su resultado completo.
- La transcripcion original sigue archivada (chat_messages); el resumen solo evita
  mandarla entera al modelo.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

SUMMARY_KEYS = ("objetivo", "decisiones", "datos_exactos", "pendientes", "acciones_realizadas", "contexto")
MAX_LIST = 40

_EXACT_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"https?://\S+"),
    re.compile(r"\b(?:message_id|event_id|file_id|id|pedido|orden|ticket|folio)\s*[:#]?\s*[A-Za-z0-9_-]{4,}\b", re.IGNORECASE),
    re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2})?\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"),
    re.compile(r"\b\d{1,2} de (?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)(?: de \d{4})?\b", re.IGNORECASE),
    re.compile(r"(?:\$|USD|CLP|EUR)\s?\d[\d.,]*"),
    re.compile(r"\+?\d[\d ]{7,14}\d"),
]


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


def exact_data(text: str) -> list[str]:
    found: list[str] = []
    for pattern in _EXACT_PATTERNS:
        for match in pattern.finditer(text or ""):
            value = match.group(0).strip().rstrip(".,;)")
            if value and value not in found:
                found.append(value)
    return found


def empty_summary() -> dict[str, Any]:
    return {"objetivo": "", "decisiones": [], "datos_exactos": [], "pendientes": [], "acciones_realizadas": [], "contexto": ""}


def _merge_list(old: list[Any], new: list[Any], append_only: bool = False) -> list[Any]:
    result = list(old or [])
    for item in new or []:
        if item and item not in result:
            result.append(item)
    return result if append_only else result[-MAX_LIST:]


def split_window(turns: list[tuple[str, str]], budget_tokens: int, min_recent: int = 2) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(antiguos, recientes): los recientes caben en el presupuesto (al menos min_recent turnos)."""
    recent: list[tuple[str, str]] = []
    used = 0
    for role, text in reversed(turns):
        cost = estimate_tokens(text)
        if len(recent) >= min_recent and used + cost > budget_tokens:
            break
        recent.append((role, text))
        used += cost
    recent.reverse()
    return turns[: len(turns) - len(recent)], recent


def render_summary(summary: dict[str, Any]) -> str:
    if not summary or not any(summary.get(key) for key in SUMMARY_KEYS):
        return ""
    lines = ["## Resumen de la conversacion anterior (turnos compactados)"]
    if summary.get("objetivo"):
        lines.append(f"Objetivo: {summary['objetivo']}")
    for key, label in (("decisiones", "Decisiones"), ("pendientes", "Pendientes"), ("acciones_realizadas", "Acciones realizadas"),
                       ("datos_exactos", "Datos exactos (usar tal cual)")):
        values = summary.get(key) or []
        if values:
            lines.append(f"{label}: " + "; ".join(json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v) for v in values))
    if summary.get("contexto"):
        lines.append(f"Contexto: {summary['contexto']}")
    return "\n".join(lines)


FOLD_SYSTEM = (
    "COMPACTACION. Actualizas el resumen estructurado de una conversacion. Recibes el resumen previo (JSON) y turnos nuevos. "
    "Devuelve SOLO un objeto JSON con las claves: objetivo (string), decisiones (lista de strings), datos_exactos (lista de strings "
    "copiados literalmente: correos, ids, fechas, montos, nombres, nunca parafraseados), pendientes (lista), acciones_realizadas "
    "(lista de strings con ids si los hay), contexto (string breve). Conserva lo previo que siga vigente; no inventes."
)


def fold_turns(previous: dict[str, Any], new_turns: list[tuple[str, str]], llm: Callable[[str, str], str] | None) -> dict[str, Any]:
    """Pliega turnos nuevos en el resumen. Con LLM (JSON) si hay; si falla o no hay, deterministico."""
    base = {**empty_summary(), **(previous or {})}
    transcript = "\n".join(f"{'Usuario' if role == 'user' else 'Asistente'}: {text}" for role, text in new_turns)
    exact = exact_data(transcript)
    updated: dict[str, Any] | None = None
    if llm is not None and new_turns:
        try:
            raw = llm(FOLD_SYSTEM, json.dumps({"resumen_previo": base, "turnos_nuevos": transcript[:12000]}, ensure_ascii=False))
            updated = parse_json(raw)
        except Exception:  # noqa: BLE001 - se usa el modo deterministico
            updated = None
    if not isinstance(updated, dict):
        first_user = next((text for role, text in new_turns if role == "user"), "")
        last_user = next((text for role, text in reversed(new_turns) if role == "user"), "")
        updated = {
            "objetivo": base.get("objetivo") or first_user[:200],
            "contexto": (base.get("contexto", "") + " | " if base.get("contexto") else "") + last_user[:200],
        }
    result = empty_summary()
    result["objetivo"] = str(updated.get("objetivo") or base.get("objetivo") or "")[:400]
    result["contexto"] = str(updated.get("contexto") or base.get("contexto") or "")[-800:]
    result["decisiones"] = _merge_list(base.get("decisiones"), updated.get("decisiones") or [])
    result["pendientes"] = [str(item) for item in (updated.get("pendientes") if "pendientes" in updated else base.get("pendientes")) or []][:MAX_LIST]
    result["acciones_realizadas"] = _merge_list(base.get("acciones_realizadas"), updated.get("acciones_realizadas") or [])
    # Datos exactos: solo-agregar (lo previo nunca se pierde) + extraccion deterministica.
    result["datos_exactos"] = _merge_list(base.get("datos_exactos"), list(updated.get("datos_exactos") or []) + exact, append_only=True)
    return result


def parse_json(raw: str) -> Any:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).rstrip("`").strip()
    try:
        return json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise
