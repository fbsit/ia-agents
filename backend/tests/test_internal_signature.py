from __future__ import annotations

import hashlib
import hmac
import sys
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.api.support.auth import validate_internal_signature  # noqa: E402


def _sign(secret: str, timestamp: str) -> str:
    canonical = "\n".join([timestamp, "empresa-a", "org-a", "user-1", "req-1"])
    return hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()


def test_without_secret_internal_routes_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_ENGINE_SHARED_SECRET", raising=False)
    monkeypatch.delenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", raising=False)
    with pytest.raises(HTTPException) as exc:
        validate_internal_signature("empresa-a", "org-a", "user-1", "req-1", None, None)
    assert exc.value.status_code == 503


def test_without_secret_explicit_dev_opt_in_allows_unsigned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_ENGINE_SHARED_SECRET", raising=False)
    monkeypatch.setenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", "true")
    validate_internal_signature("empresa-a", "org-a", "user-1", "req-1", None, None)


def test_with_secret_requires_valid_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ENGINE_SHARED_SECRET", "s3cr3t")
    monkeypatch.setenv("AI_ENGINE_ALLOW_UNSIGNED_INTERNAL", "true")  # no debe saltear la firma si hay secreto
    timestamp = str(int(time.time()))
    with pytest.raises(HTTPException) as exc:
        validate_internal_signature("empresa-a", "org-a", "user-1", "req-1", "firma-falsa", timestamp)
    assert exc.value.status_code == 401
    validate_internal_signature("empresa-a", "org-a", "user-1", "req-1", _sign("s3cr3t", timestamp), timestamp)


def test_media_transcription_route_requires_gateway_signature() -> None:
    # Transcribir gasta la clave LLM: la ruta debe pasar por la firma del gateway como las demas internas.
    from clasificacion_langchain.api.routes.internal import internal_context, router

    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/media/transcriptions"))
    assert internal_context in [dep.call for dep in route.dependant.dependencies]
