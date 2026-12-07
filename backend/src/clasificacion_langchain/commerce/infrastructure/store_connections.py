"""
Conexiones de tienda por tenant (proveedor "commerce" del sistema de conexiones, Tenant > Conexiones > Tienda).

- Campos no secretos en config_json; secretos cifrados con el cifrador de conectores (TokenCipher) y
  nunca devueltos: la API solo entrega pistas (...abcd). Al editar, un secreto vacio conserva el anterior.
- status: active | incompleta (faltan campos obligatorios del proveedor).
- Toda lectura/escritura se valida contra company_id + org_id del tenant.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from clasificacion_langchain.commerce.ports.provider import ProviderError
from clasificacion_langchain.commerce.providers import registry
from clasificacion_langchain.commerce.providers.base import ProviderSettings, ProviderSpec

from .sqlite_base import SqliteBase

CLEAR = "__clear__"


class StoreConnectionError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class StoreConnectionStore(SqliteBase):
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS commerce_store_connections (
        connection_id TEXT PRIMARY KEY,
        company_id TEXT NOT NULL,
        org_id TEXT NOT NULL,
        provider_key TEXT NOT NULL,
        label TEXT NOT NULL,
        base_url TEXT NOT NULL DEFAULT '',
        config_json TEXT NOT NULL DEFAULT '{}',
        secrets_enc TEXT,
        secret_hints_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL,
        missing_json TEXT NOT NULL DEFAULT '[]',
        source TEXT NOT NULL DEFAULT 'manual',
        created_by TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        last_test_at INTEGER,
        last_test_ok INTEGER,
        last_test_detail TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_store_conn_tenant ON commerce_store_connections (company_id, org_id);
    """

    def upsert(self, row: dict[str, Any]) -> None:
        columns = list(row)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"INSERT INTO commerce_store_connections ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) "
                f"ON CONFLICT(connection_id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in columns if c != 'connection_id')}",
                tuple(row[c] for c in columns),
            )

    def get(self, connection_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM commerce_store_connections WHERE connection_id = ?", (connection_id,)).fetchone()
        return dict(row) if row else None

    def list(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM commerce_store_connections WHERE company_id = ? AND org_id = ? ORDER BY created_at",
                                (company_id, org_id)).fetchall()
        return [dict(row) for row in rows]

    def delete(self, connection_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM commerce_store_connections WHERE connection_id = ?", (connection_id,))

    def set_test(self, connection_id: str, ok: bool, detail: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE commerce_store_connections SET last_test_at = ?, last_test_ok = ?, last_test_detail = ? WHERE connection_id = ?",
                         (int(time.time()), 1 if ok else 0, detail[:500], connection_id))


class ProviderCartStore(SqliteBase):
    """Fase 23: referencia del carrito del proveedor (p. ej. el Cart de Shopify) por sesion de chat. Implementa CartRefStore."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS commerce_provider_carts (
        company_id TEXT NOT NULL,
        provider_key TEXT NOT NULL,
        session_ref TEXT NOT NULL,
        cart_ref TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (company_id, provider_key, session_ref)
    );
    """

    def get(self, *, company_id: str, provider_key: str, session_ref: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT cart_ref FROM commerce_provider_carts WHERE company_id = ? AND provider_key = ? AND session_ref = ?",
                               (company_id, provider_key, session_ref)).fetchone()
        return str(row["cart_ref"]) if row else None

    def put(self, *, company_id: str, provider_key: str, session_ref: str, cart_ref: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO commerce_provider_carts (company_id, provider_key, session_ref, cart_ref, updated_at) VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(company_id, provider_key, session_ref) DO UPDATE SET cart_ref = excluded.cart_ref, updated_at = excluded.updated_at",
                         (company_id, provider_key, session_ref, cart_ref, int(time.time())))

    def clear(self, *, company_id: str, provider_key: str, session_ref: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM commerce_provider_carts WHERE company_id = ? AND provider_key = ? AND session_ref = ?",
                         (company_id, provider_key, session_ref))


def _hint(value: str) -> str:
    return ("..." + value[-4:]) if len(value) > 8 else "****"


class StoreConnectionService:
    def __init__(self, store: StoreConnectionStore, cipher: Any = None, cart_refs: Any = None) -> None:
        self.store = store
        self.cipher = cipher
        self.cart_refs = cart_refs if cart_refs is not None else ProviderCartStore(store.db_path)
        self.sleep: Any = None  # espera entre reintentos (pruebas)
        self.transport: Any = None  # transporte httpx por defecto (pruebas)

    # ------------------------------------------------------------ cifrado
    def _encrypt(self, secrets: dict[str, str]) -> str | None:
        if not secrets:
            return None
        raw = json.dumps(secrets)
        return self.cipher.encrypt(raw) if self.cipher is not None else "plain:" + raw

    def _decrypt(self, value: str | None, strict: bool = False) -> dict[str, str]:
        if not value:
            return {}
        try:
            raw = value[6:] if value.startswith("plain:") else (self.cipher.decrypt(value) if self.cipher is not None else "{}")
            return json.loads(raw or "{}")
        except Exception as exc:  # noqa: BLE001 - clave de cifrado cambiada o dato alterado
            if strict:
                raise StoreConnectionError("No se pudieron descifrar los secretos de la tienda (cambio la clave de cifrado): vuelve a ingresarlos", 409) from exc
            return {}

    # ------------------------------------------------------------- vistas
    def public(self, row: dict[str, Any]) -> dict[str, Any]:
        spec = self._spec(row["provider_key"])
        settings = self.settings(row)
        try:
            capabilities = spec.capabilities(settings).public() if spec else {}
        except ProviderError:
            capabilities = {}
        return {
            "connection_id": row["connection_id"], "provider": "commerce", "provider_key": row["provider_key"],
            "provider_label": spec.label if spec else row["provider_key"], "label": row["label"], "base_url": row["base_url"],
            "config": json.loads(row["config_json"] or "{}"), "secret_hints": json.loads(row["secret_hints_json"] or "{}"),
            "status": row["status"], "missing": json.loads(row["missing_json"] or "[]"), "source": row["source"],
            "company_id": row["company_id"], "org_id": row["org_id"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "last_test": {"at": row["last_test_at"], "ok": None if row["last_test_ok"] is None else bool(row["last_test_ok"]),
                          "detail": row["last_test_detail"]},
            "capabilities": capabilities,
        }

    @staticmethod
    def _spec(key: str) -> ProviderSpec | None:
        try:
            return registry.get_spec(key)
        except KeyError:
            return None

    def settings(self, row: dict[str, Any], transport: Any = None, strict: bool = False) -> ProviderSettings:
        config = json.loads(row["config_json"] or "{}")
        return ProviderSettings(base_url=row["base_url"], tenant_id=str(config.get("tenant_id") or ""), config=config,
                                secrets=self._decrypt(row.get("secrets_enc"), strict=strict), transport=transport or self.transport,
                                cart_refs=self.cart_refs, company_id=str(row.get("company_id") or ""), sleep=self.sleep)

    # ------------------------------------------------------------ escritura
    def _clean(self, spec: ProviderSpec, payload: dict[str, Any], previous: dict[str, Any] | None) -> tuple[dict, dict, str]:
        old_config = json.loads(previous["config_json"]) if previous else {}
        old_secrets = self._decrypt(previous.get("secrets_enc")) if previous else {}
        raw_config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
        raw_secrets = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        base_url = str(payload.get("base_url", previous["base_url"] if previous else "") or "").strip().rstrip("/")
        if base_url and not base_url.startswith(("http://", "https://")):
            raise StoreConnectionError("La URL debe empezar con http:// o https://")
        config: dict[str, Any] = dict(old_config)
        secrets: dict[str, str] = dict(old_secrets)
        for item in spec.fields:
            if item.name == "base_url":
                continue
            if item.secret:
                value = raw_secrets.get(item.name, raw_config.get(item.name))
                if value == CLEAR:
                    secrets.pop(item.name, None)
                elif isinstance(value, str) and value.strip():
                    secrets[item.name] = value.strip()
                continue
            if item.name not in raw_config:
                if item.name not in config and item.default is not None and item.type != "json":
                    config[item.name] = item.default
                continue
            value = raw_config[item.name]
            if item.type == "json":
                if isinstance(value, str):
                    try:
                        value = json.loads(value or "{}")
                    except ValueError as exc:
                        raise StoreConnectionError(f"{item.label}: JSON invalido ({exc})") from exc
                if not isinstance(value, dict):
                    raise StoreConnectionError(f"{item.label}: debe ser un objeto JSON")
            elif item.type == "number":
                try:
                    value = int(value) if value not in (None, "") else None
                except (TypeError, ValueError) as exc:
                    raise StoreConnectionError(f"{item.label}: debe ser un numero") from exc
            elif item.type == "multiselect":
                value = [str(v) for v in (value if isinstance(value, list) else []) if str(v) in item.options]
            elif item.type == "select":
                value = str(value or "")
                if value and item.options and value not in item.options:
                    raise StoreConnectionError(f"{item.label}: valor no permitido")
            elif item.type == "uuid":
                import re

                value = str(value or "").strip()
                if value and not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value):
                    raise StoreConnectionError(f"{item.label}: debe ser un UUID")
            else:
                value = str(value or "").strip()
                if item.name == "shop_domain" and spec.key == "shopify" and value:
                    from clasificacion_langchain.commerce.providers.shopify.provider import validate_shop_domain

                    try:
                        value = validate_shop_domain(value)
                    except ValueError as exc:
                        raise StoreConnectionError(str(exc)) from exc
            if value in (None, ""):
                config.pop(item.name, None)
            else:
                config[item.name] = value
        if spec.key == "generic_http" and isinstance(config.get("tool_mappings"), dict):
            from clasificacion_langchain.commerce.providers.generic_http.mapping import validate_tool_mapping

            errors = [err for name, mapping in config["tool_mappings"].items() for err in validate_tool_mapping(name, mapping)]
            if errors:
                raise StoreConnectionError("Mapeo invalido: " + "; ".join(errors[:5]))
        return config, secrets, base_url

    def save(self, *, company_id: str, org_id: str, user_id: str | None, payload: dict[str, Any], connection_id: str | None = None,
             source: str = "manual") -> dict[str, Any]:
        previous = self.require(connection_id, company_id=company_id, org_id=org_id) if connection_id else None
        key = previous["provider_key"] if previous else str(payload.get("provider_key") or "")
        spec = self._spec(key)
        if spec is None:
            raise StoreConnectionError(f"Proveedor de tienda desconocido: {key}")
        config, secrets, base_url = self._clean(spec, payload, previous)
        missing = spec.missing(base_url, config, set(secrets))
        now = int(time.time())
        row = {
            "connection_id": previous["connection_id"] if previous else f"store_{uuid.uuid4().hex[:16]}",
            "company_id": company_id, "org_id": org_id, "provider_key": key,
            "label": str(payload.get("label") or (previous or {}).get("label") or spec.label)[:120],
            "base_url": base_url, "config_json": json.dumps(config, ensure_ascii=False), "secrets_enc": self._encrypt(secrets),
            "secret_hints_json": json.dumps({name: _hint(value) for name, value in secrets.items()}),
            "status": "incompleta" if missing else "active", "missing_json": json.dumps(missing, ensure_ascii=False),
            "source": (previous or {}).get("source") or source, "created_by": (previous or {}).get("created_by") or user_id,
            "created_at": (previous or {}).get("created_at") or now, "updated_at": now,
        }
        self.store.upsert(row)
        return self.public(self.store.get(row["connection_id"]) or row)

    def require(self, connection_id: str | None, *, company_id: str, org_id: str) -> dict[str, Any]:
        row = self.store.get(connection_id or "")
        if row is None or row["company_id"] != company_id or row["org_id"] != org_id:
            raise StoreConnectionError("Conexion de tienda no encontrada en este tenant", 404)
        return row

    def list(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        return [self.public(row) for row in self.store.list(company_id=company_id, org_id=org_id)]

    def delete(self, connection_id: str, *, company_id: str, org_id: str) -> None:
        self.require(connection_id, company_id=company_id, org_id=org_id)
        self.store.delete(connection_id)

    # --------------------------------------------------------------- uso
    def build_provider(self, row: dict[str, Any], transport: Any = None) -> Any:
        if row["status"] != "active":
            raise StoreConnectionError("La conexion de tienda esta incompleta: " + ", ".join(json.loads(row["missing_json"] or "[]")), 409)
        return registry.build(row["provider_key"], self.settings(row, transport, strict=True))

    def test(self, connection_id: str, *, company_id: str, org_id: str, transport: Any = None) -> dict[str, Any]:
        row = self.require(connection_id, company_id=company_id, org_id=org_id)
        started = time.perf_counter()
        try:
            provider = self.build_provider(row, transport)
            # Fase 23: si el proveedor sabe describirse (Shopify: shop { name }), se muestra el nombre de la tienda.
            described = provider.describe() if callable(getattr(provider, "describe", None)) else {}
            result = registry.probe(provider)
            ok = bool(result.get("ok", True)) and not result.get("error")
            products = ((result.get("data") or {}).get("items") if isinstance(result.get("data"), dict) else None) or []
            detail = (f"Tienda \"{described['name']}\"; " if (described or {}).get("name") else "") + \
                f"Respondió en {int((time.perf_counter() - started) * 1000)} ms" + (f"; {len(products)} producto(s) de prueba" if products else "")
            if not ok:
                detail = str(result.get("message") or result.get("error") or "La tienda respondio con error")
        except (ProviderError, StoreConnectionError, RuntimeError, ValueError) as exc:
            ok, detail = False, str(exc)[:300]
        self.store.set_test(connection_id, ok, detail)
        return {"ok": ok, "detail": detail}

    WRITE_TOOLS = {"create_payment_link", "create_order", "create_order_draft", "send_verification_code", "verify_verification_code",
                   "create_checkout_link", "send_whatsapp"}

    def test_tool(self, connection_id: str, *, company_id: str, org_id: str, tool: str, arguments: dict[str, Any],
                  confirm_write: bool = False, transport: Any = None) -> dict[str, Any]:
        row = self.require(connection_id, company_id=company_id, org_id=org_id)
        if tool in self.WRITE_TOOLS and not confirm_write:
            raise StoreConnectionError("Esta herramienta escribe en la tienda: confirma la prueba (confirm_write)", 409)
        provider = self.build_provider(row, transport)
        started = time.perf_counter()
        try:
            if tool == "create_checkout_link":
                result = provider.create_shopping_list(**arguments)
            elif tool == "send_whatsapp":
                result = provider.send_whatsapp_message(tenant_id=provider.tenant_id, to=str(arguments.get("to") or ""), message=str(arguments.get("message") or ""))
            else:
                result = provider.execute_canonical(tenant_id=provider.tenant_id, tool=tool, channel="web", user_id=None, arguments=arguments)
            return {"ok": True, "duration_ms": int((time.perf_counter() - started) * 1000), "result": result}
        except (ProviderError, RuntimeError) as exc:
            return {"ok": False, "duration_ms": int((time.perf_counter() - started) * 1000), "error": str(exc)[:500]}

    # --------------------------------------------------------- migracion
    def migrate_legacy(self, *, company_id: str, org_id: str, user_id: str | None, agents: list[Any], env: dict[str, str]) -> dict[str, Any]:
        """Crea (una vez) la conexion ClubHx del tenant a partir de CLUBHX_* y de los campos clubhx_* de sus agentes."""
        existing = [row for row in self.store.list(company_id=company_id, org_id=org_id) if row["source"] == "migracion"]
        agent = next((item for item in agents if str(getattr(item, "clubhx_tenant_id", "") or "").strip()), None)
        config = {
            "tenant_id": str(getattr(agent, "clubhx_tenant_id", "") or "").strip() or env.get("CLUBHX_TENANT_ID", "").strip(),
            "shop_domain": str(getattr(agent, "clubhx_shop_domain", "") or "").strip() or env.get("CLUBHX_SHOP_DOMAIN", "").strip()
            or env.get("SHOP_DOMAIN", "").strip(),
            "storefront_url": str(getattr(agent, "clubhx_storefront_url", "") or "").strip() or env.get("CLUBHX_STOREFRONT_URL", "").strip(),
            "timeout_seconds": env.get("CLUBHX_TOOLS_TIMEOUT_SECONDS", "").strip() or 12,
        }
        try:
            tenant_map = json.loads(env.get("CLUBHX_TENANT_MAP", "") or "{}")
        except ValueError:
            tenant_map = {}
        entry = tenant_map.get(company_id) if isinstance(tenant_map, dict) else None
        if isinstance(entry, dict):
            for key in ("tenant_id", "shop_domain", "storefront_url"):
                config[key] = config[key] or str(entry.get(key) or "").strip()
        payload = {
            "provider_key": "clubhx", "label": "Tienda ClubHx", "base_url": env.get("CLUBHX_API_BASE_URL", "").strip(),
            "config": {key: value for key, value in config.items() if value not in (None, "")},
            "secrets": {"service_token": env.get("CLUBHX_SERVICE_TOKEN", "").strip(),
                        "shopping_list_service_token": env.get("CLUBHX_SHOPPING_LIST_SERVICE_TOKEN", "").strip()},
        }
        if existing:
            result = self.save(company_id=company_id, org_id=org_id, user_id=user_id, payload=payload, connection_id=existing[0]["connection_id"])
            return {"outcome": "updated", "connection": result}
        if not payload["base_url"] and not payload["secrets"]["service_token"] and not payload["config"].get("tenant_id"):
            return {"outcome": "nothing_to_migrate", "connection": None,
                    "missing": ["CLUBHX_API_BASE_URL", "CLUBHX_SERVICE_TOKEN", "tenant_id"]}
        result = self.save(company_id=company_id, org_id=org_id, user_id=user_id, payload=payload, source="migracion")
        return {"outcome": "created", "connection": result}
