import json, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as HTTPServer

TOKEN = "good-token"
STATE = {"cols": {}, "calls": [], "load_polls": 0, "bad_requests": [], "connections": 0, "drop_after": 0, "served_on_conn": {}}

REQUIRED = {
    "collections/has": {"collectionName"},
    "collections/create": {"collectionName", "schema", "indexParams"},
    "collections/get_load_state": {"collectionName"},
    "entities/upsert": {"collectionName", "data"},
    "entities/search": {"collectionName", "data", "limit"},
    "entities/query": {"collectionName", "limit"},
    "entities/delete": {"collectionName", "filter"},
}

def parse_filter(expr):
    m = re.fullmatch(r'user_id == (\d+)(?: and source == "([^"\\]*)")?', expr or "")
    if not m:
        raise ValueError("unsupported filter: " + str(expr))
    return int(m.group(1)), m.group(2)

def keep(row, flt):
    uid, src = flt
    return row["user_id"] == uid and (src is None or row["source"] == src)

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def _send(self, code, obj, http=200):
        raw = json.dumps({"code": code, **obj}).encode()
        self.send_response(http); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def setup(self):
        super().setup()
        STATE["connections"] += 1
        self._served = 0
    def finish(self):
        try: super().finish()
        except Exception: pass
    def do_POST(self):
        self._served += 1
        if STATE["drop_after"] and self._served > STATE["drop_after"]:
            self.close_connection = True
            self.connection.close()
            return
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else {}
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(80001, {"message": "invalid token"}, http=401)
        if self.headers.get("Content-Type") != "application/json":
            return self._send(1, {"message": "bad content type"})
        m = re.fullmatch(r"/v2/vectordb/(\w+/\w+)", self.path)
        if not m:
            return self._send(404, {"message": "no such endpoint"}, http=404)
        ep = m.group(1)
        STATE["calls"].append(ep)
        missing = REQUIRED.get(ep, set()) - set(body)
        if missing:
            STATE["bad_requests"].append((ep, sorted(missing)))
            return self._send(1802, {"message": "missing parameter " + ",".join(sorted(missing))})
        name = body.get("collectionName")
        col = STATE["cols"].get(name)
        if ep == "collections/has":
            return self._send(0, {"data": {"has": col is not None}})
        if ep == "collections/create":
            fields = {f["fieldName"]: f for f in body["schema"]["fields"]}
            assert fields["vector"]["dataType"] == "FloatVector" and fields["vector"]["elementTypeParams"]["dim"] == 768
            assert fields["id"]["dataType"] == "VarChar" and fields["id"]["isPrimary"] is True
            assert body["indexParams"][0]["metricType"] == "COSINE"
            STATE["cols"][name] = {"rows": {}}
            return self._send(0, {"data": {}})
        if col is None:
            return self._send(100, {"message": "collection not found"})
        if ep == "collections/get_load_state":
            STATE["load_polls"] += 1
            state = "LoadStateLoading" if STATE["load_polls"] < 3 else "LoadStateLoaded"
            return self._send(0, {"data": {"loadState": state}})
        if ep == "entities/upsert":
            for r in body["data"]:
                assert isinstance(r["user_id"], int) and isinstance(r["page"], int) and len(r["vector"]) == 768
                col["rows"][r["id"]] = r
            return self._send(0, {"data": {"upsertCount": len(body["data"])}})
        try:
            flt = parse_filter(body.get("filter") or body.get("filter"))
        except ValueError as e:
            return self._send(1100, {"message": str(e)})
        if ep == "entities/search":
            q = body["data"][0]
            hits = [{"id": r["id"], "distance": sum(a*b for a, b in zip(q, r["vector"])),
                     **{k: r[k] for k in body["outputFields"]}}
                    for r in col["rows"].values() if keep(r, flt)]
            hits.sort(key=lambda h: -h["distance"])
            return self._send(0, {"data": hits[:body["limit"]]})
        if ep == "entities/query":
            assert body["offset"] + body["limit"] <= 16384
            rows = sorted((r for r in col["rows"].values() if keep(r, flt)), key=lambda r: r["id"])
            page = rows[body["offset"]: body["offset"] + body["limit"]]
            return self._send(0, {"data": [{k: r[k] for k in body["outputFields"]} for r in page]})
        if ep == "entities/delete":
            for rid in [i for i, r in col["rows"].items() if keep(r, flt)]:
                del col["rows"][rid]
            return self._send(0, {"data": {}})
        return self._send(404, {"message": "unknown"}, http=404)

def start():
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv


def reset():
    STATE.clear()
    STATE.update({"cols": {}, "calls": [], "load_polls": 0, "bad_requests": [], "connections": 0,
                  "drop_after": 0, "served_on_conn": {}})
