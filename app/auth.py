"""Authentication for the claims-desk chatbot.

Users and roles come from the read-only claims database. Passwords live in a separate SQLite file
(CACHE_DIR/auth.sqlite) as scrypt hashes. Sessions are HS256 JWTs.

Env: AUTH_MODE (contract|enforced), AUTH_SECRET, AUTH_DEMO_PASSWORD, AUTH_TOKEN_HOURS.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import sys
import threading
import time
import uuid

import jwt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import db  # noqa: E402

log = logging.getLogger("auth")
GENERIC_FAIL = "Invalid user id or password."
MAX_FAIL_USER, MAX_FAIL_IP, WINDOW_S = 5, 20, 15 * 60
STAFF_ROLES = {"claims_executive", "claims_manager"}

_lock = threading.Lock()
_fails: dict[str, list[float]] = {}
_denied: dict[str, float] = {}  # jti -> exp
_secret: str | None = None


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.message, self.status = message, status


def mode() -> str:
    return "enforced" if os.environ.get("AUTH_MODE", "contract").strip().lower() == "enforced" else "contract"


def _get_secret() -> str:
    global _secret
    if _secret is None:
        s = os.environ.get("AUTH_SECRET", "").strip()
        if not s:
            s = secrets.token_urlsafe(48)
            log.warning("AUTH_SECRET is not set: generated a random one, tokens will not survive a restart")
        _secret = s
    return _secret


def reset_secret() -> None:
    global _secret
    _secret = None


# ---- users -----------------------------------------------------------------------------------------------

def lookup_user(user_id: str) -> dict | None:
    """Return {id, role, name} from the database. head_of_claims signs in as claims_manager.
    Surveyors are returned with role 'surveyor' (they cannot sign in)."""
    uid = (user_id or "").strip()
    if uid.startswith("CU-"):
        c = db.customer(uid)
        return {"id": uid, "role": "customer", "name": c["full_name"]} if c else None
    if uid.startswith("ST-"):
        s = db.staff(uid)
        if not s:
            return None
        role = "claims_manager" if s["role"] == "head_of_claims" else s["role"]
        return {"id": uid, "role": role, "name": s["full_name"]}
    return None


def can_sign_in(user: dict | None) -> bool:
    return bool(user) and (user["role"] == "customer" or user["role"] in STAFF_ROLES)


# ---- credential store ------------------------------------------------------------------------------------

def _store() -> sqlite3.Connection:
    path = os.path.join(config.CACHE_DIR, "auth.sqlite")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS credentials (user_id TEXT PRIMARY KEY, salt BLOB NOT NULL, hash BLOB NOT NULL)")
    return c


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def set_password(user_id: str, password: str) -> None:
    if not lookup_user(user_id):
        raise ValueError(f"unknown user {user_id}")
    if not password:
        raise ValueError("empty password")
    salt = secrets.token_bytes(16)
    with _lock, _store() as c:
        c.execute("INSERT OR REPLACE INTO credentials VALUES (?,?,?)", (user_id, salt, _hash(password, salt)))
    c.close()


def _check_password(user_id: str, password: str) -> bool:
    demo = os.environ.get("AUTH_DEMO_PASSWORD", "")
    with _lock:
        c = _store()
        try:
            row = c.execute("SELECT salt, hash FROM credentials WHERE user_id=?", (user_id,)).fetchone()
            if row is None:
                # Lazy seeding: first sign-in with the demo password stores a hash for this user.
                if demo and hmac.compare_digest(password.encode(), demo.encode()):
                    salt = secrets.token_bytes(16)
                    with c:
                        c.execute("INSERT OR IGNORE INTO credentials VALUES (?,?,?)", (user_id, salt, _hash(password, salt)))
                    return True
                _hash(password, b"\0" * 16)  # keep timing similar
                return False
            return hmac.compare_digest(_hash(password, row[0]), row[1])
        finally:
            c.close()


def login_available() -> bool:
    if os.environ.get("AUTH_DEMO_PASSWORD"):
        return True
    try:
        c = _store()
        try:
            return c.execute("SELECT 1 FROM credentials LIMIT 1").fetchone() is not None
        finally:
            c.close()
    except Exception:
        return False


# ---- rate limiting ---------------------------------------------------------------------------------------

def _recent(key: str, now: float) -> list[float]:
    lst = [t for t in _fails.get(key, []) if now - t < WINDOW_S]
    _fails[key] = lst
    return lst


def reset_limits() -> None:
    with _lock:
        _fails.clear()


def _limited(user_id: str, ip: str) -> bool:
    now = time.time()
    with _lock:
        return len(_recent("u:" + user_id, now)) >= MAX_FAIL_USER or len(_recent("i:" + ip, now)) >= MAX_FAIL_IP


def _record_fail(user_id: str, ip: str) -> None:
    now = time.time()
    with _lock:
        _recent("u:" + user_id, now).append(now)
        _recent("i:" + ip, now).append(now)


# ---- login / tokens --------------------------------------------------------------------------------------

def _token_hours() -> float:
    try:
        return float(os.environ.get("AUTH_TOKEN_HOURS", "8"))
    except ValueError:
        return 8.0


def issue_token(user: dict, ttl_s: float | None = None) -> str:
    now = int(time.time())
    ttl = ttl_s if ttl_s is not None else _token_hours() * 3600
    payload = {"sub": user["id"], "role": user["role"], "iat": now, "exp": now + int(ttl), "jti": uuid.uuid4().hex}
    return jwt.encode(payload, _get_secret(), algorithm="HS256")


def login(user_id: str, password: str, ip: str = "?") -> dict:
    uid = (user_id or "").strip()
    if not login_available():
        raise AuthError("Sign-in is disabled in this deployment (no credentials configured).", 503)
    if _limited(uid, ip):
        raise AuthError("Too many failed attempts. Try again later.", 429)
    user = lookup_user(uid)
    ok = bool(user) and can_sign_in(user) and _check_password(uid, password or "")
    if not ok:
        _record_fail(uid, ip)
        raise AuthError(GENERIC_FAIL, 401)
    return {"access_token": issue_token(user), "token_type": "bearer", "user": user}


def verify_token(token: str) -> dict:
    """Return the current database identity for a valid token, else raise AuthError(401)."""
    try:
        p = jwt.decode(token, _get_secret(), algorithms=["HS256"], options={"require": ["exp", "sub", "iat"]})
    except jwt.PyJWTError:
        raise AuthError("Invalid or expired token.")
    now = time.time()
    with _lock:
        for k in [k for k, e in _denied.items() if e < now]:
            _denied.pop(k, None)
        if p.get("jti") in _denied:
            raise AuthError("Token has been signed out.")
    user = lookup_user(p["sub"])
    if not can_sign_in(user) or user["role"] != p.get("role"):
        raise AuthError("Invalid or expired token.")
    user["jti"], user["exp"] = p.get("jti"), p["exp"]
    return user


def revoke(token: str) -> None:
    try:
        p = jwt.decode(token, _get_secret(), algorithms=["HS256"], options={"verify_exp": False})
    except jwt.PyJWTError:
        return
    with _lock:
        _denied[p.get("jti", "")] = p.get("exp", time.time() + 3600)


def bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def resolve_user(authorization: str | None, body_user: dict | None) -> dict:
    """The identity a request acts as.
    - Valid bearer token: the token's identity (body ignored).
    - Bad/expired token: 401 in both modes (never fall back to the body silently).
    - No token: enforced -> 401; contract -> body user, with the role corrected to the database role.
    A body role that disagrees with the database is CORRECTED, not refused (an unknown id gets the
    least-privilege role 'customer')."""
    tok = bearer(authorization)
    if tok:
        u = verify_token(tok)
        return {"id": u["id"], "role": u["role"]}
    if mode() == "enforced":
        raise AuthError("Authentication required.")
    body_user = body_user or {}
    uid = str(body_user.get("id", "")).strip()
    u = lookup_user(uid)
    if u:
        return {"id": uid, "role": u["role"]}
    if uid.startswith("ST-"):
        s = db.staff(uid)
        if s:
            return {"id": uid, "role": s["role"]}
    return {"id": uid, "role": "customer"}


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "set-password":
        import getpass
        pw = os.environ.get("AUTH_NEW_PASSWORD") or getpass.getpass("New password: ")
        set_password(sys.argv[2], pw)
        print("Password set for", sys.argv[2])
    else:
        print("usage: python app/auth.py set-password ST-003")
