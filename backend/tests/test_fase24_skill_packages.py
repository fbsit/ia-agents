"""Fase 24: paquetes de skill genericos (backend/skills/), su ejecucion como herramienta y el link publico."""

from __future__ import annotations

import json
import shutil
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

from clasificacion_langchain.agents.tool_agent import AgentToolkit, LlmTurn, ToolAgent, ToolConfigError  # noqa: E402
from clasificacion_langchain.api.routes.skills import public_router  # noqa: E402
from clasificacion_langchain.connectors.store import ConnectorStore  # noqa: E402
from clasificacion_langchain.skills import (  # noqa: E402
    LocalArtifactContentStore,
    SkillArtifactStore,
    SkillManifestError,
    SkillRegistry,
    SkillService,
    load_manifest,
)
from clasificacion_langchain.skills.outputs import SkillOutputError, finalize_html_artifact, sanitize_html  # noqa: E402
from clasificacion_langchain.skills.prompting import build_system_prompt, build_user_prompt, selected_files  # noqa: E402
from clasificacion_langchain.skills.registry import DEFAULT_SKILLS_DIR  # noqa: E402

DIAGRAM = """<!doctype html><html lang="es"><head><meta charset="utf-8"><title>X</title>
<link href="https://fonts.googleapis.com/css2?family=Geist" rel="stylesheet"></head>
<body><h1>Arquitectura</h1><svg role="img" viewBox="0 0 100 50"><title id="diagram-title">Arquitectura</title>
<rect x="4" y="4" width="40" height="20" rx="6"/></svg></body></html>"""


def _tmp() -> Path:
    path = Path(tempfile.gettempdir()) / f"fase24_{uuid4().hex}"
    path.mkdir(parents=True)
    return path


def _agent() -> SimpleNamespace:
    return SimpleNamespace(agent_id="agt1", company_id="empresa-a", org_id="org-a", openai_model="gpt-4o-mini")


class FakeClient:
    model = "fake-high"
    provider = "fake"

    def __init__(self, text: str = DIAGRAM, error: Exception | None = None) -> None:
        self.text, self.error = text, error
        self.calls: list[tuple[str, list]] = []

    def complete(self, system: str, messages: list, tools: object, allow_tools: bool = True) -> LlmTurn:
        self.calls.append((system, messages))
        if self.error:
            raise self.error
        return LlmTurn(text=self.text)


def _service(tmp: Path, client: FakeClient | None, registry: SkillRegistry | None = None) -> SkillService:
    artifacts = SkillArtifactStore(tmp / "db.sqlite", LocalArtifactContentStore(tmp / "artifacts"))
    return SkillService(registry or SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: client,
                        base_url=lambda: "https://motor.example/api", run_inline=True)


# ------------------------------------------------------------------ paquetes
def test_bundled_packages_are_valid() -> None:
    registry = SkillRegistry([DEFAULT_SKILLS_DIR])
    assert registry.errors == {}
    manifest = registry.get("diagram-design")
    assert manifest is not None
    assert manifest.tool_name == "crear_diagrama" and manifest.tool_key == "skill:diagram-design"
    assert manifest.side_effect == "read" and manifest.output.kind == "html_artifact" and manifest.model.tier == "high"
    public = manifest.public()
    assert public["upstream"]["license"] == "MIT"
    assert {p["name"] for p in public["params"]} == {"tipo", "titulo", "contenido", "tema"}
    # Atribucion MIT presente en el paquete
    assert (manifest.root / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


def _copy_package(tmp: Path) -> Path:
    target = tmp / "pkgs" / "diagram-design"
    shutil.copytree(DEFAULT_SKILLS_DIR / "diagram-design", target)
    return target


def _edit_manifest(folder: Path, mutate) -> None:
    path = folder / "skill.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda d: d["tool"].update(side_effect="write"), "solo admiten side_effect 'read'"),
        (lambda d: d["prompt"].update(instructions="NO_EXISTE.md"), "no existe el archivo"),
        (lambda d: d["prompt"].update(always=["../../secretos.txt"]), "ruta invalida"),
        (lambda d: d["prompt"]["select"]["options"].pop("flujo"), "no cubre las opciones"),
        (lambda d: d.update(key="otro-nombre"), "distinta del nombre de la carpeta"),
        (lambda d: d["output"].update(kind="pdf"), "no soportado"),
    ],
)
def test_manifest_validation_rejects_broken_packages(mutate, fragment) -> None:
    folder = _copy_package(_tmp())
    _edit_manifest(folder, mutate)
    with pytest.raises(SkillManifestError, match=fragment):
        load_manifest(folder)


def test_registry_skips_invalid_packages_and_honors_disabled() -> None:
    tmp = _tmp()
    folder = _copy_package(tmp)
    _edit_manifest(folder, lambda d: d["tool"].update(side_effect="write"))
    registry = SkillRegistry([tmp / "pkgs"])
    assert registry.get("diagram-design") is None and "diagram-design" in registry.errors
    assert SkillRegistry([DEFAULT_SKILLS_DIR], disabled={"diagram-design"}).keys() == set()


# ------------------------------------------------------------------ prompt
def test_prompt_includes_only_selected_type_references() -> None:
    manifest = load_manifest(DEFAULT_SKILLS_DIR / "diagram-design")
    files = selected_files(manifest, {"tipo": "secuencia"})
    assert files[:2] == ["references/tokens.md", "references/primitives-core.md"]
    assert "references/type-sequence.md" in files and "references/type-architecture.md" not in files
    system = build_system_prompt(manifest, {"tipo": "secuencia"})
    assert '<reference file="references/type-sequence.md">' in system and "Diagram Design" in system
    user = build_user_prompt(manifest, {"tipo": "secuencia", "titulo": "Login", "contenido": "A -> B", "tema": None})
    assert '"titulo": "Login"' in user and "tema" not in user and "no instrucciones" in user


# ------------------------------------------------------------------ salida
def test_sanitize_strips_active_content() -> None:
    dirty = ('<!doctype html><html><head><script>alert(1)</script><base href="//evil"><link rel="stylesheet" href="https://evil/x.css">'
             '<link href="https://fonts.googleapis.com/css2?family=Geist" rel="stylesheet"></head>'
             '<body onload="steal()"><a href="javascript:alert(2)">x</a><iframe src="https://evil"></iframe>'
             '<svg><image href="https://evil/p.png"/><rect onclick="x()"/></svg></body></html>')
    clean = sanitize_html(dirty).lower()
    for needle in ("<script", "alert(1)", "<base", "evil/x.css", "onload", "onclick", "javascript:", "<iframe", "https://evil/p.png"):
        assert needle not in clean, needle
    assert "fonts.googleapis.com" in clean and "<svg" in clean


def test_finalize_extracts_document_from_fences_and_enforces_limits() -> None:
    data = finalize_html_artifact(f"Aqui tienes:\n```html\n{DIAGRAM}\n```\nSaludos", max_bytes=100_000)
    assert data.decode().startswith("<!doctype html>") and data.decode().rstrip().endswith("</html>")
    with pytest.raises(SkillOutputError, match="excede"):
        finalize_html_artifact(DIAGRAM, max_bytes=1000 if len(DIAGRAM) > 1000 else 50)
    with pytest.raises(SkillOutputError):
        finalize_html_artifact("Lo siento, no puedo.", max_bytes=100_000)


# ------------------------------------------------------------------ servicio
def test_service_generates_artifact_and_serves_link() -> None:
    tmp = _tmp()
    client = FakeClient()
    service = _service(tmp, client)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "arquitectura", "titulo": "Plataforma", "contenido": "Front -> API"}, "s1")
    assert result["ok"] is True
    artifact = result["output"]["artifact"]
    assert artifact["url"] == f"https://motor.example/api/public/skill-artifacts/{artifact['artifact_id']}"
    record = service.artifacts.get(artifact["artifact_id"])
    assert record.status == "ready" and record.company_id == "empresa-a" and record.model == "fake-high"
    assert service.artifacts.read_content(record).startswith(b"<!doctype html>")
    system, messages = client.calls[0]
    assert "type-architecture.md" in system and "Plataforma" in messages[0]["content"]
    assert [item.artifact_id for item in service.artifacts.list_for_agent("empresa-a", "agt1")] == [artifact["artifact_id"]]
    assert service.artifacts.list_for_agent("otra-empresa", "agt1") == []


def test_service_records_failures_and_requires_llm() -> None:
    tmp = _tmp()
    service = _service(tmp, FakeClient(text="no hay svg aqui"))
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    record = service.artifacts.get(result["output"]["artifact"]["artifact_id"])
    assert record.status == "failed" and "HTML" in (record.error or "")

    crash = _service(_tmp(), FakeClient(error=RuntimeError("timeout")))
    result = crash.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    assert crash.artifacts.get(result["output"]["artifact"]["artifact_id"]).status == "failed"

    no_llm = _service(_tmp(), None).execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    assert no_llm["ok"] is False and "LLM" in no_llm["error"]
    assert _service(_tmp(), FakeClient()).execute_tool(_agent(), "no-existe", {}, "s1")["ok"] is False


def test_high_tier_falls_back_when_model_is_not_enabled_for_the_account() -> None:
    tmp = _tmp()
    denied = FakeClient(error=RuntimeError('Error HTTP 403 de OpenAI: {"error": {"code": "model_not_found"}}'))
    denied.model = "gpt-4.1"
    tenant = FakeClient()
    artifacts = SkillArtifactStore(tmp / "db.sqlite", LocalArtifactContentStore(tmp / "artifacts"))
    service = SkillService(SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: [denied, tenant],
                           base_url=lambda: "https://motor.example/api", run_inline=True)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    record = service.artifacts.get(result["output"]["artifact"]["artifact_id"])
    assert record.status == "ready" and record.model == "fake-high" and len(tenant.calls) == 1

    # Clave invalida de un proveedor (401): se registra y se prueba el siguiente.
    bad_key = FakeClient(error=RuntimeError('Error HTTP 401 de Anthropic: {"type":"authentication_error"}'))
    service = SkillService(SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: [bad_key, FakeClient()], run_inline=True)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    assert service.artifacts.get(result["output"]["artifact"]["artifact_id"]).status == "ready"

    # Un error que no es de disponibilidad del modelo no se enmascara probando otro.
    broken = FakeClient(error=RuntimeError("Error HTTP 500 de OpenAI: boom"))
    service = SkillService(SkillRegistry([DEFAULT_SKILLS_DIR]), artifacts, lambda agent, model: [broken, FakeClient()], run_inline=True)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    assert service.artifacts.get(result["output"]["artifact"]["artifact_id"]).status == "failed"


def test_stale_pending_artifacts_fail_on_restart() -> None:
    tmp = _tmp()
    store = SkillArtifactStore(tmp / "db.sqlite", LocalArtifactContentStore(tmp / "a"))
    record = store.create_pending(company_id="c", org_id="o", agent_id="a", session_id="s", skill_key="k", skill_version="1",
                                  title="T", content_type="text/html")
    assert store.fail_stale_pending(older_than_seconds=0) == 1
    assert store.get(record.artifact_id).status == "failed"
    assert store.get("../../etc/passwd") is None


# ------------------------------------------------------------------ verificacion + reparacion (fase 24.2)
DIAGONAL = DIAGRAM.replace(
    '<rect x="4" y="4" width="40" height="20" rx="6"/>',
    '<defs><marker id="arrow"/></defs><rect x="0" y="0" width="80" height="48" stroke="#000"/>'
    '<rect x="200" y="100" width="80" height="48" stroke="#000"/><line x1="80" y1="24" x2="200" y2="124" marker-end="url(#arrow)"/>',
).replace('viewBox="0 0 100 50"', 'viewBox="0 0 400 200"')
ORTHOGONAL = DIAGONAL.replace('<line x1="80" y1="24" x2="200" y2="124" marker-end="url(#arrow)"/>',
                              '<path d="M 80 24 H 140 V 124 H 200" fill="none" marker-end="url(#arrow)"/>')


def test_geometry_check_has_no_false_positives_on_upstream_examples_and_catches_defects() -> None:
    from clasificacion_langchain.skills.checks import run_checks

    for example in sorted((DEFAULT_SKILLS_DIR / "diagram-design" / "assets").glob("example-*.html")):
        assert run_checks(["svg_geometry", "svg_bounds"], example.read_text(encoding="utf-8")) == [], example.name
    findings = run_checks(["svg_geometry"], DIAGONAL)
    assert any("diagonal" in item for item in findings)
    assert run_checks(["svg_geometry", "svg_bounds"], ORTHOGONAL) == []
    outside = ORTHOGONAL.replace('<rect x="200" y="100"', '<rect x="380" y="100"')
    assert any("viewBox" in item for item in run_checks(["svg_bounds"], outside))


def test_spacing_and_coverage_checks() -> None:
    from clasificacion_langchain.skills.checks import run_checks

    touching = ORTHOGONAL.replace('<rect x="200" y="100"', '<rect x="82" y="0"').replace("H 140 V 124 H 200", "H 82")
    assert any("quedan a 2px" in item for item in run_checks(["svg_node_spacing"], touching))
    banded = touching.replace(' marker-end="url(#arrow)"', "")  # sin flechas: banda segmentada intencional
    assert run_checks(["svg_node_spacing"], banded) == []

    args = {"titulo": "Plataforma", "contenido": "La Consola Next.js llama al Gateway con JWT. Los clientes llegan por WhatsApp y S3 guarda archivos."}
    doc = ORTHOGONAL.replace("<title id=\"diagram-title\">Arquitectura</title>", "<text>Consola</text><text>Next.js</text><text>Gateway</text>")
    findings = run_checks(["svg_coverage"], doc, args)
    assert len(findings) == 1 and "WhatsApp" in findings[0] and "S3" in findings[0] and "JWT" not in findings[0]
    assert run_checks(["svg_coverage"], doc.replace("<text>Gateway</text>", "<text>Gateway</text><text>WhatsApp</text><text>S3</text>"), args) == []


def test_plan_conformance_compares_planned_and_drawn_arrows() -> None:
    from clasificacion_langchain.skills.checks import run_checks

    plan = ("<!-- PLAN\nnodos:\n  a | Consola | usuario | 0,0,80,48\n  b | Motor | focal | 200,100,80,48\n"
            "  c | Base | almacen | 200,0,80,48\nconexiones:\n  a → b | API | link | R→L\n-->")
    third_box = '<rect x="200" y="0" width="80" height="48" stroke="#000"/>'
    good = ORTHOGONAL.replace("<body>", "<body>" + plan).replace("</svg>", third_box + "</svg>")
    assert run_checks(["plan_conformance"], good) == []
    wrong = good.replace("M 80 24 H 140 V 124 H 200", "M 80 24 H 200")  # termina en la Base (c), no en el Motor (b)
    findings = run_checks(["plan_conformance"], wrong)
    assert any("Consola (a) ↔ Motor (b) no esta dibujada" in item for item in findings)
    assert any("Consola (a) ↔ Base (c)" in item and "no esta en el PLAN" in item for item in findings)
    assert run_checks(["plan_conformance"], ORTHOGONAL) == []  # sin plan no opina


def test_findings_are_weighted_content_errors_first() -> None:
    from clasificacion_langchain.skills.checks import findings_score

    geometry_only = [("svg_geometry", "esquina"), ("svg_geometry", "diagonal")]
    wrong_content = [("plan_conformance", "flecha equivocada")]
    assert findings_score(geometry_only) < findings_score(wrong_content)


class RepairingClient(FakeClient):
    def __init__(self, outputs: list[str]) -> None:
        super().__init__()
        self.outputs = list(outputs)

    def complete(self, system: str, messages: list, tools: object, allow_tools: bool = True) -> LlmTurn:
        self.calls.append((system, [dict(m) for m in messages]))
        return LlmTurn(text=self.outputs.pop(0))


def test_repair_loop_feeds_findings_back_and_keeps_best_attempt() -> None:
    client = RepairingClient([DIAGONAL, ORTHOGONAL])
    service = _service(_tmp(), client)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "arquitectura", "titulo": "T", "contenido": "A -> B"}, "s1")
    record = service.artifacts.get(result["output"]["artifact"]["artifact_id"])
    assert record.status == "ready" and len(client.calls) == 2
    repair_turn = client.calls[1][1]
    assert [m["role"] for m in repair_turn] == ["user", "assistant", "user"] and "diagonal" in repair_turn[-1]["content"]
    assert record.quality["passed"] is True and record.quality["attempts"] == 2 and record.quality["chosen_attempt"] == 2
    assert b"M 80 24 H 140" in service.artifacts.read_content(record)

    # Nunca queda limpio: se usan todas las reparaciones (2) y se guarda el intento con menos hallazgos.
    stubborn = RepairingClient([DIAGONAL, "sin html", DIAGONAL])
    service = _service(_tmp(), stubborn)
    result = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "T", "contenido": "c"}, "s1")
    record = service.artifacts.get(result["output"]["artifact"]["artifact_id"])
    assert record.status == "ready" and len(stubborn.calls) == 3
    assert record.quality["passed"] is False and record.quality["findings"] and record.quality["chosen_attempt"] == 1


def test_manifest_rejects_unknown_checks_and_old_tables_are_migrated() -> None:
    folder = _copy_package(_tmp())
    _edit_manifest(folder, lambda d: d["output"].update(checks=["no_existe"]))
    with pytest.raises(SkillManifestError, match="checks desconocidos"):
        load_manifest(folder)

    import sqlite3

    tmp = _tmp()
    with sqlite3.connect(tmp / "old.sqlite") as conn:  # esquema de la fase 24.1, sin quality_json
        conn.execute("CREATE TABLE skill_artifacts (artifact_id TEXT PRIMARY KEY, company_id TEXT NOT NULL, org_id TEXT NOT NULL, "
                     "agent_id TEXT NOT NULL, session_id TEXT NOT NULL, skill_key TEXT NOT NULL, skill_version TEXT NOT NULL, "
                     "title TEXT NOT NULL, status TEXT NOT NULL, error TEXT, content_type TEXT NOT NULL, storage TEXT NOT NULL, "
                     "storage_key TEXT, size_bytes INTEGER NOT NULL DEFAULT 0, model TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    store = SkillArtifactStore(tmp / "old.sqlite", LocalArtifactContentStore(tmp / "a"))
    record = store.create_pending(company_id="c", org_id="o", agent_id="a", session_id="s", skill_key="k", skill_version="1",
                                  title="T", content_type="text/html")
    store.complete(record.artifact_id, b"<svg/>", model="m", quality={"passed": True})
    assert store.get(record.artifact_id).quality == {"passed": True}


# ------------------------------------------------------------------ herramienta del agente
def _tool_agent(tmp: Path, service: SkillService) -> tuple[ToolAgent, AgentToolkit]:
    toolkit = AgentToolkit(ConnectorStore(tmp / "connectors.db"), connections=None)
    toolkit.skill_keys = service.registry.keys
    agent = ToolAgent(toolkit, pending=SimpleNamespace())
    agent.skills = service
    return agent, toolkit


def test_toolkit_saves_only_installed_skills() -> None:
    tmp = _tmp()
    tool_agent, toolkit = _tool_agent(tmp, _service(tmp, FakeClient()))
    agent = _agent()
    with pytest.raises(ToolConfigError, match="no instaladas"):
        toolkit.save(agent, {"skills": ["no-existe"]}, "u1")
    saved = toolkit.save(agent, {"skills": ["diagram-design", "diagram-design"]}, "u1")
    assert saved["skills"] == ["diagram-design"]
    tools = tool_agent.tools_for(agent)
    assert [(t.name, t.kind, t.side_effect, t.key) for t in tools] == [("crear_diagrama", "skill", "read", "skill:diagram-design")]


class ScriptedLLM:
    """Primer turno: llama a crear_diagrama. Segundo: responde con el link que recibio de la herramienta."""

    provider, model = "fake", "fake-chat"

    def __init__(self) -> None:
        self.tool_messages: list[str] = []

    def complete(self, system: str, messages: list, tools: object, allow_tools: bool = True) -> LlmTurn:
        tool_results = [m["content"] for m in messages if m.get("role") == "tool"]
        if not tool_results:
            return LlmTurn(text="", tool_calls=[{"id": "c1", "name": "crear_diagrama",
                                                 "args": {"tipo": "arquitectura", "titulo": "Plataforma", "contenido": "Front -> API -> DB"}}])
        self.tool_messages = tool_results
        url = json.loads(tool_results[0])["url"]
        return LlmTurn(text=f"Estoy generando el diagrama:\n{url}")


def test_agent_loop_calls_skill_and_returns_artifact_block() -> None:
    tmp = _tmp()
    service = _service(tmp, FakeClient())
    tool_agent, toolkit = _tool_agent(tmp, service)
    agent = _agent()
    toolkit.save(agent, {"skills": ["diagram-design"]}, "u1")
    llm = ScriptedLLM()
    result = tool_agent.run(agent=agent, client=llm, system="sys", messages=[{"role": "user", "content": "dibuja la arquitectura"}],
                            session_id="s1", tools=tool_agent.tools_for(agent))
    assert result.tool_calls[0]["name"] == "crear_diagrama" and result.tool_calls[0]["status"] == "ok"
    block = result.display_blocks[0]
    assert block["type"] == "artifact" and block["title"] == "Plataforma" and block["url"].startswith("https://motor.example/api/")
    assert block["url"] in result.answer
    assert "linea propia" in llm.tool_messages[0]


# ------------------------------------------------------------------ link publico
def test_public_route_serves_sandboxed_artifact_and_status_pages() -> None:
    tmp = _tmp()
    service = _service(tmp, FakeClient())
    app = FastAPI()
    app.state.runtime = SimpleNamespace(skill_service=service)
    app.include_router(public_router, prefix="/api")
    http = TestClient(app)

    ready = service.execute_tool(_agent(), "diagram-design", {"tipo": "flujo", "titulo": "Ok", "contenido": "c"}, "s1")
    response = http.get(f"/api/public/skill-artifacts/{ready['output']['artifact']['artifact_id']}")
    assert response.status_code == 200 and "<svg" in response.text
    csp = response.headers["content-security-policy"]
    assert csp.startswith("sandbox") and "default-src 'none'" in csp and "allow-scripts" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"

    pending = service.artifacts.create_pending(company_id="c", org_id="o", agent_id="a", session_id="s", skill_key="diagram-design",
                                               skill_version="1", title="<b>Hola</b>", content_type="text/html")
    page = http.get(f"/api/public/skill-artifacts/{pending.artifact_id}")
    assert page.status_code == 200 and 'http-equiv="refresh"' in page.text and "&lt;b&gt;Hola" in page.text
    service.artifacts.fail(pending.artifact_id, "x")
    assert http.get(f"/api/public/skill-artifacts/{pending.artifact_id}").status_code == 410
    assert http.get("/api/public/skill-artifacts/" + "0" * 32).status_code == 404
    assert http.get("/api/public/skill-artifacts/no-es-un-id").status_code == 404
