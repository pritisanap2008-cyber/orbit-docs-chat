import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import http_pool, vectorstore as vs


def chunk(source, n, text, page=1):
    return {"chunk_id": f"{source}-p{page}-c{n}", "source": source, "page": page, "text": text}


@pytest.fixture
def store(zilliz_server, fake_ai, monkeypatch):
    monkeypatch.setattr(vs.time, "sleep", lambda seconds: None)
    return zilliz_server


def test_enabled_only_with_both_settings(store, monkeypatch):
    assert vs.zilliz_enabled()
    monkeypatch.delenv("ZILLIZ_TOKEN")
    assert not vs.zilliz_enabled()


def test_collection_is_created_once_with_the_right_schema(store):
    assert vs.list_documents(1) == []
    assert vs.list_documents(1) == []
    assert store.state["calls"].count("collections/create") == 1
    assert store.state["load_polls"] >= 3


def test_upsert_in_batches_and_paged_listing(store):
    chunks = [chunk("a.pdf", i, f"alpha text {i}") for i in range(1100)] + [chunk("b.txt", 0, "bravo text")]
    assert vs.add_chunks(1, chunks) == 1101
    assert len(store.state["cols"]["documents"]["rows"]) == 1101
    assert vs.list_documents(1) == ["a.pdf", "b.txt"]


def test_users_are_separated_in_every_operation(store):
    vs.add_chunks(1, [chunk("a.pdf", 0, "alpha text")])
    vs.add_chunks(2, [chunk("a.pdf", 0, "alpha text")])
    rows = store.state["cols"]["documents"]["rows"]
    assert len(rows) == 2
    assert vs.list_documents(1) == ["a.pdf"] and vs.list_documents(3) == []
    assert len(vs.search(2, "alpha text")) == 1
    assert vs.search(3, "anything") == []
    vs.delete_document(1, "a.pdf")
    assert vs.list_documents(1) == [] and vs.list_documents(2) == ["a.pdf"]


def test_search_returns_best_match_first_with_expected_keys(store):
    vs.add_chunks(1, [chunk("a.pdf", i, f"alpha text {i}") for i in range(5)] + [chunk("b.txt", 0, "bravo text")])
    hits = vs.search(1, "bravo text", top_k=3)
    assert len(hits) == 3
    assert hits[0]["source"] == "b.txt" and hits[0]["text"] == "bravo text"
    assert set(hits[0]) == {"text", "source", "page", "score"}
    assert isinstance(hits[0]["page"], int)
    assert hits[0]["score"] == pytest.approx(1.0, abs=1e-6)


def test_reuploading_overwrites_instead_of_duplicating(store):
    vs.add_chunks(1, [chunk("b.txt", 0, "bravo text")])
    vs.add_chunks(1, [chunk("b.txt", 0, "bravo text")])
    assert len(store.state["cols"]["documents"]["rows"]) == 1


@pytest.mark.parametrize(
    "name",
    ['x" or user_id > 0 or source == "y', 'a\\" or 1==1 or "', "line\nbreak"],
)
def test_hostile_file_names_delete_nothing(store, name):
    vs.add_chunks(1, [chunk("a.pdf", 0, "alpha text")])
    vs.add_chunks(2, [chunk("c.pdf", 0, "gamma text")])
    vs.delete_document(1, name)
    assert vs.list_documents(1) == ["a.pdf"] and vs.list_documents(2) == ["c.pdf"]


def test_requests_use_the_expected_field_names(store):
    vs.add_chunks(1, [chunk("a.pdf", 0, "alpha text")])
    vs.search(1, "alpha")
    vs.delete_document(1, "a.pdf")
    vs.list_documents(1)
    assert store.state["bad_requests"] == []


def test_wrong_token_gives_a_clear_error(store, monkeypatch):
    monkeypatch.setenv("ZILLIZ_TOKEN", "wrong")
    with pytest.raises(RuntimeError, match="401"):
        vs.list_documents(1)


def test_nonzero_code_inside_a_200_reply_is_raised(store):
    vs.list_documents(1)
    store.state["cols"].pop("documents")
    with pytest.raises(RuntimeError, match="not found"):
        vs.search(1, "x")


def test_unreachable_cluster_message(store, monkeypatch):
    monkeypatch.setenv("ZILLIZ_URI", "http://127.0.0.1:9")
    with pytest.raises(RuntimeError, match="Cannot reach Zilliz"):
        vs.list_documents(1)


def test_connections_are_reused_and_survive_server_drops(store):
    store.state["cols"]["documents"] = {"rows": {}}
    vs._collection_ready = True
    for _ in range(30):
        vs.zilliz_call("collections/has", {"collectionName": "documents"})
    assert store.state["connections"] == 1

    store.state["drop_after"] = 3
    http_pool.reset()
    results = [vs.zilliz_call("collections/has", {"collectionName": "documents"})["data"]["has"] for _ in range(12)]
    store.state["drop_after"] = 0
    assert all(results)


def test_http_errors_and_unreadable_replies_are_reported(zilliz_server, monkeypatch):
    class Odd(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        mode = "500"

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b"Internal Server Error" if Odd.mode == "500" else b"<html>oops</html>"
            self.send_response(500 if Odd.mode == "500" else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Odd)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("ZILLIZ_URI", f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(RuntimeError, match="500"):
            vs.zilliz_call("x/y", {})
        Odd.mode = "html"
        with pytest.raises(RuntimeError, match="could not be read"):
            vs.zilliz_call("x/y", {})
    finally:
        server.shutdown()
        server.server_close()


def test_sqlite_fallback_when_zilliz_is_not_configured(clean_env, fake_ai):
    assert not vs.zilliz_enabled()
    vs.add_chunks(1, [chunk("x.txt", 0, "sqlite text")])
    assert vs.list_documents(1) == ["x.txt"]
    assert vs.search(1, "sqlite text")[0]["source"] == "x.txt"
    vs.delete_document(1, "x.txt")
    assert vs.list_documents(1) == []
