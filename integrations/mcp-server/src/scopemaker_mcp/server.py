"""ScopeMaker MCP server.

Lets an AI assistant generate, check, edit and export construction subcontract
scope-of-work exhibits in a ScopeMaker instance, through ScopeMaker's own API
and with the permissions of the API token it was given.

Run it with ``scopemaker-mcp`` (stdio). Configuration comes from the
environment: ``SCOPEMAKER_URL``, ``SCOPEMAKER_TOKEN``, ``SCOPEMAKER_TIMEOUT``.
"""

from __future__ import annotations

import logging
import sys
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations

from . import __version__
from .client import ConfigError, ScopeMakerAPIError, ScopeMakerClient, Settings

INSTRUCTIONS = """\
ScopeMaker builds the Scope of Work exhibit attached to a construction
subcontract, from a CSI MasterFormat clause library, and checks a project's
scopes for gaps (spec sections nobody bought) and overlaps (bought twice).

How to work:
1. Find or create the project and bid package (list_projects, create_project,
   create_bid_package).
2. generate_scope for the bid package's CSI division. It returns the full
   outline with item ids and the scope's row_version.
3. check_coverage on the project before suggesting edits.
4. Every edit tool needs the row_version from your latest get_scope or edit
   result. A conflict means a person changed the scope: call get_scope again,
   re-check, then retry. Never retry blindly with a new version.
5. Propose wording to the user before writing it when the change is material
   (scope, money, exclusions). Issued scopes are locked: revise_scope first.
6. export_scope returns a short-lived download link (15 minutes).

Scope documents are contract exhibits. Do not invent specification sections,
dollar amounts or project facts the user has not given.
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

SectionKey = Literal[
    "summary", "inclusions", "exclusions", "clarifications", "allowances", "alternates",
    "unit_prices", "schedule", "safety", "closeout", "attachments",
]
ExportFormat = Literal["pdf", "docx", "html", "md", "json"]


def _money(value: str | float | int | None, field: str) -> str | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value).replace(",", "").replace("$", "").strip())
    except InvalidOperation as exc:
        raise ToolError(f"{field} must be a number, e.g. 1425000 or 1,425,000.00") from exc
    return f"{amount:.2f}"


def _clip(items: list[Any], limit: int) -> tuple[list[Any], bool]:
    limit = max(1, min(limit, 500))
    return items[:limit], len(items) > limit


def build_server(client: ScopeMakerClient) -> MCPServer:
    """Build the server around a client. Separated from ``main`` for tests."""
    server: MCPServer = MCPServer(
        name="scopemaker",
        title="ScopeMaker",
        description="Generate, check and export construction scope-of-work exhibits.",
        instructions=INSTRUCTIONS,
        website_url="https://ibuilder.github.io/scopemaker/",
        version=__version__,
    )

    async def call(method: str, path: str, **kwargs: Any) -> Any:
        try:
            return await client.request(method, path, **kwargs)
        except ScopeMakerAPIError as exc:
            hint = ""
            if exc.code == "conflict":
                hint = " Call get_scope for the current row_version, re-check, then retry."
            elif exc.code == "scope_locked":
                hint = " Call revise_scope to open a new version first."
            elif exc.status == 403:
                hint = " The API token is read-only; ask the user for a token with write scope."
            elif exc.status == 401:
                hint = " The API token is missing, revoked or expired."
            raise ToolError(str(exc) + hint) from exc

    # -- Library ------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_divisions() -> dict:
        """CSI MasterFormat divisions ScopeMaker accepts, with their typical trades.

        Reserved division numbers are excluded. Also lists the section keys a
        scope has and the clause categories.
        """
        return await call("GET", "/divisions")

    @server.tool(annotations=READ)
    async def search_clauses(
        query: str | None = None,
        division: str | None = None,
        category: str | None = None,
        limit: int = 50,
    ) -> dict:
        """Search the clause library.

        query: words that must all appear (e.g. "firestopping penetrations").
        division: two-digit CSI division, e.g. "21". Universal clauses are included.
        category: optional clause category from list_divisions.
        """
        data = await call(
            "GET",
            "/library/clauses",
            params={"q": query, "division": division, "category": category},
        )
        clauses, truncated = _clip(data.get("clauses", []), limit)
        return {"count": data.get("count", 0), "truncated": truncated, "clauses": clauses}

    @server.tool(annotations=READ)
    async def list_spec_sections(
        division: str | None = None, query: str | None = None, limit: int = 100
    ) -> dict:
        """Specification sections, including which other divisions each one touches."""
        data = await call(
            "GET", "/library/spec-sections", params={"division": division, "q": query}
        )
        sections, truncated = _clip(data.get("spec_sections", []), limit)
        return {"count": data.get("count", 0), "truncated": truncated, "spec_sections": sections}

    # -- Projects -------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_projects(include_archived: bool = False) -> dict:
        """Projects in this organization, each with its bid packages."""
        archived = "1" if include_archived else None
        return await call("GET", "/projects", params={"archived": archived})

    @server.tool(annotations=WRITE)
    async def create_project(
        name: str,
        number: str | None = None,
        address: str | None = None,
        city: str | None = None,
        state: str | None = None,
        postal_code: str | None = None,
        owner_name: str | None = None,
        architect_name: str | None = None,
        contractor_name: str | None = None,
        delivery_method: str | None = None,
    ) -> dict:
        """Create a project. Use only facts the user gave you."""
        body = {
            k: v
            for k, v in {
                "name": name, "number": number, "address": address, "city": city,
                "state": state, "postal_code": postal_code, "owner_name": owner_name,
                "architect_name": architect_name, "contractor_name": contractor_name,
                "delivery_method": delivery_method,
            }.items()
            if v is not None
        }
        return await call("POST", "/projects", json=body)

    @server.tool(annotations=READ)
    async def list_bid_packages(project_id: str) -> dict:
        """Bid packages on a project."""
        return await call("GET", f"/projects/{project_id}/bid-packages")

    @server.tool(annotations=WRITE)
    async def create_bid_package(
        project_id: str,
        number: str,
        name: str,
        division_code: str | None = None,
        trade_name: str | None = None,
        subcontractor_name: str | None = None,
        base_bid_amount: str | None = None,
    ) -> dict:
        """Add a bid package (e.g. number "BP-21A", name "Fire Protection", division "21")."""
        body: dict[str, Any] = {"number": number, "name": name}
        for key, value in {
            "division_code": division_code, "trade_name": trade_name,
            "subcontractor_name": subcontractor_name,
            "base_bid_amount": _money(base_bid_amount, "base_bid_amount"),
        }.items():
            if value is not None:
                body[key] = value
        return await call("POST", f"/projects/{project_id}/bid-packages", json=body)

    @server.tool(annotations=READ)
    async def check_coverage(project_id: str, include_archived: bool = False) -> dict:
        """Check every scope on a project for buyout gaps.

        Reports specification sections no scope claims (gaps), sections two
        trades both claim (bought twice), sections shared by design, and
        exclusions that hand work to a division with no scope on the project.
        """
        return await call(
            "GET", f"/projects/{project_id}/coverage",
            params={"archived": "1" if include_archived else None},
        )

    # -- Scopes ---------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_scopes(
        project_id: str | None = None,
        division: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> dict:
        """Scopes in this organization, newest first."""
        return await call(
            "GET", "/scopes",
            params={"project_id": project_id, "division": division, "status": status,
                    "limit": max(1, min(limit, 200))},
        )

    @server.tool(annotations=WRITE)
    async def generate_scope(
        division_code: str,
        project_id: str | None = None,
        bid_package_id: str | None = None,
        trade_name: str | None = None,
        title: str = "Scope of Work",
        exhibit_label: str = "EXHIBIT B",
        base_bid_amount: str | None = None,
        template_id: str | None = None,
    ) -> dict:
        """Generate a complete scope exhibit for a CSI division from the library defaults.

        Returns the editable outline (sections, numbered items with ids) and
        the row_version that edit tools need.
        """
        body: dict[str, Any] = {
            "division_code": division_code, "use_defaults": True, "title": title,
            "exhibit_label": exhibit_label,
        }
        for key, value in {
            "project_id": project_id, "bid_package_id": bid_package_id,
            "trade_name": trade_name, "template_id": template_id,
            "base_bid_amount": _money(base_bid_amount, "base_bid_amount"),
        }.items():
            if value is not None:
                body[key] = value
        created = await call("POST", "/scopes", json=body)
        return await call("GET", f"/scopes/{created['scope']['id']}/outline")

    @server.tool(annotations=READ)
    async def get_scope(scope_id: str) -> dict:
        """The scope's editable outline: every section and line with its id and
        clause number, whether it is locked, and the current row_version."""
        return await call("GET", f"/scopes/{scope_id}/outline")

    @server.tool(annotations=WRITE)
    async def add_scope_item(
        scope_id: str,
        row_version: int,
        section_key: SectionKey,
        text: str,
        parent_id: str | None = None,
        index: int | None = None,
    ) -> dict:
        """Add one clause to a section.

        parent_id nests it under an existing item in the same section.
        index is its 0-based position among its siblings; omit to append.
        """
        body: dict[str, Any] = {"section_key": section_key, "text": text}
        if parent_id is not None:
            body["parent_id"] = parent_id
        if index is not None:
            body["index"] = index
        return await call("POST", f"/scopes/{scope_id}/items", json=body, version=row_version)

    @server.tool(annotations=WRITE)
    async def edit_scope_item(
        scope_id: str,
        row_version: int,
        item_id: str,
        text: str | None = None,
        parent_id: str | None = None,
        move_to_top_level: bool = False,
        index: int | None = None,
    ) -> dict:
        """Reword and/or move one clause.

        text: new wording. parent_id: nest under that item (same section).
        move_to_top_level: un-nest it. index: 0-based position among siblings.
        """
        body: dict[str, Any] = {}
        if text is not None:
            body["text"] = text
        if move_to_top_level:
            if parent_id is not None:
                raise ToolError("Give parent_id or move_to_top_level, not both.")
            body["parent_id"] = None
        elif parent_id is not None:
            body["parent_id"] = parent_id
        if index is not None:
            body["index"] = index
        if not body:
            raise ToolError("Nothing to change: give text, parent_id, move_to_top_level or index.")
        return await call(
            "PATCH", f"/scopes/{scope_id}/items/{item_id}", json=body, version=row_version
        )

    @server.tool(annotations=DESTRUCTIVE)
    async def delete_scope_item(scope_id: str, row_version: int, item_id: str) -> dict:
        """Delete one clause and any sub-clauses under it."""
        return await call("DELETE", f"/scopes/{scope_id}/items/{item_id}", version=row_version)

    @server.tool(annotations=WRITE)
    async def set_section_enabled(
        scope_id: str, row_version: int, section_key: SectionKey, enabled: bool
    ) -> dict:
        """Show or hide an optional section (allowances, alternates, unit prices...)."""
        return await call(
            "PATCH", f"/scopes/{scope_id}/sections/{section_key}",
            json={"is_enabled": enabled}, version=row_version,
        )

    @server.tool(annotations=WRITE)
    async def set_scope_amounts(
        scope_id: str,
        row_version: int,
        base_bid_amount: str | None = None,
        alternates_amount: str | None = None,
        adjustments_amount: str | None = None,
    ) -> dict:
        """Set the contract recap amounts. Only use figures the user gave you."""
        body = {
            k: v
            for k, v in {
                "base_bid_amount": _money(base_bid_amount, "base_bid_amount"),
                "alternates_amount": _money(alternates_amount, "alternates_amount"),
                "adjustments_amount": _money(adjustments_amount, "adjustments_amount"),
            }.items()
            if v is not None
        }
        if not body:
            raise ToolError("Give at least one amount.")
        return await call("PATCH", f"/scopes/{scope_id}", json=body, version=row_version)

    @server.tool(annotations=WRITE)
    async def issue_scope(scope_id: str, note: str | None = None) -> dict:
        """Freeze the current version as issued. It becomes read-only.

        Confirm with the user first: this is the version that goes to the
        subcontractor.
        """
        return await call("POST", f"/scopes/{scope_id}/issue", json={"note": note} if note else {})

    @server.tool(annotations=WRITE)
    async def revise_scope(scope_id: str) -> dict:
        """Open the next editable version of an issued scope."""
        return await call("POST", f"/scopes/{scope_id}/revise", json={})

    @server.tool(annotations=READ)
    async def export_scope(scope_id: str, format: ExportFormat = "pdf") -> dict:
        """A download link for the exhibit (pdf, docx, html, md or json), valid 15 minutes."""
        return await call("POST", f"/scopes/{scope_id}/export/{format}/link")

    # -- Resource -------------------------------------------------------------

    @server.resource(
        "scopemaker://scopes/{scope_id}.md",
        name="scope-markdown",
        description="A scope exhibit rendered as Markdown, with its clause numbers.",
        mime_type="text/markdown",
    )
    async def scope_markdown(scope_id: str) -> str:
        try:
            return await client.text(f"/scopes/{scope_id}/export/md")
        except ScopeMakerAPIError as exc:
            raise ResourceError(str(exc)) from exc

    # -- Prompts --------------------------------------------------------------

    @server.prompt(title="Build and check a bid package scope")
    def buyout_package(project_name: str, bid_package_number: str) -> str:
        """Generate the scope for one bid package and check it against the project."""
        return (
            f"On project '{project_name}', find bid package {bid_package_number}. "
            "Generate its scope with generate_scope for the package's CSI division, "
            "linked to the project and package. Then run check_coverage on the project. "
            "Report every gap, double-buy and risky exclusion that involves this package, "
            "and propose specific clauses (section, wording) to close each one. "
            "Do not apply any edit until I approve it."
        )

    @server.prompt(title="Level a bid against the scope")
    def level_bids(scope_id: str) -> str:
        """Compare a subcontractor's qualifications with the scope's terms."""
        return (
            f"Read scope {scope_id} with get_scope. I will paste a subcontractor's bid "
            "qualifications next. Compare them line by line with the scope's inclusions, "
            "exclusions and clarifications. List every place the bid adds an exclusion, "
            "drops an inclusion or assumes something the scope does not, with the clause "
            "number each one affects."
        )

    return server


def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"scopemaker-mcp: {exc}", file=sys.stderr)
        sys.exit(2)
    # httpx logs every request at INFO, URLs included. Keep stderr for problems.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server = build_server(ScopeMakerClient(settings))
    server.run("stdio")


if __name__ == "__main__":
    main()
