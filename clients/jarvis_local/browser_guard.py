"""Hook PreToolUse de Claude Code para el navegador de Jarvis: bloquea abrir cualquier direccion fuera de los sitios
permitidos (argumento: lista separada por comas). Lee el JSON del hook por stdin y responde con la decision."""

from __future__ import annotations

import json
import sys
from urllib.parse import urlparse


# En sitios "leer" (sitio:leer) tambien se niegan las direcciones que redactan o actuan (Gmail: view=cm, compose, act=...).
WRITE_MARKERS = ("view=cm", "compose", "act=", "mailto:", "tf=cm", "/send", "send=", "draft",
                 # Outlook: redactar, responder y reenviar por enlace directo
                 "/deeplink/", "action=reply", "action=forward", "/reply", "/forward",
                 # Calendarios: crear o editar eventos (Google eventedit, Outlook action/compose)
                 "eventedit", "/calendar/action/", "/r/eventedit", "/event/new", "newevent")


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def decide(payload: dict, allowed: list[str]) -> dict | None:
    url = str((payload.get("tool_input") or {}).get("url") or "").strip()
    if not url or url in {"back", "forward"}:
        return None  # una pestana vacia o el historial no salen del sitio
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    sites = {item.split(":")[0]: item.endswith(":leer") for item in allowed}
    match = next((site for site in sites if host == site or host.endswith("." + site)), None)
    if parsed.scheme not in {"http", "https"} or match is None:
        return _deny(f"Sitio no permitido para el navegador de Jarvis: {host or url}")
    if sites[match] and any(marker in url.lower() for marker in WRITE_MARKERS):
        return _deny("Modo solo lectura: esa direccion redacta o actua; solo se puede leer")
    return None


def main() -> None:
    allowed = [item.strip().lower() for item in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if item.strip()]
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    result = decide(payload, allowed)
    if result is not None:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
