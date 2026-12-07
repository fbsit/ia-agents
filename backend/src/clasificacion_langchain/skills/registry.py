"""Descubrimiento de paquetes de skill en disco.

Cada subcarpeta con un `skill.json` es un paquete. Por defecto se lee `backend/skills/`;
`SKILLS_DIRS` (separado por `os.pathsep`) agrega carpetas, p. ej. un repo privado de skills.
Un paquete invalido se registra en `errors` y se omite: nunca tumba el arranque del motor.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from .manifest import SkillManifest, SkillManifestError, load_manifest

logger = logging.getLogger(__name__)

DEFAULT_SKILLS_DIR = Path(__file__).resolve().parents[3] / "skills"


def skills_dirs_from_env() -> list[Path]:
    dirs = [DEFAULT_SKILLS_DIR]
    for raw in os.getenv("SKILLS_DIRS", "").split(os.pathsep):
        if raw.strip():
            dirs.append(Path(raw.strip()))
    return dirs


class SkillRegistry:
    def __init__(self, roots: list[Path], disabled: set[str] | None = None) -> None:
        self.roots = roots
        self.disabled = disabled or set()
        self._skills: dict[str, SkillManifest] = {}
        self.errors: dict[str, str] = {}
        self.reload()

    @classmethod
    def from_env(cls) -> SkillRegistry:
        disabled = {item.strip() for item in os.getenv("SKILLS_DISABLED", "").split(",") if item.strip()}
        return cls(skills_dirs_from_env(), disabled)

    def reload(self) -> None:
        skills: dict[str, SkillManifest] = {}
        errors: dict[str, str] = {}
        tool_names: dict[str, str] = {}
        for root in self.roots:
            if not root.is_dir():
                continue
            for folder in sorted(p for p in root.iterdir() if p.is_dir() and (p / "skill.json").is_file()):
                try:
                    manifest = load_manifest(folder)
                except SkillManifestError as exc:
                    errors[folder.name] = str(exc)
                    logger.warning("skill_package_invalid folder=%s detail=%s", folder, exc)
                    continue
                if manifest.key in self.disabled:
                    continue
                if manifest.key in skills:
                    errors[manifest.key] = f"clave duplicada en {folder}"
                    continue
                if manifest.tool_name in tool_names:
                    errors[manifest.key] = f"tool.name '{manifest.tool_name}' ya lo usa '{tool_names[manifest.tool_name]}'"
                    continue
                skills[manifest.key] = manifest
                tool_names[manifest.tool_name] = manifest.key
        self._skills, self.errors = skills, errors
        logger.info("skill_registry_loaded count=%s invalid=%s", len(skills), len(errors))

    def get(self, key: str) -> SkillManifest | None:
        return self._skills.get(key)

    def all(self) -> list[SkillManifest]:
        return [self._skills[key] for key in sorted(self._skills)]

    def keys(self) -> set[str]:
        return set(self._skills)
