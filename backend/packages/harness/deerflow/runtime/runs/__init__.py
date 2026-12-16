"""Run lifecycle management for LangGraph Platform API compatibility."""

from .context import RunContext
from .manager import ORPHAN_RECOVERY_STOP_REASON, STARTUP_ORPHAN_RECOVERY_ERROR, CancelOutcome, ConflictError, RollbackRejection, RunIdempotencyKeyMismatch, RunIdempotencyUnsupported, RunManager, RunRecord, UnsupportedStrategyError
from .schemas import DisconnectMode, RunStatus, ThreadOperationKind


def __getattr__(name: str):
    if name == "run_agent":
        from .worker import run_agent

        globals()[name] = run_agent
        return run_agent
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "CancelOutcome",
    "ConflictError",
    "DisconnectMode",
    "ORPHAN_RECOVERY_STOP_REASON",
    "RollbackRejection",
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
]
