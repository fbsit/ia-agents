"""VoiceService: un turno de voz = voz -> texto -> el MISMO chat del agente -> texto -> voz.

El agente responde por `AgentService.chat(channel="voice")`, asi que la voz hereda todo: RAG,
memoria, herramientas, skills, auditoria y conversaciones en vivo. Lo propio de la voz es la
forma: el rol lo decide la configuracion del agente y la respuesta se acorta para leerse en voz alta.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from typing import Any, Callable

from . import providers
from .settings import VOICE_ROLES, VoiceSettingsStore
from clasificacion_langchain.settings.llm_keys import tenant_scope

logger = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # ~5 min de WAV 16 kHz mono
MAX_TEXT_CHARS = 2000


class VoiceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


class VoiceService:
    def __init__(self, agent_service: Any, settings: VoiceSettingsStore,
                 api_key_for: Callable[[str], str | None] | None = None) -> None:
        self.agent_service = agent_service
        self.settings = settings
        self.api_key_for = api_key_for or (lambda company_id: None)

    # ------------------------------------------------------------ configuracion
    def catalog(self) -> dict[str, Any]:
        return {
            "voices": [{"id": v.id, "label": v.label, "gender": v.gender, "accent": v.accent} for v in providers.EDGE_VOICES],
            "roles": [{"key": key, "label": label} for key, label in VOICE_ROLES.items()],
            "engine": providers.engine_status(),
        }

    def config(self, agent: Any) -> dict[str, Any]:
        return self.settings.get(agent)

    def save_config(self, agent: Any, raw: dict[str, Any], user_id: str | None) -> dict[str, Any]:
        return self.settings.save(agent, raw, user_id)

    def role_for(self, agent: Any, channel: str | None) -> str | None:
        """Resolver de rol para role_knowledge: solo decide en el canal voice."""
        if (channel or "").strip().lower() != "voice":
            return None
        return self.settings.get(agent)["role"]

    # ------------------------------------------------------------ piezas
    @staticmethod
    def decode_audio(audio_base64: str) -> bytes:
        try:
            audio = base64.b64decode(audio_base64 or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise VoiceError("Audio invalido (se espera base64)") from exc
        if len(audio) < 1000:
            raise VoiceError("El audio es demasiado corto: manten apretado mientras hablas")
        if len(audio) > MAX_AUDIO_BYTES:
            raise VoiceError("El audio es demasiado largo (maximo ~5 minutos)", status_code=413)
        return audio

    def transcribe(self, agent: Any, audio_base64: str, mime_type: str) -> dict[str, Any]:
        audio = self.decode_audio(audio_base64)
        started = time.perf_counter()
        try:
            with tenant_scope(agent.company_id):
                text, provider = providers.transcribe(audio, mime_type or "audio/wav", self.api_key_for(agent.company_id))
        except providers.VoiceProviderError as exc:
            raise VoiceError(str(exc), status_code=502) from exc
        return {"text": text, "provider": provider, "ms": _ms(started)}

    def speak(self, agent: Any, text: str, *, voice: str | None = None, rate: int | None = None,
              rest_note: str = "Te dejé el resto en pantalla.") -> dict[str, Any]:
        config = self.settings.get(agent)
        spoken = providers.speakable(text, int(config["max_spoken_chars"]), rest_note)
        if not spoken:
            raise VoiceError("No hay texto para leer")
        started = time.perf_counter()
        try:
            with tenant_scope(agent.company_id):
                audio = providers.synthesize(spoken, voice or config["voice"], config["rate"] if rate is None else int(rate),
                                             self.api_key_for(agent.company_id))
        except providers.VoiceProviderError as exc:
            raise VoiceError(str(exc), status_code=502) from exc
        return {"spoken_text": spoken, "audio_base64": base64.b64encode(audio.data).decode("ascii"), "mime_type": audio.mime_type,
                "provider": audio.provider, "voice": audio.voice, "ms": _ms(started)}

    # ------------------------------------------------------------ turno
    def turn(self, agent: Any, *, company_id: str, session_id: str, user_id: str, audio_base64: str | None = None,
             mime_type: str | None = None, text: str | None = None, preview: bool = False, speak: bool = True,
             subject: Any = None) -> dict[str, Any]:
        config = self.settings.get(agent)
        if not config["enabled"] and not preview:
            raise VoiceError("El canal de voz no esta habilitado para este agente (Agente > Voz)", status_code=409)
        started = time.perf_counter()
        timings: dict[str, int] = {}
        stt_provider = None
        if text and text.strip():
            message = text.strip()[:MAX_TEXT_CHARS]
        elif audio_base64:
            heard = self.transcribe(agent, audio_base64, mime_type or "audio/wav")
            message, stt_provider, timings["stt"] = heard["text"], heard["provider"], heard["ms"]
            if not message:
                raise VoiceError("No se entendio nada. Intenta de nuevo, un poco mas cerca del microfono.", status_code=422)
        else:
            raise VoiceError("Envia audio o texto")

        chat_started = time.perf_counter()
        answer = self.agent_service.chat(
            agent=agent, message=message, company_id=company_id, session_id=session_id, external_user_id=user_id,
            channel="voice", subject=subject,
        )
        timings["agent"] = _ms(chat_started)

        speech: dict[str, Any] | None = None
        speech_error: str | None = None
        if speak and (answer.answer or "").strip():
            try:
                speech = self.speak(agent, answer.answer)
                timings["tts"] = speech.pop("ms")
            except VoiceError as exc:  # sin voz el turno igual vale: la respuesta queda en texto
                speech_error = str(exc)
        timings["total"] = _ms(started)
        logger.info("voice_turn agent_id=%s session_id=%s stt=%s tts=%s ms=%s", agent.agent_id, session_id, stt_provider,
                    (speech or {}).get("provider"), timings)
        return {
            "agent_id": agent.agent_id,
            "session_id": session_id,
            "transcript": message,
            "stt_provider": stt_provider,
            "answer": answer.answer,
            "speech": speech,
            "speech_error": speech_error,
            "role": config["role"],
            "route": answer.route,
            "response_mode": answer.response_mode,
            "sources": list(answer.sources or []),
            "tool_calls": list(answer.tool_calls or []),
            "display_blocks": list(answer.display_blocks or []),
            "pending_action": answer.pending_action,
            "timings_ms": timings,
        }
