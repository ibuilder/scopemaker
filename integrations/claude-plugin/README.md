# ScopeMaker plugin for Claude

Adds the ScopeMaker MCP server and a `scope-buyout` skill to Claude Code (and other hosts that
read Claude plugins).

## Install

```bash
export SCOPEMAKER_URL=https://scopemaker.your-company.com   # default http://localhost:8000
export SCOPEMAKER_TOKEN=smk_...                              # Admin -> API tokens
claude plugin marketplace add ibuilder/scopemaker
claude plugin install scopemaker@scopemaker
```

The server runs with `uvx scopemaker-mcp`, so [uv](https://docs.astral.sh/uv/) must be installed.
See [`../mcp-server/README.md`](../mcp-server/README.md) for the tools and settings.
