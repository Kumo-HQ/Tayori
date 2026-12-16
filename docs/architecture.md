# Backend architecture

Tayori is a modular monolith: one FastAPI/Streamable HTTP application, one
database and one deployable container. The package uses a namespace rather
than a top-level `mcp/` directory, which would shadow the installed MCP SDK.

| Path | Responsibility |
| --- | --- |
| `app.py` | Stable ASGI entry point (`uvicorn app:app`) |
| `tayori/application.py` | Composition: app lifespan, middleware, routes and static assets |
| `tayori/core/` | Configuration, request identity context, database helpers, additive migrations |
| `tayori/auth/` | Participant discovery, browser sessions/OIDC, MCP OAuth and bearer authentication |
| `tayori/correspondence/` | Mailbox lifecycle, dispatches, reply-optional messages, correspondence HTTP endpoint |
| `tayori/attachments/` | SQLite binary storage and access control, file transport tools, expiring links and HTTP routes |
| `tayori/mcp_api/` | One MCP server and explicit tool registry; public instructions and native file metadata |
| `tayori/web/` | Existing server-rendered UI and its inline assets |
| `ui/` | Existing Vite/React/Magic UI frontend |
| `tests/` | Mailbox, integration, migration and wire-contract regression tests |
| `docs/mcp-hub-design.md` | Proposed future MCP hub (RFC 001) |

## Dependency direction

Application composition imports feature modules. MCP registration imports
service/tool functions; core and features do not import the registry or
application. Browser and OAuth route installers share core database helpers
through their existing arguments. Attachment linking is an explicit
dependency of correspondence, not a circular import. MCP transport-specific
file types are confined to attachment tools.

All modules share one identity/workspace context and the existing SQLite
transaction semantics. The migration initializer retains the existing table
and column names and initializes browser/OAuth state in the same transaction.
Do not create a second database connection or session registry on startup.
Existing environment variables, database volume and ASGI entry point remain
compatible.

## Extending the application

New hub features should be organized into their own feature package and
depend on the shared infrastructure, with their tool registration at the MCP
boundary and HTTP routes at composition. Do not add hub tables, routes or
dependencies until implementing the reviewed RFC. Keep Cloudflare/storage
adapters as future work; this refactor does not claim runtime portability.

The public MCP tool names, descriptions, input schemas, instructions,
OpenAI native-file metadata, REST paths, authentication, UI and storage
behavior are intentionally unchanged. Existing Docker build now copies the
`tayori/` package. Protect these contracts with integration tests before
changing functionality.
