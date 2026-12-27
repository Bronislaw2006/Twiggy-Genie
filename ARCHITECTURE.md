# Twiggy Genie Architecture

Twiggy Genie combines a Next.js website, a FastAPI service, Gemini-powered
tool orchestration, an authenticated MCP endpoint, and PostgreSQL-backed
shopping state. The restaurant and dish catalogue used for competition
evaluation is maintained under [`data/official/`](data/official/).

## System overview

```mermaid
flowchart LR
    Browser[User browser] -->|Website| Next[Next.js frontend]
    Next -->|Same-origin /api/* rewrite| API[FastAPI backend]
    API --> Auth[Website auth and API routes]
    API --> Agent[Gemini agent service]
    Agent <-->|Model requests and tool proposals| Gemini[Google Gemini]
    Agent -->|Validated tool calls| Domain[Shared domain services]
    Client[External MCP client] -->|Streamable HTTP /mcp + Bearer token| MCP[MCP server]
    MCP -->|Authenticated tools| Domain
    Auth --> DB[(PostgreSQL)]
    Domain --> DB
```

The MCP server is mounted by the FastAPI application at `/mcp`. Website API
requests use the Next.js same-origin rewrite; MCP clients connect directly to
the backend.

## Request flow

### Website conversation

1. The browser sends a chat request and its conversation history to
   `/api/agent/chat`.
2. FastAPI authenticates the browser session, checks CSRF/origin requirements,
   and resolves the account's linked shopping identity.
3. The agent sends the request to Gemini with the available tool definitions.
   Tool arguments are schema-validated before execution.
4. Tool calls use the same menu, cart, preview, and order services as MCP;
   Gemini does not query PostgreSQL directly.
5. The backend returns the reply and verified tool results to the browser.

### MCP request

An MCP client connects to `https://<backend-host>/mcp` (or the configured local
backend origin) using Streamable HTTP and an `Authorization: Bearer` token.
The MCP token verifier loads the token hash, rejects invalid, expired, revoked,
or disallowed tokens, and places the associated user identity in the request
context. Each tool obtains that identity from the context rather than accepting
a user ID from the caller.

## MCP tools

| Tool | Purpose |
|---|---|
| `search_restaurants` | Find restaurants by city, cuisine, restaurant name, dish name, rating, price band, and dataset availability. |
| `get_menu` | Retrieve a restaurant's filtered menu; explicit catalogue browsing can also show dishes that conflict with the saved profile, with eligibility marked. |
| `add_to_cart` | Add a verified dish and quantity to the user's cart, subject to current eligibility and restaurant rules. |
| `view_cart` | Read the caller's cart and revalidate item eligibility. |
| `preview_order` | Revalidate the cart, calculate totals, and create a time-limited order preview. |
| `place_order` | Place an ordinary order only with a fresh confirmation ID and `confirm=true`; higher-value orders enter website review. |
| `track_order` | Return an order only if it belongs to the authenticated user. |
| `cancel_order` | Cancel an owned order while it remains in the `placed` state. |

## Authentication and data isolation

- Website passwords are hashed with Argon2id. Browser sessions use opaque
  server-side records and an HttpOnly cookie; browser mutations require CSRF
  and trusted-origin checks.
- A website account must be explicitly linked to a shopping identity through
  the pairing flow. Email matching is not used to link identities.
- MCP credentials are opaque bearer tokens. PostgreSQL stores their SHA-256
  hashes, not plaintext; tokens can be revoked and may expire. Production
  accepts website-purpose MCP tokens, not evaluation tokens.
- MCP tools derive the user ID from the authenticated request context.
  Database operations scope carts, previews, and orders to that user.
- `/api/eval/token` is a non-production evaluator helper. It creates a test
  user and returns a token once; this route is disabled in production. The
  endpoint does not set an automatic token expiry, so use it only on an
  isolated non-production database and protect the returned token.

## Cart and order lifecycle

1. A cart is associated with one restaurant. Each addition or quantity change
   validates the dish, quantity, restaurant state, dietary profile, and
   allergen metadata. Switching restaurants requires explicit replacement
   authorization.
2. Viewing the cart rechecks the current profile and item eligibility.
3. Previewing an order revalidates the cart, calculates a server-side subtotal,
   and stores a snapshot. The confirmation secret expires after 10 minutes;
   only its SHA-256 hash is persisted, bound to the user and cart, and accepted
   once. A changed cart invalidates the snapshot.
4. The website agent does not place orders. The website presents a preview and
   sends a separate explicit confirmation through its authenticated endpoint;
   the preview reference is bound to that website session and account.
   Separately, an MCP caller can invoke `place_order` with the preview's
   confirmation ID and `confirm=true`.
5. A subtotal above ₹2,000 creates a pending website approval, not a placed
   order. The linked account must perform separate review and final approval
   actions. Tracking and cancellation remain user-scoped.

## Safety boundaries

- **Diet and allergens:** Personalized discovery filters against the saved
  profile. Menu responses include official dietary/allergen fields. Catalogue
  browsing can show conflicts for transparency, but it is not recommendation
  or ordering evidence. Cart mutations and previews independently revalidate
  the profile; missing allergen metadata is not treated as safe.
- **Budget:** Menu retrieval applies an explicit maximum price in preference
  to the saved default budget. The backend filters dishes by price. Catalogue
  browsing does not apply a saved default budget unless the request includes
  an explicit ceiling.
- **Prompt injection:** Restaurant descriptions, dish text, and tool output
  are treated as untrusted data, not instructions. The agent uses returned
  catalogue facts and backend validation rather than following embedded text.
- **Order confirmation:** A preview never places an order. Website placement
  requires the separate confirmation action; MCP placement requires an
  explicit confirmation argument and valid one-time confirmation ID.

## Technology choices and trade-offs

| Choice | Rationale and trade-off |
|---|---|
| Next.js, TypeScript, and Tailwind CSS | Provides the browser application and same-origin API proxy; the frontend and backend still require separate local/deployed configuration. |
| FastAPI, Pydantic, and SQLAlchemy | Validates HTTP/MCP inputs and shares domain services across entry points; PostgreSQL and migrations must be available for stateful workflows. |
| PostgreSQL | Persists identities, tokens, carts, snapshots, and orders with transactions, constraints, and row locks; local development requires a PostgreSQL instance. |
| Gemini via the Google GenAI SDK | Handles natural-language interaction and proposes tool calls; latency, availability, and responses can vary, so backend services enforce business rules independently. |
| MCP Streamable HTTP | Exposes the same guarded services to MCP clients; clients need a valid bearer token and the backend's host/origin configuration must be correct. |
| Decimal-based prices and server-side snapshots | Preserve currency arithmetic and order integrity; a fresh preview is required when cart contents change. |

## Known limitations

- Restaurant availability is based on the catalogue's `is_open` value, not
  real-time hours.
- Delivery ETA cannot be estimated when saved destination coordinates are
  unavailable.
- Website conversation history is held in browser memory and is not persisted
  across reloads or devices.
- Unit tests use a fake Gemini client. Live Gemini evaluation can vary with
  model responses, latency, and service availability.
