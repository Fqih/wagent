"""Admin login: password (scrypt hash in settings, seeded from ADMIN_PASSWORD) and HMAC bearer tokens.

Bearer tokens, not cookies: the UI may run on another origin (Netlify), where browsers block
third-party cookies.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from fastapi import HTTPException, Request

from app import db

TOKEN_TTL = 12 * 3600
MAX_FAILURES, WINDOW = 5, 60
failures: dict[str, list[float]] = {}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign(payload: str) -> str:
    return _b64(hmac.new(os.environ["APP_SECRET"].encode(), payload.encode(), hashlib.sha256).digest())


def make_token(ttl: int = TOKEN_TTL) -> str:
    payload = _b64(json.dumps({"exp": int(time.time()) + ttl}).encode())
    return f"{payload}.{_sign(payload)}"


def token_expiry(token: str) -> int:
    payload = token.split(".")[0]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]


def verify_token(token: str) -> bool:
    payload, _, sig = token.partition(".")
    if not sig or not hmac.compare_digest(sig, _sign(payload)):
        return False
    try:
        return token_expiry(token) > time.time()
    except (ValueError, KeyError):
        return False


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(candidate.hex(), digest)


async def password_ok(password: str) -> bool:
    stored = await db.get_setting("admin_password_hash")
    if stored is None:  # first login: seed the hash from ADMIN_PASSWORD
        if not hmac.compare_digest(password.encode(), os.environ["ADMIN_PASSWORD"].encode()):
            return False
        await db.set_setting("admin_password_hash", hash_password(password))
        return True
    return check_password(password, stored)


async def login(password: str, client_ip: str) -> str:
    now = time.time()
    recent = [t for t in failures.get(client_ip, []) if now - t < WINDOW]
    if len(recent) >= MAX_FAILURES:
        raise HTTPException(429, "too many attempts, wait a minute")
    if not await password_ok(password):
        failures[client_ip] = [*recent, now]
        raise HTTPException(401, "wrong password")
    failures.pop(client_ip, None)
    return make_token()


def require_admin(request: Request) -> None:
    header = request.headers.get("authorization", "")
    if not (header.startswith("Bearer ") and verify_token(header[7:])):
        raise HTTPException(401, "login required")


def require_gateway(request: Request) -> None:
    if not hmac.compare_digest(request.headers.get("x-gateway-token", ""), os.environ["GATEWAY_TOKEN"]):
        raise HTTPException(401, "unauthorized")
