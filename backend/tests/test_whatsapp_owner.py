"""El dueno del agente por WhatsApp: canal mobile, botones para decidir y avisos al celular (Graph API simulada)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from test_fase24_whatsapp import APP_SECRET, PHONE, _create, _signed, env  # noqa: F401,E402 - env es el fixture

from clasificacion_langchain.agents.role_knowledge import build_role_context  # noqa: E402
from clasificacion_langchain.channels.whatsapp_connections import WhatsAppConnectionError, get_service, normalize_numbers  # noqa: E402
from clasificacion_langchain.channels.whatsapp_owner import OwnerNotifier, pending_buttons  # noqa: E402
from clasificacion_langchain.rag.generation import channel_length_limits  # noqa: E402

OWNER = "56911112222"
STRANGER = "56987654321"


def _message(message_id: str, sender: str, text: str = "Que tengo hoy en el calendario?") -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": PHONE},
        "messages": [{"from": sender, "id": message_id, "type": "text", "text": {"body": text}}]}}]}]}


def _button(message_id: str, sender: str, button_id: str) -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": PHONE},
        "messages": [{"from": sender, "id": message_id, "type": "interactive",
                      "interactive": {"type": "button_reply", "button_reply": {"id": button_id, "title": "Aprobar"}}}]}}]}]}


def _post(env, payload: dict) -> dict:
    key = get_service().store.get(env["connection"]["connection_id"])["app_key"]
    body = json.dumps(payload).encode()
    response = env["client"].post(f"/webhooks/whatsapp/{key}", content=body, headers=_signed(body))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture()
def owner_env(env):  # noqa: F811
    env["connection"] = _create(env, owner_numbers=f"+{OWNER[:2]} {OWNER[2:]}")
    calls: list[dict] = []
    reply = {"answer": "Hoy tienes reunion con Cuprum a las 10:00.", "pending_action": None}

    def chat(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(answer=reply["answer"], pending_action=reply["pending_action"])

    env["runtime"].agent_service.chat = chat
    env["calls"], env["reply"] = calls, reply
    return env


def _sent(env) -> list[dict]:
    return [json.loads(request.content) for request in env["graph"].requests
            if request.method == "POST" and not request.url.path.endswith("/media")]


def test_owner_numbers_are_normalized_and_validated(owner_env) -> None:
    assert owner_env["connection"]["owner_numbers"] == [OWNER] and owner_env["connection"]["owner_mode"] is True
    assert normalize_numbers("56911112222, +56 9 3333 4444") == ["56911112222", "56933334444"]
    with pytest.raises(WhatsAppConnectionError):
        normalize_numbers("123")


def test_owner_gets_the_mobile_channel_and_a_stranger_stays_a_customer(owner_env) -> None:
    assert _post(owner_env, _message("wamid.o1", OWNER))["sent"] == 1
    call = owner_env["calls"][-1]
    assert call["channel"] == "mobile" and call["origin"] == "whatsapp_owner" and call["subject"].kind in {"console", "phone"}
    assert _sent(owner_env)[-1]["text"]["body"].startswith("Hoy tienes reunion")

    _post(owner_env, _message("wamid.s1", STRANGER))
    assert owner_env["calls"][-1]["channel"] == "whatsapp"  # cualquier otro numero sigue siendo cliente


def test_without_app_secret_nobody_is_owner(env) -> None:  # noqa: F811
    env["connection"] = _create(env, owner_numbers=OWNER, secrets={"access_token": "EAAG-token-permanente-largo"})
    assert env["connection"]["owner_mode"] is False and any("App Secret" in w for w in env["connection"]["warnings"])
    calls: list[dict] = []
    env["runtime"].agent_service.chat = lambda **kwargs: calls.append(kwargs) or SimpleNamespace(answer="hola", pending_action=None)
    key = get_service().store.get(env["connection"]["connection_id"])["app_key"]
    body = json.dumps(_message("wamid.n1", OWNER)).encode()
    env["client"].post(f"/webhooks/whatsapp/{key}", content=body, headers={"Content-Type": "application/json"})
    assert calls[-1]["channel"] == "whatsapp"


def test_pending_actions_come_with_buttons(owner_env) -> None:
    owner_env["reply"].update(answer="Voy a responder el correo de Cuprum.", pending_action={"action_id": "act_123456", "risk": []})
    _post(owner_env, _message("wamid.o2", OWNER, "responde el correo de Cuprum"))
    interactive = _sent(owner_env)[-1]["interactive"]
    assert [b["reply"]["id"] for b in interactive["action"]["buttons"]] == ["cfm:act_123456", "cnl:act_123456"]
    assert [b["id"] for b in pending_buttons({"action_id": "act_9", "risk": ["sensible"]})] == ["apr:act_9", "rej:act_9"]


def test_buttons_run_exactly_the_decision_and_only_for_the_owner(owner_env) -> None:
    decided: list[tuple] = []
    runtime = owner_env["runtime"]
    runtime.agent_service.resolve_action_turn = lambda **k: decided.append(("action", k["action_id"], k["decision"], k["channel"])) or \
        SimpleNamespace(answer="Listo, envie el correo.")
    runtime.task_service = SimpleNamespace(
        approve=lambda agent, task_id, decided_by=None: decided.append(("task", task_id, decided_by)) or {"title": "Comparar", "executor": "local"},
        reject=lambda agent, task_id, decided_by=None: {"title": "Comparar"})
    runtime.routine_service.decide = lambda agent, action_id, decision, decided_by=None: decided.append(("inbox", action_id, decision)) or \
        {"status": "aprobada", "answer": "Evento cancelado."}

    _post(owner_env, _button("wamid.b1", OWNER, "cfm:act_123456"))
    _post(owner_env, _button("wamid.b2", OWNER, "tap:tsk_abcdef123"))
    _post(owner_env, _button("wamid.b3", OWNER, "apr:act_777777"))
    assert decided == [("action", "act_123456", "confirm", "mobile"), ("task", "tsk_abcdef123", f"whatsapp:{OWNER}"),
                       ("inbox", "act_777777", "approve")]
    assert "Claude Code" in _sent(owner_env)[-2]["text"]["body"]

    before = len(_sent(owner_env))
    _post(owner_env, _button("wamid.b4", STRANGER, "apr:act_777777"))  # un cliente no decide nada
    assert len(decided) == 3 and len(_sent(owner_env)) == before
    _post(owner_env, _button("wamid.b5", OWNER, "rm -rf"))
    assert "No reconozco" in _sent(owner_env)[-1]["text"]["body"]


def test_notices_reach_the_owner_only_inside_the_24h_window(owner_env) -> None:
    service = get_service()
    row = service.store.get(owner_env["connection"]["connection_id"])
    now = [1_800_000_000.0]
    notifier = OwnerNotifier(service, clock=lambda: now[0])
    agent_id, company_id = row["agent_id"], row["company_id"]
    assert notifier(company_id, agent_id, "Plan listo", "1. Buscar", None) == 0  # nunca escribio: fuera de la ventana

    service.store.touch_owner(row["connection_id"], OWNER, now=int(now[0]))
    actions = [{"id": "tap:tsk_1234567", "title": "Aprobar plan"}, {"id": "trj:tsk_1234567", "title": "Rechazar"}]
    assert notifier(company_id, agent_id, "Plan listo", "1. Buscar proveedores", actions) == 1
    sent = _sent(owner_env)[-1]
    assert sent["to"] == OWNER and sent["interactive"]["action"]["buttons"][0]["reply"]["id"] == "tap:tsk_1234567"
    now[0] += 25 * 3600
    assert notifier(company_id, agent_id, "Aviso", "otro", None) == 0


def test_routine_store_notifies_listeners_with_buttons(owner_env) -> None:
    store = owner_env["runtime"].routine_service.store
    heard: list = []
    store.listeners.append(lambda *args: heard.append(args))
    store.notify("acme", "ag_1", None, "Propuesta", "Responder correo", actions=[{"id": "apr:act_1234567", "title": "Aprobar"}])
    assert heard[-1][2:] == ("Propuesta", "Responder correo", [{"id": "apr:act_1234567", "title": "Aprobar"}])


def test_mobile_channel_is_an_owner_channel_with_long_answers() -> None:
    from clasificacion_langchain.routines.agent_tools import OWNER_CHANNELS as routine_channels
    from clasificacion_langchain.tasks.agent_tools import OWNER_CHANNELS as task_channels

    assert "mobile" in routine_channels and "mobile" in task_channels
    assert channel_length_limits("mobile") == (3500, 45)
    agent = SimpleNamespace(agent_id="a", company_id="c", objective="", tone="", name="Jarvis")
    context = build_role_context(agent, "mobile")
    assert context.role_key == "personal_assistant" and "WhatsApp del dueno" in context.runtime_context
    assert "voz alta" not in context.runtime_context and "vendedor" not in context.runtime_context


def test_meta_failure_on_buttons_falls_back_to_text(owner_env) -> None:
    owner_env["reply"].update(answer="Voy a mover tu reunion.", pending_action={"action_id": "act_555555", "risk": []})
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if b"interactive" in request.content:
            return httpx.Response(400, json={"error": {"message": "Interactive not allowed", "code": 131009}})
        return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.t"}]})

    get_service().transport = httpx.MockTransport(handle)
    _post(owner_env, _message("wamid.o9", OWNER, "mueve la reunion"))
    assert "decide en la consola" in json.loads(calls[-1].content)["text"]["body"]


def test_owner_only_connection_ignores_every_other_number(owner_env) -> None:
    connection_id = owner_env["connection"]["connection_id"]
    resp = owner_env["client"].put(f"/internal/ai/connections/whatsapp/{connection_id}", headers=owner_env["internal"], json={"owner_only": True})
    assert resp.status_code == 200 and resp.json()["owner_only"] is True
    assert resp.json()["owner_numbers"] == [OWNER]  # guardar solo el interruptor conserva el resto

    result = _post(owner_env, _message("wamid.x1", STRANGER))
    # Un extrano no llega al agente: sin chat, sin respuesta y sin memoria.
    assert result["processed"] == 1 and result["sent"] == 0 and owner_env["calls"] == [] and _sent(owner_env) == []

    assert _post(owner_env, _message("wamid.x2", OWNER))["sent"] == 1
    assert owner_env["calls"][-1]["channel"] == "mobile"


class _FakeVoice:
    def __init__(self, spoken_text: str = "Hoy tienes reunion con Cuprum a las 10:00.", fail: bool = False) -> None:
        self.spoken_text, self.fail, self.calls = spoken_text, fail, []

    def speak(self, agent, text, **kwargs):
        self.calls.append((text, kwargs))
        if self.fail:
            raise RuntimeError("tts caido")
        import base64
        return {"spoken_text": self.spoken_text, "audio_base64": base64.b64encode(b"ID3-mp3").decode(), "mime_type": "audio/mpeg",
                "provider": "edge"}


def _voice_note(env, voice):
    from clasificacion_langchain.channels.whatsapp_owner import handle_owner_message

    env["runtime"].voice_service = voice
    agent = env["runtime"].agent_service.repository.get_agent(env["agent_id"]) if hasattr(env["runtime"].agent_service.repository, "get_agent") else None
    agent = agent or env["runtime"].agent_service.get_agent(env["agent_id"])
    incoming = SimpleNamespace(message_type="audio", text="que tengo hoy", from_number=OWNER, session_id=OWNER, phone_number_id=PHONE)
    return handle_owner_message(env["runtime"], agent, incoming, get_service().store.by_phone(PHONE))


def test_a_voice_note_from_the_owner_is_answered_with_a_voice_note(owner_env) -> None:
    voice = _FakeVoice()
    assert _voice_note(owner_env, voice)
    sent = _sent(owner_env)
    audio = [body for body in sent if body.get("type") == "audio"]
    assert audio and audio[-1]["audio"] == {"id": "media.123"} and audio[-1]["to"] == OWNER
    assert not [body for body in sent if body.get("type") == "text"]  # respuesta corta: solo el audio
    assert voice.calls[0][1]["rest_note"] == "Te dejé el resto por escrito."


def test_long_answers_add_the_full_text_and_a_tts_failure_falls_back_to_text(owner_env) -> None:
    assert _voice_note(owner_env, _FakeVoice(spoken_text="Primera parte. Te dejé el resto por escrito."))
    kinds = [body.get("type") for body in _sent(owner_env)]
    assert kinds[-2:] == ["audio", "text"]

    owner_env["graph"].requests.clear()
    assert _voice_note(owner_env, _FakeVoice(fail=True))
    assert [body.get("type") for body in _sent(owner_env)] == ["text"]
