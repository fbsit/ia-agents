"""Fase 25: canal de voz (proveedores con respaldo, configuracion por agente, rol por agente, turno y rutas)."""

from __future__ import annotations

import base64
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from clasificacion_langchain.agents import role_knowledge  # noqa: E402
from clasificacion_langchain.channels.voice import VoiceConfigError, VoiceError, VoiceService, VoiceSettingsStore  # noqa: E402
from clasificacion_langchain.channels.voice import providers  # noqa: E402
from clasificacion_langchain.rag.generation import enforce_channel_response_contract  # noqa: E402

AUDIO = base64.b64encode(b"RIFF" + b"\x00" * 4000).decode()


def _agent(agent_id: str = "agt1", company_id: str = "empresa-a") -> SimpleNamespace:
    return SimpleNamespace(agent_id=agent_id, company_id=company_id, org_id="org-a", objective="Vender zapatillas", tone="amable",
                           knowledge_dir=tempfile.gettempdir())


def _store() -> VoiceSettingsStore:
    return VoiceSettingsStore(Path(tempfile.gettempdir()) / f"fase25_{uuid4().hex}.db")


class FakeAgentService:
    def __init__(self, answer: str = "**Hola**, te recomiendo las [Runner](https://tienda.cl/runner). Cuestan $50.000.") -> None:
        self.calls: list[dict] = []
        self.answer = answer

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(answer=self.answer, route="rag_index", response_mode="llm", sources=["catalogo.md"], tool_calls=[],
                               display_blocks=[{"type": "artifact"}], pending_action=None)


@pytest.fixture
def fake_providers(monkeypatch):
    heard: list[tuple] = []
    spoken: list[tuple] = []

    def stt_ok(audio, mime, key):
        heard.append((len(audio), mime, key))
        return "que zapatillas me recomiendas"

    def stt_loading(audio, mime, key):
        raise providers.ProviderNotReady("cargando")

    def tts_broken(text, voice, rate, key):
        raise RuntimeError("servicio caido")

    def tts_ok(text, voice, rate, key):
        spoken.append((text, voice, rate))
        return providers.SpeechAudio(data=b"ID3mp3", mime_type="audio/mpeg", provider="fake", voice=voice)

    monkeypatch.setitem(providers.STT_PROVIDERS, "lento", stt_loading)
    monkeypatch.setitem(providers.STT_PROVIDERS, "ok", stt_ok)
    monkeypatch.setitem(providers.TTS_PROVIDERS, "roto", tts_broken)
    monkeypatch.setitem(providers.TTS_PROVIDERS, "ok", tts_ok)
    monkeypatch.setenv("VOICE_STT", "lento,ok")
    monkeypatch.setenv("VOICE_TTS", "roto,ok")
    return SimpleNamespace(heard=heard, spoken=spoken)


# ------------------------------------------------------------------ proveedores
def test_chains_skip_unready_and_failing_providers(fake_providers) -> None:
    assert providers.transcribe(b"x" * 2000, "audio/wav", "sk-tenant") == ("que zapatillas me recomiendas", "ok")
    assert fake_providers.heard[0][2] == "sk-tenant"  # la clave del tenant llega al proveedor
    audio = providers.synthesize("hola", "es-CL-CatalinaNeural", 10)
    assert audio.provider == "fake" and fake_providers.spoken == [("hola", "es-CL-CatalinaNeural", 10)]


def test_chain_reports_every_failure(monkeypatch) -> None:
    monkeypatch.setenv("VOICE_TTS", "noexiste")
    with pytest.raises(providers.VoiceProviderError, match="noexiste: desconocido"):
        providers.synthesize("hola", "es-CL-LorenzoNeural", 0)


def test_speakable_strips_markdown_urls_and_caps_length() -> None:
    text = "## Resumen\n- **Runner**: $50.000 en https://tienda.cl/x\n- `Trail` | 60.000\n[ver](https://a.cl)"
    spoken = providers.speakable(text)
    assert "**" not in spoken and "#" not in spoken and "http" not in spoken and "`" not in spoken
    assert "el enlace en pantalla" in spoken and "ver" in spoken
    long_text = ". ".join(f"Frase numero {i} con algo de contenido" for i in range(60))
    capped = providers.speakable(long_text, 300)
    assert len(capped) < 360 and capped.endswith("Te dejé el resto en pantalla.")


def test_chileno_provider_is_not_ready_until_loaded() -> None:
    model = providers.ChileanWhisper()
    model.error = "sin torch"  # evita disparar la carga real en el test
    with pytest.raises(providers.ProviderNotReady, match="sin torch"):
        model.transcribe(b"x", "audio/wav", None)


# ------------------------------------------------------------------ configuracion
def test_config_defaults_validation_and_tenant_isolation() -> None:
    store = _store()
    agent = _agent()
    assert store.get(agent)["enabled"] is False and store.get(agent)["voice"] == "es-CL-LorenzoNeural"
    saved = store.save(agent, {"enabled": True, "role": "personal_assistant", "voice": "es-CL-CatalinaNeural", "rate": 99,
                               "max_spoken_chars": 10}, "u1")
    assert saved["rate"] == 30 and saved["max_spoken_chars"] == 200 and saved["updated_by"] == "u1"
    with pytest.raises(VoiceConfigError, match="Voz no disponible"):
        store.save(agent, {"voice": "en-US-Fake"}, "u1")
    with pytest.raises(VoiceConfigError, match="Rol"):
        store.save(agent, {"role": "hacker"}, "u1")
    # misma fila, otro tenant: no se filtra la configuracion
    assert store.get(_agent(company_id="otra-empresa"))["enabled"] is False


def test_agent_decides_role_on_voice_channel_only() -> None:
    service = VoiceService(FakeAgentService(), _store())
    seller, jarvis = _agent("vendedor"), _agent("jarvis")
    service.save_config(jarvis, {"enabled": True, "role": "personal_assistant"}, "u1")
    role_knowledge.set_role_resolver(service.role_for)
    try:
        assert role_knowledge.resolve_role(seller, "voice") == "web_support_seller"  # por defecto: no deja de vender
        assert role_knowledge.resolve_role(jarvis, "voice") == "personal_assistant"
        assert role_knowledge.resolve_role(jarvis, "whatsapp") == "whatsapp_seller"  # otros canales: regla de siempre
        context = role_knowledge.build_role_context(seller, "voice")
        assert context.role_key == "web_support_seller" and "Canal actual: voice." in context.runtime_context
        assert "en voz alta" in context.runtime_context
    finally:
        role_knowledge.set_role_resolver(None)
    assert role_knowledge.resolve_role(seller, "voice") == "personal_assistant"  # sin resolver: comportamiento previo


def test_voice_response_contract_is_short() -> None:
    long_answer = " ".join(["Esta es una respuesta bastante larga."] * 40)
    assert len(enforce_channel_response_contract(long_answer, channel="voice")) <= 480


# ------------------------------------------------------------------ turno
def test_turn_runs_agent_chat_on_voice_channel_and_speaks(fake_providers) -> None:
    agent_service = FakeAgentService()
    service = VoiceService(agent_service, _store(), api_key_for=lambda company: f"key-{company}")
    agent = _agent()
    with pytest.raises(VoiceError, match="no esta habilitado") as disabled:
        service.turn(agent, company_id="empresa-a", session_id="s1", user_id="u1", audio_base64=AUDIO)
    assert disabled.value.status_code == 409

    result = service.turn(agent, company_id="empresa-a", session_id="s1", user_id="u1", audio_base64=AUDIO, preview=True)
    call = agent_service.calls[0]
    assert call["channel"] == "voice" and call["message"] == "que zapatillas me recomiendas" and call["session_id"] == "s1"
    assert result["transcript"] == "que zapatillas me recomiendas" and result["stt_provider"] == "ok"
    assert result["speech"]["provider"] == "fake" and base64.b64decode(result["speech"]["audio_base64"]) == b"ID3mp3"
    spoken_text = fake_providers.spoken[0][0]
    assert "**" not in spoken_text and "https" not in spoken_text
    assert result["display_blocks"] == [{"type": "artifact"}] and result["sources"] == ["catalogo.md"]
    assert set(result["timings_ms"]) == {"stt", "agent", "tts", "total"}
    assert fake_providers.heard[0][2] == "key-empresa-a"


def test_turn_with_text_skips_stt_and_survives_tts_failure(monkeypatch) -> None:
    monkeypatch.setenv("VOICE_TTS", "noexiste")
    agent_service = FakeAgentService(answer="Listo.")
    service = VoiceService(agent_service, _store())
    agent = _agent()
    service.save_config(agent, {"enabled": True}, "u1")
    result = service.turn(agent, company_id="empresa-a", session_id="s2", user_id="u1", text="hola")
    assert result["stt_provider"] is None and result["answer"] == "Listo." and result["speech"] is None
    assert "No se pudo generar la voz" in result["speech_error"]


def test_audio_validation() -> None:
    service = VoiceService(FakeAgentService(), _store())
    with pytest.raises(VoiceError, match="base64"):
        service.decode_audio("no es base64!!")
    with pytest.raises(VoiceError, match="corto"):
        service.decode_audio(base64.b64encode(b"x" * 10).decode())


# ------------------------------------------------------------------ rutas
def test_routes_resolve_tenant_and_map_errors(fake_providers, monkeypatch) -> None:
    from clasificacion_langchain.api.routes import voice as voice_routes

    agent_service = FakeAgentService()
    service = VoiceService(agent_service, _store())
    agent = _agent()
    monkeypatch.setattr(voice_routes, "_resolve_internal_agent", lambda runtime, company, org, agent_id: agent)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(voice_service=service)
    app.dependency_overrides[voice_routes.internal_context] = lambda: ("empresa-a", "org-a", "u1", "req-1")
    app.include_router(voice_routes.router, prefix="/api")
    http = TestClient(app)

    catalog = http.get("/api/internal/ai/voice/catalog").json()
    assert any(v["id"] == "es-CL-LorenzoNeural" for v in catalog["voices"]) and "engine" in catalog
    assert http.put("/api/internal/ai/agents/agt1/voice/config", json={"voice": "xx"}).status_code == 400
    saved = http.put("/api/internal/ai/agents/agt1/voice/config", json={"enabled": True, "role": "personal_assistant"}).json()
    assert saved["enabled"] is True and saved["role"] == "personal_assistant"

    turn = http.post("/api/internal/ai/agents/agt1/voice/turn", json={"audio_base64": AUDIO, "mime_type": "audio/wav"})
    assert turn.status_code == 200 and turn.json()["session_id"] == "voice-u1"
    assert agent_service.calls[-1]["subject"].kind == "console"
    assert http.post("/api/internal/ai/agents/agt1/voice/turn", json={}).status_code == 400
    speak = http.post("/api/internal/ai/agents/agt1/voice/speak", json={"text": "Hola Felipe"}).json()
    assert speak["provider"] == "fake" and speak["spoken_text"] == "Hola Felipe"
    heard = http.post("/api/internal/ai/agents/agt1/voice/transcribe", json={"audio_base64": AUDIO}).json()
    assert heard["text"] == "que zapatillas me recomiendas"
