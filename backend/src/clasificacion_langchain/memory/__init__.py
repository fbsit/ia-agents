"""
Fase 21: memoria por persona (usuario final) para los agentes.

- config.py      configuracion por agente (modo, retencion, tipos, politica de datos sensibles)
- sensitive.py   politica deterministica de datos sensibles (red de seguridad bajo el LLM)
- store.py       SQLite: sujetos, memorias, historial, resumenes de conversacion, disparos
- service.py     extraccion -> reconciliacion -> recuperacion, comandos y herramientas
- compaction.py  ventana reciente por presupuesto de tokens + resumen incremental estructurado
"""

from .config import MEMORY_TYPES, MemoryConfig, clean_config  # noqa: F401
from .service import MemoryService, MemorySubject  # noqa: F401
