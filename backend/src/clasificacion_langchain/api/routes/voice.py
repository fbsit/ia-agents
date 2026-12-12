"""
Fase 25: canal de voz del agente (gateway firmado, /api/internal/ai/...).

- GET  /voice/catalog                        voces, roles y estado del motor de voz
- GET  /agents/{agent_id}/voice/config       configuracion de voz del agente
- PUT  /agents/{agent_id}/voice/config
- POST /agents/{agent_id}/voice/turn         audio (base64) o texto -> chat del agente -> respuesta + audio
- POST /agents/{agent_id}/voice/speak        texto -> audio (muestra de voz, respuestas de Claude Code en Jarvis)
- POST /agents/{agent_id}/voice/transcribe   audio -> texto (Jarvis decide si va al agente o a Claude Code)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from clasificacion_langchain.channels.voice import VoiceConfigError, VoiceError

from ..dependencies import get_runtime
from .internal import _resolve_internal_agent, internal_context
from clasificacion_langchain.api.support.versioning import tracked

router = APIRouter(prefix="/internal/ai", tags=["voice"])


class VoiceConfigPayload(BaseModel):
    enabled: bool = False
    role: str = "web_support_seller"
    voice: str = "es-CL-LorenzoNeural"
    rate: int = 0
    max_spoken_chars: int = 600
    greeting: str = ""


class VoiceTurnPayload(BaseModel):
    audio_base64: str | None = None
    mime_type: str | None = "audio/wav"
    text: str | None = Field(default=None, max_length=2000)
    session_id: str | None = Field(default=None, max_length=200)
    preview: bool = False  # prueba desde la consola: permitido aunque el canal este deshabilitado
    speak: bool = True


class VoiceSpeakPayload(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str | None = None
    rate: int | None = None


class VoiceTranscribePayload(BaseModel):
    audio_base64: str = Field(min_length=4)
    mime_type: str | None = "audio/wav"


def _voice(runtime: Any) -> Any:
    service = getattr(runtime, "voice_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="El canal de voz no esta disponible en este motor")
    return service


def _call(fn):
    try:
        return fn()
    except VoiceConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VoiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/voice/catalog")
def voice_catalog(request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    return _voice(get_runtime(request)).catalog()


@router.get("/agents/{agent_id}/voice/config")
def get_voice_config(agent_id: str, request: Request, context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    return _voice(runtime).config(agent)


@router.put("/agents/{agent_id}/voice/config")
def save_voice_config(agent_id: str, payload: VoiceConfigPayload, request: Request,
                      context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    service = _voice(runtime)
    return _call(lambda: tracked(runtime, agent, "voice", user_id, lambda: service.save_config(agent, payload.model_dump(), user_id)))


@router.post("/agents/{agent_id}/voice/turn")
def voice_turn(agent_id: str, payload: VoiceTurnPayload, request: Request,
               context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, user_id, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    service = _voice(runtime)
    from clasificacion_langchain.memory import MemorySubject

    session_id = (payload.session_id or f"voice-{user_id}").strip()
    return _call(lambda: service.turn(
        agent, company_id=company_id, session_id=session_id, user_id=user_id, audio_base64=payload.audio_base64,
        mime_type=payload.mime_type, text=payload.text, preview=payload.preview, speak=payload.speak,
        # Igual que el Playground: la persona es el usuario autenticado del gateway.
        subject=MemorySubject("console", user_id, True),
    ))


@router.post("/agents/{agent_id}/voice/speak")
def voice_speak(agent_id: str, payload: VoiceSpeakPayload, request: Request,
                context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    service = _voice(runtime)
    return _call(lambda: service.speak(agent, payload.text, voice=payload.voice, rate=payload.rate))


@router.post("/agents/{agent_id}/voice/transcribe")
def voice_transcribe(agent_id: str, payload: VoiceTranscribePayload, request: Request,
                     context: tuple[str, str, str, str] = Depends(internal_context)) -> dict:
    company_id, org_id, _, _ = context
    runtime = get_runtime(request)
    agent = _resolve_internal_agent(runtime, company_id, org_id, agent_id)
    service = _voice(runtime)
    return _call(lambda: service.transcribe(agent, payload.audio_base64, payload.mime_type or "audio/wav"))
