import http.client
import threading
import time
from urllib.parse import urlparse

MAX_IDLE = 8
IDLE_SECONDS = 55
REUSED_TIMEOUT = 10

_lock = threading.Lock()
_idle = {}


def _close(conn):
    try:
        conn.close()
    except Exception:
        pass


def _take(key):
    now = time.monotonic()
    with _lock:
        pool = _idle.get(key, [])
        while pool:
            conn, last_used = pool.pop()
            if now - last_used <= IDLE_SECONDS:
                return conn
            _close(conn)
    return None


def _give_back(key, conn):
    with _lock:
        pool = _idle.setdefault(key, [])
        if len(pool) < MAX_IDLE:
            pool.append((conn, time.monotonic()))
            return
    _close(conn)


def reset():
    with _lock:
        for pool in _idle.values():
            for conn, _ in pool:
                _close(conn)
        _idle.clear()


def request(base, method, path, headers, body=None, timeout=30):
    parts = urlparse(base)
    key = parts.scheme + "://" + parts.netloc
    prefix = parts.path.rstrip("/")

    for attempt in range(2):
        conn = _take(key) if attempt == 0 else None
        reused = conn is not None
        if conn is None:
            kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
            conn = kind(parts.netloc, timeout=timeout)
        try:
            if reused and conn.sock is not None:
                conn.sock.settimeout(min(timeout, REUSED_TIMEOUT))
            conn.request(method, prefix + path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except (http.client.HTTPException, OSError):
            _close(conn)
            if reused:
                continue
            raise ConnectionError("Cannot reach " + parts.netloc)

        if conn.sock is not None and not resp.will_close:
            conn.sock.settimeout(timeout)
            _give_back(key, conn)
        else:
            _close(conn)
        return resp.status, data
