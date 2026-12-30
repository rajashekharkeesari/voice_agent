"""Email + password authentication using Python stdlib scrypt and HMAC-SHA256 tokens.

Zero extra packages required. Tokens are stateless base64url(payload).base64url(sig)
strings carrying the user id, email, and expiration timestamp.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.user import User

TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days


def _secret_key() -> bytes:
    raw = os.getenv("AUTH_SECRET") or os.getenv("SESSIONS_API_KEY") or "carevoice-local-dev-secret-change-me"
    return raw.encode("utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, dk_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        computed = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(computed, expected)
    except Exception:  # noqa: BLE001
        return False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def create_access_token(user: dict) -> str:
    payload = {
        "uid": user["id"],
        "email": user["email"],
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    encoded = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_secret_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url(sig)}"


def decode_access_token(token: str) -> dict | None:
    try:
        encoded, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(_secret_key(), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url(expected_sig), sig_b64):
            return None
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:  # noqa: BLE001
        return None


def _user_dict(row: User) -> dict:
    return {
        "id": row.id,
        "email": row.email,
        "phone": row.phone or "",
        "hospital_name": row.hospital_name or "",
        "full_name": row.full_name or "",
        "created_at": row.created_at,
    }


def register_user(
    *,
    email: str,
    password: str,
    phone: str = "",
    hospital_name: str = "",
    full_name: str = "",
) -> dict:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError("Please enter a valid email address.")
    if not password or len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    with get_session() as db:
        if db.query(User).filter(User.email == clean_email).first() is not None:
            raise ValueError("An account with this email already exists. Please sign in.")
        row = User(
            email=clean_email,
            phone=(phone or "").strip(),
            hospital_name=(hospital_name or "").strip(),
            full_name=(full_name or "").strip(),
            password_hash=hash_password(password),
            created_at=_now(),
        )
        db.add(row)
        db.commit()
        user = _user_dict(row)
    return {"token": create_access_token(user), "user": user}


def authenticate_user(*, email: str, password: str) -> dict | None:
    clean_email = (email or "").strip().lower()
    if not clean_email or not password:
        return None
    with get_session() as db:
        row = db.query(User).filter(User.email == clean_email).first()
        if row is None or not verify_password(password, row.password_hash):
            return None
        user = _user_dict(row)
    return {"token": create_access_token(user), "user": user}


def get_user_by_id(user_id: int) -> dict | None:
    with get_session() as db:
        row = db.get(User, user_id)
        return _user_dict(row) if row is not None else None


def get_user_from_authorization(authorization: str | None) -> dict | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    payload = decode_access_token(token.strip())
    if not payload or "uid" not in payload:
        return None
    return get_user_by_id(int(payload["uid"]))
