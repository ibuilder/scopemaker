"""The MCP server, driven end to end against the real Flask app.

Each tool call goes MCP server -> httpx -> this app's test client, so the
tests exercise the same API, tenancy and token scopes a real install uses.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

pytest.importorskip("mcp")
httpx = pytest.importorskip("httpx")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from scopemaker_mcp.client import (  # noqa: E402
    ConfigError,
    ScopeMakerAPIError,
    ScopeMakerClient,
    Settings,
)
from scopemaker_mcp.server import build_server  # noqa: E402

from scopemaker.models import ApiToken  # noqa: E402


def _bridge(flask_client):
    """An httpx transport that answers from the Flask test client."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        response = flask_client.open(
            path,
            method=request.method,
            headers=dict(request.headers),
            data=request.content or None,
        )
        return httpx.Response(
            response.status_code,
            headers=dict(response.headers),
            content=response.get_data(),
        )

    return httpx.MockTransport(handler)


def _token(db, user, organization, scopes: str) -> str:
    record, raw = ApiToken.issue(
        user=user, organization_id=organization.id, name=f"mcp-{scopes}", scopes=scopes
    )
    db.session.add(record)
    db.session.commit()
    return raw


@pytest.fixture()
def server(client, db, user, organization):
    token = _token(db, user, organization, "read write")
    settings = Settings(url="http://testserver", token=token)
    api = ScopeMakerClient(settings, transport=_bridge(client))
    return build_server(api)


@pytest.fixture()
def readonly_server(client, db, user, organization):
    token = _token(db, user, organization, "read")
    settings = Settings(url="http://testserver", token=token)
    api = ScopeMakerClient(settings, transport=_bridge(client))
    return build_server(api)


def call(server, tool: str, **arguments: Any) -> Any:
    """Call a tool and return its structured result (or parsed text)."""
    result = asyncio.run(server.call_tool(tool, arguments))
    if getattr(result, "is_error", False):
        raise ToolError(result.content[0].text)
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured.get("result", structured)
    return json.loads(result.content[0].text)


def section(outline, key):
    return next(s for s in outline["sections"] if s["key"] == key)


def test_lists_every_planned_tool(server):
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {
        "list_divisions", "search_clauses", "list_spec_sections", "list_projects",
        "create_project", "list_bid_packages", "create_bid_package", "check_coverage",
        "list_scopes", "generate_scope", "get_scope", "add_scope_item", "edit_scope_item",
        "delete_scope_item", "set_section_enabled", "set_scope_amounts", "issue_scope",
        "revise_scope", "export_scope",
    }


def test_read_tools_are_marked_read_only_and_delete_destructive(server):
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert tools["get_scope"].annotations.read_only_hint is True
    assert tools["check_coverage"].annotations.read_only_hint is True
    assert tools["add_scope_item"].annotations.read_only_hint is False
    assert tools["delete_scope_item"].annotations.destructive_hint is True


def test_full_buyout_flow(server):
    """The Phase 1 acceptance flow from docs/mcp-and-adapters-spec.md."""
    project = call(server, "create_project", name="Demo Tower", city="Queens", state="NY")
    project_id = project["project"]["id"]
    package = call(
        server, "create_bid_package", project_id=project_id, number="BP-21A",
        name="Fire Protection", division_code="21", base_bid_amount="1,425,000",
    )
    outline = call(
        server, "generate_scope", division_code="21", project_id=project_id,
        bid_package_id=package["bid_package"]["id"],
    )
    scope_id = outline["scope"]["id"]
    version = outline["row_version"]
    assert section(outline, "inclusions")["items"]

    coverage = call(server, "check_coverage", project_id=project_id)
    assert isinstance(coverage, dict)

    added = call(
        server, "add_scope_item", scope_id=scope_id, row_version=version,
        section_key="inclusions",
        text="Firestop all sprinkler penetrations through rated assemblies",
    )
    new_version = added["row_version"]
    assert new_version > version

    with pytest.raises(ToolError) as stale:
        call(
            server, "add_scope_item", scope_id=scope_id, row_version=version,
            section_key="inclusions", text="Written from a stale read",
        )
    assert "conflict" in str(stale.value) and "get_scope" in str(stale.value)

    current = call(server, "get_scope", scope_id=scope_id)
    texts = [i["text"] for i in section(current, "inclusions")["items"]]
    assert "Firestop all sprinkler penetrations through rated assemblies" in texts
    assert "Written from a stale read" not in texts

    link = call(server, "export_scope", scope_id=scope_id, format="md")
    assert link["url"].startswith("http") and link["expires_in"] == 900


def test_edit_move_and_delete(server):
    outline = call(server, "generate_scope", division_code="26")
    scope_id, version = outline["scope"]["id"], outline["row_version"]
    a, b = section(outline, "inclusions")["items"][:2]

    moved = call(
        server, "edit_scope_item", scope_id=scope_id, row_version=version,
        item_id=b["id"], parent_id=a["id"], text="Now nested",
    )
    current = call(server, "get_scope", scope_id=scope_id)
    parent = next(i for i in section(current, "inclusions")["items"] if i["id"] == a["id"])
    assert parent["children"][-1]["text"] == "Now nested"

    back = call(
        server, "edit_scope_item", scope_id=scope_id, row_version=moved["row_version"],
        item_id=b["id"], move_to_top_level=True, index=0,
    )
    current = call(server, "get_scope", scope_id=scope_id)
    assert section(current, "inclusions")["items"][0]["id"] == b["id"]

    call(
        server, "delete_scope_item", scope_id=scope_id, row_version=back["row_version"],
        item_id=b["id"],
    )
    current = call(server, "get_scope", scope_id=scope_id)
    assert b["id"] not in [i["id"] for i in section(current, "inclusions")["items"]]


def test_edit_argument_checks(server):
    outline = call(server, "generate_scope", division_code="26")
    item = section(outline, "inclusions")["items"][0]
    with pytest.raises(ToolError, match="Nothing to change"):
        call(server, "edit_scope_item", scope_id=outline["scope"]["id"],
             row_version=outline["row_version"], item_id=item["id"])
    with pytest.raises(ToolError, match="not both"):
        call(server, "edit_scope_item", scope_id=outline["scope"]["id"],
             row_version=outline["row_version"], item_id=item["id"],
             parent_id="x", move_to_top_level=True)


def test_amounts_sections_issue_and_revise(server):
    outline = call(server, "generate_scope", division_code="09")
    scope_id = outline["scope"]["id"]
    with pytest.raises(ToolError, match="must be a number"):
        call(server, "set_scope_amounts", scope_id=scope_id,
             row_version=outline["row_version"], base_bid_amount="lots")
    amounts = call(server, "set_scope_amounts", scope_id=scope_id,
                   row_version=outline["row_version"], base_bid_amount="$250,000.50")
    toggled = call(server, "set_section_enabled", scope_id=scope_id,
                   row_version=amounts["scope"]["row_version"], section_key="allowances",
                   enabled=True)
    assert toggled["section"]["is_enabled"] is True

    call(server, "issue_scope", scope_id=scope_id, note="Issued for buyout")
    locked = call(server, "get_scope", scope_id=scope_id)
    with pytest.raises(ToolError, match="revise_scope"):
        call(server, "add_scope_item", scope_id=scope_id, row_version=locked["row_version"],
             section_key="inclusions", text="too late")
    call(server, "revise_scope", scope_id=scope_id)
    assert call(server, "get_scope", scope_id=scope_id)["is_locked"] is False


def test_search_tools_clip_results(server):
    result = call(server, "search_clauses", division="21", limit=3)
    assert len(result["clauses"]) <= 3
    assert result["truncated"] is (result["count"] > 3)
    sections = call(server, "list_spec_sections", query="firestopping")
    assert sections["count"] >= 1


def test_read_only_token_cannot_write(readonly_server):
    with pytest.raises(ToolError, match="read-only"):
        call(readonly_server, "create_project", name="Nope")


def test_markdown_resource(server):
    outline = call(server, "generate_scope", division_code="21")
    contents = asyncio.run(
        server.read_resource(f"scopemaker://scopes/{outline['scope']['id']}.md")
    )
    text = "".join(getattr(c, "content", "") or getattr(c, "text", "") for c in contents)
    assert "Scope" in text


def test_prompts_render(server):
    prompts = {p.name for p in asyncio.run(server.list_prompts())}
    assert prompts == {"buyout_package", "level_bids"}


# -- Client and settings -----------------------------------------------------

def test_settings_require_token(monkeypatch):
    monkeypatch.delenv("SCOPEMAKER_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="SCOPEMAKER_TOKEN"):
        Settings.from_env()


def test_settings_validate_url_and_timeout(monkeypatch):
    monkeypatch.setenv("SCOPEMAKER_TOKEN", "smk_x")
    monkeypatch.setenv("SCOPEMAKER_URL", "ftp://nope")
    with pytest.raises(ConfigError, match="http"):
        Settings.from_env()
    monkeypatch.setenv("SCOPEMAKER_URL", "https://scope.example.com/")
    monkeypatch.setenv("SCOPEMAKER_TIMEOUT", "soon")
    with pytest.raises(ConfigError, match="TIMEOUT"):
        Settings.from_env()
    monkeypatch.setenv("SCOPEMAKER_TIMEOUT", "5")
    settings = Settings.from_env()
    assert settings.url == "https://scope.example.com" and settings.timeout == 5.0


def test_client_reports_unreachable_server():
    def boom(request):
        raise httpx.ConnectError("refused", request=request)

    api = ScopeMakerClient(
        Settings(url="http://nowhere", token="smk_x"), transport=httpx.MockTransport(boom)
    )
    with pytest.raises(ScopeMakerAPIError) as exc:
        asyncio.run(api.request("GET", "/me"))
    assert exc.value.code == "unreachable"


def test_client_handles_non_json_errors():
    api = ScopeMakerClient(
        Settings(url="http://x", token="smk_x"),
        transport=httpx.MockTransport(lambda r: httpx.Response(502, text="Bad gateway")),
    )
    with pytest.raises(ScopeMakerAPIError) as exc:
        asyncio.run(api.request("GET", "/me"))
    assert exc.value.status == 502 and exc.value.code == "http_error"
