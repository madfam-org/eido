"""Read the public Eido gallery contract over local stdio."""

import asyncio
import json
import re

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

PUBLIC_DOCUMENTATION = "https://api.eido.cam/openapi.json"
MAX_DOCUMENTATION_BYTES = 128 * 1024
GALLERY_SCHEMA_PATH = "/api/v1/captures/"
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")


class GalleryContract(BaseModel):
    openapi_version: str
    api_version: str
    minimum_page_size: int
    default_page_size: int
    maximum_page_size: int
    supports_tag_filter: bool


mcp = MCPServer(
    "Eido public gallery contract",
    instructions="Read the documented pagination and tag-filter capabilities.",
)


def project_gallery_contract(document: object) -> GalleryContract:
    """Validate the selected OpenAPI fragment and return scalar metadata."""
    if not isinstance(document, dict):
        raise ValueError("Unexpected documentation shape")

    openapi = document["openapi"]
    api_version = document["info"]["version"]
    listing = document["paths"][GALLERY_SCHEMA_PATH]["get"]
    parameters = listing["parameters"]
    if (
        document["info"]["title"] != "Eido API"
        or not isinstance(openapi, str)
        or VERSION.fullmatch(openapi) is None
        or not isinstance(api_version, str)
        or VERSION.fullmatch(api_version) is None
        or not isinstance(parameters, list)
        or not all(isinstance(parameter, dict) for parameter in parameters)
    ):
        raise ValueError("Unexpected gallery contract")

    query = {
        parameter["name"]: parameter
        for parameter in parameters
        if parameter.get("in") == "query"
    }
    limit = query["limit"]
    schema = limit["schema"]
    minimum = schema["minimum"]
    default = schema["default"]
    maximum = schema["maximum"]
    if (
        limit.get("required", False) is not False
        or schema["type"] != "integer"
        or any(type(size) is not int for size in (minimum, default, maximum))
        or not 1 <= minimum <= default <= maximum <= 1000
    ):
        raise ValueError("Unexpected pagination contract")

    tag = query.get("tag")
    if tag is not None:
        tag_types = {option["type"] for option in tag["schema"]["anyOf"]}
        if tag.get("required", False) is not False or tag_types != {"string", "null"}:
            raise ValueError("Unexpected tag filter contract")

    return GalleryContract(
        openapi_version=openapi,
        api_version=api_version,
        minimum_page_size=minimum,
        default_page_size=default,
        maximum_page_size=maximum,
        supports_tag_filter=tag is not None,
    )


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
async def get_public_gallery_contract() -> GalleryContract:
    """Read the public schema's pagination limits and tag-filter support."""
    body = bytearray()
    try:
        async with asyncio.timeout(10):
            async with httpx.AsyncClient(
                timeout=8.0, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(
                    "GET",
                    PUBLIC_DOCUMENTATION,
                    headers={
                        "accept": "application/json",
                        "accept-encoding": "identity",
                    },
                ) as response:
                    response.raise_for_status()
                    if (
                        response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise ToolError(
                            "Eido documentation uses an unsupported encoding."
                        )
                    async for chunk in response.aiter_raw(chunk_size=8192):
                        if len(body) + len(chunk) > MAX_DOCUMENTATION_BYTES:
                            raise ToolError(
                                "Eido documentation exceeds the size limit."
                            )
                        body.extend(chunk)
    except (httpx.HTTPError, TimeoutError):
        raise ToolError("The public Eido documentation is unavailable.") from None

    try:
        return project_gallery_contract(json.loads(body))
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ToolError(
            "The public Eido gallery contract could not be verified."
        ) from None


def main() -> None:
    """Start the local MCP server."""
    mcp.run(transport="stdio")
