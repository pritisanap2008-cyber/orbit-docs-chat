import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import http_pool

STATE = {"conns": 0, "mode": "normal", "hang": 3.0}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        STATE["conns"] += 1
        self.served = 0

    def do_GET(self):
        self.served += 1
        if STATE["mode"] == "blackhole" and self.served >= 2:
            time.sleep(STATE["hang"])
            self.close_connection = True
            return
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if STATE["mode"] == "close_each":
            self.close_connection = True


@pytest.fixture
def base():
    STATE.update(conns=0, mode="normal", hang=3.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    http_pool.reset()
    yield f"http://127.0.0.1:{server.server_port}"
    http_pool.reset()
    server.shutdown()
    server.server_close()


def get(base):
    return http_pool.request(base, "GET", "/x", {"Accept": "application/json"})


def test_sequential_requests_share_one_connection(base):
    for _ in range(10):
        assert get(base)[0] == 200
    assert STATE["conns"] == 1


def test_short_lived_threads_still_share_a_connection(base):
    for _ in range(6):
        t = threading.Thread(target=get, args=(base,))
        t.start()
        t.join()
    assert STATE["conns"] == 1


def test_simultaneous_requests_all_succeed_and_pool_is_capped(base):
    results = []
    threads = [threading.Thread(target=lambda: results.append(get(base)[0])) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [200] * 12
    assert sum(len(pool) for pool in http_pool._idle.values()) <= http_pool.MAX_IDLE


def test_connection_idle_too_long_is_not_reused(base, monkeypatch):
    monkeypatch.setattr(http_pool, "IDLE_SECONDS", 0.3)
    get(base)
    time.sleep(0.5)
    get(base)
    assert STATE["conns"] == 2


def test_server_that_closes_after_each_reply_is_handled(base):
    STATE["mode"] = "close_each"
    for _ in range(3):
        assert get(base)[0] == 200
    assert STATE["conns"] == 3


def test_silent_connection_is_replaced_quickly(base, monkeypatch):
    monkeypatch.setattr(http_pool, "REUSED_TIMEOUT", 0.5)
    STATE["mode"] = "blackhole"
    get(base)
    started = time.time()
    status, _ = get(base)
    assert status == 200
    assert time.time() - started < 2.0
    assert STATE["conns"] == 2


def test_unreachable_server_fails_fast_with_a_clear_error():
    started = time.time()
    with pytest.raises(ConnectionError, match="Cannot reach"):
        http_pool.request("http://127.0.0.1:9", "GET", "/x", {})
    assert time.time() - started < 3
