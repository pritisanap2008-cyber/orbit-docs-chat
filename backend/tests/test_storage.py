import pytest

from app import storage


@pytest.fixture(params=["local", "supabase"])
def backend(request, clean_env, monkeypatch):
    if request.param == "supabase":
        from tests.fakes import mock_supabase

        mock_supabase.reset()
        server = mock_supabase.start()
        monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("SUPABASE_SECRET_KEY", mock_supabase.KEY)
        yield request.param
        server.shutdown()
        server.server_close()
    else:
        yield request.param


def test_users_roundtrip_and_duplicates(backend):
    assert storage.create_user("maya", "aa" * 16, "hash1") is True
    assert storage.create_user("maya", "bb" * 16, "hash2") is False
    user = storage.get_user("maya")
    assert user["id"] >= 1000
    assert user["salt"] == "aa" * 16 and user["password_hash"] == "hash1"
    assert user["failed_attempts"] == 0 and not user["locked_until"]
    assert storage.get_user("nobody") is None


def test_ids_are_unique_and_increase(backend):
    storage.create_user("one", "aa", "h")
    storage.create_user("two", "bb", "h")
    assert storage.get_user("two")["id"] > storage.get_user("one")["id"] >= 1000


@pytest.mark.parametrize("name", ["o'brien &x=1+2/3?", "a b", "ünï", "x=y&z", "50%", "a;b,c(d)"])
def test_unusual_usernames_are_safe(backend, name):
    assert storage.create_user(name, "aa", "h")
    assert storage.get_user(name)["password_hash"] == "h"
    assert storage.get_user(name + "x") is None


def test_login_state_updates(backend):
    storage.create_user("maya", "aa", "h")
    user_id = storage.get_user("maya")["id"]
    storage.set_login_state(user_id, 3, "2030-01-01T00:00:00+00:00")
    after = storage.get_user("maya")
    assert after["failed_attempts"] == 3 and after["locked_until"].startswith("2030-01-01")
    storage.set_login_state(user_id, 0, None)
    assert storage.get_user("maya")["locked_until"] is None


def test_messages_keep_order_limit_and_owner(backend):
    storage.create_user("maya", "aa", "h")
    storage.create_user("friend", "bb", "h")
    maya = storage.get_user("maya")["id"]
    friend = storage.get_user("friend")["id"]
    conv = "a" * 32
    storage.add_messages(maya, conv, [("user", "q1"), ("assistant", "a1")])
    storage.add_messages(maya, conv, [("user", "q2"), ("assistant", "a2")])
    storage.add_messages(maya, "b" * 32, [("user", "other chat"), ("assistant", "x")])

    assert [m["content"] for m in storage.get_messages(maya, conv, 10)] == ["q1", "a1", "q2", "a2"]
    assert [m["content"] for m in storage.get_messages(maya, conv, 2)] == ["q2", "a2"]
    assert storage.get_messages(friend, conv) == []
    assert storage.get_messages(maya, "c" * 32) == []


def test_supabase_secret_key_goes_in_apikey_only(supabase_server):
    storage.create_user("maya", "aa", "h")
    storage.get_user("maya")
    assert supabase_server.state["bad_headers"] == []


def test_supabase_error_replies_are_reported(supabase_server, monkeypatch):
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "wrong")
    with pytest.raises(RuntimeError, match="401"):
        storage.get_user("maya")


def test_supabase_unreachable_message(clean_env, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_x")
    with pytest.raises(RuntimeError, match="Cannot reach Supabase"):
        storage.get_user("maya")


def test_requests_share_connections(supabase_server):
    for i in range(10):
        storage.create_user(f"user{i}", "aa", "h")
        storage.get_user(f"user{i}")
    assert supabase_server.state["connections"] <= 2
