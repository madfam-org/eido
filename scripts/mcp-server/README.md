# Eido gallery contract MCP

This local stdio server provides one argument-free tool, get_public_gallery_contract.
It returns the published API and OpenAPI versions, the gallery page-size bounds
and default, and whether the schema declares an optional tag filter. Its sole
upstream request is an anonymous read of the
[public Eido OpenAPI document](https://api.eido.cam/openapi.json).

The tool describes the gallery interface. Gallery records, uploads, and
authenticated capture workflows retain their own Eido routes and controls.

Run from the repository root with Python 3.11 or later and
[uv](https://docs.astral.sh/uv/).

    uv run --locked --project scripts/mcp-server eido-gallery-contract-mcp

Use the absolute project path when your MCP client starts elsewhere.
Run the fixtures and build a wheel from the repository root.

    uv run --locked --project scripts/mcp-server python -m pytest -q scripts/mcp-server
    uv build --wheel scripts/mcp-server
