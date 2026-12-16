"""Host-owned infrastructure supplied to an agent run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from deerflow.config.app_config import AppConfig
    from deerflow.config.database_config import CheckpointChannelMode
    from deerflow.scheduler.runtime import SchedulerRunCapability


@dataclass(frozen=True)
class RunContext:
    """Infrastructure dependencies for a single agent run.

    Groups checkpointer, store, and persistence-related singletons so that
    ``run_agent`` (and any future callers) receive one object instead of a
    growing list of keyword arguments.
    """

    checkpointer: Any
    store: Any | None = field(default=None)
    event_store: Any | None = field(default=None)
    run_events_config: Any | None = field(default=None)
    thread_store: Any | None = field(default=None)
    mcp_task_repo: Any | None = field(default=None)
    approval_store: Any | None = field(default=None)
    app_config: AppConfig | None = field(default=None)
    extensions: Any | None = field(default=None)
    checkpoint_channel_mode: CheckpointChannelMode = "full"
    # Delta snapshot cadence frozen at startup; ``None`` means "not frozen in
    # this process" (embedded/tests) and resolves to the config default.
    checkpoint_snapshot_frequency: int | None = None
    # Called after durable same-thread admission is active and before the first
    # checkpoint read. Failures are isolated from the run outcome.
    on_run_admitted: Any | None = field(default=None)
    on_run_completed: Any | None = field(default=None)
    # The host binds this capability to one run's authenticated reader and references.
    conversation_reader: Any | None = field(default=None)
    agent_runs: Any | None = field(default=None)
    scheduler_capability: SchedulerRunCapability | None = field(default=None)
    agent_mcp_authority: Any | None = field(default=None)
    mcp_browser_user: str | None = None
    # Server-selected occurrence identity. Metadata alone never activates a goal.
    scheduled_task_runtime: Mapping[str, Any] | None = field(default=None)
    # Host-only preflight under durable run ownership; failures reject execution.
    verify_artifacts: Any | None = field(default=None)
