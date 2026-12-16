"""Canal de voz (fase 25): voz -> texto -> chat del agente -> texto -> voz.

Proveedores configurables (`providers.py`), configuracion por agente (`settings.py`) y el turno
completo (`service.py`). Clientes: pagina Agente > Voz de la consola y Jarvis de escritorio.
"""

from __future__ import annotations

from .service import VoiceError, VoiceService
from .settings import VoiceConfigError, VoiceSettingsStore

__all__ = ["VoiceConfigError", "VoiceError", "VoiceService", "VoiceSettingsStore"]
