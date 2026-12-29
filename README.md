# Orbit: ask your documents

Orbit is a web app that answers questions about documents you upload. You add PDF, DOCX or TXT files, then chat with them. Every answer shows the file and page it came from.

It is a RAG (retrieval-augmented generation) application. In short: it finds the passages of your documents that match your question, then asks an AI model to answer using only those passages.

The whole stack runs on free tiers. No paid service is needed.

## What it does

- Upload PDF, DOCX and TXT files (up to 10 MB each). Re-uploading a file replaces the old version. Files can be deleted.
- Splits documents into passages, turns them into embeddings, and stores them in a vector database.
- Finds the best passages for each question using meaning (embeddings) plus a keyword boost.
- Writes the answer with an AI model, using only the passages it was given, with numbered citations you can click.
- Says "I could not find this in the uploaded documents." when the documents do not contain the answer.
- Remembers the conversation, so you can ask follow-up questions.
- Has accounts. Each user sees only their own documents and chats.
- Has a 3D web interface (one HTML file, no build step).

## How it is built

| Part | Technology | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI | Simple, fast to build and test |
| Embeddings | Google Gemini (`gemini-embedding-001`, 768 numbers) | Free tier, no local model needed |
| Vector database | Zilliz Cloud (Milvus) | Free cluster, real vector search with filters |
| Answers | Groq, model `openai/gpt-oss-120b` | Free tier, fast |
| Accounts and chat history | Supabase (Postgres) | Free tier, data survives restarts |
| Frontend | One HTML file with three.js | No build tools needed |

Everything the server needs to call (Google, Groq, Zilliz, Supabase) is called with plain web requests. There are no compiled libraries to install.

For the full design, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start (on your own computer)

You need Python 3.12 and free accounts for Google AI Studio, Groq, Zilliz Cloud and Supabase. The step-by-step guide is in [docs/SETUP_AND_HANDOVER.md](docs/SETUP_AND_HANDOVER.md).

```
cd backend
python -m venv venv
venv\Scripts\activate            (on Mac or Linux: source venv/bin/activate)
python -m pip install -r requirements.txt
copy .env.example .env           (on Mac or Linux: cp .env.example .env)
```

Open `.env` and fill in your keys. Run the SQL in `docs/supabase_schema.sql` once in Supabase. Then start the app:

```
python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/ and create an account.

If you leave the Zilliz or Supabase settings empty, the app still runs. It then keeps vectors, accounts and chats in local files. That is useful for trying it out, but those files are not suitable for a public site.

## Run the tests

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests use small fake versions of Google, Groq, Zilliz and Supabase, so they run in about 30 seconds, need no internet and use no quota.

## Settings

All settings are environment variables. For local use they go in `backend/.env`.

| Name | Needed | What it does |
|---|---|---|
| `JWT_SECRET` | Yes | Signs login tokens. Use a long random string. |
| `GEMINI_API_KEY` | Yes | Creates embeddings. |
| `GROQ_API_KEY` | Yes | Writes answers. |
| `ZILLIZ_URI`, `ZILLIZ_TOKEN` | For a real deployment | Vector database. Empty means a local file is used. |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | For a real deployment | Accounts and chats. Empty means a local file is used. |
| `REASONING_EFFORT` | No (`low`) | `low`, `medium` or `high`. Lower is faster. |
| `ALLOW_SIGNUP` | No (`true`) | Set to `false` to close sign-ups. |
| `CHAT_LIMIT_PER_MIN` | No (`20`) | Questions per user per minute. |
| `UPLOAD_LIMIT_PER_MIN` | No (`10`) | Uploads per user per minute. |
| `GLOBAL_CHAT_LIMIT_PER_MIN` | No (`12`) | Questions per minute for the whole site. Protects the free AI limits. |
| `GLOBAL_UPLOAD_LIMIT_PER_MIN` | No (`10`) | Uploads per minute for the whole site. |

## Project layout

```
backend/
  app/
    main.py            the web endpoints
    ingestion.py       reads files and cuts them into passages
    vectorstore.py     embeddings and the vector database
    retrieval.py       picks the best passages for a question
    llm.py             asks the AI model, rewrites follow-up questions
    auth.py            passwords, login tokens, lockout
    routes_auth.py     signup and login endpoints
    storage.py         accounts and chat messages (Supabase or local file)
    conversations.py   chat history helpers
    http_pool.py       reuses web connections to make calls faster
    ratelimit.py       per-user request limits
    config.py          reads the .env file
  static/index.html    the whole interface
  tests/               automated tests
  Dockerfile
docs/
  ARCHITECTURE.md      how it works
  API.md               every endpoint
  SETUP_AND_HANDOVER.md  setup, accounts, troubleshooting, handover checklist
  supabase_schema.sql  the database tables
```

## Known limits

- Scanned PDFs (pictures of pages) are not read. There is no OCR.
- DOCX files have no real pages, so every DOCX passage is reported as page 1.
- Free services have limits and can pause when unused. See the handover guide.
- Answers appear all at once, not word by word.
- Old chats are saved but the interface cannot reopen them yet.

More detail is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
