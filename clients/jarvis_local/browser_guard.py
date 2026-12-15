"""Hook PreToolUse de Claude Code para el navegador de Jarvis: bloquea abrir cualquier direccion fuera de los sitios
permitidos (argumento: lista separada por comas). Lee el JSON del hook por stdin y responde con la decision."""

from __future__ import annotations

import json
import sys
from urllib.parse import urlparse


def decide(payload: dict, allowed: list[str]) -> dict | None:
    url = str((payload.get("tool_input") or {}).get("url") or "").strip()
    if not url:
        return None  # una pestana vacia no navega a ninguna parte
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    ok = parsed.scheme in {"http", "https"} and any(host == site or host.endswith("." + site) for site in allowed)
    if ok:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": f"Sitio no permitido para el navegador de Jarvis: {host or url}"}}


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
