"""Administrator-managed OpenMotion launcher and scoped native MCP calls."""

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path

from fastapi import HTTPException

from deerflow.capabilities.runtime import ambiguous_installation_ids, installation_id
from deerflow.config.extensions_config import get_extensions_config
from deerflow.mcp.client import build_server_params
from deerflow.mcp.session_pool import call_pooled_session_tool, get_session_pool, normalized_connection_fingerprint
from deerflow.mcp_scope import mcp_session_scope_key

PLUGIN_ID = "openmotion"
TOOLS = frozenset({"openmotion_get_project", "openmotion_create_project", "openmotion_edit_project", "openmotion_list_versions"})


def launcher() -> dict:
    node = os.getenv("HAPPAIN_OPENMOTION_NODE") or shutil.which("node")
    script = os.getenv("HAPPAIN_OPENMOTION_LAUNCHER") or str(Path.home() / "AppData/Local/openmotion/run-mcp.mjs")
    if not node or not Path(node).is_file() or not Path(script).is_absolute() or not Path(script).is_file():
        raise HTTPException(503, "openmotion_launcher_missing")
    return {"type": "stdio", "command": str(Path(node).resolve()), "args": [str(Path(script).resolve())], "operator_only_tools": True}


def is_managed_definition(server) -> bool:
    """The browser may only persist the exact operator-owned launch tuple."""
    extra = server.model_extra or {}
    capability = extra.get("capability") or {}
    if not isinstance(capability, dict) or capability.get("plugin_id") != PLUGIN_ID:
        return False
    expected = launcher()
    if (
        server.type != "stdio"
        or server.command != expected["command"]
        or server.args != expected["args"]
        or not getattr(server, "operator_only_tools", False)
        or any(getattr(server, field, None) for field in ("cwd", "env", "oauth", "user_auth", "headers", "url", "user_oauth", "agent_auth", "headers_from_context", "task_toolsets"))
    ):
        raise HTTPException(422, "openmotion_invalid_managed_connection")
    return True


def installations() -> dict:
    config = get_extensions_config()
    servers = config.mcp_servers
    raw = {name: server.model_dump() for name, server in servers.items()}
    ambiguous = ambiguous_installation_ids(raw)
    return {
        installation_id(name, definition): (name, servers[name])
        for name, definition in raw.items()
        if isinstance(definition.get("capability"), dict) and definition["capability"].get("plugin_id") == PLUGIN_ID and installation_id(name, definition) not in ambiguous
    }


async def available_installation() -> str:
    enabled = [key for key, (_, server) in (await asyncio.to_thread(installations)).items() if server.enabled]
    if len(enabled) != 1:
        raise HTTPException(409, "openmotion_enable_one_installation")
    return enabled[0]


def _connection(key: str):
    record = installations().get(key)
    if not record or not record[1].enabled:
        raise HTTPException(409, "openmotion_connection_disabled")
    name, server = record
    expected = launcher()
    if not server.operator_only_tools or build_server_params(name, server) != {"transport": "stdio", "command": expected["command"], "args": expected["args"]}:
        raise HTTPException(409, "openmotion_connection_changed")
    return name, build_server_params(name, server)


async def invoke(key: str, owner: str, project: str, tool: str, arguments: dict, *, verify: bool = False, expected_workspace: str | None = None) -> dict:
    if tool not in TOOLS:
        raise HTTPException(422, "openmotion_tool_not_allowed")
    name, connection = await asyncio.to_thread(_connection, key)
    pool = get_session_pool()
    scope = mcp_session_scope_key(user_id=owner, thread_id=project)
    binding = pool.ensure_binding(name, normalized_connection_fingerprint(connection), domain="deployment")
    try:
        async with asyncio.timeout(90):
            session = await pool.get_session(name, scope, connection, binding=binding)
            if verify:
                cursor = None
                found = set()
                while True:
                    page = await session.list_tools(cursor=cursor)
                    found.update(item.name for item in page.tools)
                    cursor = page.nextCursor
                    if not cursor or TOOLS <= found:
                        break
                if not TOOLS <= found:
                    raise HTTPException(503, "openmotion_required_tools_missing")

            async def call(method, payload):
                result = await call_pooled_session_tool(session, pool, server_name=name, scope_key=scope, tool_name=method, arguments=payload, call_kwargs={})
                if result.isError:
                    raise HTTPException(502, "openmotion_tool_failed")
                data = result.structuredContent
                if data is None:
                    data = json.loads(next(item.text for item in result.content if item.type == "text"))
                if not isinstance(data, dict):
                    raise ValueError("Invalid MCP result")
                return data

            if expected_workspace and workspace_id(await call("openmotion_get_project", {})) != expected_workspace:
                raise HTTPException(409, "openmotion_workspace_changed")
            return await call(tool, arguments)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "openmotion_workspace_unavailable") from exc


def workspace_id(data: dict) -> str:
    path = data.get("dataDirectory")
    if not isinstance(path, str) or not path:
        raise HTTPException(502, "openmotion_workspace_unavailable")
    return hashlib.sha256(os.path.normcase(path).encode()).hexdigest()
