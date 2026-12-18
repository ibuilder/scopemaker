# ScopeMaker MCP Server and Platform Adapters — Spec

**Status:** Phase 1 built in v1.6.0 (stdio MCP server, API gaps 1–4 closed). Phases 2–4 open. · December 2026 · Author: Matthew M. Emma
**Applies to:** ScopeMaker v1.5.6 (`main`)

---

## 1. Goal

Make ScopeMaker usable from any AI assistant and from any construction platform, without
rebuilding the scope engine for each one.

1. **MCP server.** An assistant (Claude, ChatGPT, Copilot, Cursor) can generate, edit,
   check and export scope exhibits by itself.
2. **Platform adapters.** A thin module per platform reads projects and bid packages in,
   and pushes finished exhibits out. Procore exists today; Constructable, Trimble Unity
   Construct (formerly e-Builder) and Autodesk Construction Cloud follow.
3. **Distribution.** The same core ships as a Claude plugin, an MCP Registry listing,
   and platform marketplace listings.

### Non-goals (for now)

- No hosted multi-tenant SaaS holding customer data. Self-host first; a hosted tier
  comes after the first paying users ask for it.
- No rebuilding RFIs, submittals, or anything else a platform already does well.
  ScopeMaker owns the scope exhibit and the coverage check. Nothing else.
- No customer project data in this repository, in fixtures, or in demos. Demos use
  `flask demo-data` and public sample specs only.

---

## 2. What already exists (and is reused, not rewritten)

| Piece | Where | Reuse |
|---|---|---|
| Scope generation from a division | `services/scope_builder.py` | Called directly |
| Clause library and spec sections with cross-references | `services/library.py`, `data/seed/` | Called directly |
| Coverage analysis (gaps, overlaps, shared, exclusion redirects) | `services/coverage.py` | Exposed as a tool |
| Identical-numbering renderers: PDF, DOCX, HTML, MD, JSON | `services/renderers/` | Exposed as a tool |
| Token-authenticated JSON API with `read` / `write` scopes | `blueprints/api/` | The MCP server's backend |
| Procore client and sync (projects, bid packages, commitment attachments) | `services/procore_client.py`, `services/procore_sync.py` | Becomes the first adapter |
| Multi-tenancy (cross-tenant access returns 404), audit log | models + `services/audit.py` | Unchanged |

---

## 3. Gaps found in the current API (fix before or with Phase 1)

These came out of reading `blueprints/api/routes.py` and `schemas.py`.

1. **No item-level editing over the API.** `PATCH /api/v1/scopes/{id}` accepts only
   title, exhibit label, trade name, status and the three amounts. An assistant cannot add,
   reword, move or delete an individual clause. **Add:**
   - `POST   /api/v1/scopes/{id}/items` (section key, parent id, text, position)
   - `PATCH  /api/v1/scopes/{id}/items/{item_id}` (text, parent, position)
   - `DELETE /api/v1/scopes/{id}/items/{item_id}`
   - `PATCH  /api/v1/scopes/{id}/sections/{key}` (enable or disable a section)
2. **Optimistic locking doesn't reach API clients.** `Scope.row_version` is SQLAlchemy's
   `version_id_col`, so it stops two overlapping transactions. But an API client never
   sends the version it read, so an edit built from a read minutes ago still overwrites
   whatever changed in between. Require an
   `If-Match: <row_version>` header (or a `row_version` field) on every write, and return
   `409 conflict` on mismatch. Two agents, or an agent and a person, will edit the same
   scope.
3. **Exports are bytes only.** An assistant needs a short-lived download URL, not a binary
   payload. Add `POST /api/v1/scopes/{id}/export/{format}/link`, which returns a signed URL
   valid for 15 minutes.
4. **No library search.** `GET /library/clauses?division=` lists by division only. Add a
   `q=` full-text filter so an assistant can find "firestopping" across divisions.
5. **Platform IDs are Procore-specific columns** (`procore_project_id`,
   `procore_bid_package_id`, `procore_commitment_id`). See §5.3.

---

## 4. MCP server

### 4.1 Shape

A new package, `scopemaker_mcp/`, built on the official Python MCP SDK. It is a **client of
the ScopeMaker JSON API**, not a second copy of the business logic. That keeps tenancy,
scopes, rate limits and the audit trail in one place.

Two transports from one codebase:

| Mode | Use | Auth to ScopeMaker |
|---|---|---|
| `stdio` | Claude Desktop, Claude Code, Cursor on a user's machine | API token in env (`SCOPEMAKER_URL`, `SCOPEMAKER_TOKEN`) |
| Streamable HTTP at `/mcp` | Remote connectors (claude.ai custom connector, ChatGPT apps) | OAuth 2.1 + PKCE, mapped to an existing ScopeMaker user and org |

Phase 1 ships `stdio` only. The HTTP mode comes in Phase 2, with OAuth.

### 4.2 Tools

Read tools work with a `read` token. Tools marked **W** need `write` and should sit behind
the client's approval prompt.

| Tool | | Backend | Purpose |
|---|---|---|---|
| `list_divisions` | | `GET /divisions` | Selectable CSI divisions; reserved numbers excluded |
| `search_clauses` | | `GET /library/clauses` (+`q`) | Find clauses by division or text |
| `list_spec_sections` | | `GET /library/spec-sections` | Sections with cross-division references |
| `list_projects` | | `GET /projects` | Projects in the user's org |
| `create_project` | W | `POST /projects` | |
| `list_bid_packages` | | `GET /projects/{id}/bid-packages` | |
| `create_bid_package` | W | `POST /projects/{id}/bid-packages` | |
| `generate_scope` | W | `POST /scopes` | One call: division (+ optional bid package, template, clause picks) to full numbered exhibit |
| `get_scope` | | `GET /scopes/{id}` | Full numbered document as structured JSON |
| `edit_scope_item` | W | new item endpoints (§3.1) | Add, reword, move or delete one clause; requires `row_version` |
| `set_scope_amounts` | W | `PATCH /scopes/{id}` | Base bid, alternates, adjustments |
| `issue_scope` / `revise_scope` | W | `POST /scopes/{id}/issue`, `/revise` | Freeze a version or open the next |
| `check_coverage` | | `GET /projects/{id}/coverage` | Gaps, double-buys, shared-by-design, and exclusions that hand work to a missing trade |
| `export_scope` | | new link endpoint (§3.3) | Signed download URL for PDF, DOCX, HTML, MD or JSON |

### 4.3 Resources and prompts

- **Resource** `scopemaker://scopes/{id}.md`: the Markdown render, so an assistant can read
  an exhibit without a tool call.
- **Prompt** `buyout_package`: "Build the scope for bid package {number}, check project
  coverage, list every gap and double-buy, and propose clauses to close them." It walks
  the assistant through generate → coverage → propose edits, without applying them.
- **Prompt** `level_bids`: compare subcontractor qualifications pasted by the user against
  the scope's exclusions and clarifications, and list where each bid differs.

### 4.4 Rules the server enforces

- Never accept a third-party platform secret as a tool argument. Platform credentials live
  only in ScopeMaker's encrypted connection store (already the design in
  `docs/integrations.md`).
- Every write tool returns the new `row_version` and a one-line summary of what changed.
- Tool errors pass through the API's `{"error": {"code", "message", "details"}}` shape
  unchanged.
- Issued scopes are read-only. Writes return `scope_locked` and tell the assistant to call
  `revise_scope`.

---

## 5. Platform adapters

### 5.1 Interface

```python
class PlatformAdapter(Protocol):
    key: str                       # "procore", "constructable", "trimble_construct", "acc"
    capabilities: set[str]         # e.g. {"projects.in", "bid_packages.in",
                                   #       "specs.in", "exhibit.out"}

    def list_projects(self, conn) -> list[RemoteProject]: ...
    def list_bid_packages(self, conn, remote_project_id: str) -> list[RemoteBidPackage]: ...
    def list_spec_sections(self, conn, remote_project_id: str) -> list[RemoteSpecSection]: ...   # optional
    def attach_exhibit(self, conn, target: RemoteRef, file: ExportedFile) -> RemoteRef: ...      # optional
```

- `services/procore_client.py` and `services/procore_sync.py` move under
  `scopemaker/adapters/procore/` and implement this interface. Their current behaviour
  stays the same: upsert by remote ID, never destructive, never overwrite a filled local
  field with an empty remote one, and give up on division inference rather than guess.
- The sync service (`services/platform_sync.py`) is written once against the protocol.
  Adapters only translate.
- Each adapter registers behind its own flag (`PROCORE_ENABLED`, `CONSTRUCTABLE_ENABLED`, …),
  off by default, with routes returning 404 when off. Same rule as today.

### 5.2 Adapter notes

**Procore (exists).** Authorization code for users, Developer Managed Service Account for
unattended sync (per `docs/integrations.md`). Blocked on a Procore sandbox account
(`ROADMAP.md`). Marketplace listing goes through Procore's developer program.

**Constructable.** Two routes, built in this order:

1. *Agent-composed (no adapter code).* Constructable runs a hosted MCP server at
   `https://api.constructable.ai/mcp` with OAuth 2.1 + PKCE, dynamic client registration and a
   single `mcp` scope. It runs as the signed-in user. Its tools are `list_organizations`,
   `search_constructable_schema`, `query_graphql`, `mutate_graphql` (only when the user's role
   allows writes) and `execute_constructable_script`. With both servers enabled in one
   assistant, the assistant reads bid packages and spec sections from Constructable and calls
   `generate_scope` / `check_coverage` here. Ship this as a documented workflow and a
   plugin prompt in Phase 1.
2. *Server-side adapter.* Uses Constructable's GraphQL API directly for unattended sync and
   for attaching exhibits to subcontracts. **Open item:** confirm developer or partner access
   and an API credential type with Constructable (support@constructable.ai). Don't build
   until that's answered.

**Trimble Unity Construct (formerly e-Builder).** REST API documented in OpenAPI 3.0 at
developer.e-builder.net, authenticated through Trimble Identity OAuth 2.0. API access is
enabled per customer account. It needs a dedicated API user with administrative
permissions, not an individual's login. Third-party reporting says exceeding the daily
limit returns HTTP 426, not 429, so the adapter must treat 426 as rate-limited. Owner-side
programs are the fit here (bid packages, cost and contracts on capital programs). Needs a
customer sponsor willing to enable API access.

**Autodesk Construction Cloud.** Via Autodesk Platform Services. Not yet researched. Verify
auth, bid-package and spec endpoints, and partner-listing requirements before scheduling.

### 5.3 Data model change

Replace the Procore-specific columns with one table, keeping the old columns read-only
for one release and then dropping them:

```
external_refs
  id, organization_id, platform (str), kind ("project"|"bid_package"|"commitment"|"subcontract"),
  local_type, local_id, remote_id, remote_parent_id, synced_at, last_error
  unique (organization_id, platform, kind, remote_id)
```

The migration copies the existing `procore_*` values into `external_refs`. Applying it and
rolling it back runs in CI against PostgreSQL, like every other migration.

---

## 6. Distribution

| Channel | What ships | Approval needed |
|---|---|---|
| GitHub release + PyPI `scopemaker-mcp` | stdio MCP server | None |
| Official MCP Registry | `io.github.ibuilder/scopemaker` entry (`server.json`) | Namespace verification |
| Claude plugin "ScopeMaker for Buyout" | `.mcp.json` (ScopeMaker, plus Constructable optional), skills for buyout and coverage review, the prompts in §4.3 | None to self-publish |
| Procore App Marketplace | Procore adapter | Procore partner review |
| Trimble Marketplace | Trimble Unity Construct adapter | Trimble technical and security review |
| Gumroad | Clause-library packs and templates (existing scope kit) | None |

The open-source core stays MIT. Paid layers are the hosted tier, premium clause libraries
for thin divisions (`ROADMAP.md` §3), and support.

---

## 7. Phases and acceptance

**Phase 1: MCP over stdio (2–3 weeks)**
- §3 API gaps 1–4 closed, with tests at the repo's current standard.
- `scopemaker-mcp` exposes every §4.2 tool against a local instance.
- Acceptance: from Claude Desktop, against `flask demo-data`, an assistant generates a
  Division 21 scope, runs coverage, adds a missing firestopping clause with `row_version`,
  hits a `409` when a second edit uses a stale version, and returns a PDF link. The flow
  is recorded as a demo GIF.
- The Constructable agent-composed workflow (§5.2) is documented and tested by hand with a
  Constructable account.

**Phase 2: Remote MCP and plugin (2–3 weeks)**
- Streamable HTTP `/mcp` with OAuth 2.1 + PKCE.
- Claude plugin packaged; MCP Registry entry published.

**Phase 3: Adapter refactor + Procore listing**
- `PlatformAdapter` protocol, `external_refs` migration, Procore moved under `adapters/`.
- Procore sandbox obtained; integration verified against it, not only mocks.
- Marketplace submission.

**Phase 4: Constructable server-side, then Trimble, then ACC**
- Each one starts only after the access question in §5.2 is answered in writing.

---

## 8. Security checklist

- Write tools are flagged as such so clients prompt before calling them.
- Tokens: least privilege. Hand out `read` by default; `write` on request.
- Platform credentials are encrypted at rest with `ENCRYPTION_KEY` and never returned by
  any tool or endpoint.
- Signed export links expire in 15 minutes, are single-tenant, and are logged.
- Every MCP write is attributed to the user behind the token in the existing audit log.
- Rate limits: the existing per-route limits apply to MCP traffic, because it goes
  through the same API.

---

## 9. Open questions

1. Constructable: is there a partner or developer program and sandbox, and which credential
   type does a server-side integration use?
2. Procore: sandbox timing, and whether the marketplace listing needs a hosted endpoint
   rather than self-hosted.
3. Hosted tier: when the first customer asks, which region, and whether SOC 2 is
   needed before a GC will sign.
4. Pricing: free core, paid hosted per company per month, versus per project.
