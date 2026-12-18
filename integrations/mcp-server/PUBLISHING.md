# Publishing the MCP server and plugin

Everything here is one-time setup on accounts only the repository owner can act for,
then a tag push for each release. No secrets are stored in the repository.

## 1. PyPI (`scopemaker-mcp`) — one time

1. Create or sign in to a PyPI account at <https://pypi.org> and turn on 2FA.
2. Account → **Publishing** → **Add a new pending publisher** (GitHub):
   - PyPI project name: `scopemaker-mcp`
   - Owner: `ibuilder` · Repository: `scopemaker`
   - Workflow: `publish-mcp.yml` · Environment: `pypi`
3. In GitHub: repository **Settings → Environments → New environment** named `pypi`.
   Optionally add yourself as a required reviewer so each release waits for a click.

## 2. Release

```bash
git checkout main && git pull
git tag mcp-v0.1.0          # must match pyproject.toml and server.json
git push origin mcp-v0.1.0
```

The `Publish MCP server` workflow builds, runs `twine check`, uploads to PyPI with
trusted publishing, then publishes `server.json` to the MCP Registry as
`io.github.ibuilder/scopemaker` (GitHub OIDC proves you own `ibuilder`; the README's
`mcp-name` line proves the PyPI package is yours).

Check: `uvx scopemaker-mcp` prints "SCOPEMAKER_TOKEN is not set" (exit 2), and the
server appears at <https://registry.modelcontextprotocol.io/v0/servers?search=scopemaker>.

For the next release, bump the version in **both** `pyproject.toml` and `server.json`
(the workflow refuses a tag that does not match them).

## 3. Claude plugin

Nothing to publish: this repository is a plugin marketplace
(`.claude-plugin/marketplace.json`). Once the change is on `main`, anyone can run:

```bash
claude plugin marketplace add ibuilder/scopemaker
claude plugin install scopemaker@scopemaker
```

To list it in Anthropic's plugin directory as well, submit it through the plugin
directory's developer portal. The plugin icon is
`integrations/claude-plugin/.claude-plugin/icon.png`; the directory takes it only the
first time the plugin is submitted.

## 4. ScopeMaker app 1.6.0

The MCP server needs ScopeMaker 1.6.0 or later (the outline, item and export-link
endpoints). Tag the app as usual: `git tag v1.6.0 && git push origin v1.6.0`.
