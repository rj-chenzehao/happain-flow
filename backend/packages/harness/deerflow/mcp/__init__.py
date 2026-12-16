"""MCP (Model Context Protocol) integration using langchain-mcp-adapters."""

from importlib import import_module

_EXPORTS = {
    "build_server_params": ".client",
    "build_servers_config": ".client",
    "get_mcp_tools": ".tools",
    "initialize_mcp_tools": ".cache",
    "get_cached_mcp_tools": ".cache",
    "publish_mcp_tools_cache_reset": ".cache",
    "reset_mcp_tools_cache": ".cache",
}
__all__ = list(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value
