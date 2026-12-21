import json, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

KEY = "sb_secret_testkey"
STATE = {"users": [], "messages": [], "next_user": 1000, "next_msg": 1, "log": [], "connections": 0, "bad_headers": []}

def matches(row, filters):
    return all(str(row.get(col)) == val for col, val in filters.items())

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def setup(self):
        super().setup(); STATE["connections"] += 1
    def _send(self, status, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        if raw: self.send_header("Content-Type", "application/json")
        self.end_headers(); self.wfile.write(raw)
    def handle_any(self, method):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        parsed = urlparse(self.path); qs = parse_qs(parsed.query, keep_blank_values=True)
        if self.headers.get("apikey") != KEY:
            return self._send(401, {"message": "Invalid API key"})
        if "Authorization" in self.headers:
            STATE["bad_headers"].append("Authorization header was sent with a secret key")
        m = re.fullmatch(r"/rest/v1/(users|messages)", parsed.path)
        if not m: return self._send(404, {"message": "not found"})
        table = m.group(1); rows = STATE[table]
        STATE["log"].append((method, table, parsed.query))
        filters = {k: v[0][3:] for k, v in qs.items() if v[0].startswith("eq.")}
        if method == "GET":
            sel = qs.get("select", ["*"])[0].split(",")
            found = [r for r in rows if matches(r, filters)]
            if qs.get("order", [""])[0] == "id.desc": found.sort(key=lambda r: -r["id"])
            if "limit" in qs: found = found[: int(qs["limit"][0])]
            return self._send(200, [{k: r[k] for k in (r if sel == ["*"] else sel)} for r in found])
        if method == "POST":
            items = body if isinstance(body, list) else [body]
            for it in items:
                if table == "users":
                    if any(u["username"] == it["username"] for u in rows):
                        return self._send(409, {"code": "23505", "message": "duplicate key value violates unique constraint"})
                    rows.append({"id": STATE["next_user"], "failed_attempts": 0, "locked_until": None, **it}); STATE["next_user"] += 1
                else:
                    if not any(u["id"] == it["user_id"] for u in STATE["users"]):
                        return self._send(409, {"code": "23503", "message": "foreign key violation"})
                    if it["role"] not in ("user", "assistant"):
                        return self._send(400, {"code": "23514", "message": "check violation"})
                    rows.append({"id": STATE["next_msg"], **it}); STATE["next_msg"] += 1
            return self._send(201)
        if method == "PATCH":
            for r in rows:
                if matches(r, filters): r.update(body)
            return self._send(204)
        return self._send(405, {})
    def do_GET(self): self.handle_any("GET")
    def do_POST(self): self.handle_any("POST")
    def do_PATCH(self): self.handle_any("PATCH")

def start():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv


def reset():
    STATE.clear()
    STATE.update({"users": [], "messages": [], "next_user": 1000, "next_msg": 1, "log": [],
                  "connections": 0, "bad_headers": []})
