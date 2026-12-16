from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp import ClientSession
from mcp.client.sse import sse_client

from app.core.config import settings


class MCPClientError(Exception):
    pass


def call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> dict:
    """Invoke a tool on the remote MCP server over SSE, returning a structured result."""
    try:
        return asyncio.run(_call_mcp_tool_async(tool_name, arguments))
    except TimeoutError as exc:
        raise MCPClientError("MCP tool invocation timed out") from exc
    except Exception as exc:
        raise MCPClientError(f"MCP tool invocation failed: {type(exc).__name__}") from exc


async def _call_mcp_tool_async(tool_name: str, arguments: dict[str, Any]) -> dict:
    async with (
        sse_client(settings.mcp_server_url, timeout=settings.mcp_timeout_seconds) as (read, write),
        ClientSession(read, write) as session,
    ):
        await asyncio.wait_for(session.initialize(), timeout=settings.mcp_timeout_seconds)
        tools = await asyncio.wait_for(session.list_tools(), timeout=settings.mcp_timeout_seconds)
        if tool_name not in [t.name for t in tools.tools]:
            raise MCPClientError(f"Unknown MCP tool: {tool_name}")
        response = await asyncio.wait_for(session.call_tool(tool_name, arguments), timeout=settings.mcp_timeout_seconds)
        if response.isError:
            texts = [getattr(c, "text", "") for c in response.content]
            raise MCPClientError("MCP tool returned an error: " + " ".join(texts)[:500])
        for content in response.content:
            text = getattr(content, "text", None)
            if text:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return {"ok": True, "raw": text}
        return {"ok": True, "result": None}
