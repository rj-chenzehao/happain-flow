"""Encrypted configuration for the single page-managed WeKnora connection."""

import asyncio
import hmac
import json
import math
import threading
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from deerflow.config.extensions_config import extensions_config_file_lock
from deerflow.config.managed_models import EncryptedSettingsFile
from deerflow.config.runtime_paths import runtime_home
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, field_validator

from .config import native_id
from .upstream import UpstreamError, WeKnoraAPI

Kind = Literal["embedding", "rerank"]


@dataclass(frozen=True)
class Preset:
    label: str
    url: str
    protocol: str
    provider: str


PRESETS = {
    "embedding": {
        "openai": Preset("OpenAI", "https://api.openai.com/v1", "openai-embeddings", "openai"),
        "siliconflow": Preset("SiliconFlow", "https://api.siliconflow.cn/v1", "openai-embeddings", "siliconflow"),
        "dashscope": Preset("Alibaba Cloud DashScope", "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding", "dashscope-embeddings", "aliyun"),
        "custom": Preset("OpenAI-compatible", "", "openai-embeddings", "generic"),
    },
    "rerank": {
        "cohere": Preset("Cohere", "https://api.cohere.com/v2", "cohere-rerank", "cohere"),
        "siliconflow": Preset("SiliconFlow", "https://api.siliconflow.cn/v1", "cohere-rerank", "siliconflow"),
        "dashscope": Preset("Alibaba Cloud DashScope", "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank", "dashscope-rerank", "aliyun"),
        "custom": Preset("Cohere-compatible", "", "cohere-rerank", "generic"),
    },
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def validate_url_or_secret(cls, value):
        if isinstance(value, AnyHttpUrl) and (value.username is not None or value.password is not None or value.query or value.fragment):
            raise ValueError("Invalid URL")
        if isinstance(value, SecretStr):
            raw = value.get_secret_value()
            if not raw or len(raw) > 4096 or not raw.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in raw):
                raise ValueError("Invalid API key")
        return value


class ConnectionInput(Input):
    base_url: AnyHttpUrl
    tenant_id: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    retrieve_key: SecretStr | None = None
    manage_key: SecretStr | None = None


class ModelInput(Input):
    kind: Kind
    provider: str = Field(min_length=1, max_length=30)
    model: str = Field(min_length=1, max_length=200)
    base_url: AnyHttpUrl | None = None
    api_key: SecretStr


class DefaultsInput(Input):
    embedding: str
    rerank: str


class CreateBaseInput(Input):
    name: str = Field(min_length=1, max_length=100)
    request_id: str = Field(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")
    embedding: str | None = None
    rerank: str | None = None


class BaseBindingInput(Input):
    rerank: str | None = None
    embedding: str | None = None
    shared: bool | None = None


class DocumentInput(Input):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=350_000)


_state_lock = threading.Lock()


class ManagedStore(EncryptedSettingsFile):
    def __init__(self):
        super().__init__(runtime_home() / "weknora" / "settings.enc")

    def snapshot(self):
        try:
            return self.read() if self.path.exists() else {"revision": None, "connection": None, "models": {}, "defaults": None, "bases": {}, "pending_bases": {}}
        except Exception:
            raise UpstreamError("settings_unavailable", 503) from None

    def commit(self, state: dict):
        with _state_lock, extensions_config_file_lock(self.path):
            if self.snapshot()["revision"] != state["revision"]:
                raise UpstreamError("settings_changed", 409)
            state["revision"] = uuid4().hex
            self.write(state)


def public_state(state: dict):
    connection = state["connection"]
    return {
        "connection": {"base_url": connection["base_url"], "tenant_id": connection["tenant_id"], "has_retrieve_key": True, "has_manage_key": True} if connection else None,
        "models": [public_model(ident, model) for ident, model in state["models"].items()],
        "defaults": state["defaults"],
    }


def public_model(ident: str, model: dict):
    return {"id": ident, **{name: model[name] for name in ("kind", "provider", "model", "base_url", "dimension")}}


def connection_from(body: ConnectionInput, current: dict | None):
    base_url = str(body.base_url).rstrip("/")
    if current and (current["base_url"], current["tenant_id"]) != (base_url, body.tenant_id):
        current = None
    credentials = {}
    for field in ("retrieve_key", "manage_key"):
        supplied = getattr(body, field)
        credentials[field] = supplied.get_secret_value() if supplied else (current or {}).get(field)
    if not all(credentials.values()):
        raise UpstreamError("connection_keys_required", 422)
    if credentials["retrieve_key"] == credentials["manage_key"]:
        raise UpstreamError("separate_keys_required", 422)
    return {"base_url": base_url, "tenant_id": body.tenant_id, **credentials}


def model_from(body: ModelInput):
    preset = PRESETS[body.kind].get(body.provider)
    if preset is None or (not body.base_url and not preset.url):
        raise UpstreamError("model_configuration", 422)
    return {
        "kind": body.kind,
        "provider": body.provider,
        "model": body.model,
        "base_url": str(body.base_url or preset.url).rstrip("/"),
        "api_key": body.api_key.get_secret_value(),
    }


def model_test_payload(row):
    preset = PRESETS[row["kind"]][row["provider"]]
    return {
        "modelName": row["model"],
        "baseUrl": row["base_url"],
        "apiKey": row["api_key"],
        "provider": preset.provider,
        "source": "remote",
        "spec": {"api": preset.protocol},
    }


async def verify_model(api: WeKnoraAPI, row: dict):
    embedding = row["kind"] == "embedding"
    path = "/initialization/embedding/test" if embedding else "/initialization/rerank/check"
    stage = "embedding_test" if embedding else "rerank_test"
    response = await api.request("POST", path, stage=stage, json=model_test_payload(row))
    if not isinstance(response, dict) or response.get("available") is not True:
        raise UpstreamError(stage)
    dimension = response.get("dimension") if embedding else None
    if embedding and (type(dimension) is not int or dimension <= 0):
        raise UpstreamError(stage)
    return dimension


async def verify_saved_reranker(api: WeKnoraAPI, remote_id: str):
    candidates = ["Cedar is an evergreen tree.", "The Pacific Ocean is large."]
    response = await api.request(
        "POST",
        f"/models/{remote_id}/debug",
        stage="rerank_scores",
        data={"input": "What is a cedar?", "documents": json.dumps(candidates)},
    )
    results = response.get("raw_response") if isinstance(response, dict) and response.get("ok") is True else None
    if not isinstance(results, list) or not results:
        raise UpstreamError("rerank_scores")
    indexes = set()
    for result in results:
        if not isinstance(result, dict):
            raise UpstreamError("rerank_scores")
        index, score = result.get("index"), result.get("relevance_score")
        if type(index) is not int or not 0 <= index < len(candidates) or index in indexes or type(score) not in {int, float} or not math.isfinite(score):
            raise UpstreamError("rerank_scores")
        indexes.add(index)


async def model_remote_id(api: WeKnoraAPI, ident: str, row: dict):
    model_type = "Embedding" if row["kind"] == "embedding" else "Rerank"
    display = f"Happain Flow {ident}"
    preset = PRESETS[row["kind"]][row["provider"]]
    parameters = {
        "base_url": row["base_url"],
        "api_key": row["api_key"],
        "provider": preset.provider,
        "spec": {"api": preset.protocol},
    }
    if row["dimension"] is not None:
        parameters["embedding_parameters"] = {"dimension": row["dimension"]}

    def matching_id(rows):
        matches = [item for item in rows if item.get("display_name") == display]
        if len(matches) > 1 or (matches and (matches[0].get("name"), matches[0].get("type")) != (row["model"], model_type)):
            raise UpstreamError("model_sync_conflict", 409)
        return native_id(matches[0]["id"]) if matches else None

    rows = await api.request("GET", "/models", stage="model_lookup")
    remote_id = matching_id(rows or [])
    if remote_id is None:
        await api.request(
            "POST",
            "/models",
            stage="model_create",
            json={
                "name": row["model"],
                "display_name": display,
                "type": model_type,
                "source": "remote",
                "parameters": parameters,
            },
        )
        rows = await api.request("GET", "/models", stage="model_readback")
        remote_id = matching_id(rows or [])
    if remote_id is None:
        raise UpstreamError("model_readback")
    return remote_id


def selected_model(state: dict, ident: str, kind: Kind):
    row = state["models"].get(ident)
    if not row or row["kind"] != kind:
        raise UpstreamError("model_selection", 422)
    return row


def stable_model_id(state: dict, row: dict):
    connection = state["connection"]
    payload = json.dumps([connection["base_url"], connection["tenant_id"], row], sort_keys=True).encode()
    # The marker is visible in WeKnora. Key the digest to prevent testing
    # guesses of a provider key against the visible marker.
    return hmac.new(state["identity_key"].encode(), payload, sha256).hexdigest()[:32]


async def load_state(store: ManagedStore):
    return await asyncio.to_thread(store.snapshot)
