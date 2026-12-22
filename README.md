# Twiggy Genie

An AI-powered food ordering platform that lets users place orders using natural language. The AI agent interprets intent, queries available menu items, applies dietary filters, and completes checkout — all through a conversational interface backed by structured tool calls.

---

## Purpose

Traditional food ordering UIs require users to browse, filter, and configure items manually. Twiggy Genie replaces that flow with a single natural-language prompt. The AI resolves ambiguity, confirms details, and handles the full order lifecycle, while remaining transparent and correctable at every step.

---

## Technology Stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12+, FastAPI |
| AI agent | LLM with tool-calling (provider TBD) |
| Tool protocol | MCP (Model Context Protocol) — Streamable HTTP |
| Database | PostgreSQL |
| Frontend | Next.js, TypeScript, Tailwind CSS |
| Auth | JWT |
| Testing | pytest |

---

## Planned Architecture

```
User (browser)
    │
    ▼
Next.js Frontend
    │  REST / WebSocket
    ▼
FastAPI Backend
    ├── Auth service      — JWT issuance and validation
    ├── Order service     — order lifecycle management
    ├── Menu service      — item catalogue and availability
    └── AI agent service  — LLM orchestration layer
            │  MCP tool calls (Streamable HTTP)
            ▼
        MCP Tool Server
            ├── search_menu(query, filters)
            ├── add_to_cart(item_id, quantity)
            ├── view_cart()
            ├── place_order()
            └── get_order_status(order_id)
            │
            ▼
        PostgreSQL
```

The MCP server exposes discrete, schema-validated tools that the LLM calls to interact with real data. This keeps business logic server-side and auditable, regardless of what the LLM generates.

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
cp ../.env.example ../.env   # then fill in real values
uvicorn app.main:app --reload
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

---

## Environment Variables

Copy `.env.example` to `.env` and populate every value before running the application. Never commit `.env` to version control.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL async connection string |
| `LLM_API_KEY` | API key for the chosen LLM provider |
| `LLM_MODEL` | Model identifier (e.g. `gpt-4o`) |
| `JWT_SECRET_KEY` | Secret for signing JWT tokens |
| `APP_ENV` | Runtime environment (`development` / `staging` / `production`) |

---

## Contributing

This project follows conventional commits. Open an issue before starting significant work so the approach can be agreed on first.

---

## License

TBD
