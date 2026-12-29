import ipaddress
import math
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

_lock = threading.Lock()
_hits = defaultdict(deque)
MAX_KEYS = 5000
KEEP_SECONDS = 3700


def wait_text(seconds):
    if seconds < 90:
        return f"{int(seconds)} seconds"
    return f"about {math.ceil(seconds / 60)} minutes"


def _prune(now):
    stale = [key for key, recent in _hits.items() if not recent or now - recent[-1] > KEEP_SECONDS]
    for key in stale:
        del _hits[key]


def check(user_id, action, limit, seconds, message=None):
    now = time.monotonic()
    with _lock:
        if len(_hits) > MAX_KEYS:
            _prune(now)
        recent = _hits[(user_id, action)]
        while recent and now - recent[0] > seconds:
            recent.popleft()
        if len(recent) >= limit:
            wait = seconds - (now - recent[0]) + 1
            start = message or "Too many requests."
            raise HTTPException(
                status_code=429,
                detail=f"{start} Please try again in {wait_text(wait)}.",
            )
        recent.append(now)


def client_ip(request):
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip() if forwarded else ""
    try:
        return str(ipaddress.ip_address(first))
    except ValueError:
        return request.client.host if request.client else "unknown"


def reset():
    with _lock:
        _hits.clear()
