import base64
import json
import time

import pytest

from app import auth, storage
from tests.helpers import signup_and_login


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "unit-test-secret")


def test_password_hash_depends_on_salt_and_password(secret):
    first = auth.hash_password("longpassword", "aa" * 16)
    assert first == auth.hash_password("longpassword", "aa" * 16)
    assert first != auth.hash_password("longpassword", "bb" * 16)
    assert first != auth.hash_password("otherpassword", "aa" * 16)
    assert "longpassword" not in first


def test_token_roundtrip(secret):
    assert auth.read_token(auth.create_token(1234)) == 1234


def test_tampered_token_is_rejected(secret):
    header, payload, signature = auth.create_token(1234).split(".")
    forged = base64.urlsafe_b64encode(json.dumps({"sub": "1", "exp": int(time.time()) + 999}).encode()).rstrip(b"=").decode()
    assert auth.read_token(f"{header}.{forged}.{signature}") is None
    assert auth.read_token(f"{header}.{payload}.{signature}x") is None
    assert auth.read_token("garbage") is None
    assert auth.read_token("a.b.c") is None


def test_token_signed_with_another_secret_is_rejected(secret, monkeypatch):
    token = auth.create_token(7)
    monkeypatch.setenv("JWT_SECRET", "different-secret")
    assert auth.read_token(token) is None


def test_expired_token_is_rejected(secret, monkeypatch):
    token = auth.create_token(7)
    real = time.time
    monkeypatch.setattr(auth.time, "time", lambda: real() + auth.TOKEN_LIFETIME + 5)
    assert auth.read_token(token) is None


def test_missing_secret_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        auth.create_token(1)


def test_parse_time_handles_plain_and_zoned_values():
    assert auth.parse_time(None) is None
    assert auth.parse_time("not a date") is None
    assert auth.parse_time("2030-01-01T00:00:00").tzinfo is not None
    assert auth.parse_time("2030-01-01T00:00:00+00:00").year == 2030


def test_lockout_after_five_wrong_passwords(client):
    client.post("/signup", json={"username": "lockme", "password": "rightpassword"})
    codes = [client.post("/login", data={"username": "lockme", "password": f"wrongpass{i}"}).status_code for i in range(5)]
    assert codes == [401] * 5
    locked = client.post("/login", data={"username": "lockme", "password": "rightpassword"})
    assert locked.status_code == 429 and "Too many" in locked.json()["detail"]


def test_lock_expires_and_counter_resets(client):
    client.post("/signup", json={"username": "lockme", "password": "rightpassword"})
    for i in range(5):
        client.post("/login", data={"username": "lockme", "password": f"wrongpass{i}"})
    user = storage.get_user("lockme")
    from datetime import datetime, timedelta, timezone

    storage.set_login_state(user["id"], 0, (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    assert client.post("/login", data={"username": "lockme", "password": "rightpassword"}).status_code == 200

    client.post("/login", data={"username": "lockme", "password": "badbadbad"})
    client.post("/login", data={"username": "lockme", "password": "rightpassword"})
    assert storage.get_user("lockme")["failed_attempts"] == 0


def test_unknown_user_looks_the_same_as_a_wrong_password(client):
    client.post("/signup", json={"username": "maya", "password": "rightpassword"})
    unknown = client.post("/login", data={"username": "nobody", "password": "whatever123"})
    wrong = client.post("/login", data={"username": "maya", "password": "whatever123"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


def test_signup_rules(client):
    assert client.post("/signup", json={"username": "ab", "password": "longpassword"}).status_code == 400
    assert client.post("/signup", json={"username": "x" * 65, "password": "longpassword"}).status_code == 400
    assert client.post("/signup", json={"username": "okname", "password": "short"}).status_code == 400
    assert client.post("/signup", json={"username": "okname", "password": "p" * 201}).status_code == 400
    assert client.post("/signup", json={"username": "okname", "password": "longpassword"}).status_code == 200
    duplicate = client.post("/signup", json={"username": "OKNAME", "password": "longpassword"})
    assert duplicate.status_code == 400 and "taken" in duplicate.json()["detail"]


def test_signup_can_be_closed(client, monkeypatch):
    monkeypatch.setenv("ALLOW_SIGNUP", "false")
    response = client.post("/signup", json={"username": "newuser", "password": "longpassword"})
    assert response.status_code == 403
    monkeypatch.setenv("ALLOW_SIGNUP", "true")
    assert client.post("/signup", json={"username": "newuser", "password": "longpassword"}).status_code == 200


def test_special_characters_in_usernames_work_end_to_end(client):
    headers = signup_and_login(client, "O'Brien &x=1+2/3?")
    assert client.get("/me", headers=headers).json()["user_id"] >= 1000


def test_endpoints_require_a_valid_token(client):
    assert client.get("/documents").status_code == 401
    assert client.post("/chat", json={"question": "hello there?"}).status_code == 401
    assert client.get("/documents", headers={"Authorization": "Bearer nonsense"}).status_code == 401
