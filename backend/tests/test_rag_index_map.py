from __future__ import annotations

import sys
import tempfile
import uuid
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from clasificacion_langchain.rag.index_map import (  # noqa: E402
    build_index_map,
    build_index_map_from_path,
)
from clasificacion_langchain.rag.schemas import ChunkedDocument  # noqa: E402
from clasificacion_langchain.rag.vector_index import TfidfVectorIndex  # noqa: E402


TEXTS = [
    ("proyectos.md", "Proyecto de clasificacion de tickets con LangChain y FastAPI para soporte."),
    ("proyectos.md", "Proyecto de dashboard de ventas con Next.js y graficos interactivos para soporte."),
    ("proyectos.md", "Proyecto de chatbot para WhatsApp con LangChain, Redis y FastAPI."),
    ("contacto.md", "Contacto por correo electronico y LinkedIn para propuestas laborales."),
    ("contacto.md", "Horario de contacto: lunes a viernes, respuesta por correo en 24 horas."),
    ("experiencia.md", "Experiencia laboral como desarrollador backend en Python durante 2021 y 2022."),
    ("experiencia.md", "Experiencia laboral liderando equipo de datos y despliegues en la nube."),
    ("experiencia.md", "Experiencia laboral en consultoria de inteligencia artificial para retail."),
]


def _chunks() -> list[ChunkedDocument]:
    return [
        ChunkedDocument(
            chunk_id=f"c{idx}",
            company_id="acme",
            source=f"/data/docs/{source}",
            text=text,
            position=idx,
        )
        for idx, (source, text) in enumerate(TEXTS)
    ]


def _artifact() -> dict:
    index = TfidfVectorIndex.build(_chunks())
    return {"index_type": "tfidf", "vectorizer": index.vectorizer, "matrix": index.matrix, "chunks": index.chunks}


def test_build_index_map_tfidf_shape_and_ranges() -> None:
    result = build_index_map(_artifact())

    assert result["backend"] == "tfidf"
    assert result["total_chunks"] == len(TEXTS)
    assert result["dimensions"] > 3
    assert result["projection"] == "svd-3d"
    assert result["reason"] is None

    chunks = result["chunks"]
    assert [c["id"] for c in chunks] == [f"c{i}" for i in range(len(TEXTS))]
    assert chunks[0]["source"] == "proyectos.md"
    for chunk in chunks:
        for axis in ("x", "y", "z"):
            assert -1.0 <= chunk[axis] <= 1.0
        assert 1 <= len(chunk["terms"]) <= 5
        for term in chunk["terms"]:
            assert len(term) >= 3 and not any(ch.isdigit() for ch in term)
            assert term not in {"para", "con", "por", "los", "las", "del"}
        assert chunk["preview"]

    # k = clamp(round(sqrt(8/2)),1,6) = 2
    clusters = result["clusters"]
    assert len(clusters) == 2
    assert sum(c["size"] for c in clusters) == len(TEXTS)
    assert all(" · " in c["label"] or len(c["terms"]) == 1 for c in clusters)
    assert all(len(c["terms"]) <= 6 for c in clusters)
    assert {c["cluster"] for c in chunks} == {0, 1}

    edges = result["edges"]
    assert edges, "Debe haber enlaces de similitud"
    pairs = {(e["source"], e["target"]) for e in edges}
    assert len(pairs) == len(edges)
    for edge in edges:
        assert edge["source"] != edge["target"]
        assert 0.12 <= edge["similarity"] <= 1.0
        assert round(edge["similarity"], 3) == edge["similarity"]
    # Los fragmentos de experiencia laboral deben quedar enlazados entre si.
    assert ("c5", "c6") in pairs or ("c5", "c7") in pairs or ("c6", "c7") in pairs


def test_build_index_map_is_deterministic() -> None:
    first = build_index_map(_artifact())
    second = build_index_map(_artifact())
    assert first == second


def test_build_index_map_dense_uses_pca_and_labels_terms() -> None:
    rng = np.random.default_rng(0)
    chunks = _chunks()
    embeddings = rng.normal(size=(len(chunks), 16))
    result = build_index_map({"index_type": "dense_openai", "embeddings": embeddings, "chunks": chunks})
    assert result["backend"] == "dense"
    assert result["dimensions"] == 16
    assert result["projection"] == "pca-3d"
    assert all(chunk["terms"] for chunk in result["chunks"])


def test_build_index_map_small_and_missing() -> None:
    single = _chunks()[:1]
    index = TfidfVectorIndex.build(single)
    result = build_index_map({"index_type": "tfidf", "vectorizer": index.vectorizer, "matrix": index.matrix, "chunks": single})
    assert result["total_chunks"] == 1
    assert len(result["clusters"]) == 1
    assert result["edges"] == []

    missing = Path(tempfile.gettempdir()) / f"missing-{uuid.uuid4().hex}.joblib"
    empty = build_index_map_from_path(missing, "tfidf")
    assert empty["total_chunks"] == 0
    assert empty["chunks"] == [] and empty["clusters"] == [] and empty["edges"] == []
    assert empty["reason"]
