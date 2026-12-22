# Project Structure

This document explains the responsibility of each directory in the Twiggy Genie monorepo.

---

```
Twiggy-Genie/
├── backend/
│   ├── app/
│   └── tests/
├── frontend/
├── data/
├── docs/
├── .env.example
├── .gitignore
└── README.md
```

---

## `backend/`

The Python server layer. Contains the FastAPI REST API, the MCP tool server, database models, and all business logic. Nothing in this directory should be imported by the frontend directly.

### `backend/app/`

The FastAPI application package. As the project grows this will contain sub-packages for routing, services, models, database access, authentication, and the AI agent orchestration layer. All application code lives here.

### `backend/tests/`

pytest test suite for the backend. Unit tests sit alongside integration tests. Test files mirror the structure of `backend/app/` to make coverage straightforward to reason about.

---

## `frontend/`

The Next.js application. Handles all user-facing rendering, routing, and API communication. TypeScript throughout. Tailwind CSS for styling. No business logic or database access — all data comes from the backend API.

---

## `data/`

Seed data files (JSON, CSV, or SQL) and database migration scripts. Used to populate a fresh database with menu items, categories, and test fixtures. Not served to end users.

---

## `docs/`

Design and architecture documentation. Intended for humans, not the runtime. Includes this file, architecture decision records (ADRs), API design notes, and any diagrams.

---

## Root-level files

| File | Purpose |
|---|---|
| `.env.example` | Template listing every required environment variable with descriptions and safe placeholder values. Copy to `.env` and fill in real values locally. |
| `.gitignore` | Excludes secrets, build artefacts, virtual environments, and editor noise from version control. |
| `README.md` | Project overview, technology stack, architecture diagram, and setup instructions. |
