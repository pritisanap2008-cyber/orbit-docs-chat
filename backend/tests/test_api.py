import urllib.parse

import pytest

from app import main, storage
from tests.conftest import NOT_FOUND
from tests.helpers import make_docx, make_pdf, signup_and_login


@pytest.fixture
def users(client):
    return signup_and_login(client, "maya"), signup_and_login(client, "friend")


def upload(client, headers, name, data):
    return client.post("/upload", headers=headers, files={"file": (name, data)})


def ask(client, headers, question, conversation_id=None):
    body = {"question": question}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post("/chat", headers=headers, json=body)


@pytest.fixture
def library(client, users):
    maya, _ = users
    pdf = make_pdf(["Page one talks about apples and oranges.", "Page two explains the zebra migration pattern.", "Page three covers quarterly budgets."])
    docx = make_docx(["Introduction paragraph about the project."], [["Metric", "Value"], ["Quokka count", "42"]])
    assert upload(client, maya, "animals.pdf", pdf).json()["chunks_stored"] == 3
    assert upload(client, maya, "report.docx", docx).status_code == 200
    assert upload(client, maya, "notes.txt", b"The IPO process explained. An IPO means initial public offering.").status_code == 200
    return maya


def test_home_page_and_health(client):
    page = client.get("/")
    assert page.status_code == 200 and "Orbit" in page.text
    assert client.get("/health").json() == {"status": "ok"}


def test_security_headers_are_set(client):
    headers = client.get("/health").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"


def test_library_lists_uploaded_files_per_user(client, users, library):
    _, friend = users
    assert client.get("/documents", headers=library).json() == ["animals.pdf", "notes.txt", "report.docx"]
    assert client.get("/documents", headers=friend).json() == []


def test_pdf_answers_cite_the_right_page(client, library):
    reply = ask(client, library, "What about the zebra migration?").json()
    assert reply["sources"][0]["source"] == "animals.pdf"
    assert reply["sources"][0]["page"] == 2
    assert "[" in reply["answer"] and "\u3010" not in reply["answer"]


def test_docx_table_content_is_searchable(client, library):
    reply = ask(client, library, "How many quokka are there?").json()
    assert reply["sources"][0]["source"] == "report.docx"


def test_acronym_question_finds_its_passage(client, library, users):
    reply = ask(client, library, "What is an IPO?").json()
    assert reply["sources"][0]["source"] == "notes.txt"
    user_id = client.get("/me", headers=library).json()["user_id"]
    assert main.retrieve(user_id, "What is an IPO?")[0]["source"] == "notes.txt"


def test_unanswerable_question_is_refused_without_sources(client, library):
    reply = ask(client, library, "Tell me about volcanoes").json()
    assert reply["answer"] == NOT_FOUND and reply["sources"] == []


def test_small_talk_is_answered_without_any_ai_call(client, library, stack):
    before = len(stack.ai.groq_calls)
    reply = ask(client, library, "Okay Thanks").json()
    assert reply["answer"].startswith("You're welcome") and reply["sources"] == []
    assert len(stack.ai.groq_calls) == before


def test_follow_up_keeps_its_conversation_and_history(client, library):
    first = ask(client, library, "How many quokka are there?").json()
    second = ask(client, library, "And more on quokka?", first["conversation_id"]).json()
    assert second["conversation_id"] == first["conversation_id"]
    user_id = client.get("/me", headers=library).json()["user_id"]
    history = storage.get_messages(user_id, first["conversation_id"], 10)
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
    assert history[0]["content"] == "How many quokka are there?"


def test_conversations_are_private(client, library, users):
    _, friend = users
    first = ask(client, library, "How many quokka are there?").json()
    friend_id = client.get("/me", headers=friend).json()["user_id"]
    assert storage.get_messages(friend_id, first["conversation_id"]) == []
    reply = ask(client, friend, "zebra migration?", first["conversation_id"]).json()
    assert reply["answer"] == "No documents have been uploaded yet."


def test_chat_input_limits(client, library):
    assert ask(client, library, "hello there?", "../etc/passwd").status_code == 400
    assert client.post("/chat", headers=library, json={"question": "x" * 2001}).status_code == 422
    assert client.post("/chat", headers=library, json={"question": ""}).status_code == 422


def test_timings_are_reported(client, library):
    timings = ask(client, library, "How many quokka are there?").json()["timings"]
    assert set(timings) == {"rewrite_ms", "retrieve_ms", "answer_ms", "total_ms"}
    assert all(isinstance(v, int) and v >= 0 for v in timings.values())


def test_upload_rules(client, users):
    maya, _ = users
    assert upload(client, maya, "pic.png", b"x").status_code == 400
    assert upload(client, maya, "broken.pdf", b"not a pdf").status_code == 400
    assert upload(client, maya, "big.txt", b"a" * (10 * 1024 * 1024 + 1)).status_code == 400
    ok = upload(client, maya, 'my "quoted"\\name.txt', b"Quoted file about giraffes.")
    assert ok.status_code == 200 and '"' not in ok.json()["filename"] and "\\" not in ok.json()["filename"]


def test_empty_text_file_stores_nothing(client, users):
    maya, _ = users
    reply = upload(client, maya, "empty.txt", b"   \n  ")
    assert reply.status_code == 200 and reply.json()["chunks_stored"] == 0


def test_documents_with_too_many_passages_are_refused(client, users, monkeypatch):
    maya, _ = users
    monkeypatch.setattr(main, "MAX_CHUNKS", 5)
    big = " ".join(f"Sentence number {i} is here." for i in range(400)).encode()
    reply = upload(client, maya, "huge.txt", big)
    assert reply.status_code == 400 and "too long" in reply.json()["detail"]
    assert client.get("/documents", headers=maya).json() == []


def test_uploads_are_not_written_to_disk(client, users, tmp_path):
    maya, _ = users
    before = {p.name for p in tmp_path.rglob("*") if p.is_file()}
    upload(client, maya, "notes.txt", b"Some notes about giraffes and tall animals.")
    after = {p.name for p in tmp_path.rglob("*") if p.is_file()}
    assert "notes.txt" not in after and not (after - before - {"vectors.db", "local.db"})


def test_reuploading_replaces_the_old_passages(client, users):
    maya, _ = users
    upload(client, maya, "n.txt", b"Alpha topic only. " * 80)
    upload(client, maya, "n.txt", b"Totally different giraffe text.")
    assert client.get("/documents", headers=maya).json() == ["n.txt"]
    assert ask(client, maya, "alpha topic?").json()["sources"] == []


def test_delete_removes_the_document(client, library):
    client.delete("/documents/animals.pdf", headers=library)
    assert "animals.pdf" not in client.get("/documents", headers=library).json()
    assert ask(client, library, "What about the zebra migration?").json()["sources"] == []


def test_deleting_a_hostile_name_removes_nothing(client, library):
    name = urllib.parse.quote('x" or user_id > 0 or "')
    assert client.delete("/documents/" + name, headers=library).status_code == 200
    assert len(client.get("/documents", headers=library).json()) == 3


def test_deleting_does_not_touch_another_users_file_with_the_same_name(client, users):
    maya, friend = users
    upload(client, maya, "same.txt", b"Maya has text about giraffes.")
    upload(client, friend, "same.txt", b"Friend has text about zebras.")
    client.delete("/documents/same.txt", headers=maya)
    assert client.get("/documents", headers=maya).json() == []
    assert client.get("/documents", headers=friend).json() == ["same.txt"]


def test_chat_rate_limit(client, library, monkeypatch):
    monkeypatch.setattr(main, "CHAT_LIMIT", 3)
    codes = [ask(client, library, "How many quokka are there?").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert "Too many requests" in ask(client, library, "How many quokka are there?").json()["detail"]
    assert ask(client, library, "Thanks").status_code == 200


def test_upload_rate_limit(client, users, monkeypatch):
    maya, friend = users
    monkeypatch.setattr(main, "UPLOAD_LIMIT", 2)
    codes = [upload(client, maya, f"f{i}.txt", b"Some text about giraffes.").status_code for i in range(3)]
    assert codes == [200, 200, 429]
    assert upload(client, friend, "f.txt", b"Some text.").status_code == 200


def test_cloud_stack_uses_the_cloud_services(client, library, stack):
    if stack.name != "cloud":
        pytest.skip("only meaningful for the cloud stack")
    assert len(stack.zilliz["cols"]["documents"]["rows"]) >= 3
    assert stack.supabase["bad_headers"] == []
    assert not any("longpassword" in str(u) for u in stack.supabase["users"])
    assert all(u["id"] >= 1000 for u in stack.supabase["users"])


def test_new_conversation_makes_no_history_lookup(client, library, stack):
    if stack.name != "cloud":
        pytest.skip("only meaningful for the cloud stack")
    stack.supabase["log"].clear()
    first = ask(client, library, "How many quokka are there?").json()
    assert not any(m == "GET" and t == "messages" for m, t, _ in stack.supabase["log"])
    assert sum(1 for m, t, _ in stack.supabase["log"] if m == "POST" and t == "messages") == 1
    stack.supabase["log"].clear()
    ask(client, library, "And more on quokka?", first["conversation_id"])
    assert sum(1 for m, t, _ in stack.supabase["log"] if m == "GET" and t == "messages") == 1
