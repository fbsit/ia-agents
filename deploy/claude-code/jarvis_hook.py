"""
Hook de Claude Code (SessionStart): al abrir una sesion carga los estandares de construccion del proyecto desde la
biblioteca de Jarvis y le recuerda a Claude subir lo importante al terminar.

Configuracion en ~/.jarvis/claude-code.json (fuera del repo, lleva el token):

    {
      "mcp_url": "http://localhost:8080/api/public/library/mcp",
      "token": "bib_...",
      "proyectos": {
        "C:/Users/yo/Desktop/clubhx": {"proyecto": "ClubHx", "cliente": "ClubHx"},
        "cuprum": {"cliente": "Cuprum"}
      }
    }

"proyectos" es opcional: mapea carpetas a proyecto y cliente. Una clave con ruta completa es un prefijo; una clave
suelta ("cuprum") vale si aparece en la ruta. Sin "proyecto" (o sin mapeo) el proyecto es el nombre de la carpeta raiz
del repositorio git. Si el motor no responde la sesion sigue igual (el hook no imprime nada).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".jarvis" / "claude-code.json"
TIMEOUT_SECONDS = 4
MAX_CONTEXT_CHARS = 8000


def _git_root(cwd: str) -> str:
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=3)
        return top.stdout.strip() if top.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _project(cwd: str, mapping: dict[str, dict[str, str]]) -> tuple[str, str]:
    """(proyecto, cliente). Clave del mapa con ':' o '/' inicial = prefijo de ruta; si no, texto contenido en la ruta."""
    norm = cwd.replace("\\", "/").rstrip("/").lower()
    default = Path(_git_root(cwd) or cwd).name
    for key, item in sorted(mapping.items(), key=lambda pair: -len(pair[0])):
        pattern = key.replace("\\", "/").rstrip("/").lower()
        is_path = ":" in pattern or pattern.startswith("/")
        if (norm.startswith(pattern) if is_path else pattern in norm):
            return str(item.get("proyecto") or default), str(item.get("cliente") or "")
    return default, ""


def _call(config: dict, name: str, arguments: dict) -> str:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
    request = urllib.request.Request(config["mcp_url"], data=body.encode("utf-8"), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {config['token']}"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        result = json.load(response)["result"]
    if result.get("isError"):
        raise RuntimeError(result["content"][0]["text"])
    return result["content"][0]["text"]


def _render(project: str, client: str, raw: str) -> str:
    label = project + (f" (cliente {client})" if client and client.lower() != project.lower() else "")
    lines = [f"## Jarvis: memoria del equipo para {label}", ""]
    try:
        standards = json.loads(raw).get("estandares") or []
    except ValueError:
        standards = []
    if standards:
        lines.append("Estandares de construccion de este proyecto (siguelos; vienen de la biblioteca de Jarvis):")
        for item in standards:
            lines += ["", f"### {item.get('title')}", str(item.get("body") or "").strip()]
    else:
        lines.append("Todavia no hay estandares registrados para este proyecto.")
    lines += [
        "",
        "Para dudas del proyecto o del cliente usa la herramienta `preguntar` del MCP `jarvis` antes de suponer.",
        "Al terminar, si aprendiste algo importante y duradero (un limite de un sistema, una decision, la causa de un error "
        "dificil, una convencion de como se construye aqui), subelo con `subir_conocimiento` del MCP `jarvis`"
        + (f" indicando cliente \"{client}\"" if client else f" indicando el proyecto \"{project}\"")
        + ". Un tema por aporte, autosuficiente, sin claves ni datos personales. Si es una regla de como construir, dilo "
        "como estandar del proyecto. No subas detalles triviales de la sesion.",
    ]
    text = "\n".join(lines)
    return text if len(text) <= MAX_CONTEXT_CHARS else text[:MAX_CONTEXT_CHARS] + "\n...[estandares recortados; usa ver_estandares]"


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        project, client = _project(str(event.get("cwd") or os.getcwd()), config.get("proyectos") or {})
        raw = _call(config, "ver_estandares", {"proyecto": project, **({"cliente": client} if client else {})})
    except Exception:  # noqa: BLE001 - sin Jarvis la sesion sigue como siempre
        return 0
    sys.stdout.buffer.write(_render(project, client, raw).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
