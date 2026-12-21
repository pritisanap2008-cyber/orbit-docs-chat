# API reference

The server also publishes an interactive version of this list at `/docs` (Swagger). It lets you try every endpoint in the browser.

## Basics

- Errors are returned as JSON: `{"detail": "message"}`.
- Endpoints marked **login** need the header `Authorization: Bearer <token>`. You get the token from `/login`. Tokens last 24 hours.
- The user is always taken from the token. No endpoint accepts a user number from the request.

## Accounts

### `POST /signup`

Creates an account. JSON body:

```json
{"username": "maya", "password": "at-least-8-characters"}
```

| Result | Meaning |
|---|---|
| `200` `{"message": "Account created"}` | Done |
| `400` | Username not 3 to 64 characters, password not 8 to 200 characters, or username already taken |
| `403` | Sign-ups are closed (`ALLOW_SIGNUP=false`) |

Usernames are not case sensitive. They are stored in lowercase.

### `POST /login`

Form body (`application/x-www-form-urlencoded`) with fields `username` and `password`.

| Result | Meaning |
|---|---|
| `200` `{"access_token": "...", "token_type": "bearer"}` | Logged in |
| `401` | Wrong username or password |
| `429` | The account is locked for 5 minutes after 5 wrong passwords |

### `GET /me` (login)

Returns `{"user_id": 1000}`. Useful to check that a token works.

## Documents

### `POST /upload` (login)

Multipart form with one field named `file`. Allowed types are `.pdf`, `.docx` and `.txt`, up to 10 MB. Uploading a file with the same name replaces the old one.

Success:

```json
{"filename": "report.pdf", "chunks_stored": 42}
```

`chunks_stored` of `0` means no readable text was found, for example in a scanned PDF.

| Result | Meaning |
|---|---|
| `400` | Wrong file type, over 10 MB, unreadable file, or more than 1,500 passages |
| `429` | More than 10 uploads in a minute |

### `GET /documents` (login)

Returns the names of your documents: `["notes.txt", "report.pdf"]`.

### `DELETE /documents/{filename}` (login)

Deletes one of your documents and all its passages. Returns `{"deleted": "report.pdf"}`. Deleting a name you do not have does nothing.

## Chat

### `POST /chat` (login)

JSON body:

```json
{"question": "What is an IPO?", "conversation_id": "optional, from an earlier reply"}
```

- `question` is 1 to 2,000 characters.
- Leave out `conversation_id` to start a new chat. Send the id from the previous reply to ask a follow-up.

Success:

```json
{
  "conversation_id": "9f2c0e7a4b1d4c3e8a6f5d2b1c0a9e87",
  "searched_for": "What is an initial public offering?",
  "answer": "An IPO is the first sale of a company's shares to the public [1].",
  "sources": [
    {"number": 1, "source": "notes.txt", "page": 1, "preview": "The IPO process explained..."}
  ],
  "timings": {"rewrite_ms": 0, "retrieve_ms": 1200, "answer_ms": 1400, "total_ms": 2600}
}
```

- `searched_for` is the question after follow-up rewriting. It is what was searched.
- `sources` lists only the passages that the answer cites. The numbers match the `[1]`, `[2]` in the answer. It is empty when the answer is "I could not find this in the uploaded documents."
- Greetings and thanks get a short reply with no sources and no AI call.

| Result | Meaning |
|---|---|
| `400` | `conversation_id` is not in the right format |
| `422` | Question empty or over 2,000 characters |
| `429` | More than 20 questions in a minute |

### `GET /search?q=...&top_k=4` (login)

Returns the closest passages to `q` by meaning alone, without the AI step or the keyword boost. `top_k` is limited to 1 to 20. It is meant for debugging retrieval.

```json
[{"text": "...", "source": "report.pdf", "page": 3, "score": 0.71}]
```

## Other

| Endpoint | Meaning |
|---|---|
| `GET /` | The web page |
| `GET /health` | Returns `{"status": "ok"}`. No login. Used by hosts to check the app is alive. |
| `GET /docs` | Interactive API page |
