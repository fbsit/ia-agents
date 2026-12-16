"""Fase 21: memoria por persona (extraccion, reconciliacion, recuperacion), identidad, compactacion y recordatorios."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

from clasificacion_langchain.api.support.widget import public_widget_token  # noqa: E402
from clasificacion_langchain.memory import MemorySubject  # noqa: E402
from clasificacion_langchain.memory.compaction import exact_data, split_window  # noqa: E402
from clasificacion_langchain.memory.service import identity_hash, parse_spanish_date, tokens  # noqa: E402

SANTIAGO = ZoneInfo("America/Santiago")
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=SANTIAGO).timestamp()

# Extraccion simulada: por fragmento del mensaje del usuario -> memorias que "propone el LLM".
EXTRACT = {
    "me gusta el anime": [{"type": "preferencia", "topic": "gustos/anime", "content": "Al usuario le gusta el anime.",
                           "value": {"sentiment": "positivo"}, "importance": 3, "confidence": 0.8, "source_quote": "me gusta el anime"}],
    "ya no me gusta el anime": [{"type": "preferencia", "topic": "gustos/anime", "content": "Al usuario ya no le gusta el anime.",
                                 "value": {"sentiment": "negativo"}, "importance": 3, "confidence": 0.8, "source_quote": "ya no me gusta el anime"}],
    "entrevista en wiset": [{"type": "evento", "topic": "trabajo/entrevista", "content": "El usuario tiene una entrevista de trabajo en Wiset.",
                             "value": {"date": None}, "importance": 3, "confidence": 0.9, "source_quote": "tengo una entrevista en Wiset"}],
    "reunion con camila": [{"type": "evento", "topic": "trabajo/reuniones", "content": "El usuario tiene una reunion con Camila.",
                            "value": {"date": "2026-11-30", "time": "15:00"}, "importance": 3, "confidence": 0.9, "source_quote": "reunion con Camila"}],
    "vivo en santiago": [{"type": "perfil", "topic": "residencia", "content": "El usuario vive en Santiago.", "value": {}, "importance": 3,
                          "confidence": 0.9, "source_quote": "vivo en Santiago"}],
    "me cambie a valparaiso": [{"type": "perfil", "topic": "residencia", "content": "El usuario ahora vive en Valparaiso.", "value": {},
                                "importance": 3, "confidence": 0.9, "source_quote": "me cambie a Valparaiso"}],
}


def _fold(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


class MemoryLLM:
    """OpenAI simulado que distingue extraccion, reconciliacion, compactacion y chat por el prompt de sistema."""

    def __init__(self, chat: list | None = None, reconcile=None, compaction: dict | None = None) -> None:
        self.chat = list(chat or [])
        self.reconcile = reconcile
        self.compaction = compaction
        self.requests: list[dict] = []
        self.chat_requests: list[dict] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _reply(self, content: str, calls=None) -> httpx.Response:
        message: dict = {"role": "assistant", "content": content}
        if calls:
            message["tool_calls"] = [{"id": f"c{i}_{len(self.requests)}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                                     for i, (n, a) in enumerate(calls)]
        return httpx.Response(200, json={"model": "gpt-4o-mini", "choices": [{"message": message}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        system = body["messages"][0]["content"]
        user = body["messages"][-1]["content"]
        if system.startswith("EXTRACCION"):
            message = _fold(json.loads(user)["mensaje_del_usuario"])
            found = []
            for key, value in sorted(EXTRACT.items(), key=lambda kv: -len(kv[0])):
                if key in message:
                    found = value
                    break
            return self._reply(json.dumps({"memories": found}))
        if system.startswith("RECONCILIACION"):
            data = json.loads(user)
            decision = self.reconcile(data) if self.reconcile else {"action": "ADD"}
            return self._reply(json.dumps(decision) if isinstance(decision, dict) else str(decision))
        if system.startswith("COMPACTACION"):
            if self.compaction is None:
                return httpx.Response(500, json={"error": "sin compactacion"})
            return self._reply(json.dumps(self.compaction))
        self.chat_requests.append(body)
        step = self.chat.pop(0) if self.chat else {"text": "Listo."}
        return self._reply(step.get("text", ""), step.get("calls"))


def fake_embed(texts: list[str]) -> list[list[float]]:
    vectors = []
    for text in texts:
        vec = [0.0] * 64
        for token in tokens(text):
            vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % 64] += 1.0
        vectors.append(vec)
    return vectors


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_PLATFORM_KEY_FALLBACK", "true")  # instalacion de prueba: usa la clave de plataforma
    memory = runtime.memory_service
    memory.sync, memory._pool = True, None
    memory.clock = lambda: NOW
    memory.embedder_factory = lambda company_id: fake_embed
    return {"client": client, "internal": internal, "agent_id": agent_id, "org_id": org_id, "runtime": runtime, "memory": memory}


def _llm(env, **kwargs) -> MemoryLLM:
    llm = MemoryLLM(**kwargs)
    env["runtime"].agent_service.tool_llm_transport = llm.transport()
    return llm


def _config(env, **config):
    resp = env["client"].put(f"/internal/ai/agents/{env['agent_id']}/memory/config", headers=env["internal"], json={"config": config})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _chat(env, message, session="s1", user="u-test"):
    headers = {**env["internal"], "X-User-Id": user}
    resp = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/chat", headers=headers, json={"message": message, "session_id": session})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _agent(env):
    return env["runtime"].agent_service.repository.get_agent(env["agent_id"])


def _items(env, kind="console", subject="u-test", statuses=("active",)):
    agent = _agent(env)
    return env["memory"].store.list_items(company_id=agent.company_id, org_id=agent.org_id, kind=kind, subject_id=subject, statuses=statuses)


# ------------------------------------------------------------------ extraccion


def test_extraction_schema_sensitive_policy_and_explicit_importance(env) -> None:
    memory, agent = env["memory"], _agent(env)
    proposals = {"memories": [
        {"type": "preferencia", "topic": "Gustos / Animé", "content": "Al usuario le gusta el anime.", "value": {"sentiment": "positivo"},
         "importance": 2, "confidence": 0.8, "source_quote": "me gusta el anime"},
        {"type": "perfil", "topic": "salud", "content": "El usuario tiene diabetes.", "importance": 4, "sensitive_category": "salud"},
        {"type": "hecho", "topic": "cuentas", "content": "La contrasena del usuario es hunter2.", "importance": 5},
        {"type": "hecho", "topic": "banco", "content": "La clave del banco del usuario es 1234.", "importance": 4},
        {"type": "perfil", "topic": "identidad", "content": "El RUT del usuario es 12.345.678-9.", "importance": 3},
        {"type": "chisme", "topic": "x", "content": "tipo invalido"},
        {"type": "hecho", "topic": "trabajo", "content": "", "importance": 3},
    ]}
    memory.llm_factory = lambda _agent: (lambda system, user: json.dumps(proposals))
    config = memory.config_for(agent)
    candidates, omitted = memory.extract_candidates(agent, config, "Recuerda que me gusta el anime, mi clave es hunter2 y tengo diabetes")
    assert [c["topic"] for c in candidates] == ["gustos/anime"]
    assert candidates[0]["type"] == "preferencia" and candidates[0]["importance"] >= 4  # "recuerda que" => >= 4
    assert len(omitted) == 4 and any("Salud" in item for item in omitted) and any("Contraseñas" in item for item in omitted)


def test_anime_preference_persists_across_sessions_and_what_do_you_know(env) -> None:
    _config(env, mode="persistent")
    llm = _llm(env, chat=[{"text": "Genial."}, {"text": "Te recomiendo Frieren."}])
    first = _chat(env, "Hola, me gusta el anime", session="s1")
    assert first["memory"]["mode"] == "persistent" and first["memory"]["subject"]["kind"] == "console"
    items = _items(env)
    assert len(items) == 1 and items[0]["type"] == "preferencia" and items[0]["topic"] == "gustos/anime" and items[0]["scope"] == "persistent"
    extraction = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/memory/sessions/s1/extraction", headers=env["internal"]).json()
    assert extraction["results"][0]["action"] == "ADD"
    second = _chat(env, "Que serie me recomiendas ver?", session="s2")
    system = llm.chat_requests[-1]["messages"][0]["content"]
    assert "Memoria del usuario" in system and "Al usuario le gusta el anime." in system
    assert second["memory"]["used"][0]["topic"] == "gustos/anime"
    known = _chat(env, "¿Qué sabes de mí?", session="s3")
    assert known["route"] == "memory" and "preferencias (1)" in known["answer"]
    block = known["display_blocks"][0]
    assert block["type"] == "memory_list" and block["groups"][0]["label"] == "Preferencias"


def test_event_resolved_to_absolute_date_and_upcoming_always_included(env) -> None:
    _config(env, mode="persistent")
    llm = _llm(env, chat=[{"text": "Anotado."}, {"text": "Anotado."}, {"text": "Bien, gracias."}])
    _chat(env, "El 15 de diciembre tengo una entrevista en Wiset a las 10, recuerdamelo")
    _chat(env, "El lunes 30 tengo reunion con Camila")
    events = {item["topic"]: item for item in _items(env)}
    interview = events["trabajo/entrevista"]
    assert interview["value"]["date"] == "2026-12-15" and interview["value"]["time"] == "10:00" and interview["value"]["tz"] == "America/Santiago"
    assert interview["due_at"] == int(datetime(2026, 12, 15, 10, 0, tzinfo=SANTIAGO).timestamp()) and interview["importance"] >= 4
    _chat(env, "Hola, como estas?", session="s9")
    system = llm.chat_requests[-1]["messages"][0]["content"]
    upcoming = system.split("Proximos eventos y pendientes:")[1].split("Lo que sabes")[0]
    assert "30/11/2026 15:00" in upcoming and "reunion con Camila" in upcoming and "Wiset" not in upcoming  # 15/12 queda fuera de 14 dias
    assert parse_spanish_date("el 15 de diciembre", datetime(2026, 12, 20).date()).isoformat() == "2027-12-15"


def test_reinforcement_and_contradictions_supersede(env) -> None:
    _config(env, mode="persistent")

    def reconcile(data):
        if "ya no" in data["candidato"]["content"]:
            return {"action": "SUPERSEDE", "target_id": data["existentes"][0]["id"]}
        return "esto no es json"  # fuerza las reglas deterministicas de respaldo

    _llm(env, chat=[{"text": "ok"}] * 6, reconcile=reconcile)
    _chat(env, "me gusta el anime")
    _chat(env, "Te repito: me gusta el anime")
    [anime] = _items(env)
    assert anime["reinforcement_count"] == 1 and anime["confidence"] > 0.8
    _chat(env, "ya no me gusta el anime")
    current = [item for item in _items(env) if item["topic"] == "gustos/anime"]
    assert len(current) == 1 and current[0]["content"] == "Al usuario ya no le gusta el anime." and current[0]["supersedes_id"] == anime["id"]
    old = env["memory"].store.get_item(anime["id"])
    assert old["status"] == "superseded"
    _chat(env, "vivo en Santiago")
    _chat(env, "me cambie a Valparaiso")
    home = [item for item in _items(env) if item["topic"] == "residencia"]
    assert [item["content"] for item in home] == ["El usuario ahora vive en Valparaiso."]
    history = env["memory"].store.history(company_id="org-f15", kind="console", subject_id="u-test")
    assert [h["action"] for h in history].count("SUPERSEDE") == 2 and "REINFORCE" in [h["action"] for h in history]


# --------------------------------------------------------------- recuperacion


def test_retrieval_ranking_prefers_relevant_memory(env) -> None:
    _config(env, mode="persistent", top_k=2)
    memory, agent = env["memory"], _agent(env)
    subject = MemorySubject("console", "u-test", True)
    memory.prepare_turn(agent, session_id="s1", subject=subject, channel="api", message="hola")
    config = memory.config_for(agent)
    for content, topic, importance in (("Al usuario le gusta el anime.", "gustos/anime", 2), ("El usuario trabaja como disenador.", "trabajo/empleo", 5),
                                       ("El usuario tiene dos hijos.", "familia/hijos", 4)):
        memory.reconcile(agent, config, subject, "s1", "persistent", {"type": "hecho", "topic": topic, "content": content, "value": {},
                                                                     "importance": importance, "confidence": 0.8, "source_quote": "", "due_at": None})
    used, upcoming = memory.retrieve(agent, config, subject, "persistent", "s2", "que anime me recomiendas?")
    assert used[0]["topic"] == "gustos/anime" and len(used) == 2 and upcoming == []


# ------------------------------------------------------- modos y aislamiento


def test_session_mode_isolation_and_deletion_on_session_end(env) -> None:
    _config(env, mode="session")
    _llm(env, chat=[{"text": "ok"}] * 3)
    _chat(env, "me gusta el anime", session="a")
    [item] = _items(env)
    assert item["scope"] == "session" and item["session_id"] == "a" and item["expires_at"] == int(NOW + 86400)
    other = _chat(env, "que me recomiendas?", session="b")
    assert other["memory"]["mode"] == "session" and other["memory"]["used"] == []
    resp = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/memory/sessions/a/end", headers=env["internal"])
    assert resp.json()["deleted_memories"] == 1 and _items(env) == []


def test_subject_and_tenant_isolation(env) -> None:
    _config(env, mode="persistent")
    llm = _llm(env, chat=[{"text": "ok"}] * 3)
    _chat(env, "me gusta el anime", user="ana")
    reply = _chat(env, "que me gusta?", session="s-b", user="bruno")
    assert reply["memory"]["subject"]["subject_id"] == "bruno" and reply["memory"]["used"] == []
    assert "anime" not in llm.chat_requests[-1]["messages"][0]["content"]
    subjects = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/memory/subjects", headers=env["internal"]).json()["subjects"]
    assert {s["subject_id"] for s in subjects} == {"ana", "bruno"}
    foreign = {**env["internal"], "X-Company-Id": "otra-empresa"}
    assert env["client"].get(f"/internal/ai/agents/{env['agent_id']}/memory/subjects/console/ana", headers=foreign).status_code in {403, 404}
    agent = _agent(env)
    assert env["memory"].store.list_items(company_id="otra-empresa", org_id=agent.org_id, kind="console", subject_id="ana") == []


def test_widget_identity_verification_and_anonymous_policy(env) -> None:
    _config(env, mode="persistent")
    _llm(env, chat=[{"text": "ok"}] * 6)
    rotated = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/memory/identity-secret/rotate", headers=env["internal"]).json()
    secret = rotated["identity"]["secret_once"]
    view = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/memory/config", headers=env["internal"]).json()
    assert view["identity"]["configured"] and "secret_once" not in view["identity"] and view["identity"]["hint"] == "..." + secret[-4:]
    agent = _agent(env)
    base = {"widget_id": agent.agent_id, "widget_token": public_widget_token(agent.agent_id, agent.company_id)}

    def widget(message, **extra):
        resp = env["client"].post("/public/widget/chat", json={**base, "message": message, **extra})
        assert resp.status_code == 200, resp.text
        return resp.json()

    ok = widget("me gusta el anime", session_id="w1", user_id="cliente-42", user_hash=identity_hash(secret, "cliente-42"), visitor_id="v1")
    assert ok["memory"] == {"mode": "persistent", "hint": False, "verified": True}
    assert _items(env, kind="user", subject="cliente-42")[0]["scope"] == "persistent"
    bad = widget("me gusta el anime", session_id="w2", user_id="cliente-42", user_hash="00" * 32, visitor_id="v2", memory_visitor_id="pv-2")
    assert bad["memory"]["verified"] is False and bad["memory"]["mode"] == "session"  # visitante anonimo sin persistencia
    assert _items(env, kind="visitor", subject="pv-2")[0]["scope"] == "session"
    _config(env, mode="persistent", allow_anonymous_persistent=True)
    anon = widget("me gusta el anime", session_id="w3", memory_visitor_id="pv-3")
    assert anon["memory"]["mode"] == "persistent" and _items(env, kind="visitor", subject="pv-3")[0]["scope"] == "persistent"


def test_forget_command_with_confirmation_and_forget_all_cascade(env) -> None:
    _config(env, mode="persistent")
    _llm(env, chat=[{"text": "ok"}] * 4)
    _chat(env, "me gusta el anime")
    pending = _chat(env, "olvida lo del anime")
    action = pending["pending_action"]
    assert pending["route"] == "memory" and action["tool"] == "memory_forget" and "Al usuario le gusta el anime." in action["preview"]
    done = env["client"].post(f"/internal/ai/agents/{env['agent_id']}/actions/{action['action_id']}/confirm", headers=env["internal"],
                              json={"session_id": "s1"}).json()
    assert "Olvide 1 recuerdo" in done["answer"] and done["display_blocks"][0]["type"] == "action_result"
    assert _items(env) == [] and _items(env, statuses=("forgotten",))[0]["content"] == "[olvidado]"
    _chat(env, "vivo en Santiago", session="s2")
    summary_before = env["memory"].store.get_summary("org-f15", env["agent_id"], "s2")
    url = f"/internal/ai/agents/{env['agent_id']}/memory/subjects/console/u-test"
    exported = env["client"].get(url + "/export", headers=env["internal"]).json()
    assert any(item["topic"] == "residencia" for item in exported["memories"])
    result = env["client"].post(url + "/forget-all", headers=env["internal"], json={"delete_transcripts": True}).json()
    assert result["deleted_memories"] >= 2 and result["deleted_transcripts"] == 2
    assert _items(env, statuses=("active", "forgotten")) == [] and env["client"].get(url, headers=env["internal"]).status_code == 404
    audit = env["runtime"].chat_audit_service
    assert audit.list_messages(company_id="org-f15", agent_id=env["agent_id"], session_id="s1") == []
    assert env["memory"].store.get_summary("org-f15", env["agent_id"], "s2") is None or summary_before is None


def test_memory_search_tool_is_subject_scoped(env) -> None:
    _config(env, mode="persistent")
    llm = _llm(env, chat=[{"text": "ok"}, {"text": "ok"}, {"calls": [("memory_search", {"query": "anime"})]}, {"text": "Te gusta el anime."}])
    _chat(env, "me gusta el anime", user="ana")
    _chat(env, "hola", session="s-b", user="bruno")
    reply = _chat(env, "que sabes de mis gustos? busca", session="s-b2", user="bruno")
    tool_msg = [m for m in llm.chat_requests[-1]["messages"] if m["role"] == "tool"][0]["content"]
    assert json.loads(tool_msg)["total"] == 0 and reply["tool_calls"][0]["name"] == "memory_search"


# -------------------------------------------------------------- compactacion


def test_compaction_keeps_exact_data_reduces_tokens_and_tool_path_uses_summary(env) -> None:
    _config(env, mode="persistent", window_tokens=500)
    llm = _llm(env, chat=[{"text": "Respuesta " + "x" * 300}] * 14,
               compaction={"objetivo": "Coordinar una compra", "decisiones": ["Pagar con transferencia"], "datos_exactos": ["pedido 99812"],
                           "pendientes": ["Enviar factura"], "acciones_realizadas": [], "contexto": "Cliente pide factura."})
    _chat(env, "Mi correo es felipe.compras@acme.cl y el pedido es 99812. " + "contexto " * 60)
    for index in range(6):
        _chat(env, f"Mensaje {index}: " + "detalle " * 80)
    row = env["memory"].store.get_summary("org-f15", env["agent_id"], "s1")
    summary = row["summary"]
    assert "felipe.compras@acme.cl" in summary["datos_exactos"] and "pedido 99812" in summary["datos_exactos"]
    assert summary["objetivo"] == "Coordinar una compra" and row["tokens_after"] < row["tokens_before"] and row["version"] >= 1
    system = llm.chat_requests[-1]["messages"][0]["content"]
    assert "Resumen de la conversacion anterior" in system and "felipe.compras@acme.cl" in system
    sent = [m["content"] for m in llm.chat_requests[-1]["messages"][1:]]
    assert not any("felipe.compras@acme.cl" in text for text in sent)  # el turno antiguo ya no va completo
    view = env["client"].get(f"/internal/ai/agents/{env['agent_id']}/conversations/s1/summary", headers=env["internal"]).json()
    assert "felipe.compras@acme.cl" in view["summary"]["datos_exactos"]
    older, recent = split_window([("user", "a" * 4000), ("assistant", "b" * 40), ("user", "c" * 40)], 100)
    assert len(older) == 1 and len(recent) == 2
    assert "2026-12-15" in exact_data("la fecha es 2026-12-15 y el monto $12.500")


# ---------------------------------------------------------------- recordatorio


def test_memory_due_trigger_fires_once(env) -> None:
    _config(env, mode="persistent")
    _llm(env, chat=[{"text": "ok"}])
    _chat(env, "El lunes 30 tengo reunion con Camila")
    graph = {"nodes": [{"id": "t", "type": "trigger.memory_due", "name": "Vence", "config": {"lead_minutes": 60 * 24 * 8, "types": ["evento"]}},
                       {"id": "e", "type": "logic.end", "name": "Fin", "config": {"response": {"aviso": "{{ $input.memory.content }}"}}}],
             "edges": [{"id": "x", "source": "t", "target": "e"}]}
    resp = env["client"].put("/internal/ai/runtime/flows/flow-recordatorio/triggers", headers=env["internal"],
                             json={"version": 1, "definition": graph, "flow_name": "Recordatorio"})
    assert resp.status_code == 200 and resp.json()["registered"][0]["provider"] == "memory", resp.text
    store = env["runtime"].connection_service.store
    registrations = store.list_registrations(provider="memory")
    fired: list = []
    assert env["memory"].scan_due(registrations, lambda reg, payload: fired.append(payload)) == 1
    assert env["memory"].scan_due(registrations, lambda reg, payload: fired.append(payload)) == 0
    payload = fired[0]
    assert payload["memory"]["topic"] == "trabajo/reuniones" and payload["due_label"] == "30/11/2026 15:00" and payload["subject"]["subject_id"] == "u-test"
    from clasificacion_langchain.connectors.triggers import build_flow_runner

    result = build_flow_runner(env["runtime"])(registrations[0], payload)
    assert result["status"] == "completed" and result["output"]["aviso"] == "El usuario tiene una reunion con Camila."
    other_tenant = [dict(registrations[0], company_id="otra-empresa")]
    assert env["memory"].scan_due(other_tenant, lambda reg, payload: fired.append(payload)) == 0
    assert re.match(r"^nlid_", env["client"].post(f"/internal/ai/agents/{env['agent_id']}/memory/identity-secret/rotate",
                                                  headers=env["internal"]).json()["identity"]["secret_once"])


def test_persistent_memory_tells_the_agent_it_remembers_even_without_memories(env) -> None:
    memory, agent = env["memory"], _agent(env)
    subject = MemorySubject("console", "u-test", True)
    _config(env, mode="persistent")
    context = memory.prepare_turn(agent, session_id="s-nota", subject=subject, channel="mobile", message="mi amigo Juan cumple el lunes")
    # Sin recuerdos todavia, el agente igual sabe que lo que le cuentan se guarda (antes se negaba a "guardar datos personales").
    assert "Tienes memoria persistente" in context["block"] and "salud" in context["block"]
    # La nota lista solo lo que la configuracion excluye: lo habilitado deja de aparecer; las claves siempre.
    _config(env, mode="persistent", sensitive_allowed=["salud", "religion", "politica", "documentos_identidad", "orientacion_sexual"])
    block = memory.prepare_turn(agent, session_id="s-nota", subject=subject, channel="mobile", message="hola")["block"]
    assert "salud" not in block and "contraseñas y tokens" in block and "números de cuentas" in block
    _config(env, mode="session")
    assert "Tienes memoria persistente" not in memory.prepare_turn(agent, session_id="s-nota2", subject=subject, channel="mobile", message="hola")["block"]
