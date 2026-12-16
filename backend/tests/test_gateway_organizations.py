from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.persistence.inmemory_identity_store import InMemoryIdentityStore  # noqa: E402
from clasificacion_langchain.persistence.sqlite_identity_store import SQLiteIdentityStore  # noqa: E402
from clasificacion_langchain.tenancy.service import TenancyService  # noqa: E402


def _service(store) -> TenancyService:
    return TenancyService(organization_repository=store, membership_repository=store)


def _check(store) -> None:
    service = _service(store)
    spring_org_id = "4232ce8d-380b-4b66-a427-77849df01da6"

    created = service.ensure_gateway_organization(spring_org_id, "Kronix-AI")
    assert created is not None
    assert created.org_id == spring_org_id and created.company_id == "kronix-ai"

    # Idempotente: la segunda llamada devuelve la misma.
    again = service.ensure_gateway_organization(spring_org_id, "kronix-ai")
    assert again is not None and again.org_id == spring_org_id

    # Mismo org_id con otro company_id: conflicto, no se pisa.
    assert service.ensure_gateway_organization(spring_org_id, "otra-empresa") is None
    # company_id ya tomado por otra organizacion: conflicto.
    assert service.ensure_gateway_organization("otro-org-id", "kronix-ai") is None
    # Identidad incompleta.
    assert service.ensure_gateway_organization("", "x") is None


def test_gateway_organization_in_memory() -> None:
    _check(InMemoryIdentityStore())


def test_gateway_organization_sqlite(tmp_path) -> None:
    _check(SQLiteIdentityStore(str(tmp_path / "identity.db")))
