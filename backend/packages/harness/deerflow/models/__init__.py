__all__ = ["create_chat_model"]


def __getattr__(name: str):
    if name == "create_chat_model":
        from .factory import create_chat_model

        globals()[name] = create_chat_model
        return create_chat_model
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
