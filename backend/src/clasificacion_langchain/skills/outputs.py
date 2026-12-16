"""Post-proceso de la salida del LLM segun `output.kind` del manifiesto.

`html_artifact`: el HTML generado se sanea aqui (sin scripts, iframes ni manejadores) y ademas se
sirve con CSP `sandbox` (ver api/routes/skills.py): dos barreras, porque el contenido lo escribe un LLM.
"""

from __future__ import annotations

import html
import re

ARTIFACT_CSP = (
    "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com data:; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors *"
)

_FENCE_RE = re.compile(r"```(?:html)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_DOC_RE = re.compile(r"(<!doctype html.*?</html\s*>)", re.IGNORECASE | re.DOTALL)
_BLOCKED_ELEMENTS_RE = re.compile(
    r"<\s*(script|iframe|object|embed|frame|frameset|applet|base|form|meta\s+http-equiv)\b[^>]*>(?:.*?<\s*/\s*\1\s*>)?",
    re.IGNORECASE | re.DOTALL,
)
_SELF_CLOSING_BLOCKED_RE = re.compile(r"<\s*/?\s*(script|iframe|object|embed|frame|frameset|applet|base)\b[^>]*>", re.IGNORECASE)
_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_JS_URL_RE = re.compile(r"(href|src|xlink:href|action|formaction)\s*=\s*([\"']?)\s*(javascript|vbscript|data:text/html)[^\"'>\s]*\2", re.IGNORECASE)
_EXTERNAL_LINK_RE = re.compile(r"<link\b(?![^>]*fonts\.googleapis\.com)[^>]*>", re.IGNORECASE)
_EXTERNAL_SRC_RE = re.compile(r"\s(src|xlink:href)\s*=\s*([\"'])\s*(?:https?:)?//[^\"']*\2", re.IGNORECASE)
# SVG2: <image>/<use>/<feImage> cargan recursos con href plano; los <a href> externos se dejan (solo navegan).
_RESOURCE_TAG_RE = re.compile(r"<\s*(image|use|feimage)\b[^>]*>", re.IGNORECASE)
_EXTERNAL_HREF_RE = re.compile(r"\s(href|xlink:href)\s*=\s*([\"'])\s*(?:https?:)?//[^\"']*\2", re.IGNORECASE)


class SkillOutputError(ValueError):
    pass


def extract_html_document(text: str) -> str:
    raw = (text or "").strip()
    fenced = _FENCE_RE.search(raw)
    if fenced and "<svg" in fenced.group(1).lower():
        raw = fenced.group(1).strip()
    match = _DOC_RE.search(raw)
    if match:
        return match.group(1)
    lower = raw.lower()
    if "<svg" in lower and "</svg>" in lower:
        start = lower.find("<svg")
        end = lower.rfind("</svg>") + len("</svg>")
        return f"<!doctype html>\n<html lang=\"es\"><head><meta charset=\"utf-8\"></head><body>{raw[start:end]}</body></html>"
    raise SkillOutputError("El modelo no devolvio un documento HTML con SVG")


def sanitize_html(document: str) -> str:
    cleaned = _BLOCKED_ELEMENTS_RE.sub("", document)
    cleaned = _SELF_CLOSING_BLOCKED_RE.sub("", cleaned)
    cleaned = _EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _JS_URL_RE.sub(r'\1=""', cleaned)
    cleaned = _EXTERNAL_LINK_RE.sub("", cleaned)
    cleaned = _EXTERNAL_SRC_RE.sub("", cleaned)
    cleaned = _RESOURCE_TAG_RE.sub(lambda match: _EXTERNAL_HREF_RE.sub("", match.group(0)), cleaned)
    return cleaned


def finalize_html_artifact(text: str, *, max_bytes: int) -> bytes:
    document = sanitize_html(extract_html_document(text))
    if "<svg" not in document.lower():
        raise SkillOutputError("El documento generado no contiene un SVG")
    data = document.encode("utf-8")
    if len(data) > max_bytes:
        raise SkillOutputError(f"El documento generado excede el limite ({len(data)} > {max_bytes} bytes)")
    return data


# ------------------------------------------------------------ paginas de estado
_STATUS_STYLE = (
    "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f5f5f5;color:#2d3142;"
    "font-family:system-ui,-apple-system,Segoe UI,sans-serif}"
    "main{max-width:420px;padding:32px;text-align:center}h1{font-size:20px;margin:0 0 8px}p{margin:0;color:#4f5d75;line-height:1.5}"
    ".dot{width:10px;height:10px;border-radius:50%;background:#bf4520;display:inline-block;margin-bottom:16px}"
    "@media (prefers-color-scheme:dark){body{background:#2d3142;color:#f5f5f5}p{color:#bfc0c0}}"
)


def pending_page(title: str, refresh_seconds: int = 5) -> str:
    safe = html.escape(title)
    return (
        f"<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<meta http-equiv=\"refresh\" content=\"{int(refresh_seconds)}\"><title>Generando · {safe}</title><style>{_STATUS_STYLE}</style></head>"
        f"<body><main><span class=\"dot\"></span><h1>Generando «{safe}»</h1>"
        "<p>El diagrama se está dibujando; suele tardar alrededor de un minuto. Esta página se actualiza sola.</p></main></body></html>"
    )


def failed_page(title: str) -> str:
    safe = html.escape(title)
    return (
        f"<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>No disponible · {safe}</title><style>{_STATUS_STYLE}</style></head>"
        f"<body><main><h1>No se pudo generar «{safe}»</h1>"
        "<p>Pídele al asistente que lo intente de nuevo, quizá con una descripción más acotada.</p></main></body></html>"
    )
