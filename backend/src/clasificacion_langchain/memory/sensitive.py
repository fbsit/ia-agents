"""
Politica de datos sensibles (fase 21). Red de seguridad deterministica bajo la
extraccion del LLM: aunque el modelo proponga guardar algo sensible, aqui se
descarta (categorias especiales) o se enmascara (identificadores sueltos).
"""

from __future__ import annotations

import re
import unicodedata

from .config import NEVER_STORE


def fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch)).lower()


_CATEGORY_WORDS: dict[str, tuple[str, ...]] = {
    "salud": (
        "diagnostic", "enfermedad", "enfermo", "depresion", "ansiedad", "cancer", "diabetes", "vih", "sida", "embarazada", "embarazo",
        "medicamento", "tratamiento medico", "terapia", "psiquiatr", "psicolog", "cirugia", "discapacidad", "hipertension", "epilepsia",
        "alergia a", "licencia medica", "quimioterapia",
    ),
    "religion": ("catolic", "evangelic", "musulman", "judio", "judia", "ateo", "atea", "religion", "budista", "testigo de jehova", "mormon"),
    "politica": (
        "partido politico", "voto por", "vote por", "votare por", "militante", "comunista", "socialista", "republicano", "izquierda politica",
        "derecha politica", "afiliado al partido", "ideologia politica",
    ),
    "orientacion_sexual": ("gay", "lesbiana", "bisexual", "homosexual", "heterosexual", "orientacion sexual", "transgenero", "queer"),
}

_CREDENTIAL = re.compile(
    r"(contrase(n|ñ)a|password|passwd|clave( secreta| de acceso)?|\bpin\b|token|api[ _-]?key|secret)(?:\s+\w+){0,5}\s*(es|era|:|=)\s*\S+"
    r"|\b(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|xox[bap]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})",
    re.IGNORECASE,
)
_RUT = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b")
_PASSPORT = re.compile(r"\b(pasaporte|dni|cedula|c[eé]dula de identidad|rut)\s*(n(°|º|ro\.?|umero)?)?\s*:?\s*[A-Z0-9.\-]{6,}\b", re.IGNORECASE)
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_ACCOUNT = re.compile(r"\b(cuenta( corriente| vista| rut| de ahorro)?|cta\.?)\s*(n(°|º|ro\.?|umero)?)?\s*:?\s*\d[\d-]{5,}\b", re.IGNORECASE)
MASK = "[dato omitido]"
_ID_WORDS = {"rut", "del", "los", "las", "usuario", "usuaria", "numero", "cuenta", "corriente", "vista", "tarjeta", "pasaporte", "dni", "cedula",
             "identidad", "banco", "bancaria", "credito", "debito", "documento", "nro", "suyo", "suya", "tiene", "registrado", "registrada"}


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def detect(text: str) -> set[str]:
    """Categorias sensibles presentes en el texto."""
    found: set[str] = set()
    folded = fold(text)
    for category, words in _CATEGORY_WORDS.items():
        if any(re.search(r"\b" + re.escape(word), folded) for word in words):
            found.add(category)
    if _CREDENTIAL.search(text or ""):
        found.add("credenciales")
    if _RUT.search(text or "") or _PASSPORT.search(text or ""):
        found.add("documentos_identidad")
    for match in _CARD.finditer(text or ""):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            found.add("cuentas_financieras")
    if _ACCOUNT.search(text or ""):
        found.add("cuentas_financieras")
    return found


def redact(text: str) -> str:
    text = _CREDENTIAL.sub(MASK, text or "")
    text = _RUT.sub(MASK, text)
    text = _PASSPORT.sub(MASK, text)
    text = _ACCOUNT.sub(MASK, text)

    def card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return MASK if 13 <= len(digits) <= 19 and _luhn(digits) else match.group(0)

    return _CARD.sub(card, text)


def apply_policy(content: str, quote: str, declared: str | None, allowed: list[str]) -> tuple[str | None, str, str | None]:
    """
    Devuelve (contenido o None si se descarta, cita enmascarada, motivo).
    Categorias especiales: se descartan salvo que el agente las habilite. Credenciales:
    siempre se descartan. Identificadores sueltos en un hecho permitido: se enmascaran.
    """
    categories = detect(content) | detect(quote)
    if declared:
        categories.add(declared)
    blocked = sorted(category for category in categories if category in NEVER_STORE or category not in set(allowed))
    if "credenciales" in categories:
        return None, "", "credenciales"
    special = [category for category in blocked if category in _CATEGORY_WORDS]
    if special:
        return None, "", special[0]
    if blocked:  # identificadores (RUT, cuentas): se enmascaran; si el hecho era solo el identificador, se descarta
        masked = redact(content)
        rest = set(re.findall(r"[a-z]{3,}", fold(masked.replace(MASK, " ")))) - _ID_WORDS
        if MASK not in masked or not rest:
            return None, "", blocked[0]
        return masked, redact(quote), None
    return content, quote, None
