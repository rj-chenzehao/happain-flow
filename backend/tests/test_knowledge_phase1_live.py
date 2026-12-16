"""Opt-in LightRAG checks using existing indexed graph data.

No ingestion or resource mutations. Credentials are supplied by environment;
fixtures must contain attributable graph evidence.
"""

import json
import os
from pathlib import Path

import pytest

pytestmark = [pytest.mark.live, pytest.mark.asyncio]


def _required(*names):
    if os.getenv("DEER_FLOW_RUN_LIVE_TESTS") != "1":
        pytest.skip("live knowledge checks are opt-in")
    if any(not os.getenv(name) for name in names):
        pytest.fail("Set all documented live provider environment variables")
    return {name: os.environ[name] for name in names}


def _evidence(result):
    from deerflow.knowledge import format_result, sources_from_messages
    from deerflow.knowledge.sources import forward_sources, prune_sources

    content, artifact = format_result(result)
    message = json.loads(json.dumps({"type": "tool", "content": content, "artifact": artifact}))
    sources = sources_from_messages([message])
    assert sources, "Live fixture must return attributable evidence"
    for source in sources:
        assert source.page is None and source.url is None
        assert any(hit.source and source.title == hit.source.title and source.excerpt.rstrip("…") in hit.content for hit in result.hits)
    forwarded, envelope = forward_sources(content, [source.model_dump(mode="json") for source in sources])
    assert sources_from_messages([{"type": "tool", "content": forwarded, "artifact": envelope}]) == sources
    assert prune_sources("removed", artifact)[1]["knowledge_sources"] == []
    return sources


async def test_lightrag_live_relation_evidence(monkeypatch):
    env = _required("LIGHTRAG_BASE_URL", "LIGHTRAG_API_KEY", "LIGHTRAG_RELATION_QUERY")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "examples/deerflow-extension-lightrag"))
    from deerflow_extension_lightrag import LightRAGProvider

    from deerflow.knowledge import KnowledgeRequestContext

    provider = LightRAGProvider({"base_url": env["LIGHTRAG_BASE_URL"], "api_key_env": "LIGHTRAG_API_KEY", "user_ids": ["live-probe"], "timeout": 120})
    result = await provider.relations_search(env["LIGHTRAG_RELATION_QUERY"], context=KnowledgeRequestContext("live-probe", "researcher"))
    assert any("Upstream relation (one edge):" in hit.content for hit in result.hits), "Live fixture must have actual relations"
    assert all(source.provider == "lightrag" for source in _evidence(result))
    for scope in ({"version": 1, "mode": "disabled"}, {"version": 1, "mode": "selected", "dataset_ids": ["unsupported"]}):
        with pytest.raises(ValueError):
            await provider.relations_search(env["LIGHTRAG_RELATION_QUERY"], context=KnowledgeRequestContext("live-probe", "researcher", scope))
    with pytest.raises(PermissionError):
        await provider.relations_search(env["LIGHTRAG_RELATION_QUERY"], context=KnowledgeRequestContext("unbound", "researcher"))
