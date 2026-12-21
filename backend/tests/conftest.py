import hashlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.fakes import mock_supabase, mock_zilliz  # noqa: E402

ENV_KEYS = [
    "ZILLIZ_URI", "ZILLIZ_TOKEN", "SUPABASE_URL", "SUPABASE_SECRET_KEY",
    "ALLOW_SIGNUP", "GEMINI_API_KEY", "GROQ_API_KEY", "REASONING_EFFORT",
]
NOT_FOUND = "I could not find this in the uploaded documents."


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """Every test starts with no cloud settings and its own empty working folder."""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.chdir(tmp_path)

    from app import auth, http_pool, ratelimit, storage, vectorstore

    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    vectorstore._collection_ready = False
    monkeypatch.setattr(vectorstore, "DB_PATH", str(tmp_path / "vectors.db"))
    monkeypatch.setattr(storage, "LOCAL_DB", str(tmp_path / "local.db"))
    http_pool.reset()
    ratelimit.reset()
    yield
    http_pool.reset()


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


@pytest.fixture
def fake_ai(monkeypatch):
    """Replace Google embeddings and Groq answers with fast, predictable stand-ins."""
    from app import llm, vectorstore

    def embed(texts):
        vectors = []
        for text in texts:
            vec = [0.0] * vectorstore.DIMS
            for w in words(text):
                vec[int(hashlib.md5(w.encode()).hexdigest(), 16) % vectorstore.DIMS] += 1.0
            vectors.append(vectorstore.normalize(vec) if any(vec) else [1.0] + [0.0] * (vectorstore.DIMS - 1))
        return vectors

    calls = []

    def groq(messages, temperature=0.1):
        calls.append(messages[0]["content"][:7])
        if messages[0]["content"].startswith("Rewrite"):
            return messages[1]["content"].split("Latest question:")[-1].strip()
        user = messages[-1]["content"]
        question = user.split("Question:")[-1].strip().lower()
        skip = {"what", "about", "tell", "the", "are", "how", "many", "there", "and", "more", "for", "is", "an"}
        wanted = [w for w in words(question) if len(w) >= 3 and w not in skip]
        passages = re.findall(
            r"\[(\d+)\] \(file: (.*?), page (\d+)\)\n(.*?)(?=\n\n\[\d+\] \(file:|\Z)",
            user.split("Question:")[0],
            re.S,
        )
        for number, filename, page, text in passages:
            if any(w in words(text) for w in wanted):
                return f"Found it in {filename} on page {page}\u3010{number}\u3011."
        return NOT_FOUND

    monkeypatch.setattr(vectorstore, "embed_texts", embed)
    monkeypatch.setattr(llm, "call_groq", groq)
    return SimpleNamespace(groq_calls=calls)


@pytest.fixture
def zilliz_server(clean_env, monkeypatch):
    mock_zilliz.reset()
    server = mock_zilliz.start()
    monkeypatch.setenv("ZILLIZ_URI", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("ZILLIZ_TOKEN", mock_zilliz.TOKEN)
    yield SimpleNamespace(state=mock_zilliz.STATE, server=server)
    server.shutdown()
    server.server_close()


@pytest.fixture
def supabase_server(clean_env, monkeypatch):
    mock_supabase.reset()
    server = mock_supabase.start()
    monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", mock_supabase.KEY)
    yield SimpleNamespace(state=mock_supabase.STATE, server=server)
    server.shutdown()
    server.server_close()


@pytest.fixture(params=["local", "cloud"])
def stack(request, clean_env, fake_ai, monkeypatch):
    """Run the same test against the local stack and against fake Supabase + fake Zilliz."""
    from app import vectorstore

    extras = []
    if request.param == "cloud":
        monkeypatch.setattr(vectorstore.time, "sleep", lambda seconds: None)
        mock_supabase.reset()
        mock_zilliz.reset()
        sb = mock_supabase.start()
        zl = mock_zilliz.start()
        extras = [sb, zl]
        monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{sb.server_port}")
        monkeypatch.setenv("SUPABASE_SECRET_KEY", mock_supabase.KEY)
        monkeypatch.setenv("ZILLIZ_URI", f"http://127.0.0.1:{zl.server_port}")
        monkeypatch.setenv("ZILLIZ_TOKEN", mock_zilliz.TOKEN)
    yield SimpleNamespace(name=request.param, supabase=mock_supabase.STATE, zilliz=mock_zilliz.STATE, ai=fake_ai)
    for server in extras:
        server.shutdown()
        server.server_close()


@pytest.fixture
def client(stack):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)
