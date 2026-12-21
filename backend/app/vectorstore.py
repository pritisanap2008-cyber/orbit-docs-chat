import json
import math
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid

from app import http_pool

DB_PATH = "vectors.db"
MODEL = "gemini-embedding-001"
DIMS = 768
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:batchEmbedContents"
COLLECTION = "documents"

_setup_lock = threading.Lock()
_collection_ready = False


# ---------- embeddings (Gemini) ----------

def normalize(vec):
    length = math.sqrt(sum(x * x for x in vec))
    return [x / length for x in vec]


def call_gemini(texts):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    body = {
        "requests": [
            {
                "model": f"models/{MODEL}",
                "content": {"parts": [{"text": t}]},
                "outputDimensionality": DIMS,
            }
            for t in texts
        ]
    }
    req = urllib.request.Request(
        GEMINI_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )

    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            return [normalize(e["values"]) for e in data["embeddings"]]
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"Gemini error {e.code}: {e.read().decode()}")


def embed_texts(texts):
    vectors = []
    for i in range(0, len(texts), 50):
        vectors.extend(call_gemini(texts[i:i + 50]))
    return vectors


# ---------- Zilliz Cloud / Milvus (used when ZILLIZ_URI and ZILLIZ_TOKEN are set) ----------

def zilliz_enabled():
    return bool(os.environ.get("ZILLIZ_URI") and os.environ.get("ZILLIZ_TOKEN"))


def zilliz_call(path, body):
    base = os.environ["ZILLIZ_URI"].rstrip("/")
    headers = {
        "Authorization": "Bearer " + os.environ["ZILLIZ_TOKEN"],
        "Content-Type": "application/json",
        "Accept-Type-Allow-Int64": "true",
        "User-Agent": "rag-app/1.0",
    }
    try:
        status, raw = http_pool.request(
            base, "POST", f"/v2/vectordb/{path}", headers, json.dumps(body).encode("utf-8"), timeout=60
        )
    except ConnectionError:
        raise RuntimeError("Cannot reach Zilliz. Check ZILLIZ_URI and that the cluster is running.")

    if status >= 400:
        raise RuntimeError(f"Zilliz error {status}: {raw.decode('utf-8', 'replace')[:300]}")
    try:
        result = json.loads(raw)
    except ValueError:
        raise RuntimeError("Zilliz sent a reply that could not be read.")
    if result.get("code") != 0:
        raise RuntimeError(f"Zilliz error {result.get('code')}: {result.get('message')}")
    return result


def zilliz_setup():
    global _collection_ready
    if _collection_ready:
        return
    with _setup_lock:
        if _collection_ready:
            return
        has = zilliz_call("collections/has", {"collectionName": COLLECTION})["data"]["has"]
        if not has:
            zilliz_call(
                "collections/create",
                {
                    "collectionName": COLLECTION,
                    "schema": {
                        "autoID": False,
                        "fields": [
                            {"fieldName": "id", "dataType": "VarChar", "isPrimary": True,
                             "elementTypeParams": {"max_length": 100}},
                            {"fieldName": "vector", "dataType": "FloatVector",
                             "elementTypeParams": {"dim": DIMS}},
                            {"fieldName": "user_id", "dataType": "Int64"},
                            {"fieldName": "source", "dataType": "VarChar",
                             "elementTypeParams": {"max_length": 512}},
                            {"fieldName": "page", "dataType": "Int64"},
                            {"fieldName": "text", "dataType": "VarChar",
                             "elementTypeParams": {"max_length": 8192}},
                        ],
                    },
                    "indexParams": [
                        {"fieldName": "vector", "indexName": "vector_index",
                         "metricType": "COSINE", "indexType": "AUTOINDEX"}
                    ],
                },
            )
        for _ in range(60):
            state = zilliz_call("collections/get_load_state", {"collectionName": COLLECTION})["data"]["loadState"]
            if state == "LoadStateLoaded":
                break
            time.sleep(1)
        else:
            raise RuntimeError("The Zilliz collection is not ready yet. Try again in a minute.")
        _collection_ready = True


def string_literal(text):
    if any(ch in text for ch in '"\\') or any(ord(ch) < 32 for ch in text):
        raise ValueError("unsafe characters in text")
    return '"' + text + '"'


# ---------- SQLite (used when Zilliz is not configured) ----------

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS chunks (
            user_id INTEGER,
            chunk_id TEXT,
            source TEXT,
            page INTEGER,
            text TEXT,
            embedding TEXT,
            PRIMARY KEY (user_id, chunk_id)
        )"""
    )
    return conn


# ---------- public functions used by the app ----------

def add_chunks(user_id, chunks):
    chunks = [c for c in chunks if c["text"].strip()]
    if not chunks:
        return 0
    vectors = embed_texts([c["text"] for c in chunks])

    if zilliz_enabled():
        zilliz_setup()
        for i in range(0, len(chunks), 50):
            rows = []
            for c, vec in zip(chunks[i:i + 50], vectors[i:i + 50]):
                rows.append(
                    {
                        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{user_id}:{c['chunk_id']}")),
                        "vector": vec,
                        "user_id": int(user_id),
                        "source": c["source"],
                        "page": int(c["page"]),
                        "text": c["text"],
                    }
                )
            zilliz_call("entities/upsert", {"collectionName": COLLECTION, "data": rows})
        return len(chunks)

    conn = get_conn()
    for c, vec in zip(chunks, vectors):
        conn.execute(
            "INSERT OR REPLACE INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, c["chunk_id"], c["source"], c["page"], c["text"], json.dumps(vec)),
        )
    conn.commit()
    conn.close()
    return len(chunks)


def search(user_id, query, top_k=4):
    started = time.perf_counter()
    query_vec = embed_texts([query])[0]
    embedded = time.perf_counter()

    if zilliz_enabled():
        zilliz_setup()
        result = zilliz_call(
            "entities/search",
            {
                "collectionName": COLLECTION,
                "data": [query_vec],
                "annsField": "vector",
                "filter": f"user_id == {int(user_id)}",
                "limit": top_k,
                "outputFields": ["source", "page", "text"],
                "consistencyLevel": "Strong",
            },
        )
        print(
            f"[search] embed {int((embedded - started) * 1000)} ms | "
            f"zilliz {int((time.perf_counter() - embedded) * 1000)} ms",
            flush=True,
        )
        return [
            {"text": h["text"], "source": h["source"], "page": h["page"], "score": h["distance"]}
            for h in result["data"]
        ]

    conn = get_conn()
    rows = conn.execute(
        "SELECT source, page, text, embedding FROM chunks WHERE user_id = ?", (user_id,)
    ).fetchall()
    conn.close()

    scored = []
    for source, page, text, emb in rows:
        vec = json.loads(emb)
        score = sum(a * b for a, b in zip(query_vec, vec))
        scored.append({"text": text, "source": source, "page": page, "score": score})

    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:top_k]


def delete_document(user_id, filename):
    if zilliz_enabled():
        zilliz_setup()
        try:
            expression = f"user_id == {int(user_id)} and source == {string_literal(filename)}"
        except ValueError:
            return
        zilliz_call("entities/delete", {"collectionName": COLLECTION, "filter": expression})
        return

    conn = get_conn()
    conn.execute("DELETE FROM chunks WHERE user_id = ? AND source = ?", (user_id, filename))
    conn.commit()
    conn.close()


def list_documents(user_id):
    if zilliz_enabled():
        zilliz_setup()
        names = set()
        offset = 0
        while offset < 16000:
            result = zilliz_call(
                "entities/query",
                {
                    "collectionName": COLLECTION,
                    "filter": f"user_id == {int(user_id)}",
                    "outputFields": ["source"],
                    "limit": 1000,
                    "offset": offset,
                    "consistencyLevel": "Strong",
                },
            )
            rows = result["data"]
            names.update(r["source"] for r in rows)
            if len(rows) < 1000:
                break
            offset += 1000
        return sorted(names)

    conn = get_conn()
    rows = conn.execute(
        "SELECT DISTINCT source FROM chunks WHERE user_id = ? ORDER BY source", (user_id,)
    ).fetchall()
    conn.close()
    return [r[0] for r in rows]
