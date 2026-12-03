"""Paquetes de skill genericos (fase 24).

Una skill es contenido versionado en `backend/skills/<key>/` (manifiesto + instrucciones +
referencias) que el motor expone como herramienta de lectura del agente. Ver
`backend/skills/README.md` para sumar una nueva.
"""

from __future__ import annotations

from .artifacts import LocalArtifactContentStore, S3ArtifactContentStore, SkillArtifactStore
from .manifest import SkillManifest, SkillManifestError, load_manifest
from .registry import SkillRegistry
from .service import SkillService, public_api_base_url

__all__ = [
    "LocalArtifactContentStore",
    "S3ArtifactContentStore",
    "SkillArtifactStore",
    "SkillManifest",
    "SkillManifestError",
    "SkillRegistry",
    "SkillService",
    "load_manifest",
    "public_api_base_url",
]
