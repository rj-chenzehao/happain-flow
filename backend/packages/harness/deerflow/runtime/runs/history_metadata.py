"""Validation shared by checkpoint metadata readers and writers."""

from typing import Any


def valid_duration_entry(run_id: Any, duration_seconds: Any) -> bool:
    """Check that (run_id, duration_seconds) is a well-formed duration entry."""
    return isinstance(run_id, str) and bool(run_id) and isinstance(duration_seconds, int) and not isinstance(duration_seconds, bool)


RUN_MESSAGE_IDS_METADATA_KEY = "run_message_ids"


def valid_run_message_id_entry(message_id: Any, run_id: Any) -> bool:
    """Check that a persisted legacy message-to-run attribution is well formed."""
    return isinstance(message_id, str) and bool(message_id) and isinstance(run_id, str) and bool(run_id)
