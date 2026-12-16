"""MCP 클라이언트 데모: mcp_server.py를 stdio로 띄우고 tools/list, tools/call 요청과 응답을 출력한다.

실행:  .venv\\Scripts\\python.exe scripts\\mcp_client_demo.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent

CALLS = [
    ("search_posts", {"query": "문맥 교환 비용", "limit": 3}),
    ("get_post", {"post_id": 6}),
    ("suggest_tags", {"title": "스레드 문맥 교환이 왜 프로세스보다 싼가요?"}),
    ("detect_duplicate", {"title": "프로세스와 스레드 문맥 교환 비용 차이", "body": "TLB 때문인가요?"}),
    ("get_post", {"post_id": 9999}),          # 오류 응답: NOT_FOUND
    ("search_posts", {"limit": 50}),           # 오류 응답: INVALID_INPUT
]


def show(title: str, payload) -> None:
    print(f"\n=== {title}")
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text if len(text) < 1500 else text[:1500] + "\n  ...(생략)")


async def main() -> None:
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_server.py")], cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            show("tools/list", [{"name": t.name, "description": t.description,
                                 "input_schema": t.input_schema} for t in listed.tools])
            for name, args in CALLS:
                res = await session.call_tool(name, args)
                body = [json.loads(c.text) if c.text.startswith("{") else c.text for c in res.content if hasattr(c, "text")]
                show(f"tools/call {name} {json.dumps(args, ensure_ascii=False)}  (is_error={getattr(res, 'is_error', None)})", body)


if __name__ == "__main__":
    asyncio.run(main())
