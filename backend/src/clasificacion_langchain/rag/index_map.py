"""Mapa de conocimiento de un indice RAG.

Construye, a partir de los vectores reales del indice de un agente, una vista
resumida para visualizacion: proyeccion 3D (SVD), topicos (KMeans), terminos
representativos por fragmento y enlaces por similitud coseno entre fragmentos.

No persiste nada: se calcula en cada solicitud (los indices de agentes son chicos).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from scipy import sparse
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

PREVIEW_CHARS = 220
NEIGHBORS_PER_CHUNK = 3
MIN_EDGE_SIMILARITY = 0.12
MAX_CLUSTERS = 6
RANDOM_STATE = 42

SPANISH_STOPWORDS = frozenset(
    """
    a al algo algunas algunos ante antes aqui asi aun bajo bien cada casi como con contra cual cuales
    cuando de del desde donde dos el ella ellas ello ellos en entre era eran es esa esas ese eso esos
    esta estaba estado estan estar este esto estos fue fueron ha habia han hasta hay la las le les lo
    los mas me mi mis mucho muy nada ni no nos nuestra nuestro o otra otras otro otros para pero poco
    por porque que quien se sea segun ser si sido sin sobre son su sus tambien tan tanto te tiene tienen
    todo todos tu tus un una uno unos y ya yo él más qué cómo también está están según aquí así sí
    sólo solo the and for with that this from are was were has have will can las los del una sus
    puede pueden hacer hace cada otro esta este estos estas the of to in on is it as be by or an
    """.split()
)

_TOKEN_PATTERN = r"(?u)\b[^\W\d_]{3,}\b"
_WS = re.compile(r"\s+")


def empty_map(backend: str | None, reason: str) -> dict[str, Any]:
    return {
        "backend": backend,
        "total_chunks": 0,
        "dimensions": 0,
        "projection": "svd-3d",
        "chunks": [],
        "clusters": [],
        "edges": [],
        "reason": reason,
    }


def _preview(text: str) -> str:
    collapsed = _WS.sub(" ", text or "").strip()
    if len(collapsed) <= PREVIEW_CHARS:
        return collapsed
    return collapsed[: PREVIEW_CHARS - 1].rstrip() + "…"


def _cluster_count(n: int) -> int:
    if n < 3:
        return 1
    return int(min(MAX_CLUSTERS, max(1, round(math.sqrt(n / 2)))))


def _project_3d(matrix) -> np.ndarray:
    """Proyecta los vectores a 3D con SVD y escala cada eje a [-1, 1]."""
    n = matrix.shape[0]
    n_features = matrix.shape[1]
    coords = np.zeros((n, 3), dtype=float)
    if n == 0:
        return coords
    if sparse.issparse(matrix):
        max_comp = min(3, n_features - 1, n - 1) if n > 1 else 0
        if max_comp >= 1:
            svd = TruncatedSVD(n_components=max_comp, random_state=RANDOM_STATE)
            reduced = svd.fit_transform(matrix)
            coords[:, :max_comp] = reduced
    else:
        dense = np.asarray(matrix, dtype=float)
        centered = dense - dense.mean(axis=0, keepdims=True)
        if n > 1:
            _, s, vt = np.linalg.svd(centered, full_matrices=False)
            comps = min(3, vt.shape[0])
            coords[:, :comps] = centered @ vt[:comps].T
    # Centra y escala por eje a [-1, 1] conservando el signo.
    coords = coords - coords.mean(axis=0, keepdims=True)
    for axis in range(3):
        span = float(np.max(np.abs(coords[:, axis]))) if n else 0.0
        if span > 1e-12:
            coords[:, axis] = coords[:, axis] / span
        else:
            coords[:, axis] = 0.0
    return coords


def _term_matrix(texts: list[str]):
    """TF-IDF solo para etiquetar terminos (unigramas, stopwords en espanol)."""
    vectorizer = TfidfVectorizer(
        lowercase=True,
        strip_accents=None,
        token_pattern=_TOKEN_PATTERN,
        stop_words=list(SPANISH_STOPWORDS),
        ngram_range=(1, 1),
        min_df=1,
    )
    try:
        matrix = vectorizer.fit_transform(texts)
    except ValueError:
        return None, []
    return matrix, list(vectorizer.get_feature_names_out())


def _top_terms(row: np.ndarray, vocab: list[str], limit: int) -> list[str]:
    if not vocab:
        return []
    order = np.argsort(-row)
    terms: list[str] = []
    for idx in order:
        if row[idx] <= 0 or len(terms) >= limit:
            break
        terms.append(vocab[idx])
    return terms


def _extract_vectors(artifact: dict[str, Any]) -> tuple[str, Any, list]:
    """Devuelve (backend, matriz de vectores, chunks) segun el formato del indice."""
    index_type = str(artifact.get("index_type") or "tfidf")
    if index_type == "dense_openai":
        return "dense", np.asarray(artifact.get("embeddings"), dtype=float), list(artifact.get("chunks") or [])
    if index_type == "hybrid_openai":
        dense = artifact.get("dense") or {}
        tfidf = artifact.get("tfidf") or {}
        embeddings = dense.get("embeddings")
        if embeddings is not None and len(embeddings):
            return "hybrid", np.asarray(embeddings, dtype=float), list(dense.get("chunks") or tfidf.get("chunks") or [])
        return "hybrid", tfidf.get("matrix"), list(tfidf.get("chunks") or [])
    return "tfidf", artifact.get("matrix"), list(artifact.get("chunks") or [])


def build_index_map(artifact: dict[str, Any]) -> dict[str, Any]:
    backend, matrix, chunks = _extract_vectors(artifact)
    if matrix is None or not chunks:
        return empty_map(backend, "El indice no tiene fragmentos.")
    n = len(chunks)
    if matrix.shape[0] != n:
        return empty_map(backend, "El indice no es consistente (vectores y fragmentos no coinciden).")
    dimensions = int(matrix.shape[1])

    coords = _project_3d(matrix)

    # Topicos sobre los vectores reales (normalizados L2 -> KMeans ~ coseno).
    if sparse.issparse(matrix):
        features = matrix.toarray().astype(float)
    else:
        features = np.asarray(matrix, dtype=float)
    norms = np.linalg.norm(features, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    features = features / norms
    k = min(_cluster_count(n), n)
    if k > 1:
        labels = KMeans(n_clusters=k, random_state=RANDOM_STATE, n_init=10).fit_predict(features)
    else:
        labels = np.zeros(n, dtype=int)

    # Terminos (siempre unigramas filtrados, independientes del backend).
    texts = [getattr(chunk, "text", "") or "" for chunk in chunks]
    term_matrix, vocab = _term_matrix(texts)
    term_dense = term_matrix.toarray() if term_matrix is not None else np.zeros((n, 0))

    # Reindexa clusters por tamano descendente para ids estables y legibles.
    sizes = {int(label): int(np.sum(labels == label)) for label in set(labels.tolist())}
    ordered = sorted(sizes, key=lambda label: (-sizes[label], label))
    remap = {old: new for new, old in enumerate(ordered)}
    labels = np.array([remap[int(label)] for label in labels], dtype=int)

    clusters = []
    for cid in range(len(ordered)):
        members = np.where(labels == cid)[0]
        centroid = term_dense[members].mean(axis=0) if term_dense.shape[1] else np.zeros(0)
        terms = _top_terms(centroid, vocab, 6)
        label = " · ".join(terms[:3]) if terms else f"Topico {cid + 1}"
        clusters.append({"id": cid, "label": label, "terms": terms, "size": int(len(members))})

    chunk_items = []
    for idx, chunk in enumerate(chunks):
        row = term_dense[idx] if term_dense.shape[1] else np.zeros(0)
        chunk_items.append(
            {
                "id": str(getattr(chunk, "chunk_id", idx)),
                "source": Path(str(getattr(chunk, "source", "") or "")).name,
                "position": int(getattr(chunk, "position", idx) or 0),
                "preview": _preview(texts[idx]),
                "x": round(float(coords[idx, 0]), 4),
                "y": round(float(coords[idx, 1]), 4),
                "z": round(float(coords[idx, 2]), 4),
                "cluster": int(labels[idx]),
                "terms": _top_terms(row, vocab, 5),
            }
        )

    # Enlaces: top-3 vecinos por coseno >= umbral, deduplicados.
    edges = []
    if n > 1:
        sims = cosine_similarity(matrix)
        np.fill_diagonal(sims, -1.0)
        seen: set[tuple[int, int]] = set()
        for i in range(n):
            for j in np.argsort(-sims[i])[:NEIGHBORS_PER_CHUNK]:
                j = int(j)
                sim = float(sims[i, j])
                if j == i or sim < MIN_EDGE_SIMILARITY:
                    continue
                key = (min(i, j), max(i, j))
                if key in seen:
                    continue
                seen.add(key)
                edges.append(
                    {
                        "source": chunk_items[key[0]]["id"],
                        "target": chunk_items[key[1]]["id"],
                        "similarity": round(sim, 3),
                    }
                )

    projection = "svd-3d" if sparse.issparse(matrix) else "pca-3d"
    return {
        "backend": backend,
        "total_chunks": n,
        "dimensions": dimensions,
        "projection": projection,
        "chunks": chunk_items,
        "clusters": clusters,
        "edges": edges,
        "reason": None,
    }


def build_index_map_from_path(index_path: str | Path, backend_hint: str | None = None) -> dict[str, Any]:
    path = Path(index_path)
    if not path.exists():
        return empty_map(backend_hint, "El agente todavia no tiene indice. Reconstruye el indice para ver el mapa.")
    artifact = joblib.load(path)
    if not isinstance(artifact, dict):
        return empty_map(backend_hint, "Formato de indice no reconocido.")
    return build_index_map(artifact)
