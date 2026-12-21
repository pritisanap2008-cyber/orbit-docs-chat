import json
import urllib.error

import pytest

from app import llm


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


@pytest.fixture
def sent(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=0):
        captured["body"] = json.loads(request.data)
        captured["headers"] = {k.lower(): v for k, v in request.header_items()}
        captured["url"] = request.full_url
        return FakeResponse({"choices": [{"message": {"content": "hi"}}]})

    monkeypatch.setenv("GROQ_API_KEY", "key")
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    return captured


def test_request_shape(sent):
    assert llm.call_groq([{"role": "user", "content": "x"}]) == "hi"
    assert sent["url"] == llm.GROQ_URL
    assert sent["headers"]["authorization"] == "Bearer key"
    assert sent["body"]["model"] == llm.MODEL


def test_reasoning_effort_only_for_gpt_oss(sent, monkeypatch):
    monkeypatch.setattr(llm, "REASONING_EFFORT", "low")
    llm.call_groq([{"role": "user", "content": "x"}])
    assert sent["body"]["reasoning_effort"] == "low"

    monkeypatch.setattr(llm, "MODEL", "qwen/other-model")
    llm.call_groq([{"role": "user", "content": "x"}])
    assert "reasoning_effort" not in sent["body"]


def test_invalid_effort_is_ignored(sent, monkeypatch):
    monkeypatch.setattr(llm, "REASONING_EFFORT", "banana")
    llm.call_groq([{"role": "user", "content": "x"}])
    assert "reasoning_effort" not in sent["body"]


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        llm.call_groq([{"role": "user", "content": "x"}])


def test_http_errors_carry_the_providers_message(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "key")

    def failing(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 404, "x", {}, __import__("io").BytesIO(b'{"error":"model_not_found"}'))

    monkeypatch.setattr(llm.urllib.request, "urlopen", failing)
    with pytest.raises(RuntimeError, match="Groq error 404.*model_not_found"):
        llm.call_groq([{"role": "user", "content": "x"}])


def test_empty_reply_becomes_an_empty_string(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "key")
    monkeypatch.setattr(llm.urllib.request, "urlopen", lambda r, timeout=0: FakeResponse({"choices": [{"message": {"content": None}}]}))
    assert llm.call_groq([{"role": "user", "content": "x"}]) == ""


def test_strip_citations_removes_both_bracket_styles():
    assert llm.strip_citations("growth [3]. calm\u30104\u3011.") == "growth. calm."


def test_context_numbers_passages_with_file_and_page():
    text = llm.build_context([{"source": "a.pdf", "page": 3, "text": "alpha"}, {"source": "b.txt", "page": 1, "text": "beta"}])
    assert text.startswith("[1] (file: a.pdf, page 3)\nalpha") and "[2] (file: b.txt, page 1)\nbeta" in text


def test_first_question_does_not_call_the_rewriter(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "call_groq", lambda messages, temperature=0.1: calls.append(1) or "rewritten")
    assert llm.rewrite_question("What is X?", []) == "What is X?"
    assert calls == []
    assert llm.rewrite_question("And Y?", [{"role": "user", "content": "What is X?"}]) == "rewritten"
    assert calls == [1]


def test_history_is_sent_without_old_citations(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm, "call_groq", lambda messages, temperature=0.1: captured.setdefault("m", messages) and "ok")
    llm.generate_answer("Q?", [{"source": "a.pdf", "page": 1, "text": "t"}], [{"role": "assistant", "content": "Old answer [1]."}])
    assert captured["m"][1]["content"] == "Old answer."
    assert captured["m"][0]["role"] == "system" and captured["m"][-1]["role"] == "user"
