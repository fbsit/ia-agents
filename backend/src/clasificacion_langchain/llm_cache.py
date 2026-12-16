"""
Caché de prompts de los proveedores LLM (menos costo y latencia por turno).

- OpenAI cachea solo los prefijos de 1024+ tokens que se repiten: basta con que lo fijo (reglas, herramientas) vaya
  primero y lo variable (conocimiento recuperado, historial) al final, que es como se arman los prompts aca.
- Anthropic necesita marcas `cache_control`: una al final de la parte fija del prompt del sistema (cachea herramientas
  + reglas del agente, que se repiten en cada turno) y otra en el ultimo mensaje (las rondas de herramientas de un
  mismo turno reenvian todo lo anterior). Prefijos bajo el minimo del modelo simplemente no se cachean.

Los tokens leidos/escritos en cache se registran aparte (analytics/llm_usage.py) y el tope de gasto los cobra con el
descuento/recargo de cada proveedor (usage/budget.py). `LLM_PROMPT_CACHE=false` lo apaga.
"""

from __future__ import annotations

import os
from typing import Any

_EPHEMERAL = {"type": "ephemeral"}
# Desde aca empieza lo variable del prompt del sistema del agente (agents/tool_agent.py:build_system_prompt).
DYNAMIC_MARKER = "Conocimiento recuperado:\n"


def enabled() -> bool:
    return os.getenv("LLM_PROMPT_CACHE", "true").strip().lower() not in {"0", "false", "no", "off"}


def anthropic_system(system: str, marker: str = DYNAMIC_MARKER) -> str | list[dict[str, Any]]:
    """System de Anthropic con la parte fija marcada para cache (y la variable despues, sin marca)."""
    if not enabled() or not system:
        return system
    head, sep, tail = system.partition(marker)
    if not sep:
        return [{"type": "text", "text": system, "cache_control": dict(_EPHEMERAL)}]
    blocks: list[dict[str, Any]] = [{"type": "text", "text": head, "cache_control": dict(_EPHEMERAL)}]
    blocks.append({"type": "text", "text": sep + tail})
    return blocks


def anthropic_mark_last_message(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Marca el ultimo bloque del ultimo mensaje para que la ronda siguiente lea la conversacion del cache."""
    if not enabled() or not messages:
        return messages
    out = list(messages)
    last = dict(out[-1])
    content = last.get("content")
    if isinstance(content, str):
        if not content:
            return messages
        last["content"] = [{"type": "text", "text": content, "cache_control": dict(_EPHEMERAL)}]
    elif isinstance(content, list) and content:
        blocks = [dict(block) for block in content]
        blocks[-1]["cache_control"] = dict(_EPHEMERAL)
        last["content"] = blocks
    else:
        return messages
    out[-1] = last
    return out
