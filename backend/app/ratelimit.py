import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

_lock = threading.Lock()
_hits = defaultdict(deque)


def check(user_id, action, limit, seconds):
    now = time.monotonic()
    with _lock:
        recent = _hits[(user_id, action)]
        while recent and now - recent[0] > seconds:
            recent.popleft()
        if len(recent) >= limit:
            wait = int(seconds - (now - recent[0])) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Please try again in {wait} seconds.",
            )
        recent.append(now)


def reset():
    with _lock:
        _hits.clear()
