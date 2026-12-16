"""
Servicio de conexiones nativas (Gmail y Slack) por tenant.

- OAuth: URL de autorizacion (con PKCE para Google), canje del codigo y
  guardado de tokens cifrados. El estado firmado lo genera y valida el
  gateway (Spring); aqui se guarda el nonce de un solo uso con el
  code_verifier, ligado al tenant.
- Tokens: refresco automatico de Google (refresh_token grant) serializado por
  conexion; Slack (bot token sin expiracion, o con rotacion si la app la usa).
- Nunca devuelve tokens: ``public_view`` solo expone metadatos.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Callable

import httpx

from . import gmail_api, slack_api
from .crypto import TokenCipher
from .errors import ConnectorConfigError, ConnectorError
from .store import ConnectorStore

logger = logging.getLogger(__name__)

PROVIDERS = ("gmail", "slack")
ENV_VARS: dict[str, dict[str, str]] = {
    "gmail": {"client_id": "GOOGLE_CLIENT_ID", "client_secret": "GOOGLE_CLIENT_SECRET", "pubsub_topic": "GOOGLE_PUBSUB_TOPIC", "push_token": "GMAIL_PUSH_TOKEN"},
    "slack": {"client_id": "SLACK_CLIENT_ID", "client_secret": "SLACK_CLIENT_SECRET", "signing_secret": "SLACK_SIGNING_SECRET"},
}
REFRESH_MARGIN_SECONDS = 120
DEFAULT_TIMEOUT_S = 20.0


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def mask_hint(value: str | None) -> str | None:
    if not value:
        return None
    return "…" + value[-4:] if len(value) >= 8 else "…"


class ConnectionService:
    def __init__(
        self,
        store: ConnectorStore,
        cipher: TokenCipher,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.cipher = cipher
        self.transport = transport
        self.clock = clock
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -------------------------------------------------------------- helpers
    def client(self, timeout_s: float = DEFAULT_TIMEOUT_S) -> httpx.Client:
        kwargs: dict[str, Any] = {"timeout": max(1.0, min(timeout_s, 60.0)), "follow_redirects": False}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.Client(**kwargs)

    def _lock_for(self, connection_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(connection_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[connection_id] = lock
            return lock

    # ------------------------------------------------- credenciales por tenant
    def credentials(self, provider: str, company_id: str | None, org_id: str | None) -> dict[str, Any]:
        """
        Credenciales OAuth efectivas: primero la app propia del tenant (Tenants > Conexiones),
        si no, la credencial global de la plataforma (variables de entorno del AI Engine).
        """
        if provider not in PROVIDERS:
            raise ConnectorError(f"Proveedor no soportado: {provider}", status_code=404)
        app = self.store.get_app(company_id=company_id, org_id=org_id, provider=provider) if company_id and org_id else None
        if app and app.get("client_id") and app.get("client_secret_enc"):
            return {
                "source": "tenant",
                "client_id": app["client_id"],
                "client_secret": self.cipher.decrypt(app.get("client_secret_enc")) or "",
                "signing_secret": self.cipher.decrypt(app.get("signing_secret_enc")) or "",
                "pubsub_topic": app.get("pubsub_topic") or "",
                "push_token": self.cipher.decrypt(app.get("push_token_enc")) or "",
                "app_key": app["app_key"],
            }
        names = ENV_VARS[provider]
        env = {key: _env(name) for key, name in names.items()}
        configured = bool(env.get("client_id") and env.get("client_secret"))
        return {
            "source": "env" if configured else "none",
            "client_id": env.get("client_id", ""),
            "client_secret": env.get("client_secret", ""),
            "signing_secret": env.get("signing_secret", ""),
            "pubsub_topic": env.get("pubsub_topic", ""),
            "push_token": env.get("push_token", ""),
            "app_key": None,
        }

    def app_view(self, provider: str, company_id: str, org_id: str) -> dict[str, Any]:
        """Vista segura de la app OAuth del tenant: nunca incluye secretos, solo pistas enmascaradas."""
        app = self.store.get_app(company_id=company_id, org_id=org_id, provider=provider)
        names = ENV_VARS[provider]
        env_configured = bool(_env(names["client_id"]) and _env(names["client_secret"]))
        view: dict[str, Any] = {
            "provider": provider,
            "has_tenant_app": bool(app),
            "env_available": env_configured,
            "client_id": None,
            "client_secret_hint": None,
            "signing_secret_hint": None,
            "pubsub_topic": None,
            "push_token_hint": None,
            "app_key": None,
            "updated_at": None,
            "updated_by": None,
        }
        if app:
            view.update(
                client_id=app.get("client_id") or None,
                client_secret_hint=mask_hint(self.cipher.decrypt(app.get("client_secret_enc"))),
                signing_secret_hint=mask_hint(self.cipher.decrypt(app.get("signing_secret_enc"))),
                pubsub_topic=app.get("pubsub_topic") or None,
                push_token_hint=mask_hint(self.cipher.decrypt(app.get("push_token_enc"))),
                app_key=app["app_key"],
                updated_at=app.get("updated_at"),
                updated_by=app.get("updated_by"),
            )
        return view

    def provider_config(self, provider: str, company_id: str | None = None, org_id: str | None = None) -> dict[str, Any]:
        creds = self.credentials(provider, company_id, org_id)
        configured = creds["source"] != "none"
        names = ENV_VARS[provider]
        missing = [] if configured else ["Client ID", "Client Secret"]
        base: dict[str, Any] = {
            "provider": provider,
            "configured": configured,
            "source": creds["source"],
            "missing": missing,
            "missing_env": [names["client_id"], names["client_secret"]] if not configured else [],
            "app_key": creds["app_key"],
        }
        if provider == "gmail":
            push_path = f"/api/webhooks/gmail/push/{creds['app_key']}" if creds["app_key"] else "/api/webhooks/gmail/push"
            base.update(
                scopes=list(gmail_api.SCOPES),
                workspace_scopes=list(gmail_api.WORKSPACE_SCOPES),
                callback_path="/connections/oauth/gmail/callback",
                push_enabled=bool(creds["pubsub_topic"]),
                push_topic=creds["pubsub_topic"] or None,
                push_token_configured=bool(creds["push_token"]),
                push_path=push_path,
                poll_seconds=_poll_seconds(),
            )
        else:
            events_path = f"/api/webhooks/slack/events/{creds['app_key']}" if creds["app_key"] else "/api/webhooks/slack/events"
            base.update(
                scopes=list(slack_api.BOT_SCOPES),
                callback_path="/connections/oauth/slack/callback",
                events_configured=bool(creds["signing_secret"]),
                events_path=events_path,
            )
        return base

    def providers_status(self, company_id: str | None = None, org_id: str | None = None) -> dict[str, Any]:
        result = {}
        for provider in PROVIDERS:
            status = self.provider_config(provider, company_id, org_id)
            if company_id and org_id:
                status["app"] = self.app_view(provider, company_id, org_id)
            result[provider] = status
        return result

    def _require_configured(self, provider: str, company_id: str | None, org_id: str | None) -> dict[str, Any]:
        creds = self.credentials(provider, company_id, org_id)
        if creds["source"] == "none":
            label = "Gmail (Google Cloud)" if provider == "gmail" else "Slack"
            names = ENV_VARS[provider]
            raise ConnectorConfigError(
                f"Falta configurar las credenciales OAuth de {label} para este tenant (Client ID y Client Secret en Tenants > Conexiones)"
                f" y no hay credencial global ({names['client_id']}, {names['client_secret']}).",
                status_code=409,
                code="not_configured",
            )
        return creds

    # ------------------------------------------------------ CRUD app tenant
    def save_app(self, provider: str, *, company_id: str, org_id: str, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if provider not in PROVIDERS:
            raise ConnectorError(f"Proveedor no soportado: {provider}", status_code=404)
        existing = self.store.get_app(company_id=company_id, org_id=org_id, provider=provider)

        def clean(key: str, limit: int) -> str | None:
            value = payload.get(key)
            if value is None:
                return None
            text = str(value).strip()
            if not text:
                return None  # vacio = conservar el valor guardado
            if len(text) > limit or any(ch.isspace() for ch in text):
                raise ConnectorError(f"Valor no valido en '{key}'", status_code=400)
            return text

        client_id = clean("client_id", 300)
        client_secret = clean("client_secret", 500)
        values: dict[str, Any] = {"updated_by": user_id}
        if existing is None and (not client_id or not client_secret):
            raise ConnectorError("Para guardar la app del tenant indica Client ID y Client Secret", status_code=400)
        warnings: list[str] = []
        if client_id:
            if existing and existing.get("client_id") and existing["client_id"] != client_id:
                live = self.store.count_live_connections(company_id=company_id, org_id=org_id, provider=provider)
                if live:
                    warnings.append(f"Cambiaste el Client ID: las {live} cuenta(s) conectadas con la app anterior deberan reconectarse.")
            values["client_id"] = client_id
        if client_secret:
            values["client_secret_enc"] = self.cipher.encrypt(client_secret)
        if provider == "slack":
            signing = clean("signing_secret", 500)
            if signing:
                values["signing_secret_enc"] = self.cipher.encrypt(signing)
        else:
            topic = payload.get("pubsub_topic")
            if isinstance(topic, str) and topic.strip():
                if not re.fullmatch(r"projects/[^/\s]+/topics/[^/\s]+", topic.strip()):
                    raise ConnectorError("pubsub_topic debe tener la forma projects/<proyecto>/topics/<tema>", status_code=400)
                values["pubsub_topic"] = topic.strip()
            push = clean("push_token", 200)
            if push:
                values["push_token_enc"] = self.cipher.encrypt(push)
        new_key = secrets.token_urlsafe(24) if existing is None or payload.get("rotate_app_key") else None
        if existing is not None and payload.get("rotate_app_key"):
            warnings.append("Se genero una nueva URL de eventos: actualizala en la configuracion del proveedor.")
        self.store.save_app(company_id=company_id, org_id=org_id, provider=provider, values=values, app_key=new_key)
        view = self.app_view(provider, company_id, org_id)
        view["warnings"] = warnings
        return view

    def delete_app(self, provider: str, *, company_id: str, org_id: str) -> dict[str, Any]:
        """Solo si no hay cuentas vivas autorizadas con ella (si no, refresh/revoke quedarian huerfanos)."""
        if provider not in PROVIDERS:
            raise ConnectorError(f"Proveedor no soportado: {provider}", status_code=404)
        if self.store.get_app(company_id=company_id, org_id=org_id, provider=provider) is None:
            raise ConnectorError("Este tenant no tiene una app propia para este proveedor", status_code=404)
        live = [
            row for row in self.store.list_connections(company_id=company_id, org_id=org_id, provider=provider)
            if row.get("oauth_source") == "tenant"
        ]
        if live:
            raise ConnectorError(
                f"Hay {len(live)} cuenta(s) conectadas con esta app: desconectalas primero (se revoca el acceso en el proveedor) y luego elimina las credenciales.",
                status_code=409,
                code="has_connections",
            )
        self.store.delete_app(company_id=company_id, org_id=org_id, provider=provider)
        return {"provider": provider, "deleted": True}

    def app_by_key(self, app_key: str, provider: str) -> dict[str, Any] | None:
        app = self.store.get_app_by_key(app_key)
        if app is None or app["provider"] != provider:
            return None
        return app

    # ---------------------------------------------------------------- OAuth
    def authorization_url(self, *, provider: str, org_id: str, company_id: str, user_id: str, state: str,
                          nonce: str, redirect_uri: str, scope_set: str = "gmail") -> str:
        creds = self._require_configured(provider, company_id, org_id)
        if not state or not nonce or not redirect_uri:
            raise ConnectorError("Faltan state, nonce o redirect_uri", status_code=400)
        verifier: str | None = None
        if provider == "gmail":
            verifier = secrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
            scopes = gmail_api.SCOPE_SETS.get(scope_set or "gmail", gmail_api.SCOPES)
            url = gmail_api.authorization_url(client_id=creds["client_id"], redirect_uri=redirect_uri, state=state, code_challenge=challenge, scopes=scopes)
        else:
            url = slack_api.authorization_url(client_id=creds["client_id"], redirect_uri=redirect_uri, state=state)
        self.store.put_pending(
            nonce=nonce, provider=provider, org_id=org_id, company_id=company_id, user_id=user_id,
            code_verifier=verifier, redirect_uri=redirect_uri,
        )
        return url

    def exchange(self, *, provider: str, code: str, nonce: str, org_id: str, company_id: str, user_id: str,
                 redirect_uri: str) -> dict[str, Any]:
        creds = self._require_configured(provider, company_id, org_id)
        pending = self.store.pop_pending(nonce)
        if (
            pending is None
            or pending["provider"] != provider
            or pending["org_id"] != org_id
            or pending["company_id"] != company_id
            or pending["redirect_uri"] != redirect_uri
        ):
            raise ConnectorError("La autorizacion OAuth expiro o no corresponde a este tenant; vuelve a intentarlo.", status_code=400, code="state")
        if not code:
            raise ConnectorError("El proveedor no envio el codigo de autorizacion", status_code=400)
        with self.client() as client:
            if provider == "gmail":
                tokens = gmail_api.exchange_code(
                    client,
                    client_id=creds["client_id"],
                    client_secret=creds["client_secret"],
                    code=code,
                    redirect_uri=redirect_uri,
                    code_verifier=pending.get("code_verifier"),
                )
                access = str(tokens.get("access_token") or "")
                if not access:
                    raise ConnectorError("Google no devolvio access_token", status_code=502)
                profile = gmail_api.get_profile(client, access)
                email = str(profile.get("emailAddress") or "")
                expires_in = int(tokens.get("expires_in") or 3600)
                row = self.store.upsert_connection(
                    match={"org_id": org_id, "company_id": company_id, "provider": "gmail", "account_email": email},
                    values={
                        "account_label": email,
                        "scopes": str(tokens.get("scope") or " ".join(gmail_api.SCOPES)),
                        "access_token_enc": self.cipher.encrypt(access),
                        "refresh_token_enc": self.cipher.encrypt(tokens.get("refresh_token")),
                        "expires_at": int(self.clock()) + expires_in,
                        "created_by": user_id,
                        "gmail_history_id": None,
                        "oauth_client_id": creds["client_id"],
                        "oauth_source": creds["source"],
                    },
                )
            else:
                tokens = slack_api.exchange_code(
                    client,
                    client_id=creds["client_id"],
                    client_secret=creds["client_secret"],
                    code=code,
                    redirect_uri=redirect_uri,
                )
                access = str(tokens.get("access_token") or "")
                if not access:
                    raise ConnectorError("Slack no devolvio el bot token", status_code=502)
                team = tokens.get("team") if isinstance(tokens.get("team"), dict) else {}
                identity = slack_api.auth_test(client, access)
                team_name = str(team.get("name") or identity.get("team") or "")
                bot_user = str(tokens.get("bot_user_id") or identity.get("user_id") or "")
                bot_name = str(identity.get("user") or "bot")
                expires_in = tokens.get("expires_in")
                row = self.store.upsert_connection(
                    match={"org_id": org_id, "company_id": company_id, "provider": "slack", "team_id": str(team.get("id") or identity.get("team_id") or "")},
                    values={
                        "account_label": f"{team_name} · @{bot_name}",
                        "team_name": team_name,
                        "bot_user_id": bot_user,
                        "scopes": str(tokens.get("scope") or ",".join(slack_api.BOT_SCOPES)).replace(",", " "),
                        "access_token_enc": self.cipher.encrypt(access),
                        "refresh_token_enc": self.cipher.encrypt(tokens.get("refresh_token")),
                        "expires_at": int(self.clock()) + int(expires_in) if expires_in else None,
                        "created_by": user_id,
                        "oauth_client_id": creds["client_id"],
                        "oauth_source": creds["source"],
                    },
                )
        return self.store.public_view(row)

    # ------------------------------------------------------------- consulta
    def list_public(self, *, company_id: str, org_id: str) -> list[dict[str, Any]]:
        items = []
        for row in self.store.list_connections(company_id=company_id, org_id=org_id):
            view = self.store.public_view(row)
            view["trigger_count"] = len(self.store.list_registrations(connection_id=row["connection_id"]))
            items.append(view)
        return items

    def require(self, connection_id: str, *, company_id: str, org_id: str, provider: str | None = None) -> dict[str, Any]:
        if not connection_id:
            label = {"gmail": "Gmail", "slack": "Slack"}.get(provider or "", "")
            raise ConnectorError(f"Selecciona una conexion de {label} para este nodo".replace("de  ", ""), status_code=400)
        row = self.store.get_connection(connection_id)
        if row is None or row["company_id"] != company_id or row["org_id"] != org_id:
            raise ConnectorError("La conexion no existe en esta organizacion", status_code=404)
        if provider and row["provider"] != provider:
            raise ConnectorError(f"La conexion seleccionada es de {row['provider']}, no de {provider}", status_code=400)
        if row["status"] == "revoked":
            raise ConnectorError("La conexion fue desconectada; vuelve a conectarla en Conexiones.", status_code=409, auth_failed=True)
        return row

    # -------------------------------------------------------------- tokens
    def _refresh_locked(self, row: dict[str, Any], client: httpx.Client) -> str:
        refresh = self.cipher.decrypt(row.get("refresh_token_enc"))
        if not refresh:
            raise ConnectorError(
                "El token de la conexion expiro y no hay refresh token; vuelve a conectarla en Conexiones.",
                status_code=401,
                auth_failed=True,
            )
        creds = self._require_configured(row["provider"], row["company_id"], row["org_id"])
        if row.get("oauth_client_id") and row["oauth_client_id"] != creds["client_id"]:
            raise ConnectorError(
                "La conexion se autorizo con otra app OAuth (Client ID distinto al configurado ahora en el tenant); vuelve a conectarla.",
                status_code=401,
                auth_failed=True,
            )
        if row["provider"] == "gmail":
            tokens = gmail_api.refresh_access_token(
                client, client_id=creds["client_id"], client_secret=creds["client_secret"], refresh_token=refresh
            )
        else:
            tokens = slack_api.refresh_token(client, client_id=creds["client_id"], client_secret=creds["client_secret"], refresh=refresh)
        access = str(tokens.get("access_token") or "")
        if not access:
            raise ConnectorError("El proveedor no devolvio un token renovado", status_code=502)
        values: dict[str, Any] = {
            "access_token_enc": self.cipher.encrypt(access),
            "expires_at": int(self.clock()) + int(tokens.get("expires_in") or 3600),
            "status": "active",
            "last_error": None,
        }
        if tokens.get("refresh_token"):
            values["refresh_token_enc"] = self.cipher.encrypt(tokens["refresh_token"])
        self.store.update_connection(row["connection_id"], **values)
        return access

    def access_token(self, row: dict[str, Any], client: httpx.Client, *, force_refresh: bool = False) -> str:
        """Token vigente; refresca (una sola vez a la vez por conexion) si vence en < 2 min."""
        expires_at = row.get("expires_at")
        needs = force_refresh or (expires_at is not None and int(expires_at) - REFRESH_MARGIN_SECONDS <= self.clock())
        if not needs:
            token = self.cipher.decrypt(row.get("access_token_enc"))
            if token:
                return token
        with self._lock_for(row["connection_id"]):
            fresh = self.store.get_connection(row["connection_id"]) or row
            fresh_exp = fresh.get("expires_at")
            # Otro hilo pudo refrescar mientras esperabamos el lock.
            if not force_refresh and fresh_exp is not None and int(fresh_exp) - REFRESH_MARGIN_SECONDS > self.clock():
                token = self.cipher.decrypt(fresh.get("access_token_enc"))
                if token:
                    return token
            if force_refresh and fresh.get("access_token_enc") != row.get("access_token_enc"):
                token = self.cipher.decrypt(fresh.get("access_token_enc"))
                if token:
                    return token
            return self._refresh_locked(fresh, client)

    def call(self, row: dict[str, Any], fn: Callable[[httpx.Client, str], Any], *, timeout_s: float = DEFAULT_TIMEOUT_S) -> Any:
        """Ejecuta ``fn(client, token)``; ante 401 de Google refresca una vez y reintenta."""
        with self.client(timeout_s) as client:
            try:
                token = self.access_token(row, client)
                try:
                    result = fn(client, token)
                except ConnectorError as exc:
                    if exc.auth_failed and row["provider"] == "gmail" and row.get("refresh_token_enc"):
                        token = self.access_token(row, client, force_refresh=True)
                        result = fn(client, token)
                    else:
                        raise
            except ConnectorError as exc:
                if exc.auth_failed:
                    self.store.update_connection(row["connection_id"], status="error", last_error=str(exc)[:500])
                raise
        self.store.touch(row["connection_id"])
        if row.get("status") == "error":
            self.store.update_connection(row["connection_id"], status="active", last_error=None)
        return result

    # ----------------------------------------------------------- test/revoke
    def test(self, connection_id: str, *, company_id: str, org_id: str) -> dict[str, Any]:
        row = self.require(connection_id, company_id=company_id, org_id=org_id)
        started = time.perf_counter()
        try:
            if row["provider"] == "gmail":
                profile = self.call(row, lambda client, token: gmail_api.get_profile(client, token))
                detail = {"email": profile.get("emailAddress"), "messages_total": profile.get("messagesTotal")}
            else:
                identity = self.call(row, lambda client, token: slack_api.auth_test(client, token))
                detail = {"team": identity.get("team"), "user": identity.get("user"), "team_id": identity.get("team_id")}
        except ConnectorError as exc:
            self.store.update_connection(row["connection_id"], last_error=str(exc)[:500], **({"status": "error"} if exc.auth_failed else {}))
            return {"ok": False, "connection_id": connection_id, "error": str(exc), "latency_ms": int((time.perf_counter() - started) * 1000)}
        self.store.update_connection(row["connection_id"], status="active", last_error=None)
        return {"ok": True, "connection_id": connection_id, "detail": detail, "latency_ms": int((time.perf_counter() - started) * 1000)}

    def revoke(self, connection_id: str, *, company_id: str, org_id: str) -> dict[str, Any]:
        row = self.store.get_connection(connection_id)
        if row is None or row["company_id"] != company_id or row["org_id"] != org_id:
            raise ConnectorError("La conexion no existe en esta organizacion", status_code=404)
        provider_revoked = False
        provider_error = None
        try:
            token = self.cipher.decrypt(row.get("refresh_token_enc")) or self.cipher.decrypt(row.get("access_token_enc"))
            if token:
                with self.client(10) as client:
                    if row["provider"] == "gmail":
                        gmail_api.revoke(client, token)
                    else:
                        slack_api.revoke(client, self.cipher.decrypt(row.get("access_token_enc")) or token)
                provider_revoked = True
        except Exception as exc:  # noqa: BLE001 - la baja local se hace igual
            provider_error = str(exc)
        self.store.update_connection(
            connection_id,
            status="revoked",
            access_token_enc=None,
            refresh_token_enc=None,
            last_error=(f"Revocacion en el proveedor fallo: {provider_error}"[:500] if provider_error else None),
            gmail_history_id=None,
        )
        disabled = [reg for reg in self.store.list_registrations(connection_id=connection_id)]
        for reg in disabled:
            self.store.mark_registration_run(reg["flow_id"], reg["node_id"], "Conexion desconectada")
        return {
            "connection_id": connection_id,
            "status": "revoked",
            "provider_revoked": provider_revoked,
            "provider_error": provider_error,
            "affected_triggers": len(disabled),
        }


def _poll_seconds() -> int:
    try:
        return max(15, int(os.getenv("GMAIL_POLL_SECONDS", "60")))
    except ValueError:
        return 60


def build_connection_service_from_env(sqlite_db_path: str) -> ConnectionService | None:
    from pathlib import Path

    from .crypto import load_master_key

    try:
        store = ConnectorStore(sqlite_db_path)
        cipher = TokenCipher(load_master_key(Path(sqlite_db_path).parent))
        return ConnectionService(store, cipher)
    except Exception as exc:  # noqa: BLE001 - el resto del motor funciona sin conectores
        logger.warning("connectors_disabled reason=init_failed detail=%s", exc)
        return None
