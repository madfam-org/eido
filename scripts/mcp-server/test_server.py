import asyncio

import httpx
import pytest

from eido_gallery_contract_mcp import server


@pytest.fixture
def documentation():
    return {
        "openapi": "3.1.0",
        "info": {"title": "Eido API", "version": "0.1.0"},
        "paths": {
            server.GALLERY_SCHEMA_PATH: {
                "get": {
                    "parameters": [
                        {
                            "in": "query",
                            "name": "limit",
                            "required": False,
                            "schema": {
                                "type": "integer",
                                "minimum": 1,
                                "default": 20,
                                "maximum": 100,
                            },
                        },
                        {
                            "in": "query",
                            "name": "tag",
                            "required": False,
                            "schema": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                        },
                    ],
                    "summary": "Ignored documentation",
                }
            }
        },
    }


def use_mock_http(monkeypatch, handler):
    http_client = httpx.AsyncClient

    def mock_read(request):
        response = handler(request)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=httpx.ByteStream(response.content),
        )

    def mock_client(**options):
        return http_client(transport=httpx.MockTransport(mock_read), **options)

    monkeypatch.setattr(server.httpx, "AsyncClient", mock_client)


def test_get_public_gallery_contract(monkeypatch, documentation):
    def read(request):
        assert request.method == "GET"
        assert str(request.url) == server.PUBLIC_DOCUMENTATION
        assert "authorization" not in request.headers
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, json=documentation)

    use_mock_http(monkeypatch, read)
    result = asyncio.run(server.get_public_gallery_contract())

    assert result.model_dump(mode="json") == {
        "openapi_version": "3.1.0",
        "api_version": "0.1.0",
        "minimum_page_size": 1,
        "default_page_size": 20,
        "maximum_page_size": 100,
        "supports_tag_filter": True,
    }


def test_reports_optional_filter_absence(documentation):
    documentation["paths"][server.GALLERY_SCHEMA_PATH]["get"]["parameters"].pop()
    assert server.project_gallery_contract(documentation).supports_tag_filter is False


@pytest.mark.parametrize(
    "mutation",
    ["wrong publisher", "missing gallery", "impossible bounds", "required tag"],
)
def test_declines_unverified_gallery_contracts(monkeypatch, documentation, mutation):
    if mutation == "wrong publisher":
        documentation["info"]["title"] = "Some other API"
    elif mutation == "missing gallery":
        documentation["paths"].clear()
    else:
        limit, tag = documentation["paths"][server.GALLERY_SCHEMA_PATH]["get"][
            "parameters"
        ]
        if mutation == "impossible bounds":
            limit["schema"]["default"] = 101
        else:
            tag["required"] = True

    use_mock_http(monkeypatch, lambda request: httpx.Response(200, json=documentation))
    with pytest.raises(
        server.ToolError, match="gallery contract could not be verified"
    ):
        asyncio.run(server.get_public_gallery_contract())


@pytest.mark.parametrize("status", [302, 404])
def test_does_not_follow_redirect_or_return_error_body(monkeypatch, status):
    def read(request):
        assert str(request.url) == server.PUBLIC_DOCUMENTATION
        return httpx.Response(
            status,
            headers={"location": "https://example.invalid/schema"},
            text="Raw error detail",
        )

    use_mock_http(monkeypatch, read)
    with pytest.raises(server.ToolError, match="documentation is unavailable"):
        asyncio.run(server.get_public_gallery_contract())


def test_bounds_the_document(monkeypatch):
    use_mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, content=b" " * (server.MAX_DOCUMENTATION_BYTES + 1)
        ),
    )
    with pytest.raises(server.ToolError, match="size limit"):
        asyncio.run(server.get_public_gallery_contract())


def test_rejects_non_identity_response_encoding(monkeypatch):
    use_mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, headers={"content-encoding": "x-unexpected"}, content=b"{}"
        ),
    )
    with pytest.raises(server.ToolError, match="unsupported encoding"):
        asyncio.run(server.get_public_gallery_contract())


def test_rejects_invalid_json(monkeypatch):
    use_mock_http(monkeypatch, lambda request: httpx.Response(200, text="Invalid JSON"))
    with pytest.raises(
        server.ToolError, match="gallery contract could not be verified"
    ):
        asyncio.run(server.get_public_gallery_contract())
