import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from app import storage

TOKEN_LIFETIME = 60 * 60 * 24
ITERATIONS = 600_000
MAX_FAILURES = 5
LOCK_SECONDS = 300

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/login")


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS
    ).hex()


def parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def create_user(username, password):
    salt = secrets.token_hex(16)
    return storage.create_user(username, salt, hash_password(password, salt))


def check_login(username, password):
    user = storage.get_user(username)
    if user is None:
        hash_password(password, "00" * 16)
        return None

    now = datetime.now(timezone.utc)
    locked_until = parse_time(user["locked_until"])
    if locked_until and locked_until > now:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Try again in a few minutes.",
        )

    if hmac.compare_digest(hash_password(password, user["salt"]), user["password_hash"]):
        if user["failed_attempts"] or user["locked_until"]:
            storage.set_login_state(user["id"], 0, None)
        return user["id"]

    failures = (user["failed_attempts"] or 0) + 1
    if failures >= MAX_FAILURES:
        until = (now + timedelta(seconds=LOCK_SECONDS)).isoformat()
        storage.set_login_state(user["id"], 0, until)
    else:
        storage.set_login_state(user["id"], failures, None)
    return None


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def get_secret():
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET is not set")
    return secret.encode("utf-8")


def sign(message):
    return b64(hmac.new(get_secret(), message.encode("utf-8"), hashlib.sha256).digest())


def create_token(user_id):
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = b64(
        json.dumps({"sub": str(user_id), "exp": int(time.time()) + TOKEN_LIFETIME}).encode("utf-8")
    )
    return f"{header}.{payload}.{sign(header + '.' + payload)}"


def read_token(token):
    get_secret()
    try:
        header, payload, signature = token.split(".")
        if not hmac.compare_digest(signature, sign(header + "." + payload)):
            return None
        data = json.loads(unb64(payload))
        if data["exp"] < time.time():
            return None
        return int(data["sub"])
    except Exception:
        return None


def get_current_user(token: str = Depends(oauth2_scheme)):
    user_id = read_token(token)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id
