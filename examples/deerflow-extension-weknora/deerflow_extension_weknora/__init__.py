"""Installable WeKnora read-only provider; all evidence goes through core."""

from deerflow_extension_api import extension
from deerflow_extension_api.plugins import BackendAction, PluginContribution

from .provider import WeKnoraProvider

__all__ = ["WeKnoraProvider", "install"]


@extension(api="0.2.7", name="weknora")
def install(registry, config):
    provider = WeKnoraProvider(dict(config))
    if not registry.knowledge_provider("weknora", provider):
        raise RuntimeError("This host does not support knowledge provider registration")
    if provider.settings.managed:
        from .management import NAMESPACE, build_router

        if not registry.plugin(PluginContribution(namespace=NAMESPACE, title="WeKnora settings", enabled=True, backend=(BackendAction("status", _management_status),))):
            raise RuntimeError("Host does not support WeKnora settings admission")
        registry.routers((build_router(provider.managed_store),))


async def _management_status(payload, context):
    if not context.principal.is_admin or context.principal.is_internal:
        raise PermissionError("WeKnora settings require an administrator")
    return {"available": True}
