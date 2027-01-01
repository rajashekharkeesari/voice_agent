"""Stdlib secret masking and reversible encryption helpers for tenant credentials."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

_ENC_PREFIX = "enc:v1:"
SECRET_FIELD_NAMES = frozenset(
    {
        "access_token",
        "auth_token",
        "twilio_auth_token",
        "api_key",
        "verify_token",
        "authorization",
        "secret",
        "password",
    }
)


def _master_key() -> bytes:
    raw = os.getenv("SECRETS_ENCRYPTION_KEY") or os.getenv("AUTH_SECRET") or os.getenv("SESSIONS_API_KEY") or "carevoice-local-dev-secret"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    if not plaintext or plaintext.startswith(_ENC_PREFIX):
        return plaintext
    data = plaintext.encode("utf-8")
    nonce = os.urandom(16)
    stream = _keystream(_master_key(), nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    return _ENC_PREFIX + base64.urlsafe_b64encode(nonce + cipher).decode("ascii")


def decrypt_secret(value: str) -> str:
    if not value or not value.startswith(_ENC_PREFIX):
        return value
    try:
        raw = base64.urlsafe_b64decode(value[len(_ENC_PREFIX) :].encode("ascii"))
        nonce, cipher = raw[:16], raw[16:]
        stream = _keystream(_master_key(), nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")
    except Exception:  # noqa: BLE001
        return ""


def mask_secret_value(value: str) -> str:
    if not value:
        return ""
    return "set"


def mask_config_dict(config: dict) -> dict:
    """Return a copy of config with sensitive fields replaced by 'set' (or '' if empty)."""
    if not isinstance(config, dict):
        return {}
    return {
        k: (mask_secret_value(str(v or "")) if k.lower() in SECRET_FIELD_NAMES else v)
        for k, v in config.items()
    }
