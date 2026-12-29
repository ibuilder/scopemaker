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

The server is installed from this GitHub repository with `uvx`, so [uv](https://docs.astral.sh/uv/)
and Git must be installed. It is not on PyPI yet.
See [`../mcp-server/README.md`](../mcp-server/README.md) for the tools and settings.
