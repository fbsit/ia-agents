"""Errores de conectores con mensajes legibles en espanol."""

from __future__ import annotations

from typing import Any

import httpx

PROVIDER_LABEL = {"gmail": "Gmail", "google": "Google", "slack": "Slack"}

_AUTH_SLACK = {"not_authed", "invalid_auth", "token_revoked", "account_inactive", "token_expired", "no_permission"}
_SCOPE_SLACK = {"missing_scope", "not_allowed_token_type"}
_NOT_FOUND_SLACK = {"channel_not_found", "user_not_found", "thread_not_found", "message_not_found"}


class ConnectorError(RuntimeError):
    """Fallo real de un proveedor. ``auth_failed`` marca la conexion en estado error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
        auth_failed: bool = False,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after = retry_after
        self.auth_failed = auth_failed
        self.code = code


class ConnectorConfigError(ConnectorError):
    """Falta configuracion del servidor (client id/secret, signing secret...)."""


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def _google_reason(response: httpx.Response) -> str:
    try:
        payload: Any = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or "")[:300]
        if isinstance(error, str):
            return f"{error}: {payload.get('error_description') or ''}".strip(": ")[:300]
    return ""


def google_oauth_error(response: httpx.Response, action: str) -> ConnectorError:
    """Errores del endpoint de tokens de Google (canje del codigo o refresh)."""
    status = response.status_code
    reason = _google_reason(response)
    lowered = reason.lower()
    if "invalid_client" in lowered or "unauthorized_client" in lowered:
        return ConnectorError("Google rechazo GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (invalid_client): revisa las credenciales del cliente OAuth.", status_code=400, code="invalid_client")
    if "redirect_uri_mismatch" in lowered:
        return ConnectorError("El redirect URI no coincide con el registrado en Google Cloud (redirect_uri_mismatch).", status_code=400, code="redirect_uri")
    if "invalid_grant" in lowered:
        return ConnectorError(
            f"Google rechazo {action} (invalid_grant): el codigo expiro/ya se uso o el acceso fue revocado. Vuelve a conectar la cuenta.",
            status_code=401, auth_failed=True, code="auth",
        )
    if status == 429 or status >= 500:
        return ConnectorError(f"Google respondio con un error temporal (HTTP {status}) al {action}.", status_code=status, retryable=True, retry_after=_retry_after(response))
    return ConnectorError(f"Google rechazo {action} (HTTP {status})" + (f": {reason}" if reason else "."), status_code=status if status < 500 else 502, code="oauth")


def google_http_error(response: httpx.Response, action: str, label: str = "Gmail") -> ConnectorError:
    status = response.status_code
    reason = _google_reason(response)
    if status == 401 or "invalid_grant" in reason:
        return ConnectorError(
            "La conexion de Google expiro o fue revocada. Vuelve a conectarla en Tenant > Conexiones.",
            status_code=status,
            auth_failed=True,
            code="auth",
        )
    if status == 403:
        lowered = reason.lower()
        if "rate" in lowered and "limit" in lowered:
            return ConnectorError(
                f"Limite de cuota de {label} alcanzado al {action}; reintenta en unos segundos.",
                status_code=status,
                retryable=True,
                retry_after=_retry_after(response),
                code="rate_limited",
            )
        if "insufficient" in lowered or "scope" in lowered:
            return ConnectorError(
                f"{label} rechazo {action}: la cuenta de Google no otorgo el permiso necesario. Usa 'Ampliar permisos' en Tenant > Conexiones.",
                status_code=status,
                code="missing_scope",
            )
        return ConnectorError(
            f"{label} rechazo {action}: faltan permisos (scopes) en la conexion. Reconecta la cuenta aceptando todos los permisos."
            + (f" Detalle: {reason}" if reason else ""),
            status_code=status,
            code="scopes",
        )
    if status == 404:
        return ConnectorError(f"{label} no encontro el recurso al {action}." + (f" Detalle: {reason}" if reason else ""), status_code=404, code="not_found")
    if status == 429:
        wait = _retry_after(response)
        return ConnectorError(
            f"Limite de solicitudes de {label} alcanzado (429) al {action}"
            + (f"; reintenta en {int(wait)} s." if wait is not None else "; reintenta en unos segundos."),
            status_code=429,
            retryable=True,
            retry_after=wait,
            code="rate_limited",
        )
    if status >= 500:
        return ConnectorError(f"{label} respondio con un error temporal (HTTP {status}) al {action}.", status_code=status, retryable=True, code="upstream")
    return ConnectorError(
        f"{label} rechazo la solicitud al {action} (HTTP {status})" + (f": {reason}" if reason else "."),
        status_code=status,
        code="bad_request",
    )


def slack_api_error(error: str, action: str, response: httpx.Response | None = None, needed: str | None = None) -> ConnectorError:
    if error in _AUTH_SLACK:
        return ConnectorError(
            "La conexion de Slack expiro o fue revocada. Vuelve a conectarla en Conexiones.",
            status_code=401,
            auth_failed=True,
            code="auth",
        )
    if error in _SCOPE_SLACK:
        return ConnectorError(
            f"Slack rechazo {action}: a la app le falta el permiso {needed or 'requerido'}. Agrega el scope y reinstala la app.",
            status_code=403,
            code="scopes",
        )
    if error == "not_in_channel":
        return ConnectorError(
            f"El bot de Slack no es miembro del canal; invitalo con /invite antes de {action}.",
            status_code=403,
            code="not_in_channel",
        )
    if error in _NOT_FOUND_SLACK:
        return ConnectorError(f"Slack no encontro el recurso al {action} ({error}).", status_code=404, code="not_found")
    if error == "ratelimited":
        wait = _retry_after(response) if response is not None else None
        return ConnectorError(
            f"Limite de solicitudes de Slack alcanzado al {action}"
            + (f"; reintenta en {int(wait)} s." if wait is not None else "; reintenta en unos segundos."),
            status_code=429,
            retryable=True,
            retry_after=wait,
            code="rate_limited",
        )
    return ConnectorError(f"Slack rechazo {action}: {error}.", status_code=400, code=error)


def slack_http_error(response: httpx.Response, action: str) -> ConnectorError:
    if response.status_code == 429:
        return slack_api_error("ratelimited", action, response)
    if response.status_code >= 500:
        return ConnectorError(f"Slack respondio con un error temporal (HTTP {response.status_code}) al {action}.", status_code=response.status_code, retryable=True)
    return ConnectorError(f"Slack respondio HTTP {response.status_code} al {action}.", status_code=response.status_code)


def network_error(provider: str, action: str, exc: Exception) -> ConnectorError:
    label = PROVIDER_LABEL.get(provider, provider)
    if isinstance(exc, httpx.TimeoutException):
        return ConnectorError(f"Tiempo de espera agotado al {action} en {label}.", retryable=True, code="timeout")
    return ConnectorError(f"No se pudo conectar con {label} al {action}: {exc}", retryable=True, code="network")
