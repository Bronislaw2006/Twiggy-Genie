# Twiggy Genie

Twiggy Genie is a conversational food-ordering application backed by FastAPI,
PostgreSQL, and a Next.js website. Gemini can discover restaurants, retrieve
menus, update the authenticated user's cart, preview orders, and track orders.
The website—not the model—controls explicit order confirmation and high-value
approval.

---

## Purpose

The assistant translates natural-language requests into validated tool calls.
Order placement requires a fresh preview and explicit website confirmation;
high-value orders remain subject to the separate human approval flow.

---

## Technology Stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12+, FastAPI |
| AI agent | Google Gemini through the `google-genai` SDK |
| Tool protocol | MCP (Model Context Protocol) — Streamable HTTP |
| Database | PostgreSQL |
| Frontend | Next.js, TypeScript, Tailwind CSS |
| Auth | Argon2id passwords and opaque, server-side browser sessions |
| Testing | pytest |

---

## Architecture and request flow

```
User (browser)
    │
    ▼
Next.js Frontend
    │  REST with HttpOnly session cookie and CSRF token
    ▼
FastAPI Backend
    ├── Auth service      — password verification and opaque browser sessions
    ├── Order service     — order lifecycle management
    ├── Menu service      — item catalogue and availability
    ├── Agent service      — Gemini tool orchestration
    ├── Commerce services  — shared guarded domain operations
    ├── MCP server         — authenticated Streamable HTTP tools at /mcp
    └── PostgreSQL         — website identity, linked MCP identity, carts, orders
```

The website session resolves to its linked `WebAccount.user_id`; callers cannot
choose a shopping user. Gemini tool calls use the same domain services and
validation as MCP tools, without retrieving or exposing an MCP bearer token.
Tool arguments are validated by the application, and tool output is treated as
untrusted context.

The agent can create a fresh order preview but cannot place or approve orders.
The signed-in website displays that preview and requires a separate explicit
confirmation. Orders above INR 2,000 then remain pending until the linked
website account completes the existing distinct review and approval actions.
Tracking and cancellation are limited to the authenticated MCP user's orders.

---

## Repository Layout

```
Twiggy-Genie/
├── backend/          # FastAPI application and MCP server
├── frontend/         # Next.js application
├── data/             # Seed data and migration scripts
├── docs/             # Architecture and design documentation
├── .env.example      # Environment variable template
└── README.md
```

See [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md) for a detailed breakdown of each directory.

---

## Getting Started

### Prerequisites

- Python 3.12+
- Node.js 20+
- PostgreSQL 15+

### Backend

```bash
cd backend
python -m venv .venv
# Windows:  .venv\Scripts\activate
# Unix:     source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env   # copy once, then set local values
alembic upgrade head
uvicorn app.main:app --reload
```

For a local database, start PostgreSQL and set `DATABASE_URL`; apply the
checked-in migrations, then seed the official restaurant and dish data from the
repository root with `python data/scripts/seed_db.py`. The seeder refuses
non-development environments unless its explicit force option is supplied.
Do not use that option against a live database without reviewing the seeder and
dataset first.

### Frontend

```bash
cd frontend
npm install
# PowerShell: Copy-Item .env.example .env.local
# BACKEND_API_ORIGIN defaults to http://localhost:8000 for local development.
npm run dev
```

The frontend sends browser API requests to same-origin `/api/...` paths.
Next.js proxies those paths to `BACKEND_API_ORIGIN`; set that variable to the
Render API origin in Vercel production settings. Do not set
`NEXT_PUBLIC_API_BASE_URL` in Vercel. The proxy covers `/api/*` only; MCP
clients continue connecting directly to the backend's `MCP_PUBLIC_URL`.

### Gemini configuration

Set `GEMINI_API_KEY` and `GEMINI_MODEL` in the backend environment. The key is
read only by the backend and must not be copied to any `NEXT_PUBLIC_*` setting.
The application returns a service-unavailable response when the key is not
configured. Automated tests use a fake Gemini client; they do not establish
that a live Gemini request succeeds.

### MCP account pairing

Sign in to the website and use **MCP access tokens** to create a token for
your account. If the account has not been linked to a shopping identity yet,
provide the requested profile to create your identity and token together. The
token is shown only once; copy it to a secure password manager or secret store.
It expires after 90 days and can be revoked from the same website section.

With the backend virtual environment active and from `backend/`, run
`python -m app.cli pair`. Enter the MCP Bearer token at the hidden prompt,
then enter the one-time five-minute code in the signed-in website account.
The CLI never accepts the bearer token as a command-line argument. Do not use
`/api/eval/token` for production account setup; that evaluation endpoint is
disabled when `APP_ENV=production`.

Before deploying this flow, run `alembic upgrade head` from `backend/` against
the production database. The migration classifies existing tokens as legacy
and revokes them, so existing MCP clients must be paired again using newly
issued website tokens.

---

## Environment Variables

Copy `.env.example` to `.env` and populate every value before running the application. Never commit `.env` to version control.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `APP_ENV` | Runtime environment (`development` / `staging` / `production`) |
| `ALLOWED_FRONTEND_ORIGIN` | Exact website origin trusted for browser mutations and website CORS |
| `CSRF_SIGNING_KEY` | Independent HMAC key for browser CSRF tokens |
| `AUTH_RATE_LIMIT_KEY` | HMAC key for database-backed auth rate-limit buckets |
| `AUTH_RATE_LIMIT_TOKEN_CREATE` | Per-window limit for MCP token create and revoke requests |
| `SESSION_LIFETIME_SECONDS` | Maximum browser-session lifetime |
| `COOKIE_NAME` / `COOKIE_SECURE_MODE` | Browser session cookie settings |
| `PASSWORD_MIN_LENGTH` / `PASSWORD_MAX_LENGTH` | Website password length policy |
| `MCP_PUBLIC_URL` | Public HTTP(S) origin for MCP resource metadata |
| `MCP_ALLOWED_HOSTS` | Host header allowlist for MCP DNS-rebinding protection |
| `MCP_ALLOWED_ORIGINS` | Browser origins allowed on `/mcp`, separate from website CORS |
| `GEMINI_API_KEY` | Server-side key for the Google GenAI SDK |
| `GEMINI_MODEL` | Gemini model name used by the backend agent |
| `BACKEND_API_ORIGIN` | Server-side backend origin used by the Next.js `/api/*` rewrite; local default is `http://localhost:8000` |

Production requires independent high-entropy `CSRF_SIGNING_KEY` and
`AUTH_RATE_LIMIT_KEY` values (at least 32 characters), a `__Host-` session
cookie name, secure host-only cookie settings, and explicit safe MCP hosts and
HTTPS origins. The committed `.env.example` contains placeholders, not usable
production secrets.

### Official-intent evaluation

The evaluation runner sends real requests to Gemini and uses an explicitly
configured local PostgreSQL test database. First apply migrations and seed the
official dataset into a dedicated database whose name contains `test` or
`eval`; then set `EVAL_DATABASE_URL` and `GEMINI_API_KEY` in the shell. From
`backend/`, run:

```bash
python -m app.evaluation.run --limit 25
```

The runner reports per-intent checks, missing evaluation evidence, failures,
tool-call counts, and latency.
It refuses non-local or non-test databases and limits the run to 25–40 official
intents. It is a live model evaluation, not a unit test; model responses,
latency, and success rates can vary. Conversation history is held in browser
memory and is not persisted across reloads or devices.

---

## Contributing

This project follows conventional commits. Open an issue before starting significant work so the approach can be agreed on first.

---

## License

TBD
