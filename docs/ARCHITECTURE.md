# How Orbit works

This document explains the design, the data it stores, and why it was built this way.

## The pieces

1. **The browser page** (`static/index.html`). It shows the login screen, the document library and the chat. It talks to the server with ordinary web requests. It keeps the login token in the browser's local storage.
2. **The server** (FastAPI, `backend/app`). It checks logins, reads uploaded files, searches, and builds answers.
3. **Google Gemini embeddings.** Turns text into a list of 768 numbers that describe its meaning.
4. **Zilliz Cloud.** A vector database. It stores one row per passage and finds the passages closest in meaning to a question.
5. **Groq.** Runs the AI model that writes the answer and rewrites follow-up questions.
6. **Supabase.** A Postgres database that stores accounts and chat messages.

## What happens when you upload a file

1. The browser sends the file to `POST /upload`.
2. The server checks the login token, the per-user upload limit, the file type (PDF, DOCX or TXT) and the size (10 MB).
3. The file is read in memory. It is never saved to disk.
4. The text is extracted. PDFs are read page by page, so each passage keeps its page number. DOCX paragraphs and table rows are read. TXT files are decoded as text.
5. The text is cleaned and cut into passages of about 1,000 characters. Cuts fall at sentence ends, and each passage repeats the last one or two sentences of the previous one so that nothing is lost at a boundary.
6. If the file would produce more than 1,500 passages, it is refused.
7. Old passages of a file with the same name are deleted first, so re-uploading replaces the file.
8. Gemini creates one embedding per passage, in groups of 50.
9. The passages and embeddings are stored in Zilliz, each row tagged with the user's number, file name and page.

## What happens when you ask a question

1. The browser sends the question to `POST /chat`, with the chat's id if this is a follow-up.
2. Greetings and thanks ("Thanks", "Hello") get a fixed friendly reply. No AI service is called.
3. For a follow-up, the last 6 messages of the chat are loaded from Supabase. Groq rewrites the question so it makes sense alone ("And in Pakistan?" becomes "Which currency is used in Pakistan?").
4. Gemini creates an embedding of the question.
5. Zilliz returns the 20 closest passages, but only from the asking user's rows.
6. The server re-scores those 20. A passage gets a small bonus that grows with the share of the question's important words that it contains. This helps exact terms such as acronyms ("IPO") that meaning-based search can miss. The best 6 are kept.
7. Groq receives the numbered passages, the recent chat and the question, plus strict rules: use only these passages, cite them as [1], [2], and say "I could not find this in the uploaded documents." if the answer is not there.
8. The server tidies the citations (some models write 【3】 or [1, 2]; these become [3] or [1][2]) and keeps only the sources that the answer really cites.
9. The reply goes to the browser first. Saving the question and answer to Supabase happens afterwards, so the user does not wait for it.

## Data stored

**Zilliz collection `documents`**, one row per passage:

| Field | Type | Meaning |
|---|---|---|
| `id` | text (primary key) | Made from the user number and passage id, so re-uploads overwrite |
| `vector` | 768 numbers | The embedding. Compared by cosine similarity. |
| `user_id` | number | Owner. Every search, list and delete filters on it. |
| `source` | text | File name |
| `page` | number | Page in the file |
| `text` | text | The passage |

**Supabase tables** (see `supabase_schema.sql`):

- `users`: permanent number (starts at 1000), username, salt, password hash, failed login count, lock time.
- `messages`: owner, chat id, role (`user` or `assistant`), text.

Passwords are never stored. Each password is combined with a random salt and scrambled with PBKDF2-SHA256 (600,000 rounds). The server stores only the result.

The uploaded files themselves are not stored anywhere. Only the extracted passages are.

## Security

- **Privacy between users.** The user number comes from the signed login token, never from the request. Every database call that touches documents or chats includes it.
- **Login tokens** are signed with `JWT_SECRET` (HMAC-SHA256) and expire after 24 hours.
- **Lockout.** Five wrong passwords lock that account for 5 minutes. The side effect is that someone could lock another person out on purpose.
- **Limits per user.** 20 questions and 10 uploads per minute. Questions are capped at 2,000 characters, usernames at 64, passwords at 200. Uploads are capped at 10 MB and 1,500 passages.
- **Limits per visitor.** At most 5 new accounts per hour and 30 sign-in attempts per 10 minutes from one address. The visitor's address is read from the `x-forwarded-for` header that Render adds.
- **Overall caps.** Because a visitor can fake that header, there are also caps for the whole site: 40 sign-ups per hour, 300 sign-ins per 10 minutes, 12 questions per minute and 10 uploads per minute. These protect the free Google and Groq limits even when one person uses many accounts. The side effect is that a heavy user can make the site say it is busy for everyone for a short time.
- **Friendly errors.** If Google, Groq, Zilliz or Supabase fails, the user sees a plain message and the real error is printed only in the server log. A free-limit error (429) gets its own message.
- **Privacy notice.** The sign-in page says what is stored, who can read it, and that private files should not be uploaded.
- **Safe queries.** File names are cleaned of quotes and backslashes, and names containing them are never put into a Zilliz filter. Usernames and chat ids are encoded in every Supabase request.
- **Secrets.** All keys come from environment variables. The Supabase secret key is sent only in the `apikey` header, and is used only on the server.
- **Page safety.** All text from the server is placed in the page as plain text, so a document containing HTML or script cannot run in a user's browser. The server also sends `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy` headers.
- **Sign-ups** can be closed with `ALLOW_SIGNUP=false`, which protects free quotas on a public site.

## Speed

Measured on a free-tier setup from India, with the Zilliz cluster in Frankfurt:

| Step | Typical time |
|---|---|
| Embedding the question (Google) | 0.4 to 0.6 s |
| Searching Zilliz | 0.15 s with a warm connection, about 1 s with a new one |
| Rewriting a follow-up (Groq) | 0.8 to 0.9 s |
| Writing the answer (Groq, `low` reasoning) | 0.8 to 1.9 s |
| Total per question | about 2.6 to 4.2 s |

What was done to keep it fast: the AI model runs with low reasoning effort, web connections are shared and reused (`http_pool.py`), the first question of a chat skips the history lookup, saving happens after the reply, and small talk skips the AI entirely. The server prints a timing line for every question, so slow steps are easy to find.

## Why it is built this way

- **Gemini embeddings instead of a local model.** The first plan was a local embedding model. It needs large compiled libraries, which some computers block, and it needs far more memory than free hosts give. A web call avoids both.
- **Zilliz instead of a local vector file.** Free hosts erase their disk on restart. A cloud vector database keeps the data.
- **Supabase for accounts.** For the same reason, and so that user numbers can never restart and cause one user to see another's documents.
- **Plain web requests instead of vendor libraries.** Fewer things to install, nothing compiled, and the code is easy to read and test.
- **Keyword boost on top of meaning search.** Meaning search can miss exact terms. A small bonus for matching words fixed real misses during testing.
- **Files are not stored.** Less data to protect, nothing to clean up, and no disk use on the host.

## Known limits and ideas for later

- No OCR for scanned PDFs.
- The keyword boost only reorders the 20 closest passages. A passage that is not among them by meaning is still missed. Full-text search in Zilliz would remove this limit.
- The document list reads at most about 16,000 passages per user.
- Rate limits are kept in memory, so they work for one server process. A multi-process deployment needs a shared store.
- The per-visitor limit trusts a header that can be faked. The overall caps are the real protection.
- There is no way for a user to delete their own account. The owner does it on request.
- Answers are not streamed.
- The interface cannot yet reopen old chats, although they are saved.
- Login tokens are kept in the browser's local storage. That is simple, but any script injected into the page could read it, which is why the page never inserts server text as HTML.
- The page loads three.js and fonts from public CDNs. Without internet it still works, but without the 3D scene and custom fonts.
