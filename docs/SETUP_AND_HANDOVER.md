# Setup and handover guide

This guide has two parts. Part 1 shows how to get Orbit running on a computer. Part 2 is for the person who takes over the project.

## Part 1: Set it up

### 1. Accounts you need

All four have free plans. Check each provider's current terms, because free plans change.

| Service | Used for | Where to get the key | Notes |
|---|---|---|---|
| Google AI Studio | Embeddings | https://aistudio.google.com/apikey | Free tier has per-minute limits. The app retries when it hits them. On free tiers, text you send may be used by the provider, so do not upload private documents. |
| Groq | Writing answers | https://console.groq.com/keys | Model names change. A model used earlier (`llama-3.3-70b-versatile`) was shut down in August 2026. See "Changing the AI model" below. |
| Zilliz Cloud | Vector database | https://cloud.zilliz.com (create a free cluster) | You need the cluster's **Public Endpoint** and its **API key**. Check that the cluster says "Running" before using the app. |
| Supabase | Accounts and chats | https://supabase.com (create a project) | You need the project URL and a **secret key** (starts with `sb_secret_`). Free projects can pause after a period of inactivity. Open the project to wake it. |

### 2. Get the code and install

You need Python 3.12.

```
cd backend
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
```

On Mac or Linux, activate with `source venv/bin/activate`.

On some company or school Windows computers, `pip.exe` and some compiled files are blocked. Always run `python -m pip` instead of `pip`. This project needs no compiled libraries of its own.

### 3. Create the database tables

1. Open your Supabase project and go to the **SQL Editor**.
2. Paste the whole content of `docs/supabase_schema.sql` and run it.
3. In the **Table Editor**, check that `users` and `messages` exist and show row level security as enabled.

### 4. Fill in the settings

```
copy .env.example .env
```

Open `.env` and fill in every value. For `JWT_SECRET`, make a random string with:

```
python -c "import secrets; print(secrets.token_hex(32))"
```

Never commit `.env` to git, never share it and never paste it into screenshots. The `.gitignore` file already excludes it.

### 5. Run it

```
python -m uvicorn app.main:app --reload
```

Wait for `Application startup complete`, then open http://127.0.0.1:8000/ and create an account. Upload a document, wait for the "Added ... passages" message, and ask a question.

The server window prints a timing line for every question. If something fails, the real error message is in that window.

### 6. Run the tests

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

All tests should pass in under a minute. They use fake services, so they need no internet and no keys.

### Changing the AI model

The model name is the `MODEL` line at the top of `backend/app/llm.py`. If Groq answers with `model_not_found`, the model was renamed or retired. Look up a current name at https://console.groq.com/docs/models and put it there. The setting `REASONING_EFFORT` only applies to `openai/gpt-oss` models. It is ignored for others.

### Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| `Python was not found` | You are not in the project's environment | Run `venv\Scripts\activate` first. The line should start with `(venv)`. |
| `pip.exe was blocked` or a DLL "blocked by Application Control" | The computer blocks some programs | Use `python -m pip`. Avoid packages with compiled parts. |
| The page shows `{"detail":"Not Found"}` | The `static` folder or `index.html` is missing | Check that `backend/static/index.html` exists. |
| `JWT_SECRET is not set` | `.env` is missing or in the wrong folder | It must be in `backend`, next to `static`. |
| `Groq error 404 ... model_not_found` | The model name is old | Change `MODEL` in `llm.py`. |
| `Groq error 429` | Free limit reached | Wait a minute. |
| `Gemini error 400` or `403` | Wrong or missing Google key | Check `GEMINI_API_KEY`. |
| `Cannot reach Zilliz` | Wrong address, or the cluster is stopped | Check `ZILLIZ_URI` and that the cluster is Running. |
| `Zilliz error 401` | Wrong or expired API key | Create a new key in Zilliz. |
| `Cannot reach Supabase` | Wrong URL, or the project is paused | Check `SUPABASE_URL` and open the project in the dashboard. |
| `Supabase error 401` | Wrong key | Use the secret key (`sb_secret_...`), not the publishable key. |
| "Too many failed attempts" | 5 wrong passwords | Wait 5 minutes. |
| "Too many accounts were created from this connection" or "Too many sign-in attempts" | The per-visitor limit | Wait the time shown. |
| "Orbit is very busy right now" or "Sign-ups are very busy right now" | An overall cap was reached | Wait a minute. To allow more, raise `GLOBAL_CHAT_LIMIT_PER_MIN` or `GLOBAL_UPLOAD_LIMIT_PER_MIN`, but keep them below the free Groq and Google limits. |
| "The free AI service is at its limit right now" | A free Google or Groq limit was hit | Wait a few minutes. The real error is in the server log. |
| "A service Orbit depends on is not responding" | Zilliz, Supabase, Google or Groq failed | Check the server log for the real message, and check each dashboard. |
| "No documents have been uploaded yet." | This account has no documents | Upload one. Documents belong to the account that uploaded them. |
| "I could not find this in the uploaded documents." | The documents do not contain the answer, or the PDF is a scan | Check the source text. Scanned PDFs are not supported. |

## Part 2: Handover checklist

### Things to transfer

- [ ] The GitHub repository (owner or admin rights).
- [ ] The Google AI Studio, Groq, Zilliz Cloud and Supabase accounts, or new accounts created by the new owner.
- [ ] If the old owner keeps the accounts: new API keys created by the new owner, then the old keys deleted.
- [ ] The hosting account, if the app is deployed.
- [ ] The values for every setting in `.env.example`, stored in a password manager. They are not in the repository.

### Rotating secrets

| Secret | How to rotate | What happens |
|---|---|---|
| `JWT_SECRET` | Make a new random string and restart the app | Everyone is logged out once and must log in again. |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | Create a new key, update the setting, delete the old key | Nothing visible to users. |
| `ZILLIZ_TOKEN` | Create a new API key, update the setting, delete the old key | Nothing visible to users. |
| `SUPABASE_SECRET_KEY` | Create a new secret key, update the setting, delete the old key | Nothing visible to users. |

If a key was ever pasted into a chat, a screenshot or a public file, treat it as leaked and rotate it.

### Keeping it running on free plans

- Before any demo, open the Supabase and Zilliz dashboards and check that both are active.
- Watch the server log for `Groq error 429` or `Gemini error 429`. These mean the free limits were hit.
- If the app starts failing with `model_not_found`, the Groq model was retired. Change `MODEL`.
- API keys can have expiry dates. Check the dates in each dashboard and note them in a calendar.

### Common tasks

- **Close sign-ups:** set `ALLOW_SIGNUP=false` and restart.
- **Remove a user and their chats:** in Supabase, run `delete from public.users where username = 'name';`. Their chats are deleted with them. Their passages stay in Zilliz under their user number, so delete them in the Zilliz console with the filter `user_id == <their number>`.
- **Back up accounts and chats:** use Supabase's export for the `users` and `messages` tables. Documents are not backed up, because users can upload them again.
- **See who signed up:** read the `users` table in Supabase. Passwords are stored only as salted hashes.

### What the next developer should know

- The design and the reasons for it are in `docs/ARCHITECTURE.md`. Every endpoint is in `docs/API.md`.
- The tests cover the main behaviour with fake services. Run them after every change.
- The known limits are listed at the end of `docs/ARCHITECTURE.md`. The most useful next improvements are: streaming answers, reopening old chats in the interface, OCR for scanned PDFs, and a shared rate-limit store for multi-process hosting.
