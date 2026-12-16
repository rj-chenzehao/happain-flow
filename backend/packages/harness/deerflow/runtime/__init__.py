"""LangGraph-compatible runtime — runs, streaming, and lifecycle management.

Re-exports the public API of :mod:`~deerflow.runtime.runs` and
:mod:`~deerflow.runtime.stream_bridge` so that consumers can import
directly from ``deerflow.runtime``.
"""

from importlib import import_module

# NOTE: ``RedisStreamBridge`` is intentionally not re-exported — ``redis`` is an
# optional extra and importing it here would load ``redis.asyncio`` in every
# process. Import it from ``deerflow.runtime.stream_bridge.redis`` when needed.
_EXPORTS = {
    ".checkpoint_state": ("CheckpointStateAccessor", "build_state_mutation_graph"),
    ".checkpointer": ("checkpointer_context", "get_checkpointer", "make_checkpointer", "reset_checkpointer"),
    ".runs": (
        "CancelOutcome",
        "ConflictError",
        "DisconnectMode",
        "ORPHAN_RECOVERY_STOP_REASON",
        "RunContext",
        "RunIdempotencyKeyMismatch",
        "RunIdempotencyUnsupported",
        "RunManager",
        "RunRecord",
        "RunStatus",
        "ThreadOperationKind",
        "STARTUP_ORPHAN_RECOVERY_ERROR",
        "UnsupportedStrategyError",
        "run_agent",
    ),
    ".serialization": ("serialize", "serialize_channel_values", "serialize_channel_values_for_api", "serialize_lc_object", "serialize_messages_tuple", "strip_data_url_image_blocks"),
    ".store": ("get_store", "make_store", "reset_store", "store_context"),
    ".stream_bridge": ("END_SENTINEL", "HEARTBEAT_SENTINEL", "MemoryStreamBridge", "StreamBridge", "StreamEvent", "StreamGap", "StreamItem", "StreamProducerLeaseState", "make_stream_bridge"),
}
_EXPORT_MODULES = {name: module for module, names in _EXPORTS.items() for name in names}
__all__ = list(_EXPORT_MODULES)


def __getattr__(name: str):
    module = _EXPORT_MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
