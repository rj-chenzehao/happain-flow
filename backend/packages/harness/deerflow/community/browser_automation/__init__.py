from .session import (
    BrowserLiveViewerError,
    BrowserSession,
    BrowserSessionCapacityError,
    BrowserSessionManager,
    BrowserTab,
    PageSnapshot,
    SnapshotElement,
    browser_multi_worker_error,
    get_browser_session_manager,
    redact_browser_url,
    reset_browser_session_manager,
)

_TOOL_EXPORTS = {
    "browser_back_tool",
    "browser_click_tool",
    "browser_close_tool",
    "browser_get_text_tool",
    "browser_navigate_tool",
    "browser_screenshot_tool",
    "browser_snapshot_tool",
    "browser_type_tool",
    "navigate_and_capture",
    "resolve_browser_egress",
    "validate_browser_url",
}


def __getattr__(name: str):
    if name in _TOOL_EXPORTS:
        from . import tools

        value = getattr(tools, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "BrowserSession",
    "BrowserSessionCapacityError",
    "BrowserSessionManager",
    "BrowserTab",
    "BrowserLiveViewerError",
    "PageSnapshot",
    "SnapshotElement",
    "browser_multi_worker_error",
    "browser_back_tool",
    "browser_click_tool",
    "browser_close_tool",
    "browser_get_text_tool",
    "browser_navigate_tool",
    "browser_screenshot_tool",
    "browser_snapshot_tool",
    "browser_type_tool",
    "get_browser_session_manager",
    "navigate_and_capture",
    "redact_browser_url",
    "reset_browser_session_manager",
    "resolve_browser_egress",
    "validate_browser_url",
]
