# JSON API v1

Base path: `/api/v1`

## Authentication

Create a token under **Admin → API tokens**. The plaintext is shown once; only an
Argon2 hash is stored.

```
Authorization: Bearer smk_...
```

Tokens are scoped to a single organization and carry either `read` or `read write`.
Browser sessions authenticate against the same endpoints, so the UI and integrations
share one implementation.

## Errors

```json
{ "error": { "code": "validation_error", "message": "The request body is invalid.",
             "details": { "fields": [ { "field": "division_code", "message": "..." } ] } } }
```

| Status | Code | Meaning |
|---|---|---|
| 401 | `unauthorized` | Missing, invalid, expired or revoked token |
| 403 | `insufficient_scope` | Read-only token attempted a write |
| 404 | `not_found` | No such record **in your organization** |
| 422 | `validation_error` | Body failed validation; `details.fields` says where |
| 422 | `scope_locked` | The scope is issued; revise it first |
| 429 | — | Rate limited |
| 500 | `internal_error` | Includes an `incident` id that matches the server log |
| 500 | `pdf_unavailable` | WeasyPrint's native libraries are not installed |

## Reference

### `GET /api/v1/` — public

Endpoint index. No authentication.

### `GET /api/v1/divisions` — public

Selectable CSI divisions (reserved numbers excluded), section keys, clause categories
and scope statuses.

### `GET /api/v1/me`

The authenticated user, organization and token scopes.

### `GET /api/v1/library/clauses`

| Query | Meaning |
|---|---|
| `division` | Two-digit division; returns that division plus universal clauses |
| `category` | `inclusion`, `exclusion`, `clarification`, … |
| `q` | Words that must all appear in the clause text (case-insensitive) |

### `GET /api/v1/library/spec-sections`

`?division=21` returns Division 21's own sections, the universal Division 01 sections,
and every section cross-referenced to 21. `?q=firestopping` filters by code and title.

### `GET /api/v1/scopes`

`status`, `division`, `project_id`, `limit` (≤200), `offset`.

### `POST /api/v1/scopes`

```json
{
  "division_code": "21",
  "trade_name": "Fire Protection",
  "title": "Scope of Work",
  "exhibit_label": "EXHIBIT B",
  "project_id": "…",
  "bid_package_id": "…",
  "use_defaults": true,
  "clause_ids": [],
  "spec_section_ids": [],
  "enabled_sections": ["intent", "summary", "inclusions", "exclusions", "recap"],
  "numbering_scheme": "legal",
  "base_bid_amount": "1425000.00",
  "currency": "USD"
}
```

`use_defaults` takes the library's pre-selected clauses and specification sections for
the division — the one-call "just generate me a scope" path. Unknown fields are
rejected rather than ignored. Returns `201`.

### `GET /api/v1/scopes/{id}`

The full resolved document: every section, every item, computed outline `number` and
style-independent `path`, plus the recap rows.

### `PATCH /api/v1/scopes/{id}`

`title`, `exhibit_label`, `trade_name`, `status`, and the three recap amounts. Returns
`422 scope_locked` once the scope has been issued. Optionally send the `row_version`
you read (as `If-Match` or a `row_version` field); a stale one returns `409 conflict`.

### `GET /api/v1/scopes/{id}/outline`

The editable view. Every section (enabled or not) with its items as a tree, each with
its `id`, `parent_id`, clause `number` and plain `text`, plus `is_locked` and the
scope's `row_version` (also sent as the `ETag` header). Use this, not the export JSON,
to decide what to edit.

### Item editing

Every call below **requires** the `row_version` you read, as `If-Match: "7"` (a weak
`W/"7"` is fine) or a `row_version` field in the body. Missing → `428
precondition_required`; stale → `409 conflict` and nothing is written. Each response
returns the new `row_version` and `ETag`.

| Method | Path | Body |
|---|---|---|
| `POST` | `/api/v1/scopes/{id}/items` | `section_key`, `text`, optional `parent_id`, `index` (0-based among siblings; omit to append) |
| `PATCH` | `/api/v1/scopes/{id}/items/{item_id}` | any of `text`, `parent_id` (`null` = top level), `index` |
| `DELETE` | `/api/v1/scopes/{id}/items/{item_id}` | removes the item and its sub-items |
| `PATCH` | `/api/v1/scopes/{id}/sections/{key}` | `is_enabled` |

Text is sanitized to inline HTML. A parent must be in the same section, and an item
cannot be moved under itself or its own descendants (`422 invalid_parent`). Prose
sections take no items (`422 not_an_item_section`). Issued scopes return `422
scope_locked`.

### `POST /api/v1/scopes/{id}/issue` · `/revise`

`issue` freezes the current version as an immutable revision and locks the scope;
`revise` opens the next version for editing.

### `GET /api/v1/scopes/{id}/export/{format}`

`pdf` · `docx` · `html` · `md` · `json`. All formats carry identical clause numbering.

### `POST /api/v1/scopes/{id}/export/{format}/link`

Returns `{"url", "format", "expires_in": 900}`: a signed download URL that works
without the API token for 15 minutes, for clients (such as AI assistants) that cannot
attach a header to a download. Issuing a link is recorded in the audit log.

### Projects

| Method | Path |
|---|---|
| `GET` `POST` | `/api/v1/projects` |
| `GET` `POST` | `/api/v1/projects/{id}/bid-packages` |
| `GET` | `/api/v1/projects/{id}/coverage` |

### `GET /api/v1/projects/{id}/coverage`

Which specification sections every scope on a project claims, and what that leaves.

```json
{
  "summary": {"scopes": 5, "gaps": 1, "overlaps": 0, "shared": 4, "redirects": 2},
  "divisions_present": ["09", "21", "23", "26", "31"],
  "sections": [
    {"code": "211316", "title": "Dry-Pipe Sprinkler Systems",
     "division_code": "21", "status": "gap", "claimed_by": []},
    {"code": "078413", "title": "Penetration Firestopping",
     "division_code": "07", "status": "shared",
     "claimed_by": [{"scope_id": "…", "division_code": "21", "trade_name": "Fire Protection"}]}
  ],
  "redirects": [
    {"scope_division": "21", "referenced_division": "28",
     "referenced_title": "Electronic Safety and Security",
     "text": "Fire alarm system … which are by the Division 28 Subcontractor."}
  ]
}
```

Section `status` is one of:

| Status | Meaning |
|---|---|
| `gap` | Applies to a division on this project, claimed by nobody |
| `overlap` | A trade-specific section claimed by two or more trades — probably bought twice |
| `shared` | Cross-referenced by design and carried by several trades — correct, but the split needs deciding |
| `covered` | Exactly one trade, or a Division 00/01 procedural section |

`?archived=1` includes archived scopes. The same report is available as CSV from the
web UI at `/projects/{id}/coverage.csv`.

## Worked example

```bash
TOKEN=smk_...
HOST=https://scopes.example.com

PROJECT=$(curl -s -X POST $HOST/api/v1/projects \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"Riverside Medical Center","number":"2024-118"}' | jq -r .project.id)

curl -s -X POST $HOST/api/v1/projects/$PROJECT/bid-packages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"number":"BP-21A","name":"Fire Protection","division_code":"21"}'

SCOPE=$(curl -s -X POST $HOST/api/v1/scopes \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"division_code\":\"21\",\"project_id\":\"$PROJECT\",\"use_defaults\":true}" \
  | jq -r .scope.id)

curl -s -H "Authorization: Bearer $TOKEN" -o exhibit.pdf \
  $HOST/api/v1/scopes/$SCOPE/export/pdf
```

## Rate limits

600 requests/hour by default, with tighter limits on scope creation (60/hour) and
exports (120/hour). Configure with `RATELIMIT_DEFAULT`; use Redis via
`RATELIMIT_STORAGE_URI` for multi-worker deployments, since the in-memory default is
per-process.
