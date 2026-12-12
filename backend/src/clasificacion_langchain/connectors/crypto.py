"""
Cifrado autenticado de tokens OAuth sin dependencias externas.

El entorno no trae ``cryptography`` (Fernet/AES) y la regla del proyecto es no
sumar dependencias, asi que se usa una construccion estandar basada solo en
HMAC-SHA256 (stdlib):

- Claves: ``enc_key = HMAC(master, "enc")`` y ``mac_key = HMAC(master, "mac")``.
- Cifrado: flujo en modo contador, ``keystream_i = HMAC(enc_key, nonce || i)``
  (HMAC como PRF; nonce aleatorio de 16 bytes por token).
- Autenticacion: encrypt-then-MAC, ``tag = HMAC(mac_key, "v1" || nonce || ct)``
  verificado en tiempo constante antes de descifrar.

Formato: ``v1:`` + base64url(nonce || ct || tag). El prefijo de version permite
migrar a Fernet/AES-GCM mas adelante sin perder los tokens ya guardados.

Clave maestra (32 bytes), en este orden:
1. ``CONNECTIONS_ENCRYPTION_KEY`` (base64/hex o texto >= 32 caracteres).
2. Archivo ``connections.key`` junto a la base SQLite (se crea con 0600 la
   primera vez). Asi la clave no vive en la misma base que los tokens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

_VERSION = b"v1"
_NONCE = 16
_TAG = 32


class TokenCipherError(ValueError):
    pass


def _decode_key(raw: str) -> bytes:
    text = raw.strip()
    for decoder in (bytes.fromhex, lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))):
        try:
            decoded = decoder(text)
        except (ValueError, TypeError):
            continue
        if len(decoded) >= 32:
            return hashlib.sha256(decoded).digest()
    if len(text) >= 32:
        return hashlib.sha256(text.encode("utf-8")).digest()
    raise TokenCipherError("CONNECTIONS_ENCRYPTION_KEY debe tener al menos 32 bytes (hex, base64 o texto)")


def load_master_key(key_dir: str | Path | None) -> bytes:
    env_key = os.getenv("CONNECTIONS_ENCRYPTION_KEY", "").strip()
    if env_key:
        return _decode_key(env_key)
    directory = Path(key_dir) if key_dir else Path.cwd()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "connections.key"
    if not path.exists():
        material = secrets.token_bytes(32)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(base64.urlsafe_b64encode(material))
    return _decode_key(path.read_text(encoding="utf-8"))


class TokenCipher:
    def __init__(self, master_key: bytes) -> None:
        if len(master_key) < 32:
            raise TokenCipherError("La clave maestra debe tener 32 bytes")
        self._enc = hmac.new(master_key, b"enc", hashlib.sha256).digest()
        self._mac = hmac.new(master_key, b"mac", hashlib.sha256).digest()

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        blocks = []
        for counter in range((length + 31) // 32):
            blocks.append(hmac.new(self._enc, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        return b"".join(blocks)[:length]

    def encrypt(self, plaintext: str | None) -> str | None:
        if plaintext is None or plaintext == "":
            return None
        data = plaintext.encode("utf-8")
        nonce = secrets.token_bytes(_NONCE)
        ciphertext = bytes(a ^ b for a, b in zip(data, self._keystream(nonce, len(data))))
        tag = hmac.new(self._mac, _VERSION + nonce + ciphertext, hashlib.sha256).digest()
        return "v1:" + base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")

    def decrypt(self, token: str | None) -> str | None:
        if not token:
            return None
        if not token.startswith("v1:"):
            raise TokenCipherError("Formato de token cifrado desconocido")
        try:
            blob = base64.urlsafe_b64decode(token[3:].encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise TokenCipherError("Token cifrado corrupto") from exc
        if len(blob) < _NONCE + _TAG:
            raise TokenCipherError("Token cifrado corrupto")
        nonce, ciphertext, tag = blob[:_NONCE], blob[_NONCE:-_TAG], blob[-_TAG:]
        expected = hmac.new(self._mac, _VERSION + nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, tag):
            raise TokenCipherError("Token cifrado alterado o clave distinta")
        plain = bytes(a ^ b for a, b in zip(ciphertext, self._keystream(nonce, len(ciphertext))))
        return plain.decode("utf-8")
