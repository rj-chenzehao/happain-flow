"""Offline management contract and upstream authorization regressions."""

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from deerflow_extension_api.auth import ExtensionPrincipal

pytestmark = pytest.mark.bundled_extension


@pytest.fixture
def management(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / "examples/deerflow-extension-knowledge-management"))
    from deerflow_extension_knowledge_management.contracts import Capabilities, ProcessingResult

    calls = []
    state = {"error": None}

    def result(context, connection, base, operation, **payload):
        assert context.principal.user_id == "alice"
        assert context.principal.is_admin
        assert (connection, base) == ("local", "kb-1")
        calls.append((operation, payload))
        if state["error"] is not None:
            raise state["error"]
        return ProcessingResult(provider="fixture", connection_id=connection, dataset_id="ds-test", document_id="doc-1", state="queued", provider_state="pending", searchable=False)

    class ManagementProvider:
        async def ingest(self, context, connection, base, body):
            return result(context, connection, base, "ingest", body=body)

        async def upload(self, context, connection, base, filename, content, options):
            return result(context, connection, base, "upload", filename=filename, content=content, options=options)

        async def status(self, context, connection, base, document):
            return result(context, connection, base, "status", document=document)

        async def process(self, context, connection, base, document, action, options):
            return result(context, connection, base, action, document=document, options=options)

        async def capabilities(self, context, connection, base):
            result(context, connection, base, "capabilities")
            return Capabilities(operations=frozenset({"capabilities", "status", "upload", "manual"}), processing_options=frozenset(), pipeline={})

    return ManagementProvider(), calls, state


@pytest.mark.parametrize("payload", [{"chunk_size": 200}, {"chunk_overlap": 50}, {"chunk_size": 100, "chunk_overlap": 100}, {"graph_enabled": "true"}, {"parser_api_key": "secret"}, {"wiki_enabled": True}])
def test_processing_rejects_unsupported_or_invalid_options(management, payload):
    from deerflow_extension_knowledge_management.contracts import ProcessingOptions

    with pytest.raises(ValueError):
        ProcessingOptions.model_validate(payload)


@pytest.fixture
def api(management):
    from deerflow_extension_api.auth import EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY, EXTENSION_PRINCIPAL_RESOLVER_KEY
    from deerflow_extension_knowledge_management.router import build_router
    from fastapi import FastAPI

    provider, calls, state = management
    app = FastAPI()
    principal = {"value": ExtensionPrincipal("alice", is_admin=True), "allowed": True}
    setattr(app.state, EXTENSION_PRINCIPAL_RESOLVER_KEY, lambda request: principal["value"])

    async def authorize(request, namespace, scope):
        assert namespace == "knowledge-management"
        assert scope == ("read" if request.method == "GET" else "write")
        return principal["allowed"]

    setattr(app.state, EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY, authorize)
    app.include_router(build_router(provider))
    return app, principal, calls, state


API_BASE = "/api/extensions/knowledge-management/connections/local/bases/kb-1"


@pytest.mark.asyncio
async def test_router_enforces_host_policy_and_ignores_no_client_identity(api):
    app, principal, calls, _ = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        principal["allowed"] = False
        response = await client.post(API_BASE + "/documents", json={"kind": "manual", "title": "Guide", "content": "Text"})
        assert response.status_code == 403 and not calls
        principal["allowed"] = True
        response = await client.post(API_BASE + "/documents", json={"kind": "manual", "title": "Guide", "content": "Text", "user_id": "admin"})
        assert response.status_code == 422 and not calls
        response = await client.post(API_BASE + "/documents", json={"kind": "manual", "title": "Guide", "content": "Text"})
        assert response.status_code == 202 and response.json()["state"] == "queued"


@pytest.mark.asyncio
async def test_router_upload_is_bounded_and_errors_are_sanitized(api, monkeypatch):
    import deerflow_extension_knowledge_management.router as router

    app, _, calls, state = api
    monkeypatch.setattr(router, "MAX_UPLOAD_BYTES", 8)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(API_BASE + "/files?filename=guide.txt", content=b"123456789", headers={"content-type": "application/octet-stream"})
        assert response.status_code == 413 and not calls
        state["error"] = RuntimeError("synthetic-secret")
        response = await client.get(API_BASE + "/documents/doc-1")
        assert response.status_code == 502
        assert "synthetic-secret" not in response.text
        assert len(calls) == 1


@pytest.mark.parametrize(
    "content_type",
    [
        "Application/Octet-Stream; charset=binary",
        "application/octet-stream ; charset=binary",
        "APPLICATION/OCTET-STREAM",
    ],
    ids=["mixed-case-with-parameter", "space-before-parameter", "uppercase"],
)
@pytest.mark.asyncio
async def test_router_upload_accepts_normalized_media_type(api, content_type):
    app, _, calls, _ = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            API_BASE + "/files?filename=guide.txt",
            content=b"knowledge",
            headers={"content-type": content_type},
        )

    assert response.status_code == 202
    assert calls[-1][0] == "upload"
    assert calls[-1][1]["content"] == b"knowledge"


@pytest.mark.asyncio
async def test_router_fails_closed_without_host_resolver(api):
    from deerflow_extension_api.auth import EXTENSION_PRINCIPAL_RESOLVER_KEY

    app, _, calls, _ = api
    delattr(app.state, EXTENSION_PRINCIPAL_RESOLVER_KEY)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(API_BASE + "/capabilities")
        assert response.status_code == 403 and not calls


def test_install_is_opt_in_and_registers_generic_extension_points(management, monkeypatch):
    from deerflow_extension_knowledge_management import install

    class Registry:
        def __init__(self):
            self.plugins = []
            self.routes = []

        def plugin(self, value):
            self.plugins.append(value)
            return True

        def routers(self, value):
            self.routes.extend(value)

    registry = Registry()
    install(registry, {})
    assert registry.plugins == registry.routes == []
    with pytest.raises(ValueError, match="Set provider_factory"):
        install(registry, {"enabled": True})
    assert registry.plugins == registry.routes == []
    install(registry, {"enabled": True, "routes_enabled": False})
    assert registry.plugins[0].namespace == "knowledge-management"
    assert not registry.routes

    provider, _, _ = management

    def import_provider(module):
        assert module == "trusted_provider"
        return SimpleNamespace(factory=lambda config: provider)

    monkeypatch.setattr("deerflow_extension_knowledge_management.import_module", import_provider)
    install(registry, {"enabled": True, "provider_factory": "trusted_provider:factory"})
    assert registry.plugins[0].namespace == "knowledge-management"
    assert len(registry.routes) == 1


@pytest.mark.asyncio
async def test_generic_router_supports_alternate_provider(api):
    from deerflow_extension_api.auth import EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY, EXTENSION_PRINCIPAL_RESOLVER_KEY
    from deerflow_extension_knowledge_management.contracts import Capabilities
    from deerflow_extension_knowledge_management.router import build_router
    from fastapi import FastAPI

    class SearchOnly:
        async def capabilities(self, context, connection, base):
            assert context.principal.user_id == "alice"
            return Capabilities(operations=frozenset({"capabilities"}), processing_options=frozenset(), pipeline={"parse": "unsupported"})

        async def ingest(self, *args):
            raise NotImplementedError

    original, _, _, _ = api
    app = FastAPI()
    for key in (EXTENSION_PRINCIPAL_RESOLVER_KEY, EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY):
        setattr(app.state, key, getattr(original.state, key))
    app.include_router(build_router(SearchOnly()))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(API_BASE + "/capabilities")
        assert response.status_code == 200 and response.json()["operations"] == ["capabilities"]
        response = await client.post(API_BASE + "/documents", json={"kind": "manual", "title": "Guide", "content": "Text"})
        assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("error,expected", [(PermissionError, 403), (FileNotFoundError, 404), (FileExistsError, 409), (NotImplementedError, 422), (RuntimeError, 502)])
async def test_http_provider_failures_do_not_retry(api, error, expected):
    app, _, calls, state = api
    state["error"] = error("synthetic-secret")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(API_BASE + "/documents", json={"kind": "manual", "title": "Guide", "content": "Text"})
        assert response.status_code == expected and len(calls) == 1
        assert "synthetic-secret" not in response.text


@pytest.mark.asyncio
async def test_json_size_limit_precedes_provider_calls(api):
    app, _, calls, _ = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(API_BASE + "/documents", content=b" " * (2 * 1024 * 1024 + 1), headers={"content-type": "application/json"})
        assert response.status_code == 413 and not calls


@pytest.mark.parametrize(
    "payload",
    [{"kind": "url", "url": "https://user:password@example.com"}, {"kind": "manual", "title": "Guide", "content": " "}, {"kind": "url", "url": "file:///etc/passwd"}, {"kind": "url", "url": "https://example.com", "content": "unexpected"}],
)
def test_ingest_contract_rejects_unsafe_or_ambiguous_payloads(management, payload):
    from deerflow_extension_knowledge_management.contracts import IngestRequest

    with pytest.raises(ValueError):
        IngestRequest.model_validate(payload)


@pytest.mark.asyncio
async def test_custom_provider_exception_text_is_not_logged(management, caplog):
    from deerflow_extension_knowledge_management.router import _invoke
    from fastapi import HTTPException

    async def fail():
        raise RuntimeError("synthetic-secret private document")

    with caplog.at_level("WARNING"), pytest.raises(HTTPException):
        await _invoke(fail())
    assert "RuntimeError" in caplog.text
    assert "synthetic-secret" not in caplog.text and "private document" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.asyncio
async def test_unavailable_credential_returns_sanitized_service_failure(api, caplog):
    from deerflow_extension_knowledge_management.contracts import ManagementCredentialUnavailable

    app, _, calls, state = api
    state["error"] = ManagementCredentialUnavailable("synthetic-secret")
    with caplog.at_level("WARNING"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(API_BASE + "/capabilities")
    assert response.status_code == 503
    assert response.json()["detail"] == "Management credential is not configured"
    assert len(calls) == 1
    assert "ManagementCredentialUnavailable" in caplog.text
    assert "synthetic-secret" not in response.text + caplog.text


@pytest.mark.asyncio
async def test_declared_optional_operations_fail_closed(management):
    from deerflow_extension_knowledge_management.contracts import ManagementContext, ManagementProvider, ProcessingOptions

    class CatalogOnly(ManagementProvider):
        pass

    with pytest.raises(NotImplementedError):
        await CatalogOnly().upload(ManagementContext(ExtensionPrincipal("alice", is_admin=True)), "connection", "base", "file.txt", b"text", ProcessingOptions())
