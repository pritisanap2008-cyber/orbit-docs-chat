import pytest

from app import main, ratelimit, routes_auth
from tests.helpers import signup_and_login


class FakeRequest:
    def __init__(self, forwarded=None, host="10.0.0.1"):
        self.headers = {"x-forwarded-for": forwarded} if forwarded is not None else {}
        self.client = type("Client", (), {"host": host})()


def test_client_ip_uses_the_first_forwarded_address():
    assert ratelimit.client_ip(FakeRequest("203.0.113.7, 198.51.100.1")) == "203.0.113.7"
    assert ratelimit.client_ip(FakeRequest("2001:db8::1")) == "2001:db8::1"


def test_client_ip_ignores_junk_and_falls_back():
    assert ratelimit.client_ip(FakeRequest(None, host="10.9.9.9")) == "10.9.9.9"
    assert ratelimit.client_ip(FakeRequest("not-an-ip", host="10.9.9.9")) == "10.9.9.9"
    assert ratelimit.client_ip(FakeRequest("x" * 5000, host="10.9.9.9")) == "10.9.9.9"
    assert ratelimit.client_ip(FakeRequest("", host="10.9.9.9")) == "10.9.9.9"


def test_wait_text_is_readable():
    assert ratelimit.wait_text(30) == "30 seconds"
    assert ratelimit.wait_text(3540) == "about 59 minutes"
    assert ratelimit.wait_text(100) == "about 2 minutes"


def test_memory_is_bounded_when_many_addresses_appear(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_KEYS", 50)
    monkeypatch.setattr(ratelimit, "KEEP_SECONDS", -1)
    for i in range(500):
        ratelimit.check(f"10.0.{i // 250}.{i % 250}", "signup", 5, 3600)
    assert len(ratelimit._hits) <= 60


def signup(client, name, ip=None):
    headers = {"x-forwarded-for": ip} if ip else {}
    return client.post("/signup", json={"username": name, "password": "longpassword"}, headers=headers)


def login(client, name, password="longpassword", ip=None):
    headers = {"x-forwarded-for": ip} if ip else {}
    return client.post("/login", data={"username": name, "password": password}, headers=headers)


def test_signups_are_limited_per_connection(client, monkeypatch):
    monkeypatch.setattr(routes_auth, "SIGNUP_PER_IP", 2)
    assert signup(client, "first1", "203.0.113.1").status_code == 200
    assert signup(client, "second", "203.0.113.1").status_code == 200
    blocked = signup(client, "third1", "203.0.113.1")
    assert blocked.status_code == 429
    assert "from this connection" in blocked.json()["detail"] and "minutes" in blocked.json()["detail"]
    assert signup(client, "fourth", "203.0.113.2").status_code == 200


def test_signups_have_an_overall_cap_even_with_changing_addresses(client, monkeypatch):
    monkeypatch.setattr(routes_auth, "SIGNUP_GLOBAL", 3)
    for i in range(3):
        assert signup(client, f"user{i}x", f"203.0.113.{10 + i}").status_code == 200
    blocked = signup(client, "user9x", "203.0.113.99")
    assert blocked.status_code == 429 and "very busy" in blocked.json()["detail"]


def test_invalid_signups_do_not_use_up_the_limit(client, monkeypatch):
    monkeypatch.setattr(routes_auth, "SIGNUP_PER_IP", 1)
    for _ in range(5):
        assert client.post("/signup", json={"username": "ab", "password": "longpassword"}).status_code == 400
    assert signup(client, "realuser").status_code == 200


def test_closed_signups_are_checked_before_limits(client, monkeypatch):
    monkeypatch.setenv("ALLOW_SIGNUP", "false")
    assert signup(client, "someone").status_code == 403


def test_logins_are_limited_per_connection(client, monkeypatch):
    signup(client, "maya")
    monkeypatch.setattr(routes_auth, "LOGIN_PER_IP", 3)
    codes = [login(client, "maya", "wrongpass1", "203.0.113.5").status_code for _ in range(3)]
    assert codes == [401, 401, 401]
    blocked = login(client, "maya", "longpassword", "203.0.113.5")
    assert blocked.status_code == 429 and "sign-in attempts" in blocked.json()["detail"]
    assert login(client, "maya", "longpassword", "203.0.113.6").status_code == 200


def test_logins_have_an_overall_cap(client, monkeypatch):
    signup(client, "maya")
    monkeypatch.setattr(routes_auth, "LOGIN_GLOBAL", 2)
    assert login(client, "maya", ip="203.0.113.21").status_code == 200
    assert login(client, "maya", ip="203.0.113.22").status_code == 200
    blocked = login(client, "maya", ip="203.0.113.23")
    assert blocked.status_code == 429 and "very busy" in blocked.json()["detail"]


def ask(client, headers, question):
    return client.post("/chat", headers=headers, json={"question": question})


def test_overall_chat_cap_protects_the_free_quota(client, monkeypatch):
    monkeypatch.setattr(main, "GLOBAL_CHAT_LIMIT", 2)
    first = signup_and_login(client, "maya")
    second = signup_and_login(client, "friend")
    assert ask(client, first, "What is this about?").status_code == 200
    assert ask(client, second, "What is this about?").status_code == 200
    blocked = ask(client, first, "What is this about?")
    assert blocked.status_code == 429 and "very busy" in blocked.json()["detail"]
    assert ask(client, first, "Thanks").status_code == 200


def test_overall_upload_cap(client, monkeypatch):
    monkeypatch.setattr(main, "GLOBAL_UPLOAD_LIMIT", 2)
    first = signup_and_login(client, "maya")
    second = signup_and_login(client, "friend")
    send = lambda h: client.post("/upload", headers=h, files={"file": ("a.txt", b"Some text about giraffes.")})
    assert send(first).status_code == 200 and send(second).status_code == 200
    assert send(first).status_code == 429


def test_quota_errors_become_a_friendly_message(client, monkeypatch):
    headers = signup_and_login(client, "maya")

    def boom(*args, **kwargs):
        raise RuntimeError("Groq error 429: rate limit with secret details")

    monkeypatch.setattr(main, "retrieve", boom)
    reply = ask(client, headers, "What is this about?")
    assert reply.status_code == 503
    detail = reply.json()["detail"]
    assert "limit" in detail and "Groq" not in detail and "secret" not in detail


def test_other_service_errors_hide_the_technical_message(client, monkeypatch):
    headers = signup_and_login(client, "maya")

    def boom(*args, **kwargs):
        raise RuntimeError("Zilliz error 500: internal host name leaked")

    monkeypatch.setattr(main, "retrieve", boom)
    reply = ask(client, headers, "What is this about?")
    assert reply.status_code == 503
    assert "not responding" in reply.json()["detail"] and "Zilliz" not in reply.json()["detail"]


def test_errors_are_logged_for_the_owner(client, monkeypatch, capsys):
    headers = signup_and_login(client, "maya")
    monkeypatch.setattr(main, "retrieve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Zilliz error 500: x")))
    ask(client, headers, "What is this about?")
    assert "[error] POST /chat: Zilliz error 500" in capsys.readouterr().out
