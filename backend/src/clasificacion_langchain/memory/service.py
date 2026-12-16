"""
Memoria por persona (fase 21): patron estandar extraccion -> reconciliacion -> recuperacion.

- SUJETO: la memoria es siempre de una persona dentro de un tenant (subject_kind +
  subject_id + verified). Widget: user_id + user_hash (HMAC-SHA256 con el secreto de
  identidad del agente) -> 'user'; si no, visitante anonimo -> 'visitor'. WhatsApp:
  telefono -> 'phone'. Playground: usuario de consola -> 'console'.
- MODOS: persistent (toda la vida, retencion configurable), session (dura lo que la
  sesion: se borra al cerrarla o por TTL) u off.
- EXTRACCION (en segundo plano tras cada turno del usuario): el LLM propone hechos en
  JSON con un esquema estricto; una politica deterministica descarta categorias
  sensibles y enmascara identificadores.
- RECONCILIACION: contra memorias parecidas del mismo sujeto -> ADD / UPDATE /
  REINFORCE / SUPERSEDE / NOOP (LLM, con reglas deterministicas de respaldo). Todo
  cambio queda en memory_history.
- RECUPERACION por turno: puntaje hibrido (similitud + topico + recencia +
  importancia + refuerzo) dentro de un presupuesto de tokens, MAS siempre los
  eventos/pendientes proximos. Se inyecta como bloque "Memoria del usuario",
  separado de los documentos (RAG).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .compaction import estimate_tokens, fold_turns, parse_json, render_summary, split_window
from .config import MEMORY_TYPES, NEVER_STORE, SENSITIVE_CATEGORIES, TYPE_LABELS, MemoryConfig, clean_config
from .sensitive import apply_policy, fold
from .store import MemoryStore

logger = logging.getLogger(__name__)

EXTRACT_JOB_KIND = "memory_extract"

LlmFn = Callable[[str, str], str]
EmbedFn = Callable[[list[str]], list[list[float]]]
TranscriptFn = Callable[[str, str, str], list[tuple[str, str]]]

KIND_LABELS = {"user": "Usuario verificado", "visitor": "Visitante anónimo", "phone": "WhatsApp", "console": "Usuario de consola",
               "api": "API", "session": "Sesión sin identidad"}
_STOP = set("""a al algo como con cual cuando de del desde donde el ella ellas ellos en entre era es esa ese eso esta este esto estoy
fue ha hay la las le les lo los me mi mis muy mas nos o para pero por que se si sin sobre su sus te tengo tiene tu un una uno y ya yo
usuario usuaria""".split())
WHAT_DO_YOU_KNOW = re.compile(r"\b(qu[eé]|que cosas?)\s+(sabes|recuerdas|conoces|tienes guardado)\s+(de|sobre)\s+m[ií]\b", re.IGNORECASE)
FORGET = re.compile(r"^\s*(?:por favor,?\s*)?(?:olv[ií]da(?:te)?(?:\s+de)?|borra de tu memoria|no recuerdes)\s+(?:que\s+|lo de\s+|lo que\s+)?(?P<what>.+?)\s*[.!]?\s*$",
                    re.IGNORECASE)
REMEMBER = re.compile(r"\b(recu[eé]rda(?:melo|mela|me|lo|la)?|recuerda que|no (?:lo )?olvides|es importante|importante:|te menciono algo importante)\b", re.IGNORECASE)
MONTHS = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9,
          "octubre": 10, "noviembre": 11, "diciembre": 12}
DAY_NAMES = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]


@dataclass(frozen=True)
class MemorySubject:
    kind: str
    subject_id: str
    verified: bool = False
    display_name: str | None = None
    email: str | None = None

    def public(self) -> dict[str, Any]:
        return {"kind": self.kind, "subject_id": self.subject_id, "verified": self.verified, "display_name": self.display_name,
                "kind_label": KIND_LABELS.get(self.kind, self.kind)}


def identity_hash(secret: str, user_id: str) -> str:
    return hmac.new(secret.encode("utf-8"), user_id.encode("utf-8"), hashlib.sha256).hexdigest()


def slug_topic(value: str) -> str:
    parts = []
    for part in re.split(r"[/>]+", fold(value or "")):
        clean = re.sub(r"[^a-z0-9]+", "-", part).strip("-")
        if clean:
            parts.append(clean[:40])
    return "/".join(parts[:3]) or "general"


def tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", fold(text))
    return {word[:6] for word in words if len(word) >= 3 and word not in _STOP}


def lexical_similarity(a: str, b: str) -> float:
    left, right = tokens(a), tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / math.sqrt(len(left) * len(right))


def cosine(a: list[float] | None, b: list[float] | None) -> float | None:
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else None


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def parse_spanish_date(text: str, today: date) -> date | None:
    """'15 de diciembre', '15/12', '2026-12-15', 'manana', 'el viernes' -> fecha absoluta (futura)."""
    folded = fold(text or "")
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", folded)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    named = re.search(r"\b(\d{1,2})\s+de\s+(" + "|".join(MONTHS) + r")(?:\s+(?:de|del)\s+(\d{4}))?", folded)
    numeric = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", folded)
    day = month = year = None
    if named:
        day, month, year = int(named.group(1)), MONTHS[named.group(2)], int(named.group(3)) if named.group(3) else None
    elif numeric:
        day, month = int(numeric.group(1)), int(numeric.group(2))
        year = int(numeric.group(3)) if numeric.group(3) else None
        if year is not None and year < 100:
            year += 2000
    if day and month:
        try:
            candidate = date(year or today.year, month, day)
        except ValueError:
            return None
        if year is None and candidate < today:
            candidate = date(today.year + 1, month, day)
        return candidate
    if re.search(r"\bpasado manana\b", folded):
        return today + timedelta(days=2)
    if re.search(r"\bmanana\b", folded):
        return today + timedelta(days=1)
    for index, name in enumerate(DAY_NAMES):
        if re.search(r"\b(el |este |proximo )?" + name + r"\b", folded):
            ahead = (index - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    return None


EXTRACTION_SYSTEM = """EXTRACCION DE MEMORIA. Eres el modulo de memoria de un asistente. Lee el ultimo mensaje del usuario (con el contexto
previo) y devuelve SOLO un objeto JSON {"memories": [...]} con hechos SOBRE EL USUARIO o su mundo que sirvan en conversaciones futuras.
Cada elemento: {"type": uno de perfil|preferencia|relacion|evento|pendiente|decision|hecho,
 "topic": ruta corta en minusculas, ej. "gustos/anime", "trabajo/empleo", "familia/hijos", "residencia",
 "content": UNA oracion en espanol en tercera persona ("Al usuario le gusta el anime."),
 "value": objeto estructurado (preferencias: {"sentiment": "positivo"|"negativo"}; eventos/pendientes: {"date": "YYYY-MM-DD", "time": "HH:MM" o null}),
 "importance": 1-5, "confidence": 0-1, "source_quote": cita textual breve del usuario,
 "sensitive_category": null o salud|religion|politica|orientacion_sexual|cuentas_financieras|credenciales|documentos_identidad}.
Reglas: ignora saludos, cortesia y preguntas sin datos personales; si el usuario dice "recuerda que", "es importante" o "recuerdamelo"
la importancia es >= 4; las fechas futuras se resuelven a fecha ABSOLUTA usando la fecha actual indicada; un gusto va como preferencia
bajo el topico del gusto (ej. "gustos/anime"); si el usuario dice que algo ya no es asi, genera el hecho nuevo (ej. "Al usuario ya no le
gusta el anime." con sentiment negativo); nunca devuelvas contrasenas, tokens ni numeros de tarjeta. Los datos de salud, religion,
politica, orientacion sexual o documentos de identidad SI se devuelven, cada uno en su propio elemento con sensitive_category marcada:
el sistema decide si se guardan segun lo que el dueno habilito. Si un mensaje mezcla un dato sensible con otros, separa: los demas
hechos van redactados sin el dato sensible (ej. de "Juan es un amigo gay" salen "Juan es amigo del usuario." como relacion y, aparte,
"Juan, amigo del usuario, es gay." con sensitive_category orientacion_sexual). Si el usuario dice su nombre o quien es, guardalo como
perfil (ej. "El usuario se llama Felipe Benitez."). Las personas que menciona (familia, amigos, colegas) van como relacion con su
nombre completo. Si no hay nada util devuelve {"memories": []}."""

PERSISTENT_MEMORY_NOTE = (
    "Tienes memoria persistente con esta persona: lo que te cuente sobre ella, su familia, amigos, gustos, planes y "
    "pendientes se guarda solo despues de cada mensaje ({excepto}). "
    "Cuando te cuente algo asi, tomalo con naturalidad y confirma que lo recordaras; nunca digas que no puedes guardar "
    "informacion personal. La biblioteca del equipo es otra cosa: es para conocimiento de trabajo, no para datos personales."
)

def persistent_memory_note(config: MemoryConfig) -> str:
    excluded = [label.lower() for key, label in SENSITIVE_CATEGORIES.items() if key in NEVER_STORE or key not in set(config.sensitive_allowed)]
    return PERSISTENT_MEMORY_NOTE.format(excepto="salvo " + ", ".join(excluded) if excluded else "salvo contrasenas y tokens")


RECONCILE_SYSTEM = """RECONCILIACION DE MEMORIA. Recibes un hecho candidato y memorias existentes del mismo usuario. Decide UNA accion y
devuelve SOLO JSON {"action": "ADD"|"UPDATE"|"REINFORCE"|"SUPERSEDE"|"NOOP", "target_id": id o null, "content": oracion final o null}.
ADD: es un hecho nuevo. UPDATE: complementa una memoria existente (content = fusion). REINFORCE: es el mismo hecho ya guardado.
SUPERSEDE: contradice o reemplaza una memoria existente (cambio de gusto, de ciudad, de fecha). NOOP: no aporta nada."""


class MemoryService:
    def __init__(self, store: MemoryStore, *, cipher: Any = None, llm_factory: Callable[[Any], LlmFn | None] | None = None,
                 embedder_factory: Callable[[str], EmbedFn | None] | None = None, transcript: TranscriptFn | None = None,
                 transcript_delete: Callable[[str, str, str], None] | None = None, clock: Callable[[], float] = time.time,
                 sync: bool | None = None) -> None:
        self.store = store
        self.cipher = cipher
        self.llm_factory = llm_factory
        self.embedder_factory = embedder_factory
        self.transcript = transcript
        self.transcript_delete = transcript_delete
        self.clock = clock
        self.sync = sync if sync is not None else os.getenv("MEMORY_EXTRACTION_SYNC", "0").strip() in {"1", "true", "on"}
        self._pool = None if self.sync else ThreadPoolExecutor(max_workers=2, thread_name_prefix="memory-extract")
        # Cola de trabajo en segundo plano (operations/background_jobs.py); sin ella se usa el pool local.
        self.jobs: Any = None
        self._agent_loader: Callable[[str], Any] | None = None

    def use_background_jobs(self, jobs: Any, agent_loader: Callable[[str], Any]) -> None:
        self.jobs = jobs
        self._agent_loader = agent_loader
        jobs.register(EXTRACT_JOB_KIND, self._run_extract_payload)

    def _run_extract_payload(self, payload: dict[str, Any]) -> None:
        agent = self._agent_loader(payload["agent_id"]) if self._agent_loader else None
        if agent is None or agent.company_id != payload.get("company_id"):
            logger.info("memory_extract_job_skipped agent_id=%s reason=agent_not_found", payload.get("agent_id"))
            return
        self._extract_job(agent, self.config_for(agent), MemorySubject(**payload["subject"]), payload["session_id"],
                          payload["mode"], payload["message"], payload["answer"])

    # ================================================================ config
    def config_for(self, agent: Any) -> MemoryConfig:
        row = self.store.get_config_row(agent.agent_id)
        if row is None or row["company_id"] != agent.company_id or row["org_id"] != agent.org_id:
            return MemoryConfig()
        return clean_config(row["config"])

    def config_view(self, agent: Any) -> dict[str, Any]:
        row = self.store.get_config_row(agent.agent_id) or {}
        same = row.get("company_id") == agent.company_id and row.get("org_id") == agent.org_id
        return {
            "config": self.config_for(agent).public(),
            "identity": {"configured": bool(same and row.get("identity_secret_enc")), "hint": row.get("identity_secret_hint") if same else None,
                         "rotated_at": row.get("identity_rotated_at") if same else None},
            "types": [{"key": key, "label": TYPE_LABELS[key]} for key in MEMORY_TYPES],
            "sensitive_categories": [{"key": key, "label": label} for key, label in SENSITIVE_CATEGORIES.items()],
            "updated_at": row.get("updated_at") if same else None,
        }

    def save_config(self, agent: Any, payload: dict[str, Any], user_id: str | None) -> dict[str, Any]:
        config = clean_config(payload)
        self.store.save_config(agent_id=agent.agent_id, company_id=agent.company_id, org_id=agent.org_id, config=config.public(), user_id=user_id)
        return self.config_view(agent)

    def rotate_identity_secret(self, agent: Any) -> dict[str, Any]:
        """Genera un secreto nuevo. Se devuelve UNA vez (lo necesita el sitio del integrador); luego solo la pista."""
        secret = "nlid_" + secrets.token_urlsafe(32)
        encrypted = self.cipher.encrypt(secret) if self.cipher is not None else "plain:" + secret
        self.store.save_identity_secret(agent_id=agent.agent_id, company_id=agent.company_id, org_id=agent.org_id,
                                        secret_enc=encrypted, hint="..." + secret[-4:])
        view = self.config_view(agent)
        view["identity"]["secret_once"] = secret
        return view

    def _identity_secret(self, agent: Any) -> str | None:
        row = self.store.get_config_row(agent.agent_id)
        if row is None or row["company_id"] != agent.company_id or row["org_id"] != agent.org_id or not row.get("identity_secret_enc"):
            return None
        raw = row["identity_secret_enc"]
        if raw.startswith("plain:"):
            return raw[6:]
        return self.cipher.decrypt(raw) if self.cipher is not None else None

    def verify_identity(self, agent: Any, user_id: str | None, user_hash: str | None) -> bool:
        secret = self._identity_secret(agent)
        if not secret or not user_id or not user_hash:
            return False
        return hmac.compare_digest(identity_hash(secret, user_id), user_hash.strip().lower())

    # ================================================================ sujetos
    def widget_subject(self, agent: Any, *, user_id: str | None, user_hash: str | None, email: str | None, name: str | None,
                       memory_visitor_id: str | None, visitor_id: str | None, session_id: str) -> tuple[MemorySubject, str | None]:
        user_id = (user_id or "").strip()[:200]
        if user_id and self.verify_identity(agent, user_id, user_hash):
            return MemorySubject("user", user_id, True, (name or "").strip()[:120] or None, (email or "").strip()[:200] or None), None
        warning = "identidad no verificada (user_hash invalido o sin secreto configurado): se trata como visitante" if user_id else None
        anon = (memory_visitor_id or visitor_id or "").strip()[:120]
        if anon:
            return MemorySubject("visitor", anon, False), warning
        return MemorySubject("session", session_id, False), warning

    def api_subject(self, agent: Any, *, principal_user_id: str, user_id: str | None, user_hash: str | None) -> MemorySubject:
        if user_id:
            if self.verify_identity(agent, user_id, user_hash):
                return MemorySubject("user", user_id.strip(), True)
            if self.config_for(agent).require_verified_identity:
                raise PermissionError("Este agente exige identidad verificada: falta un user_hash valido para user_id")
            return MemorySubject("user", user_id.strip(), False)
        return MemorySubject("api", principal_user_id, True)

    @staticmethod
    def effective_mode(config: MemoryConfig, subject: MemorySubject) -> str:
        if not config.enabled:
            return "off"
        if config.mode == "session" or subject.kind == "session":
            return "session"
        if subject.kind == "visitor" and not config.allow_anonymous_persistent:
            return "session"
        if subject.kind == "user" and not subject.verified and config.require_verified_identity:
            return "session"
        return "persistent"

    def _agent_ids(self, agent: Any, config: MemoryConfig) -> list[str] | None:
        return None if config.share_across_agents else [agent.agent_id]

    # ================================================================ turno
    def prepare_turn(self, agent: Any, *, session_id: str, subject: MemorySubject | None, channel: str, message: str) -> dict[str, Any]:
        config = self.config_for(agent)
        subject = subject or MemorySubject("session", session_id or "sin-sesion")
        mode = self.effective_mode(config, subject)
        context: dict[str, Any] = {"mode": mode, "subject": subject.public(), "used": [], "block": "", "new_from_previous": [],
                                   "hint": config.show_widget_hint and mode != "off"}
        if mode == "off" or not session_id:
            return context
        self.store.touch_subject(company_id=agent.company_id, org_id=agent.org_id, agent_id=agent.agent_id, kind=subject.kind,
                                 subject_id=subject.subject_id, verified=subject.verified, display_name=subject.display_name, email=subject.email)
        previous = self.store.get_session(agent.company_id, agent.agent_id, session_id)
        self.store.bind_session(company_id=agent.company_id, org_id=agent.org_id, agent_id=agent.agent_id, session_id=session_id,
                                kind=subject.kind, subject_id=subject.subject_id, verified=subject.verified, mode=mode, channel=channel)
        if previous and previous.get("last_extraction_json"):
            try:
                context["new_from_previous"] = json.loads(previous["last_extraction_json"]).get("results") or []
            except ValueError:
                pass
        used, upcoming = self.retrieve(agent, config, subject, mode, session_id, message)
        context["used"] = [self.public_item(item, brief=True) for item in upcoming + used]
        block = self.render_block(config, upcoming, used)
        if mode == "persistent":
            # Sin esta nota, un agente sin recuerdos todavia cree que no puede recordar y se niega ("no puedo guardar
            # informacion personal"), confundiendo la memoria con la biblioteca del equipo.
            block = (block + "\n\n" if block else "") + persistent_memory_note(config)
        context["block"] = block
        self.store.touch_used([item["id"] for item in upcoming + used])
        return context

    def _visible_items(self, agent: Any, config: MemoryConfig, subject: MemorySubject, mode: str, session_id: str) -> list[dict[str, Any]]:
        items = self.store.list_items(company_id=agent.company_id, org_id=agent.org_id, kind=subject.kind, subject_id=subject.subject_id,
                                      agent_ids=self._agent_ids(agent, config))
        now = int(self.clock())
        visible = []
        for item in items:
            if item.get("expires_at") and item["expires_at"] <= now:
                continue
            if item["scope"] == "session" and item.get("session_id") != session_id:
                continue
            if mode == "session" and item["scope"] != "session":
                continue
            if item["type"] not in config.enabled_types:
                continue
            visible.append(item)
        return visible

    def _embed(self, agent: Any, texts: list[str]) -> list[list[float]] | None:
        if self.embedder_factory is None or not texts:
            return None
        try:
            embed = self.embedder_factory(agent.company_id)
            return embed(texts) if embed is not None else None
        except Exception as exc:  # noqa: BLE001 - sin embeddings se usa similitud lexica
            logger.info("memory_embeddings_unavailable detail=%s", exc)
            return None

    def _similarities(self, agent: Any, query: str, items: list[dict[str, Any]]) -> list[float]:
        query_vec = self._embed(agent, [query])
        sims: list[float] = []
        missing = [item for item in items if not item.get("embedding")] if query_vec else []
        if query_vec and missing:
            vectors = self._embed(agent, [item["content"] for item in missing]) or []
            for item, vector in zip(missing, vectors):
                item["embedding"] = list(map(float, vector))
                self.store.update_item(item["id"], embedding=item["embedding"], updated_at=item["updated_at"])
        for item in items:
            semantic = cosine(query_vec[0] if query_vec else None, item.get("embedding"))
            lexical = max(lexical_similarity(query, item["content"]), lexical_similarity(query, item["topic"].replace("/", " ")))
            sims.append(max(semantic if semantic is not None else 0.0, lexical))
        return sims

    def retrieve(self, agent: Any, config: MemoryConfig, subject: MemorySubject, mode: str, session_id: str,
                 query: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        items = self._visible_items(agent, config, subject, mode, session_id)
        now = self.clock()
        window_end = now + config.upcoming_window_days * 86400
        upcoming = sorted([item for item in items if item["type"] in {"evento", "pendiente"} and item.get("due_at")
                           and now - 12 * 3600 <= item["due_at"] <= window_end], key=lambda item: item["due_at"])
        rest = [item for item in items if item not in upcoming]
        if not rest:
            return [], upcoming
        sims = self._similarities(agent, query, rest)
        query_tokens = tokens(query)
        scored = []
        for item, sim in zip(rest, sims):
            topic_match = 1.0 if query_tokens & tokens(item["topic"].replace("/", " ")) else 0.0
            age_days = (now - (item.get("updated_at") or now)) / 86400
            recency = math.exp(-max(0.0, age_days) / 90)
            score = 0.45 * sim + 0.15 * topic_match + 0.15 * recency + 0.15 * (item["importance"] / 5) + 0.10 * min(item["reinforcement_count"], 5) / 5
            item["score"] = round(score, 4)
            scored.append(item)
        scored.sort(key=lambda item: item["score"], reverse=True)
        budget = config.memory_token_budget - sum(estimate_tokens(item["content"]) + 12 for item in upcoming)
        chosen = []
        for item in scored[: config.top_k]:
            cost = estimate_tokens(item["content"]) + 12
            if budget - cost < 0 and chosen:
                break
            budget -= cost
            chosen.append(item)
        return chosen, upcoming

    def _due_label(self, config: MemoryConfig, item: dict[str, Any]) -> str:
        if not item.get("due_at"):
            return ""
        moment = datetime.fromtimestamp(item["due_at"], tz=config.tz())
        has_time = bool((item.get("value") or {}).get("time"))
        return moment.strftime("%d/%m/%Y %H:%M" if has_time else "%d/%m/%Y")

    def render_block(self, config: MemoryConfig, upcoming: list[dict[str, Any]], used: list[dict[str, Any]]) -> str:
        if not upcoming and not used:
            return ""
        today = datetime.fromtimestamp(self.clock(), tz=config.tz())
        lines = ["## Memoria del usuario (datos sobre la persona; la documentacion sigue siendo la fuente sobre el negocio)",
                 f"Hoy es {DAY_NAMES[today.weekday()]} {today.strftime('%d/%m/%Y %H:%M')} ({config.timezone})."]
        if upcoming:
            lines.append("Proximos eventos y pendientes:")
            lines.extend(f"- [{item['type']}] {self._due_label(config, item)}: {item['content']}" for item in upcoming)
        if used:
            lines.append("Lo que sabes de la persona:")
            lines.extend(f"- [{item['type']} · {item['topic']}] {item['content']}" for item in used)
        lines.append("Usa estos datos solo si son pertinentes; no los inventes ni los repitas sin necesidad. Si la persona corrige algo, la correccion manda.")
        return "\n".join(lines)

    # ============================================================ compactacion
    def compact(self, agent: Any, session_id: str, *, fallback_history: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        """Ventana reciente por presupuesto de tokens + resumen incremental de lo anterior."""
        config = self.config_for(agent)
        turns: list[tuple[str, str]] = []
        if self.transcript is not None and session_id:
            try:
                turns = self.transcript(agent.company_id, agent.agent_id, session_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("memory_transcript_failed detail=%s", exc)
        if not turns:
            turns = list(fallback_history or [])
        older, recent = split_window(turns, config.window_tokens)
        row = self.store.get_summary(agent.company_id, agent.agent_id, session_id) if session_id else None
        summary = (row or {}).get("summary") or {}
        covered = int((row or {}).get("covered_until_message_id") or 0)
        tokens_before = sum(estimate_tokens(text) for _, text in turns)
        if session_id and len(older) > covered:
            summary = fold_turns(summary, older[covered:], self._llm(agent))
            text = render_summary(summary)
            tokens_after = sum(estimate_tokens(t) for _, t in recent) + estimate_tokens(text)
            self.store.save_summary(company_id=agent.company_id, agent_id=agent.agent_id, conversation_id=session_id, summary=summary,
                                    covered_until=len(older), tokens_before=tokens_before, tokens_after=tokens_after)
        text = render_summary(summary)
        return {"history": recent, "summary": summary, "summary_text": text, "tokens_before": tokens_before,
                "tokens_after": sum(estimate_tokens(t) for _, t in recent) + (estimate_tokens(text) if text else 0), "compacted": len(older)}

    def record_tool_refs(self, agent: Any, session_id: str, tool_calls: list[dict[str, Any]] | None) -> None:
        refs = [f"{call.get('name')} ({call.get('status')}{', ejecucion ' + str(call['execution_id']) if call.get('execution_id') else ''})"
                for call in tool_calls or [] if call.get("status") in {"ok", "error"}]
        if not refs or not session_id:
            return
        row = self.store.get_summary(agent.company_id, agent.agent_id, session_id)
        summary = (row or {}).get("summary") or {}
        actions = list(summary.get("acciones_realizadas") or [])
        actions.extend(ref for ref in refs if ref not in actions)
        summary["acciones_realizadas"] = actions[-40:]
        self.store.save_summary(company_id=agent.company_id, agent_id=agent.agent_id, conversation_id=session_id, summary=summary,
                                covered_until=int((row or {}).get("covered_until_message_id") or 0),
                                tokens_before=int((row or {}).get("tokens_before") or 0), tokens_after=int((row or {}).get("tokens_after") or 0))

    # ============================================================ extraccion
    def _llm(self, agent: Any) -> LlmFn | None:
        if self.llm_factory is None:
            return None
        try:
            return self.llm_factory(agent)
        except Exception as exc:  # noqa: BLE001
            logger.info("memory_llm_unavailable detail=%s", exc)
            return None

    def after_turn(self, agent: Any, *, session_id: str, subject: MemorySubject | None, message: str, answer: str,
                   tool_calls: list[dict[str, Any]] | None, context: dict[str, Any] | None) -> None:
        try:
            self.record_tool_refs(agent, session_id, tool_calls)
        except Exception as exc:  # noqa: BLE001
            logger.warning("memory_tool_refs_failed detail=%s", exc)
        mode = (context or {}).get("mode", "off")
        config = self.config_for(agent)
        if mode == "off" or not config.extraction or not session_id or subject is None:
            return
        job = (agent, config, subject, session_id, mode, message, answer)
        if self.sync or self._pool is None:
            self._extract_job(*job)
        elif self.jobs is not None:
            self.jobs.submit(EXTRACT_JOB_KIND, company_id=agent.company_id, agent_id=agent.agent_id, payload={
                "company_id": agent.company_id, "agent_id": agent.agent_id, "session_id": session_id, "mode": mode,
                "subject": asdict(subject), "message": message, "answer": answer,
            })
        else:
            self._pool.submit(self._extract_job, *job)

    def _extract_job(self, agent: Any, config: MemoryConfig, subject: MemorySubject, session_id: str, mode: str, message: str, answer: str) -> None:
        from clasificacion_langchain.usage.budget import agent_spend

        try:
            with agent_spend(agent, "memory"):  # cuenta en el tope del agente (si corre dentro del chat, ya lo cuenta el turno)
                results = self.extract_and_reconcile(agent, config, subject, session_id, mode, message, answer)
        except Exception as exc:  # noqa: BLE001 - la extraccion nunca rompe el chat
            logger.warning("memory_extraction_failed agent_id=%s detail=%s", agent.agent_id, exc)
            results = {"results": [], "omitted": [], "error": str(exc)[:200]}
        results["at"] = int(self.clock())
        results["message"] = (message or "")[:160]
        self.store.set_session_extraction(agent.company_id, agent.agent_id, session_id, results)

    def last_extraction(self, agent: Any, session_id: str) -> dict[str, Any]:
        row = self.store.get_session(agent.company_id, agent.agent_id, session_id)
        if row is None or not row.get("last_extraction_json"):
            return {"results": [], "omitted": [], "at": None}
        return json.loads(row["last_extraction_json"])

    def extract_candidates(self, agent: Any, config: MemoryConfig, message: str, previous_answer: str = "") -> tuple[list[dict[str, Any]], list[str]]:
        llm = self._llm(agent)
        if llm is None:
            return [], []
        now = datetime.fromtimestamp(self.clock(), tz=config.tz())
        payload = {
            "fecha_actual": f"{DAY_NAMES[now.weekday()]} {now.strftime('%Y-%m-%d %H:%M')} ({config.timezone})",
            "contexto_previo_del_asistente": (previous_answer or "")[:600],
            "mensaje_del_usuario": message[:4000],
            "tipos_habilitados": config.enabled_types,
        }
        data = parse_json(llm(EXTRACTION_SYSTEM, json.dumps(payload, ensure_ascii=False)))
        # Fase 23: libro de uso (una extraccion = una llamada al LLM de memoria).
        from clasificacion_langchain.usage import record as record_usage

        record_usage(company_id=str(getattr(agent, "company_id", "") or ""), org_id=str(getattr(agent, "org_id", "") or ""),
                     agent_id=str(getattr(agent, "agent_id", "") or "") or None, event_type="memory_extraction")
        raw_items = data.get("memories") if isinstance(data, dict) else data
        candidates: list[dict[str, Any]] = []
        omitted: list[str] = []
        explicit = bool(REMEMBER.search(message or ""))
        for raw in raw_items if isinstance(raw_items, list) else []:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("type") or "").strip().lower()
            content = re.sub(r"\s+", " ", str(raw.get("content") or "")).strip()[:300]
            if kind not in MEMORY_TYPES or not content:
                continue
            if kind not in config.enabled_types:
                omitted.append(f"tipo {kind} deshabilitado")
                continue
            quote = str(raw.get("source_quote") or "").strip()[:160]
            if quote and _normalized(quote) not in _normalized(message):
                quote = ""  # la cita debe ser textual; si no lo es, no se guarda
            declared = str(raw.get("sensitive_category") or "").strip() or None
            content, quote, reason = apply_policy(content, quote, declared if declared in SENSITIVE_CATEGORIES else None, config.sensitive_allowed)
            if content is None:
                omitted.append(f"dato sensible omitido ({SENSITIVE_CATEGORIES.get(reason or '', reason)})")
                continue
            try:
                importance = max(1, min(5, int(raw.get("importance") or 3)))
            except (TypeError, ValueError):
                importance = 3
            if explicit:
                importance = max(importance, 4)
            try:
                confidence = max(0.0, min(1.0, float(raw.get("confidence") if raw.get("confidence") is not None else 0.7)))
            except (TypeError, ValueError):
                confidence = 0.7
            value = raw.get("value") if isinstance(raw.get("value"), dict) else {}
            due_at = None
            if kind in {"evento", "pendiente"}:
                value, due_at = self._resolve_due(config, value, message, now)
            candidates.append({"type": kind, "topic": slug_topic(str(raw.get("topic") or kind)), "content": content, "value": value,
                               "importance": importance, "confidence": round(confidence, 3), "source_quote": quote, "due_at": due_at})
        return candidates, omitted

    def _resolve_due(self, config: MemoryConfig, value: dict[str, Any], message: str, now: datetime) -> tuple[dict[str, Any], int | None]:
        raw_date = str(value.get("date") or "").strip()
        parsed = None
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
            try:
                parsed = date.fromisoformat(raw_date)
            except ValueError:
                parsed = None
        if parsed is None:
            parsed = parse_spanish_date(raw_date or message, now.date())
        if parsed is None:
            return value, None
        raw_time = str(value.get("time") or "").strip()
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", raw_time)
        if not match:
            found = re.search(r"\b(?:a las|a la)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|hrs?|horas)?", fold(message))
            if found:
                hour = int(found.group(1)) + (12 if found.group(3) == "pm" and int(found.group(1)) < 12 else 0)
                raw_time = f"{hour:02d}:{int(found.group(2) or 0):02d}"
                match = re.fullmatch(r"(\d{1,2}):(\d{2})", raw_time)
        hour, minute = (int(match.group(1)), int(match.group(2))) if match else (9, 0)
        moment = datetime(parsed.year, parsed.month, parsed.day, min(hour, 23), min(minute, 59), tzinfo=config.tz())
        value = {**value, "date": parsed.isoformat(), "time": f"{hour:02d}:{minute:02d}" if match else None, "tz": config.timezone}
        return value, int(moment.timestamp())

    def extract_and_reconcile(self, agent: Any, config: MemoryConfig, subject: MemorySubject, session_id: str, mode: str,
                              message: str, previous_answer: str = "") -> dict[str, Any]:
        candidates, omitted = self.extract_candidates(agent, config, message, previous_answer)
        results = []
        for candidate in candidates:
            outcome = self.reconcile(agent, config, subject, session_id, mode, candidate)
            if outcome:
                results.append(outcome)
        self._enforce_cap(agent, config, subject)
        return {"results": results, "omitted": omitted}

    def _similar(self, agent: Any, config: MemoryConfig, subject: MemorySubject, mode: str, session_id: str,
                 candidate: dict[str, Any]) -> list[dict[str, Any]]:
        items = self._visible_items(agent, config, subject, mode, session_id)
        if not items:
            return []
        sims = self._similarities(agent, candidate["content"] + " " + candidate["topic"].replace("/", " "), items)
        ranked = []
        for item, sim in zip(items, sims):
            same_topic = item["topic"] == candidate["topic"] or item["topic"].split("/")[0] == candidate["topic"].split("/")[0] and sim >= 0.3
            if same_topic or sim >= 0.35:
                ranked.append((sim + (0.5 if item["topic"] == candidate["topic"] else 0), item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in ranked[:5]]

    def reconcile(self, agent: Any, config: MemoryConfig, subject: MemorySubject, session_id: str, mode: str,
                  candidate: dict[str, Any], actor: str = "system") -> dict[str, Any] | None:
        similar = self._similar(agent, config, subject, mode, session_id, candidate)
        exact = next((item for item in similar if _normalized(item["content"]) == _normalized(candidate["content"])), None)
        decision: dict[str, Any] = {"action": "ADD", "target_id": None, "content": None}
        if exact is not None:
            decision = {"action": "REINFORCE", "target_id": exact["id"]}
        elif similar:
            llm = self._llm(agent)
            parsed = None
            if llm is not None:
                try:
                    parsed = parse_json(llm(RECONCILE_SYSTEM, json.dumps({
                        "candidato": {k: candidate[k] for k in ("type", "topic", "content", "value")},
                        "existentes": [{"id": item["id"], "type": item["type"], "topic": item["topic"], "content": item["content"], "value": item["value"]}
                                       for item in similar],
                    }, ensure_ascii=False)))
                except Exception as exc:  # noqa: BLE001
                    logger.info("memory_reconcile_llm_failed detail=%s", exc)
            if isinstance(parsed, dict) and str(parsed.get("action") or "").upper() in {"ADD", "UPDATE", "REINFORCE", "SUPERSEDE", "NOOP"}:
                decision = {"action": str(parsed["action"]).upper(), "target_id": parsed.get("target_id"), "content": parsed.get("content")}
                if decision["action"] in {"UPDATE", "REINFORCE", "SUPERSEDE"} and decision["target_id"] not in {item["id"] for item in similar}:
                    decision = {"action": "ADD", "target_id": None, "content": None}
            else:
                decision = self._heuristic_decision(candidate, similar)
        return self._apply(agent, config, subject, session_id, mode, candidate, decision, similar, actor)

    @staticmethod
    def _heuristic_decision(candidate: dict[str, Any], similar: list[dict[str, Any]]) -> dict[str, Any]:
        top = similar[0]
        negative = re.compile(r"\b(ya no|no le gusta|dejo de|dejó de|se cambio|se cambió|se mudo|se mudó|ahora)\b", re.IGNORECASE)
        if top["topic"] == candidate["topic"] and (negative.search(candidate["content"]) or candidate["value"].get("sentiment") != top["value"].get("sentiment")):
            return {"action": "SUPERSEDE", "target_id": top["id"]}
        if lexical_similarity(top["content"], candidate["content"]) >= 0.8:
            return {"action": "REINFORCE", "target_id": top["id"]}
        return {"action": "ADD", "target_id": None}

    def _expires_at(self, config: MemoryConfig, scope: str) -> int | None:
        days = config.retention_days_session if scope == "session" else config.retention_days_persistent
        return int(self.clock() + days * 86400) if days else None

    def _apply(self, agent: Any, config: MemoryConfig, subject: MemorySubject, session_id: str, mode: str, candidate: dict[str, Any],
               decision: dict[str, Any], similar: list[dict[str, Any]], actor: str) -> dict[str, Any] | None:
        action = decision["action"]
        target = next((item for item in similar if item["id"] == decision.get("target_id")), None)
        now = int(self.clock())
        if action == "NOOP":
            return {"action": "NOOP", "memory": self.public_item(target, brief=True) if target else None, "candidate": candidate["content"]}
        if action == "REINFORCE" and target is not None:
            after = self.store.update_item(target["id"], reinforcement_count=target["reinforcement_count"] + 1,
                                           confidence=round(min(1.0, target["confidence"] + (1 - target["confidence"]) * 0.3), 3),
                                           importance=max(target["importance"], candidate["importance"]), updated_at=now)
            self.store.add_history(item=target, action="REINFORCE", actor=actor, before=target, after=after)
            return {"action": "REINFORCE", "memory": self.public_item(after, brief=True)}
        if action == "UPDATE" and target is not None:
            content = str(decision.get("content") or candidate["content"])[:300]
            after = self.store.update_item(target["id"], content=content, value={**target["value"], **candidate["value"]},
                                           importance=max(target["importance"], candidate["importance"]), embedding=None,
                                           due_at=candidate.get("due_at") or target.get("due_at"), source_quote=candidate["source_quote"],
                                           source_conversation_id=session_id, updated_at=now)
            self.store.add_history(item=target, action="UPDATE", actor=actor, before=target, after=after)
            return {"action": "UPDATE", "memory": self.public_item(after, brief=True)}
        scope = "session" if mode == "session" else "persistent"
        created = self.store.insert_item({
            "company_id": agent.company_id, "org_id": agent.org_id, "agent_id": agent.agent_id, "subject_id": subject.subject_id,
            "subject_kind": subject.kind, "scope": scope, "session_id": session_id, "type": candidate["type"], "topic": candidate["topic"],
            "content": candidate["content"], "value": candidate["value"], "importance": candidate["importance"],
            "confidence": candidate["confidence"], "source_conversation_id": session_id, "source_quote": candidate["source_quote"],
            "due_at": candidate.get("due_at"), "expires_at": self._expires_at(config, scope),
            "supersedes_id": target["id"] if action == "SUPERSEDE" and target is not None else None,
        })
        if action == "SUPERSEDE" and target is not None:
            old = self.store.update_item(target["id"], status="superseded", updated_at=now)
            self.store.add_history(item=target, action="SUPERSEDE", actor=actor, before=target, after=old)
            self.store.add_history(item=created, action="ADD", actor=actor, before=None, after=created)
            return {"action": "SUPERSEDE", "memory": self.public_item(created, brief=True), "replaced": self.public_item(target, brief=True)}
        self.store.add_history(item=created, action="ADD", actor=actor, before=None, after=created)
        return {"action": "ADD", "memory": self.public_item(created, brief=True)}

    def _enforce_cap(self, agent: Any, config: MemoryConfig, subject: MemorySubject) -> None:
        items = self.store.list_items(company_id=agent.company_id, org_id=agent.org_id, kind=subject.kind, subject_id=subject.subject_id,
                                      agent_ids=self._agent_ids(agent, config))
        excess = len(items) - config.max_memories_per_subject
        if excess <= 0:
            return
        victims = sorted(items, key=lambda item: (item["importance"], item["reinforcement_count"], item.get("last_used_at") or item["updated_at"]))[:excess]
        for item in victims:
            after = self.store.update_item(item["id"], status="expired")
            self.store.add_history(item=item, action="EXPIRE", actor="system", before=item, after=after)

    # ============================================================ mantenimiento
    def end_session(self, agent: Any, session_id: str) -> dict[str, Any]:
        """Cierre de sesion: las memorias de modo sesion se eliminan (y su resumen compacto)."""
        removed = self.store.delete_session_items(agent.company_id, agent.agent_id, session_id)
        self.store.delete_summary(agent.company_id, agent.agent_id, session_id)
        self.store.end_session(agent.company_id, agent.agent_id, session_id)
        return {"session_id": session_id, "deleted_memories": len(removed)}

    def expire(self) -> int:
        return self.store.expire_items(int(self.clock()))

    def scan_due(self, registrations: list[dict[str, Any]], dispatch: Callable[[dict[str, Any], dict[str, Any]], None]) -> int:
        """trigger.memory_due: dispara UNA vez por (flujo, nodo, memoria) cuando falta 'lead_minutes' para la fecha."""
        fired = 0
        now = int(self.clock())
        for reg in registrations:
            config = reg.get("config") or {}
            try:
                lead = max(0, min(60 * 24 * 30, int(config.get("lead_minutes") or 1440)))
            except (TypeError, ValueError):
                lead = 1440
            types = [item for item in (config.get("types") or ["evento", "pendiente"]) if item in MEMORY_TYPES]
            agent_id = str(config.get("agent_id") or "").strip() or None
            items = self.store.due_items(company_id=reg["company_id"], org_id=reg["org_id"], agent_id=agent_id, types=types,
                                         until=now + lead * 60, since=now - 6 * 3600)
            for item in items:
                if not self.store.claim_due(reg["flow_id"], reg["node_id"], item["id"]):
                    continue
                subject = self.store.get_subject(company_id=item["company_id"], org_id=item["org_id"], kind=item["subject_kind"],
                                                 subject_id=item["subject_id"]) or {}
                tz_name = (item.get("value") or {}).get("tz") or "America/Santiago"
                try:
                    from zoneinfo import ZoneInfo

                    local = datetime.fromtimestamp(item["due_at"], tz=ZoneInfo(tz_name))
                except Exception:  # noqa: BLE001
                    local = datetime.fromtimestamp(item["due_at"], tz=timezone.utc)
                payload = {
                    "memory": self.public_item(item),
                    "subject": {"kind": item["subject_kind"], "subject_id": item["subject_id"], "verified": bool(subject.get("verified")),
                                "display_name": subject.get("display_name"), "email": subject.get("email")
                                or (item["subject_id"] if "@" in item["subject_id"] else None)},
                    "agent_id": item["agent_id"],
                    "due_at": local.isoformat(),
                    "due_label": local.strftime("%d/%m/%Y %H:%M"),
                    "lead_minutes": lead,
                }
                dispatch(reg, payload)
                fired += 1
        return fired

    # ============================================================ herramientas
    TOOL_SPECS = {
        "memory.search": ("memory_search", "Buscar en la memoria", "read",
                          "Busca lo que recuerdas de ESTA persona (gustos, datos, eventos) por texto o topico.",
                          [{"name": "query", "type": "string", "required": True, "description": "Que buscar"},
                           {"name": "topic", "type": "string", "required": False, "description": "Topico opcional, ej. gustos"}]),
        "memory.list_upcoming": ("memory_list_upcoming", "Proximos eventos de la persona", "read",
                                 "Lista los eventos y pendientes proximos de ESTA persona.",
                                 [{"name": "days", "type": "number", "required": False, "description": "Dias hacia adelante (por defecto la ventana configurada)"}]),
        "conversation.search_history": ("conversation_search_history", "Buscar en conversaciones anteriores", "read",
                                        "Busca en las conversaciones anteriores de ESTA persona (solo memoria persistente).",
                                        [{"name": "query", "type": "string", "required": True, "description": "Texto a buscar"}]),
        "memory.forget": ("memory_forget", "Olvidar recuerdos", "write",
                          "Olvida recuerdos de ESTA persona cuando lo pide (requiere confirmacion).",
                          [{"name": "query", "type": "string", "required": True, "description": "Que olvidar, ej. 'el anime'"}]),
    }

    def tool_defs(self, agent: Any, force: bool = False) -> list[dict[str, Any]]:
        config = self.config_for(agent)
        if not config.enabled or (not config.memory_tools and not force):
            return []
        defs = []
        for key, (name, label, side_effect, description, params) in self.TOOL_SPECS.items():
            if key == "conversation.search_history" and config.mode != "persistent":
                continue
            defs.append({"key": key, "name": name, "label": label, "side_effect": side_effect, "description": description, "params": params})
        return defs

    def session_subject(self, agent: Any, session_id: str) -> tuple[MemorySubject, str] | None:
        row = self.store.get_session(agent.company_id, agent.agent_id, session_id)
        if row is None:
            return None
        return MemorySubject(row["subject_kind"], row["subject_id"], bool(row["verified"])), row["mode"]

    def find(self, agent: Any, session_id: str, query: str, topic: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
        bound = self.session_subject(agent, session_id)
        if bound is None:
            return []
        subject, mode = bound
        config = self.config_for(agent)
        items = self._visible_items(agent, config, subject, mode, session_id)
        if topic:
            wanted = slug_topic(topic)
            items = [item for item in items if item["topic"].startswith(wanted.split("/")[0])] or items
        if not items:
            return []
        sims = self._similarities(agent, query + " " + (topic or ""), items)
        ranked = sorted(zip(sims, items), key=lambda pair: pair[0], reverse=True)
        return [item for sim, item in ranked if sim >= 0.2][:limit]

    def execute_tool(self, agent: Any, key: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
        bound = self.session_subject(agent, session_id)
        if bound is None:
            return {"ok": False, "error": "La memoria no esta activa en esta conversacion"}
        subject, mode = bound
        config = self.config_for(agent)
        if key == "memory.search":
            items = self.find(agent, session_id, str(args.get("query") or ""), args.get("topic"))
            return {"ok": True, "output": {"memorias": [self.public_item(item, brief=True) for item in items], "total": len(items)}}
        if key == "memory.list_upcoming":
            days = int(args.get("days") or config.upcoming_window_days)
            now = self.clock()
            items = [item for item in self._visible_items(agent, config, subject, mode, session_id)
                     if item["type"] in {"evento", "pendiente"} and item.get("due_at") and now - 12 * 3600 <= item["due_at"] <= now + days * 86400]
            items.sort(key=lambda item: item["due_at"])
            return {"ok": True, "output": {"proximos": [self.public_item(item, brief=True) | {"fecha": self._due_label(config, item)} for item in items]}}
        if key == "conversation.search_history":
            if mode != "persistent":
                return {"ok": False, "error": "La busqueda en conversaciones anteriores requiere memoria persistente"}
            return {"ok": True, "output": self.search_history(agent, config, subject, str(args.get("query") or ""), exclude=session_id)}
        if key == "memory.forget":
            ids = [str(item) for item in args.get("memory_ids") or []] or [item["id"] for item in self.find(agent, session_id, str(args.get("query") or ""))]
            forgotten = self.forget_items(agent, ids, actor="user", subject=subject)
            if not forgotten:
                return {"ok": True, "output": {"ok": True, "action": "memory.forget", "resumen": "No encontre recuerdos que coincidan; no se borro nada."}}
            return {"ok": True, "output": {"ok": True, "action": "memory.forget", "resumen": f"Olvide {len(forgotten)} recuerdo(s): " + "; ".join(forgotten)}}
        return {"ok": False, "error": f"Herramienta de memoria desconocida: {key}"}

    def search_history(self, agent: Any, config: MemoryConfig, subject: MemorySubject, query: str, exclude: str | None = None) -> dict[str, Any]:
        if self.transcript is None:
            return {"resultados": []}
        sessions = self.store.subject_sessions(company_id=agent.company_id, org_id=agent.org_id, kind=subject.kind, subject_id=subject.subject_id)
        hits = []
        for session in sessions:
            if session["session_id"] == exclude or (not config.share_across_agents and session["agent_id"] != agent.agent_id):
                continue
            for role, text in self.transcript(agent.company_id, session["agent_id"], session["session_id"]):
                sim = lexical_similarity(query, text)
                if sim >= 0.25:
                    when = datetime.fromtimestamp(session["last_seen"], tz=config.tz()).strftime("%d/%m/%Y")
                    hits.append((sim, {"conversacion": session["session_id"], "fecha": when, "rol": role, "texto": text[:300]}))
        hits.sort(key=lambda pair: pair[0], reverse=True)
        return {"resultados": [hit for _, hit in hits[:8]]}

    def forget_items(self, agent: Any, ids: list[str], *, actor: str, subject: MemorySubject | None = None) -> list[str]:
        """Olvida memorias: el contenido se borra (queda solo el registro de que existio)."""
        done = []
        for item_id in ids:
            item = self.store.get_item(item_id)
            if item is None or item["company_id"] != agent.company_id or item["org_id"] != agent.org_id or item["status"] == "forgotten":
                continue
            if subject is not None and (item["subject_kind"], item["subject_id"]) != (subject.kind, subject.subject_id):
                continue  # solo memorias propias del sujeto de la conversacion
            self.store.update_item(item_id, status="forgotten", content="[olvidado]", source_quote=None, value={}, embedding=None)
            self.store.add_history(item=item, action="FORGET", actor=actor, before={"type": item["type"], "topic": item["topic"]},
                                   after={"status": "forgotten"})
            done.append(item["content"])
        return done

    # ============================================================== comandos
    def command(self, agent: Any, session_id: str, message: str, context: dict[str, Any]) -> dict[str, Any] | None:
        """'¿que sabes de mi?' (lista agrupada) y 'olvida X' (accion con confirmacion)."""
        if context.get("mode", "off") == "off":
            return None
        if WHAT_DO_YOU_KNOW.search(message or ""):
            bound = self.session_subject(agent, session_id)
            if bound is None:
                return None
            subject, mode = bound
            config = self.config_for(agent)
            items = self._visible_items(agent, config, subject, mode, session_id)
            block = self.memory_list_block(config, items)
            if not items:
                answer = "Todavia no tengo recuerdos sobre ti" + (" en esta sesion." if mode == "session" else ".") + \
                    " Si quieres que recuerde algo, dimelo (por ejemplo: \"recuerda que...\")."
            else:
                parts = [f"{group['label'].lower()} ({group['count']})" for group in block["groups"]]
                answer = f"Esto es lo que recuerdo de ti: {', '.join(parts)}. " + \
                    ("Lo tengo guardado solo durante esta sesion. " if mode == "session" else "") + \
                    "Si algo no es correcto o quieres que lo olvide, dime \"olvida ...\"."
            return {"kind": "list", "answer": answer, "display_blocks": [block] if items else []}
        match = FORGET.match(message or "")
        if match:
            what = match.group("what")
            items = self.find(agent, session_id, what)
            if not items:
                return {"kind": "list", "answer": f"No encontre recuerdos sobre \"{what}\"; no hay nada que olvidar.", "display_blocks": []}
            preview = "Olvidar " + str(len(items)) + " recuerdo(s):\n" + "\n".join(f"- [{item['type']} · {item['topic']}] {item['content']}" for item in items)
            return {"kind": "forget", "query": what, "memory_ids": [item["id"] for item in items], "preview": preview}
        return None

    def memory_list_block(self, config: MemoryConfig, items: list[dict[str, Any]]) -> dict[str, Any]:
        groups = []
        for kind in MEMORY_TYPES:
            members = [item for item in items if item["type"] == kind]
            if not members:
                continue
            topics: dict[str, list[dict[str, Any]]] = {}
            for item in members:
                topics.setdefault(item["topic"], []).append(self.public_item(item, brief=True) | {"due_label": self._due_label(config, item)})
            groups.append({"type": kind, "label": TYPE_LABELS[kind], "count": len(members),
                           "topics": [{"topic": topic, "items": values} for topic, values in sorted(topics.items())]})
        return {"type": "memory_list", "count": len(items), "groups": groups, "summary_label": f"{len(items)} recuerdo(s)"}

    # =============================================================== consola
    @staticmethod
    def public_item(item: dict[str, Any] | None, brief: bool = False) -> dict[str, Any]:
        if not item:
            return {}
        keys = ("id", "type", "topic", "content", "importance", "confidence", "reinforcement_count", "due_at", "status", "scope")
        data = {key: item.get(key) for key in keys}
        data["value"] = item.get("value") or {}
        if not brief:
            for key in ("subject_kind", "subject_id", "agent_id", "session_id", "supersedes_id", "source_conversation_id", "source_quote",
                        "created_at", "updated_at", "last_used_at", "expires_at"):
                data[key] = item.get(key)
        return data

    def subjects(self, agent: Any, query: str = "", limit: int = 100) -> list[dict[str, Any]]:
        config = self.config_for(agent)
        rows = self.store.list_subjects(company_id=agent.company_id, org_id=agent.org_id, agent_ids=self._agent_ids(agent, config), query=query, limit=limit)
        for row in rows:
            row["verified"] = bool(row["verified"])
            row["kind_label"] = KIND_LABELS.get(row["subject_kind"], row["subject_kind"])
        return rows

    def _require_subject(self, agent: Any, kind: str, subject_id: str) -> dict[str, Any]:
        subject = self.store.get_subject(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
        if subject is None:
            raise LookupError("Persona no encontrada en este tenant")
        subject["verified"] = bool(subject["verified"])
        subject["kind_label"] = KIND_LABELS.get(kind, kind)
        return subject

    def subject_detail(self, agent: Any, kind: str, subject_id: str) -> dict[str, Any]:
        subject = self._require_subject(agent, kind, subject_id)
        config = self.config_for(agent)
        agents = self._agent_ids(agent, config)
        items = self.store.list_items(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id, agent_ids=agents,
                                      statuses=("active", "superseded", "expired", "forgotten"))
        active = [item for item in items if item["status"] == "active"]
        now = self.clock()
        upcoming = sorted([item for item in active if item["type"] in {"evento", "pendiente"} and item.get("due_at") and item["due_at"] >= now - 12 * 3600],
                          key=lambda item: item["due_at"])
        sessions = [session for session in self.store.subject_sessions(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
                    if agents is None or session["agent_id"] in agents]
        return {
            "subject": subject,
            "groups": self.memory_list_block(config, active)["groups"],
            "items": [self.public_item(item) | {"due_label": self._due_label(config, item)} for item in items],
            "upcoming": [self.public_item(item) | {"due_label": self._due_label(config, item)} for item in upcoming],
            "history": self.store.history(company_id=agent.company_id, kind=kind, subject_id=subject_id),
            "sessions": sessions,
            "timezone": config.timezone,
        }

    def edit_item(self, agent: Any, item_id: str, changes: dict[str, Any], user_id: str | None) -> dict[str, Any]:
        item = self.store.get_item(item_id)
        if item is None or item["company_id"] != agent.company_id or item["org_id"] != agent.org_id or item["status"] == "forgotten":
            raise LookupError("Memoria no encontrada en este tenant")
        config = self.config_for(agent)
        update: dict[str, Any] = {}
        if "content" in changes:
            content = re.sub(r"\s+", " ", str(changes["content"] or "")).strip()[:300]
            if not content:
                raise ValueError("El contenido no puede quedar vacio")
            update["content"] = content
            update["embedding"] = None
        if changes.get("type") in MEMORY_TYPES:
            update["type"] = changes["type"]
        if changes.get("topic"):
            update["topic"] = slug_topic(str(changes["topic"]))
        if "importance" in changes:
            update["importance"] = max(1, min(5, int(changes["importance"])))
        if "due_date" in changes:
            value = dict(item.get("value") or {})
            if changes["due_date"]:
                value["date"] = str(changes["due_date"])
                if changes.get("due_time") is not None:
                    value["time"] = str(changes.get("due_time") or "") or None
                value, due_at = self._resolve_due(config, value, "", datetime.fromtimestamp(self.clock(), tz=config.tz()))
                update["value"], update["due_at"] = value, due_at
            else:
                value.pop("date", None)
                update["value"], update["due_at"] = value, None
        if item["status"] != "active" and changes.get("status") == "active":
            update["status"] = "active"
        after = self.store.update_item(item_id, **update)
        self.store.add_history(item=item, action="UPDATE", actor=f"console:{user_id or ''}", before=item, after=after)
        return self.public_item(after) | {"due_label": self._due_label(config, after or {})}

    def export_subject(self, agent: Any, kind: str, subject_id: str) -> dict[str, Any]:
        detail = self.subject_detail(agent, kind, subject_id)
        return {"exported_at": datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat(), "agent_id": agent.agent_id,
                "subject": detail["subject"], "memories": detail["items"], "history": detail["history"], "sessions": detail["sessions"]}

    def forget_subject(self, agent: Any, kind: str, subject_id: str, *, delete_transcripts: bool) -> dict[str, Any]:
        """Derecho al olvido: memorias, historial, resumenes y sesiones del sujeto (y transcripciones si se pide)."""
        self._require_subject(agent, kind, subject_id)
        sessions = self.store.subject_sessions(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
        deleted = self.store.delete_subject_items(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
        transcripts = 0
        for session in sessions:
            self.store.delete_summary(agent.company_id, session["agent_id"], session["session_id"])
            if delete_transcripts and self.transcript_delete is not None:
                try:
                    self.transcript_delete(agent.company_id, session["agent_id"], session["session_id"])
                    transcripts += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("memory_transcript_delete_failed detail=%s", exc)
        self.store.delete_subject_sessions(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
        self.store.delete_subject(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject_id)
        return {"deleted_memories": deleted, "deleted_summaries": len(sessions), "deleted_transcripts": transcripts}
