"""실제 MCP 프로토콜(stdio)로 서버를 띄워 tools/list, tools/call을 확인한다."""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import ROOT


def test_mcp_server_over_stdio(tmp_path):
    env = {**os.environ, "DB_PATH": str(tmp_path / "mcp.db"), "EMBEDDER": "hash", "LLM_MODE": "offline",
           "PYTHONIOENCODING": "utf-8"}
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_server.py")], cwd=str(ROOT), env=env)

    async def scenario():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                ok = await s.call_tool("get_post", {"post_id": 1})
                missing = await s.call_tool("get_post", {"post_id": 9999})
                bad = await s.call_tool("search_posts", {"limit": 99})
                flags = tuple(r.is_error for r in (ok, missing, bad))
                return names, flags, *(json.loads(r.content[0].text) for r in (ok, missing, bad))

    names, flags, ok, missing, bad = asyncio.run(scenario())
    assert {"search_posts", "get_post", "summarize_thread", "suggest_tags", "detect_duplicate"} <= names
    assert ok["ok"] and ok["result"]["id"] == 1
    assert missing["error"]["code"] == "NOT_FOUND"
    assert bad["error"]["code"] == "INVALID_INPUT"
    assert flags == (False, True, True)  # 실패한 호출은 MCP is_error로도 표시
