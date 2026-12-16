"""Manifiesto `skill.json` de un paquete de skill (contrato versionado, validado al cargar)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
KEY_RE = re.compile(r"^[a-z][a-z0-9-]{1,47}$")
TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
PARAM_TYPES = {"string", "number", "boolean", "enum", "list"}
MODEL_TIERS = {"standard", "high"}
# Cada kind tiene un handler en skills/outputs.py; agregar uno nuevo = handler + entrada aqui.
OUTPUT_KINDS = {"text", "html_artifact"}


class SkillManifestError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SkillModel:
    tier: str = "standard"
    max_output_tokens: int = 2000
    timeout_seconds: int = 60


@dataclass(frozen=True, slots=True)
class SkillOutput:
    kind: str = "text"
    title_param: str | None = None
    max_bytes: int = 400_000
    checks: tuple[str, ...] = ()  # verificadores deterministas (skills/checks), solo para html_artifact
    max_repairs: int = 0  # reintentos con los hallazgos como feedback (0-2)


@dataclass(frozen=True, slots=True)
class SkillPrompt:
    instructions: str
    always: tuple[str, ...] = ()
    select_param: str | None = None
    select_options: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SkillManifest:
    key: str
    version: str
    name: str
    summary: str
    category: str
    icon: str
    tool_name: str
    tool_description: str
    side_effect: str
    params: tuple[dict[str, Any], ...]
    prompt: SkillPrompt
    model: SkillModel
    output: SkillOutput
    root: Path
    upstream: dict[str, Any] = field(default_factory=dict)

    @property
    def tool_key(self) -> str:
        """Clave usada para limites, uso y bloques de UI (mismo espacio que conectores y flujos)."""
        return f"skill:{self.key}"

    def public(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "version": self.version,
            "name": self.name,
            "summary": self.summary,
            "category": self.category,
            "icon": self.icon,
            "tool_name": self.tool_name,
            "side_effect": self.side_effect,
            "output_kind": self.output.kind,
            "model_tier": self.model.tier,
            "params": [dict(param) for param in self.params],
            "upstream": dict(self.upstream),
        }


def _require(data: dict[str, Any], key: str, where: str) -> Any:
    value = data.get(key)
    if value in (None, "", [], {}):
        raise SkillManifestError(f"{where}: falta '{key}'")
    return value


def _relative_file(root: Path, value: Any, where: str) -> str:
    rel = str(value or "").strip()
    if not rel or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
        raise SkillManifestError(f"{where}: ruta invalida '{rel}' (debe ser relativa al paquete)")
    if not (root / rel).is_file():
        raise SkillManifestError(f"{where}: no existe el archivo '{rel}'")
    return rel


def _params(raw: Any, where: str) -> tuple[dict[str, Any], ...]:
    if not isinstance(raw, list):
        raise SkillManifestError(f"{where}: 'tool.params' debe ser una lista")
    params: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SkillManifestError(f"{where}: parametro #{index} invalido")
        name = str(item.get("name") or "").strip()
        type_ = str(item.get("type") or "string")
        if not TOOL_NAME_RE.match(name) or name in seen:
            raise SkillManifestError(f"{where}: nombre de parametro invalido o repetido '{name}'")
        if type_ not in PARAM_TYPES:
            raise SkillManifestError(f"{where}: tipo '{type_}' no soportado en '{name}'")
        enum = [str(v) for v in item.get("enum") or []]
        if type_ == "enum" and not enum:
            raise SkillManifestError(f"{where}: '{name}' es enum y no declara opciones")
        seen.add(name)
        params.append({
            "name": name, "type": type_, "required": bool(item.get("required")), "description": str(item.get("description") or ""),
            "enum": enum, "multiline": bool(item.get("multiline")), "internal": False,
        })
    return tuple(params)


def load_manifest(root: Path) -> SkillManifest:
    path = root / "skill.json"
    where = f"skill '{root.name}'"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SkillManifestError(f"{where}: falta skill.json") from exc
    except ValueError as exc:
        raise SkillManifestError(f"{where}: skill.json no es JSON valido ({exc})") from exc
    if int(data.get("schema_version") or 0) != SCHEMA_VERSION:
        raise SkillManifestError(f"{where}: schema_version debe ser {SCHEMA_VERSION}")

    key = str(_require(data, "key", where))
    if not KEY_RE.match(key) or key != root.name:
        raise SkillManifestError(f"{where}: 'key' invalida o distinta del nombre de la carpeta ({key})")

    tool = _require(data, "tool", where)
    tool_name = str(_require(tool, "name", where))
    if not TOOL_NAME_RE.match(tool_name):
        raise SkillManifestError(f"{where}: tool.name invalido '{tool_name}'")
    side_effect = str(tool.get("side_effect") or "read")
    if side_effect != "read":
        # Las escrituras pasan por flujos con confirmacion (fase 19); una skill nunca escribe en sistemas externos.
        raise SkillManifestError(f"{where}: las skills solo admiten side_effect 'read'")
    params = _params(tool.get("params") or [], where)
    param_names = {p["name"] for p in params}

    prompt_raw = _require(data, "prompt", where)
    select = prompt_raw.get("select") or {}
    select_param = str(select.get("param") or "") or None
    options: dict[str, tuple[str, ...]] = {}
    if select_param:
        if select_param not in param_names:
            raise SkillManifestError(f"{where}: prompt.select.param '{select_param}' no es un parametro de la herramienta")
        for value, files in (select.get("options") or {}).items():
            options[str(value)] = tuple(_relative_file(root, f, where) for f in files)
        declared = next(p for p in params if p["name"] == select_param)
        missing = [v for v in declared["enum"] if v not in options]
        if missing:
            raise SkillManifestError(f"{where}: prompt.select no cubre las opciones {missing}")
    prompt = SkillPrompt(
        instructions=_relative_file(root, prompt_raw.get("instructions"), where),
        always=tuple(_relative_file(root, f, where) for f in prompt_raw.get("always") or []),
        select_param=select_param,
        select_options=options,
    )

    model_raw = data.get("model") or {}
    model = SkillModel(
        tier=str(model_raw.get("tier") or "standard"),
        max_output_tokens=max(256, min(int(model_raw.get("max_output_tokens") or 2000), 32000)),
        timeout_seconds=max(10, min(int(model_raw.get("timeout_seconds") or 60), 600)),
    )
    if model.tier not in MODEL_TIERS:
        raise SkillManifestError(f"{where}: model.tier debe ser uno de {sorted(MODEL_TIERS)}")

    output_raw = data.get("output") or {}
    output = SkillOutput(
        kind=str(output_raw.get("kind") or "text"),
        title_param=str(output_raw.get("title_param") or "") or None,
        max_bytes=max(1000, min(int(output_raw.get("max_bytes") or 400_000), 2_000_000)),
        checks=tuple(str(item) for item in output_raw.get("checks") or []),
        max_repairs=max(0, min(int(output_raw.get("max_repairs") or 0), 2)),
    )
    if output.kind not in OUTPUT_KINDS:
        raise SkillManifestError(f"{where}: output.kind '{output.kind}' no soportado ({sorted(OUTPUT_KINDS)})")
    from .checks import CHECKS  # import local: checks no depende del manifiesto

    unknown_checks = [item for item in output.checks if item not in CHECKS]
    if unknown_checks:
        raise SkillManifestError(f"{where}: output.checks desconocidos {unknown_checks} (disponibles: {sorted(CHECKS)})")
    if output.checks and output.kind != "html_artifact":
        raise SkillManifestError(f"{where}: output.checks solo aplica a output.kind 'html_artifact'")
    if output.title_param and output.title_param not in param_names:
        raise SkillManifestError(f"{where}: output.title_param '{output.title_param}' no es un parametro")

    return SkillManifest(
        key=key,
        version=str(_require(data, "version", where)),
        name=str(_require(data, "name", where)),
        summary=str(_require(data, "summary", where)),
        category=str(data.get("category") or "general"),
        icon=str(data.get("icon") or "pi-bolt"),
        tool_name=tool_name,
        tool_description=str(_require(tool, "description", where)),
        side_effect=side_effect,
        params=params,
        prompt=prompt,
        model=model,
        output=output,
        root=root,
        upstream=dict(data.get("upstream") or {}),
    )
