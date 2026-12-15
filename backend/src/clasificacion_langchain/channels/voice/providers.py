"""Proveedores de voz del motor: voz -> texto (STT) y texto -> voz (TTS).

Cada direccion es una cadena configurable por entorno; si un proveedor falla o no esta listo
(p. ej. el modelo local cargando) se usa el siguiente:

    VOICE_STT=openai               # chileno (GPU local, opcional) | openai
    VOICE_TTS=edge,openai          # edge (gratis, no oficial) | openai

En Railway (sin GPU) se usa `openai`; `chileno` solo donde el motor corra con GPU y
requirements-voice-local.txt instalado.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

import httpx

from clasificacion_langchain.settings.llm_keys import env_key

logger = logging.getLogger(__name__)

OPENAI_URL = "https://api.openai.com/v1"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _chain(name: str, default: str) -> list[str]:
    return [item.strip().lower() for item in _env(name, default).split(",") if item.strip()]


class ProviderNotReady(RuntimeError):
    """El proveedor no puede atender ahora (sin clave, cargando, formato no soportado): se prueba el siguiente."""


class VoiceProviderError(RuntimeError):
    pass


@dataclass(slots=True)
class SpeechAudio:
    data: bytes
    mime_type: str
    provider: str
    voice: str


# ============================================================================ STT
DEFAULT_STT_PROMPT = (
    "Conversacion en espanol de Chile con un asistente. Nombres frecuentes: Jarvis, Claude Code, ClubHx, "
    "LangChain, LangGraph, Railway, FastAPI, Spring Boot, Next.js, WhatsApp, GitHub."
)


def _model_denied(response: httpx.Response) -> bool:
    return response.status_code in {400, 403, 404} and ("model_not_found" in response.text or "does not have access" in response.text)


def stt_openai(audio: bytes, mime_type: str, api_key: str | None) -> str:
    key = api_key or env_key("openai")
    if not key:
        raise ProviderNotReady("sin OPENAI_API_KEY")
    extension = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/webm": "webm", "audio/ogg": "ogg", "audio/mpeg": "mp3",
                 "audio/mp4": "m4a"}.get(mime_type.split(";")[0].strip().lower(), "wav")
    response = None
    for model in _chain("VOICE_OPENAI_STT_MODEL", "gpt-4o-mini-transcribe,whisper-1"):
        response = httpx.post(
            f"{OPENAI_URL}/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": (f"audio.{extension}", audio, mime_type)},
            data={"model": model, "language": "es", "prompt": _env("VOICE_STT_PROMPT", DEFAULT_STT_PROMPT), "response_format": "json"},
            timeout=60,
        )
        if not _model_denied(response):
            break
        logger.info("voice_stt_model_denied model=%s", model)
    if response is None or response.status_code >= 400:
        raise VoiceProviderError(f"OpenAI STT HTTP {getattr(response, 'status_code', '?')}: {getattr(response, 'text', '')[:200]}")
    return str(response.json().get("text") or "").strip()


class ChileanWhisper:
    """hablaip/whisper-large-v3-chileno-lora (Apache-2.0) sobre whisper-large-v3, en GPU si hay.

    Carga en segundo plano al arrancar el motor (~20 s con el modelo en cache; la primera vez descarga ~3 GB)
    y hace una inferencia de calentamiento. Mientras tanto la cadena usa el siguiente proveedor.
    Solo acepta WAV/FLAC/OGG (lo que decodifica soundfile); con WebM pasa al siguiente.
    """

    BASE = "openai/whisper-large-v3"
    ADAPTER = "hablaip/whisper-large-v3-chileno-lora"

    def __init__(self) -> None:
        self._model = None
        self._processor = None
        self._device = "cpu"
        self._dtype = None
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._loading = False
        self.error: str | None = None
        self.load_seconds: float | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def state(self) -> str:
        if self.ready:
            return f"listo ({self._device})"
        if self.error:
            return f"error: {self.error}"
        return "cargando" if self._loading else "sin cargar"

    def warmup_async(self) -> None:
        with self._lock:
            if self._loading or self.ready:
                return
            self._loading = True
        threading.Thread(target=self._load, name="voice-chileno-load", daemon=True).start()

    def _load(self) -> None:
        started = time.perf_counter()
        try:
            import numpy as np
            import torch
            from peft import PeftModel
            from transformers import WhisperForConditionalGeneration, WhisperProcessor
            from transformers.utils import logging as hf_logging

            hf_logging.set_verbosity_error()
            cuda = torch.cuda.is_available() and _env("VOICE_CHILENO_DEVICE", "auto") != "cpu"
            self._device = "cuda" if cuda else "cpu"
            self._dtype = torch.bfloat16 if cuda else torch.float32
            processor = WhisperProcessor.from_pretrained(self.BASE, language="spanish", task="transcribe")
            model = WhisperForConditionalGeneration.from_pretrained(self.BASE, torch_dtype=self._dtype)
            model.generation_config.language = "spanish"
            model.generation_config.task = "transcribe"
            model.generation_config.forced_decoder_ids = None
            model = PeftModel.from_pretrained(model, self.ADAPTER).merge_and_unload().to(self._device).eval()
            with torch.no_grad():  # calentamiento: compila kernels aqui y no en la primera frase
                silence = processor.feature_extractor(np.zeros(16000, dtype="float32"), sampling_rate=16000, return_tensors="pt")
                model.generate(input_features=silence.input_features.to(self._device, self._dtype), max_new_tokens=4)
            self._processor, self._model = processor, model
            self.load_seconds = round(time.perf_counter() - started, 1)
            logger.info("voice_chileno_ready device=%s s=%s", self._device, self.load_seconds)
        except Exception as exc:  # noqa: BLE001 - sin modelo local la cadena sigue con el siguiente
            self.error = f"{type(exc).__name__}: {exc}"[:300]
            logger.warning("voice_chileno_failed detail=%s", self.error)
        finally:
            self._loading = False

    def transcribe(self, audio: bytes, mime_type: str, api_key: str | None) -> str:  # noqa: ARG002
        if not self.ready:
            if not self._loading and self.error is None:
                self.warmup_async()
            raise ProviderNotReady(self.error or "modelo chileno cargando")
        import numpy as np
        import soundfile as sf
        import torch

        try:
            samples, samplerate = sf.read(io.BytesIO(audio), dtype="float32")
        except Exception as exc:  # noqa: BLE001 - p. ej. WebM del navegador: lo atiende el siguiente proveedor
            raise ProviderNotReady(f"formato no soportado por el modelo local ({mime_type})") from exc
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        if samplerate != 16000:
            positions = np.linspace(0, len(samples) - 1, int(len(samples) * 16000 / samplerate))
            samples = np.interp(positions, np.arange(len(samples)), samples).astype("float32")
        features = self._processor.feature_extractor(samples, sampling_rate=16000, return_tensors="pt").input_features
        with self._infer_lock, torch.no_grad():  # una GPU, una inferencia a la vez
            ids = self._model.generate(input_features=features.to(self._device, self._dtype), max_new_tokens=225)
        return self._processor.tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()


CHILENO = ChileanWhisper()

SttProvider = Callable[[bytes, str, "str | None"], str]
STT_PROVIDERS: dict[str, SttProvider] = {"openai": stt_openai, "chileno": CHILENO.transcribe}


# ============================================================================ TTS
@dataclass(frozen=True, slots=True)
class VoiceOption:
    id: str
    label: str
    gender: str
    accent: str


EDGE_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption("es-CL-LorenzoNeural", "Lorenzo", "masculina", "Chile"),
    VoiceOption("es-CL-CatalinaNeural", "Catalina", "femenina", "Chile"),
    VoiceOption("es-AR-TomasNeural", "Tomás", "masculina", "Argentina"),
    VoiceOption("es-AR-ElenaNeural", "Elena", "femenina", "Argentina"),
    VoiceOption("es-MX-JorgeNeural", "Jorge", "masculina", "México"),
    VoiceOption("es-MX-DaliaNeural", "Dalia", "femenina", "México"),
    VoiceOption("es-ES-AlvaroNeural", "Álvaro", "masculina", "España"),
    VoiceOption("es-ES-ElviraNeural", "Elvira", "femenina", "España"),
)
EDGE_VOICE_IDS = {voice.id for voice in EDGE_VOICES}
DEFAULT_VOICE = "es-CL-LorenzoNeural"
# Para el respaldo de OpenAI se elige una voz de genero parecido a la configurada.
OPENAI_VOICE_BY_GENDER = {"masculina": "onyx", "femenina": "nova"}


def tts_edge(text: str, voice: str, rate: int, api_key: str | None) -> SpeechAudio:  # noqa: ARG001
    try:
        import edge_tts
    except ImportError as exc:
        raise ProviderNotReady("falta el paquete edge-tts") from exc

    async def collect() -> bytes:
        communicate = edge_tts.Communicate(text, voice if voice in EDGE_VOICE_IDS else DEFAULT_VOICE, rate=f"{rate:+d}%")
        return b"".join([chunk["data"] async for chunk in communicate.stream() if chunk["type"] == "audio"])

    data = asyncio.run(collect())
    if not data:
        raise VoiceProviderError("edge-tts no devolvio audio")
    return SpeechAudio(data=data, mime_type="audio/mpeg", provider="edge", voice=voice)


def tts_openai(text: str, voice: str, rate: int, api_key: str | None) -> SpeechAudio:
    key = api_key or env_key("openai")
    if not key:
        raise ProviderNotReady("sin OPENAI_API_KEY")
    gender = next((option.gender for option in EDGE_VOICES if option.id == voice), "masculina")
    openai_voice = _env("VOICE_OPENAI_VOICE") or OPENAI_VOICE_BY_GENDER[gender]
    instructions = _env("VOICE_OPENAI_TTS_INSTRUCTIONS", "Habla en espanol latino neutro, tono sereno, cercano y seguro; ritmo natural.")
    response = None
    for model in _chain("VOICE_OPENAI_TTS_MODEL", "gpt-4o-mini-tts,tts-1"):
        body: dict[str, object] = {"model": model, "voice": openai_voice, "input": text, "response_format": "mp3",
                                   "speed": max(0.5, min(2.0, 1 + rate / 100))}
        if model.startswith("gpt-4o"):
            body["instructions"] = instructions
        response = httpx.post(f"{OPENAI_URL}/audio/speech", headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
        if not _model_denied(response):
            break
        logger.info("voice_tts_model_denied model=%s", model)
    if response is None or response.status_code >= 400:
        raise VoiceProviderError(f"OpenAI TTS HTTP {getattr(response, 'status_code', '?')}: {getattr(response, 'text', '')[:200]}")
    return SpeechAudio(data=response.content, mime_type="audio/mpeg", provider="openai", voice=openai_voice)


TtsProvider = Callable[[str, str, int, "str | None"], SpeechAudio]
TTS_PROVIDERS: dict[str, TtsProvider] = {"edge": tts_edge, "openai": tts_openai}


# ===================================================================== texto hablado
_SPEECH_CLEANUP = [
    (re.compile(r"```.*?```", re.DOTALL), " "),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"https?://\S+"), "el enlace en pantalla"),
    (re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE), ""),
    (re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.MULTILINE), ""),
    (re.compile(r"\*\*|__|(?<!\w)[*_](?!\s)|(?<!\s)[*_](?!\w)"), ""),
    (re.compile(r"\s*\|\s*"), ", "),
    (re.compile(r"\s+"), " "),
]


def speakable(text: str, max_chars: int = 600, rest_note: str = "Te dejé el resto en pantalla.") -> str:
    """Texto apto para leer en voz alta: sin markdown ni URLs, y acotado (el detalle queda en pantalla)."""
    value = text or ""
    for pattern, replacement in _SPEECH_CLEANUP:
        value = pattern.sub(replacement, value)
    value = value.strip()
    if len(value) <= max_chars:
        return value
    cut = value[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    cut = cut[: end + 1] if end > max_chars * 0.5 else cut.rsplit(" ", 1)[0] + "."
    return f"{cut} {rest_note}"


# ====================================================================== cadenas
def stt_chain() -> list[str]:
    return _chain("VOICE_STT", "openai")


def tts_chain() -> list[str]:
    return _chain("VOICE_TTS", "edge,openai")


def transcribe(audio: bytes, mime_type: str, api_key: str | None = None) -> tuple[str, str]:
    errors: list[str] = []
    for name in stt_chain():
        provider = STT_PROVIDERS.get(name)
        if provider is None:
            errors.append(f"{name}: desconocido")
            continue
        try:
            return provider(audio, mime_type, api_key), name
        except ProviderNotReady as exc:
            errors.append(f"{name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - se prueba el siguiente
            logger.warning("voice_stt_failed provider=%s detail=%s", name, exc)
            errors.append(f"{name}: {exc}")
    raise VoiceProviderError("No se pudo transcribir: " + " | ".join(errors))


def synthesize(text: str, voice: str, rate: int, api_key: str | None = None) -> SpeechAudio:
    errors: list[str] = []
    for name in tts_chain():
        provider = TTS_PROVIDERS.get(name)
        if provider is None:
            errors.append(f"{name}: desconocido")
            continue
        try:
            return provider(text, voice, rate, api_key)
        except ProviderNotReady as exc:
            errors.append(f"{name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - se prueba el siguiente
            logger.warning("voice_tts_failed provider=%s detail=%s", name, exc)
            errors.append(f"{name}: {exc}")
    raise VoiceProviderError("No se pudo generar la voz: " + " | ".join(errors))


def warmup() -> None:
    if "chileno" in stt_chain():
        CHILENO.warmup_async()


def engine_status() -> dict[str, object]:
    return {
        "stt": stt_chain(),
        "tts": tts_chain(),
        "chileno": CHILENO.state if "chileno" in stt_chain() else "no usado",
        "chileno_load_seconds": CHILENO.load_seconds,
        "openai_key": bool(_env("OPENAI_API_KEY")),
    }
