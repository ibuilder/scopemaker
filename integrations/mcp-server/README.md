# ScopeMaker MCP server

<!-- mcp-name: io.github.ibuilder/scopemaker -->

Lets Claude (or any MCP client) work in your [ScopeMaker](https://github.com/ibuilder/scopemaker)
instance: generate a subcontract Scope of Work exhibit for a CSI division, check a project for
buyout gaps and double-buys, edit clauses, and get a download link for the PDF or Word file.

It is a thin client of the ScopeMaker JSON API. It sees exactly what its API token sees, and
every change it makes is recorded in ScopeMaker's audit log under the token's user.

## What you need

- A running ScopeMaker, v1.6.0 or later (self-hosted with Docker, or your own server).
- An API token: in ScopeMaker, **Admin → API tokens**. Give it `read` only if the assistant
  should never change anything; `read write` to let it edit.
- [uv](https://docs.astral.sh/uv/) (for `uvx`) and Git, or Python 3.11+ and `pip`. The server installs
  from this GitHub repository; it is not on PyPI yet.

## Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "scopemaker": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/ibuilder/scopemaker#subdirectory=integrations/mcp-server", "scopemaker-mcp"],
      "env": {
        "SCOPEMAKER_URL": "http://localhost:8000",
        "SCOPEMAKER_TOKEN": "smk_your_token_here"
      }
    }
  }
}
```

## Claude Code

```bash
claude mcp add scopemaker --env SCOPEMAKER_URL=http://localhost:8000 \
  --env SCOPEMAKER_TOKEN=smk_your_token_here -- uvx --from "git+https://github.com/ibuilder/scopemaker#subdirectory=integrations/mcp-server" scopemaker-mcp
```

## Settings

| Variable | Required | Default |
|---|---|---|
| `SCOPEMAKER_TOKEN` | yes | |
| `SCOPEMAKER_URL` | no | `http://localhost:8000` |
| `SCOPEMAKER_TIMEOUT` | no | `60` (seconds) |

## Tools

| Tool | Changes data | What it does |
|---|---|---|
| `list_divisions` | | CSI divisions, trades, section keys |
| `search_clauses` | | Clause library search by words, division, category |
| `list_spec_sections` | | Spec sections and the divisions they touch |
| `list_projects`, `list_bid_packages`, `list_scopes` | | Browse |
| `create_project`, `create_bid_package` | yes | Set up a job |
| `generate_scope` | yes | Full exhibit for a division, returned as an editable outline |
| `get_scope` | | Outline with item ids, clause numbers and `row_version` |
| `check_coverage` | | Gaps, double-buys, shared sections, risky exclusions |
| `add_scope_item`, `edit_scope_item`, `delete_scope_item` | yes | Clause-level edits |
| `set_section_enabled`, `set_scope_amounts` | yes | Optional sections, recap amounts |
| `issue_scope`, `revise_scope` | yes | Freeze a version / open the next |
| `export_scope` | | 15-minute download link: pdf, docx, html, md, json |

Prompts: `buyout_package`, `level_bids`. Resource: `scopemaker://scopes/{scope_id}.md`.

### Safe editing

Every edit sends the `row_version` the assistant last read. If someone changed the scope in the
meantime, ScopeMaker answers `409 conflict` and nothing is written; the assistant re-reads and
tries again. Issued scopes are locked until `revise_scope` opens a new version.

## Using it with Constructable

If your company runs [Constructable](https://constructable.ai), add its connector too
(`https://api.constructable.ai/mcp`). The assistant can then read bid packages and spec sections
there and build and check the scopes here, with no integration code. Constructable's write tools
change live project records, so keep your client's approval prompts on.

## License

MIT
