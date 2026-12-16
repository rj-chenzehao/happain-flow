"""Pre-tool-call authorization middleware."""

from deerflow.guardrails.builtin import AllowlistProvider
from deerflow.guardrails.provider import GuardrailDecision, GuardrailProvider, GuardrailReason, GuardrailRequest
from deerflow.guardrails.typesafe import TypeSafeGuardrailError, TypeSafeGuardrailProvider

__all__ = [
    "AllowlistProvider",
    "GuardrailDecision",
    "GuardrailMiddleware",
    "GuardrailProvider",
    "GuardrailReason",
    "GuardrailRequest",
    "TypeSafeGuardrailError",
    "TypeSafeGuardrailProvider",
]


def __getattr__(name: str):
    if name == "GuardrailMiddleware":
        from .middleware import GuardrailMiddleware

        globals()[name] = GuardrailMiddleware
        return GuardrailMiddleware
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
