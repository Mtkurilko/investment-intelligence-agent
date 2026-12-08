"""
MCP client side. Starts the EDGAR server as a subprocess over stdio, asks it
what tools it has (list_tools) and calls them (call_tool).

Each call opens a fresh session. It's slower (~1s to spawn the server) but way
simpler than keeping an async session alive next to the sync agent loop.
TODO: keep one session open per agent run if latency becomes a problem.

For the tool-failure test cases, MCP_EDGAR_BROKEN=1 points the client at a
server script that doesn't exist, so the connection really fails.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent

# servers this agent is allowed to connect to (just EDGAR for now, FRED is planned)
SERVER_SCRIPTS = {"edgar": ROOT / "mcp_servers" / "edgar_server.py"}

_tool_cache = {}


def server_params(server):
    if server not in SERVER_SCRIPTS:
        raise ValueError(f"Unknown MCP server: {server}")
    script = SERVER_SCRIPTS[server]
    if os.getenv("MCP_EDGAR_BROKEN") == "1":
        script = ROOT / "mcp_servers" / "missing_server.py"
    # built at call time so env changes (EDGAR_OFFLINE etc.) reach the server
    return StdioServerParameters(command=sys.executable, args=[str(script)], env=dict(os.environ), cwd=str(ROOT))


async def _with_timeout(coro, seconds=60):
    return await asyncio.wait_for(coro, timeout=seconds)


async def _list_tools(server):
    async with stdio_client(server_params(server)) as (read, write):
        async with ClientSession(read, write) as session:
            await _with_timeout(session.initialize(), 20)
            result = await session.list_tools()
            return [{"name": t.name, "description": t.description or "", "input_schema": t.inputSchema}
                    for t in result.tools]


async def _call_tool(server, name, args):
    async with stdio_client(server_params(server)) as (read, write):
        async with ClientSession(read, write) as session:
            await _with_timeout(session.initialize(), 20)
            result = await _with_timeout(session.call_tool(name, args))
            text = "".join(c.text for c in result.content if getattr(c, "type", "") == "text")
            if result.isError:
                return {"error": text or "MCP tool error"}
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"text": text}


def list_mcp_tools(server="edgar"):
    """Tool list straight from the server (cached for this process)."""
    if server not in _tool_cache:
        _tool_cache[server] = asyncio.run(_list_tools(server))
    return _tool_cache[server]


def call_mcp_tool(server, name, args, tracer=None, agent="main"):
    """Call a tool on an MCP server. Logs mcp_call / mcp_result (with timing) if a tracer is given.
    Connection problems come back as {"error": ...} instead of crashing the run."""
    if tracer:
        tracer.log("mcp_call", agent=agent, server=server, tool=name, arguments=args)
    t0 = time.perf_counter()
    try:
        result = asyncio.run(_call_tool(server, name, args))
    except Exception as exc:
        # anyio wraps errors in ExceptionGroups, dig out the real one for the message
        inner = exc
        while getattr(inner, "exceptions", None):
            inner = inner.exceptions[0]
        result = {"error": f"MCP server '{server}' failed: {type(inner).__name__}: {inner}"}
    ms = int((time.perf_counter() - t0) * 1000)
    if tracer:
        shown = {k: v for k, v in result.items() if k != "text"} if isinstance(result, dict) else result
        tracer.log("mcp_result", agent=agent, server=server, tool=name, ms=ms, result=shown)
        if isinstance(result, dict) and "error" in result:
            tracer.log("error", agent=agent, where=f"mcp:{server}.{name}", message=result["error"])
    return result


def mcp_tools_as_schemas(server, only=None):
    """Turn MCP tool definitions into the function-calling format the LLM expects.
    Names get a server prefix, e.g. recent_filings -> edgar_recent_filings."""
    schemas = []
    for tool in list_mcp_tools(server):
        if only and tool["name"] not in only:
            continue
        params = dict(tool["input_schema"])
        params.pop("title", None)
        schemas.append({"type": "function", "function": {
            "name": f"{server}_{tool['name']}",
            "description": tool["description"].strip(),
            "parameters": params,
        }})
    return schemas


if __name__ == "__main__":
    # quick manual check: python -m mcp_integration.client
    for t in list_mcp_tools("edgar"):
        print("-", t["name"], "|", t["description"].splitlines()[0])
    print(json.dumps(call_mcp_tool("edgar", "recent_filings", {"ticker": "MSFT", "limit": 2}), indent=2))
