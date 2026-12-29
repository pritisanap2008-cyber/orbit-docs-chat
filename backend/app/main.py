import os
import re
import time
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app import ratelimit
from app.auth import get_current_user
from app.conversations import get_history, new_conversation_id, save_exchange
from app.ingestion import ingest_bytes
from app.llm import generate_answer, rewrite_question
from app.retrieval import retrieve
from app.routes_auth import router as auth_router
from app.vectorstore import add_chunks, delete_document, list_documents, search

app = FastAPI(title="Orbit")
app.include_router(auth_router)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

ALLOWED_TYPES = {".pdf", ".docx", ".txt"}
MAX_BYTES = 10 * 1024 * 1024
MAX_CHUNKS = 1500
NOT_FOUND = "I could not find this in the uploaded documents."

CHAT_LIMIT = int(os.environ.get("CHAT_LIMIT_PER_MIN", "20"))
UPLOAD_LIMIT = int(os.environ.get("UPLOAD_LIMIT_PER_MIN", "10"))
GLOBAL_CHAT_LIMIT = int(os.environ.get("GLOBAL_CHAT_LIMIT_PER_MIN", "12"))
GLOBAL_UPLOAD_LIMIT = int(os.environ.get("GLOBAL_UPLOAD_LIMIT_PER_MIN", "10"))

SMALL_TALK = {
    "hi", "hello", "hey", "thanks", "thank you", "thank you so much", "thanks a lot",
    "ok", "okay", "ok thanks", "okay thanks", "great", "cool", "nice", "awesome",
    "got it", "bye", "goodbye", "good morning", "good evening", "good night",
}


@app.exception_handler(RuntimeError)
async def service_error(request, exc):
    print(f"[error] {request.method} {request.url.path}: {exc}", flush=True)
    if "429" in str(exc):
        detail = "The free AI service is at its limit right now. Please try again in a few minutes."
    else:
        detail = "A service Orbit depends on is not responding. Please try again in a moment."
    return JSONResponse(status_code=503, content={"detail": detail})


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def is_small_talk(text):
    cleaned = re.sub(r"[^a-z ]", "", text.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned in SMALL_TALK


def small_talk_reply(text):
    lowered = text.lower()
    if "bye" in lowered or "good night" in lowered:
        return "Goodbye! Come back any time."
    if "thank" in lowered or re.sub(r"[^a-z ]", "", lowered).strip() in {"ok", "okay", "great", "cool", "nice", "awesome", "got it"}:
        return "You're welcome! Ask me anything else about your documents."
    return "Hello! Ask me anything about your documents."


def normalize_citations(text):
    def fix(m):
        return "".join("[" + n + "]" for n in re.findall(r"\d+", m.group(1)))

    return re.sub(r"[\[【]\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*[\]】]", fix, text)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}


@app.post("/upload")
def upload(file: UploadFile = File(...), user_id: int = Depends(get_current_user)):
    ratelimit.check(user_id, "upload", UPLOAD_LIMIT, 60)
    ratelimit.check("all", "upload", GLOBAL_UPLOAD_LIMIT, 60, "Orbit is very busy right now.")

    safe_name = Path(file.filename or "").name
    safe_name = re.sub(r'["\\\x00-\x1f]', "_", safe_name)
    if Path(safe_name).suffix.lower() not in ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="Only PDF, DOCX and TXT files are allowed")

    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="File is too large (limit 10 MB)")

    try:
        chunks = ingest_bytes(data, safe_name)
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read this file")

    if len(chunks) > MAX_CHUNKS:
        raise HTTPException(
            status_code=400,
            detail=f"This document is too long (limit about {MAX_CHUNKS} passages). Split it into parts.",
        )

    delete_document(user_id, safe_name)
    stored = add_chunks(user_id, chunks)
    return {"filename": safe_name, "chunks_stored": stored}


@app.get("/search")
def search_docs(q: str, top_k: int = 4, user_id: int = Depends(get_current_user)):
    return search(user_id, q, max(1, min(top_k, 20)))


@app.get("/documents")
def documents(user_id: int = Depends(get_current_user)):
    return list_documents(user_id)


@app.delete("/documents/{filename}")
def remove_document(filename: str, user_id: int = Depends(get_current_user)):
    safe_name = Path(filename).name
    delete_document(user_id, safe_name)
    return {"deleted": safe_name}


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None


@app.post("/chat")
def chat(req: ChatRequest, background: BackgroundTasks, user_id: int = Depends(get_current_user)):
    if req.conversation_id and not re.fullmatch(r"[0-9a-f]{32}", req.conversation_id):
        raise HTTPException(status_code=400, detail="Invalid conversation id")
    conversation_id = req.conversation_id or new_conversation_id()

    if is_small_talk(req.question):
        return {
            "conversation_id": conversation_id,
            "searched_for": req.question,
            "answer": small_talk_reply(req.question),
            "sources": [],
        }

    ratelimit.check(user_id, "chat", CHAT_LIMIT, 60)
    ratelimit.check("all", "chat", GLOBAL_CHAT_LIMIT, 60, "Orbit is very busy right now.")

    started = time.perf_counter()
    history = get_history(user_id, conversation_id) if req.conversation_id else []

    standalone = rewrite_question(req.question, history)
    after_rewrite = time.perf_counter()

    hits = retrieve(user_id, standalone)
    after_retrieve = time.perf_counter()

    if not hits:
        answer = "No documents have been uploaded yet."
        sources = []
    else:
        answer = normalize_citations(generate_answer(standalone, hits, history))

        if NOT_FOUND in answer:
            cited = set()
        else:
            cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}

        sources = [
            {"number": i, "source": h["source"], "page": h["page"], "preview": h["text"][:300]}
            for i, h in enumerate(hits, start=1)
            if i in cited
        ]
    finished = time.perf_counter()

    background.add_task(save_exchange, user_id, conversation_id, req.question, answer)

    timings = {
        "rewrite_ms": int((after_rewrite - started) * 1000),
        "retrieve_ms": int((after_retrieve - after_rewrite) * 1000),
        "answer_ms": int((finished - after_retrieve) * 1000),
        "total_ms": int((finished - started) * 1000),
    }
    print(
        f"[chat] rewrite {timings['rewrite_ms']} ms | retrieve {timings['retrieve_ms']} ms | "
        f"answer {timings['answer_ms']} ms | total {timings['total_ms']} ms",
        flush=True,
    )

    return {
        "conversation_id": conversation_id,
        "searched_for": standalone,
        "answer": answer,
        "sources": sources,
        "timings": timings,
    }
