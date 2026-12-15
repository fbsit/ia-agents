"""
Herramientas locales de Jarvis que corren en el PC del dueno (etapa 3 de autonomia).

El motor solo conoce ALIAS de carpetas; las rutas reales viven en ~/.jarvis/local-tools.json:

    {"carpetas": {"documentos": "C:/Users/yo/Documents", "descargas": "C:/Users/yo/Downloads"},
     "web": true, "navegador": true}

Guardas (aqui, donde estan los archivos):
- rutas: relativas a la carpeta del alias; sin "..", sin rutas absolutas ni de unidad, y la ruta REAL (resolviendo enlaces
  y junctions) tiene que quedar dentro de la carpeta;
- nada sensible: .env, claves y certificados, .ssh/.aws/.gnupg/.git, gestores de contrasenas; nada binario; tope de tamano;
- web: solo http(s) a direcciones publicas (ni localhost, ni red local, ni metadatos de nube), revisado en cada redireccion;
  sin cookies; el navegador es un perfil nuevo por pagina, sin sesiones ni descargas, que bloquea pedidos a IPs privadas.

Solo lectura en esta etapa. Sin shell: cada herramienta es una funcion con argumentos cerrados.
"""

from __future__ import annotations

import difflib
import fnmatch
import ipaddress
import json
import os
import re
import socket
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

CONFIG_PATH = Path.home() / ".jarvis" / "local-tools.json"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 20_000
MAX_PAGE_BYTES = 3 * 1024 * 1024
MAX_PAGE_CHARS = 15_000
MAX_LIST = 200
MAX_REDIRECTS = 5
SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".git", ".azure", ".kube", ".docker", ".jarvis"}
SENSITIVE_NAMES = [
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.crt", "*.cer", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    "*.kdbx", "*.keychain", "credentials*", "*secret*", ".git-credentials", ".npmrc", ".pypirc", ".netrc", "*.ovpn",
    "known_hosts", "authorized_keys", "*.sqlite", "*.db", "wallet*",
]


class LocalToolRefused(ValueError):
    """Pedido rechazado por una guarda: el mensaje vuelve al agente tal cual."""


# ------------------------------------------------------------------ configuracion
def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"carpetas": {}, "web": True, "navegador": True, "youtube": True}
    data = json.loads(path.read_text(encoding="utf-8"))
    folders = {str(alias).strip().lower(): str(root) for alias, root in (data.get("carpetas") or {}).items()
               if str(alias).strip() and Path(str(root)).is_dir()}
    return {"carpetas": folders, "web": bool(data.get("web", True)), "navegador": bool(data.get("navegador", True)),
            "youtube": bool(data.get("youtube", True))}


def browser_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def capabilities(config: dict[str, Any]) -> dict[str, Any]:
    return {"web": config["web"], "browser": config["web"] and config["navegador"] and browser_available(),
            "folders": sorted(config["carpetas"]), "youtube": bool(config.get("youtube", True)) and config["web"]}


# ------------------------------------------------------------------ archivos
def is_sensitive(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    if any(part in SENSITIVE_DIRS for part in parts):
        return True
    name = path.name.lower()
    return any(fnmatch.fnmatch(name, pattern) for pattern in SENSITIVE_NAMES)


def resolve_inside(root: str, relative: str) -> Path:
    rel = (relative or "").strip().replace("\\", "/")
    if rel.startswith("/") or rel.startswith("//") or (len(rel) > 1 and rel[1] == ":"):
        raise LocalToolRefused("La ruta debe ser relativa a la carpeta permitida")
    if ".." in [part for part in rel.split("/")]:
        raise LocalToolRefused("La ruta no puede salir de la carpeta permitida")
    root_real = os.path.realpath(root)
    target_real = os.path.realpath(os.path.join(root_real, rel)) if rel else root_real
    try:
        inside = os.path.commonpath([os.path.normcase(root_real), os.path.normcase(target_real)]) == os.path.normcase(root_real)
    except ValueError:  # otra unidad
        inside = False
    if not inside:
        raise LocalToolRefused("La ruta apunta fuera de la carpeta permitida (enlace o acceso directo)")
    target = Path(target_real)
    if is_sensitive(Path(os.path.relpath(target_real, root_real))) or is_sensitive(target):
        raise LocalToolRefused("Ese archivo o carpeta es sensible y no se lee")
    return target


def _fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(ch))


def similar_names(root: str, relative: str, want_dir: bool, limit: int = 5) -> list[str]:
    """Nombres parecidos al ultimo tramo de la ruta, en su carpeta padre (para sugerir el nombre exacto)."""
    rel = (relative or "").strip().replace("\\", "/").strip("/")
    parent_rel, _, wanted = rel.rpartition("/")
    if not wanted:
        return []
    try:
        parent = resolve_inside(root, parent_rel)
        items = [item for item in parent.iterdir() if not item.name.startswith(".") and not is_sensitive(item)
                 and item.is_dir() == want_dir]
    except (LocalToolRefused, OSError):
        return []
    term = _fold(wanted)
    names = {_fold(item.name): (f"{parent_rel}/{item.name}" if parent_rel else item.name) for item in items}
    hits = [name for key, name in names.items() if term in key or key in term]
    hits += [names[key] for key in difflib.get_close_matches(term, list(names), n=limit, cutoff=0.6) if names[key] not in hits]
    return hits[:limit]


def _missing(root: str, relative: str, want_dir: bool) -> LocalToolRefused:
    what = "esa carpeta" if want_dir else "ese archivo"
    hints = similar_names(root, relative, want_dir)
    if hints:
        return LocalToolRefused(f"No existe {what} con ese nombre exacto. Parecidos: {'; '.join(hints)}. "
                                "Vuelve a pedirlo con uno de esos nombres.")
    return LocalToolRefused(f"No existe {what}. Lista la carpeta de arriba para ver los nombres exactos.")


def list_files(root: str, relative: str = "") -> dict[str, Any]:
    folder = resolve_inside(root, relative)
    if not folder.is_dir():
        raise _missing(root, relative, True)
    entries = []
    for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name.startswith(".") or is_sensitive(item):
            continue
        try:
            real = os.path.realpath(item)
            if os.path.commonpath([os.path.normcase(os.path.realpath(root)), os.path.normcase(real)]) != os.path.normcase(os.path.realpath(root)):
                continue  # enlace que sale de la carpeta: ni se muestra
            stat = item.stat()
        except (OSError, ValueError):
            continue
        entries.append({"nombre": item.name, "tipo": "carpeta" if item.is_dir() else "archivo",
                        "tamano": None if item.is_dir() else stat.st_size})
        if len(entries) >= MAX_LIST:
            break
    return {"carpeta": relative or ".", "total_mostrado": len(entries), "entradas": entries}


def read_file(root: str, relative: str) -> dict[str, Any]:
    path = resolve_inside(root, relative)
    if not path.is_file():
        raise _missing(root, relative, False)
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise LocalToolRefused(f"El archivo es muy grande ({size // 1024} KB); el maximo es {MAX_FILE_BYTES // 1024} KB")
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise LocalToolRefused("Es un archivo binario; solo se leen archivos de texto")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    return {"ruta": relative, "tamano": size, "recortado": len(text) > MAX_TEXT_CHARS, "texto": text[:MAX_TEXT_CHARS]}


# ------------------------------------------------------------------ web
def is_public_host(host: str) -> bool:
    """Todas las IPs a las que resuelve el host son publicas (ni loopback, ni privadas, ni link-local, ni reservadas)."""
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    addresses = {info[4][0].split("%")[0] for info in infos}
    return bool(addresses) and all(ipaddress.ip_address(address).is_global for address in addresses)


def check_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise LocalToolRefused("Solo direcciones http o https")
    if parsed.username or parsed.password:
        raise LocalToolRefused("No se aceptan direcciones con usuario o clave")
    if not is_public_host(parsed.hostname):
        raise LocalToolRefused("Direccion interna o privada: no se visita")
    return url


def _extract(html: str, url: str) -> str:
    import trafilatura

    text = trafilatura.extract(html, url=url, include_comments=False, include_tables=True) or ""
    return text.strip()


def fetch_page(url: str, use_browser: bool = False) -> dict[str, Any]:
    check_url(url)
    if use_browser and browser_available():
        html, final_url = _fetch_with_browser(url)
    else:
        html, final_url = _fetch_plain(url)
    text = _extract(html, final_url)
    if not text:
        raise LocalToolRefused("No se pudo extraer texto de la pagina" + ("" if use_browser else " (prueba con navegador=true)"))
    return {"url": final_url, "recortado": len(text) > MAX_PAGE_CHARS, "texto": text[:MAX_PAGE_CHARS]}


def _fetch_plain(url: str) -> tuple[str, str]:
    import requests

    session = requests.Session()  # sin cookies previas
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        check_url(current)
        response = session.get(current, timeout=15, allow_redirects=False, stream=True,
                               headers={"User-Agent": "Mozilla/5.0 (Jarvis lector)", "Accept-Language": "es-CL,es;q=0.9"})
        if response.is_redirect or response.status_code in {301, 302, 303, 307, 308}:
            current = urljoin(current, response.headers.get("Location", ""))
            response.close()
            continue
        if response.status_code >= 400:
            raise LocalToolRefused(f"La pagina respondio {response.status_code}")
        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type and "text" not in content_type:
            raise LocalToolRefused(f"No es una pagina de texto ({content_type or 'tipo desconocido'})")
        body = b""
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) > MAX_PAGE_BYTES:
                break
        response.close()
        return body.decode(response.encoding or "utf-8", errors="replace"), current
    raise LocalToolRefused("Demasiadas redirecciones")


def _fetch_with_browser(url: str) -> tuple[str, str]:
    from playwright.sync_api import sync_playwright

    blocked: list[str] = []

    def guard(route: Any) -> None:
        host = urlparse(route.request.url).hostname or ""
        if route.request.url.startswith(("http://", "https://")) and not is_public_host(host):
            blocked.append(host)
            route.abort()
        else:
            route.continue_()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(accept_downloads=False, java_script_enabled=True, locale="es-CL")  # perfil nuevo
            context.route("**/*", guard)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            page.wait_for_timeout(1500)
            check_url(page.url)
            return page.content(), page.url
        finally:
            browser.close()


def web_search(query: str, count: int = 5) -> dict[str, Any]:
    from ddgs import DDGS

    results = DDGS().text(query, region="cl-es", max_results=max(1, min(10, int(count))))
    return {"consulta": query, "resultados": [{"titulo": item.get("title"), "url": item.get("href"), "extracto": item.get("body")}
                                               for item in results or []]}


# ------------------------------------------------------------------ youtube
_VIDEO_ID = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')


def play_youtube(query: str, opener: Any = None, fetch: Any = None) -> dict[str, Any]:
    """Busca en YouTube y abre el primer video en el navegador del usuario. Solo arma direcciones de youtube.com:
    lo que llega es texto de busqueda, nunca una URL."""
    from urllib.parse import quote_plus

    text = re.sub(r"\s+", " ", query or "").strip()[:150]
    if len(text) < 2:
        raise LocalToolRefused("Indica que poner")
    search_url = "https://www.youtube.com/results?search_query=" + quote_plus(text)
    if fetch is None:
        import requests

        def fetch(url: str) -> str:
            response = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "es-CL,es;q=0.9"})
            response.raise_for_status()
            return response.text
    match = _VIDEO_ID.search(fetch(search_url))
    url = f"https://www.youtube.com/watch?v={match.group(1)}" if match else search_url
    if opener is None:
        import webbrowser

        opener = webbrowser.open
    opener(url)
    return {"busqueda": text, "abierto": url, "nota": "Se abrio el primer resultado en el navegador del PC." if match
            else "No encontre un video exacto; abri la busqueda de YouTube en el PC."}


# ------------------------------------------------------------------ despacho
def execute(config: dict[str, Any], tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool in {"local.web_search", "local.web_page"} and not config["web"]:
        raise LocalToolRefused("La web esta desactivada en este PC")
    if tool == "local.web_search":
        return web_search(str(args.get("consulta") or ""), int(args.get("cantidad") or 5))
    if tool == "local.web_page":
        return fetch_page(str(args.get("url") or ""), bool(args.get("navegador")))
    if tool == "local.youtube_play":
        if not config.get("youtube", True) or not config["web"]:
            raise LocalToolRefused("YouTube esta desactivado en este PC")
        return play_youtube(str(args.get("busqueda") or ""))
    if tool in {"local.list_files", "local.read_file"}:
        root = config["carpetas"].get(str(args.get("carpeta") or "").lower())
        if not root:
            raise LocalToolRefused("Carpeta no permitida en este PC")
        if tool == "local.list_files":
            return list_files(root, str(args.get("ruta") or ""))
        return read_file(root, str(args.get("ruta") or ""))
    raise LocalToolRefused(f"Herramienta desconocida: {tool}")
